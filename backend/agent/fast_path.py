"""
Deterministic Sub-Second Fast-Path Command Router.

Matches unambiguous single-step voice/text OS commands (app launch, volume,
media playback, window control, screenshot, clipboard read, system metrics)
in < 10ms without round-tripping through the local LLM.

Security invariant: this module NEVER executes anything and NEVER bypasses
PolicyEngine / `is_step_auto_safe()`. Every matched action is validated by the
caller through the same approval gates as LLM-planned actions.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple


# Common spoken app name aliases (normalized lowercase -> candidate lookup terms)
_APP_ALIASES: Dict[str, List[str]] = {
    "google chrome": ["google-chrome", "Google Chrome", "chrome"],
    "chrome": ["google-chrome", "Google Chrome", "chrome"],
    "chrome browser": ["google-chrome", "Google Chrome"],
    "chromium": ["chromium", "chromium-browser", "Chromium"],
    "firefox": ["firefox", "Firefox"],
    "firefox browser": ["firefox", "Firefox"],
    "mozilla firefox": ["firefox", "Firefox"],
    "brave": ["brave-browser", "Brave"],
    "brave browser": ["brave-browser", "Brave"],
    "edge": ["microsoft-edge", "Edge"],
    "microsoft edge": ["microsoft-edge", "Edge"],
    "vs code": ["code", "Visual Studio Code"],
    "vscode": ["code", "Visual Studio Code"],
    "visual studio code": ["code", "Visual Studio Code"],
    "code": ["code", "Visual Studio Code"],
    "files": ["org.gnome.Nautilus", "nautilus", "Files"],
    "file manager": ["org.gnome.Nautilus", "nautilus", "Files"],
    "nautilus": ["org.gnome.Nautilus", "nautilus", "Files"],
    "calculator": ["org.gnome.Calculator", "gnome-calculator", "Calculator"],
    "calc": ["org.gnome.Calculator", "gnome-calculator", "Calculator"],
    "settings": ["org.gnome.Settings", "gnome-control-center", "Settings"],
    "system settings": ["org.gnome.Settings", "gnome-control-center", "Settings"],
    "text editor": ["org.gnome.TextEditor", "gnome-text-editor", "gedit", "Text Editor"],
    "notepad": ["org.gnome.TextEditor", "gnome-text-editor", "gedit", "Text Editor"],
    "editor": ["org.gnome.TextEditor", "gnome-text-editor", "gedit", "Text Editor"],
    "terminal": ["gnome-terminal", "Terminal"],
    "gnome terminal": ["gnome-terminal", "Terminal"],
    "spotify": ["spotify", "Spotify"],
    "vlc": ["vlc", "VLC"],
    "discord": ["discord", "Discord"],
    "slack": ["slack", "Slack"],
    "telegram": ["telegram-desktop", "org.telegram.desktop", "Telegram"],
    "libreoffice": ["libreoffice", "LibreOffice"],
    "gimp": ["gimp", "GIMP"],
    "blender": ["blender", "Blender"],
    "system monitor": ["gnome-system-monitor", "System Monitor"],
}

# Polite prefixes/fillers commonly added in voice transcripts (applied repeatedly)
_LEAD_FILLER_RE = re.compile(
    r"^(?:(?:hi|hello|hey|yo|ok|okay|alright|jarvis|aegis|netrunner|please|"
    r"can you|could you|would you|will you|just|kindly|go ahead and|"
    r"i want you to|i need you to)\b[\s,.:;!?]*)+",
    re.IGNORECASE,
)
_TAIL_FILLER_RE = re.compile(
    r"[\s,.:;!?]+(?:please|for me|right now|now|thanks|thank you|buddy|boss|sir)$",
    re.IGNORECASE,
)

# Multi-clause / shell-meta / path / argument markers -> NEVER fast-path
_REJECT_RE = re.compile(
    r"(;|&&|\|\||\||`|\$\(|\\|/|--|\b(?:and then|then|after that|and also|and go|and open|"
    r"and navigate|and search|and type|and click|and play|and close|and summarize|"
    r"and write|and create|and delete|navigate to|go to|search for|looking for|in order to|"
    r"with args|with flag|with option|passing|execute command)\b)",
    re.IGNORECASE,
)

_NUMBER_WORDS = {
    "zero": 0, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "seventy five": 75, "eighty": 80, "ninety": 90, "hundred": 100, "full": 100,
    "max": 100, "maximum": 100, "half": 50,
}

# Strict single-command patterns
_LAUNCH_RE = re.compile(
    r"^(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+|my\s+)?([a-z0-9][a-z0-9 .+\-]{0,40}?)(?:\s+(?:app|application|program|software))?$",
    re.IGNORECASE,
)
_FOCUS_RE = re.compile(
    r"^(?:focus|switch to|bring up|show)\s+(?:the\s+|my\s+)?([a-z0-9][a-z0-9 .+\-]{0,40}?)(?:\s+window)?$",
    re.IGNORECASE,
)
_VOL_SET_RE = re.compile(
    r"^(?:(?:set|put|change|adjust)\s+(?:the\s+)?(?:volume|sound|audio)(?:\s+level)?(?:\s+to)?|(?:volume|sound|audio)(?:\s+level)?(?:\s+to)?)\s*(\d{1,3}|zero|ten|fifteen|twenty(?:\s+five)?|thirty|forty|fifty|sixty|seventy(?:\s+five)?|eighty|ninety|hundred|full|max|maximum|half)\s*(?:percent|%)?$",
    re.IGNORECASE,
)
_VOL_UP_RE = re.compile(
    r"^(?:turn\s+up\s+(?:the\s+)?(?:volume|sound|audio)|turn\s+(?:the\s+)?(?:volume|sound|audio)\s+up|(?:increase|raise|boost)\s+(?:the\s+)?(?:volume|sound|audio)|make\s+it\s+louder|volume\s+up|louder)(?:\s+(?:by\s+)?(\d{1,2})\s*(?:percent|%)?)?$",
    re.IGNORECASE,
)
_VOL_DOWN_RE = re.compile(
    r"^(?:turn\s+down\s+(?:the\s+)?(?:volume|sound|audio)|turn\s+(?:the\s+)?(?:volume|sound|audio)\s+down|(?:decrease|lower|reduce)\s+(?:the\s+)?(?:volume|sound|audio)|make\s+it\s+(?:quieter|softer)|volume\s+down|quieter|softer)(?:\s+(?:by\s+)?(\d{1,2})\s*(?:percent|%)?)?$",
    re.IGNORECASE,
)
_VOL_MUTE_RE = re.compile(
    r"^mute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers|system))?$",
    re.IGNORECASE,
)
_VOL_UNMUTE_RE = re.compile(
    r"^unmute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers|system))?$",
    re.IGNORECASE,
)
_VOL_TOGGLE_MUTE_RE = re.compile(r"^toggle\s+mute$", re.IGNORECASE)
_VOL_GET_RE = re.compile(
    r"^(?:what(?:'s| is)\s+(?:the\s+)?volume|(?:check|get|show)\s+(?:the\s+)?volume)$",
    re.IGNORECASE,
)

_MEDIA_PAUSE_RE = re.compile(
    r"^(?:pause(?:\s+(?:the\s+)?(?:music|media|song|track|audio|video|playback))?|stop\s+(?:the\s+)?(?:music|media|song|track|audio|video|playback))$",
    re.IGNORECASE,
)
_MEDIA_PLAY_RE = re.compile(
    r"^(?:play|resume)(?:\s+(?:the\s+)?(?:music|media|song|track|audio|video|playback))?$",
    re.IGNORECASE,
)
_MEDIA_TOGGLE_RE = re.compile(r"^(?:play\s*[/\- ]\s*pause|toggle\s+(?:music|media|playback))$", re.IGNORECASE)
_MEDIA_NEXT_RE = re.compile(
    r"^(?:next|skip)(?:\s+(?:the\s+)?(?:song|track|video|media))?$",
    re.IGNORECASE,
)
_MEDIA_PREV_RE = re.compile(
    r"^(?:previous|prev|last)(?:\s+(?:the\s+)?(?:song|track|video|media))?$",
    re.IGNORECASE,
)

_WIN_MIN_RE = re.compile(r"^minimi[sz]e(?:\s+(?:this|the|current|active))?\s+window$", re.IGNORECASE)
_WIN_MAX_RE = re.compile(r"^maximi[sz]e(?:\s+(?:this|the|current|active))?\s+window$", re.IGNORECASE)
_WIN_RESTORE_RE = re.compile(r"^(?:restore|unmaximi[sz]e)(?:\s+(?:this|the|current|active))?\s+window$", re.IGNORECASE)
_WIN_CLOSE_RE = re.compile(r"^close(?:\s+(?:this|the|current|active))?\s+window$", re.IGNORECASE)
_WIN_LIST_RE = re.compile(r"^(?:list|show|what are)(?:\s+(?:all|the|my|open))*\s+windows$", re.IGNORECASE)

_SCREENSHOT_RE = re.compile(r"^(?:take|capture|grab)\s+(?:a\s+)?(?:screen\s*shot|screenshot)$", re.IGNORECASE)
_CLIP_READ_RE = re.compile(
    r"^(?:read|show|check|what(?:'s| is)\s+(?:in|on))\s+(?:the\s+|my\s+)?clipboard$",
    re.IGNORECASE,
)
_SYS_METRICS_RE = re.compile(
    r"^(?:(?:check|show|get)\s+(?:my\s+|the\s+)?|what(?:'s| is)\s+(?:my\s+|the\s+)?)(?:cpu|ram|memory|disk|system)(?:\s+(?:usage|status|metrics|stats|load|info))?$",
    re.IGNORECASE,
)
_LIST_APPS_RE = re.compile(
    r"^(?:list|show)\s+(?:all\s+|my\s+)?(?:installed\s+)?(?:apps|applications)$",
    re.IGNORECASE,
)

# Words after "open" that refer to generic UI/files/web rather than an installed desktop app
_NON_APP_TARGETS = {
    "it", "that", "this", "them", "something", "anything", "file", "folder",
    "directory", "document", "pdf", "tab", "new tab", "window", "new window",
    "page", "link", "website", "site", "url", "report", "reports", "thread",
    "chat", "menu", "room", "a good room", "good room", "email", "inbox",
    "youtube", "google", "reddit", "twitter", "github", "gmail", "maps",
    "download", "downloads", "documents", "desktop", "home",
}


def strip_command_fillers(text: str) -> str:
    """Strip polite voice filler words and trailing punctuation without altering intent."""
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if not s:
        return ""
    prev = None
    while prev != s:
        prev = s
        s = _LEAD_FILLER_RE.sub("", s).strip()
        s = re.sub(r"[.!?]+$", "", s).strip()
        s = _TAIL_FILLER_RE.sub("", s).strip()
        s = re.sub(r"^[,;:\s]+|[,;:\s.!?]+$", "", s).strip()
    return s


def _default_resolve_app(app_query: str) -> Tuple[Optional[List[str]], Optional[Dict]]:
    from tools.desktop_tools import LaunchAppTool
    return LaunchAppTool._resolve_launch_argv(app_query)


_VERSIONED_INTERP_RE = re.compile(
    r"^(?:python|ruby|perl|php|node|nodejs|bash|sh|zsh|dash|fish|csh|tcsh|ksh|lua|tclsh|wish|pwsh)\d*(?:\.\d+)*$",
    re.IGNORECASE,
)


def _match_launch_target(
    raw_target: str,
    resolve_app: Callable[[str], Tuple[Optional[List[str]], Optional[Dict]]],
) -> Optional[Tuple[str, str]]:
    """
    Resolve a spoken app phrase to (tool_app_arg, display_name).
    Returns None if the phrase does not correspond to a real installed app.
    """
    key = raw_target.strip().lower()
    if not key or key in _NON_APP_TARGETS:
        return None
    # Strip trailing articles/junk
    if len(key.split()) > 4:
        return None

    candidates = list(_APP_ALIASES.get(key, []))
    if raw_target.strip() not in candidates:
        candidates.append(raw_target.strip())

    # Require exact name/id/executable match for all aliases so e.g. "code"
    # never accidentally substring-matches an unrelated app like "OpenCode".
    import os
    for cand in candidates:
        argv, matched = resolve_app(cand)
        if not argv:
            continue
        cand_low = cand.lower()
        exe_low = os.path.basename(argv[0]).lower()
        if matched is not None:
            name_low = str(matched.get("name") or "").lower()
            id_low = str(matched.get("id") or "").lower()
            if cand_low in (name_low, id_low, exe_low):
                return cand, str(matched.get("name") or cand)
        elif key == exe_low or cand_low == exe_low:
            return cand, os.path.basename(argv[0])

    # Fallback: allow substring match ONLY for multi-word / longer user phrases (>= 6 chars)
    # when the candidate itself isn't a short ambiguous alias.
    if len(key) >= 6:
        argv, matched = resolve_app(raw_target.strip())
        if argv and matched is not None:
            name_low = str(matched.get("name") or "").lower()
            id_low = str(matched.get("id") or "").lower()
            if key in name_low or key in id_low:
                return raw_target.strip(), str(matched.get("name") or raw_target.strip())
    return None


_ONSCREEN_CLICK_RE = re.compile(
    r"^(?:open|click(?:\s+on)?|select|choose|pick|press|tap|hit|go\s+to)\s+(?:the\s+)?(.+?)(?:\s+(?:button|tab|link|option|item|tile|card))?$",
    re.IGNORECASE,
)

_INTERACTIVE_ROLES = {
    "push button", "button", "link", "list item", "menu item", "page tab",
    "tab", "toggle button", "radio button", "check box", "combo box",
    "icon", "table cell", "tree item", "option", "heading",
}

_NON_ONSCREEN_TARGETS = {
    "it", "that", "this", "there", "here", "one", "something", "anything",
    "me", "up", "down", "back", "forward", "home", "next", "previous",
    "terminal", "shell", "bash", "sh", "zsh", "sudo", "root",
    "a new tab", "new tab", "tab", "window", "new window",
    "settings app", "browser", "dark mode", "light mode", "file", "folder",
}


def extract_onscreen_click_target(user_input: str) -> Optional[str]:
    """
    Extract a short UI element label from a follow-up voice command such as
    'open Guest Profile', 'click Continue', 'select Work', or 'press Sign In'.
    Returns None for shells, paths, multi-clause directives, or generic phrases.
    """
    raw = (user_input or "").strip()
    if not raw or len(raw) > 80:
        return None
    if _REJECT_RE.search(raw):
        return None
    cleaned = strip_command_fillers(raw)
    if not cleaned:
        return None
    m = _ONSCREEN_CLICK_RE.match(cleaned)
    if not m:
        return None
    target = m.group(1).strip(" '\"?.!,")
    if not target or len(target) < 2 or len(target) > 48:
        return None
    if len(target.split()) > 5:
        return None
    low = target.lower()
    if low in _NON_ONSCREEN_TARGETS or low in _NON_APP_TARGETS:
        return None
    if "/" in target or "\\" in target:
        return None
    return target


def pick_best_onscreen_match(target: str, elements: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Rank AT-SPI UI elements returned by `find_ui_elements` for a spoken target label.
    Prefers exact match > word-boundary/prefix > substring, and interactive roles.
    Returns None when no element is a credible match.
    """
    t = (target or "").strip().lower()
    if not t or not elements:
        return None
    t_tokens = set(re.findall(r"[a-z0-9]+", t))
    if not t_tokens:
        return None

    best_score = -1
    best_el: Optional[Dict[str, Any]] = None

    for el in elements:
        if not isinstance(el, dict):
            continue
        node_id = str(el.get("node_id") or "").strip()
        label = str(el.get("name") or el.get("text") or el.get("label") or "").strip()
        if not node_id or not label:
            continue
        ll = label.lower()
        role = str(el.get("role") or "").strip().lower()
        l_tokens = set(re.findall(r"[a-z0-9]+", ll))

        score = 0
        if ll == t:
            score = 100
        elif ll.startswith(t + " ") or ll.endswith(" " + t):
            score = 85
        elif t_tokens and t_tokens.issubset(l_tokens):
            score = 75 if len(l_tokens) <= len(t_tokens) + 2 else 55
        elif t in ll and len(t) >= 4:
            score = 45
        else:
            continue

        if role in _INTERACTIVE_ROLES:
            score += 15
        if el.get("clickable") is True or el.get("enabled") is True:
            score += 5
        if el.get("visible") is False:
            continue

        if score > best_score:
            best_score = score
            best_el = el

    return best_el if best_score >= 60 else None


