"""
High-level X11Driver with user-priority interrupts and singleton accessor.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Optional, Sequence, Tuple

from .backend import X11Backend
from .constants import USER_MOUSE_ABORT_THRESHOLD_PX, UserAbortError
from .keyboard import KeyboardMixin
from .mouse import MouseMixin
from .window import WindowMixin


class X11Driver(MouseMixin, KeyboardMixin, WindowMixin):
    """High-level input & window driver with speed presets and physical abort detection."""

    def __init__(self, backend: Optional[X11Backend] = None, mouse_abort_px: float = USER_MOUSE_ABORT_THRESHOLD_PX):
        self._backend = backend
        self.mouse_abort_px = float(mouse_abort_px)

    @property
    def backend(self) -> X11Backend:
        if self._backend is None:
            self._backend = X11Backend()
        return self._backend

    @staticmethod
    def _keymap_diff_has_new_press(current: bytes, baseline: bytearray, excluded_keycodes: Sequence[int] = ()) -> bool:
        """
        Update `baseline` in-place (clearing keys the user has released since start)
        and return True if any key NOT in baseline and NOT in excluded_keycodes is pressed.
        """
        excluded_bytes = bytearray(32)
        for kc in excluded_keycodes:
            if 0 <= kc < 256:
                excluded_bytes[kc >> 3] |= 1 << (kc & 7)

        for i in range(min(32, len(current))):
            cur_b = current[i]
            # Once a baseline-held key is released, stop ignoring future presses of it
            baseline[i] &= cur_b
            new_bits = cur_b & (~baseline[i] & 0xFF) & (~excluded_bytes[i] & 0xFF)
            if new_bits:
                return True
        return False

    def _check_interrupts(
        self,
        abort_event: Optional[threading.Event],
        pause_event: Optional[threading.Event],
        last_synthetic_pos: Optional[Tuple[int, int]],
        baseline_keymap: bytearray,
        excluded_keycodes: Sequence[int] = (),
    ) -> bool:
        """Check abort/pause/user-priority interrupts. Returns True if we waited through a pause."""
        if abort_event is not None and abort_event.is_set():
            raise UserAbortError("Action aborted by user/controller.", reason="abort_event")

        was_paused = False
        # Handle pause loop while staying responsive to abort and physical overrides
        while pause_event is not None and pause_event.is_set():
            was_paused = True
            if abort_event is not None and abort_event.is_set():
                raise UserAbortError("Action aborted while paused.", reason="abort_event")
            cur_km = self.backend.query_keymap()
            if self._keymap_diff_has_new_press(cur_km, baseline_keymap, excluded_keycodes):
                raise UserAbortError("User pressed a key — yielding control.", reason="user_key")
            time.sleep(0.01)

        if not was_paused and last_synthetic_pos is not None:
            px, py = self.backend.get_pointer_pos()
            if math.hypot(px - last_synthetic_pos[0], py - last_synthetic_pos[1]) > self.mouse_abort_px:
                raise UserAbortError(
                    f"User moved mouse ({px},{py} vs {last_synthetic_pos}) — yielding control.",
                    reason="user_mouse",
                )

        cur_km = self.backend.query_keymap()
        if self._keymap_diff_has_new_press(cur_km, baseline_keymap, excluded_keycodes):
            raise UserAbortError("User pressed a key — yielding control.", reason="user_key")
        return was_paused


_DEFAULT_DRIVER: Optional[X11Driver] = None
_DRIVER_LOCK = threading.Lock()


def get_x11_driver() -> X11Driver:
    """Return the process-wide default X11Driver singleton."""
    global _DEFAULT_DRIVER
    with _DRIVER_LOCK:
        if _DEFAULT_DRIVER is None:
            _DEFAULT_DRIVER = X11Driver()
        return _DEFAULT_DRIVER
