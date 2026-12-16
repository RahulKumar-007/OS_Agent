"""Stub/empty AT-SPI tree detection, node filtering, and toolkit accessibility checks."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence

from desktop.atspi.constants import BROWSER_OR_ELECTRON_HINTS, INTERACTIVE_ROLES


def is_browser_or_electron(app_name: str = "", wm_class: str = "") -> bool:
    """Return True when app_name or wm_class matches a known browser or Electron app."""
    haystack = f"{app_name} {wm_class}".lower()
    return any(hint in haystack for hint in BROWSER_OR_ELECTRON_HINTS)


def classify_ui_tree(
    nodes: Sequence[Dict[str, Any]],
    app_name: str = "",
    wm_class: str = "",
    toolkit_accessibility: Optional[bool] = None,
    window_title: str = "",
) -> Dict[str, Any]:
    """
    Detect stub/empty AT-SPI trees (`<= 2` interactive nodes on browsers/Electron,
    or 0 nodes when accessibility is disabled or window exposes no tree).
    """
    interactive_nodes = [
        n
        for n in nodes
        if (n.get("role") or "").lower() in INTERACTIVE_ROLES or bool(n.get("actions"))
    ]
    interactive_count = len(interactive_nodes)
    browser_like = is_browser_or_electron(app_name=app_name, wm_class=wm_class)

    if browser_like and interactive_count <= 2:
        return {
            "is_stub": True,
            "stub_reason": "browser_or_electron_stub",
            "interactive_count": interactive_count,
            "guidance": (
                f"'{wm_class or app_name or window_title}' exposed only {interactive_count} interactive "
                "AT-SPI node(s) (renderer accessibility disabled/stubbed). Do not retry get_ui_tree or find_ui_elements; "
                "use vision_locate, click_ui_element (with name), or keyboard shortcuts (press_hotkey like Ctrl+L, Ctrl+F, Tab)."
            ),
        }

    if interactive_count == 0 and len(nodes) == 0:
        if toolkit_accessibility is False:
            return {
                "is_stub": True,
                "stub_reason": "toolkit_accessibility_disabled",
                "interactive_count": 0,
                "guidance": (
                    "Window exposed 0 AT-SPI nodes (GNOME toolkit-accessibility is false; optional system setting: "
                    "gsettings set org.gnome.desktop.interface toolkit-accessibility true). "
                    "Do NOT stop or repeat AT-SPI calls: use vision_locate / click_ui_element(name=...) "
                    "or keyboard shortcuts / XTest mouse coordinates."
                ),
            }
        return {
            "is_stub": True,
            "stub_reason": "empty_tree",
            "interactive_count": 0,
            "guidance": (
                "Window exposed 0 AT-SPI nodes (custom canvas or non-accessible toolkit). "
                "Use vision_locate / click_ui_element(name=...) or keyboard shortcuts / coordinate-based mouse actions."
            ),
        }

    return {
        "is_stub": False,
        "stub_reason": None,
        "interactive_count": interactive_count,
        "guidance": None,
    }


def filter_ui_nodes(
    nodes: Sequence[Dict[str, Any]],
    query: str = "",
    role: str = "",
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Filter UI tree nodes case-insensitively by role and/or name/text query."""
    q = (query or "").strip().lower()
    r = (role or "").strip().lower()
    matches: List[Dict[str, Any]] = []
    for n in nodes:
        n_role = (n.get("role") or "").lower()
        n_name = (n.get("name") or "").lower()
        n_text = (n.get("text") or "").lower()
        if r and r not in n_role:
            continue
        if q and q not in n_name and q not in n_text and q not in n_role:
            continue
        matches.append(dict(n))
        if len(matches) >= max(1, limit):
            break
    return matches


def check_toolkit_accessibility() -> Dict[str, Any]:
    """Check GNOME `org.gnome.desktop.interface toolkit-accessibility` setting."""
    if not shutil.which("gsettings"):
        return {
            "enabled": None,
            "raw": None,
            "guidance": "gsettings not found; unable to query toolkit-accessibility.",
        }
    try:
        res = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "toolkit-accessibility"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        raw = res.stdout.strip().lower()
        if res.returncode == 0 and raw in ("true", "false"):
            enabled = raw == "true"
            guidance = (
                "AT-SPI toolkit accessibility is enabled."
                if enabled
                else "GNOME toolkit-accessibility is false. Enable with: gsettings set org.gnome.desktop.interface toolkit-accessibility true"
            )
            return {"enabled": enabled, "raw": raw, "guidance": guidance}
        return {"enabled": None, "raw": raw, "guidance": res.stderr.strip() or "Unable to read gsettings."}
    except Exception as exc:
        return {"enabled": None, "raw": None, "guidance": str(exc)}
