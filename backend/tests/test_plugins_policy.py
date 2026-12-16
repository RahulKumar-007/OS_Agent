"""
Unit tests for policy enforcement across all plugin routes in api/plugins_routes.py.
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.plugins_routes import router as plugins_router
from permissions.policy import PolicyEngine


def _make_app() -> FastAPI:
    app = FastAPI()
    app.include_router(plugins_router)
    return app


def _make_fake_tool():
    tool = MagicMock()
    tool.execute = AsyncMock(
        return_value=SimpleNamespace(success=True, message="ok", data={"ok": True})
    )
    return tool


class TestPluginRoutesPolicy(unittest.TestCase):
    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app)

    def _run_policy_check(self, method: str, url: str, expected_action: str, **req_kwargs):
        fake_tool = _make_fake_tool()
        deny_engine = MagicMock()
        deny_engine.validate_action.return_value = {
            "allowed": False,
            "reason": f"Denied {expected_action}",
        }

        with patch("api.plugins_routes.deps") as mock_deps, patch(
            "api.plugins_routes.registry.get", return_value=fake_tool
        ):
            mock_deps.policy_engine = deny_engine
            resp = self.client.request(method, url, **req_kwargs)

        self.assertEqual(resp.status_code, 403, f"{method} {url} should return 403 when denied")
        self.assertEqual(resp.json()["detail"], f"Denied {expected_action}")
        deny_engine.validate_action.assert_called_once()
        self.assertEqual(deny_engine.validate_action.call_args[0][0], expected_action)
        fake_tool.execute.assert_not_awaited()

        fake_tool.execute.reset_mock()
        allow_engine = MagicMock()
        allow_engine.validate_action.return_value = {
            "allowed": True,
            "reason": "Allowed",
        }

        with patch("api.plugins_routes.deps") as mock_deps, patch(
            "api.plugins_routes.registry.get", return_value=fake_tool
        ):
            mock_deps.policy_engine = allow_engine
            resp = self.client.request(method, url, **req_kwargs)

        self.assertEqual(resp.status_code, 200, f"{method} {url} should return 200 when allowed")
        allow_engine.validate_action.assert_called_once()
        self.assertEqual(allow_engine.validate_action.call_args[0][0], expected_action)
        fake_tool.execute.assert_awaited_once()

    def test_vscode_open_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/vscode/open",
            "vscode_open",
            json={"path": "/tmp/app.py"},
        )

    def test_docker_list_policy(self):
        self._run_policy_check(
            "GET",
            "/api/plugin/docker/list",
            "docker_list",
            params={"list_type": "containers", "all": False},
        )

    def test_docker_action_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/docker/action",
            "docker_action",
            json={"action": "restart", "container": "web-1"},
        )

    def test_docker_logs_policy(self):
        self._run_policy_check(
            "GET",
            "/api/plugin/docker/logs",
            "docker_logs",
            params={"container": "web-1", "tail": 20},
        )

    def test_docker_exec_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/docker/exec",
            "docker_exec",
            json={"container": "web-1", "command": "ls -la"},
        )

    def test_packages_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/packages",
            "package_manager",
            json={"manager": "pip", "action": "install", "package": "requests"},
        )

    def test_http_request_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/http",
            "http_request",
            json={"url": "https://example.com/api", "method": "GET"},
        )

    def test_sqlite_query_policy(self):
        self._run_policy_check(
            "POST",
            "/api/plugin/sqlite/query",
            "sqlite_query",
            json={"database": "/tmp/test.db", "sql": "SELECT 1"},
        )

    def test_sqlite_tables_policy(self):
        self._run_policy_check(
            "GET",
            "/api/plugin/sqlite/tables",
            "sqlite_list_tables",
            params={"database": "/tmp/test.db"},
        )

    def test_real_policy_engine_blocks_denied_paths(self):
        real_engine = PolicyEngine()
        real_engine.denied_paths = ["/etc"]
        fake_tool = _make_fake_tool()

        with patch("api.plugins_routes.deps") as mock_deps, patch(
            "api.plugins_routes.registry.get", return_value=fake_tool
        ):
            mock_deps.policy_engine = real_engine

            # Denied path inside docker_exec command
            resp = self.client.post(
                "/api/plugin/docker/exec",
                json={"container": "web-1", "command": "cat /etc/passwd"},
            )
            self.assertEqual(resp.status_code, 403)
            fake_tool.execute.assert_not_awaited()

            # Permitted docker_exec command
            resp = self.client.post(
                "/api/plugin/docker/exec",
                json={"container": "web-1", "command": "echo ok"},
            )
            self.assertEqual(resp.status_code, 200)
            fake_tool.execute.assert_awaited_once()

            # Denied sqlite database path
            fake_tool.execute.reset_mock()
            resp = self.client.post(
                "/api/plugin/sqlite/query",
                json={"database": "/etc/secret.db", "sql": "SELECT 1"},
            )
            self.assertEqual(resp.status_code, 403)
            fake_tool.execute.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
