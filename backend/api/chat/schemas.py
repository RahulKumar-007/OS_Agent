"""
Pydantic request schemas and shared constants/state for chat routes.
"""
import asyncio
from typing import Optional

from pydantic import BaseModel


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
    "mouse_move",
    "mouse_click",
    "type_text",
    "press_hotkey",
    "scroll",
    "launch_app",
    "focus_window",
    "window_action",
    "take_screenshot",
    "get_ui_tree",
    "find_ui_elements",
    "click_ui_element",
    "set_ui_text",
    "focus_ui_element",
    "vision_locate",
}
