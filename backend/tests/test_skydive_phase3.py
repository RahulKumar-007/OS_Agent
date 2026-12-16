"""
Phase 3 Skydive Tests:
  - Selective Vision Locator (in-memory active-window capture, optional coordinate grid,
    vision_model routing, strict bounds clamping, never writing to ~/Screenshots)
  - VisionLocateTool & automatic Vision fallback in ClickUIElementTool / SetUITextTool
  - Context-aware GUI guardrails in PolicyEngine.validate_gui_action()
  - Executor.execute_plan() honoring policy_result['requires_approval']
  - Mid-loop confirmation + overlayWindow target highlight + companionWindow review metadata in mode="gui"
  - Skydive cursor speed & fast_model / vision_model settings APIs & frontend UI wiring
"""

import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import knowledge.kb  # noqa: F401

kb_module = sys.modules["knowledge.kb"]

from agent.executor import Executor
from auth import get_api_token
from desktop.vision_locator import (
    VisionLocator,
    capture_window_in_memory,
    clamp_vision_coordinates,
    draw_coordinate_grid,
)
from desktop.x11_input import get_default_cursor_speed, set_default_cursor_speed
from llm.client import LLMClient
from permissions.policy import PolicyEngine
from tools.base import (
    RISK_DESTRUCTIVE,
    RISK_READ_ONLY,
    RISK_WRITE_REVERSIBLE,
    Tool,
    ToolRegistry,
    ToolResult,
)
from tools.gui_tools import ClickUIElementTool, SetUITextTool, VisionLocateTool


def run(coro):
    return asyncio.run(coro)


class FakeX11ForVision:
    def __init__(self):
        self.clicks = []
        self.typed = []
        self.hotkeys = []
        self.active_window = {
            "window_id": "0x2001",
            "window_id_int": 0x2001,
            "title": "Firefox Nightly — Demo",
            "wm_class": "firefox-nightly",
            "pid": 7777,
            "geometry": {"x": 200, "y": 100, "width": 800, "height": 500},
            "content_geometry": {"x": 200, "y": 100, "width": 800, "height": 500},
        }
        self.backend = self

    def get_screen_size(self):
        return (1920, 1080)

    def get_active_window(self):
        return self.active_window

    def find_window(self, window_id="", title=""):
        return 0x2001 if (not title or title.lower() in self.active_window["title"].lower()) else None

    def get_window_info(self, wid):
        return dict(self.active_window) if wid == 0x2001 else None

    def click(self, x=None, y=None, button="left", clicks=1, speed="fast", abort_event=None, pause_event=None, on_tick=None):
        self.clicks.append((x, y, button, clicks, speed))
        return int(x or 0), int(y or 0)

    def press_hotkey(self, keys, abort_event=None, pause_event=None):
        self.hotkeys.append(keys)
        return [keys] if isinstance(keys, str) else list(keys)

    def type_text(self, text, interval_ms=12, press_enter=False, abort_event=None, pause_event=None):
        self.typed.append((text, press_enter))
        return len(text) + (1 if press_enter else 0)


