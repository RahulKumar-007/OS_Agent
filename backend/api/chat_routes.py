"""
Chat, Task Execution, Undo, Conversation History, and WebSocket routes.
"""
import asyncio
import json
import os
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from agent.run_controller import run_controller
from api.deps import deps
from api.event_hub import hub
from auth import extract_token_from_websocket, is_auth_enabled, verify_token
from database.models import get_db
from tools.base import RISK_DESTRUCTIVE, RISK_SYSTEM_MUTATION
from voice.neural_tts import normalize_for_speech

router = APIRouter()


def _build_permission_spoken_prompt(plan: dict) -> str:
    summary = normalize_for_speech(plan.get("summary") or plan.get("goal") or "Execute planned actions", max_chars=180)
    tier = plan.get("max_risk_tier", "read_only")
    has_destructive = bool(plan.get("has_destructive_steps"))
    if has_destructive or tier == RISK_DESTRUCTIVE:
        return f"Warning, destructive action requires your permission: {summary}. Say confirm delete to proceed, or cancel."
    if tier == RISK_SYSTEM_MUTATION:
        return f"System action requires permission: {summary}. Say confirm execution to proceed, or cancel."
    return f"Permission needed: {summary}. Say approve or cancel."


class ChatRequest(BaseModel):
    message: str
    task_id: Optional[str] = None
    conversation_id: Optional[str] = None
    mode: Optional[str] = "auto"  # "auto" | "chat" | "plan" | "react" | "gui"
    permission_mode: Optional[str] = "ask_each"


class ApproveRequest(BaseModel):
    task_id: str


_active_tasks: dict[str, asyncio.Task] = {}

_GUI_CONTROL_TOOLS = {
    "mouse_move", "mouse_click", "type_text", "press_hotkey", "scroll",
    "launch_app", "focus_window", "window_action", "take_screenshot",
    "get_ui_tree", "find_ui_elements", "click_ui_element", "set_ui_text",
    "focus_ui_element", "vision_locate",
}


def _plan_uses_gui(plan: dict) -> bool:
    if (plan.get("mode") or "").lower() == "gui":
        return True
    for s in (plan.get("steps") or []):
        if (s.get("tool") or "") in _GUI_CONTROL_TOOLS:
            return True
    return False


async def _capture_gui_desktop_state() -> dict:
    """Capture compact active-window + pruned AT-SPI2 UI state + app profile (best-effort)."""
    from desktop.app_profiles import get_compact_profile_hint
    from tools.base import registry as _reg
    state: dict = {}
    ui_tool = _reg.get("get_ui_tree")
    if ui_tool:
        try:
            res = await asyncio.wait_for(ui_tool.execute({"max_nodes": 45}), timeout=3.0)
            if res.success and isinstance(res.data, dict):
                nodes = res.data.get("nodes") or []
                win_meta = res.data.get("window")
                state = {
                    "window": win_meta,
                    "app_profile": get_compact_profile_hint(win_meta),
                    "is_stub": res.data.get("is_stub", False),
                    "stub_reason": res.data.get("stub_reason"),
                    "guidance": res.data.get("guidance"),
                    "vision_available": bool(getattr(deps.llm_client, "vision_model", None)),
                    "nodes": nodes[:40],
                }
                return state
        except Exception:
            pass

    win_tool = _reg.get("get_active_window")
    if win_tool:
        try:
            res = await asyncio.wait_for(win_tool.execute({}), timeout=2.0)
            if res.success and isinstance(res.data, dict):
                state["window"] = res.data
                state["app_profile"] = get_compact_profile_hint(res.data)
        except Exception:
            pass
    return state


def _match_vision_obs_at_point(px: int, py: int, obs_list: Optional[list]) -> Optional[dict]:
    """Find the most recent vision_locate observation whose bounds contain (px, py)."""
    if not obs_list:
        return None
    for obs in reversed(obs_list):
        if not isinstance(obs, dict) or obs.get("tool") != "vision_locate" or not obs.get("success"):
            continue
        data = obs.get("data")
        if not isinstance(data, dict) or not data.get("ok"):
            continue
        b = data.get("bounds")
        if not isinstance(b, dict):
            continue
        try:
            bx, by, bw, bh = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
        except (TypeError, ValueError):
            continue
        if bw > 0 and bh > 0 and (bx - 6) <= px <= (bx + bw + 6) and (by - 6) <= py <= (by + bh + 6):
            return {
                "node_id": "vision",
                "role": "visual element",
                "name": str(data.get("label") or data.get("target") or ""),
                "text": str(data.get("target") or ""),
                "bounds": {"x": bx, "y": by, "w": bw, "h": bh},
                "vision_used": True,
            }
    return None


def _resolve_target_node_from_state(
    tname: str,
    targs: dict,
    desktop_state: dict,
    obs_list: Optional[list] = None,
) -> Optional[dict]:
    """Match the target AT-SPI node (or recent vision_locate target) for guardrail & highlight checks."""
    nodes = desktop_state.get("nodes") or []
    if not isinstance(nodes, list):
        nodes = []
    nid = str(targs.get("node_id") or "").strip()
    name = str(targs.get("name") or targs.get("target") or "").strip().lower()
    if nid:
        for n in nodes:
            if isinstance(n, dict) and n.get("node_id") == nid:
                if not name or name in str(n.get("name") or "").lower() or name in str(n.get("text") or "").lower():
                    return n
    if name:
        for n in nodes:
            if not isinstance(n, dict):
                continue
            nn = str(n.get("name") or "").strip().lower()
            nt = str(n.get("text") or "").strip().lower()
            if nn == name or name in nn or (nt and name in nt):
                return n
        # Fallback: match recent vision_locate observation for highlight bounds on stub windows
        for obs in reversed(obs_list or []):
            if not isinstance(obs, dict) or obs.get("tool") != "vision_locate" or not obs.get("success"):
                continue
            data = obs.get("data")
            if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("bounds"), dict):
                continue
            vl = str(data.get("label") or "").strip().lower()
            vt = str(data.get("target") or "").strip().lower()
            if name in vl or name in vt or (vl and vl in name) or (vt and vt in name):
                return {
                    "node_id": "vision",
                    "role": "visual element",
                    "name": str(data.get("label") or data.get("target") or ""),
                    "text": str(data.get("target") or ""),
                    "bounds": data["bounds"],
                    "vision_used": True,
                }
    if tname == "type_text":
        for n in nodes:
            if isinstance(n, dict) and "focused" in (n.get("states") or []):
                return n
        # On stub windows without AT-SPI focused nodes, infer target from the most recent focus/click step
        for obs in reversed(obs_list or []):
            if not isinstance(obs, dict) or not obs.get("success"):
                continue
            otool = obs.get("tool")
            if otool in ("get_ui_tree", "find_ui_elements", "mouse_move", "scroll"):
                continue
            if otool == "mouse_click":
                oargs = obs.get("args") or {}
                if oargs.get("x") is not None and oargs.get("y") is not None:
                    try:
                        return _match_vision_obs_at_point(int(float(oargs["x"])), int(float(oargs["y"])), obs_list)
                    except (TypeError, ValueError):
                        return None
                return None
            if otool in ("click_ui_element", "set_ui_text", "focus_ui_element"):
                odata = obs.get("data") or {}
                if isinstance(odata, dict) and isinstance(odata.get("element"), dict):
                    return odata["element"]
                oargs = obs.get("args") or {}
                return {
                    "role": str(oargs.get("role") or ""),
                    "name": str(oargs.get("name") or ""),
                }
            if otool == "vision_locate":
                odata = obs.get("data") or {}
                if isinstance(odata, dict) and odata.get("ok"):
                    return {
                        "node_id": "vision",
                        "role": "visual element",
                        "name": str(odata.get("label") or odata.get("target") or ""),
                        "text": str(odata.get("target") or ""),
                        "bounds": odata.get("bounds"),
                        "vision_used": True,
                    }
            break
    if tname == "mouse_click" and targs.get("x") is not None and targs.get("y") is not None:
        try:
            px, py = int(float(targs["x"])), int(float(targs["y"]))
            best = None
            best_area = 10**12
            for n in nodes:
                if not isinstance(n, dict) or not isinstance(n.get("bounds"), dict):
                    continue
                b = n["bounds"]
                bx, by, bw, bh = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
                if bw > 0 and bh > 0 and bx <= px <= bx + bw and by <= py <= by + bh:
                    area = bw * bh
                    if area < best_area:
                        best_area = area
                        best = n
            if best is not None:
                return best
            vis_match = _match_vision_obs_at_point(px, py, obs_list)
            if vis_match is not None:
                return vis_match
        except (TypeError, ValueError):
            pass
    return None


