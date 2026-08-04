"""
Agent Executor.
Takes an approved plan and executes it step-by-step.
Every action goes through the Policy Engine first.
Generates execution logs for audit/rollback.
"""

import json
import os
import uuid
from datetime import datetime
from typing import Dict, List, Optional

from database.models import get_db
from permissions.policy import PolicyEngine
from tools.base import ToolRegistry, ToolResult


class Executor:
    """Executes approved plans step by step."""

    def __init__(self, tool_registry: ToolRegistry, policy_engine: PolicyEngine):
        self.tools = tool_registry
        self.policy = policy_engine

    async def execute_plan(
        self,
        task_id: str,
        plan: Dict,
        on_step_complete=None,
    ) -> Dict:
        """
        Execute an approved plan.

        Args:
            task_id: ID of the task being executed
            plan: The plan dict with steps
            on_step_complete: Optional async callback(step_index, result)

        Returns:
            Execution report
        """
        steps = plan.get("steps", [])
        results = []
        total_files_affected = []
        errors = []
        start_time = datetime.now()

        # Store results from previous steps for result chaining
        step_outputs = {}  # {step_index: result_data}

        db = await get_db()

        try:
            for i, step in enumerate(steps):
                step_id = str(uuid.uuid4())
                tool_name = step.get("tool", "")
                args = step.get("args", {}).copy()  # Copy to avoid modifying original

                # Advanced dot-notation placeholder replacement (e.g. {{step_0.path}}, {{step_0.results.0.path}})
                depends_on = step.get("depends_on", [])
                if depends_on or any("step_" in str(v) for v in args.values()):
                    import re as _re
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
                                    elif isinstance(curr, list) and curr:
                                        first = curr[0]
                                        curr = first.get("path") or first.get("full_path") if isinstance(first, dict) else str(first)
                                
                                return str(curr) if curr is not None else match.group(0)

                            val_replaced = _re.sub(r"\{\{?\s*(step_\d+(?:\.[a-zA-Z0-9_]+)*)\s*\}?\}", replace_expr, val)
                            args[key] = val_replaced

                # Guard: if any placeholder is still unresolved, fail this step early
                # rather than passing a literal "{{step_N}}" string to a tool.
                import re as _re
                unresolved = [
                    v for v in args.values()
                    if isinstance(v, str) and _re.search(r'\{\{?step_\d+(?:\.[a-zA-Z0-9_]+)*\}?\}', v)
                ]
                if unresolved:
                    dep_indices = step.get("depends_on", [])
                    dep_str = ", ".join(f"step {d}" for d in dep_indices)
                    error_msg = (
                        f"Cannot execute: {dep_str} returned no results — "
                        f"placeholder could not be resolved. "
                        f"The prerequisite search may need a broader path or different query."
                    )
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
                        json.dumps(args),
                        datetime.now().isoformat(),
                    ),
                )
                await db.commit()

                # Policy check — validate only args that are real filesystem paths.
                paths_to_check = []
                for key, val in args.items():
                    if not isinstance(val, str) or not val.strip():
                        continue
                    expanded = os.path.expanduser(val)
                    if expanded.startswith("/"):
                        paths_to_check.append(expanded)

                if tool_name == "rename_file":
                    src = os.path.expanduser(args.get("path", ""))
                    new_name = args.get("new_name", "")
                    if src and new_name:
                        constructed_dest = os.path.normpath(
                            os.path.join(os.path.dirname(src), new_name)
                        )
                        paths_to_check.append(constructed_dest)
                        if src not in paths_to_check:
                            paths_to_check.append(src)

                if paths_to_check:
                    policy_result = self.policy.validate_action(
                        tool_name, paths_to_check
                    )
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

                # Get the tool
                tool = self.tools.get(tool_name)
                if not tool:
                    error_msg = f"Unknown tool: {tool_name}"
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

                # Execute tool with step timeout protection (60s default)
                import asyncio
                step_timeout = step.get("timeout_seconds", 60.0)
                try:
                    tool_result: ToolResult = await asyncio.wait_for(
                        tool.execute(args), timeout=float(step_timeout)
                    )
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

                # Tool executed successfully, process results
                status = "completed" if tool_result.success else "failed"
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
                await db.commit()

                total_files_affected.extend(tool_result.files_affected)

                # Store this step's output for dependent steps
                # Extract specific result key if specified.
                # Supports dot notation: "0.path" works on a list root,
                # "results.0.path" works on a dict root with a "results" list key.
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

            end_time = datetime.now()
            duration = (end_time - start_time).total_seconds()

            # Build execution report
            report = {
                "task_id": task_id,
                "status": "completed" if not errors else "completed_with_errors",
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
                "errors": errors,
                "steps": results,
            }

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

        finally:
            await db.close()
