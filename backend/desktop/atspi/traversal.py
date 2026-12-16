"""AT-SPI2 tree traversal, window discovery, node inspection, and node resolution."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from desktop.atspi.constants import (
    ACTIVATION_ACTIONS,
    IMPORTANT_STATES,
    INTERACTIVE_ROLES,
    TEXT_INPUT_ROLES,
)


def parse_origin(raw: Any) -> Optional[Tuple[int, int]]:
    """Parse an optional `[x, y]` window origin into a `(x, y)` int tuple."""
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return int(raw[0]), int(raw[1])
        except Exception:
            return None
    return None


def safe_states(node: Any) -> List[str]:
    """Return sorted important AT-SPI state names for `node`."""
    out: List[str] = []
    try:
        st_set = node.get_state_set()
        if st_set:
            for st in st_set.get_states():
                sname = str(getattr(st, "value_nick", st)).lower().replace("_", "-")
                if sname in IMPORTANT_STATES:
                    out.append(sname)
    except Exception:
        pass
    return sorted(set(out))


def safe_bounds(
    node: Any,
    atspi_mod: Any,
    window_origin: Optional[Tuple[int, int]] = None,
) -> Optional[Dict[str, int]]:
    """Extract screen-space bounding box `{x, y, w, h}`, falling back to window-relative + origin."""
    try:
        comp = node.get_component_iface()
        if not comp:
            return None
        rect_scr = comp.get_extents(atspi_mod.CoordType.SCREEN)
        sx, sy, sw, sh = int(rect_scr.x), int(rect_scr.y), int(rect_scr.width), int(rect_scr.height)
        if sx != 0 or sy != 0:
            return {"x": sx, "y": sy, "w": sw, "h": sh}

        # GTK4 on X11 often returns (0, 0) for CoordType.SCREEN while CoordType.WINDOW is accurate.
        rect_win = comp.get_extents(atspi_mod.CoordType.WINDOW)
        wx, wy, ww, wh = int(rect_win.x), int(rect_win.y), int(rect_win.width), int(rect_win.height)
        if window_origin is not None and (wx != 0 or wy != 0 or window_origin != (0, 0)):
            return {
                "x": int(window_origin[0]) + wx,
                "y": int(window_origin[1]) + wy,
                "w": ww if ww > 0 else sw,
                "h": wh if wh > 0 else sh,
            }
        if wx != 0 or wy != 0:
            # Window-relative coords exist, but screen origin is unknown; omit fake (0, 0) screen bounds
            return None
        return {"x": sx, "y": sy, "w": sw, "h": sh}
    except Exception:
        return None


def safe_actions(node: Any, atspi_mod: Any) -> List[str]:
    """Return up to 8 AT-SPI action names supported by `node`."""
    actions: List[str] = []
    try:
        act = node.get_action_iface()
        if act:
            n = atspi_mod.Action.get_n_actions(act)
            for idx in range(min(n, 8)):
                aname = atspi_mod.Action.get_action_name(act, idx)
                if aname:
                    actions.append(str(aname))
    except Exception:
        pass
    return actions


def safe_text(node: Any, role_name: str, atspi_mod: Any) -> str:
    """Extract node text or value, redacting password/protected fields as `***`."""
    role_l = (role_name or "").strip().lower()
    if role_l in ("password text", "password"):
        return "***"
    try:
        st_set = node.get_state_set()
        if st_set is not None:
            for s in st_set.get_states():
                sn = str(s.value_nick if hasattr(s, "value_nick") else s).lower()
                if sn in ("protected", "secret"):
                    return "***"
    except Exception:
        pass
    try:
        txt = node.get_text_iface()
        if txt:
            cnt = atspi_mod.Text.get_character_count(txt)
            if cnt > 0:
                return str(atspi_mod.Text.get_text(txt, 0, min(cnt, 160)))
    except Exception:
        pass
    try:
        val = node.get_value_iface()
        if val:
            return str(val.get_current_value())
    except Exception:
        pass
    return ""


def find_target_window(
    atspi_mod: Any,
    window_title: str = "",
    pid: Optional[int] = None,
    wm_class: str = "",
) -> Tuple[str, Optional[int], Any, Any]:
    """Locate the best matching `(app_name, pid, app_obj, window_obj)` on the AT-SPI desktop."""
    desktop = atspi_mod.get_desktop(0)
    n_apps = desktop.get_child_count()
    needle_title = (window_title or "").strip().lower()
    needle_class = (wm_class or "").strip().lower()

    candidates: List[Tuple[int, str, Any, Any]] = []
    for i in range(n_apps):
        app = desktop.get_child_at_index(i)
        if app is None:
            continue
        try:
            app_name = str(app.get_name() or "")
            app_pid = int(app.get_process_id())
            n_wins = app.get_child_count()
        except Exception:
            continue

        if app_name in ("gnome-shell", "mutter-x11-frames", "gsd-keyboard", "ibus-x11"):
            if not needle_title or needle_title not in app_name.lower():
                continue

        for w_idx in range(n_wins):
            win = app.get_child_at_index(w_idx)
            if win is None:
                continue
            try:
                w_title = str(win.get_name() or "")
                states = safe_states(win)
                score = 0
                if pid is not None and app_pid == int(pid):
                    score += 100
                if needle_title and needle_title == w_title.lower():
                    score += 80
                elif needle_title and needle_title in w_title.lower():
                    score += 45
                if needle_class and (needle_class in app_name.lower() or app_name.lower() in needle_class):
                    score += 35
                if "active" in states:
                    score += 25
                candidates.append((score, app_name, app, win))
            except Exception:
                continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    has_explicit_filter = pid is not None or bool(needle_title) or bool(needle_class)
    if not candidates or (has_explicit_filter and candidates[0][0] < 35):
        # Also check matching app with 0 exposed window children (stub app!)
        for i in range(n_apps):
            app = desktop.get_child_at_index(i)
            if app is None:
                continue
            try:
                app_name = str(app.get_name() or "")
                app_pid = int(app.get_process_id())
                if (pid is not None and app_pid == int(pid)) or (
                    needle_class and needle_class in app_name.lower()
                ):
                    return app_name, app_pid, app, None
            except Exception:
                continue
        return "", pid, None, None

    _, best_app_name, best_app, best_win = candidates[0]
    try:
        best_pid = int(best_app.get_process_id())
    except Exception:
        best_pid = pid
    return best_app_name, best_pid, best_app, best_win


class TreeCache:
    """Holds the worker's cached AT-SPI node references and metadata for the last scanned window."""

    def __init__(self) -> None:
        self.nodes: Dict[str, Any] = {}
        self.meta: Dict[str, Dict[str, Any]] = {}
        self.scope: Dict[str, Any] = {
            "pid": None,
            "window_title": "",
            "wm_class": "",
            "window_origin": None,
        }

    def reset(
        self,
        pid: Optional[int] = None,
        window_title: str = "",
        wm_class: str = "",
        window_origin: Optional[Tuple[int, int]] = None,
    ) -> None:
        self.nodes.clear()
        self.meta.clear()
        self.scope["pid"] = pid
        self.scope["window_title"] = (window_title or "").strip().lower()
        self.scope["wm_class"] = (wm_class or "").strip().lower()
        self.scope["window_origin"] = window_origin