def _compact_gui_observation(step_idx: int, tool_name: str, args: dict, success: bool, message: str, data) -> dict:
    compact_data = data
    if isinstance(data, dict) and "nodes" in data and isinstance(data["nodes"], list):
        compact_data = {
            "count": data.get("count", len(data["nodes"])),
            "is_stub": data.get("is_stub"),
            "stub_reason": data.get("stub_reason"),
            "window": data.get("window"),
            "nodes": data["nodes"][:20],
        }
    return {
        "step": step_idx,
        "tool": tool_name,
        "args": args,
        "success": success,
        "message": message,
        "data": compact_data,
    }


async def _upsert_gui_task(
    task_id: str,
    user_input: str,
    goal: str,
    status: str,
    conversation_id: Optional[str],
    plan: Optional[dict] = None,
    result_obj: Optional[dict] = None,
) -> None:
    now = datetime.now().isoformat()
    plan_json = json.dumps(plan) if plan is not None else None
    result_json = json.dumps(result_obj) if result_obj is not None else None
    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, result_json, conversation_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   status = excluded.status,
                   plan_json = COALESCE(excluded.plan_json, tasks.plan_json),
                   result_json = COALESCE(excluded.result_json, tasks.result_json),
                   updated_at = excluded.updated_at""",
            (task_id, user_input, goal, status, plan_json, result_json, conversation_id, now, now),
        )
        await db.commit()
    finally:
        await db.close()


async def _run_gui_loop(
    *,
    task_id: str,
    user_input: str,
    conversation_id: str,
    perm_mode: str,
    run_handle,
    origin_client: str = "web",
    context: Optional[dict] = None,
    history: Optional[list] = None,
    observations: Optional[list] = None,
    executed_steps: Optional[list] = None,
    start_step_index: int = 0,
    max_steps: int = 12,
    used_gui: bool = False,
    resuming_from_approve: bool = False,
) -> dict:
    """Closed-loop GUI observe -> decide -> act -> verify runner with suspend/resume across approvals."""
    from tools.base import RISK_READ_ONLY, registry as _reg

    obs_list = list(observations or [])
    exec_list = list(executed_steps or [])
    current_goal = user_input
    step_budget = max_steps
    step_idx = start_step_index

    async def _consume_redirect(cur_step: int) -> bool:
        nonlocal current_goal, step_budget
        if not hasattr(run_handle, "pop_redirect"):
            return False
        redir = run_handle.pop_redirect()
        if not redir:
            return False
        current_goal = f"{current_goal}\n[User mid-run redirection: {redir}]"
        step_budget = min(max_steps + 12, step_budget + 4)
        if conversation_id:
            await _record_conversation_turn(conversation_id, "user", redir, task_id=task_id)
        obs_list.append({
            "step": cur_step,
            "tool": "user_redirect",
            "args": {"instruction": redir},
            "success": True,
            "message": f"User redirected goal: {redir}",
        })
        await hub.broadcast({
            "type": "status",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": f"Redirected: {redir}",
        })
        return True

    if not resuming_from_approve:
        used_gui = True
        await hub.broadcast({
            "type": "task_executing",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "is_gui": True,
        })
        await hub.emit_overlay_status(
            "executing",
            "Observing desktop…",
            task_id=task_id,
            active=True,
        )

    while step_idx < step_budget:
        if run_handle.input_pause.is_set() and not (
            run_handle.cancel_event.is_set() or run_handle.input_abort.is_set()
        ):
            await run_handle.resumed_event.wait()
        if run_handle.cancel_event.is_set() or run_handle.input_abort.is_set():
            raise asyncio.CancelledError()

        await _consume_redirect(step_idx)

        await hub.broadcast({
            "type": "status",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": f"GUI step {step_idx + 1}: observing desktop…",
        })

        desktop_state = await _capture_gui_desktop_state()
        step_res = await deps.planner.gui_step(
            current_goal,
            obs_list,
            desktop_state=desktop_state,
            context=context or None,
            history=history or None,
        )
        # If a redirection arrived while the LLM was deciding, discard stale decision and re-plan immediately
        if await _consume_redirect(step_idx):
            continue
        if not step_res.get("success"):
            err_msg = step_res.get("error", "GUI step planning failed")
            await _upsert_gui_task(
                task_id,
                current_goal,
                current_goal[:80],
                "failed",
                conversation_id,
                result_obj={"task_id": task_id, "status": "failed", "error": err_msg, "steps": exec_list},
            )
            if used_gui:
                await hub.emit_overlay_clear(reason="error", task_id=task_id)
            await hub.broadcast({"type": "error", "task_id": task_id, "message": err_msg})
            return {"status": "error", "error": err_msg}

        dec = step_res["decision"]
        if dec.get("action") == "final":
            ans = str(dec.get("answer") or "Completed GUI task.")
            if conversation_id:
                await _record_conversation_turn(conversation_id, "assistant", ans, task_id=task_id)

            spoken_summary = normalize_for_speech(ans, max_chars=240)
            report = {
                "task_id": task_id,
                "status": "completed",
                "total_steps": len(exec_list),
                "completed_steps": sum(1 for r in exec_list if r.get("status") == "completed"),
                "failed_steps": sum(1 for r in exec_list if r.get("status") in ("failed", "error", "denied")),
                "steps": exec_list,
                "synthesis": {"summary": ans},
                "spoken_summary": spoken_summary,
            }
            await _upsert_gui_task(
                task_id,
                current_goal,
                current_goal[:80],
                "completed",
                conversation_id,
                result_obj=report,
            )
            if used_gui:
                await hub.emit_overlay_clear(reason="completed", task_id=task_id)
            if resuming_from_approve:
                await hub.broadcast({
                    "type": "execution_complete",
                    "task_id": task_id,
                    "conversation_id": conversation_id,
                    "spoken_summary": spoken_summary,
                    "report": report,
                })
            else:
                await hub.broadcast({
                    "type": "chat_complete",
                    "task_id": task_id,
                    "conversation_id": conversation_id,
                    "reply": ans,
                    "spoken_summary": normalize_for_speech(ans, max_chars=360),
                    "origin": origin_client,
                })
            return {"status": "completed", "answer": ans, "report": report}

        tname = str(dec.get("tool") or "").strip()
        targs = dec.get("args") or {}
        if not isinstance(targs, dict):
            targs = {}
        tier = _reg.get_risk_tier(tname)

        active_window = desktop_state.get("window") or {}
        target_node = _resolve_target_node_from_state(tname, targs, desktop_state, obs_list=obs_list)
        gui_pol = (
            deps.policy_engine.validate_gui_action(
                tname,
                targs,
                active_window=active_window,
                target_node=target_node,
            )
            if hasattr(deps.policy_engine, "validate_gui_action")
            else {"allowed": True, "requires_approval": False, "risk_level": "safe", "category": "safe", "reason": ""}
        )
        # Overlapped bounded decider risk check
        try:
            from agent.decider import BoundedDecider
            _decider = BoundedDecider(
                getattr(deps, "llm_client", None),
                mode=os.environ.get("AEGIS_DECIDER_MODE", "heuristic"),
            )
            _risk_res = await _decider.is_risky(
                tname,
                targs,
                active_window=active_window,
                target_node=target_node,
            )
            if _risk_res.answer and not gui_pol.get("requires_approval"):
                gui_pol["requires_approval"] = True
                gui_pol["decider_reason"] = _risk_res.reason
        except Exception:
            pass
        if not gui_pol.get("allowed", True):
            obs_list.append({"step": step_idx, "tool": tname, "success": False, "error": gui_pol.get("reason", "GUI policy denied")})
            step_idx += 1
            continue

        mandatory_guardrail = bool(gui_pol.get("requires_approval"))
        if perm_mode in ("allow_safe", "allow_session"):
            should_pause = mandatory_guardrail
        else:
            should_pause = mandatory_guardrail or (tier != RISK_READ_ONLY)

        if should_pause:
            hl_bounds = None
            if isinstance(target_node, dict) and isinstance(target_node.get("bounds"), dict):
                tb = target_node["bounds"]
                if int(tb.get("w") or 0) > 0 and int(tb.get("h") or 0) > 0:
                    hl_bounds = {
                        "x": int(tb.get("x") or 0),
                        "y": int(tb.get("y") or 0),
                        "w": int(tb["w"]),
                        "h": int(tb["h"]),
                    }
            elif targs.get("x") is not None and targs.get("y") is not None:
                try:
                    px, py = int(float(targs["x"])), int(float(targs["y"]))
                    hl_bounds = {"x": px - 22, "y": py - 22, "w": 44, "h": 44}
                except (TypeError, ValueError):
                    hl_bounds = None
            elif (
                desktop_state.get("is_stub")
                and desktop_state.get("vision_available")
                and tname in ("click_ui_element", "set_ui_text")
                and (targs.get("name") or targs.get("target"))
            ):
                try:
                    from desktop.vision_locator import get_vision_locator
                    v_pre = await asyncio.wait_for(
                        get_vision_locator().locate(
                            str(targs.get("name") or targs.get("target")),
                            deps.llm_client,
                            window_title=str(targs.get("window_title") or ""),
                        ),
                        timeout=15.0,
                    )
                    if v_pre.get("ok") and isinstance(v_pre.get("bounds"), dict):
                        vb = v_pre["bounds"]
                        hl_bounds = {
                            "x": int(vb.get("x") or 0),
                            "y": int(vb.get("y") or 0),
                            "w": int(vb.get("w") or 44),
                            "h": int(vb.get("h") or 32),
                        }
                except Exception:
                    hl_bounds = None

            target_label = (
                (target_node or {}).get("name")
                or targs.get("name")
                or targs.get("target")
                or targs.get("keys")
                or targs.get("app")
                or tname
            )
            risk_level = gui_pol.get("risk_level", "review")
            is_destr_review = risk_level == "destructive"
            review_reason = gui_pol.get("reason") or dec.get("thought") or f"Review {tname}"

            if hl_bounds is not None:
                used_gui = True
                await hub.emit_overlay_status(
                    "paused",
                    f"Review required: {review_reason}",
                    task_id=task_id,
                    active=True,
                )
                await hub.emit_overlay_highlight(
                    hl_bounds["x"],
                    hl_bounds["y"],
                    hl_bounds["w"],
                    hl_bounds["h"],
                    label=f"Confirm: {target_label}",
                    color="#ef4444" if is_destr_review else "#f59e0b",
                    duration_ms=15000,
                    task_id=task_id,
                )
            elif used_gui:
                await hub.emit_overlay_clear(reason="awaiting_approval", task_id=task_id)

            plan = deps.planner._validate_plan({
                "goal": current_goal[:80],
                "summary": dec.get("thought") or review_reason,
                "steps": [{
                    "step_index": 0,
                    "tool": tname,
                    "description": dec.get("thought") or review_reason,
                    "args": targs,
                    "active_window": active_window,
                    "target_node": target_node,
                }],
            })
            if risk_level == "destructive":
                plan["max_risk_tier"] = RISK_DESTRUCTIVE
                plan["has_destructive_steps"] = True
                plan["steps"][0]["risk_tier"] = RISK_DESTRUCTIVE
                plan["steps"][0]["is_destructive"] = True
            elif risk_level == "high_risk" and plan.get("max_risk_tier") != RISK_DESTRUCTIVE:
                plan["max_risk_tier"] = RISK_SYSTEM_MUTATION
                plan["has_destructive_steps"] = True
                plan["steps"][0]["risk_tier"] = RISK_SYSTEM_MUTATION
                plan["steps"][0]["is_destructive"] = True

            plan["mode"] = "gui"
            plan["gui_review"] = {
                "category": gui_pol.get("category"),
                "risk_level": risk_level,
                "reason": review_reason,
                "target_label": str(target_label)[:120],
                "target_bounds": hl_bounds,
                "active_window_title": active_window.get("title", ""),
                "countdown_sec": 15,
            }
            plan["gui_state"] = {
                "user_input": current_goal,
                "conversation_id": conversation_id,
                "permission_mode": perm_mode,
                "step_index": step_idx,
                "max_steps": step_budget,
                "observations": obs_list,
                "executed_steps": exec_list,
                "history": history or [],
                "context": context or {},
                "origin_client": origin_client,
                "used_gui": used_gui,
            }
            await _upsert_gui_task(
                task_id,
                current_goal,
                plan["goal"],
                "awaiting_approval",
                conversation_id,
                plan=plan,
            )
            spoken_prompt = _build_permission_spoken_prompt(plan)
            await hub.broadcast({
                "type": "plan",
                "task_id": task_id,
                "conversation_id": conversation_id,
                "plan": plan,
                "auto_approved": False,
                "spoken_prompt": spoken_prompt,
                "origin": origin_client,
            })
            await hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
            return {"status": "awaiting_approval", "plan": plan}

        paths = deps.executor._extract_paths_from_args(tname, targs)
        if paths:
            pol = deps.policy_engine.validate_action(tname, paths)
            if not pol["allowed"]:
                obs_list.append({"step": step_idx, "tool": tname, "success": False, "error": pol["reason"]})
                step_idx += 1
                continue

        tool_obj = _reg.get(tname)
        if not tool_obj:
            obs_list.append({"step": step_idx, "tool": tname, "success": False, "error": f"Unknown tool: {tname}"})
            step_idx += 1
            continue

        if tname in _GUI_CONTROL_TOOLS:
            used_gui = True
            run_handle.is_gui = True

        with run_controller.bind_run(run_handle):
            res = await asyncio.wait_for(tool_obj.execute(targs), timeout=60.0)

        if isinstance(res.data, dict) and res.data.get("aborted"):
            run_handle.reason = res.data.get("reason") or "cancelled"
            if res.data.get("user_takeover"):
                run_handle.state = "takeover"
            raise asyncio.CancelledError()

        step_res_item = {
            "step_index": step_idx,
            "tool": tname,
            "status": "completed" if res.success else "failed",
            "message": res.message,
            "data": res.data,
        }
        exec_list.append(step_res_item)
        obs_list.append(_compact_gui_observation(step_idx, tname, targs, res.success, res.message, res.data))
        await hub.broadcast({
            "type": "step_complete",
            "task_id": task_id,
            "step_index": step_idx,
            "result": step_res_item,
        })
        step_idx += 1

    # Reached max_steps budget
    limit_msg = "Reached GUI control step budget. Review the executed steps above."
    spoken_summary = "I reached the GUI step limit. Please check the thread details."
    if conversation_id:
        await _record_conversation_turn(conversation_id, "assistant", limit_msg, task_id=task_id)
    report = {
        "task_id": task_id,
        "status": "completed",
        "total_steps": len(exec_list),
        "completed_steps": sum(1 for r in exec_list if r.get("status") == "completed"),
        "failed_steps": sum(1 for r in exec_list if r.get("status") in ("failed", "error", "denied")),
        "steps": exec_list,
        "synthesis": {"summary": limit_msg},
        "spoken_summary": spoken_summary,
    }
    await _upsert_gui_task(task_id, current_goal, current_goal[:80], "completed", conversation_id, result_obj=report)
    if used_gui:
        await hub.emit_overlay_clear(reason="completed", task_id=task_id)
    if resuming_from_approve:
        await hub.broadcast({
            "type": "execution_complete",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "spoken_summary": spoken_summary,
            "report": report,
        })
    else:
        await hub.broadcast({
            "type": "chat_complete",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "reply": limit_msg,
            "spoken_summary": spoken_summary,
            "origin": origin_client,
        })
    return {"status": "completed", "answer": limit_msg, "report": report}


async def _load_conversation_history(conversation_id: Optional[str], limit: int = 8) -> List[dict]:
    if not conversation_id:
        return []
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT role, content FROM conversation_turns
               WHERE conversation_id = ?
               ORDER BY id DESC LIMIT ?""",
            (conversation_id, limit),
        )
        rows = await cursor.fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    finally:
        await db.close()


