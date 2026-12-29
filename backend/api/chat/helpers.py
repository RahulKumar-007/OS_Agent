"""
Shared helper functions for chat, GUI state capture/resolution, DB persistence,
and cancellation/takeover notifications.
"""
import asyncio
import json
import sys
from datetime import datetime
from typing import Any, List, Optional

from agent.run_controller import run_controller
from api.chat.schemas import _GUI_CONTROL_TOOLS
from api.deps import deps
from api.event_hub import hub
from database.models import get_db
from tools.base import RISK_DESTRUCTIVE, RISK_SYSTEM_MUTATION
from voice.neural_tts import normalize_for_speech


def _facade(name: str, default: Any) -> Any:
    """Resolve an attribute via the api.chat_routes facade if loaded, so test patches on chat_routes take effect."""
    mod = sys.modules.get("api.chat_routes")
    return getattr(mod, name, default) if mod is not None else default


def _build_permission_spoken_prompt(plan: dict) -> str:
    """Build a concise spoken prompt describing the pending permission request."""
    summary = normalize_for_speech(plan.get("summary") or plan.get("goal") or "Execute planned actions", max_chars=180)
    tier = plan.get("max_risk_tier", "read_only")
    has_destructive = bool(plan.get("has_destructive_steps"))
    if has_destructive or tier == RISK_DESTRUCTIVE:
        return f"Warning, destructive action requires your permission: {summary}. Say confirm delete to proceed, or cancel."
    if tier == RISK_SYSTEM_MUTATION:
        return f"System action requires permission: {summary}. Say confirm execution to proceed, or cancel."
    return f"Permission needed: {summary}. Say approve or cancel."


def _plan_uses_gui(plan: dict) -> bool:
    """Return True if the plan targets GUI mode or includes any GUI control tool."""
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

    _deps = _facade("deps", deps)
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
                    "vision_available": bool(getattr(_deps.llm_client, "vision_model", None)),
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
    """Compact a GUI tool execution result for planner observation history."""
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
    """Insert or update a GUI task row in SQLite."""
    now = datetime.now().isoformat()
    plan_json = json.dumps(plan) if plan is not None else None
    result_json = json.dumps(result_obj) if result_obj is not None else None
    db = await _facade("get_db", get_db)()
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


async def _load_conversation_history(conversation_id: Optional[str], limit: int = 8) -> List[dict]:
    """Load the most recent conversation turns in chronological order."""
    if not conversation_id:
        return []
    db = await _facade("get_db", get_db)()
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
    """Persist a single conversation turn and update the conversation timestamp."""
    now = datetime.now().isoformat()
    db = await _facade("get_db", get_db)()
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


async def _load_user_context() -> dict:
    """Load user preference memories into a planner context dict (best-effort)."""
    context: dict = {}
    try:
        memories = await _facade("deps", deps).memory_store.get_all()
        if memories:
            context["user_preferences"] = memories
    except Exception:
        pass
    return context


async def _save_planned_task(
    task_id: str,
    user_message: str,
    plan: dict,
    conversation_id: str,
) -> None:
    """Persist an awaiting_approval plan and record its user/assistant conversation turns."""
    now = datetime.now().isoformat()
    db = await _facade("get_db", get_db)()
    try:
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
               VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
            (
                task_id,
                user_message,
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

    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    await record_turn(conversation_id, "user", user_message, task_id=task_id)
    await record_turn(
        conversation_id,
        "assistant",
        f"Planned goal: {plan.get('goal', '')}. Summary: {plan.get('summary', '')}",
        task_id=task_id,
    )


async def _notify_run_cancelled(task_id: str, handle) -> None:
    """Mark a run cancelled in DB and broadcast cancellation/takeover events once."""
    from agent.background_runner import background_runner
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    await _rc.mark_cancelled_in_db(task_id)
    await background_runner.sync_external_event(
        task_id,
        status="cancelled",
        phase="cancelled",
        message="Background task cancelled.",
        current_step="Cancelled",
        broadcast_type="bg_job_cancelled",
    )
    if not handle.cancel_notified:
        handle.cancel_notified = True
        is_takeover = handle.state == "takeover"
        reason = handle.reason or "cancelled"
        if is_takeover:
            await _hub.broadcast({"type": "user_takeover", "task_id": task_id, "reason": reason})
        await _hub.broadcast({
            "type": "cancelled",
            "task_id": task_id,
            "reason": reason,
            "user_takeover": is_takeover,
        })
        await _hub.emit_overlay_clear(reason=reason, task_id=task_id)


async def _notify_report_cancelled(task_id: str, handle, report: dict) -> None:
    """Broadcast cancellation/takeover events when an executor report returns cancelled."""
    from agent.background_runner import background_runner
    _hub = _facade("hub", hub)
    await background_runner.sync_external_event(
        task_id,
        status="cancelled",
        phase="cancelled",
        message="Background task cancelled.",
        current_step="Cancelled",
        broadcast_type="bg_job_cancelled",
    )
    if not handle.cancel_notified:
        handle.cancel_notified = True
        is_takeover = bool(report.get("user_takeover"))
        reason = report.get("abort_reason") or "cancelled"
        if is_takeover:
            await _hub.broadcast({"type": "user_takeover", "task_id": task_id, "reason": reason})
        await _hub.broadcast({
            "type": "cancelled",
            "task_id": task_id,
            "reason": reason,
            "user_takeover": is_takeover,
        })
        await _hub.emit_overlay_clear(reason=reason, task_id=task_id)
