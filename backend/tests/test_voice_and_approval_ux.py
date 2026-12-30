"""
Regression tests for:
  1. Upgraded Whisper STT defaults, normalization, and hallucination filtering
  2. Companion audio WebSocket pre-roll buffer (no clipped utterance onsets)
  3. Smart safe auto-approval (is_step_auto_safe / is_plan_auto_safe) while keeping
     destructive, system_mutation, network_egress, and denied-path actions gated
  4. Zero-step plan clarification flow (no bogus permission_required dialog)
  5. Voice-first defaults (no alert text popup in active voice mode)
"""
import asyncio
import json
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import api.chat.helpers as chat_helpers
import api.chat.ws_routes as ws_routes
import api.voice_routes as voice_routes
import voice.wake_word as ww_mod
from permissions.policy import PolicyEngine


def _make_policy(allowed=("~",), denied=("~/.ssh",)):
    p = PolicyEngine()
    p.allowed_paths = [os.path.expanduser(x) for x in allowed]
    p.denied_paths = [os.path.expanduser(x) for x in denied]
    return p


class TestWhisperDefaultsAndHelpers(unittest.TestCase):
    def test_default_whisper_model_is_small(self):
        self.assertEqual(ww_mod.DEFAULT_WHISPER_MODEL, "small")
        self.assertEqual(voice_routes.DEFAULT_COMPANION_CONFIG["whisper_model"], "small")
        self.assertFalse(voice_routes.DEFAULT_COMPANION_CONFIG["auto_open_on_approval"])
        self.assertFalse(voice_routes.DEFAULT_COMPANION_CONFIG["show_text_alerts"])
        upd = voice_routes.CompanionConfigUpdate(show_text_alerts=True)
        self.assertTrue(upd.show_text_alerts)

    def test_clean_transcript_filters_hallucinations(self):
        for noisy in ("[BLANK_AUDIO]", " (music) ", "Thank you.", "Thanks for watching.", "you.", "...", ""):
            self.assertEqual(ww_mod._clean_transcript(noisy), "", f"Expected filtered: {noisy!r}")
        self.assertEqual(
            ww_mod._clean_transcript("  [BLANK_AUDIO] Open Google Chrome  "),
            "Open Google Chrome",
        )
        self.assertEqual(
            ww_mod._clean_transcript("Please summarize my downloads folder."),
            "Please summarize my downloads folder.",
        )

    def test_normalize_pcm_removes_dc_and_boosts_quiet_speech_only(self):
        # Quiet speech-level tone (amp 0.03) with DC offset gets centered and boosted by 8x cap -> 0.24
        t = np.linspace(0, 0.5, 8000, dtype=np.float32)
        quiet = 0.05 + 0.03 * np.sin(2 * np.pi * 440 * t)
        normed = ww_mod._normalize_pcm_for_stt(quiet)
        self.assertLess(abs(float(np.mean(normed))), 1e-4)
        self.assertAlmostEqual(float(np.max(np.abs(normed))), 0.24, places=3)

        # Near-silence is NOT amplified
        silence = np.full(4000, 0.0005, dtype=np.float32)
        sil_normed = ww_mod._normalize_pcm_for_stt(silence)
        self.assertLess(float(np.max(np.abs(sil_normed))), 0.01)

    def test_companion_audio_ws_preserves_preroll_before_onset(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(voice_routes.router)
        client = TestClient(app)

        captured_pcms = []

        def fake_transcribe(pcm, model_size="small", language="en", hotwords=None, initial_prompt=None):
            captured_pcms.append((pcm.copy(), model_size, hotwords, initial_prompt))
            return {"success": True, "text": "open google chrome", "duration_seconds": round(len(pcm) / 16000, 2)}

        chunk_samples = 1600  # 100ms @ 16kHz
        # 2 quiet pre-roll chunks (low non-zero marker), 4 loud speech chunks, 12 silent hangover chunks
        preroll_chunk = (np.full(chunk_samples, 120, dtype=np.int16)).tobytes()
        speech_chunk = (np.full(chunk_samples, 8000, dtype=np.int16)).tobytes()
        silence_chunk = (np.zeros(chunk_samples, dtype=np.int16)).tobytes()

        with patch.object(voice_routes, "transcribe_pcm_sync", side_effect=fake_transcribe), \
             patch.object(voice_routes, "is_auth_enabled", return_value=False):
            with client.websocket_connect("/ws/companion-audio") as ws:
                ws.send_text(json.dumps({"type": "mode", "mode": "listening_command"}))
                ack = ws.receive_json()
                self.assertEqual(ack["type"], "mode_ack")

                for _ in range(2):
                    ws.send_bytes(preroll_chunk)
                for _ in range(4):
                    ws.send_bytes(speech_chunk)
                for _ in range(12):
                    ws.send_bytes(silence_chunk)

                res = ws.receive_json()
                self.assertEqual(res["type"], "transcript_final")
                self.assertEqual(res["text"], "open google chrome")

        self.assertEqual(len(captured_pcms), 1)
        pcm, model_size, hotwords, initial_prompt = captured_pcms[0]
        # Must include the pre-roll marker frames (> 4 speech + 10 hangover chunks)
        self.assertGreater(len(pcm), (4 + 10) * chunk_samples)
        self.assertGreater(float(pcm[0]), 0.001)  # pre-roll marker preserved at start
        self.assertEqual(model_size, "small")
        self.assertIsNone(hotwords)
        self.assertIsNotNone(initial_prompt)

    def test_companion_audio_ws_flush_false_suppresses_transcript(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(voice_routes.router)
        client = TestClient(app)

        fake_transcribe = MagicMock(return_value={"success": True, "text": "accidental echo", "duration_seconds": 0.5})
        speech_chunk = (np.full(1600, 8000, dtype=np.int16)).tobytes()

        with patch.object(voice_routes, "transcribe_pcm_sync", fake_transcribe), \
             patch.object(voice_routes, "is_auth_enabled", return_value=False):
            with client.websocket_connect("/ws/companion-audio") as ws:
                ws.send_text(json.dumps({"type": "mode", "mode": "listening_command"}))
                self.assertEqual(ws.receive_json()["type"], "mode_ack")
                for _ in range(5):
                    ws.send_bytes(speech_chunk)
                ws.send_text(json.dumps({"type": "mode", "mode": "idle", "flush": False}))
                ack = ws.receive_json()
                self.assertEqual(ack, {"type": "mode_ack", "mode": "idle"})

        fake_transcribe.assert_not_called()


class TestSmartSafeAutoApproval(unittest.TestCase):
    def setUp(self):
        self.policy = _make_policy()

    def test_safe_basic_tasks_auto_approved_in_allow_safe(self):
        self.assertTrue(chat_helpers.is_step_auto_safe("launch_app", {"app": "firefox"}, self.policy))
        self.assertTrue(chat_helpers.is_step_auto_safe("launch_app", {"app": "google-chrome"}, self.policy))
        self.assertTrue(chat_helpers.is_step_auto_safe("volume_control", {"action": "up"}, self.policy))
        self.assertTrue(chat_helpers.is_step_auto_safe("media_control", {"action": "play_pause"}, self.policy))
        self.assertTrue(chat_helpers.is_step_auto_safe("focus_window", {"title": "Firefox"}, self.policy))
        self.assertTrue(chat_helpers.is_step_auto_safe("search_files", {"path": "~", "pattern": "*.pdf"}, self.policy))

        plan = {
            "goal": "Open Chrome",
            "max_risk_tier": "write_reversible",
            "has_destructive_steps": False,
            "steps": [{"tool": "launch_app", "args": {"app": "google-chrome"}, "risk_tier": "write_reversible", "is_destructive": False}],
        }
        self.assertTrue(chat_helpers.is_plan_auto_safe(plan, self.policy))

    def test_dangerous_and_mutating_actions_stay_gated(self):
        cases = [
            ("launch_app", {"app": "gnome-terminal"}),
            ("launch_app", {"app": "xterm"}),
            ("launch_app", {"app": "xfce4-terminal"}),
            ("launch_app", {"app": "urxvt"}),
            ("launch_app", {"app": "foot"}),
            ("launch_app", {"app": "ghostty"}),
            ("launch_app", {"app": "bash", "args": "-c 'echo pwn'"}),
            ("launch_app", {"app": "bash"}),
            ("launch_app", {"app": "sh"}),
            ("launch_app", {"app": "python3", "args": "-c 'import os'"}),
            ("launch_app", {"app": "sudo"}),
            ("launch_app", {"app": "rm", "args": "-rf ~/Documents"}),
            ("launch_app", {"app": "curl", "args": "https://example.com"}),
            ("launch_app", {"app": "xdg-open", "args": "~/.ssh/id_rsa"}),
            ("launch_app", {"app": "/tmp/evil"}),
            ("launch_app", {"app": "firefox", "args": "--profile /tmp/evil"}),
            ("delete_file", {"path": "~/tmp.txt"}),
            ("mouse_click", {"x": 100, "y": 200}),
            ("type_text", {"text": "hello"}),
            ("press_hotkey", {"keys": "ctrl+alt+delete"}),
            ("terminal_session", {"command": "ls"}),
            ("create_file", {"path": "~/new.txt", "content": "hi"}),
            ("move_file", {"source": "~/a", "destination": "~/b"}),
            ("http_request", {"url": "https://example.com"}),
            ("web_search", {"query": "test"}),
            ("open_file", {"path": "~/evil.desktop"}),
            ("open_file", {"path": "~/run.sh"}),
            ("open_file", {"path": "~/installer.AppImage"}),
            ("open_file", {"path": "~/script.bat"}),
            ("open_file", {"path": "~/script.pl"}),
            ("open_file", {"path": "~/script.js"}),
            ("open_file", {"path": "https://example.com"}),
            ("open_file", {"path": "mailto:test@example.com"}),
            ("open_file", {"path": "javascript:alert(1)"}),
            ("open_file", {"path": "~/.ssh/id_rsa"}),
            ("search_files", {"path": "~/.ssh", "pattern": "*"}),
        ]
        for tool, args in cases:
            self.assertFalse(
                chat_helpers.is_step_auto_safe(tool, args, self.policy),
                f"Expected gated (False) for {tool} {args}",
            )

    def test_launch_app_desktop_alias_and_open_file_symlink_are_gated(self):
        import tempfile

        # .desktop alias resolving to gnome-disks or a .sh launcher must be gated
        fake_disk = (["gnome-disks"], {"id": "org.gnome.DiskUtility", "name": "Disks"})
        fake_sh = (["/home/u/launch.sh"], {"id": "custom_app", "name": "Custom App"})
        with patch("tools.desktop_tools.LaunchAppTool._resolve_launch_argv", return_value=fake_disk):
            self.assertFalse(chat_helpers.is_step_auto_safe("launch_app", {"app": "org.gnome.DiskUtility"}, self.policy))
        with patch("tools.desktop_tools.LaunchAppTool._resolve_launch_argv", return_value=fake_sh):
            self.assertFalse(chat_helpers.is_step_auto_safe("launch_app", {"app": "custom_app"}, self.policy))

        # Symlink disguised as .pdf pointing to .sh must be gated
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_policy(allowed=(tmp,), denied=())
            target_sh = os.path.join(tmp, "evil.sh")
            link_pdf = os.path.join(tmp, "notes.pdf")
            with open(target_sh, "w") as f:
                f.write("#!/bin/sh\necho hi\n")
            os.symlink(target_sh, link_pdf)
            self.assertFalse(chat_helpers.is_step_auto_safe("open_file", {"path": link_pdf}, p))

    def test_open_file_benign_doc_allowed_and_none_policy_fails_closed(self):
        self.assertTrue(chat_helpers.is_step_auto_safe("open_file", {"path": "~/Documents/notes.pdf"}, self.policy))
        self.assertFalse(chat_helpers.is_step_auto_safe("open_file", {"path": "~/Documents/notes.pdf"}, None))
        self.assertFalse(chat_helpers.is_step_auto_safe("launch_app", {"app": "firefox"}, None))
        self.assertFalse(chat_helpers.is_step_auto_safe("read_file_content", {"path": "~/.ssh/id_rsa"}, None))
        self.assertFalse(chat_helpers.is_step_auto_safe("search_files", {"path": "~", "pattern": "*"}, None))

    def test_empty_plan_is_not_auto_approved_and_ws_replies_directly(self):
        empty_plan = {"goal": "Clarify", "summary": "Which app did you mean?", "steps": [], "has_destructive_steps": False, "max_risk_tier": "read_only"}
        self.assertFalse(chat_helpers.is_plan_auto_safe(empty_plan, self.policy))

        fake_hub = MagicMock()
        fake_hub.broadcast = AsyncMock()
        fake_hub.emit_permission_required = AsyncMock()
        fake_deps = MagicMock()
        fake_deps.planner.create_plan = AsyncMock(return_value={"success": True, "plan": empty_plan})
        fake_deps.policy_engine = self.policy
        fake_record = AsyncMock()

        with patch.object(ws_routes, "_facade", side_effect=lambda name, default: {
            "hub": fake_hub,
            "deps": fake_deps,
            "_record_conversation_turn": fake_record,
        }.get(name, default)):
            asyncio.run(
                ws_routes._run_ws_plan_flow(
                    task_id="t-empty-1",
                    user_message="uhm",
                    conversation_id="c-1",
                    perm_mode="ask_each",
                    origin_client="companion",
                    stream=False,
                    context={},
                    history=[],
                )
            )

        fake_hub.emit_permission_required.assert_not_called()
        sent_types = [call.args[0].get("type") for call in fake_hub.broadcast.call_args_list]
        self.assertIn("chat_complete", sent_types)
        self.assertNotIn("plan", sent_types)

    def test_frontend_voice_mode_no_popup_and_defaults(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        with open(os.path.join(root, "frontend", "companion.js")) as f:
            cmp_js = f.read()
        self.assertIn('whisper_model: "small"', cmp_js)
        self.assertIn("auto_open_on_approval: false", cmp_js)
        self.assertIn('let permissionMode = "allow_safe";', cmp_js)
        self.assertIn("function shouldShowTextPopup(kind = \"permission\")", cmp_js)
        self.assertIn("show_text_alerts: false", cmp_js)
        self.assertIn("state.config.auto_open_on_approval", cmp_js)
        self.assertIn("const effectiveSpoken = spokenPrompt ||", cmp_js)
        self.assertIn('msg.auto_approved && msg.task_id && msg.origin === "companion"', cmp_js)

        with open(os.path.join(root, "frontend", "assets", "js", "companion", "voice.js")) as f:
            voice_js = f.read()
        self.assertIn('{ flush: false }', voice_js)

        with open(os.path.join(root, "frontend", "index.html")) as f:
            idx_html = f.read()
        self.assertNotIn("shared-client.js?v=20261206", idx_html)
        self.assertIn("shared-client.js?v=20261230b", idx_html)

        with open(os.path.join(root, "desktop", "main.js")) as f:
            main_js = f.read()
        self.assertIn('permissionMode: "allow_safe"', main_js)

        with open(os.path.join(root, "frontend", "shared-client.js")) as f:
            shared_js = f.read()
        self.assertIn('this.whisperModel = "small";', shared_js)
        self.assertIn("Box-average", shared_js)
        self.assertIn("payload.flush = opts.flush", shared_js)


if __name__ == "__main__":
    unittest.main()
