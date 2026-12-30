"""
WebSocket endpoint (/ws) for real-time planning (token streaming), execution updates,
run control (cancel/pause/resume/redirect/takeover), and multi-window sync.
"""
import asyncio
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agent.run_controller import run_controller
from api.chat.execution import _execute_approved_plan
from api.chat.gui_loop import _run_gui_loop
from api.chat.helpers import (
    _build_permission_spoken_prompt,
    _facade,
    _load_conversation_history,
    _load_user_context,
    _notify_run_cancelled,
    _plan_uses_gui,
    _record_conversation_turn,
    _save_planned_task,
    _try_execute_fast_path,
    is_plan_auto_safe,
    is_step_auto_safe,
)
from api.chat.schemas import _GUI_CONTROL_TOOLS, _active_tasks
from api.deps import deps
from api.event_hub import hub
from auth import extract_token_from_websocket, is_auth_enabled, verify_token
from database.models import get_db
from tools.base import RISK_READ_ONLY
from voice.neural_tts import normalize_for_speech

router = APIRouter()


async def _handle_ws_cancel(msg: dict) -> None:
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    tid = msg.get("task_id")
    cancelled_ids = await _rc.cancel(
        tid, reason="cancelled", user_takeover=False, mark_notified=True
    )
    for c_id in (cancelled_ids or ([tid] if tid else list(_active_tasks.keys()))):
        t = _active_tasks.get(c_id)
        if t and not t.done():
            t.cancel()
        await _hub.broadcast({"type": "cancelled", "task_id": c_id})
    if not cancelled_ids and not tid:
        await _hub.broadcast({"type": "cancelled", "task_id": None})
    await _hub.emit_overlay_clear(reason="cancelled", task_id=tid)


async def _handle_ws_pause(msg: dict) -> None:
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    tid = msg.get("task_id")
    h = await _rc.pause(tid)
    target_id = h.task_id if h else tid
    await _hub.broadcast({"type": "paused", "task_id": target_id})
    await _hub.emit_overlay_status("paused", "Paused by user", task_id=target_id, active=True)


async def _handle_ws_resume(msg: dict) -> None:
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    tid = msg.get("task_id")
    h = await _rc.resume(tid)
    target_id = h.task_id if h else tid
    await _hub.broadcast({"type": "resumed", "task_id": target_id})
    await _hub.emit_overlay_status("executing", "Resumed", task_id=target_id, active=True)


async def _handle_ws_redirect(websocket: WebSocket, msg: dict, client_type: str) -> bool:
    """Handle mid-run redirect. Returns True if handled, False to fall back to a new chat run."""
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    tid = msg.get("task_id")
    new_msg = str(msg.get("message") or "").strip()
    if not new_msg:
        await _hub.send_to(websocket, {"type": "error", "message": "Redirect message cannot be empty"})
        return True
    h = await _rc.redirect(new_msg, task_id=tid)
    if h:
        origin_client = msg.get("origin") or client_type
        await _hub.broadcast({
            "type": "redirected",
            "task_id": h.task_id,
            "conversation_id": msg.get("conversation_id"),
            "message": new_msg,
            "origin": origin_client,
        })
        await _hub.emit_overlay_status(
            "executing",
            f"Redirecting: {new_msg[:60]}",
            task_id=h.task_id,
            active=True,
        )
        return True
    return False


async def _handle_ws_user_takeover(msg: dict) -> None:
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    tid = msg.get("task_id")
    cancelled_ids = await _rc.cancel(
        tid, reason="user_takeover", user_takeover=True, mark_notified=True
    )
    target_id = cancelled_ids[0] if cancelled_ids else tid
    for c_id in (cancelled_ids or ([tid] if tid else [])):
        t = _active_tasks.get(c_id)
        if t and not t.done():
            t.cancel()
    await _hub.broadcast({"type": "user_takeover", "task_id": target_id, "reason": "user_takeover"})
    await _hub.broadcast({"type": "cancelled", "task_id": target_id, "user_takeover": True})
    await _hub.emit_overlay_clear(reason="user_takeover", task_id=target_id)