async def _record_conversation_turn(
    conversation_id: str, role: str, content: str, task_id: Optional[str] = None
):
    now = datetime.now().isoformat()
    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO conversations (id, title, created_at, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET updated_at = excluded.updated_at""",
            (conversation_id, content[:80], now, now),
        )
        await db.execute(
            """INSERT INTO conversation_turns (conversation_id, task_id, role, content, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (conversation_id, task_id, role, content, now),
        )
        await db.commit()
    finally:
        await db.close()


@router.post("/api/chat")
async def chat(request: ChatRequest):
    """
    Main chat endpoint.
    Takes natural language -> creates plan -> returns plan for approval.
    """
    task_id = request.task_id or str(uuid.uuid4())
    conversation_id = request.conversation_id or str(uuid.uuid4())

    context = {}
    try:
        memories = await deps.memory_store.get_all()
        if memories:
            context["user_preferences"] = memories
    except Exception:
        pass

    history = await _load_conversation_history(request.conversation_id)
    req_mode = (request.mode or "auto").lower()
    intent = "chat" if req_mode == "chat" else (
        "act" if req_mode in ("plan", "react", "gui") else deps.planner.classify_intent(request.message, history=history)
    )

    if req_mode == "gui":
        await _record_conversation_turn(conversation_id, "user", request.message, task_id=task_id)
        chat_handle = run_controller.start_run(task_id, task=asyncio.current_task(), is_gui=True)
        try:
            with run_controller.bind_run(chat_handle):
                gui_res = await _run_gui_loop(
                    task_id=task_id,
                    user_input=request.message,
                    conversation_id=conversation_id,
                    perm_mode=request.permission_mode or "ask_each",
                    run_handle=chat_handle,
                    origin_client="http",
                    context=context or None,
                    history=history or None,
                )
        except asyncio.CancelledError:
            await run_controller.mark_cancelled_in_db(task_id)
            if not chat_handle.cancel_notified:
                chat_handle.cancel_notified = True
                is_takeover = chat_handle.state == "takeover"
                reason = chat_handle.reason or "cancelled"
                if is_takeover:
                    await hub.broadcast({"type": "user_takeover", "task_id": task_id, "reason": reason})
                await hub.broadcast({
                    "type": "cancelled",
                    "task_id": task_id,
                    "reason": reason,
                    "user_takeover": is_takeover,
                })
                await hub.emit_overlay_clear(reason=reason, task_id=task_id)
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "mode": "gui",
                "status": "cancelled",
            }
        finally:
            run_controller.finish_run(task_id)

        if gui_res.get("status") == "error":
            err_msg = gui_res.get("error", "GUI control failed")
            if "Cannot connect to LLM" in err_msg or "LLM error" in err_msg:
                raise HTTPException(status_code=503, detail=err_msg)
            raise HTTPException(status_code=500, detail=err_msg)

        if gui_res.get("status") == "awaiting_approval":
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "mode": "gui",
                "status": "awaiting_approval",
                "auto_approved": False,
                "plan": gui_res.get("plan"),
            }

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "mode": "gui",
            "status": gui_res.get("status", "completed"),
            "reply": gui_res.get("answer", ""),
            "report": gui_res.get("report"),
        }

    if intent == "chat":
        reply_res = await deps.planner.direct_reply(
            request.message,
            context=context or None,
            history=history or None,
        )
        if not reply_res.get("success"):
            err_msg = reply_res.get("error", "Chat failed")
            if "Cannot connect to LLM" in err_msg or "LLM error" in err_msg:
                raise HTTPException(
                    status_code=503,
                    detail=f"LLM Offline: {err_msg}. Please ensure your local LLM server is running.",
                )
            raise HTTPException(status_code=500, detail=err_msg)

        reply = reply_res["reply"]
        now = datetime.now().isoformat()
        plan_stub = {"goal": request.message[:80], "summary": reply, "steps": [], "has_destructive_steps": False, "max_risk_tier": "read_only"}
        db = await get_db()
        try:
            await db.execute(
                """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
                   VALUES (?, ?, ?, 'completed', ?, ?, ?, ?)""",
                (task_id, request.message, plan_stub["goal"], json.dumps(plan_stub), conversation_id, now, now),
            )
            await db.commit()
        finally:
            await db.close()

        await _record_conversation_turn(conversation_id, "user", request.message, task_id=task_id)
        await _record_conversation_turn(conversation_id, "assistant", reply, task_id=task_id)

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "mode": "chat",
            "status": "completed",
            "reply": reply,
            "plan": plan_stub,
            "usage": reply_res.get("usage", {}),
        }

    plan_result = await deps.planner.create_plan(
        request.message,
        context=context or None,
        history=history or None,
    )

    if not plan_result["success"]:
        err_msg = plan_result.get("error", "Planning failed")
        if "Cannot connect to LLM" in err_msg or "LLM error" in err_msg:
            raise HTTPException(
                status_code=503,
                detail=f"LLM Offline: {err_msg}. Please ensure your local LLM server (LM Studio / Ollama) is running.",
            )
        raise HTTPException(status_code=500, detail=err_msg)

    plan = plan_result["plan"]
    now = datetime.now().isoformat()

    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
               VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
            (
                task_id,
                request.message,
                plan.get("goal", ""),
                json.dumps(plan),
                conversation_id,
                now,
                now,
            ),
        )
        await db.commit()
    finally:
        await db.close()

    await _record_conversation_turn(conversation_id, "user", request.message, task_id=task_id)
    await _record_conversation_turn(
        conversation_id,
        "assistant",
        f"Planned goal: {plan.get('goal', '')}. Summary: {plan.get('summary', '')}",
        task_id=task_id,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "mode": "plan",
        "status": "awaiting_approval",
        "auto_approved": (
            request.permission_mode == "allow_session"
            or (
                request.permission_mode == "allow_safe"
                and not plan.get("has_destructive_steps")
                and plan.get("max_risk_tier") == "read_only"
            )
        ),
        "plan": plan,
        "usage": plan_result.get("usage", {}),
    }


