"""
LLM integration layer.
Supports any OpenAI-compatible API: LM Studio, Ollama, vLLM, text-generation-webui, etc.
User configures base_url and model name — that's it.
"""
import asyncio
import httpx
import json
import os
import time
import yaml
from typing import Optional, Dict, List


class LLMClient:
    """Client for local LLM inference via OpenAI-compatible API."""

    def __init__(self, config_path: str = None):
        self.base_url = "http://127.0.0.1:1234/v1"
        self.model = ""
        self.fast_model: Optional[str] = None
        self.vision_model: Optional[str] = None
        self.temperature = 0.3
        self.max_tokens = 4096
        self.provider = "lmstudio"
        self.api_key: Optional[str] = os.environ.get("AEGIS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or None
        self._config_path = config_path
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None
        self._json_object_unsupported: bool = False
        self._resolved_model: Optional[str] = None
        self._resolved_model_ts: float = 0.0
        self._resolved_vision_capable: bool = False
        self._model_cache_ttl: float = 5.0
        self._last_used_model: Optional[str] = None

        if config_path:
            self.load_config(config_path)

    @staticmethod
    def _is_auto_model(model: Optional[str]) -> bool:
        """Return True when model selection should auto-detect the active loaded model."""
        return not model or str(model).strip().lower() in ("", "auto")

    @staticmethod
    def _is_embedding_model_id(model_id: str) -> bool:
        """Heuristic to avoid picking embedding models for chat/vision completions."""
        return "embed" in (model_id or "").lower()

    def _server_root(self) -> str:
        """Return the base server origin without trailing /v1."""
        base = (self.base_url or "").rstrip("/")
        if base.endswith("/v1"):
            return base[:-3]
        return base

    def _invalidate_model_cache(self):
        self._resolved_model = None
        self._resolved_model_ts = 0.0
        self._resolved_vision_capable = False

    @property
    def supports_vision(self) -> bool:
        """True when an explicit vision_model is configured or the active model reports vision support."""
        return bool(self.vision_model) or bool(self._resolved_vision_capable)

    def _get_client(self) -> httpx.AsyncClient:
        """Return a pooled singleton AsyncClient (recreated if closed or loop changed)."""
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if (
            self._client is None
            or self._client.is_closed
            or (running_loop is not None and self._client_loop is not running_loop)
        ):
            self._client = httpx.AsyncClient(timeout=120.0)
            self._client_loop = running_loop
        return self._client

    async def close(self):
        """Close the pooled HTTP client."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def load_config(self, config_path: str):
        """Load LLM config from YAML."""
        self._config_path = config_path
        with open(config_path, "r") as f:
            config = yaml.safe_load(f) or {}

        llm_config = config.get("llm", {})
        self.provider = llm_config.get("provider", "lmstudio")
        self.base_url = str(llm_config.get("base_url", self.base_url) or self.base_url).rstrip("/")
        raw_model = llm_config.get("model")
        self.model = "" if self._is_auto_model(raw_model) else str(raw_model).strip()
        raw_fast = llm_config.get("fast_model")
        self.fast_model = str(raw_fast).strip() or None if raw_fast else None
        raw_vision = llm_config.get("vision_model")
        self.vision_model = str(raw_vision).strip() or None if raw_vision else None
        self.temperature = llm_config.get("temperature", 0.3)
        self.max_tokens = llm_config.get("max_tokens", 4096)
        cfg_key = llm_config.get("api_key")
        if cfg_key:
            self.api_key = str(cfg_key).strip()
        elif not self.api_key:
            self.api_key = os.environ.get("AEGIS_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or None
        self._json_object_unsupported = False
        self._invalidate_model_cache()

    def _headers(self) -> Dict[str, str]:
        """Build HTTP headers, attaching Bearer auth if an API key is configured."""
        headers: Dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def save_config(self, config_path: Optional[str] = None) -> bool:
        """Persist current LLM config back to config.yaml."""
        target = config_path or self._config_path
        if not target:
            return False
        try:
            with open(target, "r") as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            data = {}
        llm = data.setdefault("llm", {})
        llm["provider"] = self.provider
        llm["base_url"] = self.base_url
        llm["model"] = self.model
        llm["temperature"] = self.temperature
        llm["max_tokens"] = self.max_tokens
        if self.fast_model:
            llm["fast_model"] = self.fast_model
        else:
            llm.pop("fast_model", None)
        if self.vision_model:
            llm["vision_model"] = self.vision_model
        else:
            llm.pop("vision_model", None)
        with open(target, "w") as f:
            yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)
        return True

    def update_config(self, **kwargs):
        """Update LLM settings at runtime."""
        for key in ["base_url", "model", "fast_model", "vision_model", "temperature", "max_tokens", "provider"]:
            if key in kwargs:
                val = kwargs[key]
                if key == "base_url" and isinstance(val, str):
                    val = val.strip().rstrip("/")
                elif key == "model":
                    val = "" if self._is_auto_model(val) else str(val).strip()
                elif key in ("fast_model", "vision_model") and isinstance(val, str) and not val.strip():
                    val = None
                setattr(self, key, val)
                if key in ("base_url", "model", "provider"):
                    self._json_object_unsupported = False
                    self._invalidate_model_cache()

    async def _probe_models(self, timeout: float = 5.0) -> Dict:
        """
        Query the LLM server for available and currently loaded chat/VLM models.
        For LM Studio, prefers /api/v0/models (then /api/v1/models) so we only pick
        actively loaded non-embedding models instead of unloaded files on disk.
        """
        client = self._get_client()
        headers = self._headers()
        root = self._server_root()

        if self.provider == "lmstudio" and root:
            # 1) LM Studio v0 REST API exposes explicit `state: "loaded"` and `type`
            try:
                r0 = await client.get(f"{root}/api/v0/models", headers=headers, timeout=timeout)
                if r0.status_code == 200:
                    data = r0.json().get("data")
                    if isinstance(data, list):
                        available = [m.get("id") for m in data if isinstance(m, dict) and m.get("id")]
                        loaded = [
                            m.get("id")
                            for m in data
                            if isinstance(m, dict)
                            and m.get("id")
                            and m.get("state") == "loaded"
                            and m.get("type") != "embeddings"
                        ]
                        vision_models = [
                            m.get("id")
                            for m in data
                            if isinstance(m, dict)
                            and m.get("id")
                            and (
                                m.get("type") == "vlm"
                                or (isinstance(m.get("capabilities"), list) and "vision" in m.get("capabilities"))
                            )
                        ]
                        return {
                            "available_models": available,
                            "loaded_models": loaded,
                            "vision_models": vision_models,
                            "authoritative": True,
                        }
            except httpx.ConnectError:
                raise
            except Exception:
                pass

            # 2) LM Studio v1 REST API exposes `loaded_instances`, `type`, and `capabilities.vision`
            try:
                r1 = await client.get(f"{root}/api/v1/models", headers=headers, timeout=timeout)
                if r1.status_code == 200:
                    models_v1 = r1.json().get("models")
                    if isinstance(models_v1, list):
                        available = [m.get("key") for m in models_v1 if isinstance(m, dict) and m.get("key")]
                        loaded = [
                            m.get("key")
                            for m in models_v1
                            if isinstance(m, dict)
                            and m.get("key")
                            and m.get("type") != "embedding"
                            and bool(m.get("loaded_instances"))
                        ]
                        vision_models = [
                            m.get("key")
                            for m in models_v1
                            if isinstance(m, dict)
                            and m.get("key")
                            and (
                                m.get("type") == "vlm"
                                or (isinstance(m.get("capabilities"), dict) and bool(m["capabilities"].get("vision")))
                            )
                        ]
                        return {
                            "available_models": available,
                            "loaded_models": loaded,
                            "vision_models": vision_models,
                            "authoritative": True,
                        }
            except httpx.ConnectError:
                raise
            except Exception:
                pass

        # 3) Standard OpenAI-compatible /v1/models fallback (no load-state info)
        r = await client.get(f"{self.base_url.rstrip('/')}/models", headers=headers, timeout=timeout)
        r.raise_for_status()
        data = r.json().get("data", [])
        available = [m.get("id", "unknown") for m in data if isinstance(m, dict)]
        non_embed = [
            m for m in available
            if m and m != "unknown" and not self._is_embedding_model_id(m)
        ]
        return {
            "available_models": available,
            "loaded_models": non_embed[:1],
            "vision_models": [],
            "authoritative": False,
        }

    async def resolve_active_model(self, force_refresh: bool = False) -> Optional[str]:
        """Return configured model, or auto-detect the currently loaded chat/VLM model."""
        if not self._is_auto_model(self.model):
            return self.model
        now = time.monotonic()
        if not force_refresh and self._resolved_model and (now - self._resolved_model_ts) < self._model_cache_ttl:
            return self._resolved_model
        try:
            probe = await self._probe_models(timeout=5.0)
            loaded = probe.get("loaded_models") or []
            if loaded:
                self._resolved_model = loaded[0]
                self._resolved_model_ts = now
                self._resolved_vision_capable = loaded[0] in set(probe.get("vision_models") or [])
                return self._resolved_model
        except Exception:
            pass
        self._invalidate_model_cache()
        return None

    async def chat(
        self,
        messages: List[Dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[Dict] = None,
        model_override: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ) -> Dict:
        """
        Send a chat completion request.
        """
        auto_mode = not model_override and self._is_auto_model(self.model)
        effective_model = model_override or await self.resolve_active_model()
        if not effective_model:
            return {
                "content": "",
                "error": f"No loaded model detected at {self.base_url}. Load a model in LM Studio or specify one in Settings.",
                "usage": {},
                "raw": {},
            }
        self._last_used_model = effective_model

        effective_reasoning = reasoning_effort
        if effective_reasoning is None and self.provider == "lmstudio":
            effective_reasoning = "none"

        payload = {
            "model": effective_model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
        }

        if response_format:
            payload["response_format"] = response_format
        if effective_reasoning is not None:
            payload["reasoning_effort"] = effective_reasoning

        url = f"{self.base_url.rstrip('/')}/chat/completions"

        client = self._get_client()
        headers = self._headers()
        retryable_statuses = {429, 502, 503, 504}
        max_retries = 2
        refreshed_auto_model = False
        for attempt in range(max_retries + 1):
            try:
                response = await client.post(url, json=payload, headers=headers)
                if response.status_code in retryable_statuses and attempt < max_retries:
                    await asyncio.sleep(0.5 * (2 ** attempt))
                    continue
                if (
                    response.status_code == 400
                    and "reasoning_effort" in payload
                    and "reasoning_effort" in (response.text or "").lower()
                ):
                    payload.pop("reasoning_effort", None)
                    response = await client.post(url, json=payload, headers=headers)
                if (
                    auto_mode
                    and not refreshed_auto_model
                    and response.status_code in (400, 404)
                ):
                    refreshed_auto_model = True
                    self._invalidate_model_cache()
                    next_model = await self.resolve_active_model(force_refresh=True)
                    if not next_model and response.status_code == 404:
                        return {
                            "content": "",
                            "error": f"No loaded model detected at {self.base_url}. Load a model in LM Studio or specify one in Settings.",
                            "usage": {},
                            "raw": {},
                        }
                    if next_model and next_model != payload["model"]:
                        payload["model"] = next_model
                        effective_model = next_model
                        self._last_used_model = effective_model
                        response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()

                return {
                    "content": data["choices"][0]["message"]["content"],
                    "usage": data.get("usage", {}),
                    "model": effective_model,
                    "raw": data,
                }
            except httpx.ConnectError:
                return {
                    "content": "",
                    "error": f"Cannot connect to LLM at {self.base_url}. Is your LLM server running?",
                    "usage": {},
                    "raw": {},
                }
            except httpx.HTTPStatusError as e:
                return {
                    "content": "",
                    "error": f"LLM returned HTTP {e.response.status_code}: {e.response.text}",
                    "usage": {},
                    "raw": {},
                }
            except Exception as e:
                return {
                    "content": "",
                    "error": f"LLM error: {str(e)}",
                    "usage": {},
                    "raw": {},
                }

    async def _consume_sse_stream(
        self,
        response,
        messages: List[Dict],
        temperature: Optional[float],
        max_tokens: Optional[int],
        response_format: Optional[Dict],
        effective_model: str,
        effective_reasoning: Optional[str],
    ):
        """Parse SSE deltas from an open streaming response, falling back to non-streaming chat if empty."""
        full_content: List[str] = []
        usage: Dict = {}
        async for line in response.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                delta = choices[0].get("delta", {}) if choices else {}
                piece = delta.get("content") or ""
                if piece:
                    full_content.append(piece)
                    yield {"type": "token", "content": piece}
            except json.JSONDecodeError:
                continue
        joined = "".join(full_content)
        if not joined.strip():
            fb = await self.chat(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                model_override=effective_model,
                reasoning_effort=effective_reasoning,
            )
            fb_content = fb.get("content") or ""
            if fb_content:
                yield {"type": "token", "content": fb_content}
                yield {"type": "done", "content": fb_content, "usage": fb.get("usage") or usage}
                return
        yield {"type": "done", "content": joined, "usage": usage}

    async def stream_chat(
        self,
        messages: List[Dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[Dict] = None,
        model_override: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ):
        """
        Stream chat completion tokens from an OpenAI-compatible endpoint.
        Yields dicts: {"type": "token", "content": str} or {"type": "error", "error": str} or {"type": "done", "content": str}.
        """
        auto_mode = not model_override and self._is_auto_model(self.model)
        effective_model = model_override or await self.resolve_active_model()
        if not effective_model:
            yield {
                "type": "error",
                "error": f"No loaded model detected at {self.base_url}. Load a model in LM Studio or specify one in Settings.",
            }
            return
        self._last_used_model = effective_model

        effective_reasoning = reasoning_effort
        if effective_reasoning is None and self.provider == "lmstudio":
            effective_reasoning = "none"

        payload = {
            "model": effective_model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
            "stream": True,
        }
        if response_format:
            payload["response_format"] = response_format
        if effective_reasoning is not None:
            payload["reasoning_effort"] = effective_reasoning

        url = f"{self.base_url.rstrip('/')}/chat/completions"

        client = self._get_client()
        try:
            async with client.stream("POST", url, json=payload, headers=self._headers()) as response:
                if auto_mode and response.status_code in (400, 404):
                    self._invalidate_model_cache()
                    next_model = await self.resolve_active_model(force_refresh=True)
                    if not next_model and response.status_code == 404:
                        yield {
                            "type": "error",
                            "error": f"No loaded model detected at {self.base_url}. Load a model in LM Studio or specify one in Settings.",
                        }
                        return
                    if next_model and next_model != effective_model:
                        payload["model"] = next_model
                        effective_model = next_model
                        self._last_used_model = effective_model
                        async with client.stream("POST", url, json=payload, headers=self._headers()) as retry_resp:
                            retry_resp.raise_for_status()
                            async for ev in self._consume_sse_stream(
                                retry_resp,
                                messages,
                                temperature,
                                max_tokens,
                                response_format,
                                effective_model,
                                effective_reasoning,
                            ):
                                yield ev
                        return
                response.raise_for_status()
                async for ev in self._consume_sse_stream(
                    response,
                    messages,
                    temperature,
                    max_tokens,
                    response_format,
                    effective_model,
                    effective_reasoning,
                ):
                    yield ev
        except httpx.ConnectError:
            yield {
                "type": "error",
                "error": f"Cannot connect to LLM at {self.base_url}. Is your LLM server running?",
            }
        except httpx.HTTPStatusError as e:
            yield {
                "type": "error",
                "error": f"LLM returned HTTP {e.response.status_code}: {e.response.text}",
            }
        except Exception as e:
            yield {"type": "error", "error": f"LLM error: {str(e)}"}

    async def stream_lines(
        self,
        messages: List[Dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        model_override: Optional[str] = None,
    ):
        """
        Stream complete lines from `stream_chat` as soon as each newline arrives.
        Yields dicts: {"type": "line", "content": str}, {"type": "error", "error": str}, or {"type": "done", "content": str}.
        """
        buf = ""
        full_lines: List[str] = []
        async for ev in self.stream_chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            model_override=model_override,
        ):
            etype = ev.get("type")
            if etype == "error":
                yield ev
                return
            if etype == "token":
                buf += ev.get("content") or ""
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    clean = line.strip()
                    if clean:
                        full_lines.append(clean)
                        yield {"type": "line", "content": clean}
            elif etype == "done":
                tail = buf.strip()
                if tail:
                    full_lines.append(tail)
                    yield {"type": "line", "content": tail}
                yield {"type": "done", "content": "\n".join(full_lines)}

    async def generate_json(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        model_override: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Dict:
        """
        Request a JSON response from the LLM.
        Falls back to parsing JSON from text if the model doesn't support response_format.
        """
        temp = temperature if temperature is not None else 0.1
        chat_kwargs: Dict = {
            "messages": messages,
            "temperature": temp,
            "model_override": model_override,
        }
        if max_tokens is not None:
            chat_kwargs["max_tokens"] = max_tokens
        if reasoning_effort is not None:
            chat_kwargs["reasoning_effort"] = reasoning_effort

        # LM Studio rejects response_format={"type": "json_object"} with HTTP 400; skip wasted round-trip.
        if self.provider == "lmstudio":
            self._json_object_unsupported = True

        # Try with response_format first unless this endpoint already rejected json_object
        if not self._json_object_unsupported:
            result = await self.chat(
                response_format={"type": "json_object"},
                **chat_kwargs,
            )
            err_txt = str(result.get("error") or "")
            if err_txt and "400" in err_txt and "response_format" in err_txt:
                self._json_object_unsupported = True
            if result.get("error"):
                # Fallback: try without response_format
                result = await self.chat(**chat_kwargs)
        else:
            result = await self.chat(**chat_kwargs)

        if result.get("error") and "reasoning_effort" in chat_kwargs and "400" in str(result.get("error") or ""):
            fallback_kwargs = dict(chat_kwargs)
            fallback_kwargs.pop("reasoning_effort", None)
            result = await self.chat(**fallback_kwargs)

        content = result.get("content", "")
        if not content or not content.strip():
            raw_msg = (result.get("raw") or {}).get("choices", [{}])[0].get("message", {})
            content = raw_msg.get("reasoning_content", "") or ""
        if content:
            parsed, parse_err = self._repair_and_parse_json(content)
            if parsed is not None:
                result["parsed"] = parsed
            else:
                result["parsed"] = None
                result["parse_error"] = parse_err or "Could not parse JSON from LLM response"

        return result

    def _repair_and_parse_json(self, content: str):
        """Clean and repair common LLM JSON output flaws (markdown fences, trailing commas, unescaped control chars)."""
        import re

        # 0. Strip <think>...</think> reasoning blocks if present
        clean_input = re.sub(r"<think>[\s\S]*?</think>", "", content, flags=re.IGNORECASE).strip()

        # 1. Strip markdown fences
        clean = re.sub(r"```(?:json)?\s*", "", clean_input, flags=re.IGNORECASE).strip()
        clean = re.sub(r"```\s*$", "", clean).strip()

        # 2. Try direct JSON load, or raw_decode from the first '{' / '['
        try:
            return json.loads(clean), None
        except json.JSONDecodeError:
            decoder = json.JSONDecoder()
            first_idx = next((i for i, ch in enumerate(clean) if ch in "{["), None)
            if first_idx is not None:
                try:
                    obj, _ = decoder.raw_decode(clean, first_idx)
                    return obj, None
                except json.JSONDecodeError:
                    pass

        # 3. Extract JSON object or array structure via regex
        json_match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", clean)
        if json_match:
            candidate = json_match.group()
            try:
                return json.loads(candidate), None
            except json.JSONDecodeError:
                # 4. Attempt common repairs: remove trailing commas and sanitize raw control chars
                # Preserve valid JSON escape sequences (\b, \f, \n, \r, \t, \uXXXX) while
                # escaping raw unescaped tabs/newlines and stripping illegal control bytes (0x00-0x1F).
                repaired = re.sub(r",\s*([\}\]])", r"\1", candidate)
                repaired = repaired.replace("\r\n", "\\n").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
                repaired = re.sub(r"[\x00-\x1f]", "", repaired)
                try:
                    return json.loads(repaired), None
                except json.JSONDecodeError:
                    # Fallback: try keeping literal newlines outside strings (in case JSON had multiline formatting + bad control chars)
                    repaired2 = re.sub(r",\s*([\}\]])", r"\1", candidate)
                    repaired2 = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", repaired2)
                    try:
                        return json.loads(repaired2), None
                    except json.JSONDecodeError as err:
                        # 5. Last resort: scan subsequent '{' positions (e.g., stray brace in leading prose)
                        for i, ch in enumerate(clean):
                            if ch == "{" and i != first_idx:
                                try:
                                    obj, _ = decoder.raw_decode(clean, i)
                                    if isinstance(obj, dict):
                                        return obj, None
                                except json.JSONDecodeError:
                                    continue
                        return None, f"JSON decode error after repair: {str(err)}"

        return None, "No valid JSON structure found in LLM response"

    async def health_check(self) -> Dict:
        """Check if the LLM server is reachable and report the active loaded model."""
        try:
            probe = await self._probe_models(timeout=10.0)
            models = probe.get("available_models") or []
            loaded_models = probe.get("loaded_models") or []
            vision_models = set(probe.get("vision_models") or [])
            authoritative = bool(probe.get("authoritative"))

            auto_mode = self._is_auto_model(self.model)
            active_model = (loaded_models[0] if loaded_models else "") if auto_mode else self.model
            if auto_mode:
                if loaded_models:
                    self._resolved_model = loaded_models[0]
                    self._resolved_model_ts = time.monotonic()
                    self._resolved_vision_capable = active_model in vision_models
                else:
                    self._invalidate_model_cache()
            else:
                self._resolved_vision_capable = active_model in vision_models

            result = {
                "status": "connected",
                "provider": self.provider,
                "base_url": self.base_url,
                "model": active_model,
                "auto_detect": auto_mode,
                "vision_supported": self.supports_vision,
                "loaded_models": loaded_models,
                "available_models": models,
            }
            if auto_mode and not active_model:
                result["warning"] = "Server reachable, but no chat model is currently loaded."
            elif not auto_mode and authoritative and active_model not in loaded_models:
                result["warning"] = f"Configured model '{active_model}' is not currently loaded."
            elif not auto_mode and not authoritative and models and active_model not in models:
                result["warning"] = f"Configured model '{active_model}' was not reported by the server."
            return result
        except httpx.ConnectError:
            return {
                "status": "disconnected",
                "error": f"Cannot connect to {self.base_url}",
                "provider": self.provider,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "provider": self.provider,
            }

    def get_config(self) -> Dict:
        """Return current LLM configuration."""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "auto_detect": self._is_auto_model(self.model),
            "fast_model": self.fast_model,
            "vision_model": self.vision_model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
