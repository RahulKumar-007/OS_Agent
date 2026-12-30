"""Tests for dynamic LM Studio loaded-model auto-discovery (no hardcoded model names)."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import yaml

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from llm.client import LLMClient


def run(coro):
    return asyncio.run(coro)


def _mock_response(status_code: int, payload=None, text: str = "", url: str = "http://127.0.0.1:1234"):
    req = httpx.Request("GET", url)
    if payload is not None:
        return httpx.Response(status_code, json=payload, request=req)
    return httpx.Response(status_code, text=text, request=req)


class _FakeAsyncClient:
    def __init__(self, get_handler=None, post_handler=None, stream_handler=None):
        self._get_handler = get_handler
        self._post_handler = post_handler
        self._stream_handler = stream_handler
        self.is_closed = False

    async def get(self, url, **kwargs):
        return await self._get_handler(url, **kwargs)

    async def post(self, url, **kwargs):
        return await self._post_handler(url, **kwargs)

    def stream(self, method, url, **kwargs):
        return self._stream_handler(method, url, **kwargs)

    async def aclose(self):
        self.is_closed = True


class _FakeStreamResp:
    def __init__(self, status_code, lines):
        self.status_code = status_code
        self._lines = lines
        self.request = httpx.Request("POST", "http://127.0.0.1:1234/v1/chat/completions")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=self.request,
                response=httpx.Response(self.status_code, text="model not found", request=self.request),
            )

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class TestAutoModelDiscovery(unittest.TestCase):
    def test_defaults_have_no_hardcoded_model_name(self):
        c = LLMClient()
        self.assertEqual(c.model, "")
        self.assertIsNone(c.fast_model)
        self.assertIsNone(c.vision_model)
        self.assertTrue(c._is_auto_model(""))
        self.assertTrue(c._is_auto_model("auto"))
        self.assertTrue(c._is_auto_model("  AUTO  "))
        self.assertTrue(c._is_auto_model(None))
        self.assertFalse(c._is_auto_model("some-user-model"))

    def test_config_yaml_has_no_hardcoded_or_extra_models(self):
        cfg_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
        with open(cfg_path, "r") as f:
            cfg = yaml.safe_load(f)
        llm = cfg["llm"]
        self.assertEqual(llm.get("model"), "")
        self.assertNotIn("fast_model", llm)
        self.assertNotIn("vision_model", llm)

    def test_lmstudio_v0_picks_only_loaded_non_embedding_model(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1/", model="")
        self.assertEqual(c.base_url, "http://127.0.0.1:1234/v1")

        seen_urls = []

        async def fake_get(url, **kwargs):
            seen_urls.append(url)
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [
                        {"id": "embed-model", "type": "embeddings", "state": "loaded"},
                        {"id": "unloaded-vlm", "type": "vlm", "state": "not-loaded"},
                        {"id": "active-chat-model", "type": "llm", "state": "loaded"},
                    ]
                }, url=url)
            if url.endswith("/v1/models"):
                return _mock_response(200, {
                    "data": [
                        {"id": "embed-model"},
                        {"id": "unloaded-vlm"},
                        {"id": "active-chat-model"},
                    ]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get)
        c._client_loop = None
        with patch.object(c, "_get_client", return_value=c._client):
            resolved = run(c.resolve_active_model())
            self.assertEqual(resolved, "active-chat-model")
            health = run(c.health_check())
            self.assertEqual(health["status"], "connected")
            self.assertEqual(health["model"], "active-chat-model")
            self.assertTrue(health["auto_detect"])
            self.assertEqual(health["loaded_models"], ["active-chat-model"])
            self.assertEqual(len(health["available_models"]), 3)
            self.assertNotIn("warning", health)

    def test_lmstudio_v0_zero_loaded_returns_none_and_warns(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="auto")
        self.assertEqual(c.model, "")

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [
                        {"id": "unloaded-llm", "type": "llm", "state": "not-loaded"},
                        {"id": "embed-only", "type": "embeddings", "state": "loaded"},
                    ]
                }, url=url)
            if url.endswith("/v1/models"):
                return _mock_response(200, {"data": [{"id": "unloaded-llm"}]}, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertIsNone(run(c.resolve_active_model()))
            health = run(c.health_check())
            self.assertEqual(health["status"], "connected")
            self.assertEqual(health["model"], "")
            self.assertEqual(health["loaded_models"], [])
            self.assertIn("warning", health)

            chat_res = run(c.chat([{"role": "user", "content": "hi"}]))
            self.assertIn("No loaded model", chat_res["error"])

            stream_events = run(_collect_stream(c.stream_chat([{"role": "user", "content": "hi"}])))
            self.assertEqual(stream_events[0]["type"], "error")
            self.assertIn("No loaded model", stream_events[0]["error"])

    def test_lmstudio_v1_fallback_uses_loaded_instances(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(404, url=url)
            if url.endswith("/api/v1/models"):
                return _mock_response(200, {
                    "models": [
                        {"key": "embed-v1", "type": "embedding", "loaded_instances": [{"id": "embed-v1"}]},
                        {"key": "idle-model", "type": "llm", "loaded_instances": []},
                        {"key": "live-v1-model", "type": "llm", "loaded_instances": [{"id": "live-v1-model"}]},
                    ]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertEqual(run(c.resolve_active_model()), "live-v1-model")

    def test_openai_compatible_v1_models_fallback_skips_embeddings(self):
        c = LLMClient()
        c.update_config(provider="ollama", base_url="http://127.0.0.1:11434/v1", model="")

        async def fake_get(url, **kwargs):
            if url.endswith("/v1/models"):
                return _mock_response(200, {
                    "data": [
                        {"id": "nomic-embed-text"},
                        {"id": "custom-chat-model"},
                    ]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertEqual(run(c.resolve_active_model()), "custom-chat-model")

    def test_chat_refreshes_stale_cached_model_on_404(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        probe_seq = ["model-old", "model-new"]
        sent_models = []

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                current = probe_seq.pop(0) if probe_seq else "model-new"
                return _mock_response(200, {
                    "data": [{"id": current, "type": "llm", "state": "loaded"}]
                }, url=url)
            return _mock_response(404, url=url)

        async def fake_post(url, json=None, **kwargs):
            sent_models.append(json["model"])
            if json["model"] == "model-old":
                return _mock_response(404, text="model not loaded", url=url)
            return _mock_response(200, {
                "choices": [{"message": {"content": "hello from new model"}}],
                "usage": {"total_tokens": 5},
            }, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get, post_handler=fake_post)
        with patch.object(c, "_get_client", return_value=c._client):
            res = run(c.chat([{"role": "user", "content": "hi"}]))
            self.assertEqual(sent_models, ["model-old", "model-new"])
            self.assertEqual(res["content"], "hello from new model")
            self.assertEqual(res["model"], "model-new")

    def test_stream_chat_empty_fallback_passes_resolved_model(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        fallback_models = []

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [{"id": "stream-active", "type": "llm", "state": "loaded"}]
                }, url=url)
            return _mock_response(404, url=url)

        def fake_stream(method, url, json=None, **kwargs):
            self.assertEqual(json["model"], "stream-active")
            return _FakeStreamResp(200, ["data: [DONE]"])

        async def fake_chat(**kwargs):
            fallback_models.append(kwargs.get("model_override"))
            return {"content": "fallback ok", "usage": {}}

        c._client = _FakeAsyncClient(get_handler=fake_get, stream_handler=fake_stream)
        c.chat = fake_chat
        with patch.object(c, "_get_client", return_value=c._client):
            evs = run(_collect_stream(c.stream_chat([{"role": "user", "content": "hi"}])))
            self.assertEqual(fallback_models, ["stream-active"])
            self.assertEqual(evs[0], {"type": "token", "content": "fallback ok"})
            self.assertEqual(evs[1]["type"], "done")

    def test_frontend_removes_hardcoded_stale_models_and_desktop_checks_auth(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        with open(os.path.join(root, "frontend", "index.html"), "r") as f:
            html = f.read()
        self.assertNotIn("bonsai-27b", html)
        self.assertNotIn("qwen2.5-vl-7b", html)

        with open(os.path.join(root, "desktop", "main.js"), "r") as f:
            main_js = f.read()
        self.assertIn("checkAuthToken", main_js)
        self.assertIn("/api/settings/llm", main_js)
        self.assertIn("401", main_js)

        with open(os.path.join(root, "frontend", "app.js"), "r") as f:
            app_js = f.read()
        self.assertNotIn("http://localhost:1234/v1", app_js)
        self.assertIn("http://127.0.0.1:1234/v1", app_js)
        self.assertIn("clearModelsList", app_js)
        self.assertIn("warning", app_js)

    def test_vision_capability_auto_detected_from_v0_and_v1_models(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        self.assertFalse(c.supports_vision)

        async def fake_v0_vlm(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [
                        {"id": "loaded-vlm", "type": "vlm", "state": "loaded"},
                    ]
                }, url=url)
            raise AssertionError(f"Unexpected redundant call to {url}")

        c._client = _FakeAsyncClient(get_handler=fake_v0_vlm)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertEqual(run(c.resolve_active_model()), "loaded-vlm")
            self.assertTrue(c.supports_vision)
            health = run(c.health_check())
            self.assertTrue(health["vision_supported"])
            self.assertEqual(health["model"], "loaded-vlm")

        c._invalidate_model_cache()
        self.assertFalse(c.supports_vision)

        async def fake_v1_vlm(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(404, url=url)
            if url.endswith("/api/v1/models"):
                return _mock_response(200, {
                    "models": [
                        {
                            "key": "v1-vlm",
                            "type": "llm",
                            "capabilities": {"vision": True},
                            "loaded_instances": [{"id": "v1-vlm"}],
                        }
                    ]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_v1_vlm)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertEqual(run(c.resolve_active_model(force_refresh=True)), "v1-vlm")
            self.assertTrue(c.supports_vision)

        async def fake_v0_text_only(url, **kwargs):
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [{"id": "text-only", "type": "llm", "state": "loaded"}]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_v0_text_only)
        with patch.object(c, "_get_client", return_value=c._client):
            self.assertEqual(run(c.resolve_active_model(force_refresh=True)), "text-only")
            self.assertFalse(c.supports_vision)

    def test_health_check_warns_on_unloaded_explicit_model_and_skips_redundant_v1_call(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="bonsai-27b")
        seen_urls = []

        async def fake_get(url, **kwargs):
            seen_urls.append(url)
            if url.endswith("/api/v0/models"):
                return _mock_response(200, {
                    "data": [{"id": "active-chat", "type": "llm", "state": "loaded"}]
                }, url=url)
            return _mock_response(404, url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get)
        with patch.object(c, "_get_client", return_value=c._client):
            health = run(c.health_check())
            self.assertEqual(seen_urls, ["http://127.0.0.1:1234/api/v0/models"])
            self.assertEqual(health["status"], "connected")
            self.assertEqual(health["model"], "bonsai-27b")
            self.assertIn("not currently loaded", health["warning"])

    def test_connect_error_fails_fast_without_fallback_probes(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        seen_urls = []

        async def fake_get(url, **kwargs):
            seen_urls.append(url)
            raise httpx.ConnectError("Connection refused")

        c._client = _FakeAsyncClient(get_handler=fake_get)
        with patch.object(c, "_get_client", return_value=c._client):
            health = run(c.health_check())
            self.assertEqual(health["status"], "disconnected")
            self.assertEqual(seen_urls, ["http://127.0.0.1:1234/api/v0/models"])

    def test_chat_and_stream_return_no_loaded_model_when_unloaded_mid_request(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        probes = [[{"id": "old-model", "type": "llm", "state": "loaded"}], []]

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                data = probes.pop(0) if probes else []
                return _mock_response(200, {"data": data}, url=url)
            return _mock_response(404, url=url)

        async def fake_post(url, json=None, **kwargs):
            return _mock_response(404, text="model not found", url=url)

        c._client = _FakeAsyncClient(get_handler=fake_get, post_handler=fake_post)
        with patch.object(c, "_get_client", return_value=c._client):
            res = run(c.chat([{"role": "user", "content": "hi"}]))
            self.assertIn("No loaded model", res["error"])

        probes = [[{"id": "old-model", "type": "llm", "state": "loaded"}], []]
        c._invalidate_model_cache()
        c._client = _FakeAsyncClient(
            get_handler=fake_get,
            stream_handler=lambda *a, **kw: _FakeStreamResp(404, []),
        )
        with patch.object(c, "_get_client", return_value=c._client):
            evs = run(_collect_stream(c.stream_chat([{"role": "user", "content": "hi"}])))
            self.assertEqual(evs[0]["type"], "error")
            self.assertIn("No loaded model", evs[0]["error"])

    def test_stream_chat_retries_on_404_with_newly_loaded_model(self):
        c = LLMClient()
        c.update_config(provider="lmstudio", base_url="http://127.0.0.1:1234/v1", model="")
        probe_seq = ["model-old", "model-new"]
        sent_models = []

        async def fake_get(url, **kwargs):
            if url.endswith("/api/v0/models"):
                cur = probe_seq.pop(0) if probe_seq else "model-new"
                return _mock_response(200, {"data": [{"id": cur, "type": "llm", "state": "loaded"}]}, url=url)
            return _mock_response(404, url=url)

        def fake_stream(method, url, json=None, **kwargs):
            sent_models.append(json["model"])
            if json["model"] == "model-old":
                return _FakeStreamResp(404, [])
            return _FakeStreamResp(200, [
                'data: {"choices":[{"delta":{"content":"ok"}}]}',
                "data: [DONE]",
            ])

        c._client = _FakeAsyncClient(get_handler=fake_get, stream_handler=fake_stream)
        with patch.object(c, "_get_client", return_value=c._client):
            evs = run(_collect_stream(c.stream_chat([{"role": "user", "content": "hi"}])))
            self.assertEqual(sent_models, ["model-old", "model-new"])
            self.assertEqual(evs[0], {"type": "token", "content": "ok"})
            self.assertEqual(evs[1]["type"], "done")
            self.assertEqual(evs[1]["content"], "ok")

    def test_gui_tools_and_helpers_use_supports_vision_without_explicit_override(self):
        from api.chat.helpers import _capture_gui_desktop_state
        from tools.gui_tools import ClickUIElementTool

        class AutoVLMClient(LLMClient):
            @property
            def supports_vision(self) -> bool:
                return True

        fake_llm = AutoVLMClient()
        self.assertIsNone(fake_llm.vision_model)

        fake_ui_tool = AsyncMock()
        fake_ui_tool.execute = AsyncMock(return_value=type("R", (), {
            "success": True,
            "data": {"window": {"title": "Browser"}, "nodes": [], "is_stub": True},
        })())

        fake_deps = type("D", (), {"llm_client": fake_llm})()
        with patch("api.chat.helpers._facade", return_value=fake_deps), \
             patch("tools.base.registry.get", return_value=fake_ui_tool):
            state = run(_capture_gui_desktop_state())
            self.assertTrue(state["vision_available"])

        fake_drv = type("X", (), {
            "get_active_window_metadata": lambda self: {"title": "Browser", "bounds": {"x": 0, "y": 0, "w": 800, "h": 600}},
            "click": lambda self, cx, cy, *a, **kw: (cx, cy),
        })()
        fake_bridge = AsyncMock()
        fake_bridge.find_ui_elements = AsyncMock(return_value={"ok": True, "matches": [], "count": 0, "is_stub": True})
        fake_vl = AsyncMock()
        fake_vl.locate = AsyncMock(return_value={"ok": True, "label": "Submit", "bounds": {"x": 10, "y": 10, "w": 50, "h": 24}})

        with patch("tools.gui_tools.get_x11_driver", return_value=fake_drv), \
             patch("tools.gui_tools.get_atspi_bridge", return_value=fake_bridge), \
             patch("tools.gui_tools._get_llm_client", return_value=fake_llm), \
             patch("tools.gui_tools.get_vision_locator", return_value=fake_vl):
            cres = run(ClickUIElementTool().execute({"name": "Submit"}))
            self.assertTrue(cres.success)
            fake_vl.locate.assert_awaited_once()


async def _collect_stream(gen):
    out = []
    async for ev in gen:
        out.append(ev)
    return out


if __name__ == "__main__":
    unittest.main()