def collect_tree(
    atspi_mod: Any,
    cache: TreeCache,
    window_title: str = "",
    pid: Optional[int] = None,
    wm_class: str = "",
    max_nodes: int = 60,
    max_depth: int = 14,
    include_labels: bool = False,
    window_origin: Optional[Tuple[int, int]] = None,
) -> Dict[str, Any]:
    """Traverse the target window's AT-SPI tree, populating `cache` and returning compact nodes."""
    cache.reset(
        pid=pid,
        window_title=window_title,
        wm_class=wm_class,
        window_origin=window_origin,
    )
    app_name, app_pid, _app_obj, win_obj = find_target_window(
        atspi_mod, window_title=window_title, pid=pid, wm_class=wm_class
    )
    if win_obj is None:
        return {
            "ok": True,
            "app_name": app_name,
            "window_title": window_title,
            "pid": app_pid,
            "nodes": [],
        }

    try:
        resolved_title = str(win_obj.get_name() or window_title or "")
    except Exception:
        resolved_title = window_title or ""

    nodes: List[Dict[str, Any]] = []
    counter = 0

    def _walk(node: Any, depth: int) -> None:
        nonlocal counter
        if node is None or depth > max_depth or len(nodes) >= max_nodes:
            return
        try:
            role_name = str(node.get_role_name() or "").lower()
            name = str(node.get_name() or "").strip()
        except Exception:
            return

        bounds = safe_bounds(node, atspi_mod, window_origin=window_origin)
        actions = safe_actions(node, atspi_mod)
        states = safe_states(node)
        text_val = safe_text(node, role_name, atspi_mod)

        has_activation = any(a.lower() in ACTIVATION_ACTIONS for a in actions)
        if role_name == "label":
            is_interactive = has_activation or "focused" in states or "editable" in states
        else:
            is_interactive = (
                role_name in INTERACTIVE_ROLES
                or bool(actions)
                or "focused" in states
                or "editable" in states
            )
        is_label = include_labels and role_name in ("label", "status bar") and bool(name or text_val)
        has_visible_box = bounds is None or (bounds["w"] > 0 and bounds["h"] > 0)

        if (is_interactive or is_label) and has_visible_box and (
            name or text_val or actions or role_name in TEXT_INPUT_ROLES
        ):
            counter += 1
            nid = f"n{counter}"
            entry: Dict[str, Any] = {
                "node_id": nid,
                "role": role_name,
                "name": name[:120],
            }
            if text_val:
                entry["text"] = text_val[:160]
            if states:
                entry["states"] = states
            if bounds:
                entry["bounds"] = bounds
            if actions:
                entry["actions"] = actions
            nodes.append(entry)
            cache.nodes[nid] = node
            cache.meta[nid] = entry

        try:
            n_children = node.get_child_count()
        except Exception:
            n_children = 0
        for idx in range(min(n_children, 200)):
            if len(nodes) >= max_nodes:
                break
            try:
                child = node.get_child_at_index(idx)
            except Exception:
                child = None
            if child is not None:
                _walk(child, depth + 1)

    _walk(win_obj, 0)
    return {
        "ok": True,
        "app_name": app_name,
        "window_title": resolved_title,
        "pid": app_pid,
        "nodes": nodes,
    }


