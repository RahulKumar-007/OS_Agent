"""
Constants, ctypes structures, key aliases, and cursor speed configuration for X11.
"""

from __future__ import annotations

import ctypes
from ctypes import CFUNCTYPE, POINTER, Structure, Union, c_int, c_long, c_ubyte, c_ulong, c_void_p
from typing import Dict


class UserAbortError(RuntimeError):
    """Raised immediately when the physical user or abort signal preempts agent input."""

    def __init__(self, message: str, reason: str = "abort_event"):
        super().__init__(message)
        self.reason = reason


CURSOR_SPEEDS: Dict[str, Dict[str, float | str]] = {
    "instant": {"min_ms": 0.0, "max_ms": 0.0, "px_per_sec": 0.0, "curve": "linear"},
    "fast": {"min_ms": 35.0, "max_ms": 180.0, "px_per_sec": 2600.0, "curve": "ease_out"},
    "normal": {"min_ms": 70.0, "max_ms": 420.0, "px_per_sec": 1200.0, "curve": "ease_in_out"},
    "human": {"min_ms": 140.0, "max_ms": 750.0, "px_per_sec": 750.0, "curve": "human"},
}

DEFAULT_TICK_SEC = 0.005
USER_MOUSE_ABORT_THRESHOLD_PX = 12.0
_DEFAULT_CURSOR_SPEED = "fast"


def get_default_cursor_speed() -> str:
    """Return the current default cursor speed preset name."""
    return _DEFAULT_CURSOR_SPEED


def set_default_cursor_speed(speed: str) -> str:
    """Validate and set the default cursor speed preset name."""
    global _DEFAULT_CURSOR_SPEED
    norm = str(speed or "").strip().lower()
    if norm not in CURSOR_SPEEDS:
        raise ValueError(
            f"Invalid cursor speed '{speed}'. Must be one of: {', '.join(CURSOR_SPEEDS.keys())}."
        )
    _DEFAULT_CURSOR_SPEED = norm
    return _DEFAULT_CURSOR_SPEED


# ── X11 C Structures & Constants ─────────────────────────────────────────────

_CURRENT_TIME = 0
_ANY_PROPERTY_TYPE = 0
_XA_ATOM = 4
_XA_CARDINAL = 6
_XA_STRING = 31
_PROP_MODE_REPLACE = 0
_CLIENT_MESSAGE = 33
_SUBSTRUCTURE_NOTIFY_MASK = 1 << 19
_SUBSTRUCTURE_REDIRECT_MASK = 1 << 20
_NET_WM_STATE_REMOVE = 0
_NET_WM_STATE_ADD = 1

_XERROR_HANDLER_TYPE = CFUNCTYPE(c_int, c_void_p, c_void_p)


class _XClassHint(Structure):
    _fields_ = [
        ("res_name", c_void_p),
        ("res_class", c_void_p),
    ]


class _XTextProperty(Structure):
    _fields_ = [
        ("value", POINTER(c_ubyte)),
        ("encoding", c_ulong),
        ("format", c_int),
        ("nitems", c_ulong),
    ]


class _XClientMessageData(Union):
    _fields_ = [
        ("b", ctypes.c_char * 20),
        ("s", ctypes.c_short * 10),
        ("l", c_long * 5),
    ]


class _XClientMessageEvent(Structure):
    _fields_ = [
        ("type", c_int),
        ("serial", c_ulong),
        ("send_event", c_int),
        ("display", c_void_p),
        ("window", c_ulong),
        ("message_type", c_ulong),
        ("format", c_int),
        ("data", _XClientMessageData),
    ]


class _XEvent(Union):
    _fields_ = [
        ("type", c_int),
        ("xclient", _XClientMessageEvent),
        ("pad", c_long * 24),
    ]


# Key alias mapping to X11 keysym names
_KEY_ALIASES: Dict[str, str] = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "ctrl_l": "Control_L",
    "ctrl_r": "Control_R",
    "lctrl": "Control_L",
    "rctrl": "Control_R",
    "shift": "Shift_L",
    "shift_l": "Shift_L",
    "shift_r": "Shift_R",
    "lshift": "Shift_L",
    "rshift": "Shift_R",
    "alt": "Alt_L",
    "alt_l": "Alt_L",
    "alt_r": "Alt_R",
    "lalt": "Alt_L",
    "ralt": "Alt_R",
    "super": "Super_L",
    "win": "Super_L",
    "meta": "Super_L",
    "cmd": "Super_L",
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    " ": "space",
    "backspace": "BackSpace",
    "bksp": "BackSpace",
    "del": "Delete",
    "delete": "Delete",
    "ins": "Insert",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "pgup": "Page_Up",
    "page_up": "Page_Up",
    "pagedown": "Page_Down",
    "pgdn": "Page_Down",
    "page_down": "Page_Down",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "capslock": "Caps_Lock",
    "caps_lock": "Caps_Lock",
    "print": "Print",
    "prtsc": "Print",
    "menu": "Menu",
    "plus": "plus",
    "+": "plus",
    "minus": "minus",
    "-": "minus",
}

_CHAR_TO_KEYSYM_NAME: Dict[str, str] = {
    " ": "space",
    "\n": "Return",
    "\r": "Return",
    "\t": "Tab",
    "\b": "BackSpace",
    "!": "exclam",
    '"': "quotedbl",
    "#": "numbersign",
    "$": "dollar",
    "%": "percent",
    "&": "ampersand",
    "'": "apostrophe",
    "(": "parenleft",
    ")": "parenright",
    "*": "asterisk",
    "+": "plus",
    ",": "comma",
    "-": "minus",
    ".": "period",
    "/": "slash",
    ":": "colon",
    ";": "semicolon",
    "<": "less",
    "=": "equal",
    ">": "greater",
    "?": "question",
    "@": "at",
    "[": "bracketleft",
    "\\": "backslash",
    "]": "bracketright",
    "^": "asciicircum",
    "_": "underscore",
    "`": "grave",
    "{": "braceleft",
    "|": "bar",
    "}": "braceright",
    "~": "asciitilde",
}
