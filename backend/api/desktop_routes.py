"""
Desktop Control routes (clipboard, screenshot, notifications, windows, displays).
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent.run_controller import run_controller
from api.event_hub import hub
from database.models import get_setting, set_setting
from desktop.x11_input import CURSOR_SPEEDS, get_default_cursor_speed, set_default_cursor_speed
from tools.base import registry

router = APIRouter()


class ClipboardWriteRequest(BaseModel):
    text: str


class ScreenshotRequest(BaseModel):
    mode: Optional[str] = "full"
    x: Optional[int] = None
    y: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    output: Optional[str] = None
    delay: Optional[int] = 0


class NotifyRequest(BaseModel):
    title: str
    body: Optional[str] = ""
    urgency: Optional[str] = "normal"
    icon: Optional[str] = "dialog-information"
    timeout: Optional[int] = 5000


class WindowActionRequest(BaseModel):
    action: str
    title: Optional[str] = ""
    window_id: Optional[str] = ""


class DesktopSettingsUpdate(BaseModel):
    cursor_speed: Optional[str] = None


@router.get("/api/desktop/clipboard")
async def desktop_clipboard_read():
    tool = registry.get("clipboard_read")
    if not tool:
        raise HTTPException(status_code=503, detail="clipboard_read not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/desktop/clipboard")
async def desktop_clipboard_write(req: ClipboardWriteRequest):
    tool = registry.get("clipboard_write")
    if not tool:
        raise HTTPException(status_code=503, detail="clipboard_write not available")
    result = await tool.execute({"text": req.text})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/desktop/clipboard/history")
async def desktop_clipboard_history(limit: int = 20):
    tool = registry.get("clipboard_history")
    if not tool:
        raise HTTPException(status_code=503, detail="clipboard_history not available")
    result = await tool.execute({"limit": limit})
    return result.data


@router.post("/api/desktop/screenshot")
async def desktop_screenshot(req: ScreenshotRequest):
    tool = registry.get("take_screenshot")
    if not tool:
        raise HTTPException(status_code=503, detail="take_screenshot not available")
    args = {k: v for k, v in req.model_dump().items() if v is not None}
    result = await tool.execute(args)
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    data = dict(result.data)
    data.pop("image_base64", None)
    return {"message": result.message, **data}


@router.post("/api/desktop/notify")
async def desktop_notify(req: NotifyRequest):
    tool = registry.get("desktop_notify")
    if not tool:
        raise HTTPException(status_code=503, detail="desktop_notify not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"message": result.message}


@router.get("/api/desktop/windows")
async def desktop_list_windows():
    tool = registry.get("list_windows")
    if not tool:
        raise HTTPException(status_code=503, detail="list_windows not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/desktop/windows/active")
async def desktop_active_window():
    tool = registry.get("get_active_window")
    if not tool:
        raise HTTPException(status_code=503, detail="get_active_window not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/desktop/windows/action")
async def desktop_window_action(req: WindowActionRequest):
    tool = registry.get("focus_window" if req.action == "focus" else "window_action")
    if not tool:
        raise HTTPException(status_code=503, detail="Window tool not available")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"message": result.message}


@router.get("/api/desktop/displays")
async def desktop_display_info():
    tool = registry.get("display_info")
    if not tool:
        raise HTTPException(status_code=503, detail="display_info not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/desktop/apps")
async def desktop_list_apps(query: str = "", limit: int = 50):
    tool = registry.get("list_installed_apps")
    if not tool:
        raise HTTPException(status_code=503, detail="list_installed_apps not available")
    result = await tool.execute({"query": query, "limit": limit})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/desktop/ui-tree")
async def desktop_ui_tree(window_title: str = "", max_nodes: int = 60, include_labels: bool = False):
    tool = registry.get("get_ui_tree")
    if not tool:
        raise HTTPException(status_code=503, detail="get_ui_tree not available")
    result = await tool.execute({
        "window_title": window_title,
        "max_nodes": max_nodes,
        "include_labels": include_labels,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/desktop/settings")
async def get_desktop_settings():
    """Get Skydive desktop automation settings (e.g., cursor speed)."""
    saved = await get_setting("desktop_settings", default={}) or {}
    speed = saved.get("cursor_speed") or get_default_cursor_speed()
    if speed in CURSOR_SPEEDS:
        set_default_cursor_speed(speed)
    return {
        "cursor_speed": get_default_cursor_speed(),
        "available_speeds": list(CURSOR_SPEEDS.keys()),
    }


@router.put("/api/desktop/settings")
async def update_desktop_settings(req: DesktopSettingsUpdate):
    """Update and persist Skydive desktop automation settings."""
    if req.cursor_speed is not None:
        try:
            speed = set_default_cursor_speed(req.cursor_speed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    else:
        speed = get_default_cursor_speed()
    payload = {"cursor_speed": speed}
    await set_setting("desktop_settings", payload)
    return {
        **payload,
        "available_speeds": list(CURSOR_SPEEDS.keys()),
    }


@router.post("/api/desktop/abort")
async def desktop_emergency_abort(task_id: Optional[str] = None, reason: str = "global_hotkey"):
    """Immediately abort all active desktop/agent runs and clear the screen overlay."""
    is_takeover = reason != "cancelled"
    cancelled_ids = await run_controller.cancel(
        task_id,
        reason=reason,
        user_takeover=is_takeover,
        mark_notified=True,
    )
    for tid in cancelled_ids:
        if is_takeover:
            await hub.broadcast({
                "type": "user_takeover",
                "task_id": tid,
                "reason": reason,
            })
        await hub.broadcast({
            "type": "cancelled",
            "task_id": tid,
            "reason": reason,
            "user_takeover": is_takeover,
        })
    if not cancelled_ids:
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
    return {"aborted": True, "cancelled_tasks": cancelled_ids, "reason": reason}


@router.get("/api/desktop/doctor")
async def desktop_doctor(lm_url: Optional[str] = None):
    """Run plain-English environment diagnostics (X11, AT-SPI, LM Studio, permissions)."""
    from desktop.doctor import run_doctor

    report = run_doctor(lm_studio_url=lm_url)
    return report.to_dict()


@router.get("/api/desktop/telemetry")
async def get_desktop_telemetry(
    limit: int = 50,
    mode: Optional[str] = None,
    run_id: Optional[str] = None,
):
    """Return recent six-clock latency telemetry records and summary stats."""
    from desktop.telemetry import get_telemetry_logger

    logger = get_telemetry_logger()
    records = logger.read_records(limit=limit, mode=mode, run_id=run_id)
    return {
        "records": records,
        "summary": logger.summarize(records),
    }


@router.post("/api/desktop/telemetry")
async def post_desktop_telemetry(payload: dict):
    """Append a six-clock latency telemetry record."""
    from desktop.telemetry import get_telemetry_logger

    logger = get_telemetry_logger()
    record = logger.log(payload)
    return {"logged": True, "record": record.to_dict()}
