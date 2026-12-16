"""
Desktop automation and windowing drivers for AEGIS (Linux X11 / XTest).
"""

from desktop.x11_input import (
    CURSOR_SPEEDS,
    UserAbortError,
    X11Driver,
    get_x11_driver,
    interpolate_cursor_path,
)

__all__ = [
    "CURSOR_SPEEDS",
    "UserAbortError",
    "X11Driver",
    "get_x11_driver",
    "interpolate_cursor_path",
]