@router.post("/api/approve")
async def approve_task(request: ApproveRequest):
    """Approve, execute, and synthesize a planned task."""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM tasks WHERE id = ?", (request.task_id,))
        row = await cursor.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Task not found")

        task = dict(row)
        if task["status"] != "awaiting_approval":
            raise HTTPException(
                status_code=400,
                detail=f"Task is not awaiting approval (status: {task['status']})",
            )

        plan = json.loads(task["plan_json"])
        user_input = task["user_input"]
        conversation_id = task.get("conversation_id")

        await db.execute(
            "UPDATE tasks SET status='executing', updated_at=? WHERE id=? AND status='awaiting_approval'",
            (datetime.now().isoformat(), request.task_id),
        )
        if db.total_changes == 0:
            raise HTTPException(status_code=409, detail="Task was already approved or cancelled")
        await db.commit()
    finally:
        await db.close()

    is_gui = _plan_uses_gui(plan)
    exec_handle = run_controller.start_run(request.task_id, is_gui=is_gui)

    await hub.broadcast({
        "type": "task_executing",
        "task_id": request.task_id,
        "conversation_id": conversation_id,
        "is_gui": is_gui,
    })
    if is_gui:
        await hub.emit_overlay_status(
            "executing",
            plan.get("summary") or plan.get("goal") or "Controlling desktop…",
            task_id=request.task_id,
            active=True,
        )

    async def on_step(index, result):
        await hub.broadcast({
            "type": "step_complete",
            "task_id": request.task_id,
            "step_index": index,
            "result": result,
        })

    try:
        with run_controller.bind_run(exec_handle):
            report = await deps.executor.execute_plan(
                request.task_id, plan, on_step_complete=on_step, run_handle=exec_handle, approved=True
            )

        if report.get("status") == "cancelled":
            if not exec_handle.cancel_notified:
                exec_handle.cancel_notified = True
                is_takeover = bool(report.get("user_takeover"))
                reason = report.get("abort_reason") or "cancelled"
                if is_takeover:
                    await hub.broadcast({"type": "user_takeover", "task_id": request.task_id, "reason": reason})
                await hub.broadcast({
                    "type": "cancelled",
                    "task_id": request.task_id,
                    "reason": reason,
                    "user_takeover": is_takeover,
                })
                await hub.emit_overlay_clear(reason=reason, task_id=request.task_id)
            return {
                "task_id": request.task_id,
                "status": "cancelled",
                "report": report,
            }

        if (plan.get("mode") or "").lower() == "gui":
            gs = plan.get("gui_state") or {}
            obs_list = list(gs.get("observations") or [])
            exec_list = list(gs.get("executed_steps") or [])
            cur_step_idx = int(gs.get("step_index", 0))
            for idx_s, s_res in enumerate(report.get("steps") or []):
                s_args = (plan.get("steps") or [{}])[idx_s].get("args", {}) if idx_s < len(plan.get("steps") or []) else {}
                exec_list.append({**s_res, "step_index": cur_step_idx})
                obs_list.append(
                    _compact_gui_observation(
                        cur_step_idx,
                        s_res.get("tool", ""),
                        s_args,
                        s_res.get("status") == "completed",
                        s_res.get("message", ""),
                        s_res.get("data"),
                    )
                )
            with run_controller.bind_run(exec_handle):
                gui_res = await _run_gui_loop(
                    task_id=request.task_id,
                    user_input=gs.get("user_input") or user_input,
                    conversation_id=gs.get("conversation_id") or conversation_id or "",
                    perm_mode=gs.get("permission_mode") or "ask_each",
                    run_handle=exec_handle,
                    origin_client=gs.get("origin_client") or "http",
                    context=gs.get("context") or None,
                    history=gs.get("history") or None,
                    observations=obs_list,
                    executed_steps=exec_list,
                    start_step_index=cur_step_idx + 1,
                    max_steps=int(gs.get("max_steps", 12)),
                    used_gui=bool(gs.get("used_gui") or is_gui),
                    resuming_from_approve=True,
                )
            return {
                "task_id": request.task_id,
                "status": gui_res.get("status", "completed"),
                "plan": gui_res.get("plan"),
                "report": gui_res.get("report") or report,
                "reply": gui_res.get("answer"),
            }

        synthesis_result = await deps.synthesizer.process(user_input, plan, report)
        synthesis = synthesis_result.get("synthesis", {})
        report["synthesis"] = synthesis
        spoken_summary = normalize_for_speech(
            synthesis.get("summary") or f"Completed {report.get('completed_steps', 0)} steps.",
            max_chars=240,
        )
        report["spoken_summary"] = spoken_summary

        if conversation_id and synthesis.get("summary"):
            await _record_conversation_turn(
                conversation_id, "assistant", synthesis["summary"], task_id=request.task_id
            )

        await hub.broadcast({
            "type": "execution_complete",
            "task_id": request.task_id,
            "conversation_id": conversation_id,
            "spoken_summary": spoken_summary,
            "report": report,
        })
        if is_gui:
            await hub.emit_overlay_clear(reason="completed", task_id=request.task_id)

        return {
            "task_id": request.task_id,
            "status": report["status"],
            "report": report,
        }
    except asyncio.CancelledError:
        await run_controller.mark_cancelled_in_db(request.task_id)
        if not exec_handle.cancel_notified:
            exec_handle.cancel_notified = True
            is_takeover = exec_handle.state == "takeover"
            reason = exec_handle.reason or "cancelled"
            if is_takeover:
                await hub.broadcast({"type": "user_takeover", "task_id": request.task_id, "reason": reason})
            await hub.broadcast({
                "type": "cancelled",
                "task_id": request.task_id,
                "reason": reason,
                "user_takeover": is_takeover,
            })
            await hub.emit_overlay_clear(reason=reason, task_id=request.task_id)
        return {
            "task_id": request.task_id,
            "status": "cancelled",
        }
    finally:
        run_controller.finish_run(request.task_id)


