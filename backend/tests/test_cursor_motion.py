"""Tests for fluid cursor motion trajectories, easing, and Python/Rust parity."""

from __future__ import annotations

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from desktop.rust_bridge import RustBridge
from desktop.x11.constants import DEFAULT_TICK_SEC
from desktop.x11.driver import X11Driver
from desktop.x11.mouse import interpolate_cursor_path


class _MinimalX11Backend:
    def __init__(self, width: int = 1920, height: int = 1080, x: int = 0, y: int = 0):
        self.w = width
        self.h = height
        self.px = x
        self.py = y
        self.motions = []
        self.buttons = []

    def get_screen_size(self):
        return self.w, self.h

    def get_pointer_pos(self):
        return self.px, self.py

    def query_keymap(self):
        return bytes(32)

    def fake_motion(self, x: int, y: int):
        self.px = x
        self.py = y
        self.motions.append((x, y))

    def fake_button(self, button: int, is_press: bool):
        self.buttons.append((button, is_press))


class CursorMotionTests(unittest.TestCase):
    def test_instant_zero_distance_and_invalid_tick_are_direct(self):
        self.assertEqual(
            interpolate_cursor_path(10, 20, 500, 600, speed="instant"),
            [(500, 600, 0.0)],
        )
        self.assertEqual(
            interpolate_cursor_path(100.0, 200.0, 100.2, 200.3, speed="human"),
            [(100, 200, 0.0)],
        )
        self.assertEqual(
            interpolate_cursor_path(0, 0, 500, 500, speed="human", tick_sec=0.0),
            [(500, 500, 0.0)],
        )

    def test_endpoints_and_tick_timings_across_presets(self):
        for speed in ("fast", "normal", "human", " NORMAL ", "unknown-speed"):
            pts = interpolate_cursor_path(15, 25, 640, 385, speed=speed)
            self.assertGreaterEqual(len(pts), 2)
            self.assertEqual(pts[-1], (640, 385, 0.0))
            for _, _, sleep_s in pts[:-1]:
                self.assertAlmostEqual(sleep_s, DEFAULT_TICK_SEC)

    def test_minimum_jerk_velocity_profile_ease_in_out(self):
        for speed in ("fast", "normal", "human"):
            pts = interpolate_cursor_path(0, 0, 600, 400, speed=speed)
            prev_x, prev_y = 0, 0
            step_dists = []
            for x, y, _ in pts:
                step_dists.append(math.hypot(x - prev_x, y - prev_y))
                prev_x, prev_y = x, y

            peak = max(step_dists)
            self.assertGreater(peak, 0.0)
            self.assertLess(step_dists[0], peak * 0.4)
            self.assertLess(step_dists[-1], peak * 0.4)

            # Mid-flight should hold peak speed rather than jumping at start or end
            peak_idx = step_dists.index(peak)
            self.assertGreater(peak_idx, 0)
            self.assertLess(peak_idx, len(step_dists) - 1)

    def test_cubic_bezier_arc_and_organic_settling(self):
        pts_human = interpolate_cursor_path(0, 0, 600, 0, speed="human")
        max_abs_y_human = max(abs(y) for _, y, _ in pts_human)
        max_x_human = max(x for x, _, _ in pts_human)
        self.assertGreaterEqual(max_abs_y_human, 4)
        self.assertGreater(max_x_human, 600)
        self.assertLessEqual(max_x_human, 606)
        self.assertEqual(pts_human[-1][:2], (600, 0))

        pts_normal = interpolate_cursor_path(0, 0, 600, 0, speed="normal")
        max_abs_y_normal = max(abs(y) for _, y, _ in pts_normal)
        self.assertGreaterEqual(max_abs_y_normal, 2)
        self.assertGreater(max_abs_y_human, max_abs_y_normal)
        self.assertEqual(pts_normal[-1][:2], (600, 0))

        pts_fast = interpolate_cursor_path(0, 0, 600, 0, speed="fast")
        max_x_fast = max(x for x, _, _ in pts_fast)
        self.assertLessEqual(max_x_fast, 600)
        self.assertEqual(pts_fast[-1][:2], (600, 0))

    def test_short_move_stays_tight_without_overshoot(self):
        pts = interpolate_cursor_path(100, 100, 115, 106, speed="human")
        self.assertEqual(pts[-1][:2], (115, 106))
        for x, y, _ in pts:
            self.assertGreaterEqual(x, 99)
            self.assertLessEqual(x, 116)
            self.assertGreaterEqual(y, 99)
            self.assertLessEqual(y, 107)

    def test_python_and_rust_native_parity(self):
        bridge = RustBridge()
        cases = [
            (0.0, 0.0, 640.0, 360.0, "fast"),
            (0.0, 0.0, 640.0, 360.0, "normal"),
            (0.0, 0.0, 640.0, 360.0, "human"),
            (123.4, 456.7, 12.0, 89.0, "human"),
            (500.0, 300.0, 500.2, 300.1, "normal"),
            (10.0, 20.0, 800.0, 600.0, "instant"),
        ]
        if bridge.is_available():
            for sx, sy, ex, ey, speed in cases:
                py_pts = interpolate_cursor_path(sx, sy, ex, ey, speed=speed)
                rs_pts = bridge.interpolate_cursor(sx, sy, ex, ey, speed=speed)
                self.assertEqual(
                    py_pts,
                    rs_pts,
                    f"Mismatch between Python and aegis-native for {(sx, sy, ex, ey, speed)}",
                )

        # Fallback path when binary is missing matches pure Python directly
        fallback_bridge = RustBridge(binary_path="/nonexistent/aegis-native")
        self.assertFalse(fallback_bridge.is_available())
        for sx, sy, ex, ey, speed in cases:
            self.assertEqual(
                fallback_bridge.interpolate_cursor(sx, sy, ex, ey, speed=speed),
                interpolate_cursor_path(sx, sy, ex, ey, speed=speed),
            )

    def test_x11_driver_move_mouse_emits_ticks_and_hits_exact_target(self):
        backend = _MinimalX11Backend(x=40, y=50)
        drv = X11Driver(backend=backend)
        seen = []
        fx, fy = drv.move_mouse(
            420,
            260,
            speed="fast",
            on_tick=lambda x, y: seen.append((x, y)),
        )
        self.assertEqual((fx, fy), (420, 260))
        self.assertEqual(backend.motions[-1], (420, 260))
        self.assertEqual(seen, backend.motions)
        self.assertGreater(len(backend.motions), 5)


if __name__ == "__main__":
    unittest.main()
