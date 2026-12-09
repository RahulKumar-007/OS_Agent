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
    mode: Optional[str] = "auto"  # "auto" | "chat" | "plan" | "react"
    permission_mode: Optional[str] = "ask_each"


class ApproveRequest(BaseModel):
    task_id: str


_active_tasks: dict[str, asyncio.Task] = {}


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
        "act" if req_mode in ("plan", "react") else deps.planner.classify_intent(request.message, history=history)
    )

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

    await hub.broadcast({"type": "task_executing", "task_id": request.task_id, "conversation_id": conversation_id})

    async def on_step(index, result):
        await hub.broadcast({
            "type": "step_complete",
            "task_id": request.task_id,
            "step_index": index,
            "result": result,
        })

    report = await deps.executor.execute_plan(request.task_id, plan, on_step_complete=on_step)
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

    return {
        "task_id": request.task_id,
        "status": report["status"],
        "report": report,
    }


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
    return {"task_id": task_id, "status": "rejected"}


@router.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    """Cancel an in-flight planning or execution task."""
    t = _active_tasks.get(task_id)
    cancelled = False
    if t and not t.done():
        t.cancel()
        cancelled = True
    db = await get_db()
    try:
        await db.execute(
            "UPDATE tasks SET status='cancelled', updated_at=? WHERE id=? AND status IN ('pending', 'awaiting_approval', 'executing')",
            (datetime.now().isoformat(), task_id),
        )
        await db.commit()
    finally:
        await db.close()
    return {"task_id": task_id, "status": "cancelled", "cancelled_in_flight": cancelled}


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
                t = _active_tasks.get(tid) if tid else None
                if t and not t.done():
                    t.cancel()
                await hub.broadcast({"type": "cancelled", "task_id": tid})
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
                    "act" if req_mode in ("plan", "react") else deps.planner.classify_intent(msg["message"], history=history)
                )

                async def _handle_chat_msg():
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
                        await _record_conversation_turn(conversation_id, "user", msg["message"], task_id=task_id)
                        for step_idx in range(8):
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
                                await hub.broadcast({"type": "error", "task_id": task_id, "message": step_res.get("error", "ReAct failed")})
                                return
                            dec = step_res["decision"]
                            if dec.get("action") == "final":
                                ans = dec.get("answer", "")
                                await _record_conversation_turn(conversation_id, "assistant", ans, task_id=task_id)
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
                            res = await asyncio.wait_for(tool_obj.execute(targs), timeout=60.0)
                            obs = {"step": step_idx, "tool": tname, "success": res.success, "message": res.message, "data": res.data}
                            observations.append(obs)
                            await hub.broadcast({
                                "type": "step_complete",
                                "task_id": task_id,
                                "step_index": step_idx,
                                "result": {"step_index": step_idx, "tool": tname, "status": "completed" if res.success else "failed", "message": res.message, "data": res.data},
                            })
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

                bg = asyncio.create_task(_handle_chat_msg())
                _active_tasks[task_id] = bg
                try:
                    await bg
                except asyncio.CancelledError:
                    await hub.broadcast({"type": "cancelled", "task_id": task_id})
                finally:
                    _active_tasks.pop(task_id, None)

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

                await hub.broadcast({"type": "task_executing", "task_id": task_id, "conversation_id": conversation_id})

                async def on_step(index, result):
                    await hub.broadcast({
                        "type": "step_complete",
                        "task_id": task_id,
                        "step_index": index,
                        "result": result,
                    })

                report = await deps.executor.execute_plan(task_id, plan, on_step_complete=on_step)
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
