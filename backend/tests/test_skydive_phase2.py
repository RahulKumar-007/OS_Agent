"""
Phase 2 Skydive Tests:
  - Length-prefixed JSON-lines AT-SPI IPC framing & stderr warning isolation
  - Stub/empty AT-SPI tree detection (<= 2 interactive nodes on browsers/Electron)
  - Semantic UI tools (get_ui_tree, find_ui_elements, click_ui_element, set_ui_text, focus_ui_element)
  - ToolRegistry domain_filter="desktop" & include_core=False omitting CORE_TOOL_NAMES
  - LLMClient.generate_json(model_override=...) & save_config() clearing empty fast_model/vision_model
  - Planner.gui_step() fast_model routing & desktop-only prompt budget
  - Resumable mode="gui" closed-loop execution across awaiting_approval -> approve (WS + HTTP)
"""

import asyncio
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import yaml

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import knowledge.kb  # noqa: F401

kb_module = sys.modules["knowledge.kb"]

from agent.planner import Planner
from desktop.atspi_bridge import (
    AtspiBridge,
    classify_ui_tree,
    encode_frame,
    filter_ui_nodes,
    is_browser_or_electron,
    read_frame,
)
from desktop.x11_input import UserAbortError
from llm.client import LLMClient
from tools.base import (
    CORE_TOOL_NAMES,
    RISK_READ_ONLY,
    RISK_WRITE_REVERSIBLE,
    Tool,
    ToolRegistry,
    ToolResult,
)
from tools.gui_tools import (
    ALL_GUI_TOOLS,
    ClickUIElementTool,
    FindUIElementsTool,
    FocusUIElementTool,
    GetUITreeTool,
    SetUITextTool,
)


def run(coro):
    return asyncio.run(coro)


class FakeX11ForGui:
    def __init__(self):
        self.clicks = []
        self.typed = []
        self.hotkeys = []
        self.active_window = {
            "window_id": "0xabc",
            "window_id_int": 0xABC,
            "title": "Text Editor",
            "wm_class": "org.gnome.TextEditor",
            "pid": 9999,
            "geometry": {"x": 100, "y": 100, "width": 600, "height": 400},
        }
        self.abort_on_click = False

    def get_active_window(self):
        return self.active_window

    def find_window(self, window_id="", title=""):
        return 0xABC if title else None

    def click(self, x=None, y=None, button="left", clicks=1, speed="fast", abort_event=None, pause_event=None, on_tick=None):
        if self.abort_on_click:
            raise UserAbortError("User moved mouse — yielding control.", reason="user_mouse")
        self.clicks.append((x, y, button, clicks, speed))
        return int(x or 0), int(y or 0)

    def press_hotkey(self, keys, abort_event=None, pause_event=None):
        self.hotkeys.append(keys)
        return [keys] if isinstance(keys, str) else list(keys)

    def type_text(self, text, interval_ms=12, press_enter=False, abort_event=None, pause_event=None):
        self.typed.append((text, press_enter))
        return len(text) + (1 if press_enter else 0)


