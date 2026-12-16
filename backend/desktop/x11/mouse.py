"""
Mouse interpolation and X11Driver mouse actions (move, click, drag, scroll).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, List, Optional, Tuple

from .constants import CURSOR_SPEEDS, DEFAULT_TICK_SEC


def interpolate_cursor_path(
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    speed: str = "fast",
    tick_sec: float = DEFAULT_TICK_SEC,
) -> List[Tuple[int, int, float]]:
    """
    Generate a list of (x, y, sleep_after_sec) waypoints from start to end.
    Pure function (safe to test without X11).
    """
    ex = int(round(end_x))
    ey = int(round(end_y))
    sx = float(start_x)
    sy = float(start_y)

    preset_name = (speed or "fast").lower()
    preset = CURSOR_SPEEDS.get(preset_name, CURSOR_SPEEDS["fast"])

    dx = ex - sx
    dy = ey - sy
    dist = math.hypot(dx, dy)

    if preset_name == "instant" or dist < 1.0 or tick_sec <= 0:
        return [(ex, ey, 0.0)]

    px_per_sec = float(preset["px_per_sec"])
    min_sec = float(preset["min_ms"]) / 1000.0
    max_sec = float(preset["max_ms"]) / 1000.0
    duration = max(min_sec, min(max_sec, dist / max(px_per_sec, 1.0)))
    steps = max(1, int(round(duration / tick_sec)))
    curve = str(preset["curve"])

    # Subtle perpendicular bow for 'human' curve (vanishes at t=0 and t=1)
    arc_amp = 0.0
    perp_x = 0.0
    perp_y = 0.0
    if curve == "human" and dist > 20.0:
        arc_amp = min(6.0, dist * 0.03)
        perp_x = -dy / dist
        perp_y = dx / dist

    points: List[Tuple[int, int, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        if curve == "ease_out":
            eased = 1.0 - (1.0 - t) ** 2
        elif curve == "ease_in_out":
            eased = 3.0 * (t ** 2) - 2.0 * (t ** 3)
        elif curve == "human":
            eased = 10.0 * (t ** 3) - 15.0 * (t ** 4) + 6.0 * (t ** 5)
        else:
            eased = t

        bow = arc_amp * math.sin(math.pi * t) if arc_amp else 0.0
        px = int(round(sx + dx * eased + perp_x * bow))
        py = int(round(sy + dy * eased + perp_y * bow))
        sleep_s = tick_sec if i < steps else 0.0
        points.append((px, py, sleep_s))

    # Guarantee exact terminal coordinate
    if points[-1][0] != ex or points[-1][1] != ey:
        points[-1] = (ex, ey, points[-1][2])
    return points


class MouseMixin:
    """Mouse movement, clicking, dragging, and scrolling methods for X11Driver."""

    def _clamp_to_screen(self, x: int, y: int) -> Tuple[int, int]:
        w, h = self.backend.get_screen_size()
        cx = max(0, min(int(x), max(0, w - 1)))
        cy = max(0, min(int(y), max(0, h - 1)))
        return cx, cy

    def move_mouse(
        self,
        x: int,
        y: int,
        speed: str = "fast",
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        on_tick: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        tx, ty = self._clamp_to_screen(x, y)
        start_x, start_y = self.backend.get_pointer_pos()
        baseline_km = bytearray(self.backend.query_keymap())
        last_pos = (start_x, start_y)

        waypoints = interpolate_cursor_path(start_x, start_y, tx, ty, speed=speed)
        for wx, wy, sleep_s in waypoints:
            cx, cy = self._clamp_to_screen(wx, wy)
            self._check_interrupts(abort_event, pause_event, last_pos, baseline_km)
            self.backend.fake_motion(cx, cy)
            last_pos = (cx, cy)
            if on_tick is not None:
                try:
                    on_tick(cx, cy)
                except Exception:
                    pass
            if sleep_s > 0:
                time.sleep(sleep_s)

        return last_pos

    def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
        speed: str = "fast",
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        on_tick: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        btn_map = {"left": 1, "middle": 2, "right": 3}
        btn_num = btn_map.get((button or "left").lower(), 1)
        clicks = max(1, min(int(clicks), 3))

        if x is not None and y is not None:
            pos = self.move_mouse(
                x, y, speed=speed,
                abort_event=abort_event, pause_event=pause_event, on_tick=on_tick,
            )
        else:
            pos = self.backend.get_pointer_pos()

        baseline_km = bytearray(self.backend.query_keymap())
        for idx in range(clicks):
            if self._check_interrupts(abort_event, pause_event, pos, baseline_km):
                pos = self.backend.get_pointer_pos()
            self.backend.fake_button(btn_num, True)
            try:
                time.sleep(0.015)
            finally:
                self.backend.fake_button(btn_num, False)
            if idx < clicks - 1:
                time.sleep(0.045)
        return pos

    def drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        button: str = "left",
        speed: str = "normal",
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        on_tick: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        btn_map = {"left": 1, "middle": 2, "right": 3}
        btn_num = btn_map.get((button or "left").lower(), 1)

        sx, sy = self.move_mouse(
            start_x, start_y, speed=speed,
            abort_event=abort_event, pause_event=pause_event, on_tick=on_tick,
        )
        baseline_km = bytearray(self.backend.query_keymap())
        self._check_interrupts(abort_event, pause_event, (sx, sy), baseline_km)

        self.backend.fake_button(btn_num, True)
        try:
            time.sleep(0.03)
            end_pos = self.move_mouse(
                end_x, end_y, speed=speed,
                abort_event=abort_event, pause_event=pause_event, on_tick=on_tick,
            )
            time.sleep(0.02)
            return end_pos
        finally:
            self.backend.fake_button(btn_num, False)

    def scroll(
        self,
        direction: str = "down",
        amount: int = 3,
        x: Optional[int] = None,
        y: Optional[int] = None,
        speed: str = "fast",
        abort_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        on_tick: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        dir_map = {"up": 4, "down": 5, "left": 6, "right": 7}
        btn_num = dir_map.get((direction or "down").lower(), 5)
        amount = max(1, min(int(amount), 50))

        if x is not None and y is not None:
            pos = self.move_mouse(
                x, y, speed=speed,
                abort_event=abort_event, pause_event=pause_event, on_tick=on_tick,
            )
        else:
            pos = self.backend.get_pointer_pos()

        baseline_km = bytearray(self.backend.query_keymap())
        for idx in range(amount):
            if self._check_interrupts(abort_event, pause_event, pos, baseline_km):
                pos = self.backend.get_pointer_pos()
            self.backend.fake_button(btn_num, True)
            self.backend.fake_button(btn_num, False)
            if idx < amount - 1:
                time.sleep(0.015)
        return pos