@router.post("/api/reject/{task_id}")
async def reject_task(task_id: str):
    """Reject a planned task."""
    db = await get_db()
    try:
        await db.execute(
            "UPDATE tasks SET status='rejected', updated_at=? WHERE id=?",
            (datetime.now().isoformat(), task_id),
        )
        await db.commit()
    finally:
        await db.close()

    await hub.broadcast({"type": "rejected", "task_id": task_id})
    await hub.emit_overlay_clear(reason="rejected", task_id=task_id)
    return {"task_id": task_id, "status": "rejected"}


@router.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    """Cancel an in-flight planning or execution task."""
    t = _active_tasks.get(task_id)
    cancelled = bool(t and not t.done())
    if t and not t.done():
        t.cancel()
    cancelled_ids = await run_controller.cancel(
        task_id, reason="cancelled", user_takeover=False, mark_notified=True
    )
    await hub.broadcast({"type": "cancelled", "task_id": task_id})
    await hub.emit_overlay_clear(reason="cancelled", task_id=task_id)
    return {"task_id": task_id, "status": "cancelled", "cancelled_in_flight": cancelled or bool(cancelled_ids)}


@router.post("/api/tasks/{task_id}/undo")
async def undo_task(task_id: str):
    """Rollback reversible filesystem actions executed by a task."""
    result = await deps.executor.undo_task(task_id)
    if not result.get("success") and result.get("reverted", 0) == 0:
        raise HTTPException(status_code=400, detail=result.get("message", "Nothing to undo"))
    return result


@router.get("/api/tasks")
async def list_tasks(limit: int = 50, offset: int = 0):
    """Get task history with accurate total row count."""
    db = await get_db()
    try:
        count_cur = await db.execute("SELECT COUNT(*) FROM tasks")
        total = (await count_cur.fetchone())[0]

        cursor = await db.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        rows = await cursor.fetchall()
        tasks = []
        for row in rows:
            task = dict(row)
            task["plan_json"] = json.loads(task["plan_json"]) if task["plan_json"] else None
            task["result_json"] = json.loads(task["result_json"]) if task["result_json"] else None
            tasks.append(task)
        return {"tasks": tasks, "total": total, "limit": limit, "offset": offset}
    finally:
        await db.close()


@router.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    """Get a specific task with its execution details."""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Task not found")

        task = dict(row)
        task["plan_json"] = json.loads(task["plan_json"]) if task["plan_json"] else None
        task["result_json"] = json.loads(task["result_json"]) if task["result_json"] else None

        cursor = await db.execute(
            "SELECT * FROM executions WHERE task_id = ? ORDER BY step_index",
            (task_id,),
        )
        exec_rows = await cursor.fetchall()
        task["executions"] = [dict(r) for r in exec_rows]

        return task
    finally:
        await db.close()


