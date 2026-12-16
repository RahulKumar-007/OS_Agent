"""
Chat, Task Execution, Undo, Conversation History, and WebSocket routes facade.

The implementation lives in cohesive submodules under `api/chat/`:
- `api.chat.schemas` — request models and shared state/constants
- `api.chat.helpers` — GUI state capture/resolution, DB persistence, notifications
- `api.chat.gui_loop` — closed-loop GUI observe/decide/act/verify runner
- `api.chat.execution` — approved plan execution & synthesis
- `api.chat.http_routes` — HTTP REST endpoints
- `api.chat.ws_routes` — `/ws` real-time planning & run-control WebSocket
- `api.chat.terminal_ws` — `/ws/terminal` interactive PTY WebSocket

This module re-exports `router` and all public/helper symbols so existing
imports and test patches against `api.chat_routes` continue to work seamlessly.
"""
from agent.run_controller import run_controller
from api.chat import (
    ApproveRequest,
    ChatRequest,
    _GUI_CONTROL_TOOLS,
    _active_tasks,
    _build_permission_spoken_prompt,
    _capture_gui_desktop_state,
    _compact_gui_observation,
    _execute_approved_plan,
    _load_conversation_history,
    _match_vision_obs_at_point,
    _plan_uses_gui,
    _record_conversation_turn,
    _resolve_target_node_from_state,
    _resume_gui_after_approve,
    _run_gui_loop,
    _upsert_gui_task,
    approve_task,
    cancel_task,
    chat,
    get_conversation,
    get_task,
    list_tasks,
    reject_task,
    router,
    terminal_websocket,
    undo_task,
    websocket_endpoint,
)
from api.deps import deps
from api.event_hub import hub
from database.models import get_db
from voice.neural_tts import normalize_for_speech

__all__ = [
    "router",
    "run_controller",
    "deps",
    "hub",
    "get_db",
    "normalize_for_speech",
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
