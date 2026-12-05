"""
Desktop Control routes (clipboard, screenshot, notifications, windows, displays).
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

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