@router.get("/api/conversations/{conversation_id}")
async def get_conversation(conversation_id: str):
    """Get conversation history turns."""
    turns = await _load_conversation_history(conversation_id, limit=50)
    return {"conversation_id": conversation_id, "turns": turns}


# ─── WebSocket for real-time updates & token streaming ─────────────────────────
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket for real-time planning (token streaming), execution updates, and multi-window sync."""
    if is_auth_enabled() and not verify_token(extract_token_from_websocket(websocket)):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    hub.bind_loop()
    client_type = websocket.query_params.get("client", "web")
    await hub.connect(websocket, client_type=client_type)

    try:
        sync_payload = await hub.build_initial_sync(
            conversation_id=websocket.query_params.get("conversation_id") or None
        )
        await hub.send_to(websocket, sync_payload)
    except Exception:
        pass

    try:
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)
            mtype = msg.get("type")

            if mtype == "ping":
                await hub.send_to(websocket, {"type": "pong"})
                continue

            if mtype == "sync_request":
                sync_payload = await hub.build_initial_sync(
                    conversation_id=msg.get("conversation_id") or None
                )
                await hub.send_to(websocket, sync_payload)
                continue

            if mtype == "cancel":
                tid = msg.get("task_id")
                cancelled_ids = await run_controller.cancel(
                    tid, reason="cancelled", user_takeover=False, mark_notified=True
                )
                for c_id in (cancelled_ids or ([tid] if tid else list(_active_tasks.keys()))):
                    t = _active_tasks.get(c_id)
                    if t and not t.done():
                        t.cancel()
                    await hub.broadcast({"type": "cancelled", "task_id": c_id})
                if not cancelled_ids and not tid:
                    await hub.broadcast({"type": "cancelled", "task_id": None})
                await hub.emit_overlay_clear(reason="cancelled", task_id=tid)
                continue

            if mtype == "pause":
                tid = msg.get("task_id")
                h = await run_controller.pause(tid)
                target_id = h.task_id if h else tid
                await hub.broadcast({"type": "paused", "task_id": target_id})
                await hub.emit_overlay_status("paused", "Paused by user", task_id=target_id, active=True)
                continue

            if mtype == "resume":
                tid = msg.get("task_id")
                h = await run_controller.resume(tid)
                target_id = h.task_id if h else tid
                await hub.broadcast({"type": "resumed", "task_id": target_id})
                await hub.emit_overlay_status("executing", "Resumed", task_id=target_id, active=True)
                continue

            if mtype == "redirect":
                tid = msg.get("task_id")
                new_msg = str(msg.get("message") or "").strip()
                if not new_msg:
                    await hub.send_to(websocket, {"type": "error", "message": "Redirect message cannot be empty"})
                    continue
                h = await run_controller.redirect(new_msg, task_id=tid)
                if h:
                    origin_client = msg.get("origin") or client_type
                    await hub.broadcast({
                        "type": "redirected",
                        "task_id": h.task_id,
                        "conversation_id": msg.get("conversation_id"),
                        "message": new_msg,
                        "origin": origin_client,
                    })
                    await hub.emit_overlay_status(
                        "executing",
                        f"Redirecting: {new_msg[:60]}",
                        task_id=h.task_id,
                        active=True,
                    )
                    continue
                # If no active run remains (e.g. run just finished), fall back to normal chat
                mtype = "chat"
                msg["task_id"] = str(uuid.uuid4())

            if mtype == "user_takeover":
                tid = msg.get("task_id")
                cancelled_ids = await run_controller.cancel(
                    tid, reason="user_takeover", user_takeover=True, mark_notified=True
                )
                target_id = cancelled_ids[0] if cancelled_ids else tid
                for c_id in (cancelled_ids or ([tid] if tid else [])):
                    t = _active_tasks.get(c_id)
                    if t and not t.done():
                        t.cancel()
                await hub.broadcast({"type": "user_takeover", "task_id": target_id, "reason": "user_takeover"})
                await hub.broadcast({"type": "cancelled", "task_id": target_id, "user_takeover": True})
                await hub.emit_overlay_clear(reason="user_takeover", task_id=target_id)
                continue

            if mtype == "chat":
                task_id = msg.get("task_id") or str(uuid.uuid4())
                conversation_id = msg.get("conversation_id") or str(uuid.uuid4())
                req_mode = (msg.get("mode") or "auto").lower()
                perm_mode = msg.get("permission_mode") or "ask_each"
                origin_client = msg.get("origin") or client_type

                # Broadcast user message to peer windows (e.g. Companion -> Main or Main -> Companion)
                await hub.broadcast(
                    {
                        "type": "user_message",
                        "task_id": task_id,
                        "conversation_id": conversation_id,
                        "message": msg["message"],
                        "origin": origin_client,
                    },
                    exclude=websocket,
                )

                context = {}
                try:
                    memories = await deps.memory_store.get_all()
                    if memories:
                        context["user_preferences"] = memories
                except Exception:
                    pass

                history = await _load_conversation_history(msg.get("conversation_id"))
                intent = "chat" if req_mode == "chat" else (
                    "act" if req_mode in ("plan", "react", "gui") else deps.planner.classify_intent(msg["message"], history=history)
                )

                chat_handle = run_controller.start_run(task_id, is_gui=(req_mode == "gui"))

                async def _handle_chat_msg():
                    if req_mode == "gui":
                        await _record_conversation_turn(conversation_id, "user", msg["message"], task_id=task_id)
                        await _run_gui_loop(
                            task_id=task_id,
                            user_input=msg["message"],
                            conversation_id=conversation_id,
                            perm_mode=perm_mode,
                            run_handle=chat_handle,
                            origin_client=origin_client,
                            context=context or None,
                            history=history or None,
                            used_gui=False,
                            resuming_from_approve=False,
                        )
                        return
                    if intent == "chat":
                        async def on_chat_token(token: str):
                            await hub.broadcast({
                                "type": "chat_token",
                                "task_id": task_id,
                                "conversation_id": conversation_id,
                                "content": token,
                            })

                        reply_res = await deps.planner.direct_reply(
                            msg["message"],
                            context=context or None,
                            history=history or None,
                            on_token=on_chat_token if msg.get("stream", True) else None,
                        )
                        if not reply_res.get("success"):
                            await hub.broadcast({
                                "type": "error",
                                "task_id": task_id,
                                "message": reply_res.get("error", "Chat failed"),
                            })
                            return
                        reply = reply_res["reply"]
                        await _record_conversation_turn(conversation_id, "user", msg["message"], task_id=task_id)
                        await _record_conversation_turn(conversation_id, "assistant", reply, task_id=task_id)
                        await hub.broadcast({
                            "type": "chat_complete",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "reply": reply,
                            "spoken_summary": normalize_for_speech(reply, max_chars=360),
                            "origin": origin_client,
                        })
                        return

                    if req_mode == "react":
                        from tools.base import RISK_READ_ONLY, registry as _reg
                        observations = []
                        used_gui = False
                        await _record_conversation_turn(conversation_id, "user", msg["message"], task_id=task_id)
                        for step_idx in range(8):
                            if chat_handle.input_pause.is_set() and not (
                                chat_handle.cancel_event.is_set() or chat_handle.input_abort.is_set()
                            ):
                                await chat_handle.resumed_event.wait()
                            if chat_handle.cancel_event.is_set() or chat_handle.input_abort.is_set():
                                raise asyncio.CancelledError()

                            await hub.broadcast({
                                "type": "status",
                                "task_id": task_id,
                                "conversation_id": conversation_id,
                                "message": f"ReAct step {step_idx + 1}: reasoning…",
                            })
                            step_res = await deps.planner.react_step(
                                msg["message"], observations, context=context or None, history=history or None
                            )
                            if not step_res.get("success"):
                                if used_gui:
                                    await hub.emit_overlay_clear(reason="error", task_id=task_id)
                                await hub.broadcast({"type": "error", "task_id": task_id, "message": step_res.get("error", "ReAct failed")})
                                return
                            dec = step_res["decision"]
                            if dec.get("action") == "final":
                                ans = dec.get("answer", "")
                                await _record_conversation_turn(conversation_id, "assistant", ans, task_id=task_id)
                                if used_gui:
                                    await hub.emit_overlay_clear(reason="completed", task_id=task_id)
                                await hub.broadcast({
                                    "type": "chat_complete",
                                    "task_id": task_id,
                                    "conversation_id": conversation_id,
                                    "reply": ans,
                                    "spoken_summary": normalize_for_speech(ans, max_chars=360),
                                    "origin": origin_client,
                                })
                                return
                            tname = dec.get("tool", "")
                            targs = dec.get("args") or {}
                            tier = _reg.get_risk_tier(tname)
                            if tier != RISK_READ_ONLY and perm_mode != "allow_session":
                                if used_gui:
                                    await hub.emit_overlay_clear(reason="awaiting_approval", task_id=task_id)
                                plan = deps.planner._validate_plan({
                                    "goal": msg["message"][:80],
                                    "summary": dec.get("thought") or f"Execute {tname}",
                                    "steps": [{"step_index": 0, "tool": tname, "description": dec.get("thought", tname), "args": targs}],
                                })
                                now = datetime.now().isoformat()
                                db = await get_db()
                                try:
                                    await db.execute(
                                        """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
                                           VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
                                        (task_id, msg["message"], plan["goal"], json.dumps(plan), conversation_id, now, now),
                                    )
                                    await db.commit()
                                finally:
                                    await db.close()
                                spoken_prompt = _build_permission_spoken_prompt(plan)
                                await hub.broadcast({
                                    "type": "plan",
                                    "task_id": task_id,
                                    "conversation_id": conversation_id,
                                    "plan": plan,
                                    "auto_approved": False,
                                    "spoken_prompt": spoken_prompt,
                                    "origin": origin_client,
                                })
                                await hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
                                return
                            paths = deps.executor._extract_paths_from_args(tname, targs)
                            if paths:
                                pol = deps.policy_engine.validate_action(tname, paths)
                                if not pol["allowed"]:
                                    observations.append({"step": step_idx, "tool": tname, "error": pol["reason"]})
                                    continue
                            tool_obj = _reg.get(tname)
                            if not tool_obj:
                                observations.append({"step": step_idx, "tool": tname, "error": f"Unknown tool: {tname}"})
                                continue
                            if tname in _GUI_CONTROL_TOOLS:
                                used_gui = True
                            with run_controller.bind_run(chat_handle):
                                res = await asyncio.wait_for(tool_obj.execute(targs), timeout=60.0)
                            if isinstance(res.data, dict) and res.data.get("aborted"):
                                chat_handle.reason = res.data.get("reason") or "cancelled"
                                if res.data.get("user_takeover"):
                                    chat_handle.state = "takeover"
                                raise asyncio.CancelledError()
                            obs = {"step": step_idx, "tool": tname, "success": res.success, "message": res.message, "data": res.data}
                            observations.append(obs)
                            await hub.broadcast({
                                "type": "step_complete",
                                "task_id": task_id,
                                "step_index": step_idx,
                                "result": {"step_index": step_idx, "tool": tname, "status": "completed" if res.success else "failed", "message": res.message, "data": res.data},
                            })
                        if used_gui:
                            await hub.emit_overlay_clear(reason="completed", task_id=task_id)
                        await hub.broadcast({
                            "type": "chat_complete",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "reply": "Reached ReAct step budget. Please review the observations above.",
                            "spoken_summary": "I reached the step limit. Please check the thread details.",
                            "origin": origin_client,
                        })
                        return

                    # Standard Plan -> Approve -> Execute
                    await hub.broadcast({
                        "type": "status",
                        "task_id": task_id,
                        "conversation_id": conversation_id,
                        "message": "Selecting relevant tools and drafting plan…",
                    })

                    async def on_token(token: str):
                        await hub.broadcast({
                            "type": "token",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "content": token,
                        })

                    plan_result = await deps.planner.create_plan(
                        msg["message"],
                        context=context or None,
                        history=history or None,
                        on_token=on_token if msg.get("stream", True) else None,
                    )

                    if plan_result["success"]:
                        plan = plan_result["plan"]
                        now = datetime.now().isoformat()
                        db = await get_db()
                        try:
                            await db.execute(
                                """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
                                   VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
                                (
                                    task_id,
                                    msg["message"],
                                    plan.get("goal", ""),
                                    json.dumps(plan),
                                    conversation_id,
                                    now,
                                    now,
                                ),
                            )
                            await db.commit()
                        finally:
                            await db.close()

                        await _record_conversation_turn(conversation_id, "user", msg["message"], task_id=task_id)
                        await _record_conversation_turn(
                            conversation_id,
                            "assistant",
                            f"Planned goal: {plan.get('goal', '')}. Summary: {plan.get('summary', '')}",
                            task_id=task_id,
                        )

                        backend_auto_approve = (
                            perm_mode == "allow_session"
                            or (
                                perm_mode == "allow_safe"
                                and not plan.get("has_destructive_steps")
                                and plan.get("max_risk_tier") == "read_only"
                            )
                        )
                        spoken_prompt = _build_permission_spoken_prompt(plan)
                        await hub.broadcast({
                            "type": "plan",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "plan": plan,
                            "auto_approved": backend_auto_approve,
                            "spoken_prompt": spoken_prompt,
                            "origin": origin_client,
                        })
                        if not backend_auto_approve:
                            await hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
                    else:
                        await hub.broadcast({
                            "type": "error",
                            "task_id": task_id,
                            "message": plan_result.get("error", "Planning failed"),
                        })

                async def _run_chat_task():
                    try:
                        with run_controller.bind_run(chat_handle):
                            await _handle_chat_msg()
                    except asyncio.CancelledError:
                        await run_controller.mark_cancelled_in_db(task_id)
                        if not chat_handle.cancel_notified:
                            chat_handle.cancel_notified = True
                            if chat_handle.state == "takeover":
                                await hub.broadcast({
                                    "type": "user_takeover",
                                    "task_id": task_id,
                                    "reason": chat_handle.reason or "user_takeover",
                                })
                            await hub.broadcast({
                                "type": "cancelled",
                                "task_id": task_id,
                                "reason": chat_handle.reason or "cancelled",
                                "user_takeover": chat_handle.state == "takeover",
                            })
                            await hub.emit_overlay_clear(reason=chat_handle.reason or "cancelled", task_id=task_id)
                    except Exception as exc:
                        await hub.broadcast({"type": "error", "task_id": task_id, "message": str(exc)})
                        await hub.emit_overlay_clear(reason="error", task_id=task_id)
                    finally:
                        run_controller.finish_run(task_id)
                        _active_tasks.pop(task_id, None)

                bg = asyncio.create_task(_run_chat_task())
                run_controller.attach_task(task_id, bg)
                _active_tasks[task_id] = bg

            elif mtype == "approve":
                task_id = msg["task_id"]
                db = await get_db()
                try:
                    cursor = await db.execute(
                        "SELECT plan_json, user_input, status, conversation_id FROM tasks WHERE id = ?",
                        (task_id,),
                    )
                    row = await cursor.fetchone()
                    if not row:
                        await hub.send_to(websocket, {"type": "error", "message": "Task not found"})
                        continue
                    if row["status"] != "awaiting_approval":
                        await hub.send_to(websocket, {
                            "type": "error",
                            "message": f"Task is not awaiting approval (status: {row['status']})",
                        })
                        continue
                    plan = json.loads(row["plan_json"])
                    user_input = row["user_input"]
                    conversation_id = row["conversation_id"]
                    await db.execute(
                        "UPDATE tasks SET status='executing', updated_at=? WHERE id=? AND status='awaiting_approval'",
                        (datetime.now().isoformat(), task_id),
                    )
                    if db.total_changes == 0:
                        await hub.send_to(websocket, {"type": "error", "message": "Task already claimed"})
                        continue
                    await db.commit()
                finally:
                    await db.close()

                is_gui = _plan_uses_gui(plan)
                exec_handle = run_controller.start_run(task_id, is_gui=is_gui)

                async def _run_approve_task():
                    try:
                        await hub.broadcast({
                            "type": "task_executing",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "is_gui": is_gui,
                        })
                        if is_gui:
                            await hub.emit_overlay_status(
                                "executing",
                                plan.get("summary") or plan.get("goal") or "Controlling desktop…",
                                task_id=task_id,
                                active=True,
                            )

                        async def on_step(index, result):
                            await hub.broadcast({
                                "type": "step_complete",
                                "task_id": task_id,
                                "step_index": index,
                                "result": result,
                            })

                        with run_controller.bind_run(exec_handle):
                            report = await deps.executor.execute_plan(
                                task_id, plan, on_step_complete=on_step, run_handle=exec_handle, approved=True
                            )

                        if report.get("status") == "cancelled":
                            if not exec_handle.cancel_notified:
                                exec_handle.cancel_notified = True
                                is_takeover = bool(report.get("user_takeover"))
                                reason = report.get("abort_reason") or "cancelled"
                                if is_takeover:
                                    await hub.broadcast({
                                        "type": "user_takeover",
                                        "task_id": task_id,
                                        "reason": reason,
                                    })
                                await hub.broadcast({
                                    "type": "cancelled",
                                    "task_id": task_id,
                                    "reason": reason,
                                    "user_takeover": is_takeover,
                                })
                                await hub.emit_overlay_clear(reason=reason, task_id=task_id)
                            return

                        if (plan.get("mode") or "").lower() == "gui":
                            gs = plan.get("gui_state") or {}
                            obs_list = list(gs.get("observations") or [])
                            exec_list = list(gs.get("executed_steps") or [])
                            cur_step_idx = int(gs.get("step_index", 0))
                            for idx_s, s_res in enumerate(report.get("steps") or []):
                                s_args = (plan.get("steps") or [{}])[idx_s].get("args", {}) if idx_s < len(plan.get("steps") or []) else {}
                                exec_list.append({**s_res, "step_index": cur_step_idx})
                                obs_list.append(
                                    _compact_gui_observation(
                                        cur_step_idx,
                                        s_res.get("tool", ""),
                                        s_args,
                                        s_res.get("status") == "completed",
                                        s_res.get("message", ""),
                                        s_res.get("data"),
                                    )
                                )
                            with run_controller.bind_run(exec_handle):
                                await _run_gui_loop(
                                    task_id=task_id,
                                    user_input=gs.get("user_input") or user_input,
                                    conversation_id=gs.get("conversation_id") or conversation_id or "",
                                    perm_mode=gs.get("permission_mode") or "ask_each",
                                    run_handle=exec_handle,
                                    origin_client=gs.get("origin_client") or "web",
                                    context=gs.get("context") or None,
                                    history=gs.get("history") or None,
                                    observations=obs_list,
                                    executed_steps=exec_list,
                                    start_step_index=cur_step_idx + 1,
                                    max_steps=int(gs.get("max_steps", 12)),
                                    used_gui=bool(gs.get("used_gui") or is_gui),
                                    resuming_from_approve=True,
                                )
                            return

                        synthesis_result = await deps.synthesizer.process(user_input, plan, report)
                        synthesis = synthesis_result.get("synthesis", {})
                        report["synthesis"] = synthesis
                        spoken_summary = normalize_for_speech(
                            synthesis.get("summary") or f"Completed {report.get('completed_steps', 0)} steps.",
                            max_chars=240,
                        )
                        report["spoken_summary"] = spoken_summary

                        if conversation_id and synthesis.get("summary"):
                            await _record_conversation_turn(
                                conversation_id, "assistant", synthesis["summary"], task_id=task_id
                            )

                        await hub.broadcast({
                            "type": "execution_complete",
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "spoken_summary": spoken_summary,
                            "report": report,
                        })
                        if is_gui:
                            await hub.emit_overlay_clear(reason="completed", task_id=task_id)
                    except asyncio.CancelledError:
                        await run_controller.mark_cancelled_in_db(task_id)
                        if not exec_handle.cancel_notified:
                            exec_handle.cancel_notified = True
                            if exec_handle.state == "takeover":
                                await hub.broadcast({
                                    "type": "user_takeover",
                                    "task_id": task_id,
                                    "reason": exec_handle.reason or "user_takeover",
                                })
                            await hub.broadcast({
                                "type": "cancelled",
                                "task_id": task_id,
                                "reason": exec_handle.reason or "cancelled",
                                "user_takeover": exec_handle.state == "takeover",
                            })
                            await hub.emit_overlay_clear(reason=exec_handle.reason or "cancelled", task_id=task_id)
                    except Exception as exc:
                        await hub.broadcast({"type": "error", "task_id": task_id, "message": str(exc)})
                        await hub.emit_overlay_clear(reason="error", task_id=task_id)
                    finally:
                        run_controller.finish_run(task_id)
                        _active_tasks.pop(task_id, None)

                bg = asyncio.create_task(_run_approve_task())
                run_controller.attach_task(task_id, bg)
                _active_tasks[task_id] = bg

            elif mtype == "reject":
                task_id = msg["task_id"]
                db = await get_db()
                try:
                    await db.execute(
                        "UPDATE tasks SET status='rejected', updated_at=? WHERE id=?",
                        (datetime.now().isoformat(), task_id),
                    )
                    await db.commit()
                finally:
                    await db.close()
                await hub.broadcast({"type": "rejected", "task_id": task_id})
                await hub.emit_overlay_clear(reason="rejected", task_id=task_id)

    except WebSocketDisconnect:
        await hub.disconnect(websocket)
    except Exception:
        await hub.disconnect(websocket)


# ─── Interactive Terminal (PTY) ────────────────────────────────────────────────
@router.websocket("/ws/terminal")
async def terminal_websocket(websocket: WebSocket):
    """Real interactive shell over WebSocket, backed by a pseudo-terminal (PTY)."""
    if is_auth_enabled() and not verify_token(extract_token_from_websocket(websocket)):
        await websocket.close(code=4401)
        return
    await websocket.accept()

    try:
        from terminal.pty_session import PtySession
    except ImportError:
        await websocket.send_json(
            {"type": "error", "message": "Interactive terminal is not supported on this platform"}
        )
        await websocket.close()
        return

    session = PtySession(cwd=os.path.expanduser("~"))
    try:
        session.spawn()
    except Exception as e:
        await websocket.send_json({"type": "error", "message": f"Failed to start shell: {e}"})
        await websocket.close()
        return

    loop = asyncio.get_event_loop()
    output_queue: asyncio.Queue = asyncio.Queue()

    def on_readable():
        try:
            data = os.read(session.fd, 65536)
        except OSError:
            data = b""
        if data:
            output_queue.put_nowait(data)
        else:
            try:
                loop.remove_reader(session.fd)
            except Exception:
                pass
            output_queue.put_nowait(None)

    loop.add_reader(session.fd, on_readable)

    async def sender_loop():
        while True:
            data = await output_queue.get()
            if data is None:
                await websocket.send_json({"type": "exit"})
                break
            await websocket.send_json({"type": "output", "data": data.decode(errors="replace")})

    sender_task = asyncio.create_task(sender_loop())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            mtype = payload.get("type")
            if mtype == "input":
                session.write(payload.get("data", "").encode())
            elif mtype == "resize":
                session.resize(int(payload.get("rows", 24)), int(payload.get("cols", 80)))
    except WebSocketDisconnect:
        pass
    finally:
        try:
            loop.remove_reader(session.fd)
        except Exception:
            pass
        sender_task.cancel()
        session.close()
