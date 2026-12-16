"""
Essential Daily Linux App Playbooks & Profiles for AEGIS Skydive (Phase 4).

Provides structured app adapters so `mode="gui"` and `launch_app` know:
- Keyboard-first shortcuts (e.g. Ctrl+L, Ctrl+T, Ctrl+F, Ctrl+S, Ctrl+Shift+T)
- Whether to prefer AT-SPI2, keyboard+vision, or MPRIS/D-Bus (`media_control`)
- Optional accessibility launch flags (e.g. `--force-renderer-accessibility`)
- Handoff hints to AEGIS's faster filesystem/terminal/media tools when appropriate
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class AppProfile:
    id: str
    name: str
    category: str  # browser | files | terminal | productivity | editor | document_viewer | utility | settings | media | comms
    strategy: str  # atspi_primary | atspi_and_shortcuts | keyboard_and_vision | mpris_first | handoff_preferred
    wm_classes: Tuple[str, ...] = ()
    desktop_ids: Tuple[str, ...] = ()
    executables: Tuple[str, ...] = ()
    shortcuts: Dict[str, str] = field(default_factory=dict)
    a11y_launch_flags: Tuple[str, ...] = ()
    prefer_mpris: bool = False
    handoff_hint: str = ""
    notes: str = ""


APP_PROFILES: Tuple[AppProfile, ...] = (
    # ── Browsers ─────────────────────────────────────────────────────────────
    AppProfile(
        id="google-chrome",
        name="Google Chrome / Chromium",
        category="browser",
        strategy="keyboard_and_vision",
        wm_classes=("google-chrome", "chromium", "chromium-browser", "brave-browser", "vivaldi-bin"),
        desktop_ids=("google-chrome", "chromium", "chromium_chromium", "brave-browser"),
        executables=("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser"),
        shortcuts={
            "address_bar": "Ctrl+L",
            "new_tab": "Ctrl+T",
            "close_tab": "Ctrl+W",
            "find": "Ctrl+F",
            "back": "Alt+Left",
            "forward": "Alt+Right",
            "reload": "Ctrl+R",
        },
        a11y_launch_flags=("--force-renderer-accessibility",),
        notes="Use keyboard shortcuts (Ctrl+L/T/W/F, Alt+Left) for navigation; use vision_locate for web page content when AT-SPI is stubbed.",
    ),
    AppProfile(
        id="firefox-nightly",
        name="Firefox",
        category="browser",
        strategy="keyboard_and_vision",
        wm_classes=("firefox", "firefox-nightly", "navigator", "firefox-esr"),
        desktop_ids=("firefox-nightly", "firefox", "firefox_firefox", "org.mozilla.firefox"),
        executables=("firefox-nightly", "firefox", "firefox-esr"),
        shortcuts={
            "address_bar": "Ctrl+L",
            "new_tab": "Ctrl+T",
            "close_tab": "Ctrl+W",
            "find": "Ctrl+F",
            "back": "Alt+Left",
            "forward": "Alt+Right",
            "reload": "Ctrl+R",
        },
        a11y_launch_flags=(),
        notes="Use keyboard shortcuts (Ctrl+L/T/W/F, Alt+Left) for browser chrome; use vision_locate for page elements if AT-SPI is stubbed.",
    ),

    # ── Files & Terminal ─────────────────────────────────────────────────────
    AppProfile(
        id="nautilus",
        name="Files (Nautilus)",
        category="files",
        strategy="atspi_and_shortcuts",
        wm_classes=("org.gnome.nautilus", "nautilus", "nemo", "thunar", "dolphin"),
        desktop_ids=("org.gnome.Nautilus", "nautilus", "nemo", "thunar"),
        executables=("nautilus", "nemo", "thunar", "dolphin"),
        shortcuts={
            "location_bar": "Ctrl+L",
            "search": "Ctrl+F",
            "new_tab": "Ctrl+T",
            "new_window": "Ctrl+N",
            "new_folder": "Ctrl+Shift+N",
            "parent_dir": "Alt+Up",
        },
        handoff_hint="Use Ctrl+L to jump to a path in Files. For bulk file search/move/copy/rename/organize, NetRunner filesystem tools are faster than GUI clicking.",
    ),
    AppProfile(
        id="terminal",
        name="Terminal",
        category="terminal",
        strategy="handoff_preferred",
        wm_classes=("org.gnome.terminal", "gnome-terminal-server", "kitty", "alacritty", "org.wezfurlong.wezterm", "konsole", "xfce4-terminal"),
        desktop_ids=("org.gnome.Terminal", "kitty", "Alacritty", "org.wezfurlong.wezterm", "org.kde.konsole"),
        executables=("gnome-terminal", "kitty", "alacritty", "wezterm", "konsole", "xfce4-terminal"),
        shortcuts={
            "new_tab": "Ctrl+Shift+T",
            "close_tab": "Ctrl+Shift+W",
            "copy": "Ctrl+Shift+C",
            "paste": "Ctrl+Shift+V",
            "interrupt": "Ctrl+C",
            "clear": "Ctrl+L",
        },
        handoff_hint="Terminal canvas is not AT-SPI readable. For running shell commands or reading output, prefer NetRunner terminal_session/shell_exec tools when possible.",
    ),

    # ── Productivity & Editors ───────────────────────────────────────────────
    AppProfile(
        id="libreoffice",
        name="LibreOffice",
        category="productivity",
        strategy="atspi_and_shortcuts",
        wm_classes=("libreoffice", "libreoffice-writer", "libreoffice-calc", "libreoffice-impress", "soffice.bin"),
        desktop_ids=("libreoffice-writer", "libreoffice-calc", "libreoffice-impress", "libreoffice-startcenter"),
        executables=("libreoffice", "soffice"),
        shortcuts={
            "save": "Ctrl+S",
            "find": "Ctrl+F",
            "print": "Ctrl+P",
            "new": "Ctrl+N",
            "open": "Ctrl+O",
            "undo": "Ctrl+Z",
        },
        notes="AT-SPI primary for toolbar/menus; prefer Ctrl+S, Ctrl+F, Ctrl+P shortcuts.",
    ),
    AppProfile(
        id="text-editor",
        name="Text Editor",
        category="editor",
        strategy="atspi_and_shortcuts",
        wm_classes=("org.gnome.texteditor", "gnome-text-editor", "gedit", "mousepad", "xed", "kate"),
        desktop_ids=("org.gnome.TextEditor", "org.gnome.gedit", "gedit"),
        executables=("gnome-text-editor", "gedit", "mousepad", "xed", "kate"),
        shortcuts={
            "save": "Ctrl+S",
            "find": "Ctrl+F",
            "replace": "Ctrl+H",
            "print": "Ctrl+P",
            "new_tab": "Ctrl+N",
            "close_tab": "Ctrl+W",
        },
        notes="AT-SPI primary; use Ctrl+S/F/P for fast document actions.",
    ),
    AppProfile(
        id="evince",
        name="Document Viewer (Evince)",
        category="document_viewer",
        strategy="atspi_and_shortcuts",
        wm_classes=("evince", "org.gnome.evince", "okular", "atril"),
        desktop_ids=("org.gnome.Evince", "evince", "okular"),
        executables=("evince", "okular", "atril"),
        shortcuts={
            "find": "Ctrl+F",
            "print": "Ctrl+P",
            "go_to_page": "Ctrl+L",
            "next_page": "Page_Down",
            "prev_page": "Page_Up",
        },
        notes="AT-SPI primary; use Ctrl+F to search PDFs and Page_Down/Page_Up to turn pages.",
    ),
    AppProfile(
        id="calculator",
        name="Calculator",
        category="utility",
        strategy="atspi_primary",
        wm_classes=("org.gnome.calculator", "gnome-calculator", "galculator", "kcalc"),
        desktop_ids=("org.gnome.Calculator", "gnome-calculator"),
        executables=("gnome-calculator", "galculator", "kcalc"),
        shortcuts={
            "clear": "Escape",
            "equals": "Return",
            "copy": "Ctrl+C",
        },
        notes="Rich AT-SPI button tree; click_ui_element with exact node_id/name works reliably.",
    ),
    AppProfile(
        id="settings",
        name="GNOME Settings",
        category="settings",
        strategy="atspi_primary",
        wm_classes=("gnome-control-center", "org.gnome.settings"),
        desktop_ids=("org.gnome.Settings", "gnome-control-center"),
        executables=("gnome-control-center",),
        shortcuts={
            "search": "Ctrl+F",
            "back": "Escape",
        },
        notes="Rich AT-SPI sidebar and toggles; use Ctrl+F to jump to a setting panel.",
    ),

    # ── Media & Comms ────────────────────────────────────────────────────────
    AppProfile(
        id="media-player",
        name="Media Player (mpv / VLC / Spotify)",
        category="media",
        strategy="mpris_first",
        wm_classes=("mpv", "vlc", "spotify", "rhythmbox", "totem"),
        desktop_ids=("mpv", "vlc", "com.spotify.Client", "spotify", "spotify_spotify"),
        executables=("mpv", "vlc", "spotify", "rhythmbox", "totem"),
        shortcuts={
            "play_pause": "space",
            "search": "Ctrl+F",
        },
        prefer_mpris=True,
        handoff_hint="Use media_control (MPRIS/playerctl) and volume_control FIRST for play/pause/next/prev/volume; use GUI/vision only for search or playlists.",
    ),
    AppProfile(
        id="comms",
        name="Comms (Discord / Slack)",
        category="comms",
        strategy="keyboard_and_vision",
        wm_classes=("discord", "slack", "telegram-desktop", "signal"),
        desktop_ids=("discord", "com.discordapp.Discord", "slack", "com.slack.Slack"),
        executables=("discord", "slack", "telegram-desktop", "signal-desktop"),
        shortcuts={
            "quick_switcher": "Ctrl+K",
            "find": "Ctrl+F",
        },
        a11y_launch_flags=("--force-renderer-accessibility",),
        notes="Electron UI; use Ctrl+K quick switcher and vision_locate for channels/buttons. Sending messages triggers safety review.",
    ),
)


def _norm(val: Any) -> str:
    return str(val or "").strip().lower()


def _matches_token(
    needle: str,
    candidates: Tuple[str, ...],
    *,
    allow_reverse: bool = True,
) -> bool:
    if not needle:
        return False
    for c in candidates:
        cl = c.lower()
        if needle == cl or cl in needle:
            return True
        if allow_reverse and len(needle) >= 4 and needle in cl:
            return True
    return False


def match_app_profile(
    *,
    wm_class: str = "",
    title: str = "",
    desktop_id: str = "",
    app_name: str = "",
    executable: str = "",
) -> Optional[AppProfile]:
    """Match an active window or app launch target to a structured AppProfile."""
    wc = _norm(wm_class)
    did = _norm(desktop_id)
    if did.endswith(".desktop"):
        did = did[:-8]
    exe = os.path.basename(_norm(executable)) if executable else ""
    aname = _norm(app_name)
    ttl = _norm(title)

    # 1. Exact/substring match on desktop_id or executable (most specific)
    for prof in APP_PROFILES:
        if did and _matches_token(did, prof.desktop_ids):
            return prof
        if exe and _matches_token(exe, prof.executables):
            return prof

    # 2. WM_CLASS or AT-SPI app_name match
    for prof in APP_PROFILES:
        if wc and _matches_token(wc, prof.wm_classes):
            return prof
        if aname and (_matches_token(aname, prof.wm_classes) or _matches_token(aname, prof.executables)):
            return prof

    # 3. Title fallback (e.g. "LibreOffice Writer", "Mozilla Firefox", "Spotify")
    if ttl:
        for prof in APP_PROFILES:
            if _matches_token(ttl, prof.wm_classes, allow_reverse=False) or _matches_token(ttl, prof.executables, allow_reverse=False):
                return prof
            if prof.id == "libreoffice" and "libreoffice" in ttl:
                return prof
            if prof.id == "settings" and ttl in ("settings", "gnome settings"):
                return prof
            if prof.id == "calculator" and "calculator" in ttl:
                return prof

    return None


def get_launch_flags_for_app(
    *,
    desktop_id: str = "",
    app_name: str = "",
    executable: str = "",
    enable_accessibility: bool = False,
) -> List[str]:
    """Return optional launch flags (such as --force-renderer-accessibility) for an app."""
    if not enable_accessibility:
        return []
    prof = match_app_profile(
        desktop_id=desktop_id,
        app_name=app_name,
        executable=executable,
    )
    if not prof:
        return []
    return list(prof.a11y_launch_flags)


def get_compact_profile_hint(active_window: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Build a token-compact profile hint dict for Planner / desktop_state."""
    if not isinstance(active_window, dict):
        return None
    prof = match_app_profile(
        wm_class=str(active_window.get("wm_class") or ""),
        title=str(active_window.get("title") or ""),
        app_name=str(active_window.get("app_name") or ""),
    )
    if not prof:
        return None
    hint: Dict[str, Any] = {
        "id": prof.id,
        "category": prof.category,
        "strategy": prof.strategy,
        "shortcuts": prof.shortcuts,
    }
    if prof.prefer_mpris:
        hint["prefer_mpris"] = True
    if prof.handoff_hint:
        hint["handoff_hint"] = prof.handoff_hint
    elif prof.notes:
        hint["notes"] = prof.notes
    return hint
