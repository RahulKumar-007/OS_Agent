"""
HTTP REST routes for chat, task approval/rejection/cancellation/undo, task history,
and conversation history.
"""
import asyncio
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException

from agent.run_controller import run_controller
from api.chat.execution import _execute_approved_plan
from api.chat.gui_loop import _run_gui_loop
from api.chat.helpers import (
    _facade,
    _load_conversation_history,
    _load_user_context,
    _notify_run_cancelled,
    _plan_uses_gui,
    _record_conversation_turn,
    _save_planned_task,
    _try_execute_fast_path,
    is_plan_auto_safe,
)
from api.chat.schemas import ApproveRequest, ChatRequest, _active_tasks
from api.deps import deps
from api.event_hub import hub
from database.models import get_db

router = APIRouter()


@router.post("/api/chat")
async def chat(request: ChatRequest):
    """
    Main chat endpoint.
    Takes natural language -> creates plan -> returns plan for approval.
    """
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    _get_db = _facade("get_db", get_db)
    load_history = _facade("_load_conversation_history", _load_conversation_history)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    run_gui = _facade("_run_gui_loop", _run_gui_loop)

    task_id = request.task_id or str(uuid.uuid4())
    conversation_id = request.conversation_id or str(uuid.uuid4())

    context = await _load_user_context()
    history = await load_history(request.conversation_id)
    req_mode = (request.mode or "auto").lower()
    if req_mode == "react":
        raise HTTPException(
            status_code=400,
            detail="mode='react' is only supported over WebSocket (/ws). Use mode='plan', 'gui', 'chat', or 'auto' for HTTP /api/chat.",
        )
    intent = "chat" if req_mode == "chat" else (
        "act" if req_mode in ("plan", "gui") else _deps.planner.classify_intent(request.message, history=history)
    )

    # Sub-second deterministic fast-path for unambiguous single-step OS commands
    if req_mode in ("auto", "plan", "gui"):
        fp_res = await _try_execute_fast_path(
            task_id=task_id,
            user_message=request.message,
            conversation_id=conversation_id,
            perm_mode=request.permission_mode or "ask_each",
            req_mode=req_mode,
            origin_client="http",
            emit_ws=False,
        )
        if fp_res is not None:
            return fp_res

    if req_mode == "gui":
        await record_turn(conversation_id, "user", request.message, task_id=task_id)
        chat_handle = _rc.start_run(task_id, task=asyncio.current_task(), is_gui=True)
        try:
            with _rc.bind_run(chat_handle):
                gui_res = await run_gui(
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
            await _notify_run_cancelled(task_id, chat_handle)
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "mode": "gui",
                "status": "cancelled",
            }
        finally:
            _rc.finish_run(task_id)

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
        reply_res = await _deps.planner.direct_reply(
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
        plan_stub = {
            "goal": request.message[:80],
            "summary": reply,
            "steps": [],
            "has_destructive_steps": False,
            "max_risk_tier": "read_only",
        }
        db = await _get_db()
        try:
            await db.execute(
                """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
                   VALUES (?, ?, ?, 'completed', ?, ?, ?, ?)""",
                (task_id, request.message, plan_stub["goal"], json.dumps(plan_stub), conversation_id, now, now),
            )
            await db.commit()
        finally:
            await db.close()

        await record_turn(conversation_id, "user", request.message, task_id=task_id)
        await record_turn(conversation_id, "assistant", reply, task_id=task_id)

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "mode": "chat",
            "status": "completed",
            "reply": reply,
            "plan": plan_stub,
            "usage": reply_res.get("usage", {}),
        }

    plan_result = await _deps.planner.create_plan(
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
    # Zero-step plans (e.g. clarification questions) should reply directly rather than asking for approval.
    if not (plan.get("steps") or []):
        reply = plan.get("summary") or "Could you clarify what you'd like me to do?"
        await record_turn(conversation_id, "user", request.message, task_id=task_id)
        await record_turn(conversation_id, "assistant", reply, task_id=task_id)
        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "mode": "chat",
            "status": "completed",
            "reply": reply,
            "plan": plan,
            "usage": plan_result.get("usage", {}),
        }

    await _save_planned_task(task_id, request.message, plan, conversation_id)

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "mode": "plan",
        "status": "awaiting_approval",
        "auto_approved": (
            request.permission_mode == "allow_session"
            or (
                request.permission_mode == "allow_safe"
                and is_plan_auto_safe(plan, _deps.policy_engine)
            )
        ),
        "plan": plan,
        "usage": plan_result.get("usage", {}),
    }


@router.post("/api/approve")
async def approve_task(request: ApproveRequest):
    """Approve, execute, and synthesize a planned task."""
    _get_db = _facade("get_db", get_db)
    _rc = _facade("run_controller", run_controller)
    plan_uses_gui = _facade("_plan_uses_gui", _plan_uses_gui)

    db = await _get_db()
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

    is_gui = plan_uses_gui(plan)
    exec_handle = _rc.start_run(request.task_id, is_gui=is_gui)

    try:
        return await _execute_approved_plan(
            task_id=request.task_id,
            plan=plan,
            user_input=user_input,
            conversation_id=conversation_id,
            exec_handle=exec_handle,
            is_gui=is_gui,
            default_origin="http",
        )
    except asyncio.CancelledError:
        await _notify_run_cancelled(request.task_id, exec_handle)
        return {
            "task_id": request.task_id,
            "status": "cancelled",
        }
    finally:
        _rc.finish_run(request.task_id)


@router.post("/api/reject/{task_id}")
async def reject_task(task_id: str):
    """Reject a planned task."""
    from agent.background_runner import background_runner
    _get_db = _facade("get_db", get_db)
    _hub = _facade("hub", hub)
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
    return {"task_id": task_id, "status": "rejected"}


@router.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    """Cancel an in-flight planning or execution task."""
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    t = _active_tasks.get(task_id)
    cancelled = bool(t and not t.done())
    if t and not t.done():
        t.cancel()
    cancelled_ids = await _rc.cancel(
        task_id, reason="cancelled", user_takeover=False, mark_notified=True
    )
    await _hub.broadcast({"type": "cancelled", "task_id": task_id})
    await _hub.emit_overlay_clear(reason="cancelled", task_id=task_id)
    return {"task_id": task_id, "status": "cancelled", "cancelled_in_flight": cancelled or bool(cancelled_ids)}


@router.post("/api/tasks/{task_id}/undo")
async def undo_task(task_id: str):
    """Rollback reversible filesystem actions executed by a task."""
    result = await _facade("deps", deps).executor.undo_task(task_id)
    if not result.get("success") and result.get("reverted", 0) == 0:
        raise HTTPException(status_code=400, detail=result.get("message", "Nothing to undo"))
    return result


@router.get("/api/tasks")
async def list_tasks(limit: int = 50, offset: int = 0):
    """Get task history with accurate total row count."""
    db = await _facade("get_db", get_db)()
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
    db = await _facade("get_db", get_db)()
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
    load_history = _facade("_load_conversation_history", _load_conversation_history)
    turns = await load_history(conversation_id, limit=50)
    return {"conversation_id": conversation_id, "turns": turns}