def match_fast_path(
    user_input: str,
    *,
    resolve_app: Optional[Callable[[str], Tuple[Optional[List[str]], Optional[Dict]]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Match a clean single-step desktop/system command.

    Returns dict or None:
        {
            "tool": str,
            "args": dict,
            "goal": str,
            "description": str,
            "spoken_ack": str,
            "format_reply": Callable[[ToolResult], str],  # optional
        }
    """
    raw = (user_input or "").strip()
    if not raw or len(raw) > 120:
        return None
    # Allow the exact idiomatic media phrase "play/pause" without opening "/" to paths
    reject_probe = re.sub(r"\bplay\s*/\s*pause\b", "play pause", raw, flags=re.IGNORECASE)
    if _REJECT_RE.search(reject_probe):
        return None

    cleaned = strip_command_fillers(raw)
    if not cleaned:
        return None

    # 1. Volume controls
    m = _VOL_SET_RE.match(cleaned)
    if m:
        val_raw = m.group(1).lower().strip()
        lvl = _NUMBER_WORDS.get(val_raw)
        if lvl is None:
            try:
                lvl = max(0, min(150, int(val_raw)))
            except ValueError:
                lvl = None
        if lvl is not None:
            return {
                "tool": "volume_control",
                "args": {"action": "set", "level": lvl},
                "goal": f"Set volume to {lvl}%",
                "description": f"Set system volume to {lvl}%",
                "spoken_ack": f"Volume set to {lvl} percent.",
            }

    m = _VOL_UP_RE.match(cleaned)
    if m:
        lvl = int(m.group(1)) if m.group(1) else 10
        return {
            "tool": "volume_control",
            "args": {"action": "up", "level": lvl},
            "goal": "Turn volume up",
            "description": f"Increase system volume by {lvl}%",
            "spoken_ack": "Volume up.",
        }

    m = _VOL_DOWN_RE.match(cleaned)
    if m:
        lvl = int(m.group(1)) if m.group(1) else 10
        return {
            "tool": "volume_control",
            "args": {"action": "down", "level": lvl},
            "goal": "Turn volume down",
            "description": f"Decrease system volume by {lvl}%",
            "spoken_ack": "Volume down.",
        }

    if _VOL_MUTE_RE.match(cleaned):
        return {
            "tool": "volume_control",
            "args": {"action": "mute"},
            "goal": "Mute audio",
            "description": "Mute system audio",
            "spoken_ack": "Muted.",
        }
    if _VOL_UNMUTE_RE.match(cleaned):
        return {
            "tool": "volume_control",
            "args": {"action": "unmute"},
            "goal": "Unmute audio",
            "description": "Unmute system audio",
            "spoken_ack": "Unmuted.",
        }
    if _VOL_TOGGLE_MUTE_RE.match(cleaned):
        return {
            "tool": "volume_control",
            "args": {"action": "toggle_mute"},
            "goal": "Toggle mute",
            "description": "Toggle system mute state",
            "spoken_ack": "Toggled mute.",
        }
    if _VOL_GET_RE.match(cleaned):
        return {
            "tool": "volume_control",
            "args": {"action": "get"},
            "goal": "Check volume",
            "description": "Get current system volume",
            "spoken_ack": "",
        }

    # 2. Media controls
    if _MEDIA_PAUSE_RE.match(cleaned):
        return {
            "tool": "media_control",
            "args": {"action": "pause"},
            "goal": "Pause media",
            "description": "Pause media playback",
            "spoken_ack": "Paused.",
        }
    if _MEDIA_PLAY_RE.match(cleaned):
        return {
            "tool": "media_control",
            "args": {"action": "play"},
            "goal": "Resume media",
            "description": "Play or resume media playback",
            "spoken_ack": "Playing.",
        }
    if _MEDIA_TOGGLE_RE.match(cleaned):
        return {
            "tool": "media_control",
            "args": {"action": "play_pause"},
            "goal": "Toggle media playback",
            "description": "Toggle media play/pause",
            "spoken_ack": "Toggled playback.",
        }
    if _MEDIA_NEXT_RE.match(cleaned):
        return {
            "tool": "media_control",
            "args": {"action": "next"},
            "goal": "Next track",
            "description": "Skip to next media track",
            "spoken_ack": "Next track.",
        }
    if _MEDIA_PREV_RE.match(cleaned):
        return {
            "tool": "media_control",
            "args": {"action": "previous"},
            "goal": "Previous track",
            "description": "Go to previous media track",
            "spoken_ack": "Previous track.",
        }

    # 3. Window actions
    if _WIN_MIN_RE.match(cleaned):
        return {
            "tool": "window_action",
            "args": {"action": "minimize"},
            "goal": "Minimize window",
            "description": "Minimize active window",
            "spoken_ack": "Window minimized.",
        }
    if _WIN_MAX_RE.match(cleaned):
        return {
            "tool": "window_action",
            "args": {"action": "maximize"},
            "goal": "Maximize window",
            "description": "Maximize active window",
            "spoken_ack": "Window maximized.",
        }
    if _WIN_RESTORE_RE.match(cleaned):
        return {
            "tool": "window_action",
            "args": {"action": "restore"},
            "goal": "Restore window",
            "description": "Restore active window",
            "spoken_ack": "Window restored.",
        }
    if _WIN_CLOSE_RE.match(cleaned):
        return {
            "tool": "window_action",
            "args": {"action": "close"},
            "goal": "Close window",
            "description": "Close active window",
            "spoken_ack": "Closed window.",
        }
    if _WIN_LIST_RE.match(cleaned):
        return {
            "tool": "list_windows",
            "args": {},
            "goal": "List open windows",
            "description": "List open desktop windows",
            "spoken_ack": "",
        }

    # 4. Read-only quick commands
    if _SCREENSHOT_RE.match(cleaned):
        return {
            "tool": "take_screenshot",
            "args": {"mode": "full"},
            "goal": "Take screenshot",
            "description": "Capture a full-screen screenshot",
            "spoken_ack": "Screenshot saved.",
        }
    if _CLIP_READ_RE.match(cleaned):
        return {
            "tool": "clipboard_read",
            "args": {},
            "goal": "Read clipboard",
            "description": "Read system clipboard content",
            "spoken_ack": "",
        }
    if _SYS_METRICS_RE.match(cleaned):
        return {
            "tool": "system_metrics",
            "args": {},
            "goal": "Check system metrics",
            "description": "Read CPU, RAM, and disk usage",
            "spoken_ack": "",
        }
    if _LIST_APPS_RE.match(cleaned):
        return {
            "tool": "list_installed_apps",
            "args": {},
            "goal": "List installed apps",
            "description": "List installed desktop applications",
            "spoken_ack": "",
        }

    # 5. Launch installed app (strictly resolved against .desktop entries / PATH)
    m = _LAUNCH_RE.match(cleaned)
    if m:
        resolver = resolve_app or _default_resolve_app
        target_phrase = m.group(1).strip()
        # Extra guard: ignore sentences that look like file/folder paths (allow versioned interpreters like python3.12 so they hit the gated 1-step approval path fast)
        if not target_phrase or ("." in target_phrase and not _VERSIONED_INTERP_RE.match(target_phrase)):
            return None
        resolved = _match_launch_target(target_phrase, resolver)
        if resolved is not None:
            app_arg, display_name = resolved
            return {
                "tool": "launch_app",
                "args": {"app": app_arg},
                "goal": f"Open {display_name}",
                "description": f"Launch {display_name}",
                "spoken_ack": f"Opening {display_name}.",
            }

    # 6. Focus window (only explicit "switch to X" / "focus X" for a window or installed app)
    m = _FOCUS_RE.match(cleaned)
    if m:
        win_target = m.group(1).strip()
        if win_target and win_target.lower() not in _NON_APP_TARGETS and len(win_target.split()) <= 3:
            if not re.match(r"^(?:show|bring up)\s+", cleaned, re.IGNORECASE):
                explicit_win = bool(re.search(r"\bwindow$", cleaned, re.IGNORECASE))
                resolver = resolve_app or _default_resolve_app
                resolved = None if explicit_win else _match_launch_target(win_target, resolver)
                if explicit_win or resolved is not None:
                    display = resolved[1] if resolved is not None else win_target
                    return {
                        "tool": "focus_window",
                        "args": {"title": win_target},
                        "goal": f"Focus {display}",
                        "description": f"Switch focus to window '{win_target}'",
                        "spoken_ack": f"Switching to {display}.",
                    }

    return None
