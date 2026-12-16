"""
Chat, Task Execution, Undo, Conversation History, and WebSocket subpackage.
"""
from fastapi import APIRouter

from api.chat.execution import _execute_approved_plan
from api.chat.gui_loop import _resume_gui_after_approve, _run_gui_loop
from api.chat.helpers import (
    _build_permission_spoken_prompt,
    _capture_gui_desktop_state,
    _compact_gui_observation,
    _load_conversation_history,
    _match_vision_obs_at_point,
    _plan_uses_gui,
    _record_conversation_turn,
    _resolve_target_node_from_state,
    _upsert_gui_task,
)
from api.chat.http_routes import (
    approve_task,
    cancel_task,
    chat,
    get_conversation,
    get_task,
    list_tasks,
    reject_task,
    router as http_router,
    undo_task,
)
from api.chat.schemas import ApproveRequest, ChatRequest, _GUI_CONTROL_TOOLS, _active_tasks
from api.chat.terminal_ws import router as terminal_router, terminal_websocket
from api.chat.ws_routes import router as ws_router, websocket_endpoint

router = APIRouter()
router.include_router(http_router)
router.include_router(ws_router)
router.include_router(terminal_router)

__all__ = [
    "router",
    "ChatRequest",
    "ApproveRequest",
    "_active_tasks",
    "_GUI_CONTROL_TOOLS",
    "_build_permission_spoken_prompt",
    "_plan_uses_gui",
    "_capture_gui_desktop_state",
    "_match_vision_obs_at_point",
    "_resolve_target_node_from_state",
    "_compact_gui_observation",
    "_upsert_gui_task",
    "_run_gui_loop",
    "_resume_gui_after_approve",
    "_execute_approved_plan",
    "_load_conversation_history",
    "_record_conversation_turn",
    "chat",
    "approve_task",
    "reject_task",
    "cancel_task",
    "undo_task",
    "list_tasks",
    "get_task",
    "get_conversation",
    "websocket_endpoint",
    "terminal_websocket",
]
