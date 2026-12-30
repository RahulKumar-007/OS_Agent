"""
Semantic UI Perception & Control Tools (AT-SPI2 + X11/XTest + Skydive Overlay).

Provides millisecond-level structured UI perception and element-targeted actions:
  - get_ui_tree: snapshot active window interactive controls + stub detection
  - find_ui_elements: filter controls by role / name / text
  - click_ui_element: highlight bounds on overlay + Atspi.Action or smooth XTest click
  - set_ui_text: focus, optionally clear, and enter text into an element
  - focus_ui_element: grab focus on a UI control and highlight its bounds
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Tuple

from agent.run_controller import get_current_run, get_current_run_events
from api.event_hub import hub
from desktop.atspi_bridge import get_atspi_bridge
from desktop.element_cache import get_element_cache
from desktop.vision_locator import get_vision_locator
from desktop.x11_input import UserAbortError, get_default_cursor_speed, get_x11_driver
from tools.base import RISK_READ_ONLY, RISK_WRITE_REVERSIBLE, Tool, ToolResult
from tools.desktop_tools import _abort_result, _make_cursor_tick_cb, _to_int


GUI_MODE_DRY_RUN = "dry-run"
GUI_MODE_BACKGROUND = "background"
GUI_MODE_DRIVE = "drive"
VALID_GUI_MODES = {GUI_MODE_DRY_RUN, GUI_MODE_BACKGROUND, GUI_MODE_DRIVE}


def normalize_gui_mode(mode: Any, default: Optional[str] = None) -> Optional[str]:
    """Normalize and validate an explicit GUI mode ('dry-run' | 'background' | 'drive')."""
    if mode is None:
        return default
    raw = str(mode).strip().lower().replace("_", "-")
    if not raw:
        return default
    if raw not in VALID_GUI_MODES:
        raise ValueError(
            f"Invalid gui_mode '{mode}'. Expected one of: 'dry-run', 'background', 'drive'."
        )
    return raw


def _to_bool(val: Any, default: Optional[bool] = False) -> Optional[bool]:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off", ""):
        return False
    return bool(val)


def _get_llm_client(tool_self=None):
    if tool_self is not None and getattr(tool_self, "llm_client", None) is not None:
        return tool_self.llm_client
    try:
        from api.deps import deps
        return deps.llm_client
    except Exception:
        return None


def _active_window_hints(window_title: str = "") -> Dict[str, Any]:
    """Best-effort X11 window lookup without raising when headless/mocked."""
    try:
        drv = get_x11_driver()
        if window_title:
            wid = drv.find_window(title=window_title)
            if wid:
                info = drv.backend.get_window_info(wid)
                if info:
                    return info
            return {}
        info = drv.get_active_window()
        return info or {}
    except Exception:
        return {}


def _window_origin_from_hints(hints: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    cg = hints.get("content_geometry") or hints.get("geometry")
    if isinstance(cg, dict) and "x" in cg and "y" in cg:
        try:
            return int(cg["x"]), int(cg["y"])
        except Exception:
            return None
    return None


def _valid_bounds(elem: Optional[Dict[str, Any]]) -> Optional[Tuple[int, int, int, int]]:
    if not elem or not isinstance(elem.get("bounds"), dict):
        return None
    b = elem["bounds"]
    w = int(b.get("w") or 0)
    h = int(b.get("h") or 0)
    if w <= 0 or h <= 0:
        return None
    return int(b.get("x") or 0), int(b.get("y") or 0), w, h


async def _resolve_ui_element(
    node_id: str = "",
    name: str = "",
    role: str = "",
    window_title: str = "",
    hints: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    bridge = get_atspi_bridge()
    if hints is None:
        hints = await asyncio.to_thread(_active_window_hints, window_title)
    pid = hints.get("pid")
    wm_class = hints.get("wm_class") or ""
    win_title = window_title or hints.get("title") or ""
    win_origin = _window_origin_from_hints(hints)

    def _matches_requested_name(elem: Optional[Dict[str, Any]], req_name: str) -> bool:
        if not elem or not req_name:
            return True
        nl = req_name.strip().lower()
        en = (elem.get("name") or "").strip().lower()
        et = (elem.get("text") or "").strip().lower()
        return nl == en or nl in en or nl == et or nl in et

    cache = get_element_cache()
    cached_elem = cache.get_element(hints, query=name, role=role, node_id=node_id)
    if cached_elem is not None and _matches_requested_name(cached_elem, name):
        return cached_elem, None

    if node_id:
        res = None
        if hasattr(bridge, "resolve_element"):
            resolve_kw: Dict[str, Any] = {
                "node_id": node_id,
                "name": name,
                "role": role,
                "window_title": win_title,
                "pid": pid,
            }
            if win_origin is not None:
                resolve_kw["window_origin"] = win_origin
            res = await bridge.resolve_element(**resolve_kw)
        if not isinstance(res, dict) or not (res.get("ok") and res.get("element")):
            res = await bridge.focus_element(
                node_id=node_id,
                name=name,
                role=role,
                window_title=win_title,
                pid=pid,
            )
        if isinstance(res, dict) and res.get("ok") and res.get("element"):
            if _matches_requested_name(res["element"], name):
                cache.put_element(hints, res["element"], query=name, role=role, node_id=node_id)
                return res["element"], None
        # Refresh tree and look up node_id / name
        tree_kw: Dict[str, Any] = {
            "window_title": win_title,
            "pid": pid,
            "wm_class": wm_class,
            "max_nodes": 140,
            "include_labels": True,
        }
        if win_origin is not None:
            tree_kw["window_origin"] = win_origin
        tree = await bridge.get_ui_tree(**tree_kw)
        for n in tree.get("nodes") or []:
            if n.get("node_id") == node_id and _matches_requested_name(n, name):
                cache.put_element(hints, n, query=name, role=role, node_id=node_id)
                return n, None
        if not (name or role):
            err_msg = res.get("error") if isinstance(res, dict) else None
            return None, err_msg or f"UI element {node_id!r} not found."

    find_kw: Dict[str, Any] = {
        "query": name,
        "role": role,
        "window_title": win_title,
        "pid": pid,
        "wm_class": wm_class,
        "limit": 10,
    }
    if win_origin is not None:
        find_kw["window_origin"] = win_origin
    res = await bridge.find_ui_elements(**find_kw)
    if not res.get("ok"):
        return None, res.get("error") or "AT-SPI lookup failed."
    matches = res.get("matches") or []
    if not matches:
        hint = res.get("guidance") or "No matching UI element found."
        return None, f"UI element not found (name={name!r}, role={role!r}). {hint}"

    # Prefer exact name match if multiple
    chosen = matches[0]
    if name:
        nl = name.strip().lower()
        for m in matches:
            if (m.get("name") or "").strip().lower() == nl:
                chosen = m
                break
    cache.put_element(hints, chosen, query=name, role=role, node_id=node_id)
    return chosen, None


class GetUITreeTool(Tool):
    name = "get_ui_tree"
    domain = "desktop"
    risk_tier = RISK_READ_ONLY
    description = (
        "Inspect the active window's AT-SPI2 accessibility tree and return compact interactive controls "
        "(node_id, role, name, text, states, bounds, actions) plus stub/empty-tree detection."
    )
    parameters_schema = {
        "window_title": "(optional) Target window title substring. Defaults to active window.",
        "max_nodes": "(optional) Max interactive nodes to return (1-200). Default 60.",
        "max_depth": "(optional) Max UI tree traversal depth (1-20). Default 12.",
        "include_labels": "(optional) Include static label/status nodes. Default false.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        window_title = str(args.get("window_title") or "").strip()
        try:
            max_nodes = max(1, min(_to_int(args.get("max_nodes", 60), "max_nodes"), 200))
            max_depth = max(1, min(_to_int(args.get("max_depth", 12), "max_depth"), 20))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        include_labels = bool(_to_bool(args.get("include_labels"), False))

        hints = await asyncio.to_thread(_active_window_hints, window_title)
        cache = get_element_cache()
        cached_tree = cache.get_tree(hints, max_nodes=max_nodes, max_depth=max_depth, include_labels=include_labels)
        if cached_tree is not None:
            cached_tree["cached"] = True
            nodes = cached_tree.get("nodes") or []
            msg = (
                f"Captured {len(nodes)} UI node(s) (cached) for '{cached_tree['window']['title'] or cached_tree['window']['app_name']}'."
                if not cached_tree.get("is_stub")
                else f"Stub/empty AT-SPI tree (cached, {cached_tree.get('stub_reason')}); {cached_tree.get('guidance')}"
            )
            return ToolResult(success=True, data=cached_tree, message=msg)

        win_origin = _window_origin_from_hints(hints)
        bridge = get_atspi_bridge()
        try:
            tree_kw: Dict[str, Any] = {
                "window_title": window_title or hints.get("title") or "",
                "pid": hints.get("pid"),
                "wm_class": hints.get("wm_class") or "",
                "max_nodes": max_nodes,
                "max_depth": max_depth,
                "include_labels": include_labels,
            }
            if win_origin is not None:
                tree_kw["window_origin"] = win_origin
            res = await bridge.get_ui_tree(**tree_kw)
        except Exception as exc:
            return ToolResult(success=False, message=f"AT-SPI bridge error: {exc}")

        if not res.get("ok"):
            return ToolResult(success=False, message=res.get("error") or "Failed to read UI tree.")

        nodes = res.get("nodes") or []
        data = {
            "window": {
                "title": res.get("window_title") or hints.get("title") or "",
                "app_name": res.get("app_name") or "",
                "wm_class": hints.get("wm_class") or res.get("app_name") or "",
                "pid": res.get("pid") or hints.get("pid"),
                "geometry": hints.get("geometry"),
            },
            "nodes": nodes,
            "count": len(nodes),
            "interactive_count": res.get("interactive_count", len(nodes)),
            "is_stub": bool(res.get("is_stub", False)),
            "stub_reason": res.get("stub_reason"),
            "toolkit_accessibility": res.get("toolkit_accessibility"),
            "guidance": res.get("guidance") or res.get("toolkit_guidance"),
        }
        cache.put_tree(hints, data, max_nodes=max_nodes, max_depth=max_depth, include_labels=include_labels)
        msg = (
            f"Captured {len(nodes)} UI node(s) for '{data['window']['title'] or data['window']['app_name']}'."
            if not data["is_stub"]
            else f"Stub/empty AT-SPI tree ({data['stub_reason']}); {data['guidance']}"
        )
        return ToolResult(success=True, data=data, message=msg)


class FindUIElementsTool(Tool):
    name = "find_ui_elements"
    domain = "desktop"
    risk_tier = RISK_READ_ONLY
    description = "Find interactive UI controls in the active or target window by name, text, or role."
    parameters_schema = {
        "query": "(optional) Name or text substring to match.",
        "role": "(optional) Role substring (e.g. 'push button', 'text', 'check box', 'menu item').",
        "window_title": "(optional) Target window title substring.",
        "limit": "(optional) Max matches to return. Default 20.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        query = str(args.get("query") or "").strip()
        role = str(args.get("role") or "").strip()
        window_title = str(args.get("window_title") or "").strip()
        try:
            limit = max(1, min(_to_int(args.get("limit", 20), "limit"), 100))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))

        hints = await asyncio.to_thread(_active_window_hints, window_title)
        win_origin = _window_origin_from_hints(hints)
        bridge = get_atspi_bridge()
        try:
            find_kw: Dict[str, Any] = {
                "query": query,
                "role": role,
                "window_title": window_title or hints.get("title") or "",
                "pid": hints.get("pid"),
                "wm_class": hints.get("wm_class") or "",
                "limit": limit,
            }
            if win_origin is not None:
                find_kw["window_origin"] = win_origin
            res = await bridge.find_ui_elements(**find_kw)
        except Exception as exc:
            return ToolResult(success=False, message=f"AT-SPI bridge error: {exc}")

        if not res.get("ok"):
            return ToolResult(success=False, message=res.get("error") or "Failed to search UI elements.")

        matches = res.get("matches") or []
        if matches:
            get_element_cache().put_element(hints, matches[0], query=query, role=role)
        return ToolResult(
            success=True,
            data={
                "matches": matches,
                "count": len(matches),
                "is_stub": bool(res.get("is_stub", False)),
                "stub_reason": res.get("stub_reason"),
                "guidance": res.get("guidance"),
            },
            message=f"Found {len(matches)} matching UI element(s).",
        )


class ClickUIElementTool(Tool):
    name = "click_ui_element"
    domain = "desktop"
    risk_tier = RISK_WRITE_REVERSIBLE
    description = (
        "Highlight a UI element on the screen overlay and click it via smooth XTest cursor movement "
        "or Atspi.Action invocation."
    )
    parameters_schema = {
        "node_id": "(optional) Element node_id from get_ui_tree / find_ui_elements (e.g. 'n2').",
        "name": "(optional) Element label/name substring if node_id is omitted.",
        "role": "(optional) Element role filter (e.g. 'push button', 'menu item').",
        "window_title": "(optional) Target window title substring.",
        "button": "(optional) 'left' | 'right' | 'middle'. Default 'left'.",
        "clicks": "(optional) Click count (1 or 2). Default 1.",
        "method": "(optional) 'auto' | 'xtest' | 'atspi'. Default 'auto'.",
        "gui_mode": "(optional) Explicit GUI mode: 'dry-run' | 'background' | 'drive'.",
        "speed": "(optional) Cursor speed preset ('instant' | 'fast' | 'normal' | 'human'). Default from Settings.",
        "use_vision": "(optional) Use selective vision fallback if AT-SPI cannot locate the element. Default auto when vision_model is configured.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        node_id = str(args.get("node_id") or "").strip()
        name = str(args.get("name") or "").strip()
        role = str(args.get("role") or "").strip()
        window_title = str(args.get("window_title") or "").strip()
        button = str(args.get("button") or "left").lower()
        method = str(args.get("method") or "auto").lower()
        try:
            gui_mode = normalize_gui_mode(args.get("gui_mode"))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        speed = str(args.get("speed") or get_default_cursor_speed()).lower()
        use_vision = _to_bool(args.get("use_vision"), None)
        try:
            clicks = max(1, min(_to_int(args.get("clicks", 1), "clicks"), 2))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))

        if not (node_id or name or role):
            return ToolResult(success=False, message="Provide 'node_id', 'name', or 'role' to identify the UI element.")

        hints = await asyncio.to_thread(_active_window_hints, window_title)
        elem, err = await _resolve_ui_element(
            node_id=node_id, name=name, role=role, window_title=window_title, hints=hints
        )
        if not elem:
            llm_client = _get_llm_client(self)
            should_try_vision = bool(use_vision) or (
                use_vision is not False
                and llm_client is not None
                and bool(
                    getattr(llm_client, "vision_model", None)
                    or getattr(llm_client, "supports_vision", False)
                )
                and bool(name or role)
            )
            if should_try_vision and llm_client is not None:
                v_res = await get_vision_locator().locate(
                    name or role,
                    llm_client,
                    window_title=window_title,
                )
                if v_res.get("ok"):
                    elem = {
                        "node_id": "vision",
                        "role": role or "visual element",
                        "name": v_res.get("label") or name or role,
                        "bounds": v_res["bounds"],
                        "vision_used": True,
                        "vision_confidence": v_res.get("confidence"),
                    }
                    method = "xtest"
                else:
                    return ToolResult(
                        success=False,
                        message=f"{err or 'UI element not found.'} Vision fallback also failed: {v_res.get('error')}",
                    )
            else:
                return ToolResult(success=False, message=err or "UI element not found.")

        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        label = elem.get("name") or elem.get("role") or elem.get("node_id") or "UI Element"
        bounds = _valid_bounds(elem)

        if bounds:
            bx, by, bw, bh = bounds
            await hub.emit_overlay_highlight(bx, by, bw, bh, label=label, task_id=task_id)

        if gui_mode == GUI_MODE_DRY_RUN:
            await hub.emit_overlay_status("dry-run", f"[dry-run] Would click {label}", task_id=task_id)
            return ToolResult(
                success=True,
                data={
                    "gui_mode": GUI_MODE_DRY_RUN,
                    "dry_run": True,
                    "planned_action": "click",
                    "button": button,
                    "clicks": clicks,
                    "element": elem,
                },
                message=f"[dry-run] Planned click on '{label}' ({elem.get('role')}).",
            )

        use_atspi = (
            gui_mode == GUI_MODE_BACKGROUND
            or (gui_mode is None and (method == "atspi" or (method == "auto" and bounds is None)))
        )
        if use_atspi:
            await hub.emit_overlay_status("executing", f"Activating {label}", task_id=task_id)
            res = await get_atspi_bridge().do_action(
                node_id=elem.get("node_id") or node_id,
                name=elem.get("name") or name,
                role=elem.get("role") or role,
                window_title=window_title or hints.get("title") or "",
                pid=hints.get("pid"),
            )
            if not res.get("ok") or not res.get("invoked"):
                if gui_mode == GUI_MODE_BACKGROUND or bounds is None:
                    return ToolResult(
                        success=False,
                        message=res.get("error") or f"Atspi.Action could not activate '{label}' in background mode.",
                    )
                # Fall through to XTest click at center if Atspi.Action returned False in auto mode
            else:
                get_element_cache().invalidate_window(hints)
                return ToolResult(
                    success=True,
                    data={
                        "method": "atspi",
                        "gui_mode": gui_mode or GUI_MODE_BACKGROUND,
                        "element": elem,
                        "action_name": res.get("action_name"),
                    },
                    message=f"Activated '{label}' via AT-SPI ({res.get('action_name') or 'action'}).",
                )

        if bounds is None:
            return ToolResult(
                success=False,
                message=f"UI element '{label}' has no screen bounds for XTest click.",
            )
        bx, by, bw, bh = bounds
        cx = bx + bw // 2
        cy = by + bh // 2
        abort_ev, pause_ev = get_current_run_events()
        loop = asyncio.get_running_loop()
        on_tick = _make_cursor_tick_cb(loop, speed, task_id)

        await hub.emit_overlay_status("executing", f"Clicking {label}", speed=speed, task_id=task_id)
        try:
            fx, fy = await asyncio.to_thread(
                get_x11_driver().click, cx, cy, button, clicks, speed, abort_ev, pause_ev, on_tick
            )
        except UserAbortError as exc:
            get_element_cache().invalidate_window(hints)
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)

        await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=True, button=button, task_id=task_id)
        get_element_cache().invalidate_window(hints)
        return ToolResult(
            success=True,
            data={"method": "xtest", "x": fx, "y": fy, "element": elem},
            message=f"Clicked '{label}' ({elem.get('role')}) at ({fx}, {fy}).",
        )


class SetUITextTool(Tool):
    name = "set_ui_text"
    domain = "desktop"
    risk_tier = RISK_WRITE_REVERSIBLE
    description = "Focus a UI text input element, highlight its bounds, and enter text reliably."
    parameters_schema = {
        "text": "Text to enter into the UI element.",
        "node_id": "(optional) Element node_id from get_ui_tree / find_ui_elements.",
        "name": "(optional) Element label/name substring if node_id is omitted.",
        "role": "(optional) Element role filter (defaults to 'text' when searching without node_id).",
        "window_title": "(optional) Target window title substring.",
        "clear_first": "(optional) Select-all and clear existing text before typing. Default true.",
        "press_enter": "(optional) Press Return after entering text. Default false.",
        "gui_mode": "(optional) Explicit GUI mode: 'dry-run' | 'background' | 'drive'.",
        "speed": "(optional) Cursor speed preset. Default from Settings.",
        "use_vision": "(optional) Use selective vision fallback if AT-SPI cannot locate the input field.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        if "text" not in args or args["text"] is None:
            return ToolResult(success=False, message="'text' argument is required.")
        text = str(args["text"])
        try:
            gui_mode = normalize_gui_mode(args.get("gui_mode"))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        node_id = str(args.get("node_id") or "").strip()
        name = str(args.get("name") or "").strip()
        role = str(args.get("role") or ("" if node_id else "text")).strip()
        window_title = str(args.get("window_title") or "").strip()
        clear_first = bool(_to_bool(args.get("clear_first"), True))
        press_enter = bool(_to_bool(args.get("press_enter"), False))
        speed = str(args.get("speed") or get_default_cursor_speed()).lower()
        use_vision = _to_bool(args.get("use_vision"), None)

        hints = await asyncio.to_thread(_active_window_hints, window_title)
        elem, err = await _resolve_ui_element(
            node_id=node_id, name=name, role=role, window_title=window_title, hints=hints
        )
        if not elem:
            llm_client = _get_llm_client(self)
            should_try_vision = bool(use_vision) or (
                use_vision is not False
                and llm_client is not None
                and bool(
                    getattr(llm_client, "vision_model", None)
                    or getattr(llm_client, "supports_vision", False)
                )
                and bool(name)
            )
            if should_try_vision and llm_client is not None:
                v_res = await get_vision_locator().locate(
                    name or "text input field",
                    llm_client,
                    window_title=window_title,
                )
                if v_res.get("ok"):
                    elem = {
                        "node_id": "vision",
                        "role": role or "text",
                        "name": v_res.get("label") or name or "Input Field",
                        "bounds": v_res["bounds"],
                        "vision_used": True,
                    }
                else:
                    return ToolResult(
                        success=False,
                        message=f"{err or 'UI text element not found.'} Vision fallback also failed: {v_res.get('error')}",
                    )
            else:
                return ToolResult(success=False, message=err or "UI text element not found.")

        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        is_password = (elem.get("role") or "").lower() == "password text"
        label = elem.get("name") or elem.get("role") or elem.get("node_id") or "Input Field"
        bounds = _valid_bounds(elem)

        if bounds:
            bx, by, bw, bh = bounds
            await hub.emit_overlay_highlight(bx, by, bw, bh, label=label, task_id=task_id)

        status_msg = f"Entering text into {label}" if is_password else f"Typing into {label}"

        if gui_mode == GUI_MODE_DRY_RUN:
            await hub.emit_overlay_status("dry-run", f"[dry-run] Would enter text into {label}", task_id=task_id)
            return ToolResult(
                success=True,
                data={
                    "gui_mode": GUI_MODE_DRY_RUN,
                    "dry_run": True,
                    "planned_action": "set_text",
                    "text_length": len(text),
                    "press_enter": press_enter,
                    "element": elem,
                },
                message=f"[dry-run] Planned entering {len(text)} character(s) into '{label}'.",
            )

        if gui_mode == GUI_MODE_BACKGROUND:
            await hub.emit_overlay_status("executing", status_msg, speed=speed, task_id=task_id)
            res = await get_atspi_bridge().set_text(
                text=text,
                node_id=elem.get("node_id") or node_id,
                name=elem.get("name") or name,
                role=elem.get("role") or role,
                window_title=window_title or hints.get("title") or "",
                pid=hints.get("pid"),
            )
            if not res.get("ok") or not res.get("atspi_edited"):
                return ToolResult(
                    success=False,
                    message=res.get("error") or f"AT-SPI EditableText could not set text on '{label}' in background mode.",
                )
            get_element_cache().invalidate_window(hints)
            return ToolResult(
                success=True,
                data={
                    "method": "atspi",
                    "gui_mode": GUI_MODE_BACKGROUND,
                    "atspi_edited": True,
                    "element": elem,
                },
                message=f"Set text on '{label}' via AT-SPI (background mode).",
            )

        await hub.emit_overlay_status("executing", status_msg, speed=speed, task_id=task_id)

        abort_ev, pause_ev = get_current_run_events()
        loop = asyncio.get_running_loop()
        on_tick = _make_cursor_tick_cb(loop, speed, task_id)

        if bounds:
            bx, by, bw, bh = bounds
            cx = bx + bw // 2
            cy = by + bh // 2
            try:
                fx, fy = await asyncio.to_thread(
                    get_x11_driver().click, cx, cy, "left", 1, speed, abort_ev, pause_ev, on_tick
                )
                await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=True, button="left", task_id=task_id)
                if clear_first:
                    await asyncio.to_thread(get_x11_driver().press_hotkey, "ctrl+a", abort_ev, pause_ev)
                    await asyncio.to_thread(get_x11_driver().press_hotkey, "BackSpace", abort_ev, pause_ev)
                typed = await asyncio.to_thread(
                    get_x11_driver().type_text, text, 10, press_enter, abort_ev, pause_ev
                )
            except UserAbortError as exc:
                get_element_cache().invalidate_window(hints)
                await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
                return _abort_result(exc)

            get_element_cache().invalidate_window(hints)
            return ToolResult(
                success=True,
                data={"method": "xtest", "typed_chars": typed, "press_enter": press_enter, "element": elem},
                message=f"Entered {typed} character(s) into '{label}'.",
            )

        # Fallback to Atspi.EditableText when element has no screen bounds
        res = await get_atspi_bridge().set_text(
            text=text,
            node_id=elem.get("node_id") or node_id,
            name=elem.get("name") or name,
            role=elem.get("role") or role,
            window_title=window_title or hints.get("title") or "",
            pid=hints.get("pid"),
        )
        if not res.get("ok"):
            return ToolResult(success=False, message=res.get("error") or "Failed to set UI text.")
        if not res.get("atspi_edited"):
            if res.get("focused"):
                try:
                    if clear_first:
                        await asyncio.to_thread(get_x11_driver().press_hotkey, "ctrl+a", abort_ev, pause_ev)
                        await asyncio.to_thread(get_x11_driver().press_hotkey, "BackSpace", abort_ev, pause_ev)
                    typed = await asyncio.to_thread(
                        get_x11_driver().type_text, text, 10, press_enter, abort_ev, pause_ev
                    )
                except UserAbortError as exc:
                    get_element_cache().invalidate_window(hints)
                    await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
                    return _abort_result(exc)
                get_element_cache().invalidate_window(hints)
                return ToolResult(
                    success=True,
                    data={"method": "atspi_focus_xtest", "typed_chars": typed, "press_enter": press_enter, "element": elem},
                    message=f"Focused '{label}' via AT-SPI and typed {typed} character(s).",
                )
            return ToolResult(
                success=False,
                message=f"UI element '{label}' has no screen bounds and does not support Atspi.EditableText.",
            )
        if press_enter:
            try:
                await asyncio.to_thread(get_x11_driver().press_hotkey, "Return", abort_ev, pause_ev)
            except UserAbortError as exc:
                get_element_cache().invalidate_window(hints)
                await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
                return _abort_result(exc)
        get_element_cache().invalidate_window(hints)
        return ToolResult(
            success=True,
            data={"method": "atspi", "atspi_edited": res.get("atspi_edited"), "element": elem},
            message=f"Set text on '{label}' via AT-SPI.",
        )


class FocusUIElementTool(Tool):
    name = "focus_ui_element"
    domain = "desktop"
    risk_tier = RISK_READ_ONLY
    description = "Focus a UI control via AT-SPI2 grab_focus (with highlight ring on overlay)."
    parameters_schema = {
        "node_id": "(optional) Element node_id from get_ui_tree / find_ui_elements.",
        "name": "(optional) Element label/name substring if node_id is omitted.",
        "role": "(optional) Element role filter.",
        "window_title": "(optional) Target window title substring.",
        "gui_mode": "(optional) Explicit GUI mode: 'dry-run' | 'background' | 'drive'.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        node_id = str(args.get("node_id") or "").strip()
        name = str(args.get("name") or "").strip()
        role = str(args.get("role") or "").strip()
        window_title = str(args.get("window_title") or "").strip()
        try:
            gui_mode = normalize_gui_mode(args.get("gui_mode"))
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        if not (node_id or name or role):
            return ToolResult(success=False, message="Provide 'node_id', 'name', or 'role' to focus an element.")

        hints = await asyncio.to_thread(_active_window_hints, window_title)
        elem, err = await _resolve_ui_element(
            node_id=node_id, name=name, role=role, window_title=window_title, hints=hints
        )
        if not elem:
            return ToolResult(success=False, message=err or "UI element not found.")

        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        label = elem.get("name") or elem.get("role") or elem.get("node_id") or "UI Element"
        bounds = _valid_bounds(elem)
        if bounds:
            bx, by, bw, bh = bounds
            await hub.emit_overlay_highlight(bx, by, bw, bh, label=f"Focus: {label}", task_id=task_id)

        if gui_mode == GUI_MODE_DRY_RUN:
            await hub.emit_overlay_status("dry-run", f"[dry-run] Would focus {label}", task_id=task_id)
            return ToolResult(
                success=True,
                data={
                    "gui_mode": GUI_MODE_DRY_RUN,
                    "dry_run": True,
                    "planned_action": "focus",
                    "element": elem,
                },
                message=f"[dry-run] Planned focus on '{label}'.",
            )

        if gui_mode == GUI_MODE_DRIVE and bounds is not None:
            bx, by, bw, bh = bounds
            cx = bx + bw // 2
            cy = by + bh // 2
            speed = get_default_cursor_speed()
            abort_ev, pause_ev = get_current_run_events()
            loop = asyncio.get_running_loop()
            on_tick = _make_cursor_tick_cb(loop, speed, task_id)
            try:
                fx, fy = await asyncio.to_thread(
                    get_x11_driver().click, cx, cy, "left", 1, speed, abort_ev, pause_ev, on_tick
                )
            except UserAbortError as exc:
                await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
                return _abort_result(exc)
            await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=True, button="left", task_id=task_id)
            return ToolResult(
                success=True,
                data={"focused": True, "method": "xtest", "gui_mode": GUI_MODE_DRIVE, "x": fx, "y": fy, "element": elem},
                message=f"Focused '{label}' via XTest click at ({fx}, {fy}).",
            )

        res = await get_atspi_bridge().focus_element(
            node_id=elem.get("node_id") or node_id,
            name=elem.get("name") or name,
            role=elem.get("role") or role,
            window_title=window_title or hints.get("title") or "",
            pid=hints.get("pid"),
        )
        return ToolResult(
            success=bool(res.get("ok")),
            data={"focused": bool(res.get("focused")), "element": elem},
            message=f"Focused '{label}'." if res.get("focused") else f"Highlighted '{label}' (grab_focus={res.get('focused')}).",
        )


class VisionLocateTool(Tool):
    name = "vision_locate"
    domain = "desktop"
    risk_tier = RISK_READ_ONLY
    description = (
        "Locate a UI element visually using an in-memory active-window screenshot and vision LLM "
        "when AT-SPI2 reports a stub tree or cannot find the target. Returns clamped screen (x, y) and bounds."
    )
    parameters_schema = {
        "target": "Visual description or label of the UI element to locate (e.g. 'Submit button', 'Search bar').",
        "window_title": "(optional) Target window title substring. Defaults to active window.",
        "grid": "(optional) Overlay a coordinate grid on the capture (uses pixel coordinates). Default false (0-1000 normalized).",
    }

    def __init__(self):
        super().__init__()
        self.llm_client = None

    async def execute(self, args: Dict) -> ToolResult:
        target = str(args.get("target") or args.get("name") or "").strip()
        window_title = str(args.get("window_title") or "").strip()
        draw_grid = bool(_to_bool(args.get("grid"), False))
        if not target:
            return ToolResult(success=False, message="'target' description is required for vision_locate.")

        llm_client = _get_llm_client(self)
        if llm_client is None:
            return ToolResult(success=False, message="LLM client is not configured for vision_locate.")

        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        hints = await asyncio.to_thread(_active_window_hints, window_title)
        cache = get_element_cache()
        cached_vis = cache.get_vision(hints, target)
        if cached_vis is not None:
            cached_vis["cached"] = True
            b = cached_vis["bounds"]
            label = cached_vis.get("label") or target
            await hub.emit_overlay_highlight(
                b["x"], b["y"], b["w"], b["h"],
                label=f"Vision: {label}",
                task_id=task_id,
            )
            return ToolResult(
                success=True,
                data=cached_vis,
                message=(
                    f"Located '{label}' at ({cached_vis['screen_x']}, {cached_vis['screen_y']}) "
                    f"(cached)."
                ),
            )

        await hub.emit_overlay_status("executing", f"Vision locating: {target}", task_id=task_id)

        res = await get_vision_locator().locate(
            target,
            llm_client,
            window_title=window_title,
            draw_grid=draw_grid,
        )
        if not res.get("ok"):
            return ToolResult(success=False, data=res, message=res.get("error") or f"Could not locate '{target}'.")

        cache.put_vision(res.get("window") or hints, target, res)

        b = res["bounds"]
        label = res.get("label") or target
        await hub.emit_overlay_highlight(
            b["x"], b["y"], b["w"], b["h"],
            label=f"Vision: {label}",
            task_id=task_id,
        )
        return ToolResult(
            success=True,
            data=res,
            message=(
                f"Located '{label}' at ({res['screen_x']}, {res['screen_y']}) "
                f"via {res.get('model') or 'vision model'}."
            ),
        )


ALL_GUI_TOOLS = [
    GetUITreeTool(),
    FindUIElementsTool(),
    ClickUIElementTool(),
    SetUITextTool(),
    FocusUIElementTool(),
    VisionLocateTool(),
]
