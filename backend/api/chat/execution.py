"""
Shared approved-plan execution and synthesis helpers used by HTTP and WebSocket routes.
"""
from typing import Optional

from agent.run_controller import run_controller
from api.chat.gui_loop import _resume_gui_after_approve
from api.chat.helpers import (
    _facade,
    _notify_report_cancelled,
    _record_conversation_turn,
)
from api.deps import deps
from api.event_hub import hub
from voice.neural_tts import normalize_for_speech


async def _execute_approved_plan(
    *,
    task_id: str,
    plan: dict,
    user_input: str,
    conversation_id: Optional[str],
    exec_handle,
    is_gui: bool,
    default_origin: str,
) -> dict:
    """
    Execute an approved plan (either resuming GUI loop or running plan -> synthesize).
    Returns a dict with status, report, and optional plan/reply for GUI mode.
    """
    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)

    await _hub.broadcast({
        "type": "task_executing",
        "task_id": task_id,
        "conversation_id": conversation_id,
        "is_gui": is_gui,
    })
    if is_gui:
        await _hub.emit_overlay_status(
            "executing",
            plan.get("summary") or plan.get("goal") or "Controlling desktop…",
            task_id=task_id,
            active=True,
        )

    async def on_step(index, result):
        await _hub.broadcast({
            "type": "step_complete",
            "task_id": task_id,
            "step_index": index,
            "result": result,
        })

    with _rc.bind_run(exec_handle):
        report = await _deps.executor.execute_plan(
            task_id, plan, on_step_complete=on_step, run_handle=exec_handle, approved=True
        )

    if report.get("status") == "cancelled":
        await _notify_report_cancelled(task_id, exec_handle, report)
        return {
            "task_id": task_id,
            "status": "cancelled",
            "report": report,
        }

    if (plan.get("mode") or "").lower() == "gui":
        gui_res = await _resume_gui_after_approve(
            task_id=task_id,
            plan=plan,
            report=report,
            user_input=user_input,
            conversation_id=conversation_id,
            exec_handle=exec_handle,
            is_gui=is_gui,
            default_origin=default_origin,
        )
        return {
            "task_id": task_id,
            "status": gui_res.get("status", "completed"),
            "plan": gui_res.get("plan"),
            "report": gui_res.get("report") or report,
            "reply": gui_res.get("answer"),
        }

    synthesis_result = await _deps.synthesizer.process(user_input, plan, report)
    synthesis = synthesis_result.get("synthesis", {})
    report["synthesis"] = synthesis
    spoken_summary = normalize_for_speech(
        synthesis.get("summary") or f"Completed {report.get('completed_steps', 0)} steps.",
        max_chars=240,
    )
    report["spoken_summary"] = spoken_summary

    if conversation_id and synthesis.get("summary"):
        await record_turn(conversation_id, "assistant", synthesis["summary"], task_id=task_id)

    await _hub.broadcast({
        "type": "execution_complete",
        "task_id": task_id,
        "conversation_id": conversation_id,
        "spoken_summary": spoken_summary,
        "report": report,
    })
    if is_gui:
        await _hub.emit_overlay_clear(reason="completed", task_id=task_id)

    return {
        "task_id": task_id,
        "status": report["status"],
        "report": report,
    }
