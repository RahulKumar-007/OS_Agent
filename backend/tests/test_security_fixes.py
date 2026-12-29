"""
Regression tests for security, trust boundary, and bug fixes.
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.executor import Executor
from llm.client import LLMClient
from permissions.policy import PolicyEngine
from scheduler.scheduler import SchedulerService
from tools.base import RISK_SYSTEM_MUTATION, TOOL_RISK_TIERS
from tools.plugin_tools import HTTPRequestTool, PackageManagerTool


class TestPolicyFailClosedAndGuiGuardrail(unittest.TestCase):
    def _make_policy(self, allowed, denied=None):
        p = PolicyEngine()
        p.allowed_paths = list(allowed)
        p.denied_paths = list(denied or [])
        return p

    def test_empty_allowed_paths_fails_closed(self):
        policy = self._make_policy([])
        res = policy.validate("/tmp/somefile.txt", "read_file")
        self.assertFalse(res["allowed"])
        self.assertIn("fail-closed", res["reason"].lower())

    def test_ungrounded_raw_mouse_click_requires_approval(self):
        policy = self._make_policy(["~"])
        res = policy.validate_gui_action(
            "mouse_click",
            {"x": 420, "y": 310},
            active_window={"title": "Browser", "wm_class": "firefox"},
            target_node=None,
        )
        self.assertTrue(res["allowed"])
        self.assertTrue(res["requires_approval"])
        self.assertEqual(res["category"], "ungrounded_click")

    def test_grounded_benign_click_still_auto_safe(self):
        policy = self._make_policy(["~"])
        res = policy.validate_gui_action(
            "click_ui_element",
            {"name": "Search"},
            active_window={"title": "Browser", "wm_class": "firefox"},
            target_node={"role": "push button", "name": "Search"},
        )
        self.assertTrue(res["allowed"])
        self.assertFalse(res["requires_approval"])


class TestArgRedactionAndRiskTiers(unittest.TestCase):
    def test_redact_args_for_log_recursive(self):
        raw = {
            "path": "/tmp/a.txt",
            "password": "super-secret-value",
            "nested": {"api_key": "sk-123", "ok": True},
            "items": [{"token": "tok-xyz", "label": "keep"}],
        }
        redacted = Executor._redact_args_for_log(raw)
        self.assertEqual(redacted["path"], "/tmp/a.txt")
        self.assertEqual(redacted["password"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["api_key"], "[REDACTED]")
        self.assertTrue(redacted["nested"]["ok"])
        self.assertEqual(redacted["items"][0]["token"], "[REDACTED]")
        self.assertEqual(redacted["items"][0]["label"], "keep")

    def test_risk_tiers_aligned_for_input_injection(self):
        self.assertEqual(TOOL_RISK_TIERS["type_text"], RISK_SYSTEM_MUTATION)
        self.assertEqual(TOOL_RISK_TIERS["mouse_click"], RISK_SYSTEM_MUTATION)


class TestPluginToolsHardening(unittest.TestCase):
    def test_http_request_ignores_allow_private_arg(self):
        tool = HTTPRequestTool()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_ALLOW_PRIVATE_HTTP", None)
            res = asyncio.run(
                tool.execute({"url": "http://127.0.0.1:8000/api/health", "allow_private": True})
            )
            self.assertFalse(res.success)
            self.assertIn("SSRF blocked", res.message)

    def test_package_manager_uses_sudo_noninteractive(self):
        cmd_apt, _ = PackageManagerTool._build_cmd("apt", "install", "jq", False, False)
        if cmd_apt is not None:
            self.assertEqual(cmd_apt[:2], ["sudo", "-n"])
        cmd_snap, _ = PackageManagerTool._build_cmd("snap", "install", "jq", False, False)
        if cmd_snap is not None:
            self.assertEqual(cmd_snap[:2], ["sudo", "-n"])


class TestSchedulerHardening(unittest.TestCase):
    def test_shell_job_without_paths_requires_approval(self):
        svc = SchedulerService()
        policy = PolicyEngine()
        policy.allowed_paths = ["~"]
        policy.denied_paths = []
        svc._policy_engine = policy
        with self.assertRaises(PermissionError):
            asyncio.run(svc._execute_action("shell", {"command": "echo hi"}, "test-job"))

    def test_agent_task_does_not_auto_approve(self):
        svc = SchedulerService()
        svc._planner = MagicMock()
        svc._planner.create_plan = AsyncMock(
            return_value={"success": True, "plan": {"goal": "g", "steps": []}}
        )
        svc._executor = MagicMock()
        svc._executor.execute_plan = AsyncMock(
            return_value={"completed_steps": 0, "total_steps": 1, "failed_steps": 0, "status": "awaiting_approval"}
        )

        fake_db = MagicMock()
        fake_db.execute = AsyncMock()
        fake_db.commit = AsyncMock()
        fake_db.close = AsyncMock()

        with patch("database.models.get_db", AsyncMock(return_value=fake_db)):
            with self.assertRaises(PermissionError):
                asyncio.run(svc._execute_action("agent_task", {"message": "do stuff"}, "test-agent"))

        _, kwargs = svc._executor.execute_plan.call_args
        self.assertIs(kwargs.get("approved"), False)


class TestLLMClientHeaders(unittest.TestCase):
    def test_bearer_header_attached_when_api_key_set(self):
        client = LLMClient()
        client.api_key = "test-key-123"
        self.assertEqual(client._headers(), {"Authorization": "Bearer test-key-123"})

    def test_no_auth_header_when_api_key_unset(self):
        client = LLMClient()
        client.api_key = None
        self.assertEqual(client._headers(), {})


class TestRouteSecurityGuards(unittest.TestCase):
    def _make_policy(self, allowed, denied=None):
        p = PolicyEngine()
        p.allowed_paths = list(allowed)
        p.denied_paths = list(denied or [])
        return p

    def test_system_kill_requires_confirmation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from types import SimpleNamespace
        import api.system_routes as sys_routes

        app = FastAPI()
        app.include_router(sys_routes.router)
        client = TestClient(app)

        fake_tool = MagicMock()
        fake_tool.execute = AsyncMock(return_value=SimpleNamespace(success=True, message="killed", data={}))
        policy = self._make_policy(["~"])

        with patch.object(sys_routes.deps, "policy_engine", policy), patch.object(
            sys_routes.registry, "get", return_value=fake_tool
        ):
            r1 = client.post("/api/system/kill?pid=99999")
            self.assertEqual(r1.status_code, 403)
            self.assertIn("confirmed=true", r1.json()["detail"])
            fake_tool.execute.assert_not_awaited()

            r2 = client.post("/api/system/kill?pid=99999&confirmed=true")
            self.assertEqual(r2.status_code, 200)
            fake_tool.execute.assert_awaited_once()

    def test_config_dotfiles_respects_denied_paths(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import api.system_routes as sys_routes

        app = FastAPI()
        app.include_router(sys_routes.router)
        client = TestClient(app)

        home = os.path.expanduser("~")
        policy = self._make_policy([home], denied=[os.path.join(home, ".ssh")])

        with patch.object(sys_routes.deps, "policy_engine", policy):
            resp = client.get("/api/config/dotfiles")
        self.assertEqual(resp.status_code, 200)
        names = [d["name"] for d in resp.json()["dotfiles"]]
        self.assertNotIn(".ssh/config", names)

    def test_fileop_delete_requires_confirmation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from types import SimpleNamespace
        import tempfile
        import api.files_routes as files_routes

        app = FastAPI()
        app.include_router(files_routes.router)
        client = TestClient(app)

        fake_tool = MagicMock()
        fake_tool.execute = AsyncMock(return_value=SimpleNamespace(success=True, message="deleted", data={}))

        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "sample.txt")
            policy = self._make_policy([tmp])
            with patch.object(files_routes.deps, "policy_engine", policy), patch.object(
                files_routes.registry, "get", return_value=fake_tool
            ):
                r1 = client.post("/api/fileop/delete", json={"path": target})
                self.assertEqual(r1.status_code, 403)
                self.assertIn("confirmed=true", r1.json()["detail"])
                fake_tool.execute.assert_not_awaited()

                r2 = client.post("/api/fileop/delete", json={"path": target, "confirmed": True})
                self.assertEqual(r2.status_code, 200)
                fake_tool.execute.assert_awaited_once()

    def test_voice_transcribe_blocks_denied_path(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import tempfile
        import api.voice_routes as voice_routes

        app = FastAPI()
        app.include_router(voice_routes.router)
        client = TestClient(app)

        fake_tool = MagicMock()
        fake_tool.execute = AsyncMock()

        with tempfile.TemporaryDirectory() as tmp:
            policy = self._make_policy([tmp], denied=["/etc"])
            with patch.object(voice_routes.deps, "policy_engine", policy), patch.object(
                voice_routes.registry, "get", return_value=fake_tool
            ):
                r1 = client.post("/api/voice/transcribe", json={"path": "/etc/passwd"})
                self.assertEqual(r1.status_code, 403)
                fake_tool.execute.assert_not_awaited()

                r2 = client.post(
                    "/api/voice/transcribe",
                    json={"path": os.path.join(tmp, "a.wav"), "save_to": "/etc/out.txt"},
                )
                self.assertEqual(r2.status_code, 403)
                fake_tool.execute.assert_not_awaited()

    def test_voice_check_policy_fails_closed_on_empty_paths(self):
        from fastapi import HTTPException
        import api.voice_routes as voice_routes

        policy = self._make_policy(["~"])
        with patch.object(voice_routes.deps, "policy_engine", policy):
            with self.assertRaises(HTTPException) as ctx:
                voice_routes._check_policy("create_file", ["", "   "])
        self.assertEqual(ctx.exception.status_code, 403)

    def test_voice_save_speech_validates_default_output_path(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from types import SimpleNamespace
        import api.voice_routes as voice_routes

        app = FastAPI()
        app.include_router(voice_routes.router)
        client = TestClient(app)

        fake_tool = MagicMock()
        fake_tool.execute = AsyncMock(
            return_value=SimpleNamespace(success=True, message="saved", data={"path": "/ok.wav"})
        )

        home = os.path.expanduser("~")
        music_dir = os.path.join(home, "Music")

        denied_policy = self._make_policy([home], denied=[music_dir])
        with patch.object(voice_routes.deps, "policy_engine", denied_policy), patch.object(
            voice_routes.registry, "get", return_value=fake_tool
        ):
            r_denied = client.post("/api/voice/save-speech", json={"text": "hello"})
            self.assertEqual(r_denied.status_code, 403)
            fake_tool.execute.assert_not_awaited()

        allowed_policy = self._make_policy([home], denied=[])
        with patch.object(voice_routes.deps, "policy_engine", allowed_policy), patch.object(
            voice_routes.registry, "get", return_value=fake_tool
        ):
            r_ok = client.post("/api/voice/save-speech", json={"text": "hello", "output": "   "})
            self.assertEqual(r_ok.status_code, 200)
            fake_tool.execute.assert_awaited_once()
            passed_args = fake_tool.execute.call_args.args[0]
            self.assertTrue(passed_args["output"].startswith(music_dir + os.sep))
            self.assertTrue(passed_args["output"].endswith(".wav"))

    def test_http_chat_rejects_react_mode(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import api.chat.http_routes as http_routes

        app = FastAPI()
        app.include_router(http_routes.router)
        client = TestClient(app)

        with patch.object(http_routes, "_load_user_context", AsyncMock(return_value={})), patch.object(
            http_routes, "_load_conversation_history", AsyncMock(return_value=[])
        ):
            resp = client.post("/api/chat", json={"message": "hi", "mode": "react"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("/ws", resp.json()["detail"])


class TestCapabilityTestScript(unittest.TestCase):
    def test_token_resolution_and_headers(self):
        import importlib.util

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        script_path = os.path.join(repo_root, "capability_test.py")
        spec = importlib.util.spec_from_file_location("capability_test", script_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with patch.dict(os.environ, {"AEGIS_API_TOKEN": "env-tok-xyz"}, clear=False):
            self.assertEqual(mod.resolve_api_token(), "env-tok-xyz")
            self.assertEqual(
                mod.build_headers("env-tok-xyz"),
                {"Authorization": "Bearer env-tok-xyz"},
            )
            self.assertEqual(mod.build_headers(None), {})

    def test_exits_nonzero_on_failure_and_skips_empty_image(self):
        import importlib.util
        import tempfile

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        script_path = os.path.join(repo_root, "capability_test.py")
        spec = importlib.util.spec_from_file_location("capability_test_run", script_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            keep_file = os.path.join(tmp, "keep_me.txt")
            with open(keep_file, "w", encoding="utf-8") as fh:
                fh.write("important user file")
            with patch.dict(os.environ, {"AEGIS_TEST_DIR": tmp, "AEGIS_TEST_IMAGE": ""}, clear=False):
                paths = mod.create_test_env()
                self.assertNotEqual(os.path.abspath(paths["test_dir"]), os.path.abspath(tmp))
                self.assertFalse(os.path.exists(os.path.join(paths["test_dir"], "aegis_image.jpg")))

                try:
                    with patch.object(mod, "make_request", return_value=(False, 401, {"detail": "Unauthorized"})):
                        exit_code = mod.run_tests(paths, {})
                    self.assertEqual(exit_code, 1)

                    # HTTP 200 with {"success": False} must fail and prior RESULTS must not leak.
                    with patch.object(mod, "make_request", return_value=(True, 200, {"success": False})):
                        exit_code_2 = mod.run_tests(paths, {})
                    self.assertEqual(exit_code_2, 1)

                    # Passing run after failing run must exit 0.
                    with patch.object(mod, "make_request", return_value=(True, 200, {"ok": True})):
                        exit_code_3 = mod.run_tests(paths, {})
                    self.assertEqual(exit_code_3, 0)
                finally:
                    mod.cleanup_test_env(paths["test_dir"])

                # Caller's AEGIS_TEST_DIR and unrelated files must remain intact.
                self.assertTrue(os.path.isfile(keep_file))
                self.assertFalse(os.path.exists(paths["test_dir"]))


if __name__ == "__main__":
    unittest.main()
