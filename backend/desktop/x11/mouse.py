"""
Mouse interpolation and X11Driver mouse actions (move, click, drag, scroll).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, List, Optional, Tuple

from .constants import CURSOR_SPEEDS, DEFAULT_TICK_SEC


def _round_half_away(value: float) -> int:
    """Round half away from zero to match Rust's `f64::round()`."""
    return int(math.copysign(math.floor(abs(value) + 0.5), value))


def _min_jerk(u: float) -> float:
    """Quintic minimum-jerk basis on [0, 1] with zero velocity & acceleration at endpoints."""
    c = max(0.0, min(1.0, u))
    return (c ** 3) * (10.0 - 15.0 * c + 6.0 * (c ** 2))


def _skew_time(t: float, skew: float) -> float:
    """Smooth monotonic time-warp on [0, 1] shifting peak velocity earlier for skew > 0."""
    c = max(0.0, min(1.0, t))
    return c + skew * c * (1.0 - c)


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

    Uses a minimum-jerk velocity profile, asymmetric cubic-Bezier arc, and
    subtle organic settling on `normal` and `human` presets while keeping
    `instant` direct and endpoints exact. Mirrors `rust/aegis-native/src/cursor.rs`.
    """
    ex = _round_half_away(end_x)
    ey = _round_half_away(end_y)
    sx = float(start_x)
    sy = float(start_y)

    preset_name = (speed or "fast").strip().lower()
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
    steps = max(1, _round_half_away(duration / tick_sec))
    curve = str(preset["curve"])

    isx = _round_half_away(sx)
    isy = _round_half_away(sy)
    seed = (
        (isx * 73856093) ^ (isy * 19349663) ^ (ex * 83492791) ^ (ey * 297121507)
    ) & 0xFFFFFFFF
    arc_sign = 1.0 if (seed & 1) == 0 else -1.0
    arc_scale = 0.8 + 0.4 * (((seed >> 1) & 0xFF) / 255.0)
    settle_lat_sign = 1.0 if ((seed >> 9) & 1) == 0 else -1.0
    settle_scale = 0.80 + 0.40 * (((seed >> 10) & 0xFF) / 255.0)

    perp_x = -dy / dist
    perp_y = dx / dist

    if curve == "human":
        skew = 0.24
        arc_amp = min(26.0, dist * 0.055) * arc_scale if dist > 15.0 else 0.0
        b1, b2 = 1.40 * arc_amp, 0.35 * arc_amp
        if dist >= 35.0 and steps >= 12:
            t_arr, t_settle_start = 0.84, 0.70
            overshoot_px = min(3.8, dist * 0.011) * settle_scale
            settle_lat_px = min(1.6, overshoot_px * 0.42)
        else:
            t_arr, t_settle_start = 1.0, 1.0
            overshoot_px, settle_lat_px = 0.0, 0.0
    elif curve == "ease_in_out":
        skew = 0.18
        arc_amp = min(14.0, dist * 0.032) * arc_scale if dist > 20.0 else 0.0
        b1, b2 = 1.30 * arc_amp, 0.50 * arc_amp
        if dist >= 60.0 and steps >= 12:
            t_arr, t_settle_start = 0.90, 0.78
            overshoot_px = min(1.5, dist * 0.004) * settle_scale
            settle_lat_px = min(0.8, overshoot_px * 0.45)
        else:
            t_arr, t_settle_start = 1.0, 1.0
            overshoot_px, settle_lat_px = 0.0, 0.0
    elif curve == "ease_out":
        skew = 0.40
        arc_amp = min(5.0, dist * 0.014) * arc_scale if dist > 25.0 else 0.0
        b1, b2 = 1.25 * arc_amp, 0.55 * arc_amp
        t_arr, t_settle_start = 1.0, 1.0
        overshoot_px, settle_lat_px = 0.0, 0.0
    else:
        skew = 0.0
        b1, b2 = 0.0, 0.0
        t_arr, t_settle_start = 1.0, 1.0
        overshoot_px, settle_lat_px = 0.0, 0.0

    eps = overshoot_px / dist if overshoot_px > 0.0 else 0.0

    points: List[Tuple[int, int, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        if curve == "linear":
            long_progress = t
            arc_u = t
            lat_settle = 0.0
        elif eps > 0.0:
            u_ballistic_raw = min(1.0, t / t_arr)
            u_ballistic = _min_jerk(_skew_time(u_ballistic_raw, skew))
            if t > t_settle_start:
                tau = (t - t_settle_start) / (1.0 - t_settle_start)
                s_settle = -eps * _min_jerk(tau)
                lat_settle = (
                    settle_lat_sign
                    * settle_lat_px
                    * (16.0 * (tau ** 2) * ((1.0 - tau) ** 2))
                )
            else:
                s_settle = 0.0
                lat_settle = 0.0
            long_progress = (1.0 + eps) * u_ballistic + s_settle
            arc_u = u_ballistic
        else:
            u_main = _min_jerk(_skew_time(t, skew))
            long_progress = u_main
            arc_u = u_main
            lat_settle = 0.0

        one_minus_u = 1.0 - arc_u
        bezier_bow = arc_sign * (
            3.0 * (one_minus_u ** 2) * arc_u * b1
            + 3.0 * one_minus_u * (arc_u ** 2) * b2
        )
        lateral = bezier_bow + lat_settle

        px = _round_half_away(sx + dx * long_progress + perp_x * lateral)
        py = _round_half_away(sy + dy * long_progress + perp_y * lateral)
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
