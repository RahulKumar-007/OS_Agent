"""
Keyboard resolution, text typing, and hotkey methods for X11Driver.
"""

from __future__ import annotations

import re
import threading
import time
from typing import List, Optional, Sequence, Tuple, Union as TypingUnion

from .constants import _CHAR_TO_KEYSYM_NAME, _KEY_ALIASES


class KeyboardMixin:
    """Keyboard keysym resolution, typing, and hotkey methods for X11Driver."""

    def _resolve_char_key(self, ch: str) -> Tuple[int, bool]:
        if ch in _CHAR_TO_KEYSYM_NAME:
            ks = self.backend.resolve_keysym(_CHAR_TO_KEYSYM_NAME[ch])
        elif ch.isascii() and ch.isalnum():
            ks = self.backend.resolve_keysym(ch)
        else:
            ks = self.backend.resolve_keysym(f"U{ord(ch):04X}")
        if ks == 0:
            return 0, False
        return self.backend.keysym_to_keycode(ks)

    def _resolve_key_name(self, name: str) -> Tuple[int, bool]:
        raw = name.strip()
        low = raw.lower()
        if low in _KEY_ALIASES:
            ks_name = _KEY_ALIASES[low]
        elif re.fullmatch(r"f([1-9]|1[0-2])", low):
            ks_name = f"F{low[1:]}"
        elif len(raw) == 1:
            return self._resolve_char_key(raw)
        else:
            ks_name = raw

        ks = self.backend.resolve_keysym(ks_name)
        if ks == 0:
            return 0, False
        return self.backend.keysym_to_keycode(ks)

    def _type_unicode_hex(self, ch: str, shift_kc: int, ctrl_kc: int, enter_kc: int, u_kc: int) -> None:
        # Fallback for unmapped Unicode characters using GTK/X11 Ctrl+Shift+U <hex> Enter
        hex_str = f"{ord(ch):x}"
        held: List[int] = []
        try:
            self.backend.fake_key(ctrl_kc, True)
            held.append(ctrl_kc)
            self.backend.fake_key(shift_kc, True)
            held.append(shift_kc)
            self.backend.fake_key(u_kc, True)
            held.append(u_kc)
            time.sleep(0.004)
        finally:
            for kc in reversed(held):
                self.backend.fake_key(kc, False)
        time.sleep(0.004)
        for hch in hex_str:
            hkc, _ = self._resolve_char_key(hch)
            if hkc:
                try:
                    self.backend.fake_key(hkc, True)
                    time.sleep(0.003)
                finally:
                    self.backend.fake_key(hkc, False)
        if enter_kc:
            try:
                self.backend.fake_key(enter_kc, True)
                time.sleep(0.003)
            finally:
                self.backend.fake_key(enter_kc, False)

    def type_text(
        self,
        text: str,
        interval_ms: int = 12,
        press_enter: bool = False,
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
    ) -> int:
        if not text and not press_enter:
            return 0

        shift_kc, _ = self._resolve_key_name("Shift_L")
        ctrl_kc, _ = self._resolve_key_name("Control_L")
        enter_kc, _ = self._resolve_key_name("Return")
        u_kc, _ = self._resolve_char_key("u")

        baseline_km = bytearray(self.backend.query_keymap())
        start_pos = self.backend.get_pointer_pos()
        delay_s = max(0.0, float(interval_ms) / 1000.0)
        typed = 0

        for ch in text:
            if self._check_interrupts(abort_event, pause_event, start_pos, baseline_km):
                start_pos = self.backend.get_pointer_pos()
            kc, needs_shift = self._resolve_char_key(ch)
            if kc == 0:
                if shift_kc and ctrl_kc and enter_kc and u_kc:
                    self._type_unicode_hex(ch, shift_kc, ctrl_kc, enter_kc, u_kc)
                    typed += 1
                    if delay_s > 0:
                        time.sleep(delay_s)
                continue

            held: List[int] = []
            try:
                if needs_shift and shift_kc:
                    self.backend.fake_key(shift_kc, True)
                    held.append(shift_kc)
                self.backend.fake_key(kc, True)
                held.append(kc)
                time.sleep(0.004)
            finally:
                for hk in reversed(held):
                    self.backend.fake_key(hk, False)

            typed += 1
            if delay_s > 0:
                time.sleep(delay_s)

        if press_enter and enter_kc:
            if self._check_interrupts(abort_event, pause_event, start_pos, baseline_km):
                start_pos = self.backend.get_pointer_pos()
            try:
                self.backend.fake_key(enter_kc, True)
                time.sleep(0.004)
            finally:
                self.backend.fake_key(enter_kc, False)
            typed += 1

        return typed

    def press_hotkey(
        self,
        keys: TypingUnion[str, Sequence[str]],
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
    ) -> List[str]:
        if isinstance(keys, str):
            # Support "ctrl+shift+t" or "ctrl+plus"
            raw_parts = [p.strip() for p in keys.split("+") if p.strip()]
            if keys.endswith("+") and (not raw_parts or raw_parts[-1] != "+"):
                raw_parts.append("+")
        else:
            raw_parts = [str(k).strip() for k in keys if str(k).strip()]

        if not raw_parts:
            raise ValueError("No keys provided for press_hotkey.")

        resolved: List[Tuple[str, int, bool]] = []
        for part in raw_parts:
            kc, needs_shift = self._resolve_key_name(part)
            if kc == 0:
                raise ValueError(f"Unknown X11 key: {part!r}")
            resolved.append((part, kc, needs_shift))

        baseline_km = bytearray(self.backend.query_keymap())
        start_pos = self.backend.get_pointer_pos()
        self._check_interrupts(abort_event, pause_event, start_pos, baseline_km)

        shift_kc, _ = self._resolve_key_name("Shift_L")
        held_keycodes: List[int] = []
        try:
            for idx, (_name, kc, needs_shift) in enumerate(resolved):
                is_last = idx == len(resolved) - 1
                if needs_shift and shift_kc and shift_kc not in held_keycodes:
                    self.backend.fake_key(shift_kc, True)
                    held_keycodes.append(shift_kc)
                self.backend.fake_key(kc, True)
                held_keycodes.append(kc)
                if is_last:
                    time.sleep(0.02)
            return [r[0] for r in resolved]
        finally:
            for kc in reversed(held_keycodes):
                try:
                    self.backend.fake_key(kc, False)
                except Exception:
                    pass