def resolve_node(
    atspi_mod: Any,
    cache: TreeCache,
    node_id: str = "",
    name: str = "",
    role: str = "",
    window_title: str = "",
    pid: Optional[int] = None,
    window_origin: Optional[Tuple[int, int]] = None,
) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """Resolve an AT-SPI node by `node_id` or `name`/`role`, refreshing the tree cache if needed."""
    req_title = (window_title or "").strip().lower()
    scope_mismatch = (
        (pid is not None and cache.scope.get("pid") != pid)
        or (bool(req_title) and req_title != cache.scope.get("window_title"))
    )
    if node_id and node_id in cache.nodes and not scope_mismatch:
        return cache.nodes[node_id], cache.meta.get(node_id)

    if not cache.nodes or scope_mismatch or (node_id and node_id not in cache.nodes) or name or role:
        collect_tree(
            atspi_mod,
            cache,
            window_title=window_title,
            pid=pid,
            max_nodes=140,
            include_labels=True,
            window_origin=window_origin if window_origin is not None else cache.scope.get("window_origin"),
        )

    if node_id and node_id in cache.nodes:
        return cache.nodes[node_id], cache.meta.get(node_id)

    q_name = (name or "").strip().lower()
    q_role = (role or "").strip().lower()
    # Exact name match first, then substring
    best_nid = None
    for nid, meta in cache.meta.items():
        if q_role and q_role not in (meta.get("role") or "").lower():
            continue
        m_name = (meta.get("name") or "").lower()
        m_text = (meta.get("text") or "").lower()
        if q_name and m_name == q_name:
            best_nid = nid
            break
        if q_name and (q_name in m_name or q_name in m_text) and best_nid is None:
            best_nid = nid
        elif not q_name and best_nid is None:
            best_nid = nid
    if best_nid:
        return cache.nodes.get(best_nid), cache.meta.get(best_nid)
    return None, None
