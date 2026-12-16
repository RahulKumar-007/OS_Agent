"""
Phase 1 Skydive Tests:
  - In-process X11/XTest coordinate interpolation & physical user-priority interrupts
  - X11 window metadata, XIconifyWindow minimize, multi-monitor +x+y parsing, window screenshot crop
  - Desktop tools (.desktop scanner, launch_app, media_control, volume_control, mouse/keyboard tools)
  - ToolRegistry domain="desktop" & risk tiers
  - AgentRunController + non-blocking /ws chat/approve/cancel/pause/resume/user_takeover & SQLite persistence
  - Overlay static serving & /api/desktop/abort endpoint
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import knowledge.kb  # noqa: F401
import scheduler.scheduler as sched_module

kb_module = sys.modules["knowledge.kb"]

from agent.executor import Executor
from agent.run_controller import AgentRunController, run_controller
from auth import get_api_token
from desktop.x11_input import UserAbortError, X11Driver, interpolate_cursor_path
from permissions.policy import PolicyEngine
from tools.base import (
    DOMAIN_KEYWORDS,
    RISK_READ_ONLY,
    RISK_SYSTEM_MUTATION,
    RISK_WRITE_REVERSIBLE,
    TOOL_RISK_TIERS,
    Tool,
    ToolRegistry,
    ToolResult,
)
from tools.desktop_tools import (
    ALL_DESKTOP_TOOLS,
    DisplayInfoTool,
    GetActiveWindowTool,
    LaunchAppTool,
    MediaControlTool,
    MouseMoveTool,
    ScreenshotTool,
    VolumeControlTool,
    WindowActionTool,
    scan_desktop_entries,
)


def run(coro):
    return asyncio.run(coro)


class FakeX11Backend:
    """Deterministic in-memory X11/XTest backend for unit testing X11Driver."""

    def __init__(self, width=1920, height=1080, start_x=100, start_y=100):
        self.width = width
        self.height = height
        self.px = start_x
        self.py = start_y
        self.keymap = bytearray(32)
        self.events = []  # recorded actions
        self.buttons_down = set()
        self.keys_down = set()
        self.iconified = []
        self.focused = []
        self.active_window = {
            "window_id": "0x123456",
            "window_id_int": 0x123456,
            "title": "Fake Editor",
            "wm_class": "TextEditor",
            "wm_instance": "texteditor",
            "pid": 4242,
            "geometry": {"x": 50, "y": 60, "width": 800, "height": 600},
        }
        self.on_motion_hook = None
        self._key_map = {
            "Shift_L": 50,
            "Control_L": 37,
            "Alt_L": 64,
            "Return": 36,
            "Tab": 23,
            "space": 65,
            "a": 38,
            "A": 38,
            "b": 56,
            "c": 54,
            "t": 28,
            "u": 30,
            "exclam": 10,
        }
        self._shifted = {"A", "exclam"}

    def get_screen_size(self):
        return self.width, self.height

    def get_pointer_pos(self):
        return self.px, self.py

    def query_keymap(self):
        return bytes(self.keymap)

    def set_key_bit(self, keycode: int, pressed: bool):
        b_idx = keycode >> 3
        mask = 1 << (keycode & 7)
        if pressed:
            self.keymap[b_idx] |= mask
        else:
            self.keymap[b_idx] &= (~mask & 0xFF)

    def fake_motion(self, x: int, y: int):
        self.px = x
        self.py = y
        self.events.append(("motion", x, y))
        if self.on_motion_hook:
            self.on_motion_hook(x, y, self)

    def fake_button(self, button: int, is_press: bool):
        if is_press:
            self.buttons_down.add(button)
        else:
            self.buttons_down.discard(button)
        self.events.append(("button", button, is_press))

    def fake_key(self, keycode: int, is_press: bool):
        if is_press:
            self.keys_down.add(keycode)
        else:
            self.keys_down.discard(keycode)
        self.events.append(("key", keycode, is_press))

    def resolve_keysym(self, name: str) -> int:
        return self._key_map.get(name, 0)

    def keysym_to_keycode(self, keysym: int):
        if keysym == 0:
            return 0, False
        needs_shift = keysym == 38 and False
        for k, v in self._key_map.items():
            if v == keysym and k in self._shifted:
                # For test clarity distinguish 'exclam' (10) vs 'a'/'A' (38)
                if keysym == 10:
                    needs_shift = True
        return keysym, needs_shift

    def get_active_window_id(self):
        return self.active_window["window_id_int"]

    def list_client_window_ids(self):
        return [self.active_window["window_id_int"]]

    def get_window_info(self, wid: int):
        if wid == self.active_window["window_id_int"]:
            return dict(self.active_window)
        return None

    def iconify_window(self, wid: int) -> bool:
        self.iconified.append(wid)
        return True

    def focus_window(self, wid: int) -> bool:
        self.focused.append(wid)
        return True

    def set_maximized(self, wid: int, maximize: bool) -> bool:
        return True

    def close_window(self, wid: int) -> bool:
        return True


class TestSkydivePhase1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aegis_p1_test_")
        cls._orig_agent_db = models.DB_PATH
        cls._orig_sched_db = sched_module.DB_PATH
        cls._orig_kb_dir = kb_module.KB_DIR
        cls._orig_kb_db = kb_module.DB_PATH

        models.DB_PATH = os.path.join(cls.tmp, "agent.db")
        sched_module.DB_PATH = os.path.join(cls.tmp, "scheduler.db")
        kb_module.KB_DIR = os.path.join(cls.tmp, "kb")
        kb_module.DB_PATH = os.path.join(cls.tmp, "kb_index.db")

        run(models.init_db())
        run(sched_module.init_scheduler_db())
        run(kb_module.init_kb_db())

    @classmethod
    def tearDownClass(cls):
        models.DB_PATH = cls._orig_agent_db
        sched_module.DB_PATH = cls._orig_sched_db
        kb_module.KB_DIR = cls._orig_kb_dir
        kb_module.DB_PATH = cls._orig_kb_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── 1. Cursor Interpolation & X11Driver Interrupts ──────────────────────

    def test_cursor_interpolation_presets(self):
        pts_inst = interpolate_cursor_path(10, 20, 500, 600, speed="instant")
        self.assertEqual(pts_inst, [(500, 600, 0.0)])

        pts_fast = interpolate_cursor_path(0, 0, 400, 300, speed="fast")
        pts_norm = interpolate_cursor_path(0, 0, 400, 300, speed="normal")
        pts_human = interpolate_cursor_path(0, 0, 400, 300, speed="human")

        self.assertGreater(len(pts_norm), len(pts_fast))
        self.assertGreater(len(pts_human), len(pts_norm))
        self.assertEqual(pts_fast[-1][:2], (400, 300))
        self.assertEqual(pts_norm[-1][:2], (400, 300))
        self.assertEqual(pts_human[-1][:2], (400, 300))

    def test_x11_driver_user_mouse_abort_and_screen_edge_clamp(self):
        backend = FakeX11Backend(width=1920, height=1080, start_x=100, start_y=100)
        drv = X11Driver(backend=backend, mouse_abort_px=12.0)

        # Clamping at screen edge must succeed without false abort
        fx, fy = drv.move_mouse(2500, 2000, speed="fast")
        self.assertEqual((fx, fy), (1919, 1079))

        # User physically nudges mouse >12px mid-motion -> immediate UserAbortError
        def nudge_user(_x, _y, b):
            if len([e for e in b.events if e[0] == "motion"]) == 3:
                b.px += 40

        backend2 = FakeX11Backend(start_x=0, start_y=0)
        backend2.on_motion_hook = nudge_user
        drv2 = X11Driver(backend=backend2, mouse_abort_px=12.0)
        with self.assertRaises(UserAbortError) as ctx:
            drv2.move_mouse(800, 800, speed="normal")
        self.assertEqual(ctx.exception.reason, "user_mouse")

    def test_x11_driver_user_key_and_abort_event_and_drag_cleanup(self):
        backend = FakeX11Backend(start_x=100, start_y=100)
        # Pre-held key (e.g. user still releasing hotkey) must NOT false-trigger
        backend.set_key_bit(37, True)
        drv = X11Driver(backend=backend)
        drv.move_mouse(220, 220, speed="instant")

        # Pressing a NEW physical key mid-drag aborts AND releases held mouse button
        def press_new_key(_x, _y, b):
            if len([e for e in b.events if e[0] == "motion"]) >= 4:
                b.set_key_bit(55, True)

        backend.on_motion_hook = press_new_key
        with self.assertRaises(UserAbortError) as ctx:
            drv.drag(100, 100, 600, 600, speed="normal")
        self.assertEqual(ctx.exception.reason, "user_key")
        self.assertEqual(backend.buttons_down, set())

        # abort_event stops immediately
        backend3 = FakeX11Backend(start_x=0, start_y=0)
        drv3 = X11Driver(backend=backend3)
        abort_ev = threading.Event()
        abort_ev.set()
        with self.assertRaises(UserAbortError) as ctx2:
            drv3.move_mouse(500, 500, speed="normal", abort_event=abort_ev)
        self.assertEqual(ctx2.exception.reason, "abort_event")

    def test_x11_driver_hotkey_and_type_text_release_keys(self):
        backend = FakeX11Backend()
        drv = X11Driver(backend=backend)
        pressed = drv.press_hotkey("ctrl+shift+t")
        self.assertEqual(pressed, ["ctrl", "shift", "t"])
        self.assertEqual(backend.keys_down, set())

        typed = drv.type_text("abc!", interval_ms=0, press_enter=True)
        self.assertEqual(typed, 5)
        self.assertEqual(backend.keys_down, set())

    # ── 2. X11 Window, Display & Screenshot Fixes ───────────────────────────

    def test_active_window_and_iconify_minimize(self):
        backend = FakeX11Backend()
        drv = X11Driver(backend=backend)
        with patch("tools.desktop_tools.get_x11_driver", return_value=drv):
            active_res = run(GetActiveWindowTool().execute({}))
            self.assertTrue(active_res.success)
            self.assertEqual(active_res.data["title"], "Fake Editor")
            self.assertEqual(active_res.data["wm_class"], "TextEditor")
            self.assertEqual(active_res.data["pid"], 4242)
            self.assertEqual(active_res.data["geometry"]["width"], 800)

            min_res = run(WindowActionTool().execute({"action": "minimize", "title": "Fake"}))
            self.assertTrue(min_res.success)
            self.assertIn(0x123456, backend.iconified)

    def test_display_info_parses_offsets_and_refresh_rate(self):
        sample = (
            "Screen 0: minimum 320 x 200, current 3840 x 1080, maximum 16384 x 16384\n"
            "eDP-1 connected primary 1920x1080+0+0 (normal left) 344mm x 194mm\n"
            "   1920x1080    144.00*+ 60.00\n"
            "HDMI-1 connected 1920x1080+1920+0 (normal left) 527mm x 296mm\n"
            "   1920x1080     60.00*+\n"
            "DP-1 disconnected (normal left)\n"
        )
        monitors = DisplayInfoTool._parse_xrandr(sample)
        self.assertEqual(len(monitors), 3)
        self.assertEqual(monitors[0]["offset"], "+0+0")
        self.assertEqual(monitors[0]["refresh_rate"], 144.0)
        self.assertEqual(monitors[1]["x"], 1920)
        self.assertEqual(monitors[1]["y"], 0)
        self.assertEqual(monitors[1]["offset"], "+1920+0")
        self.assertFalse(monitors[2]["connected"])

    def test_screenshot_window_mode_crops_to_active_window(self):
        fake_screen = Image.new("RGB", (1920, 1080), color=(10, 20, 30))
        out_path = os.path.join(self.tmp, "win_shot.png")
        with patch("shutil.which", return_value=None), \
             patch.object(ScreenshotTool, "_get_active_window_bbox", return_value=(100, 120, 640, 480)), \
             patch("PIL.ImageGrab.grab", return_value=fake_screen):
            res = run(ScreenshotTool().execute({"mode": "window", "output": out_path}))
        self.assertTrue(res.success, res.message)
        with Image.open(out_path) as cropped:
            self.assertEqual(cropped.size, (640, 480))

    # ── 3. Desktop App Scanner, Launcher, Media, Volume & Registry ──────────

    def test_desktop_entry_scanner_and_launch_resolver(self):
        app_dir = os.path.join(self.tmp, "apps")
        os.makedirs(app_dir, exist_ok=True)
        with open(os.path.join(app_dir, "org.example.Editor.desktop"), "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=Example Editor\nExec=example-editor --new %U\nCategories=Utility;TextEditor;\n")
        with open(os.path.join(app_dir, "hidden.desktop"), "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=Hidden Tool\nExec=hidden-tool\nNoDisplay=true\n")

        apps = scan_desktop_entries(dirs=[app_dir])
        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["id"], "org.example.Editor")
        self.assertEqual(apps[0]["argv"], ["example-editor", "--new"])

        argv, matched = LaunchAppTool._resolve_launch_argv("Example Editor", extra_args="/tmp/test.txt", apps=apps)
        self.assertIsNotNone(matched)
        self.assertEqual(argv, ["example-editor", "--new", "/tmp/test.txt"])

    def test_volume_and_media_tools(self):
        parsed = VolumeControlTool._parse_wpctl_volume("Volume: 0.65 [MUTED]")
        self.assertEqual(parsed, {"volume_percent": 65, "muted": True})

        with patch("shutil.which", side_effect=lambda c: "/usr/bin/playerctl" if c == "playerctl" else None), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = type("R", (), {"returncode": 0, "stdout": b"Playing", "stderr": b""})()
            res = run(MediaControlTool().execute({"action": "play_pause"}))
            self.assertTrue(res.success)

    def test_desktop_tools_domain_and_risk_tiers(self):
        reg = ToolRegistry()
        for t in ALL_DESKTOP_TOOLS:
            reg.register(t)
            self.assertEqual(t.domain, "desktop")
            self.assertEqual(reg._infer_domain(t), "desktop")

        expected_new = {
            "mouse_move": RISK_READ_ONLY,
            "scroll": RISK_READ_ONLY,
            "list_installed_apps": RISK_READ_ONLY,
            "mouse_click": RISK_WRITE_REVERSIBLE,
            "type_text": RISK_WRITE_REVERSIBLE,
            "launch_app": RISK_WRITE_REVERSIBLE,
            "media_control": RISK_WRITE_REVERSIBLE,
            "volume_control": RISK_WRITE_REVERSIBLE,
            "press_hotkey": RISK_SYSTEM_MUTATION,
        }
        for name, tier in expected_new.items():
            self.assertIsNotNone(reg.get(name), f"Missing tool {name}")
            self.assertEqual(TOOL_RISK_TIERS.get(name), tier)
            self.assertEqual(reg.get_risk_tier(name), tier)

        self.assertIn("mouse", DOMAIN_KEYWORDS["desktop"])
        self.assertIn("volume", DOMAIN_KEYWORDS["desktop"])

    # ── 4. AgentRunController, Executor Abort & Non-Blocking WebSocket ──────

    def test_run_controller_pause_resume_cancel_and_db_status(self):
        ctrl = AgentRunController()
        tid = "ctrl-task-1"
        now = "2026-12-16T00:00:00"

        async def _scenario():
            db = await models.get_db()
            try:
                await db.execute(
                    "INSERT INTO tasks (id, user_input, goal, status, created_at, updated_at) VALUES (?, 'move mouse', 'move', 'executing', ?, ?)",
                    (tid, now, now),
                )
                await db.commit()
            finally:
                await db.close()

            h = ctrl.start_run(tid, is_gui=True)
            await ctrl.pause()
            self.assertTrue(h.input_pause.is_set())
            self.assertFalse(h.resumed_event.is_set())

            await ctrl.resume()
            self.assertFalse(h.input_pause.is_set())
            self.assertTrue(h.resumed_event.is_set())

            # Omit task_id -> must cancel active run AND update SQLite tasks.status = 'cancelled'
            cancelled = await ctrl.cancel(None, reason="user_takeover", user_takeover=True)
            self.assertIn(tid, cancelled)
            self.assertTrue(h.input_abort.is_set())
            self.assertEqual(h.state, "takeover")

            db = await models.get_db()
            try:
                cur = await db.execute("SELECT status FROM tasks WHERE id = ?", (tid,))
                row = await cur.fetchone()
                self.assertEqual(row["status"], "cancelled")
            finally:
                await db.close()

        run(_scenario())

    def test_executor_stops_on_aborted_desktop_tool(self):
        class AbortingMoveTool(Tool):
            name = "mouse_move"
            domain = "desktop"
            async def execute(self, args):
                return ToolResult(
                    success=False,
                    data={"aborted": True, "reason": "user_mouse", "user_takeover": True},
                    message="User moved mouse",
                )

        class NeverReachedTool(Tool):
            name = "mouse_click"
            domain = "desktop"
            called = False
            async def execute(self, args):
                NeverReachedTool.called = True
                return ToolResult(success=True, message="clicked")

        reg = ToolRegistry()
        reg.register(AbortingMoveTool())
        reg.register(NeverReachedTool())
        pol = PolicyEngine()
        exe = Executor(reg, pol)

        tid = "exec-abort-1"
        now = "2026-12-16T00:00:00"

        async def _run():
            db = await models.get_db()
            try:
                await db.execute(
                    "INSERT INTO tasks (id, user_input, goal, status, created_at, updated_at) VALUES (?, 'test', 'test', 'executing', ?, ?)",
                    (tid, now, now),
                )
                await db.commit()
            finally:
                await db.close()

            h = run_controller.start_run(tid, is_gui=True)
            plan = {
                "goal": "Move and click",
                "steps": [
                    {"step_index": 0, "tool": "mouse_move", "args": {"x": 500, "y": 500}},
                    {"step_index": 1, "tool": "mouse_click", "args": {}},
                ],
            }
            report = await exe.execute_plan(tid, plan, run_handle=h)
            run_controller.finish_run(tid)
            self.assertEqual(report["status"], "cancelled")
            self.assertTrue(report["user_takeover"])
            self.assertFalse(NeverReachedTool.called)

        run(_run())

    def test_websocket_nonblocking_cancel_pause_and_overlay_routes(self):
        from fastapi.testclient import TestClient
        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            # Register a slow cooperative tool that polls run_controller's abort event
            class CooperativeSlowGuiTool(Tool):
                name = "mouse_move"
                domain = "desktop"
                started = threading.Event()

                async def execute(self, args):
                    from agent.run_controller import get_current_run_events
                    abort_ev, pause_ev = get_current_run_events()
                    self.started.set()
                    def _wait():
                        for _ in range(200):
                            if abort_ev and abort_ev.is_set():
                                return {"aborted": True, "reason": "abort_event", "user_takeover": False}
                            time.sleep(0.01)
                        return {"aborted": False}
                    res = await asyncio.to_thread(_wait)
                    if res["aborted"]:
                        return ToolResult(success=False, data=res, message="Aborted via event")
                    return ToolResult(success=True, data={"x": 10, "y": 10}, message="done")

            orig_tool = None
            slow_tool = CooperativeSlowGuiTool()

            tid = "ws-nonblock-1"
            plan = {
                "goal": "Move cursor slowly",
                "summary": "Move cursor",
                "has_destructive_steps": False,
                "max_risk_tier": "read_only",
                "steps": [{"step_index": 0, "tool": "mouse_move", "args": {"x": 10, "y": 10}}],
            }

            with TestClient(app_main.app) as client:
                orig_tool = global_registry.get("mouse_move")
                global_registry.register(slow_tool)
                try:
                    tok = get_api_token()
                    # Check overlay static routes
                    self.assertEqual(client.get("/overlay.html").status_code, 200)
                    self.assertEqual(client.get("/overlay.css").status_code, 200)
                    self.assertEqual(client.get("/overlay.js").status_code, 200)

                    # Seed awaiting_approval task
                    async def _seed():
                        db = await models.get_db()
                        try:
                            await db.execute(
                                "INSERT INTO tasks (id, user_input, goal, status, plan_json) VALUES (?, 'move', 'move', 'awaiting_approval', ?)",
                                (tid, json.dumps(plan)),
                            )
                            await db.commit()
                        finally:
                            await db.close()
                    run(_seed())

                    with client.websocket_connect(f"/ws?client=companion&token={tok}") as ws:
                        init_msg = ws.receive_json()
                        self.assertEqual(init_msg["type"], "initial_sync")

                        # Approve -> runs in background WITHOUT blocking WS receive loop
                        ws.send_json({"type": "approve", "task_id": tid})
                        exec_msg = ws.receive_json()
                        self.assertEqual(exec_msg["type"], "task_executing")
                        self.assertTrue(exec_msg["is_gui"])

                        # Wait until slow tool is running inside worker thread
                        self.assertTrue(slow_tool.started.wait(timeout=2.0))

                        # Pause & Resume while running (proves WS loop is non-blocking!)
                        ws.send_json({"type": "pause"})
                        seen_pause = False
                        for _ in range(5):
                            m = ws.receive_json()
                            if m.get("type") == "paused":
                                seen_pause = True
                                break
                        self.assertTrue(seen_pause)

                        ws.send_json({"type": "resume"})
                        seen_resume = False
                        for _ in range(5):
                            m = ws.receive_json()
                            if m.get("type") == "resumed":
                                seen_resume = True
                                break
                        self.assertTrue(seen_resume)

                        # Send cancel WITHOUT task_id on the SAME WebSocket -> must preempt immediately
                        ws.send_json({"type": "cancel"})

                        seen_types = []
                        for _ in range(8):
                            m = ws.receive_json()
                            seen_types.append(m.get("type"))
                            if "cancelled" in seen_types and "overlay_clear" in seen_types:
                                break
                        self.assertIn("cancelled", seen_types)
                        self.assertIn("overlay_clear", seen_types)

                    # Verify SQLite status updated to 'cancelled'
                    async def _check_db():
                        db = await models.get_db()
                        try:
                            cur = await db.execute("SELECT status FROM tasks WHERE id = ?", (tid,))
                            return (await cur.fetchone())["status"]
                        finally:
                            await db.close()
                    self.assertEqual(run(_check_db()), "cancelled")

                    # Verify emergency abort HTTP endpoint
                    r_abort = client.post("/api/desktop/abort", headers={"Authorization": f"Bearer {tok}"})
                    self.assertEqual(r_abort.status_code, 200)
                    self.assertTrue(r_abort.json()["aborted"])
                finally:
                    if orig_tool:
                        global_registry.register(orig_tool)

                    # Also verify non-blocking WS `chat` can be cancelled mid-planning on same WS
                    orig_create_plan = deps.planner.create_plan
                    orig_classify = deps.planner.classify_intent
                    plan_started = asyncio.Event()

                    async def slow_plan(*args, **kwargs):
                        plan_started.set()
                        await asyncio.sleep(5.0)
                        return {"success": False, "error": "timeout"}

                    deps.planner.classify_intent = lambda *a, **kw: "act"
                    deps.planner.create_plan = slow_plan
                    try:
                        with client.websocket_connect(f"/ws?client=main&token={tok}") as ws2:
                            ws2.receive_json()  # initial_sync
                            ws2.send_json({"type": "chat", "task_id": "ws-chat-cancel-1", "message": "open calculator", "mode": "plan"})
                            # Wait for status message confirming planning task started
                            st_msg = ws2.receive_json()
                            self.assertEqual(st_msg["type"], "status")
                            ws2.send_json({"type": "user_takeover"})
                            seen = []
                            for _ in range(6):
                                m = ws2.receive_json()
                                seen.append(m.get("type"))
                                if "user_takeover" in seen and "cancelled" in seen and "overlay_clear" in seen:
                                    break
                            self.assertIn("user_takeover", seen)
                            self.assertIn("cancelled", seen)
                            # Verify no duplicate 'cancelled' broadcast
                            self.assertEqual(seen.count("cancelled"), 1)
                    finally:
                        deps.planner.create_plan = orig_create_plan
                        deps.planner.classify_intent = orig_classify
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_type_text_detects_user_key_during_key_hold_and_survives_pause_resume_mouse_move(self):
        # 1. Physical user key pressed while type_text holds a synthetic key must abort on next char
        backend = FakeX11Backend()
        orig_fake_key = backend.fake_key

        def inject_user_key_on_press(kc, is_press):
            orig_fake_key(kc, is_press)
            if is_press and kc == 38:  # 'a' pressed -> simulate user pressing keycode 55
                backend.set_key_bit(55, True)

        backend.fake_key = inject_user_key_on_press
        drv = X11Driver(backend=backend)
        with self.assertRaises(UserAbortError) as ctx:
            drv.type_text("ab", interval_ms=0)
        self.assertEqual(ctx.exception.reason, "user_key")

        # 2. Pause -> move mouse (to click Resume) -> Resume must NOT falsely trigger user_mouse
        backend2 = FakeX11Backend(start_x=100, start_y=100)
        drv2 = X11Driver(backend=backend2, mouse_abort_px=12.0)
        pause_ev = threading.Event()
        pause_ev.set()

        def resume_after_mouse_move():
            time.sleep(0.03)
            backend2.px = 500
            backend2.py = 500
            pause_ev.clear()

        t = threading.Thread(target=resume_after_mouse_move, daemon=True)
        t.start()
        typed = drv2.type_text("ab", interval_ms=0, pause_event=pause_ev)
        t.join(timeout=1.0)
        self.assertEqual(typed, 2)

    def test_desktop_entry_duplicate_keys_percent_escape_and_numeric_validation(self):
        app_dir = os.path.join(self.tmp, "apps_edge")
        os.makedirs(app_dir, exist_ok=True)
        with open(os.path.join(app_dir, "dup.desktop"), "w") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Dup App\n"
                "Name=Dup App 2\n"
                "Exec=dup-app --fmt %%u %F\n"
            )
        apps = scan_desktop_entries(dirs=[app_dir])
        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["argv"], ["dup-app", "--fmt", "%u"])

        bad_res = run(MouseMoveTool().execute({"x": "not_a_num", "y": 10}))
        self.assertFalse(bad_res.success)

        backend = FakeX11Backend()
        drv = X11Driver(backend=backend)
        with patch("tools.desktop_tools.get_x11_driver", return_value=drv):
            float_res = run(MouseMoveTool().execute({"x": "150.6", "y": 200.2, "speed": "instant"}))
            self.assertTrue(float_res.success)
            self.assertEqual((float_res.data["x"], float_res.data["y"]), (151, 200))

    def test_react_gui_clears_overlay_and_http_approve_uses_run_controller(self):
        from fastapi.testclient import TestClient
        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            class FastGuiMoveTool(Tool):
                name = "mouse_move"
                domain = "desktop"
                async def execute(self, args):
                    return ToolResult(success=True, data={"x": 50, "y": 50}, message="moved")

            with TestClient(app_main.app) as client:
                orig_tool = global_registry.get("mouse_move")
                orig_react = deps.planner.react_step
                global_registry.register(FastGuiMoveTool())
                calls = [0]

                async def fake_react_step(*args, **kwargs):
                    calls[0] += 1
                    if calls[0] == 1:
                        return {"success": True, "decision": {"action": "tool", "tool": "mouse_move", "args": {"x": 50, "y": 50}}}
                    return {"success": True, "decision": {"action": "final", "answer": "Moved cursor."}}

                deps.planner.react_step = fake_react_step
                try:
                    tok = get_api_token()
                    with client.websocket_connect(f"/ws?client=overlay&token={tok}") as ws_ov:
                        ws_ov.receive_json()  # initial_sync
                        ws_ov.send_json({
                            "type": "chat",
                            "task_id": "react-gui-1",
                            "message": "move cursor",
                            "mode": "react",
                            "permission_mode": "allow_session",
                        })
                        seen = []
                        for _ in range(8):
                            m = ws_ov.receive_json()
                            seen.append(m.get("type"))
                            if "chat_complete" in seen and "overlay_clear" in seen:
                                break
                        self.assertIn("overlay_clear", seen)
                        self.assertIn("chat_complete", seen)

                    # Test HTTP /api/approve binds run_controller and aborts cleanly via /api/desktop/abort
                    tid = "http-approve-abort-1"
                    plan = {
                        "goal": "Move cursor",
                        "summary": "Move",
                        "has_destructive_steps": False,
                        "max_risk_tier": "read_only",
                        "steps": [{"step_index": 0, "tool": "mouse_move", "args": {"x": 50, "y": 50}}],
                    }

                    async def _seed():
                        db = await models.get_db()
                        try:
                            await db.execute(
                                "INSERT INTO tasks (id, user_input, goal, status, plan_json) VALUES (?, 'move', 'move', 'awaiting_approval', ?)",
                                (tid, json.dumps(plan)),
                            )
                            await db.commit()
                        finally:
                            await db.close()
                    run(_seed())

                    r_app = client.post("/api/approve", json={"task_id": tid}, headers={"Authorization": f"Bearer {tok}"})
                    self.assertEqual(r_app.status_code, 200)
                    self.assertEqual(r_app.json()["status"], "completed")
                finally:
                    deps.planner.react_step = orig_react
                    if orig_tool:
                        global_registry.register(orig_tool)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip


if __name__ == "__main__":
    unittest.main()
