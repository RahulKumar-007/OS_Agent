"""
Closed-loop GUI observe -> decide -> act -> verify runner with suspend/resume across approvals.
"""
import asyncio
import os
from typing import Optional

from agent.run_controller import run_controller
from api.chat.helpers import (
    _build_permission_spoken_prompt,
    _capture_gui_desktop_state,
    _compact_gui_observation,
    _facade,
    _record_conversation_turn,
    _resolve_target_node_from_state,
    _upsert_gui_task,
)
from api.chat.schemas import _GUI_CONTROL_TOOLS
from api.deps import deps
from api.event_hub import hub
from tools.base import RISK_DESTRUCTIVE, RISK_READ_ONLY, RISK_SYSTEM_MUTATION
from voice.neural_tts import normalize_for_speech


async def _resolve_highlight_bounds(
    tname: str,
    targs: dict,
    target_node: Optional[dict],
    desktop_state: dict,
    llm_client,
) -> Optional[dict]:
    """Resolve screen bounds for the overlay highlight on a pending GUI approval."""
    if isinstance(target_node, dict) and isinstance(target_node.get("bounds"), dict):
        tb = target_node["bounds"]
        if int(tb.get("w") or 0) > 0 and int(tb.get("h") or 0) > 0:
            return {
                "x": int(tb.get("x") or 0),
                "y": int(tb.get("y") or 0),
                "w": int(tb["w"]),
                "h": int(tb["h"]),
            }
    if targs.get("x") is not None and targs.get("y") is not None:
        try:
            px, py = int(float(targs["x"])), int(float(targs["y"]))
            return {"x": px - 22, "y": py - 22, "w": 44, "h": 44}
        except (TypeError, ValueError):
            return None
    if (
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
                    llm_client,
                    window_title=str(targs.get("window_title") or ""),
                ),
                timeout=15.0,
            )
            if v_pre.get("ok") and isinstance(v_pre.get("bounds"), dict):
                vb = v_pre["bounds"]
                return {
                    "x": int(vb.get("x") or 0),
                    "y": int(vb.get("y") or 0),
                    "w": int(vb.get("w") or 44),
                    "h": int(vb.get("h") or 32),
                }
        except Exception:
            return None
    return None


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
    from tools.base import registry as _reg

    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    capture_state = _facade("_capture_gui_desktop_state", _capture_gui_desktop_state)
    upsert_task = _facade("_upsert_gui_task", _upsert_gui_task)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    resolve_target = _facade("_resolve_target_node_from_state", _resolve_target_node_from_state)
    compact_obs = _facade("_compact_gui_observation", _compact_gui_observation)
    build_prompt = _facade("_build_permission_spoken_prompt", _build_permission_spoken_prompt)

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
            await record_turn(conversation_id, "user", redir, task_id=task_id)
        obs_list.append({
            "step": cur_step,
            "tool": "user_redirect",
            "args": {"instruction": redir},
            "success": True,
            "message": f"User redirected goal: {redir}",
        })
        await _hub.broadcast({
            "type": "status",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": f"Redirected: {redir}",
        })
        return True

    if not resuming_from_approve:
        used_gui = True
        await _hub.broadcast({
            "type": "task_executing",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "is_gui": True,
        })
        await _hub.emit_overlay_status(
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

        await _hub.broadcast({
            "type": "status",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": f"GUI step {step_idx + 1}: observing desktop…",
        })

        desktop_state = await capture_state()
        step_res = await _deps.planner.gui_step(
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
            await upsert_task(
                task_id,
                current_goal,
                current_goal[:80],
                "failed",
                conversation_id,
                result_obj={"task_id": task_id, "status": "failed", "error": err_msg, "steps": exec_list},
            )
            if used_gui:
                await _hub.emit_overlay_clear(reason="error", task_id=task_id)
            await _hub.broadcast({"type": "error", "task_id": task_id, "message": err_msg})
            return {"status": "error", "error": err_msg}

        dec = step_res["decision"]
        if dec.get("action") == "final":
            ans = str(dec.get("answer") or "Completed GUI task.")
            if conversation_id:
                await record_turn(conversation_id, "assistant", ans, task_id=task_id)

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
            await upsert_task(
                task_id,
                current_goal,
                current_goal[:80],
                "completed",
                conversation_id,
                result_obj=report,
            )
            if used_gui:
                await _hub.emit_overlay_clear(reason="completed", task_id=task_id)
            if resuming_from_approve:
                await _hub.broadcast({
                    "type": "execution_complete",
                    "task_id": task_id,
                    "conversation_id": conversation_id,
                    "spoken_summary": spoken_summary,
                    "report": report,
                })
            else:
                await _hub.broadcast({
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
        target_node = resolve_target(tname, targs, desktop_state, obs_list=obs_list)
        gui_pol = (
            _deps.policy_engine.validate_gui_action(
                tname,
                targs,
                active_window=active_window,
                target_node=target_node,
            )
            if hasattr(_deps.policy_engine, "validate_gui_action")
            else {"allowed": True, "requires_approval": False, "risk_level": "safe", "category": "safe", "reason": ""}
        )
        # Overlapped bounded decider risk check
        try:
            from agent.decider import BoundedDecider

            _decider = BoundedDecider(
                getattr(_deps, "llm_client", None),
                mode=os.environ.get("AEGIS_DECIDER_MODE", "heuristic"),
            )
            _risk_res = await _decider.is_risky(
                tname,
                targs,
                active_window=active_window,
                target_node=target_node,
            )
            if _risk_res.answer and not gui_pol.get("requires_approval") and gui_pol.get("category") != "safe_read":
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
            hl_bounds = await _resolve_highlight_bounds(
                tname, targs, target_node, desktop_state, _deps.llm_client
            )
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
                await _hub.emit_overlay_status(
                    "paused",
                    f"Review required: {review_reason}",
                    task_id=task_id,
                    active=True,
                )
                await _hub.emit_overlay_highlight(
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
                await _hub.emit_overlay_clear(reason="awaiting_approval", task_id=task_id)

            plan = _deps.planner._validate_plan({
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
            await upsert_task(
                task_id,
                current_goal,
                plan["goal"],
                "awaiting_approval",
                conversation_id,
                plan=plan,
            )
            spoken_prompt = build_prompt(plan)
            await _hub.broadcast({
                "type": "plan",
                "task_id": task_id,
                "conversation_id": conversation_id,
                "plan": plan,
                "auto_approved": False,
                "spoken_prompt": spoken_prompt,
                "origin": origin_client,
            })
            await _hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
            return {"status": "awaiting_approval", "plan": plan}

        paths = _deps.executor._extract_paths_from_args(tname, targs)
        if paths:
            pol = _deps.policy_engine.validate_action(tname, paths)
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

        with _rc.bind_run(run_handle):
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
        obs_list.append(compact_obs(step_idx, tname, targs, res.success, res.message, res.data))
        await _hub.broadcast({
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
        await record_turn(conversation_id, "assistant", limit_msg, task_id=task_id)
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
    await upsert_task(task_id, current_goal, current_goal[:80], "completed", conversation_id, result_obj=report)
    if used_gui:
        await _hub.emit_overlay_clear(reason="completed", task_id=task_id)
    if resuming_from_approve:
        await _hub.broadcast({
            "type": "execution_complete",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "spoken_summary": spoken_summary,
            "report": report,
        })
    else:
        await _hub.broadcast({
            "type": "chat_complete",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "reply": limit_msg,
            "spoken_summary": spoken_summary,
            "origin": origin_client,
        })
    return {"status": "completed", "answer": limit_msg, "report": report}


async def _resume_gui_after_approve(
    *,
    task_id: str,
    plan: dict,
    report: dict,
    user_input: str,
    conversation_id: Optional[str],
    exec_handle,
    is_gui: bool,
    default_origin: str,
) -> dict:
    """Resume the closed-loop GUI runner after an approved GUI action step completes."""
    gs = plan.get("gui_state") or {}
    obs_list = list(gs.get("observations") or [])
    exec_list = list(gs.get("executed_steps") or [])
    cur_step_idx = int(gs.get("step_index", 0))
    plan_steps = plan.get("steps") or []
    compact_obs = _facade("_compact_gui_observation", _compact_gui_observation)
    run_gui = _facade("_run_gui_loop", _run_gui_loop)
    _rc = _facade("run_controller", run_controller)

    for idx_s, s_res in enumerate(report.get("steps") or []):
        s_args = plan_steps[idx_s].get("args", {}) if idx_s < len(plan_steps) else {}
        exec_list.append({**s_res, "step_index": cur_step_idx})
        obs_list.append(
            compact_obs(
                cur_step_idx,
                s_res.get("tool", ""),
                s_args,
                s_res.get("status") == "completed",
                s_res.get("message", ""),
                s_res.get("data"),
            )
        )

    with _rc.bind_run(exec_handle):
        return await run_gui(
            task_id=task_id,
            user_input=gs.get("user_input") or user_input,
            conversation_id=gs.get("conversation_id") or conversation_id or "",
            perm_mode=gs.get("permission_mode") or "ask_each",
            run_handle=exec_handle,
            origin_client=gs.get("origin_client") or default_origin,
            context=gs.get("context") or None,
            history=gs.get("history") or None,
            observations=obs_list,
            executed_steps=exec_list,
            start_step_index=cur_step_idx + 1,
            max_steps=int(gs.get("max_steps", 12)),
            used_gui=bool(gs.get("used_gui") or is_gui),
            resuming_from_approve=True,
        )
