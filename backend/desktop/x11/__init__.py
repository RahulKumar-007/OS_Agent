"""
Modular X11 / XTest input and window management package.
"""

from .backend import X11Backend
from .constants import (
    CURSOR_SPEEDS,
    DEFAULT_TICK_SEC,
    USER_MOUSE_ABORT_THRESHOLD_PX,
    UserAbortError,
    get_default_cursor_speed,
    set_default_cursor_speed,
)
from .driver import X11Driver, get_x11_driver
from .mouse import interpolate_cursor_path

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