async def _run_ws_react_loop(
    *,
    task_id: str,
    user_message: str,
    conversation_id: str,
    perm_mode: str,
    origin_client: str,
    chat_handle,
    context: dict,
    history: list,
) -> None:
    from tools.base import registry as _reg

    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    _get_db = _facade("get_db", get_db)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    build_prompt = _facade("_build_permission_spoken_prompt", _build_permission_spoken_prompt)

    observations = []
    used_gui = False
    await record_turn(conversation_id, "user", user_message, task_id=task_id)

    for step_idx in range(8):
        if chat_handle.input_pause.is_set() and not (
            chat_handle.cancel_event.is_set() or chat_handle.input_abort.is_set()
        ):
            await chat_handle.resumed_event.wait()
        if chat_handle.cancel_event.is_set() or chat_handle.input_abort.is_set():
            raise asyncio.CancelledError()

        await _hub.broadcast({
            "type": "status",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": f"ReAct step {step_idx + 1}: reasoning…",
        })
        step_res = await _deps.planner.react_step(
            user_message, observations, context=context or None, history=history or None
        )
        if not step_res.get("success"):
            if used_gui:
                await _hub.emit_overlay_clear(reason="error", task_id=task_id)
            await _hub.broadcast({"type": "error", "task_id": task_id, "message": step_res.get("error", "ReAct failed")})
            return

        dec = step_res["decision"]
        if dec.get("action") == "final":
            ans = dec.get("answer", "")
            await record_turn(conversation_id, "assistant", ans, task_id=task_id)
            if used_gui:
                await _hub.emit_overlay_clear(reason="completed", task_id=task_id)
            await _hub.broadcast({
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
        step_auto_safe = (
            perm_mode == "allow_session"
            or (perm_mode == "allow_safe" and is_step_auto_safe(tname, targs, _deps.policy_engine))
        )
        if not step_auto_safe:
            if used_gui:
                await _hub.emit_overlay_clear(reason="awaiting_approval", task_id=task_id)
            plan = _deps.planner._validate_plan({
                "goal": user_message[:80],
                "summary": dec.get("thought") or f"Execute {tname}",
                "steps": [{"step_index": 0, "tool": tname, "description": dec.get("thought", tname), "args": targs}],
            })
            now = datetime.now().isoformat()
            db = await _get_db()
            try:
                await db.execute(
                    """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
                       VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
                    (task_id, user_message, plan["goal"], json.dumps(plan), conversation_id, now, now),
                )
                await db.commit()
            finally:
                await db.close()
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
            return

        paths = _deps.executor._extract_paths_from_args(tname, targs)
        if paths:
            pol = _deps.policy_engine.validate_action(tname, paths)
            if not pol["allowed"]:
                observations.append({"step": step_idx, "tool": tname, "error": pol["reason"]})
                continue
        tool_obj = _reg.get(tname)
        if not tool_obj:
            observations.append({"step": step_idx, "tool": tname, "error": f"Unknown tool: {tname}"})
            continue
        if tname in _GUI_CONTROL_TOOLS:
            used_gui = True
        with _rc.bind_run(chat_handle):
            res = await asyncio.wait_for(tool_obj.execute(targs), timeout=60.0)
        if isinstance(res.data, dict) and res.data.get("aborted"):
            chat_handle.reason = res.data.get("reason") or "cancelled"
            if res.data.get("user_takeover"):
                chat_handle.state = "takeover"
            raise asyncio.CancelledError()
        obs = {"step": step_idx, "tool": tname, "success": res.success, "message": res.message, "data": res.data}
        observations.append(obs)
        await _hub.broadcast({
            "type": "step_complete",
            "task_id": task_id,
            "step_index": step_idx,
            "result": {"step_index": step_idx, "tool": tname, "status": "completed" if res.success else "failed", "message": res.message, "data": res.data},
        })

    if used_gui:
        await _hub.emit_overlay_clear(reason="completed", task_id=task_id)
    await _hub.broadcast({
        "type": "chat_complete",
        "task_id": task_id,
        "conversation_id": conversation_id,
        "reply": "Reached ReAct step budget. Please review the observations above.",
        "spoken_summary": "I reached the step limit. Please check the thread details.",
        "origin": origin_client,
    })


async def _run_ws_plan_flow(
    *,
    task_id: str,
    user_message: str,
    conversation_id: str,
    perm_mode: str,
    origin_client: str,
    stream: bool,
    context: dict,
    history: list,
) -> None:
    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    build_prompt = _facade("_build_permission_spoken_prompt", _build_permission_spoken_prompt)

    await _hub.broadcast({
        "type": "status",
        "task_id": task_id,
        "conversation_id": conversation_id,
        "message": "Selecting relevant tools and drafting plan…",
    })

    async def on_token(token: str):
        await _hub.broadcast({
            "type": "token",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "content": token,
        })

    plan_result = await _deps.planner.create_plan(
        user_message,
        context=context or None,
        history=history or None,
        on_token=on_token if stream else None,
    )

    if plan_result["success"]:
        plan = plan_result["plan"]
        # Zero-step plans (e.g. clarification questions) should respond directly without approval gates.
        if not (plan.get("steps") or []):
            reply = plan.get("summary") or "Could you clarify what you'd like me to do?"
            record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
            await record_turn(conversation_id, "user", user_message, task_id=task_id)
            await record_turn(conversation_id, "assistant", reply, task_id=task_id)
            await _hub.broadcast({
                "type": "chat_complete",
                "task_id": task_id,
                "conversation_id": conversation_id,
                "reply": reply,
                "spoken_summary": normalize_for_speech(reply, max_chars=360),
                "origin": origin_client,
            })
            return

        await _save_planned_task(task_id, user_message, plan, conversation_id)

        backend_auto_approve = (
            perm_mode == "allow_session"
            or (
                perm_mode == "allow_safe"
                and is_plan_auto_safe(plan, _deps.policy_engine)
            )
        )
        spoken_prompt = build_prompt(plan)
        await _hub.broadcast({
            "type": "plan",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "plan": plan,
            "auto_approved": backend_auto_approve,
            "spoken_prompt": spoken_prompt,
            "origin": origin_client,
        })
        if not backend_auto_approve:
            await _hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
    else:
        await _hub.broadcast({
            "type": "error",
            "task_id": task_id,
            "message": plan_result.get("error", "Planning failed"),
        })


async def _handle_ws_chat(websocket: WebSocket, msg: dict, client_type: str) -> None:
    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    load_history = _facade("_load_conversation_history", _load_conversation_history)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    run_gui = _facade("_run_gui_loop", _run_gui_loop)

    task_id = msg.get("task_id") or str(uuid.uuid4())
    conversation_id = msg.get("conversation_id") or str(uuid.uuid4())
    req_mode = (msg.get("mode") or "auto").lower()
    perm_mode = msg.get("permission_mode") or "ask_each"
    origin_client = msg.get("origin") or client_type
    user_message = msg["message"]

    # Broadcast user message to peer windows (e.g. Companion -> Main or Main -> Companion)
    await _hub.broadcast(
        {
            "type": "user_message",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "message": user_message,
            "origin": origin_client,
        },
        exclude=websocket,
    )

    context = await _load_user_context()
    history = await load_history(msg.get("conversation_id"))
    intent = "chat" if req_mode == "chat" else (
        "act" if req_mode in ("plan", "react", "gui") else _deps.planner.classify_intent(user_message, history=history)
    )

    chat_handle = _rc.start_run(task_id, is_gui=(req_mode == "gui"))

    async def _handle_chat_msg():
        # Sub-second deterministic fast-path for unambiguous single-step OS commands
        # (strictly preserves PolicyEngine / approval gates for risky actions).
        if req_mode in ("auto", "plan", "react", "gui"):
            fp_res = await _try_execute_fast_path(
                task_id=task_id,
                user_message=user_message,
                conversation_id=conversation_id,
                perm_mode=perm_mode,
                req_mode=req_mode,
                origin_client=origin_client,
                chat_handle=chat_handle,
                emit_ws=True,
            )
            if fp_res is not None:
                return

        if req_mode == "gui":
            await record_turn(conversation_id, "user", user_message, task_id=task_id)
            await run_gui(
                task_id=task_id,
                user_input=user_message,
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
                await _hub.broadcast({
                    "type": "chat_token",
                    "task_id": task_id,
                    "conversation_id": conversation_id,
                    "content": token,
                })

            reply_res = await _deps.planner.direct_reply(
                user_message,
                context=context or None,
                history=history or None,
                on_token=on_chat_token if msg.get("stream", True) else None,
            )
            if not reply_res.get("success"):
                await _hub.broadcast({
                    "type": "error",
                    "task_id": task_id,
                    "message": reply_res.get("error", "Chat failed"),
                })
                return
            reply = reply_res["reply"]
            await record_turn(conversation_id, "user", user_message, task_id=task_id)
            await record_turn(conversation_id, "assistant", reply, task_id=task_id)
            await _hub.broadcast({
                "type": "chat_complete",
                "task_id": task_id,
                "conversation_id": conversation_id,
                "reply": reply,
                "spoken_summary": normalize_for_speech(reply, max_chars=360),
                "origin": origin_client,
            })
            return

        if req_mode == "react":
            await _run_ws_react_loop(
                task_id=task_id,
                user_message=user_message,
                conversation_id=conversation_id,
                perm_mode=perm_mode,
                origin_client=origin_client,
                chat_handle=chat_handle,
                context=context,
                history=history,
            )
            return

        await _run_ws_plan_flow(
            task_id=task_id,
            user_message=user_message,
            conversation_id=conversation_id,
            perm_mode=perm_mode,
            origin_client=origin_client,
            stream=bool(msg.get("stream", True)),
            context=context,
            history=history,
        )

    async def _run_chat_task():
        try:
            with _rc.bind_run(chat_handle):
                await _handle_chat_msg()
        except asyncio.CancelledError:
            await _notify_run_cancelled(task_id, chat_handle)
        except Exception as exc:
            await _hub.broadcast({"type": "error", "task_id": task_id, "message": str(exc)})
            await _hub.emit_overlay_clear(reason="error", task_id=task_id)
        finally:
            _rc.finish_run(task_id)
            _active_tasks.pop(task_id, None)

    bg = asyncio.create_task(_run_chat_task())
    _rc.attach_task(task_id, bg)
    _active_tasks[task_id] = bg


async def _handle_ws_approve(websocket: WebSocket, msg: dict) -> None:
    _hub = _facade("hub", hub)
    _rc = _facade("run_controller", run_controller)
    _get_db = _facade("get_db", get_db)
    plan_uses_gui = _facade("_plan_uses_gui", _plan_uses_gui)

    task_id = msg["task_id"]
    db = await _get_db()
    try:
        cursor = await db.execute(
            "SELECT plan_json, user_input, status, conversation_id FROM tasks WHERE id = ?",
            (task_id,),
        )
        row = await cursor.fetchone()
        if not row:
            await _hub.send_to(websocket, {"type": "error", "message": "Task not found"})
            return
        if row["status"] != "awaiting_approval":
            await _hub.send_to(websocket, {
                "type": "error",
                "message": f"Task is not awaiting approval (status: {row['status']})",
            })
            return
        plan = json.loads(row["plan_json"])
        user_input = row["user_input"]
        conversation_id = row["conversation_id"]
        await db.execute(
            "UPDATE tasks SET status='executing', updated_at=? WHERE id=? AND status='awaiting_approval'",
            (datetime.now().isoformat(), task_id),
        )
        if db.total_changes == 0:
            await _hub.send_to(websocket, {"type": "error", "message": "Task already claimed"})
            return
        await db.commit()
    finally:
        await db.close()

    is_gui = plan_uses_gui(plan)
    exec_handle = _rc.start_run(task_id, is_gui=is_gui)

    async def _run_approve_task():
        try:
            await _execute_approved_plan(
                task_id=task_id,
                plan=plan,
                user_input=user_input,
                conversation_id=conversation_id,
                exec_handle=exec_handle,
                is_gui=is_gui,
                default_origin="web",
            )
        except asyncio.CancelledError:
            await _notify_run_cancelled(task_id, exec_handle)
        except Exception as exc:
            from agent.background_runner import background_runner
            await background_runner.sync_external_event(
                task_id,
                status="failed",
                phase="error",
                message=f"Approved task failed: {exc}",
                current_step="Failed",
                error=str(exc),
                broadcast_type="bg_job_failed",
            )
            await _hub.broadcast({"type": "error", "task_id": task_id, "message": str(exc)})
            await _hub.emit_overlay_clear(reason="error", task_id=task_id)
        finally:
            _rc.finish_run(task_id)
            _active_tasks.pop(task_id, None)

    bg = asyncio.create_task(_run_approve_task())
    _rc.attach_task(task_id, bg)
    _active_tasks[task_id] = bg


async def _handle_ws_reject(msg: dict) -> None:
    from agent.background_runner import background_runner
    _hub = _facade("hub", hub)
    _get_db = _facade("get_db", get_db)
    task_id = msg["task_id"]
    db = await _get_db()
    try:
        await db.execute(
            "UPDATE tasks SET status='rejected', updated_at=? WHERE id=?",
            (datetime.now().isoformat(), task_id),
        )
        await db.commit()
    finally:
        await db.close()
    await background_runner.sync_external_event(
        task_id,
        status="rejected",
        phase="cancelled",
        message="Plan rejected by user.",
        current_step="Rejected",
        broadcast_type="bg_job_cancelled",
    )
    await _hub.broadcast({"type": "rejected", "task_id": task_id})
    await _hub.emit_overlay_clear(reason="rejected", task_id=task_id)


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket for real-time planning (token streaming), execution updates, and multi-window sync."""
    _hub = _facade("hub", hub)
    if is_auth_enabled() and not verify_token(extract_token_from_websocket(websocket)):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    _hub.bind_loop()
    client_type = websocket.query_params.get("client", "web")
    await _hub.connect(websocket, client_type=client_type)

    try:
        sync_payload = await _hub.build_initial_sync(
            conversation_id=websocket.query_params.get("conversation_id") or None
        )
        await _hub.send_to(websocket, sync_payload)
    except Exception:
        pass

    try:
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)
            mtype = msg.get("type")

            if mtype == "ping":
                await _hub.send_to(websocket, {"type": "pong"})
                continue

            if mtype == "sync_request":
                sync_payload = await _hub.build_initial_sync(
                    conversation_id=msg.get("conversation_id") or None
                )
                await _hub.send_to(websocket, sync_payload)
                continue

            if mtype == "cancel":
                await _handle_ws_cancel(msg)
                continue

            if mtype == "pause":
                await _handle_ws_pause(msg)
                continue

            if mtype == "resume":
                await _handle_ws_resume(msg)
                continue

            if mtype == "redirect":
                if await _handle_ws_redirect(websocket, msg, client_type):
                    continue
                # If no active run remains (e.g. run just finished), fall back to normal chat
                mtype = "chat"
                msg["task_id"] = str(uuid.uuid4())

            if mtype == "user_takeover":
                await _handle_ws_user_takeover(msg)
                continue

            if mtype == "chat":
                await _handle_ws_chat(websocket, msg, client_type)
            elif mtype == "approve":
                await _handle_ws_approve(websocket, msg)
            elif mtype == "reject":
                await _handle_ws_reject(msg)

    except WebSocketDisconnect:
        await _hub.disconnect(websocket)
    except Exception:
        await _hub.disconnect(websocket)
