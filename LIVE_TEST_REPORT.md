# Live LM Studio Test Report — AEGIS (`OS_Agent`)

**Date:** 2026-12-29  
**LM Studio Endpoint:** `http://127.0.0.1:1234/v1` (reachable)  
**AEGIS Backend (`:8000`):** Not running during probe  
**Configured Models (`backend/config.yaml:1-8`):** `model`, `fast_model`, and `vision_model` are all set to `qwen2.5-vl-3b-instruct`.  
**Available Models in LM Studio:**
- `qwen2.5-vl-3b-instruct`
- `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` (not yet benchmarked)
- `text-embedding-nomic-embed-text-v1.5`

---

## 1. Live Test Matrix & Exact Logs

| # | Test | Result | Exact Observed Output |
| :-: | --- | :---: | --- |
| 1 | `LLMClient.health_check()` (after `load_config("backend/config.yaml")`) | **PASS** | `status: "connected"`, 3 available models returned. |
| 2 | Simple `LLMClient.chat()` (`qwen2.5-vl-3b-instruct`) | **PASS** | `elapsed=0.15s`, `content: "PONG"` (`27` prompt / `3` completion tokens). |
| 3 | Raw `LLMClient.chat(..., response_format={"type": "json_object"})` | **FAIL** | `HTTP 400: {"error":"'response_format.type' must be 'json_schema' or 'text'"}`. `_json_object_unsupported` remained `False`. |
| 4 | `LLMClient.generate_json()` (fallback test) | **PARTIAL / FAIL (output quality)** | Caught the HTTP 400, set `_json_object_unsupported = True`, retried without `response_format` — **but** model returned `"ok = True"` (Python assignment, not valid JSON). |
| 5 | `LLMClient.stream_chat()` (`qwen2.5-vl-3b-instruct`) | **FAIL** | `elapsed=0.07s`, `n_events=1`, `[{'type': 'done', 'content': '', 'usage': {}}]`. |
| 6 | Native tool calling (`tools` + `tool_choice: "auto"`) | **FAIL** | `content: "Sure, I can help with that."`, `"tool_calls": []`. |
| 7 | `/v1/embeddings` (`text-embedding-nomic-embed-text-v1.5`) | **FAIL** | `HTTP 400: Failed to load model "text-embedding-nomic-embed-text-v1.5". Error: Failed to load embedding model.` |

**Prior Automated Suite Baseline:** `pytest backend/tests` → **`311 passed, 1 warning in 19.21s`**, `node --check` on all 17 owned JS files → **`ALL_JS_OK`**.

---

## 2. Issues, Root Causes & Proposed Fixes

### Issue 1 — Streaming returns immediate empty completion (`stream_chat`)
- **Severity:** **Critical**
- **Observed:** `elapsed=0.07s`, `n_events=1`, `[{'type': 'done', 'content': '', 'usage': {}}]`.
- **Root Cause:** LM Studio closes the SSE stream with empty deltas / `finish_reason: "stop"` on `qwen2.5-vl-3b-instruct` (the same root cause behind the `6/32` empty completions in `latest_live_report.md`). `LLMClient.stream_chat()` (`backend/llm/client.py:189-248`) has no retry loop for transient statuses (`429, 502, 503, 504`) and silently emits `done` with `content: ""`.
- **Proposed Fix:**
  1. Detect empty `stream_chat()` output (`content == ""`) and automatically fall back once to non-streaming `chat()` (or retry with adjusted sampling parameters).
  2. Add transient-status retry/backoff matching `chat()` to `stream_chat()`.
  3. Test streaming against `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` or a 7B/8B+ model to isolate whether this is an LM Studio runtime bug or specific to `qwen2.5-vl-3b-instruct`.

### Issue 2 — `response_format={"type": "json_object"}` rejected by LM Studio
- **Severity:** **High**
- **Observed:** Raw `chat(..., response_format={"type": "json_object"})` returns HTTP 400 (`'response_format.type' must be 'json_schema' or 'text'`).
- **Root Cause:** LM Studio's OpenAI-compat API does not accept `type: "json_object"`. Note that `LLMClient.generate_json()` (`backend/llm/client.py:290-342`) **already** detects this 400, sets `self._json_object_unsupported = True`, and retries without `response_format` — the gap is only for direct callers of `chat()` / `stream_chat()`, and when fallback drops `response_format`, the 3B model produces invalid JSON (`"ok = True"`).
- **Proposed Fix:**
  1. Switch `generate_json()` to use `response_format={"type": "json_schema", "json_schema": ...}` when supported by LM Studio, which enforces valid JSON grammar at decoding time even on small 3B/4B models.
  2. Move the `_json_object_unsupported` check into `chat()` (or document that callers must use `generate_json()`).

### Issue 3 — Small 3B model fails native tool calling & structured JSON
- **Severity:** **High**
- **Observed:** `qwen2.5-vl-3b-instruct` ignored `tools` (`tool_calls: []`) and returned `"ok = True"` instead of JSON.
- **Root Cause:** `qwen2.5-vl-3b-instruct` is a compact vision-language model — poor at strict tool schemas and unguided JSON. Yet `backend/config.yaml:4-8` uses it for **all three** tiers (`model`, `fast_model`, `vision_model`).
- **Proposed Fix:**
  1. Differentiate `config.yaml` model tiers: keep a VL model for `vision_model`, and use a stronger tool-calling/instruct model (7B/8B/14B+, or test `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic`) for `model` and `fast_model`.
  2. Add strict JSON schema decoding (Issue 2) and a minimum-capability check in `doctor.py`.

### Issue 4 — Embedding model fails to load in LM Studio
- **Severity:** **Medium**
- **Observed:** `POST /v1/embeddings` returns `HTTP 400: Failed to load embedding model.` for `text-embedding-nomic-embed-text-v1.5`.
- **Root Cause:** Model file is either corrupted, incompatible with the installed LM Studio llama.cpp runtime, or missing/insufficient memory when loaded alongside the active VL model.
- **Proposed Fix:**
  1. Re-download or swap `text-embedding-nomic-embed-text-v1.5` inside LM Studio and verify `POST /v1/embeddings` returns a numeric vector.
  2. Fall back cleanly to FTS5 / lexical search when `/v1/embeddings` returns HTTP 400, surfacing a clear diagnostic warning instead of breaking KB/semantic search.

### Issue 5 — `LLMClient.health_check()` omits auth headers
- **Severity:** **Low / Medium**
- **Observed (code inspection):** `backend/llm/client.py:399-428` calls `await client.get(url, timeout=10.0)` without `headers=self._headers()`.
- **Root Cause:** Missing header argument when probing `/models`.
- **Proposed Fix:** Pass `headers=self._headers()` to `client.get()` so health checks work with bearer-authenticated OpenAI-compatible servers.

---

## 3. Not Tested in This Run
- AEGIS FastAPI backend on port `8000` (was not running).
- Live `capability_test.py` run against port `8000`.
- Vision image input test on `qwen2.5-vl-3b-instruct`.
- Chat/streaming/JSON/tool-calling benchmark on `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic`.
- Electron desktop window interactive launch.
