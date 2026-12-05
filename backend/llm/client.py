"""
LLM integration layer.
Supports any OpenAI-compatible API: LM Studio, Ollama, vLLM, text-generation-webui, etc.
User configures base_url and model name — that's it.
"""
import httpx
import json
import yaml
import os
from typing import Optional, Dict, List


class LLMClient:
    """Client for local LLM inference via OpenAI-compatible API."""

    def __init__(self, config_path: str = None):
        self.base_url = "http://localhost:1234/v1"
        self.model = "gemma-3-4b-it"
        self.fast_model: Optional[str] = None
        self.vision_model: Optional[str] = None
        self.temperature = 0.3
        self.max_tokens = 4096
        self.provider = "lmstudio"
        self._config_path = config_path
        self._client: Optional[httpx.AsyncClient] = None

        if config_path:
            self.load_config(config_path)

    def _get_client(self) -> httpx.AsyncClient:
        """Return a pooled singleton AsyncClient (recreated if closed or loop changed)."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=120.0)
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
        self.base_url = llm_config.get("base_url", self.base_url)
        self.model = llm_config.get("model", self.model)
        self.fast_model = llm_config.get("fast_model")
        self.vision_model = llm_config.get("vision_model")
        self.temperature = llm_config.get("temperature", 0.3)
        self.max_tokens = llm_config.get("max_tokens", 4096)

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
        if self.vision_model:
            llm["vision_model"] = self.vision_model
        with open(target, "w") as f:
            yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)
        return True

    def update_config(self, **kwargs):
        """Update LLM settings at runtime."""
        for key in ["base_url", "model", "fast_model", "vision_model", "temperature", "max_tokens", "provider"]:
            if key in kwargs:
                setattr(self, key, kwargs[key])

    async def chat(
        self,
        messages: List[Dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[Dict] = None,
        model_override: Optional[str] = None,
    ) -> Dict:
        """
        Send a chat completion request.
        """
        payload = {
            "model": model_override or self.model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
        }

        if response_format:
            payload["response_format"] = response_format

        url = f"{self.base_url}/chat/completions"

        client = self._get_client()
        try:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()

            return {
                "content": data["choices"][0]["message"]["content"],
                "usage": data.get("usage", {}),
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

    async def stream_chat(
        self,
        messages: List[Dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format: Optional[Dict] = None,
        model_override: Optional[str] = None,
    ):
        """
        Stream chat completion tokens from an OpenAI-compatible endpoint.
        Yields dicts: {"type": "token", "content": str} or {"type": "error", "error": str} or {"type": "done", "content": str}.
        """
        payload = {
            "model": model_override or self.model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
            "stream": True,
        }
        if response_format:
            payload["response_format"] = response_format

        url = f"{self.base_url}/chat/completions"
        full_content = []

        client = self._get_client()
        try:
            async with client.stream("POST", url, json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        piece = delta.get("content") or ""
                        if piece:
                            full_content.append(piece)
                            yield {"type": "token", "content": piece}
                    except json.JSONDecodeError:
                        continue
            yield {"type": "done", "content": "".join(full_content)}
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

    async def generate_json(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
    ) -> Dict:
        """
        Request a JSON response from the LLM.
        Falls back to parsing JSON from text if the model doesn't support response_format.
        """
        temp = temperature if temperature is not None else 0.1
        # Try with response_format first
        result = await self.chat(
            messages=messages,
            temperature=temp,
            response_format={"type": "json_object"},
        )

        if result.get("error"):
            # Fallback: try without response_format
            result = await self.chat(
                messages=messages,
                temperature=temp,
            )

        content = result.get("content", "")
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

        # 1. Strip markdown fences
        clean = re.sub(r"```(?:json)?\s*", "", content, flags=re.IGNORECASE).strip()
        clean = re.sub(r"```\s*$", "", clean).strip()

        # 2. Try direct JSON load
        try:
            return json.loads(clean), None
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
                        return None, f"JSON decode error after repair: {str(err)}"

        return None, "No valid JSON structure found in LLM response"

    async def health_check(self) -> Dict:
        """Check if the LLM server is reachable and responsive."""
        url = f"{self.base_url}/models"
        client = self._get_client()
        try:
            response = await client.get(url, timeout=10.0)
            response.raise_for_status()
            data = response.json()
            models = [m.get("id", "unknown") for m in data.get("data", [])]
            return {
                "status": "connected",
                "provider": self.provider,
                "base_url": self.base_url,
                "model": self.model,
                "available_models": models,
            }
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
            "fast_model": self.fast_model,
            "vision_model": self.vision_model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
