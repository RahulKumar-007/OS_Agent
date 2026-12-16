"""AT-SPI2 element action helpers executed inside the system-Python worker."""

from __future__ import annotations

from typing import Any, Dict, Optional


def perform_do_action(
    atspi_mod: Any,
    node: Optional[Any],
    meta: Optional[Dict[str, Any]],
    action_name: str = "",
) -> Dict[str, Any]:
    """Invoke an AT-SPI action on `node` (preferring `action_name` or common activation verbs)."""
    if node is None:
        return {"ok": False, "error": "UI element not found."}

    invoked = False
    invoked_name = ""
    want = (action_name or "").strip().lower()
    act = node.get_action_iface()
    if act and atspi_mod.Action.get_n_actions(act) > 0:
        chosen_idx = 0
        n_act = atspi_mod.Action.get_n_actions(act)
        for idx in range(n_act):
            an = str(atspi_mod.Action.get_action_name(act, idx) or "").lower()
            if want and want in an:
                chosen_idx = idx
                break
            if not want and an in ("click", "press", "activate", "toggle"):
                chosen_idx = idx
                break
        invoked_name = str(atspi_mod.Action.get_action_name(act, chosen_idx) or "")
        invoked = bool(atspi_mod.Action.do_action(act, chosen_idx))
    return {
        "ok": True,
        "invoked": invoked,
        "action_name": invoked_name,
        "element": meta,
    }


def perform_set_text(
    node: Optional[Any],
    meta: Optional[Dict[str, Any]],
    text: str = "",
) -> Dict[str, Any]:
    """Focus `node` and set its editable text contents via AT-SPI."""
    if node is None:
        return {"ok": False, "error": "UI text element not found."}

    focused = False
    edited = False
    try:
        comp = node.get_component_iface()
        if comp:
            focused = bool(comp.grab_focus())
    except Exception:
        pass
    try:
        ed = node.get_editable_text_iface()
        if ed:
            edited = bool(ed.set_text_contents(text))
    except Exception:
        pass
    return {
        "ok": True,
        "focused": focused,
        "atspi_edited": edited,
        "element": meta,
    }


def perform_focus_element(
    node: Optional[Any],
    meta: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Grab keyboard focus on `node` via its AT-SPI Component interface."""
    if node is None:
        return {"ok": False, "error": "UI element not found."}

    focused = False
    try:
        comp = node.get_component_iface()
        if comp:
            focused = bool(comp.grab_focus())
    except Exception:
        pass
    return {
        "ok": True,
        "focused": focused,
        "element": meta,
    }
