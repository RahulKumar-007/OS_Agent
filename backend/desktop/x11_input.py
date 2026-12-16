"""
In-process X11 / XTest input and window management driver via ctypes.

Facade module re-exporting the modular `desktop.x11` package for backward
compatibility with existing imports.
"""

from __future__ import annotations

from desktop.x11 import (
    CURSOR_SPEEDS,
    DEFAULT_TICK_SEC,
    USER_MOUSE_ABORT_THRESHOLD_PX,
    UserAbortError,
    X11Backend,
    X11Driver,
    get_default_cursor_speed,
    get_x11_driver,
    interpolate_cursor_path,
    set_default_cursor_speed,
)

__all__ = [
    "CURSOR_SPEEDS",
    "DEFAULT_TICK_SEC",
    "USER_MOUSE_ABORT_THRESHOLD_PX",
    "UserAbortError",
    "X11Backend",
    "X11Driver",
    "get_default_cursor_speed",
    "get_x11_driver",
    "interpolate_cursor_path",
    "set_default_cursor_speed",
]
