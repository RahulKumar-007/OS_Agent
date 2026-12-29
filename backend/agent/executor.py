"""
Agent Executor.
Takes an approved plan and executes it step-by-step.
Every action goes through the Policy Engine first.
Generates execution logs for audit/rollback.
"""

import asyncio
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from agent.run_controller import get_current_run, run_controller
from database.models import get_db
from permissions.policy import PolicyEngine
from tools.base import ToolRegistry, ToolResult


class Executor:
    """Executes approved plans step by step."""

    _PATH_ARG_KEYS = {
        "path", "source", "target", "sources", "output", "output_path",
        "output_dir", "target_dir", "source_dir", "database", "cwd",
        "file_path", "directory", "original_path",
    }
    _SHELL_PATH_RE = re.compile(r'(?<![:\w])((?:~|\.{1,2})?/[^\s"\'`;|&<>()]+|~(?:/[^\s"\'`;|&<>()]*)?)')

    def __init__(self, tool_registry: ToolRegistry, policy_engine: PolicyEngine):
        self.tools = tool_registry
        self.policy = policy_engine

    @classmethod
    def _extract_paths_from_args(cls, tool_name: str, args: Dict) -> List[str]:
        """Recursively extract filesystem paths from string, list, dict, and shell-command args."""
        paths: List[str] = []

        def _add_path(raw: str):
            expanded = os.path.expanduser(raw.strip())
            if not expanded.startswith("/"):
                expanded = os.path.abspath(expanded)
            if expanded not in paths:
                paths.append(expanded)

        def _walk(val, key: str = ""):
            if isinstance(val, str):
                s = val.strip()
                if not s:
                    return
                if s.startswith("/") or s.startswith("~"):
                    _add_path(s)
                elif key in cls._PATH_ARG_KEYS:
                    _add_path(s)
            elif isinstance(val, (list, tuple)):
                for item in val:
                    _walk(item, key=key)
            elif isinstance(val, dict):
                for k, v in val.items():
                    _walk(v, key=str(k))

        _walk(args)

        if tool_name in ("terminal_session", "docker_exec"):
            cmd = str(args.get("command") or "")
            for match in cls._SHELL_PATH_RE.findall(cmd):
                if match == "/dev/null":
                    continue
                _add_path(match)

        if tool_name == "rename_file":
            src = os.path.expanduser(str(args.get("path", "")))
            new_name = str(args.get("new_name", ""))
            if src and new_name:
                constructed_dest = os.path.normpath(
                    os.path.join(os.path.dirname(src), new_name)
                )
                if constructed_dest not in paths:
                    paths.append(constructed_dest)
                if src not in paths:
                    paths.append(src)

        return paths

    _SENSITIVE_ARG_KEYS = frozenset({
        "password", "passwd", "passphrase", "secret", "token",
        "api_key", "apikey", "access_token", "refresh_token", "private_key",
    })

    @classmethod
    def _redact_args_for_log(cls, args: Any) -> Any:
        """Recursively redact sensitive keys before writing tool args to the audit DB."""
        if isinstance(args, dict):
            return {
                k: ("[REDACTED]" if str(k).lower() in cls._SENSITIVE_ARG_KEYS else cls._redact_args_for_log(v))
                for k, v in args.items()
            }
        if isinstance(args, list):
            return [cls._redact_args_for_log(item) for item in args]
        return args

    @staticmethod
    def _build_inverse_action(tool_name: str, args: Dict, existed_before: bool) -> Optional[tuple]:
        """Compute an inverse (tool, args) pair for reversible filesystem mutations."""
        if tool_name == "move_file":
            src = os.path.expanduser(args.get("source", ""))
            dst = os.path.expanduser(args.get("target", ""))
            if src and dst:
                actual_dst = os.path.join(dst, os.path.basename(src)) if os.path.isdir(dst) and not dst.endswith(os.path.basename(src)) else dst
                return ("move_file", {"source": actual_dst, "target": src})
        elif tool_name == "rename_file":
            src = os.path.expanduser(args.get("path", ""))
            new_name = args.get("new_name", "")
            if src and new_name:
                new_path = os.path.join(os.path.dirname(src), new_name)
                return ("rename_file", {"path": new_path, "new_name": os.path.basename(src)})
        elif tool_name == "create_file" and not existed_before:
            path = os.path.expanduser(args.get("path", ""))
            if path:
                return ("delete_file", {"path": path})
        elif tool_name == "copy_file" and not existed_before:
            dst = os.path.expanduser(args.get("target", ""))
            if dst:
                return ("delete_file", {"path": dst})
        elif tool_name == "trash_file":
            path = os.path.expanduser(args.get("path", ""))
            if path:
                return ("restore_from_trash", {"action": "restore", "original_path": path})
        return None

    async def execute_plan(
        self,
        task_id: str,
        plan: Dict,
        on_step_complete=None,
        run_handle=None,
        approved: bool = False,
    ) -> Dict:
        """
        Execute an approved plan.

        Args:
            task_id: ID of the task being executed
            plan: The plan dict with steps
            on_step_complete: Optional async callback(step_index, result)
            run_handle: Optional RunHandle for pause/cancel/abort coordination
            approved: Whether high-risk / destructive steps in this plan were explicitly approved

        Returns:
            Execution report
        """
        steps = plan.get("steps", [])
        results = []
        total_files_affected = []
        errors = []
        reversible_steps = 0
        start_time = datetime.now()
        aborted_reason = None
        user_takeover = False
        awaiting_approval_info = None
        plan_approved = bool(approved or plan.get("approved"))

        # Store results from previous steps for result chaining
        step_outputs = {}  # {step_index: result_data}

        db = None
        try:
            db = await get_db()
            for i, step in enumerate(steps):
                active_handle = run_handle or run_controller.get_run(task_id) or get_current_run()
                if active_handle is not None:
                    if active_handle.input_pause.is_set() and not (
                        active_handle.cancel_event.is_set() or active_handle.input_abort.is_set()
                    ):
                        await active_handle.resumed_event.wait()
                    if active_handle.cancel_event.is_set() or active_handle.input_abort.is_set():
                        aborted_reason = active_handle.reason or "cancelled"
                        user_takeover = active_handle.state == "takeover"
                        break

                step_id = str(uuid.uuid4())
                tool_name = step.get("tool", "")
                args = step.get("args", {}).copy()  # Copy to avoid modifying original

                # Advanced dot-notation placeholder replacement (e.g. {{step_0.path}}, {{step_0.results.0.path}})
                depends_on = step.get("depends_on", [])
                if depends_on or any("step_" in str(v) for v in args.values()):
                    for key, val in list(args.items()):
                        if isinstance(val, str) and "step_" in val:
                            def replace_expr(match):
                                expr = match.group(1).strip() # e.g. "step_0" or "step_0.path" or "step_0.results.0.path"
                                parts = expr.split(".")
                                if not parts or not parts[0].startswith("step_"):
                                    return match.group(0)
                                try:
                                    s_idx = int(parts[0].replace("step_", ""))
                                except ValueError:
                                    return match.group(0)
                                if s_idx not in step_outputs:
                                    return match.group(0)
                                
                                curr = step_outputs[s_idx]
                                if len(parts) > 1:
                                    for sub_key in parts[1:]:
                                        if isinstance(curr, dict):
                                            curr = curr.get(sub_key)
                                        elif isinstance(curr, list):
                                            try:
                                                idx = int(sub_key)
                                                curr = curr[idx] if idx < len(curr) else None
                                            except (ValueError, IndexError):
                                                curr = None
                                        else:
                                            curr = None
                                        if curr is None:
                                            break
                                else:
                                    # Default fallback extraction logic if no dot-notation path given
                                    if isinstance(curr, dict):
                                        curr = curr.get("path") or curr.get("result") or curr
                                    elif isinstance(curr, list):
                                        if curr:
                                            first = curr[0]
                                            curr = first.get("path") or first.get("full_path") if isinstance(first, dict) else str(first)
                                        else:
                                            curr = None  # empty results -> unresolved
                                
                                return str(curr) if curr is not None else match.group(0)

                            val_replaced = re.sub(r"\{\{?\s*(step_\d+(?:\.[a-zA-Z0-9_]+)*)\s*\}?\}", replace_expr, val)
                            args[key] = val_replaced

                # Guard: if any placeholder is still unresolved, fail this step early
                # rather than passing a literal "{{...}}" string to a tool.
                unresolved = [
                    v for v in args.values()
                    if isinstance(v, str)
                    and re.search(r'\{\{[^}]*\}\}|\{\s*step_\d[^}]*\}', v)
                ]
                if unresolved:
                    match = re.search(
                        r'(\{\{[^}]*\}\}|\{\s*step_[^}]*\})', unresolved[0]
                    )
                    bad_token = match.group(1) if match else unresolved[0]
                    if re.search(r'step_\d', bad_token):
                        dep = re.search(r'step_(\d+)', bad_token)
                        error_msg = (
                            f"Cannot execute: prerequisite step {dep.group(1) if dep else '?'} "
                            f"returned no usable result ('{bad_token}'). The search may have "
                            f"matched 0 files — try a broader path or different query."
                        )
                    else:
                        error_msg = (
                            f"Cannot execute: invalid placeholder '{bad_token}' in step args. "
                            f"Only '{{{{step_N}}}}' result references are supported; the plan "
                            f"referenced a value that was never produced by an earlier step."
                        )
                    await db.execute(
                        """INSERT INTO executions
                           (id, task_id, step_index, tool_name, args_json, status, error, started_at, completed_at)
                           VALUES (?, ?, ?, ?, ?, 'error', ?, ?, ?)""",
                        (step_id, task_id, i, tool_name, json.dumps(self._redact_args_for_log(args)), error_msg,
                         datetime.now().isoformat(), datetime.now().isoformat()),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "error",
                            "error": error_msg,
                        }
                    )
                    continue

                # Record step start
                await db.execute(
                    """INSERT INTO executions
                       (id, task_id, step_index, tool_name, args_json, status, started_at)
                       VALUES (?, ?, ?, ?, ?, 'running', ?)""",
                    (
                        step_id,
                        task_id,
                        i,
                        tool_name,
                        json.dumps(self._redact_args_for_log(args)),
                        datetime.now().isoformat(),
                    ),
                )
                await db.commit()

                # Policy check — recursively inspect paths + GUI context-aware guardrails + requires_approval.
                paths_to_check = self._extract_paths_from_args(tool_name, args)
                policy_result = self.policy.validate_action(tool_name, paths_to_check)
                if not policy_result["allowed"]:
                    error_msg = f"Policy denied: {policy_result['reason']}"
                    await db.execute(
                        "UPDATE executions SET status='denied', error=?, completed_at=? WHERE id=?",
                        (error_msg, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "denied",
                            "error": error_msg,
                        }
                    )
                    continue

                gui_policy = (
                    self.policy.validate_gui_action(
                        tool_name,
                        args,
                        active_window=step.get("active_window"),
                        target_node=step.get("target_node"),
                    )
                    if hasattr(self.policy, "validate_gui_action")
                    else {"allowed": True, "requires_approval": False}
                )
                if not gui_policy.get("allowed", True):
                    error_msg = f"Policy denied: {gui_policy.get('reason', 'GUI policy denied')}"
                    await db.execute(
                        "UPDATE executions SET status='denied', error=?, completed_at=? WHERE id=?",
                        (error_msg, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "denied",
                            "error": error_msg,
                        }
                    )
                    continue

                step_needs_approval = bool(
                    policy_result.get("requires_approval") or gui_policy.get("requires_approval")
                )
                step_approved = bool(plan_approved or step.get("approved"))
                if step_needs_approval and not step_approved:
                    approval_reason = (
                        gui_policy.get("reason")
                        if gui_policy.get("requires_approval")
                        else f"Tool '{tool_name}' requires user approval before execution."
                    )
                    await db.execute(
                        "UPDATE executions SET status='awaiting_approval', error=?, completed_at=? WHERE id=?",
                        (approval_reason, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    awaiting_approval_info = {
                        "step_index": i,
                        "tool": tool_name,
                        "args": args,
                        "reason": approval_reason,
                        "category": gui_policy.get("category"),
                        "risk_level": gui_policy.get("risk_level", "high_risk"),
                    }
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "awaiting_approval",
                            "requires_approval": True,
                            "message": approval_reason,
                        }
                    )
                    break

                # Get the tool
                tool = self.tools.get(tool_name)
                if not tool:
                    error_msg = f"Unknown or disabled tool: {tool_name}"
                    await db.execute(
                        "UPDATE executions SET status='error', error=?, completed_at=? WHERE id=?",
                        (error_msg, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "error",
                            "error": error_msg,
                        }
                    )
                    continue

                target_check = os.path.expanduser(args.get("target") or args.get("path") or "")
                existed_before = bool(target_check and os.path.exists(target_check))
                pre_patch_content = None
                if tool_name == "patch_file" and target_check and os.path.isfile(target_check):
                    try:
                        if os.path.getsize(target_check) <= 1024 * 1024:
                            with open(target_check, "r", encoding="utf-8") as _pf:
                                pre_patch_content = _pf.read()
                    except Exception:
                        pre_patch_content = None

                # Execute tool with step timeout protection (60s default)
                step_timeout = step.get("timeout_seconds", 60.0)
                try:
                    with run_controller.bind_run(active_handle):
                        tool_result: ToolResult = await asyncio.wait_for(
                            tool.execute(args), timeout=float(step_timeout)
                        )
                    # Auto-broaden recursive filename searches that find nothing:
                    # if the planner narrowed the path (e.g. ~/Downloads) but the file
                    # is elsewhere under ~, retry once from ~ before giving up.
                    if (
                        tool_name == "search_files"
                        and tool_result.success
                        and not tool_result.data
                    ):
                        pat = args.get("pattern", "")
                        orig_path = os.path.expanduser(args.get("path", ""))
                        home = os.path.expanduser("~")
                        if "**" in pat and orig_path and orig_path != home:
                            broad_args = dict(args)
                            broad_args["path"] = "~"
                            broad: ToolResult = await asyncio.wait_for(
                                tool.execute(broad_args), timeout=float(step_timeout)
                            )
                            if broad.success and broad.data:
                                broad.message = (
                                    f"{broad.message} (broadened from {orig_path})"
                                )
                                tool_result = broad
                except asyncio.TimeoutError:
                    error_msg = f"Step timed out after {step_timeout} seconds"
                    await db.execute(
                        "UPDATE executions SET status='timeout', error=?, completed_at=? WHERE id=?",
                        (error_msg, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "timeout",
                            "error": error_msg,
                        }
                    )
                    continue
                except Exception as e:
                    error_msg = str(e)
                    await db.execute(
                        "UPDATE executions SET status='error', error=?, completed_at=? WHERE id=?",
                        (error_msg, datetime.now().isoformat(), step_id),
                    )
                    await db.commit()
                    errors.append({"step": i, "error": error_msg})
                    results.append(
                        {
                            "step_index": i,
                            "tool": tool_name,
                            "status": "error",
                            "error": error_msg,
                        }
                    )
                    continue

                # Tool executed, process results
                is_aborted = isinstance(tool_result.data, dict) and bool(tool_result.data.get("aborted"))
                status = "cancelled" if is_aborted else ("completed" if tool_result.success else "failed")
                await db.execute(
                    """UPDATE executions
                       SET status=?, result_json=?, completed_at=?
                       WHERE id=?""",
                    (
                        status,
                        json.dumps(tool_result.model_dump()),
                        datetime.now().isoformat(),
                        step_id,
                    ),
                )

                if tool_result.success:
                    if tool_name == "patch_file" and pre_patch_content is not None:
                        inv = ("create_file", {"path": target_check, "content": pre_patch_content, "overwrite": True})
                    else:
                        inv = self._build_inverse_action(tool_name, args, existed_before)
                    if inv:
                        inv_tool, inv_args = inv
                        try:
                            await db.execute(
                                """INSERT INTO undo_log (task_id, step_index, original_tool, inverse_tool, inverse_args_json)
                                   VALUES (?, ?, ?, ?, ?)""",
                                (task_id, i, tool_name, inv_tool, json.dumps(inv_args)),
                            )
                            reversible_steps += 1
                        except Exception:
                            pass

                await db.commit()

                total_files_affected.extend(tool_result.files_affected)

                # Store this step's output for dependent steps
                result_key = step.get("result_key")
                if result_key and tool_result.data is not None:
                    extracted = tool_result.data
                    for key_part in result_key.split("."):
                        if isinstance(extracted, dict):
                            extracted = extracted.get(key_part)
                        elif isinstance(extracted, list):
                            try:
                                idx = int(key_part)
                                extracted = (
                                    extracted[idx] if idx < len(extracted) else None
                                )
                            except (ValueError, IndexError):
                                extracted = None
                        else:
                            extracted = None
                        if extracted is None:
                            break
                    step_outputs[i] = (
                        extracted if extracted is not None else tool_result.data
                    )
                else:
                    step_outputs[i] = tool_result.data

                step_result = {
                    "step_index": i,
                    "tool": tool_name,
                    "status": status,
                    "message": tool_result.message,
                    "data": tool_result.data,
                    "files_affected": tool_result.files_affected,
                }
                results.append(step_result)

                if not tool_result.success:
                    errors.append({"step": i, "error": tool_result.message})

                # Callback for real-time updates
                if on_step_complete:
                    await on_step_complete(i, step_result)

                if is_aborted:
                    aborted_reason = (tool_result.data or {}).get("reason") or tool_result.message
                    user_takeover = bool((tool_result.data or {}).get("user_takeover"))
                    if active_handle is not None:
                        active_handle.input_abort.set()
                        active_handle.cancel_event.set()
                        active_handle.reason = aborted_reason
                        active_handle.state = "takeover" if user_takeover else "cancelled"
                    break

            end_time = datetime.now()
            duration = (end_time - start_time).total_seconds()

            final_status = (
                "cancelled"
                if aborted_reason is not None
                else (
                    "awaiting_approval"
                    if awaiting_approval_info is not None
                    else ("completed" if not errors else "completed_with_errors")
                )
            )

            # Build execution report
            report = {
                "task_id": task_id,
                "status": final_status,
                "total_steps": len(steps),
                "completed_steps": sum(
                    1 for r in results if r["status"] == "completed"
                ),
                "failed_steps": sum(
                    1 for r in results if r["status"] in ("failed", "error", "denied")
                ),
                "total_files_affected": len(set(total_files_affected)),
                "files_affected": list(set(total_files_affected)),
                "duration_seconds": duration,
                "reversible_steps": reversible_steps,
                "errors": errors,
                "steps": results,
            }
            if awaiting_approval_info is not None:
                report["requires_approval"] = True
                report["pending_approval"] = awaiting_approval_info
            if aborted_reason is not None:
                report["abort_reason"] = aborted_reason
                report["user_takeover"] = user_takeover

            # Update task record
            await db.execute(
                "UPDATE tasks SET status=?, result_json=?, updated_at=? WHERE id=?",
                (
                    report["status"],
                    json.dumps(report),
                    datetime.now().isoformat(),
                    task_id,
                ),
            )
            await db.commit()

            return report

        except asyncio.CancelledError:
            if db is not None:
                try:
                    await db.execute(
                        "UPDATE tasks SET status='cancelled', updated_at=? WHERE id=? AND status IN ('pending', 'awaiting_approval', 'executing')",
                        (datetime.now().isoformat(), task_id),
                    )
                    await db.commit()
                except Exception:
                    pass
            raise

        finally:
            if db is not None:
                await db.close()

    async def undo_task(self, task_id: str) -> Dict:
        """Replay inverse operations in reverse order for a previously executed task."""
        db = await get_db()
        try:
            cursor = await db.execute(
                """SELECT id, step_index, original_tool, inverse_tool, inverse_args_json
                   FROM undo_log WHERE task_id = ? AND reverted = 0
                   ORDER BY step_index DESC, id DESC""",
                (task_id,),
            )
            rows = await cursor.fetchall()
            if not rows:
                return {"success": False, "reverted": 0, "message": "No reversible actions found for this task"}

            reverted = 0
            details = []
            for row in rows:
                inv_tool_name = row["inverse_tool"]
                inv_args = json.loads(row["inverse_args_json"])
                tool = self.tools.get(inv_tool_name, include_disabled=True)
                if not tool:
                    details.append({"step_index": row["step_index"], "success": False, "error": f"Tool {inv_tool_name} unavailable"})
                    continue

                paths_to_check = [
                    os.path.expanduser(v) for v in inv_args.values()
                    if isinstance(v, str) and os.path.expanduser(v).startswith("/")
                ]
                if paths_to_check:
                    pol = self.policy.validate_action(inv_tool_name, paths_to_check)
                    if not pol["allowed"]:
                        details.append({"step_index": row["step_index"], "success": False, "error": pol["reason"]})
                        continue

                res = await tool.execute(inv_args)
                if res.success:
                    await db.execute("UPDATE undo_log SET reverted = 1 WHERE id = ?", (row["id"],))
                    reverted += 1
                details.append({
                    "step_index": row["step_index"],
                    "inverse_tool": inv_tool_name,
                    "success": res.success,
                    "message": res.message,
                })

            await db.commit()
            return {
                "success": reverted > 0,
                "reverted": reverted,
                "total": len(rows),
                "details": details,
                "message": f"Reverted {reverted}/{len(rows)} action(s)",
            }
        finally:
            await db.close()