class TestSelectiveVisionLocator(unittest.TestCase):
    def test_clamp_vision_coordinates_and_grid_and_non_finite_rejection(self):
        geom = {"x": 200, "y": 100, "width": 800, "height": 500}

        # Valid center-area coordinates
        ok = clamp_vision_coordinates(150, 80, geom, raw_w=100, raw_h=40, screen_size=(1920, 1080))
        self.assertFalse(ok["clamped"])
        self.assertEqual((ok["screen_x"], ok["screen_y"]), (350, 180))
        self.assertEqual(ok["bounds"], {"x": 300, "y": 160, "w": 100, "h": 40})

        # Out-of-bounds negative & overflow coords clamp strictly inside window
        oob = clamp_vision_coordinates(-50, 9999, geom, raw_w=2000, raw_h=900, screen_size=(1920, 1080))
        self.assertTrue(oob["clamped"])
        self.assertEqual((oob["rel_x"], oob["rel_y"]), (0, 499))
        self.assertEqual((oob["screen_x"], oob["screen_y"]), (200, 599))
        self.assertGreaterEqual(oob["bounds"]["x"], 200)
        self.assertLessEqual(oob["bounds"]["x"] + oob["bounds"]["w"], 1000)
        self.assertGreaterEqual(oob["bounds"]["y"], 100)
        self.assertLessEqual(oob["bounds"]["y"] + oob["bounds"]["h"], 600)

        # Normalized 0..1000 coordinates
        norm = clamp_vision_coordinates(500, 500, geom, normalized=True)
        self.assertEqual((norm["screen_x"], norm["screen_y"]), (600, 350))

        # Non-finite / invalid values raise ValueError
        for bad_x, bad_y in ((float("nan"), 10), (float("inf"), 10), ("nope", 10), (None, 10)):
            with self.assertRaises(ValueError):
                clamp_vision_coordinates(bad_x, bad_y, geom)

        # Grid helper leaves original untouched and draws grid lines on copy
        src = Image.new("RGB", (320, 240), color=(30, 40, 50))
        gridded = draw_coordinate_grid(src, step_px=100)
        self.assertEqual(gridded.size, (320, 240))
        self.assertEqual(src.getpixel((100, 120)), (30, 40, 50))
        self.assertNotEqual(gridded.getpixel((100, 120)), (30, 40, 50))
        self.assertNotEqual(src.tobytes(), gridded.tobytes())

        # JSON repair strips <think>...</think> containing stray braces
        c = LLMClient()
        parsed, err = c._repair_and_parse_json(
            '<think>Let me check {bad json} first.</think>\n{"action": "tool", "tool": "click_ui_element"}'
        )
        self.assertIsNone(err)
        self.assertEqual(parsed, {"action": "tool", "tool": "click_ui_element"})

    def test_in_memory_capture_and_vision_locator_uses_vision_model(self):
        fake_drv = FakeX11ForVision()
        fake_screen = Image.new("RGB", (1920, 1080), color=(15, 25, 35))
        screenshots_dir = os.path.join(os.path.expanduser("~"), "Screenshots")
        before_files = set(os.listdir(screenshots_dir)) if os.path.isdir(screenshots_dir) else set()

        captured_calls = []

        class FakeVisionLLM(LLMClient):
            def __init__(self):
                super().__init__()
                self.model = "text-4b"
                self.vision_model = "vl-7b"

            async def chat(self, messages, temperature=None, max_tokens=None, response_format=None, model_override=None):
                captured_calls.append({"messages": messages, "model_override": model_override})
                return {
                    "content": '```json\n{"found": true, "x": 120, "y": 60, "width": 90, "height": 34, "label": "Sign In", "confidence": 0.92}\n```',
                    "usage": {},
                }

        with patch("desktop.vision_locator.ImageGrab.grab", return_value=fake_screen):
            img, meta, err = capture_window_in_memory(x11_driver=fake_drv)
            self.assertIsNone(err)
            self.assertEqual(img.size, (800, 500))

            res = run(VisionLocator().locate("Sign In button", FakeVisionLLM(), draw_grid=True, x11_driver=fake_drv))

        after_files = set(os.listdir(screenshots_dir)) if os.path.isdir(screenshots_dir) else set()
        self.assertEqual(before_files, after_files)  # Never wrote to ~/Screenshots

        self.assertTrue(res["ok"])
        self.assertTrue(res["vision_used"])
        self.assertEqual(res["model"], "vl-7b")
        self.assertEqual(captured_calls[0]["model_override"], "vl-7b")
        content_parts = captured_calls[0]["messages"][0]["content"]
        self.assertTrue(any(p.get("type") == "image_url" and p["image_url"]["url"].startswith("data:image/png;base64,") for p in content_parts))
        self.assertEqual((res["screen_x"], res["screen_y"]), (320, 160))

        # Qwen-style list-wrapped bbox_2d in default normalized mode
        class QwenListVL(LLMClient):
            def __init__(self):
                super().__init__()
                self.vision_model = "vl-qwen"
            async def chat(self, messages, temperature=None, max_tokens=None, response_format=None, model_override=None, reasoning_effort=None):
                return {"content": '[{"bbox_2d": [250, 400, 750, 600], "label": "Submit"}]', "usage": {}}

        with patch("desktop.vision_locator.ImageGrab.grab", return_value=fake_screen):
            qres = run(VisionLocator().locate("Submit", QwenListVL(), x11_driver=fake_drv))
        self.assertTrue(qres["ok"], qres)
        self.assertEqual((qres["rel_x"], qres["rel_y"]), (400, 250))
        self.assertEqual((qres["screen_x"], qres["screen_y"]), (600, 350))

        from agent.planner import Planner
        compact_str = Planner._compact_desktop_state_for_prompt({
            "window": {"title": "Stub"},
            "is_stub": True,
            "vision_available": True,
            "nodes": [],
        })
        self.assertIn('"vision_available":true', compact_str)

    def test_vision_locate_tool_and_click_ui_element_vision_fallback(self):
        fake_drv = FakeX11ForVision()
        fake_screen = Image.new("RGB", (1920, 1080), color=(20, 20, 20))
        fake_bridge = AsyncMock()
        fake_bridge.find_ui_elements = AsyncMock(return_value={
            "ok": True,
            "matches": [],
            "count": 0,
            "is_stub": True,
            "guidance": "stub tree",
        })

        class FakeVL(LLMClient):
            def __init__(self):
                super().__init__()
                self.model = "main-4b"
                self.vision_model = "vl-7b"

            async def chat(self, messages, temperature=None, max_tokens=None, response_format=None, model_override=None):
                return {"content": '{"found": true, "x": 200, "y": 150, "width": 80, "height": 30, "label": "Compose"}', "usage": {}}

        vl_client = FakeVL()
        vtool = VisionLocateTool()
        vtool.llm_client = vl_client

        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("desktop.vision_locator.get_x11_driver", return_value=fake_drv), \
             patch("desktop.vision_locator.ImageGrab.grab", return_value=fake_screen), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools._get_llm_client", return_value=vl_client), \
             patch("tools.gui_tools.hub.emit_overlay_highlight", new_callable=AsyncMock) as hl_mock, \
             patch("tools.gui_tools.hub.emit_overlay_status", new_callable=AsyncMock), \
             patch("tools.gui_tools.hub.emit_overlay_cursor", new_callable=AsyncMock):
            vres = run(vtool.execute({"target": "Compose"}))
            self.assertTrue(vres.success)
            self.assertEqual((vres.data["screen_x"], vres.data["screen_y"]), (400, 250))
            hl_mock.assert_awaited()

            # ClickUIElementTool falls back to VisionLocator when AT-SPI finds nothing and vision_model is configured
            cres = run(ClickUIElementTool().execute({"name": "Compose", "speed": "instant"}))
            self.assertTrue(cres.success, cres.message)
            self.assertTrue(cres.data["element"]["vision_used"])
            self.assertEqual(fake_drv.clicks[-1][:2], (400, 250))

            # SetUITextTool falls back to VisionLocator when AT-SPI finds nothing
            sres = run(SetUITextTool().execute({"name": "Search box", "text": "hello", "speed": "instant"}))
            self.assertTrue(sres.success, sres.message)
            self.assertEqual(fake_drv.typed[-1], ("hello", False))