class TestAtspiFramingAndStubs(unittest.TestCase):
    def test_length_prefixed_json_lines_roundtrip(self):
        buf = io.BytesIO()
        p1 = {"id": 1, "op": "get_ui_tree", "text": "héllo 🚀\nline2"}
        p2 = {"id": 2, "nodes": [{"node_id": "n1", "name": "Save"}]}
        buf.write(encode_frame(p1))
        buf.write(b"\n")  # tolerate stray blank line between frames
        buf.write(encode_frame(p2))
        buf.seek(0)

        self.assertEqual(read_frame(buf), p1)
        self.assertEqual(read_frame(buf), p2)
        self.assertIsNone(read_frame(buf))

    def test_read_frame_rejects_truncated_and_invalid_lengths(self):
        bad = io.BytesIO(b"100\n{\"a\":1}\n")
        with self.assertRaises(EOFError):
            read_frame(bad)

        bad_len = io.BytesIO(b"-5\n{}\n")
        with self.assertRaises(ValueError):
            read_frame(bad_len)

    def test_worker_stderr_isolation_with_length_prefixed_ipc(self):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
            tf.write(
                "import sys\n"
                "from desktop.atspi_bridge import encode_frame, read_frame\n"
                "sys.stderr.write('(process:1): dbind-WARNING **: stale socket\\n')\n"
                "sys.stderr.flush()\n"
                "while True:\n"
                "    req = read_frame(sys.stdin.buffer)\n"
                "    if req is None or req.get('op') == 'shutdown':\n"
                "        sys.stdout.buffer.write(encode_frame({'id': req.get('id') if req else 0, 'ok': True}))\n"
                "        sys.stdout.buffer.flush()\n"
                "        break\n"
                "    sys.stderr.write('GLib-WARNING **: noisy warning\\n')\n"
                "    sys.stderr.flush()\n"
                "    sys.stdout.buffer.write(encode_frame({'id': req['id'], 'ok': True, 'echo': req['op']}))\n"
                "    sys.stdout.buffer.flush()\n"
            )
            worker_path = tf.name
        try:
            env_py = sys.executable
            bridge = AtspiBridge(python_exe=env_py, worker_script=worker_path)
            # Ensure PYTHONPATH lets the temp worker import desktop.atspi_bridge
            orig_pp = os.environ.get("PYTHONPATH")
            os.environ["PYTHONPATH"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            try:
                res = bridge._request_sync("ping")
                self.assertTrue(res["ok"])
                self.assertEqual(res["echo"], "ping")
                # Give stderr reader a moment
                import time
                time.sleep(0.05)
                stderr_text = "\n".join(bridge.recent_stderr())
                self.assertIn("dbind-WARNING", stderr_text)
                self.assertIn("GLib-WARNING", stderr_text)
            finally:
                bridge.close()
                if orig_pp is None:
                    os.environ.pop("PYTHONPATH", None)
                else:
                    os.environ["PYTHONPATH"] = orig_pp
        finally:
            os.unlink(worker_path)

    def test_stub_detection_for_browsers_electron_and_empty_trees(self):
        self.assertTrue(is_browser_or_electron(app_name="firefox-nightly", wm_class="Navigator"))
        self.assertTrue(is_browser_or_electron(wm_class="antigravity"))
        self.assertFalse(is_browser_or_electron(app_name="gnome-calculator", wm_class="org.gnome.Calculator"))

        stub_nodes = [
            {"node_id": "n1", "role": "push button", "name": "Close", "actions": ["click"]},
            {"node_id": "n2", "role": "document web", "name": "Page"},
        ]
        res_browser = classify_ui_tree(stub_nodes, app_name="antigravity", wm_class="antigravity")
        self.assertTrue(res_browser["is_stub"])
        self.assertEqual(res_browser["stub_reason"], "browser_or_electron_stub")
        self.assertIn("keyboard shortcuts", res_browser["guidance"])

        rich_browser_nodes = stub_nodes + [
            {"node_id": "n3", "role": "text", "name": "Address bar"},
        ]
        res_browser_ok = classify_ui_tree(rich_browser_nodes, app_name="firefox", wm_class="firefox")
        self.assertFalse(res_browser_ok["is_stub"])

        res_disabled = classify_ui_tree([], app_name="gedit", toolkit_accessibility=False)
        self.assertTrue(res_disabled["is_stub"])
        self.assertEqual(res_disabled["stub_reason"], "toolkit_accessibility_disabled")
        self.assertIn("gsettings", res_disabled["guidance"])

        res_empty = classify_ui_tree([], app_name="custom-gl", toolkit_accessibility=True)
        self.assertTrue(res_empty["is_stub"])
        self.assertEqual(res_empty["stub_reason"], "empty_tree")

        gtk_nodes = [{"node_id": "n1", "role": "push button", "name": "Save", "actions": ["click"]}]
        res_gtk = classify_ui_tree(gtk_nodes, app_name="org.gnome.TextEditor", toolkit_accessibility=False)
        self.assertFalse(res_gtk["is_stub"])

    def test_filter_ui_nodes(self):
        nodes = [
            {"node_id": "n1", "role": "push button", "name": "Save", "text": ""},
            {"node_id": "n2", "role": "push button", "name": "Cancel", "text": ""},
            {"node_id": "n3", "role": "text", "name": "Search", "text": "hello world"},
        ]
        self.assertEqual(len(filter_ui_nodes(nodes, role="push button")), 2)
        self.assertEqual(filter_ui_nodes(nodes, query="hello")[0]["node_id"], "n3")
        self.assertEqual(len(filter_ui_nodes(nodes, limit=1)), 1)


class TestGuiToolsAndRegistry(unittest.TestCase):
    def test_gui_tools_risk_tiers_and_desktop_prompt_omits_core_fs_tools(self):
        reg = ToolRegistry()
        for name in CORE_TOOL_NAMES:
            class _CoreStub(Tool):
                async def execute(self, args):
                    return ToolResult(success=True)
            t = _CoreStub()
            t.name = name
            t.domain = "files" if name != "discover_tools" else "system"
            t.description = f"core {name}"
            reg.register(t)

        for t in ALL_GUI_TOOLS:
            reg.register(t)

        self.assertEqual(reg.get_risk_tier("get_ui_tree"), RISK_READ_ONLY)
        self.assertEqual(reg.get_risk_tier("find_ui_elements"), RISK_READ_ONLY)
        self.assertEqual(reg.get_risk_tier("focus_ui_element"), RISK_READ_ONLY)
        self.assertEqual(reg.get_risk_tier("click_ui_element"), RISK_WRITE_REVERSIBLE)
        self.assertEqual(reg.get_risk_tier("set_ui_text"), RISK_WRITE_REVERSIBLE)

        prompt_tools = reg.get_relevant_tools_for_prompt(
            "click the save button", max_tools=20, include_core=False, domain_filter="desktop"
        )
        for core_name in CORE_TOOL_NAMES:
            self.assertNotIn(f"**{core_name}**", prompt_tools)
        self.assertIn("**click_ui_element**", prompt_tools)
        self.assertIn("**get_ui_tree**", prompt_tools)

    def test_gui_tools_execution_and_overlay_highlights(self):
        fake_drv = FakeX11ForGui()
        fake_bridge = AsyncMock()
        fake_bridge.get_ui_tree = AsyncMock(return_value={
            "ok": True,
            "app_name": "org.gnome.TextEditor",
            "window_title": "Text Editor",
            "pid": 9999,
            "nodes": [
                {"node_id": "n1", "role": "push button", "name": "Save", "bounds": {"x": 200, "y": 120, "w": 80, "h": 30}, "actions": ["click"]},
                {"node_id": "n2", "role": "text", "name": "Editor", "text": "", "bounds": {"x": 120, "y": 180, "w": 400, "h": 200}},
            ],
            "is_stub": False,
            "stub_reason": None,
            "interactive_count": 2,
            "toolkit_accessibility": True,
            "toolkit_guidance": "enabled",
        })
        fake_bridge.find_ui_elements = AsyncMock(return_value={
            "ok": True,
            "matches": [
                {"node_id": "n1", "role": "push button", "name": "Save", "bounds": {"x": 200, "y": 120, "w": 80, "h": 30}, "actions": ["click"]},
            ],
            "count": 1,
            "is_stub": False,
        })
        fake_bridge.focus_element = AsyncMock(return_value={
            "ok": True,
            "focused": True,
            "element": {"node_id": "n1", "role": "push button", "name": "Save", "bounds": {"x": 200, "y": 120, "w": 80, "h": 30}},
        })
        fake_bridge.do_action = AsyncMock(return_value={
            "ok": True,
            "invoked": True,
            "action_name": "click",
            "element": {"node_id": "n1", "role": "push button", "name": "Save"},
        })

        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools.hub.emit_overlay_highlight", new_callable=AsyncMock) as hl_mock, \
             patch("tools.gui_tools.hub.emit_overlay_status", new_callable=AsyncMock), \
             patch("tools.gui_tools.hub.emit_overlay_cursor", new_callable=AsyncMock), \
             patch("tools.gui_tools.hub.emit_overlay_clear", new_callable=AsyncMock) as clr_mock:

            res_tree = run(GetUITreeTool().execute({}))
            self.assertTrue(res_tree.success)
            self.assertEqual(res_tree.data["count"], 2)

            res_find = run(FindUIElementsTool().execute({"query": "Save"}))
            self.assertTrue(res_find.success)
            self.assertEqual(res_find.data["matches"][0]["node_id"], "n1")

            res_click = run(ClickUIElementTool().execute({"node_id": "n1", "speed": "instant"}))
            self.assertTrue(res_click.success)
            # Highlighted bounds (200, 120, 80, 30) and clicked center (240, 135)
            hl_mock.assert_any_call(200, 120, 80, 30, label="Save", task_id=None)
            self.assertEqual(fake_drv.clicks[-1][:2], (240, 135))

            res_atspi = run(ClickUIElementTool().execute({"node_id": "n1", "method": "atspi"}))
            self.assertTrue(res_atspi.success)
            self.assertEqual(res_atspi.data["method"], "atspi")

            # Set text on n2
            fake_bridge.focus_element = AsyncMock(return_value={
                "ok": True,
                "focused": True,
                "element": {"node_id": "n2", "role": "text", "name": "Editor", "bounds": {"x": 120, "y": 180, "w": 400, "h": 200}},
            })
            res_text = run(SetUITextTool().execute({"node_id": "n2", "text": "Hello Skydive", "press_enter": True}))
            self.assertTrue(res_text.success)
            self.assertIn("ctrl+a", fake_drv.hotkeys)
            self.assertEqual(fake_drv.typed[-1], ("Hello Skydive", True))

            res_focus = run(FocusUIElementTool().execute({"node_id": "n2"}))
            self.assertTrue(res_focus.success)

            # Edge case: missing text arg
            res_bad_text = run(SetUITextTool().execute({"node_id": "n2"}))
            self.assertFalse(res_bad_text.success)

            # Edge case: user mouse abort during click_ui_element
            fake_drv.abort_on_click = True
            res_abort = run(ClickUIElementTool().execute({"node_id": "n2"}))
            self.assertFalse(res_abort.success)
            self.assertTrue(res_abort.data["aborted"])
            self.assertTrue(res_abort.data["user_takeover"])
            clr_mock.assert_awaited()


class TestLLMClientAndPlannerGui(unittest.TestCase):
    def test_generate_json_forwards_model_override_and_save_config_clears_empty(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
            yaml.safe_dump({
                "llm": {
                    "provider": "lmstudio",
                    "base_url": "http://localhost:1234/v1",
                    "model": "main-27b",
                    "fast_model": "fast-4b",
                    "vision_model": "vl-7b",
                }
            }, tf)
            cfg_path = tf.name

        try:
            client = LLMClient(config_path=cfg_path)
            seen_overrides = []

            async def fake_chat(messages, temperature=None, max_tokens=None, response_format=None, model_override=None):
                seen_overrides.append((response_format, model_override))
                if response_format is not None:
                    return {"content": "", "error": "response_format unsupported"}
                return {"content": '{"action":"final","answer":"ok"}', "usage": {}}

            client.chat = fake_chat
            res = run(client.generate_json([{"role": "user", "content": "hi"}], model_override="fast-4b"))
            self.assertEqual(res["parsed"]["action"], "final")
            self.assertEqual(
                seen_overrides,
                [({"type": "json_object"}, "fast-4b"), (None, "fast-4b")],
            )

            # Clearing fast_model / vision_model must actually remove them from config.yaml
            client.update_config(fast_model="", vision_model="")
            self.assertIsNone(client.fast_model)
            self.assertIsNone(client.vision_model)
            self.assertTrue(client.save_config())
            with open(cfg_path, "r") as f:
                saved = yaml.safe_load(f)
            self.assertNotIn("fast_model", saved["llm"])
            self.assertNotIn("vision_model", saved["llm"])
        finally:
            os.unlink(cfg_path)

    def test_planner_gui_step_uses_fast_model_and_excludes_core_fs_tools(self):
        reg = ToolRegistry()
        for name in CORE_TOOL_NAMES:
            class _FS(Tool):
                async def execute(self, args):
                    return ToolResult(success=True)
            t = _FS()
            t.name = name
            t.domain = "files" if name != "discover_tools" else "system"
            reg.register(t)
        for t in ALL_GUI_TOOLS:
            reg.register(t)

        captured_calls = []

        class FakeLLM(LLMClient):
            def __init__(self):
                super().__init__()
                self.model = "heavy-27b"
                self.fast_model = "fast-4b"

            async def generate_json(self, messages, temperature=None, model_override=None):
                captured_calls.append({"messages": messages, "model_override": model_override})
                return {
                    "content": '{"action":"tool","tool":"click_ui_element","args":{"node_id":"n1"}}',
                    "parsed": {"action": "tool", "tool": "click_ui_element", "args": {"node_id": "n1"}},
                    "usage": {},
                }

        planner = Planner(FakeLLM(), reg)
        desktop_state = {
            "window": {"title": "Calculator", "wm_class": "org.gnome.Calculator"},
            "is_stub": False,
            "nodes": [{"node_id": "n1", "role": "push button", "name": "7"}],
        }
        res = run(planner.gui_step("Press 7 in Calculator", observations=[], desktop_state=desktop_state))
        self.assertTrue(res["success"])
        self.assertEqual(res["decision"]["tool"], "click_ui_element")
        self.assertEqual(captured_calls[0]["model_override"], "fast-4b")

        sys_msg = captured_calls[0]["messages"][0]["content"]
        user_msg = captured_calls[0]["messages"][-1]["content"]
        for core_name in CORE_TOOL_NAMES:
            self.assertNotIn(f"**{core_name}**", sys_msg)
        self.assertIn("**click_ui_element**", sys_msg)
        self.assertIn("Calculator", user_msg)


class TestResumableGuiLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aegis_skydive_p2_")
        self.orig_db = models.DB_PATH
        self.orig_kb_db = kb_module.DB_PATH
        models.DB_PATH = os.path.join(self.tmp, "agent.db")
        kb_module.DB_PATH = os.path.join(self.tmp, "kb.db")
        run(models.init_db())
        run(kb_module.init_kb_db())

    def tearDown(self):
        models.DB_PATH = self.orig_db
        kb_module.DB_PATH = self.orig_kb_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ws_gui_loop_suspends_and_resumes_across_multiple_approvals(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            executed = []

            class FakeGetUITree(Tool):
                name = "get_ui_tree"
                domain = "desktop"
                risk_tier = RISK_READ_ONLY
                async def execute(self, args):
                    executed.append(("get_ui_tree", args))
                    return ToolResult(success=True, data={
                        "window": {"title": "Text Editor", "wm_class": "TextEditor"},
                        "nodes": [{"node_id": "n1", "role": "push button", "name": "New"}],
                        "count": 1,
                        "is_stub": False,
                    }, message="1 node")

            class FakeClickUI(Tool):
                name = "click_ui_element"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    executed.append(("click_ui_element", args))
                    return ToolResult(success=True, data={"x": 200, "y": 150}, message="Clicked New")

            class FakeSetText(Tool):
                name = "set_ui_text"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    executed.append(("set_ui_text", args))
                    return ToolResult(success=True, data={"typed_chars": len(args.get("text", ""))}, message="Typed text")

            with TestClient(app_main.app) as client:
                orig_tools = {n: global_registry.get(n) for n in ("get_ui_tree", "click_ui_element", "set_ui_text")}
                orig_gui_step = deps.planner.gui_step
                global_registry.register(FakeGetUITree())
                global_registry.register(FakeClickUI())
                global_registry.register(FakeSetText())

                decisions = iter([
                    # Step 0: read-only inspect -> auto-runs!
                    {"action": "tool", "tool": "get_ui_tree", "args": {}, "thought": "Inspect UI"},
                    # Step 1: write_reversible click -> suspends for approval!
                    {"action": "tool", "tool": "click_ui_element", "args": {"node_id": "n1"}, "thought": "Click New"},
                    # Step 2 (after 1st approve): write_reversible set_ui_text -> suspends for 2nd approval!
                    {"action": "tool", "tool": "set_ui_text", "args": {"node_id": "n2", "text": "Hello"}, "thought": "Type Hello"},
                    # Step 3 (after 2nd approve): finishes cleanly!
                    {"action": "final", "answer": "Opened a new document and typed Hello."},
                ])
                seen_obs_counts = []

                async def fake_gui_step(user_input, observations, desktop_state=None, context=None, history=None):
                    seen_obs_counts.append(len(observations))
                    return {"success": True, "decision": next(decisions), "usage": {}}

                deps.planner.gui_step = fake_gui_step
                try:
                    tok = get_api_token()
                    tid = "gui-resumable-1"
                    with client.websocket_connect(f"/ws?client=main&token={tok}") as ws:
                        ws.receive_json()  # initial_sync
                        ws.send_json({
                            "type": "chat",
                            "task_id": tid,
                            "message": "Open new doc and type Hello",
                            "mode": "gui",
                            "permission_mode": "ask_each",
                        })

                        # Expect step_complete(get_ui_tree) -> plan(click_ui_element) -> permission_required
                        seen_1 = []
                        for _ in range(10):
                            m = ws.receive_json()
                            seen_1.append(m.get("type"))
                            if m.get("type") == "permission_required":
                                self.assertEqual(m["plan"]["steps"][0]["tool"], "click_ui_element")
                                break
                        self.assertIn("step_complete", seen_1)
                        self.assertIn("permission_required", seen_1)

                        # Approve 1 -> click_ui_element executes -> resumes loop -> suspends on set_ui_text!
                        ws.send_json({"type": "approve", "task_id": tid})
                        seen_2 = []
                        for _ in range(12):
                            m = ws.receive_json()
                            seen_2.append(m.get("type"))
                            if m.get("type") == "permission_required":
                                self.assertEqual(m["plan"]["steps"][0]["tool"], "set_ui_text")
                                break
                        self.assertIn("task_executing", seen_2)
                        self.assertIn("permission_required", seen_2)

                        # Approve 2 -> set_ui_text executes -> resumes loop -> final execution_complete!
                        ws.send_json({"type": "approve", "task_id": tid})
                        seen_3 = []
                        final_report = None
                        for _ in range(12):
                            m = ws.receive_json()
                            seen_3.append(m.get("type"))
                            if m.get("type") == "execution_complete":
                                final_report = m.get("report")
                                break
                        self.assertIn("execution_complete", seen_3)
                        self.assertIn("overlay_clear", seen_3)
                        self.assertEqual(final_report["synthesis"]["summary"], "Opened a new document and typed Hello.")

                    # Verify all 3 explicit tools executed in order AND fresh desktop_state was captured before each turn
                    explicit_tools = [e[0] for e in executed if e[1] != {"max_nodes": 45}]
                    self.assertEqual(explicit_tools, ["get_ui_tree", "click_ui_element", "set_ui_text"])
                    self.assertGreaterEqual(len([e for e in executed if e[1] == {"max_nodes": 45}]), 4)
                    self.assertEqual(seen_obs_counts, [0, 1, 2, 3])

                    # Verify SQLite task status is 'completed'
                    async def _db_status():
                        db = await models.get_db()
                        try:
                            cur = await db.execute("SELECT status FROM tasks WHERE id=?", (tid,))
                            return (await cur.fetchone())["status"]
                        finally:
                            await db.close()
                    self.assertEqual(run(_db_status()), "completed")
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

    def test_http_chat_and_approve_gui_loop_and_frontend_mode_sync_markup(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            class FakeClickUI2(Tool):
                name = "click_ui_element"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                async def execute(self, args):
                    return ToolResult(success=True, data={"x": 10, "y": 20}, message="Clicked")

            with TestClient(app_main.app) as client:
                orig_click = global_registry.get("click_ui_element")
                orig_gui_step = deps.planner.gui_step
                global_registry.register(FakeClickUI2())

                calls = [0]

                async def fake_gui_step(*args, **kwargs):
                    calls[0] += 1
                    if calls[0] == 1:
                        return {"success": True, "decision": {"action": "tool", "tool": "click_ui_element", "args": {"name": "OK"}}}
                    return {"success": True, "decision": {"action": "final", "answer": "Clicked OK."}}

                deps.planner.gui_step = fake_gui_step
                try:
                    tok = get_api_token()
                    hdrs = {"Authorization": f"Bearer {tok}"}
                    r1 = client.post("/api/chat", headers=hdrs, json={
                        "task_id": "http-gui-1",
                        "message": "Click OK",
                        "mode": "gui",
                        "permission_mode": "ask_each",
                    })
                    self.assertEqual(r1.status_code, 200)
                    self.assertEqual(r1.json()["status"], "awaiting_approval")

                    r2 = client.post("/api/approve", headers=hdrs, json={"task_id": "http-gui-1"})
                    self.assertEqual(r2.status_code, 200)
                    self.assertEqual(r2.json()["status"], "completed")
                    self.assertEqual(r2.json()["reply"], "Clicked OK.")

                    # Check frontend assets expose gui mode & syncSharedState wiring
                    html = client.get("/").text
                    self.assertIn('value="gui"', html)
                    cmp_html = client.get("/companion.html").text
                    self.assertIn("drawerExecMode", cmp_html)
                    self.assertIn("drawerPermMode", cmp_html)
                    cmp_js = client.get("/companion.js").text
                    self.assertIn("executionMode", cmp_js)
                    self.assertIn("permissionMode", cmp_js)
                    app_js = client.get("/app.js").text
                    self.assertIn("syncSharedState", app_js)
                finally:
                    deps.planner.gui_step = orig_gui_step
                    if orig_click:
                        global_registry.register(orig_click)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_allow_session_runs_gui_loop_end_to_end_and_abort_stops_cleanly(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token

        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            from api.deps import deps
            from tools.base import registry as global_registry

            class AbortingClickTool(Tool):
                name = "click_ui_element"
                domain = "desktop"
                risk_tier = RISK_WRITE_REVERSIBLE
                def __init__(self, should_abort=False):
                    self.should_abort = should_abort
                    self.calls = 0
                async def execute(self, args):
                    self.calls += 1
                    if self.should_abort:
                        return ToolResult(
                            success=False,
                            data={"aborted": True, "reason": "user_mouse", "user_takeover": True},
                            message="User moved mouse",
                        )
                    return ToolResult(success=True, data={"x": 50, "y": 50}, message="Clicked")

            with TestClient(app_main.app) as client:
                orig_click = global_registry.get("click_ui_element")
                orig_gui_step = deps.planner.gui_step
                try:
                    # 1. allow_session auto-runs write_reversible GUI steps without pausing
                    t_ok = AbortingClickTool(should_abort=False)
                    global_registry.register(t_ok)
                    step_num = [0]

                    async def fake_step_ok(*args, **kwargs):
                        step_num[0] += 1
                        if step_num[0] <= 2:
                            return {"success": True, "decision": {"action": "tool", "tool": "click_ui_element", "args": {"name": f"Btn{step_num[0]}"}}}
                        return {"success": True, "decision": {"action": "final", "answer": "All clicked."}}

                    deps.planner.gui_step = fake_step_ok
                    tok = get_api_token()
                    with client.websocket_connect(f"/ws?client=main&token={tok}") as ws:
                        ws.receive_json()
                        ws.send_json({
                            "type": "chat",
                            "task_id": "gui-allow-session-1",
                            "message": "Click two buttons",
                            "mode": "gui",
                            "permission_mode": "allow_session",
                        })
                        seen = []
                        for _ in range(12):
                            m = ws.receive_json()
                            seen.append(m.get("type"))
                            if m.get("type") == "chat_complete":
                                break
                        self.assertIn("task_executing", seen)
                        self.assertIn("overlay_status", seen)
                        self.assertIn("chat_complete", seen)
                        self.assertNotIn("permission_required", seen)
                        self.assertEqual(t_ok.calls, 2)

                    # 2. Physical abort during allow_session stops loop immediately & emits user_takeover + cancelled
                    t_abort = AbortingClickTool(should_abort=True)
                    global_registry.register(t_abort)

                    async def fake_step_abort(*args, **kwargs):
                        return {"success": True, "decision": {"action": "tool", "tool": "click_ui_element", "args": {"name": "Btn"}}}

                    deps.planner.gui_step = fake_step_abort
                    with client.websocket_connect(f"/ws?client=main&token={tok}") as ws2:
                        ws2.receive_json()
                        ws2.send_json({
                            "type": "chat",
                            "task_id": "gui-abort-1",
                            "message": "Click button",
                            "mode": "gui",
                            "permission_mode": "allow_session",
                        })
                        seen2 = []
                        for _ in range(10):
                            m = ws2.receive_json()
                            seen2.append(m.get("type"))
                            if "user_takeover" in seen2 and "cancelled" in seen2 and "overlay_clear" in seen2:
                                break
                        self.assertIn("user_takeover", seen2)
                        self.assertIn("cancelled", seen2)
                        self.assertIn("overlay_clear", seen2)
                        self.assertEqual(t_abort.calls, 1)
                finally:
                    deps.planner.gui_step = orig_gui_step
                    if orig_click:
                        global_registry.register(orig_click)
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip

    def test_worker_timeout_prevents_deadlock_and_missing_window_hints_no_fallback(self):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
            tf.write(
                "import time, sys\n"
                "from desktop.atspi_bridge import encode_frame, read_frame\n"
                "while True:\n"
                "    req = read_frame(sys.stdin.buffer)\n"
                "    if req is None or req.get('op') == 'shutdown':\n"
                "        break\n"
                "    if req.get('op') == 'hang':\n"
                "        time.sleep(5)\n"
                "    sys.stdout.buffer.write(encode_frame({'id': req['id'], 'ok': True}))\n"
                "    sys.stdout.buffer.flush()\n"
            )
            worker_path = tf.name
        orig_pp = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        bridge = AtspiBridge(python_exe=sys.executable, worker_script=worker_path, request_timeout=0.2)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                bridge._request_sync("hang")
            self.assertIn("Timed out", str(ctx.exception))
            # Subsequent request recovers cleanly with a fresh worker (no lock deadlock)
            res = bridge._request_sync("ping")
            self.assertTrue(res["ok"])
        finally:
            bridge.close()
            if orig_pp is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = orig_pp
            os.unlink(worker_path)

        # Explicit missing window_title must NOT fall back to active window hints
        from tools.gui_tools import _active_window_hints
        fake_drv = FakeX11ForGui()
        fake_drv.find_window = lambda window_id="", title="": None
        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv):
            self.assertEqual(_active_window_hints("DoesNotExist"), {})
            self.assertEqual(_active_window_hints(""), fake_drv.active_window)

    def test_set_ui_text_boundsless_atspi_failure_and_no_cache_headers(self):
        fake_drv = FakeX11ForGui()
        fake_bridge = AsyncMock()
        fake_bridge.resolve_element = AsyncMock(return_value={
            "ok": True,
            "element": {"node_id": "n9", "role": "text", "name": "NoBounds"},
        })
        # Case 1: neither editable nor focused -> must fail loudly
        fake_bridge.set_text = AsyncMock(return_value={"ok": True, "focused": False, "atspi_edited": False})
        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools.hub.emit_overlay_status", new_callable=AsyncMock):
            res_fail = run(SetUITextTool().execute({"node_id": "n9", "text": "abc"}))
            self.assertFalse(res_fail.success)
            self.assertIn("EditableText", res_fail.message)

        # Case 2: focused=True, atspi_edited=False -> falls back to XTest type_text
        fake_bridge.set_text = AsyncMock(return_value={"ok": True, "focused": True, "atspi_edited": False})
        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools.hub.emit_overlay_status", new_callable=AsyncMock):
            res_xtest = run(SetUITextTool().execute({"node_id": "n9", "text": "abc", "press_enter": True}))
            self.assertTrue(res_xtest.success)
            self.assertEqual(res_xtest.data["method"], "atspi_focus_xtest")
            self.assertEqual(fake_drv.typed[-1], ("abc", True))

        # Verify no-store Cache-Control header on local frontend routes
        from fastapi.testclient import TestClient
        orig_skip = os.environ.get("AEGIS_SKIP_STARTUP_INDEX")
        os.environ["AEGIS_SKIP_STARTUP_INDEX"] = "1"
        try:
            import main as app_main
            with TestClient(app_main.app) as client:
                for path in ("/", "/app.js", "/alpine-components.js", "/companion.js"):
                    resp = client.get(path)
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn("no-store", resp.headers.get("cache-control", ""))
        finally:
            if orig_skip is None:
                os.environ.pop("AEGIS_SKIP_STARTUP_INDEX", None)
            else:
                os.environ["AEGIS_SKIP_STARTUP_INDEX"] = orig_skip


if __name__ == "__main__":
    unittest.main()
