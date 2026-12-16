import asyncio
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("AEGIS_SKIP_STARTUP_INDEX", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.planner import Planner
from agent.run_controller import AgentRunController
from desktop.app_profiles import (
    get_launch_flags_for_app,
    match_app_profile,
)
from desktop.element_cache import WindowElementCache, get_element_cache
from tools.desktop_tools import LaunchAppTool, PressHotkeyTool
from tools.gui_tools import ClickUIElementTool, GetUITreeTool, SetUITextTool, VisionLocateTool


class TestAppProfiles(unittest.TestCase):
    def test_browser_profiles_and_shortcuts(self):
        chrome = match_app_profile(wm_class="google-chrome", title="New Tab - Google Chrome")
        self.assertIsNotNone(chrome)
        self.assertEqual(chrome.category, "browser")
        self.assertEqual(chrome.strategy, "keyboard_and_vision")
        self.assertEqual(chrome.shortcuts["address_bar"], "Ctrl+L")
        self.assertEqual(chrome.shortcuts["new_tab"], "Ctrl+T")
        self.assertEqual(chrome.shortcuts["close_tab"], "Ctrl+W")
        self.assertEqual(chrome.shortcuts["find"], "Ctrl+F")
        self.assertEqual(chrome.shortcuts["back"], "Alt+Left")

        ff = match_app_profile(wm_class="firefox-nightly", title="Mozilla Firefox")
        self.assertIsNotNone(ff)
        self.assertEqual(ff.category, "browser")
        self.assertEqual(ff.shortcuts["address_bar"], "Ctrl+L")

    def test_files_and_terminal_handoff_hints(self):
        files = match_app_profile(wm_class="org.gnome.Nautilus", title="Downloads")
        self.assertIsNotNone(files)
        self.assertEqual(files.category, "files")
        self.assertEqual(files.shortcuts["location_bar"], "Ctrl+L")
        self.assertIn("filesystem", files.handoff_hint.lower())

        kitty = match_app_profile(wm_class="kitty", title="kitty")
        self.assertIsNotNone(kitty)
        self.assertEqual(kitty.category, "terminal")
        self.assertEqual(kitty.strategy, "handoff_preferred")
        self.assertEqual(kitty.shortcuts["new_tab"], "Ctrl+Shift+T")

    def test_productivity_editors_media_comms(self):
        lo = match_app_profile(wm_class="libreoffice-writer", title="Untitled 1 - LibreOffice Writer")
        self.assertIsNotNone(lo)
        self.assertEqual(lo.shortcuts["save"], "Ctrl+S")
        self.assertEqual(lo.shortcuts["print"], "Ctrl+P")

        ed = match_app_profile(wm_class="org.gnome.TextEditor", title="notes.txt")
        self.assertIsNotNone(ed)
        self.assertEqual(ed.category, "editor")

        evince = match_app_profile(wm_class="evince", title="manual.pdf")
        self.assertIsNotNone(evince)
        self.assertEqual(evince.category, "document_viewer")

        calc = match_app_profile(wm_class="org.gnome.Calculator", title="Calculator")
        self.assertIsNotNone(calc)
        self.assertEqual(calc.strategy, "atspi_primary")

        settings = match_app_profile(wm_class="gnome-control-center", title="Settings")
        self.assertIsNotNone(settings)
        self.assertEqual(settings.strategy, "atspi_primary")

        spotify = match_app_profile(wm_class="spotify", title="Spotify")
        self.assertIsNotNone(spotify)
        self.assertEqual(spotify.strategy, "mpris_first")
        self.assertTrue(spotify.prefer_mpris)

        discord = match_app_profile(wm_class="discord", title="Discord")
        self.assertIsNotNone(discord)
        self.assertEqual(discord.category, "comms")

    def test_launch_accessibility_flags(self):
        flags_on = get_launch_flags_for_app(desktop_id="google-chrome", enable_accessibility=True)
        self.assertIn("--force-renderer-accessibility", flags_on)

        flags_off = get_launch_flags_for_app(desktop_id="google-chrome", enable_accessibility=False)
        self.assertEqual(flags_off, [])

        fake_apps = [
            {
                "id": "google-chrome",
                "name": "Google Chrome",
                "argv": ["/usr/bin/google-chrome-stable"],
            }
        ]
        argv, matched = LaunchAppTool._resolve_launch_argv(
            "google-chrome",
            extra_args=["https://example.com", "--force-renderer-accessibility"],
            apps=fake_apps,
            enable_accessibility=True,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(argv.count("--force-renderer-accessibility"), 1)
        self.assertIn("https://example.com", argv)

    def test_short_window_title_does_not_falsely_match_profile(self):
        self.assertIsNone(match_app_profile(wm_class="my-custom-app", title="box"))
        self.assertIsNone(match_app_profile(wm_class="my-custom-app", title="ed"))
        self.assertIsNone(match_app_profile(wm_class="my-custom-app", title="fox"))

    def test_launch_app_string_false_enable_accessibility(self):
        fake_proc = MagicMock()
        fake_proc.pid = 4321
        with patch.object(
            LaunchAppTool,
            "_resolve_launch_argv",
            return_value=(["/usr/bin/google-chrome-stable"], {"id": "google-chrome", "name": "Google Chrome"}),
        ) as mock_resolve, \
             patch("tools.desktop_tools.subprocess.Popen", return_value=fake_proc):
            res = asyncio.run(LaunchAppTool().execute({"app": "google-chrome", "enable_accessibility": "false"}))
        self.assertTrue(res.success)
        self.assertFalse(res.data["enable_accessibility"])
        self.assertFalse(mock_resolve.call_args.args[3])

    def test_planner_injects_compact_app_profile_and_caps_nodes(self):
        nodes = [
            {"node_id": f"n{i}", "role": "push button", "name": f"Btn {i}"}
            for i in range(60)
        ]
        state = {
            "window": {"wm_class": "spotify", "title": "Spotify", "pid": 100},
            "is_stub": True,
            "vision_available": True,
            "nodes": nodes,
        }
        compact_str = Planner._compact_desktop_state_for_prompt(state)
        compact = json.loads(compact_str)
        self.assertEqual(len(compact["nodes"]), 40)
        self.assertIn("app_profile", compact)
        self.assertEqual(compact["app_profile"]["strategy"], "mpris_first")
        self.assertTrue(compact["app_profile"]["prefer_mpris"])


class TestElementCache(unittest.TestCase):
    def setUp(self):
        get_element_cache().invalidate_all()

    def test_cache_hit_and_invalidation_on_window_changes(self):
        cache = WindowElementCache(ttl_sec=5.0)
        w1 = {
            "wm_class": "org.gnome.Calculator",
            "title": "Calculator",
            "pid": 4242,
            "geometry": {"x": 100, "y": 100, "width": 360, "height": 520},
        }
        tree_data = {"window": w1, "nodes": [{"node_id": "n1", "name": "7"}], "is_stub": False}
        cache.put_tree(w1, tree_data, max_nodes=60, include_labels=False)

        hit = cache.get_tree(w1, max_nodes=60, include_labels=False)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["nodes"][0]["name"], "7")

        # Title change -> miss
        w_title = {**w1, "title": "Calculator - Scientific"}
        self.assertIsNone(cache.get_tree(w_title, max_nodes=60, include_labels=False))

        # Geometry change -> miss
        w_geom = {**w1, "geometry": {"x": 120, "y": 100, "width": 360, "height": 520}}
        self.assertIsNone(cache.get_tree(w_geom, max_nodes=60, include_labels=False))

        # PID change -> miss
        w_pid = {**w1, "pid": 9999}
        self.assertIsNone(cache.get_tree(w_pid, max_nodes=60, include_labels=False))

    def test_cache_ttl_expiry(self):
        cache = WindowElementCache(ttl_sec=0.1)
        w1 = {"wm_class": "gedit", "title": "doc.txt", "pid": 10, "geometry": {"x": 0, "y": 0, "width": 500, "height": 400}}
        cache.put_element(w1, {"node_id": "n1", "name": "Save"}, query="save")
        self.assertIsNotNone(cache.get_element(w1, query="save"))
        time.sleep(0.12)
        self.assertIsNone(cache.get_element(w1, query="save"))

    def test_get_ui_tree_and_vision_locate_use_cache_and_click_invalidates(self):
        win_hints = {
            "wm_class": "org.gnome.Calculator",
            "title": "Calculator",
            "pid": 555,
            "geometry": {"x": 10, "y": 20, "width": 300, "height": 400},
        }
        fake_bridge = MagicMock()
        fake_bridge.get_ui_tree = AsyncMock(return_value={
            "ok": True,
            "app_name": "gnome-calculator",
            "window_title": "Calculator",
            "pid": 555,
            "nodes": [{"node_id": "n1", "role": "push button", "name": "7", "bounds": {"x": 20, "y": 30, "w": 40, "h": 40}}],
            "is_stub": False,
        })
        fake_bridge.do_action = AsyncMock(return_value={"ok": True, "invoked": True, "action_name": "click"})

        async def _run():
            with patch("tools.gui_tools._active_window_hints", return_value=win_hints), \
                 patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge):
                tool = GetUITreeTool()
                r1 = await tool.execute({"max_nodes": 40, "max_depth": 10})
                self.assertTrue(r1.success)
                self.assertFalse(r1.data.get("cached", False))

                r2 = await tool.execute({"max_nodes": 40, "max_depth": 10})
                self.assertTrue(r2.success)
                self.assertTrue(r2.data.get("cached", False))
                self.assertEqual(fake_bridge.get_ui_tree.await_count, 1)
                self.assertEqual(fake_bridge.get_ui_tree.call_args.kwargs.get("max_depth"), 10)

                # Mutating click invalidates window cache
                click_tool = ClickUIElementTool()
                fake_bridge.find_ui_elements = AsyncMock(return_value={
                    "ok": True,
                    "matches": [{"node_id": "n1", "role": "push button", "name": "7"}],
                })
                rc = await click_tool.execute({"name": "7", "method": "atspi"})
                self.assertTrue(rc.success)

                r3 = await tool.execute({"max_nodes": 40, "max_depth": 10})
                self.assertTrue(r3.success)
                self.assertFalse(r3.data.get("cached", False))
                self.assertEqual(fake_bridge.get_ui_tree.await_count, 2)

        asyncio.run(_run())

    def test_vision_locate_caches_per_window(self):
        win_hints = {
            "wm_class": "google-chrome",
            "title": "Example",
            "pid": 777,
            "geometry": {"x": 0, "y": 0, "width": 1280, "height": 800},
        }
        fake_locator = MagicMock()
        fake_locator.locate = AsyncMock(return_value={
            "ok": True,
            "found": True,
            "target": "Sign In",
            "label": "Sign In",
            "screen_x": 640,
            "screen_y": 300,
            "bounds": {"x": 600, "y": 280, "w": 80, "h": 40},
            "window": win_hints,
        })
        fake_llm = MagicMock()

        async def _run():
            with patch("tools.gui_tools._active_window_hints", return_value=win_hints), \
                 patch("tools.gui_tools.get_vision_locator", return_value=fake_locator):
                vtool = VisionLocateTool()
                vtool.llm_client = fake_llm
                r1 = await vtool.execute({"target": "Sign In"})
                self.assertTrue(r1.success)
                self.assertFalse(r1.data.get("cached", False))

                r2 = await vtool.execute({"target": "Sign In"})
                self.assertTrue(r2.success)
                self.assertTrue(r2.data.get("cached", False))
                self.assertEqual(fake_locator.locate.await_count, 1)

                # PressHotkeyTool invalidates cache
                fake_drv = MagicMock()
                fake_drv.press_hotkey.return_value = ["ctrl", "l"]
                with patch("tools.desktop_tools.get_x11_driver", return_value=fake_drv):
                    hk = PressHotkeyTool()
                    await hk.execute({"keys": "ctrl+l"})

                r3 = await vtool.execute({"target": "Sign In"})
                self.assertTrue(r3.success)
                self.assertFalse(r3.data.get("cached", False))
                self.assertEqual(fake_locator.locate.await_count, 2)

        asyncio.run(_run())

    def test_get_ui_tree_cache_respects_max_depth(self):
        win_hints = {
            "wm_class": "org.gnome.Calculator",
            "title": "Calculator",
            "pid": 888,
            "geometry": {"x": 10, "y": 20, "width": 300, "height": 400},
        }
        fake_bridge = MagicMock()
        fake_bridge.get_ui_tree = AsyncMock(return_value={
            "ok": True,
            "app_name": "gnome-calculator",
            "window_title": "Calculator",
            "pid": 888,
            "nodes": [{"node_id": "n1", "role": "push button", "name": "7"}],
            "is_stub": False,
        })

        async def _run():
            with patch("tools.gui_tools._active_window_hints", return_value=win_hints), \
                 patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge):
                tool = GetUITreeTool()
                r1 = await tool.execute({"max_nodes": 40, "max_depth": 3})
                self.assertTrue(r1.success)
                self.assertFalse(r1.data.get("cached", False))

                r2 = await tool.execute({"max_nodes": 40, "max_depth": 15})
                self.assertTrue(r2.success)
                self.assertFalse(r2.data.get("cached", False))
                self.assertEqual(fake_bridge.get_ui_tree.await_count, 2)
                self.assertEqual(fake_bridge.get_ui_tree.call_args.kwargs.get("max_depth"), 15)

        asyncio.run(_run())

    def test_set_ui_text_invalidates_cache_on_user_abort(self):
        from desktop.x11_input import UserAbortError

        win_hints = {
            "wm_class": "org.gnome.TextEditor",
            "title": "notes.txt",
            "pid": 999,
            "geometry": {"x": 0, "y": 0, "width": 800, "height": 600},
        }
        get_element_cache().put_tree(win_hints, {"window": win_hints, "nodes": [{"node_id": "n1"}]}, max_nodes=60)
        self.assertIsNotNone(get_element_cache().get_tree(win_hints, max_nodes=60))

        fake_bridge = MagicMock()
        fake_bridge.resolve_element = AsyncMock(return_value={
            "ok": True,
            "element": {"node_id": "n1", "role": "text", "name": "Editor", "bounds": {"x": 50, "y": 50, "w": 200, "h": 100}},
        })
        fake_drv = MagicMock()
        fake_drv.click.return_value = (150, 100)
        fake_drv.press_hotkey.return_value = ["ctrl", "a"]
        fake_drv.type_text.side_effect = UserAbortError("user_mouse_move")

        async def _run():
            with patch("tools.gui_tools._active_window_hints", return_value=win_hints), \
                 patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
                 patch("tools.gui_tools.get_x11_driver", return_value=fake_drv):
                res = await SetUITextTool().execute({"node_id": "n1", "text": "hello"})
                self.assertFalse(res.success)
                self.assertIsNone(get_element_cache().get_tree(win_hints, max_nodes=60))

        asyncio.run(_run())