class TestPolicyGuardrailsAndExecutor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aegis_p3_pol_")
        self.orig_db = models.DB_PATH
        models.DB_PATH = os.path.join(self.tmp, "agent.db")
        run(models.init_db())
        self.policy = PolicyEngine()
        self.policy.allowed_paths = [os.path.realpath(self.tmp)]
        self.policy.denied_paths = ["/etc"]

    def tearDown(self):
        models.DB_PATH = self.orig_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_validate_gui_action_classifies_safe_vs_mandatory_review(self):
        # Auto-safe GUI ops
        safe_cases = [
            ("get_ui_tree", {}, None, None),
            ("vision_locate", {"target": "Search"}, None, None),
            ("mouse_move", {"x": 100, "y": 200}, None, None),
            ("scroll", {"direction": "down", "amount": 3}, None, None),
            ("launch_app", {"app": "Calculator"}, None, None),
            ("focus_window", {"title": "Calculator"}, None, None),
            ("window_action", {"action": "minimize", "title": "Calculator"}, None, None),
            ("media_control", {"action": "play_pause"}, None, None),
            ("volume_control", {"action": "up", "level": 5}, None, None),
            ("press_hotkey", {"keys": "ctrl+l"}, None, None),
            ("click_ui_element", {"name": "7"}, {"title": "Calculator"}, {"role": "push button", "name": "7"}),
            ("set_ui_text", {"name": "Search", "text": "weather"}, {"title": "Firefox"}, {"role": "text", "name": "Search"}),
        ]
        for tool, args, win, node in safe_cases:
            pol = self.policy.validate_gui_action(tool, args, active_window=win, target_node=node)
            self.assertTrue(pol["allowed"], f"{tool} unexpectedly denied")
            self.assertFalse(pol["requires_approval"], f"Expected safe for {tool} {args}, got: {pol}")

        # Mandatory pause & review triggers
        risky_cases = [
            ("set_ui_text", {"text": "s3cr3t"}, None, {"role": "password text", "name": "Password"}, "password_entry"),
            ("type_text", {"text": "s3cr3t"}, None, {"role": "password text", "name": ""}, "password_entry"),
            ("click_ui_element", {"name": "Delete"}, None, {"role": "push button", "name": "Delete"}, "destructive_label"),
            ("click_ui_element", {"name": "Remove Account"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Send"}, None, {"role": "push button", "name": "Send"}, "destructive_label"),
            ("click_ui_element", {"name": "Submit"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Pay Now"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Checkout"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Confirm"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Format"}, None, None, "destructive_label"),
            ("click_ui_element", {"name": "Empty Trash"}, None, None, "destructive_label"),
            ("press_hotkey", {"keys": "Alt+F4"}, None, None, "dangerous_hotkey"),
            ("press_hotkey", {"keys": "Ctrl+Q"}, None, None, "dangerous_hotkey"),
            ("press_hotkey", {"keys": ["ctrl", "shift", "delete"]}, None, None, "dangerous_hotkey"),
            ("terminal_session", {"command": "ls"}, None, None, "terminal"),
            ("vscode_run_command", {"command": "workbench.action.terminal.new"}, None, None, "system_mutation"),
            ("run_scheduled_job", {"job_id": "j1"}, None, None, "system_mutation"),
            ("launch_app", {"app": "gnome-terminal"}, None, None, "system_settings"),
            ("window_action", {"action": "close", "title": "Editor"}, None, None, "window_close"),
            ("click_ui_element", {"name": "Reset Settings"}, {"title": "GNOME Settings", "wm_class": "gnome-control-center"}, None, "system_settings"),
        ]
        for tool, args, win, node, expected_cat in risky_cases:
            pol = self.policy.validate_gui_action(tool, args, active_window=win, target_node=node)
            self.assertTrue(pol["allowed"])
            self.assertTrue(pol["requires_approval"], f"Expected requires_approval=True for {tool} {args} {node}")
            self.assertEqual(pol["category"], expected_cat, f"Wrong category for {tool} {args}: {pol}")

        # Denied path inside GUI tool args
        denied = self.policy.validate_gui_action("launch_app", {"path": "/etc/shadow"})
        self.assertFalse(denied["allowed"])

    def test_executor_honors_requires_approval_when_unapproved_and_runs_when_approved(self):
        executed = []

        class FakeDeleteTool(Tool):
            name = "delete_file"
            domain = "files"
            risk_tier = RISK_DESTRUCTIVE
            async def execute(self, args):
                executed.append(args)
                return ToolResult(success=True, message="deleted")

        reg = ToolRegistry()
        reg.register(FakeDeleteTool())
        exe = Executor(reg, self.policy)

        target = os.path.join(self.tmp, "victim.txt")
        with open(target, "w") as f:
            f.write("keep me")

        tid = "exec-req-app-1"
        async def _seed():
            db = await models.get_db()
            try:
                await db.execute(
                    "INSERT INTO tasks (id, user_input, goal, status) VALUES (?, 'delete', 'delete', 'executing')",
                    (tid,),
                )
                await db.commit()
            finally:
                await db.close()
        run(_seed())

        plan = {
            "goal": "delete file",
            "steps": [{"step_index": 0, "tool": "delete_file", "args": {"path": target}}],
        }

        # Unapproved call -> must NOT execute delete_file!
        rep_unapproved = run(exe.execute_plan(tid, plan))
        self.assertEqual(rep_unapproved["status"], "awaiting_approval")
        self.assertTrue(rep_unapproved["requires_approval"])
        self.assertEqual(rep_unapproved["completed_steps"], 0)
        self.assertEqual(executed, [])

        # Approved call -> executes cleanly
        rep_approved = run(exe.execute_plan(tid, plan, approved=True))
        self.assertEqual(rep_approved["status"], "completed")
        self.assertEqual(rep_approved["completed_steps"], 1)
        self.assertEqual(len(executed), 1)


class TestPhase3MidLoopGuardrailsAndSettingsUI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aegis_p3_ws_")
        self.orig_db = models.DB_PATH
        self.orig_kb_db = kb_module.DB_PATH
        models.DB_PATH = os.path.join(self.tmp, "agent.db")
        kb_module.DB_PATH = os.path.join(self.tmp, "kb.db")
        run(models.init_db())
        run(kb_module.init_kb_db())

    def tearDown(self):
        set_default_cursor_speed("fast")
        models.DB_PATH = self.orig_db
        kb_module.DB_PATH = self.orig_kb_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mid_loop_guardrails_highlight_and_confirm_even_in_allow_safe_and_allow_session(self):
        from fastapi.testclient import TestClient

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            clicked_names = []
            typed_texts = []

            class MockTree(Tool):
                name = "get_ui_tree"
                domain = "desktop"
                risk_tier = RISK_READ_ONLY
                async def execute(self, args):
                    return ToolResult(success=True, data={
                        "window": {"title": "Mail Client", "wm_class": "thunderbird"},
                        "is_stub": False,
                        "nodes": [
                            {"node_id": "n1", "role": "push button", "name": "Compose", "bounds": {"x": 50, "y": 80, "w": 90, "h": 32}},
                            {"node_id": "n2", "role": "password text", "name": "SMTP Password", "states": ["focused", "editable"], "bounds": {"x": 120, "y": 140, "w": 220, "h": 28}},
                            {"node_id": "n3", "role": "push button", "name": "Send", "bounds": {"x": 300, "y": 400, "w": 85, "h": 34}},
                        ],
                    }, message="3 nodes")

            class MockClick(Tool):
                name = "click_ui_element"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    clicked_names.append(args.get("name") or args.get("node_id"))
                    return ToolResult(success=True, data={"x": 342, "y": 417}, message=f"Clicked {args}")

            class MockType(Tool):
                name = "type_text"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    typed_texts.append(args.get("text"))
                    return ToolResult(success=True, data={"typed_chars": len(args.get("text", ""))}, message="Typed")

            with TestClient(app_main.app) as client:
                orig_tools = {n: global_registry.get(n) for n in ("get_ui_tree", "click_ui_element", "type_text")}
                orig_gui_step = deps.planner.gui_step
                global_registry.register(MockTree())
                global_registry.register(MockClick())
                global_registry.register(MockType())

                # Sequence: safe click 'Compose' (auto-runs in allow_safe)
                # -> type_text into focused password field (MUST pause & highlight)
                # -> click 'Send' (MUST pause even in allow_session & highlight at (300, 400, 85, 34))
                # -> final
                steps = iter([
                    {"action": "tool", "tool": "click_ui_element", "args": {"node_id": "n1", "name": "Compose"}, "thought": "Open compose"},
                    {"action": "tool", "tool": "type_text", "args": {"text": "my-secret"}, "thought": "Enter SMTP password"},
                    {"action": "tool", "tool": "click_ui_element", "args": {"node_id": "n3", "name": "Send"}, "thought": "Send email"},
                    {"action": "final", "answer": "Composed and sent."},
                ])

                async def fake_gui_step(*args, **kwargs):
                    return {"success": True, "decision": next(steps), "usage": {}}

                deps.planner.gui_step = fake_gui_step
                try:
                    tok = get_api_token()
                    tid = "gui-guardrail-1"
                    with client.websocket_connect(f"/ws?client=companion&token={tok}") as ws:
                        ws.receive_json()  # initial_sync
                        ws.send_json({
                            "type": "chat",
                            "task_id": tid,
                            "message": "Compose and send mail",
                            "mode": "gui",
                            "permission_mode": "allow_safe",
                        })

                        # 1. 'Compose' auto-runs -> then pauses on focused password field with overlay_highlight
                        events_1 = []
                        perm_1 = None
                        for _ in range(15):
                            m = ws.receive_json()
                            events_1.append(m)
                            if m.get("type") == "permission_required":
                                perm_1 = m
                                break
                        self.assertEqual(clicked_names, ["Compose"])
                        self.assertEqual(typed_texts, [])
                        self.assertIsNotNone(perm_1)
                        self.assertEqual(perm_1["plan"]["gui_review"]["category"], "password_entry")
                        hl_1 = [e for e in events_1 if e.get("type") == "overlay_highlight"]
                        self.assertTrue(hl_1)
                        self.assertEqual((hl_1[-1]["x"], hl_1[-1]["y"]), (120, 140))

                        # Approve password -> pauses on 'Send'
                        ws.send_json({"type": "approve", "task_id": tid})
                        events_2 = []
                        perm_2 = None
                        for _ in range(15):
                            m = ws.receive_json()
                            events_2.append(m)
                            if m.get("type") == "permission_required":
                                perm_2 = m
                                break
                        self.assertEqual(typed_texts, ["my-secret"])
                        self.assertIsNotNone(perm_2)
                        self.assertEqual(perm_2["plan"]["gui_review"]["category"], "destructive_label")
                        self.assertEqual(perm_2["max_risk_tier"], RISK_DESTRUCTIVE)
                        hl_2 = [e for e in events_2 if e.get("type") == "overlay_highlight"]
                        self.assertTrue(hl_2)
                        self.assertEqual((hl_2[-1]["x"], hl_2[-1]["y"], hl_2[-1]["width"], hl_2[-1]["height"]), (300, 400, 85, 34))

                        # Reject 'Send' -> clears overlay and does NOT click Send
                        ws.send_json({"type": "reject", "task_id": tid})
                        rej_types = []
                        for _ in range(6):
                            m = ws.receive_json()
                            rej_types.append(m.get("type"))
                            if "rejected" in rej_types and "overlay_clear" in rej_types:
                                break
                        self.assertIn("rejected", rej_types)
                        self.assertIn("overlay_clear", rej_types)
                        self.assertEqual(clicked_names, ["Compose"])

                    # Verify mandatory guardrail ALSO pauses under permission_mode='allow_session'
                    steps_session = iter([
                        {"action": "tool", "tool": "click_ui_element", "args": {"node_id": "n3", "name": "Send"}, "thought": "Send"},
                    ])
                    deps.planner.gui_step = lambda *a, **kw: asyncio.sleep(0, result={"success": True, "decision": next(steps_session), "usage": {}})
                    with client.websocket_connect(f"/ws?client=companion&token={tok}") as ws2:
                        ws2.receive_json()
                        ws2.send_json({
                            "type": "chat",
                            "task_id": "gui-guardrail-session-1",
                            "message": "Click Send",
                            "mode": "gui",
                            "permission_mode": "allow_session",
                        })
                        seen_perm = False
                        for _ in range(10):
                            m = ws2.receive_json()
                            if m.get("type") == "permission_required":
                                seen_perm = True
                                break
                        self.assertTrue(seen_perm)
                finally:
                    deps.planner.gui_step = orig_gui_step
                    for n, t in orig_tools.items():
                        if t:
                            global_registry.register(t)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_desktop_settings_and_llm_settings_ui_wiring(self):
        from fastapi.testclient import TestClient

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            with TestClient(app_main.app) as client:
                tok = get_api_token()
                hdrs = {"Authorization": f"Bearer {tok}"}

                # Desktop cursor speed GET/PUT & validation
                r0 = client.get("/api/desktop/settings", headers=hdrs)
                self.assertEqual(r0.status_code, 200)
                self.assertIn("cursor_speed", r0.json())

                for spd in ("instant", "fast", "normal", "human"):
                    r_ok = client.put("/api/desktop/settings", headers=hdrs, json={"cursor_speed": spd})
                    self.assertEqual(r_ok.status_code, 200)
                    self.assertEqual(r_ok.json()["cursor_speed"], spd)
                    self.assertEqual(get_default_cursor_speed(), spd)

                r_bad = client.put("/api/desktop/settings", headers=hdrs, json={"cursor_speed": "warp9"})
                self.assertEqual(r_bad.status_code, 400)

                # Frontend settings UI exposes fast_model, vision_model, cursor speed, and companion review countdown
                html = client.get("/").text
                self.assertIn('id="llmFastModel"', html)
                self.assertIn('id="llmVisionModel"', html)
                self.assertIn('id="skydiveCursorSpeed"', html)

                app_js = client.get("/app.js").text
                self.assertIn("llmFastModel", app_js)
                self.assertIn("llmVisionModel", app_js)
                self.assertIn("/api/desktop/settings", app_js)

                cmp_js = client.get("/companion.js").text
                self.assertIn("gui_review", cmp_js)
                self.assertIn("alertCountdownTimer", cmp_js)
                self.assertIn("setGuiControlActive", cmp_js)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_stub_window_vision_locate_guardrails_and_string_bool_coercion(self):
        from fastapi.testclient import TestClient

        # 1. String "false" for use_vision must NOT invoke VisionLocator
        fake_drv = FakeX11ForVision()
        fake_bridge = AsyncMock()
        fake_bridge.find_ui_elements = AsyncMock(return_value={
            "ok": True, "matches": [], "count": 0, "is_stub": True, "guidance": "stub",
        })
        vl_mock = AsyncMock()
        vl_client = LLMClient()
        vl_client.vision_model = "vl-7b"
        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools._get_llm_client", return_value=vl_client), \
             patch("tools.gui_tools.get_vision_locator", return_value=vl_mock):
            cres = run(ClickUIElementTool().execute({"name": "Compose", "use_vision": "false"}))
            self.assertFalse(cres.success)
            vl_mock.locate.assert_not_called()

        # 2. VisionLocator handles 400 on reasoning_effort and reasoning_content fallback
        fake_screen = Image.new("RGB", (1920, 1080), color=(20, 20, 20))
        class ReasoningFallbackVL(LLMClient):
            def __init__(self):
                super().__init__()
                self.vision_model = "vl-reason"
                self.calls = []
            async def chat(self, messages, temperature=None, max_tokens=None, response_format=None, model_override=None, reasoning_effort=None):
                self.calls.append(reasoning_effort)
                if reasoning_effort is not None:
                    return {"content": "", "error": "LLM returned HTTP 400: unsupported reasoning_effort", "usage": {}, "raw": {}}
                return {
                    "content": "",
                    "raw": {"choices": [{"message": {"content": "", "reasoning_content": '{"found": true, "x": 100, "y": 50, "width": 60, "height": 28, "label": "Pay"}'}}]},
                    "usage": {},
                }
        rvl = ReasoningFallbackVL()
        with patch("desktop.vision_locator.ImageGrab.grab", return_value=fake_screen):
            vres = run(VisionLocator().locate("Pay button", rvl, x11_driver=fake_drv))
        self.assertTrue(vres["ok"], vres)
        self.assertEqual(rvl.calls, ["none", None])
        self.assertEqual((vres["screen_x"], vres["screen_y"]), (300, 150))

        # 3. Stub window: vision_locate -> mouse_click / type_text still enforces mandatory guardrails
        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            stub_clicks = []
            stub_typed = []

            class StubTree(Tool):
                name = "get_ui_tree"
                domain = "desktop"
                risk_tier = RISK_READ_ONLY
                async def execute(self, args):
                    return ToolResult(success=True, data={
                        "window": {"title": "Browser Account", "wm_class": "firefox-nightly"},
                        "is_stub": True,
                        "nodes": [],
                    }, message="stub tree")

            class MockVision(Tool):
                name = "vision_locate"
                domain = "desktop"
                risk_tier = RISK_READ_ONLY
                async def execute(self, args):
                    tgt = args.get("target", "")
                    if "password" in tgt.lower():
                        return ToolResult(success=True, data={
                            "ok": True, "found": True, "target": tgt, "label": "Password",
                            "screen_x": 450, "screen_y": 240,
                            "bounds": {"x": 360, "y": 225, "w": 180, "h": 30},
                        }, message="Located Password")
                    return ToolResult(success=True, data={
                        "ok": True, "found": True, "target": tgt, "label": "Delete Account",
                        "screen_x": 520, "screen_y": 410,
                        "bounds": {"x": 460, "y": 395, "w": 120, "h": 30},
                    }, message="Located Delete Account")

            class MockMouseClick(Tool):
                name = "mouse_click"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    stub_clicks.append((args.get("x"), args.get("y")))
                    return ToolResult(success=True, data={"x": args.get("x"), "y": args.get("y")}, message="clicked")

            class MockStubType(Tool):
                name = "type_text"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    stub_typed.append(args.get("text"))
                    return ToolResult(success=True, data={"typed_chars": len(args.get("text", ""))}, message="typed")

            with TestClient(app_main.app) as client:
                orig_tools = {n: global_registry.get(n) for n in ("get_ui_tree", "vision_locate", "mouse_click", "type_text")}
                orig_gui_step = deps.planner.gui_step
                global_registry.register(StubTree())
                global_registry.register(MockVision())
                global_registry.register(MockMouseClick())
                global_registry.register(MockStubType())

                steps = iter([
                    {"action": "tool", "tool": "vision_locate", "args": {"target": "Password input"}, "thought": "Locate password"},
                    {"action": "tool", "tool": "mouse_click", "args": {"x": 450, "y": 240}, "thought": "Focus password"},
                    {"action": "tool", "tool": "type_text", "args": {"text": "hunter2"}, "thought": "Type password"},
                    {"action": "tool", "tool": "vision_locate", "args": {"target": "Delete Account button"}, "thought": "Locate delete"},
                    {"action": "tool", "tool": "mouse_click", "args": {"x": 520, "y": 410}, "thought": "Click delete"},
                ])
                deps.planner.gui_step = lambda *a, **kw: asyncio.sleep(0, result={"success": True, "decision": next(steps), "usage": {}})
                try:
                    tok = get_api_token()
                    tid = "stub-guardrail-1"
                    with client.websocket_connect(f"/ws?client=companion&token={tok}") as ws:
                        ws.receive_json()
                        ws.send_json({
                            "type": "chat",
                            "task_id": tid,
                            "message": "Delete account in stub browser",
                            "mode": "gui",
                            "permission_mode": "allow_session",
                        })

                        # Expect pause before mouse_click on Password field (password_entry)
                        p1 = None
                        for _ in range(15):
                            m = ws.receive_json()
                            if m.get("type") == "permission_required":
                                p1 = m
                                break
                        self.assertIsNotNone(p1)
                        self.assertEqual(p1["plan"]["gui_review"]["category"], "password_entry")
                        self.assertEqual(stub_clicks, [])

                        # Approve click -> expect pause before type_text into visually-focused password field
                        ws.send_json({"type": "approve", "task_id": tid})
                        p2 = None
                        for _ in range(15):
                            m = ws.receive_json()
                            if m.get("type") == "permission_required":
                                p2 = m
                                break
                        self.assertIsNotNone(p2)
                        self.assertEqual(p2["plan"]["gui_review"]["category"], "password_entry")
                        self.assertEqual(stub_typed, [])

                        # Approve password typing -> vision_locate runs -> pauses on mouse_click at Delete Account
                        ws.send_json({"type": "approve", "task_id": tid})
                        p3 = None
                        ev3 = []
                        for _ in range(15):
                            m = ws.receive_json()
                            ev3.append(m)
                            if m.get("type") == "permission_required":
                                p3 = m
                                break
                        self.assertIsNotNone(p3)
                        self.assertEqual(p3["plan"]["gui_review"]["category"], "destructive_label")
                        self.assertEqual(p3["plan"]["gui_review"]["target_bounds"], {"x": 460, "y": 395, "w": 120, "h": 30})
                        self.assertEqual(len(stub_clicks), 1)
                finally:
                    deps.planner.gui_step = orig_gui_step
                    for n, t in orig_tools.items():
                        if t:
                            global_registry.register(t)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip


if __name__ == "__main__":
    unittest.main()