class TestMidRunRedirection(unittest.TestCase):
    def test_run_controller_redirect_unpauses_and_queues(self):
        async def _run():
            ctrl = AgentRunController()
            h = ctrl.start_run("task-r1", is_gui=True)
            await ctrl.pause("task-r1")
            self.assertEqual(h.state, "paused")
            self.assertTrue(h.input_pause.is_set())

            res = await ctrl.redirect("open Documents instead", task_id="task-r1")
            self.assertIs(res, h)
            self.assertEqual(h.state, "running")
            self.assertFalse(h.input_pause.is_set())
            self.assertTrue(h.resumed_event.is_set())
            self.assertEqual(h.pop_redirect(), "open Documents instead")
            self.assertIsNone(h.pop_redirect())

            # Empty / missing returns None
            self.assertIsNone(await ctrl.redirect("   ", task_id="task-r1"))
            self.assertIsNone(await ctrl.redirect("hello", task_id="does-not-exist"))

        asyncio.run(_run())

    def test_gui_loop_discards_stale_decision_on_mid_step_redirect(self):
        from api import chat_routes

        goals_seen = []
        call_count = 0

        async def fake_gui_step(goal, obs_list, desktop_state=None, context=None, history=None):
            nonlocal call_count
            call_count += 1
            goals_seen.append(goal)
            if call_count == 1:
                # Simulate user speaking a redirect while LLM is deciding step 0
                await chat_routes.run_controller.redirect("wait, open Documents instead", task_id="redir-loop-1")
                return {
                    "success": True,
                    "decision": {"action": "tool", "tool": "press_hotkey", "args": {"keys": "ctrl+l"}, "thought": "old"},
                }
            return {
                "success": True,
                "decision": {"action": "final", "answer": "Opened Documents instead.", "thought": "done"},
            }

        async def _run():
            handle = chat_routes.run_controller.start_run("redir-loop-1", is_gui=True)
            fake_planner = MagicMock()
            fake_planner.gui_step = AsyncMock(side_effect=fake_gui_step)
            try:
                with patch.object(chat_routes, "_capture_gui_desktop_state", AsyncMock(return_value={"window": {"title": "Files"}})), \
                     patch.object(chat_routes, "_upsert_gui_task", AsyncMock()), \
                     patch.object(chat_routes, "_record_conversation_turn", AsyncMock()), \
                     patch.object(chat_routes.hub, "broadcast", AsyncMock()), \
                     patch.object(chat_routes.hub, "emit_overlay_status", AsyncMock()), \
                     patch.object(chat_routes.hub, "emit_overlay_clear", AsyncMock()), \
                     patch.object(chat_routes.deps, "planner", fake_planner):
                    res = await chat_routes._run_gui_loop(
                        task_id="redir-loop-1",
                        user_input="open Downloads",
                        conversation_id="conv-redir-1",
                        perm_mode="allow_safe",
                        run_handle=handle,
                    )
                self.assertEqual(res["status"], "completed")
                self.assertEqual(res["answer"], "Opened Documents instead.")
                self.assertEqual(len(goals_seen), 2)
                self.assertEqual(goals_seen[0], "open Downloads")
                self.assertIn("wait, open Documents instead", goals_seen[1])
            finally:
                chat_routes.run_controller.finish_run("redir-loop-1")

        asyncio.run(_run())

    def test_websocket_redirect_message(self):
        from fastapi.testclient import TestClient
        from auth import get_api_token
        from main import app
        from api import chat_routes

        with TestClient(app) as client:
            tok = get_api_token()
            h = chat_routes.run_controller.start_run("ws-redir-1", is_gui=True)
            try:
                with client.websocket_connect(f"/ws?client=companion&token={tok}") as ws:
                    initial = ws.receive_json()
                    self.assertEqual(initial["type"], "initial_sync")

                    ws.send_json({
                        "type": "redirect",
                        "task_id": "ws-redir-1",
                        "message": "open the other folder instead",
                        "conversation_id": "c-ws-1",
                        "origin": "companion",
                    })
                    msg = ws.receive_json()
                    # Broadcast could be redirected or overlay_status first
                    seen_types = [msg["type"]]
                    while msg["type"] != "redirected":
                        msg = ws.receive_json()
                        seen_types.append(msg["type"])
                    self.assertIn("redirected", seen_types)
                    self.assertEqual(msg["task_id"], "ws-redir-1")
                    self.assertEqual(msg["message"], "open the other folder instead")
                    self.assertEqual(h.pop_redirect(), "open the other folder instead")
            finally:
                chat_routes.run_controller.finish_run("ws-redir-1")

    def test_frontend_redirect_wiring_present(self):
        root = Path(__file__).resolve().parent.parent.parent
        comp_js = (root / "frontend" / "companion.js").read_text(encoding="utf-8")
        alp_js = (root / "frontend" / "alpine-components.js").read_text(encoding="utf-8")
        self.assertIn('type: "redirect"', comp_js)
        self.assertIn('t === "redirected"', comp_js)
        self.assertIn('type: "redirect"', alp_js)
        self.assertIn('msg.type === "redirected"', alp_js)

    def test_gui_loop_sequential_redirects_preserve_chain(self):
        from api import chat_routes

        goals_seen = []
        call_count = 0

        async def fake_gui_step(goal, obs_list, desktop_state=None, context=None, history=None):
            nonlocal call_count
            call_count += 1
            goals_seen.append(goal)
            if call_count == 1:
                await chat_routes.run_controller.redirect("open Documents instead", task_id="redir-seq-1")
                return {"success": True, "decision": {"action": "tool", "tool": "press_hotkey", "args": {"keys": "ctrl+l"}}}
            if call_count == 2:
                await chat_routes.run_controller.redirect("and sort by date", task_id="redir-seq-1")
                return {"success": True, "decision": {"action": "tool", "tool": "press_hotkey", "args": {"keys": "ctrl+f"}}}
            return {"success": True, "decision": {"action": "final", "answer": "Done."}}

        async def _run():
            handle = chat_routes.run_controller.start_run("redir-seq-1", is_gui=True)
            fake_planner = MagicMock()
            fake_planner.gui_step = AsyncMock(side_effect=fake_gui_step)
            try:
                with patch.object(chat_routes, "_capture_gui_desktop_state", AsyncMock(return_value={"window": {"title": "Files"}})), \
                     patch.object(chat_routes, "_upsert_gui_task", AsyncMock()), \
                     patch.object(chat_routes, "_record_conversation_turn", AsyncMock()), \
                     patch.object(chat_routes.hub, "broadcast", AsyncMock()), \
                     patch.object(chat_routes.hub, "emit_overlay_status", AsyncMock()), \
                     patch.object(chat_routes.hub, "emit_overlay_clear", AsyncMock()), \
                     patch.object(chat_routes.deps, "planner", fake_planner):
                    res = await chat_routes._run_gui_loop(
                        task_id="redir-seq-1",
                        user_input="open Downloads",
                        conversation_id="conv-seq-1",
                        perm_mode="allow_safe",
                        run_handle=handle,
                    )
                self.assertEqual(res["status"], "completed")
                self.assertEqual(len(goals_seen), 3)
                self.assertIn("open Documents instead", goals_seen[2])
                self.assertIn("and sort by date", goals_seen[2])
            finally:
                chat_routes.run_controller.finish_run("redir-seq-1")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
