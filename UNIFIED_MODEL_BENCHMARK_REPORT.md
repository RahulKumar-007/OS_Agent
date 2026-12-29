# Unified Model Benchmark & Bottleneck Report — AEGIS (`OS_Agent`)

**Date:** 2026-12-29  
**Hardware:** `NVIDIA GeForce RTX 3050 Ti Laptop GPU` (4,096 MiB VRAM, ~3.5 GiB used / 231 MiB free when loaded), 15 GiB RAM (7.9 GiB available, 0 B swap)  
**Model Setup (`backend/config.yaml`):** `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` (`2.79 GB`, `14848` ctx) unified across `model`, `fast_model`, and `vision_model`  
**Baseline Test Suite:** `pytest backend/tests` → **`311 passed, 1 warning in 19.21s`**, `node --check` → **`ALL_JS_OK`**

---

## 1. Live Feature & Latency Results

| Feature | Status | Latency | Detail |
| --- | :---: | :---: | --- |
| `LLMClient.health_check()` | **PASS** | **`25.1 ms`** | Connected; 3 models listed in LM Studio |
| `LLMClient.chat(reasoning_effort="none")` | **PASS** | **`169.8 ms`** | Returned `'PONG'` cleanly |
| `PolicyEngine.validate()` (fail-closed) | **PASS** | **`0.1 ms`** | Blocked `/etc/passwd` when no allowed paths configured |
| `ToolRegistry()` init | **PASS** | **`0.0 ms`** | Instantaneous empty init |
| `LLMClient.native tool_call` | **PASS** | **`1,019.0 ms`** | `list_directory({"path": "/tmp"})` |
| `/v1/embeddings` (`nomic-embed-text-v1.5`) | **PASS** | **`1,360.7 ms`** | Returned `768`-dim vector |
| `LLMClient.generate_json()` | **PASS** | **`1,577.8 ms`** | Valid JSON: `{'status': 'ok', 'count': 3}` |
| Vision JSON grounding (5-scenario suite + Save test) | **PARTIAL** | **`1,480–2,250 ms`** | `5/5` valid JSON, `3/5` detected, `2/5` exact click hits (missed `Close X` by 4px) |
| `LLMClient.stream_chat()` | **FAIL** | **`2,665.4 ms`** | `events=1`, `content=''` — **biggest latency & reliability bug** |

*(Note: `BoundedDecider.is_risky` is `async` and was called without `await` in the quick probe script; not a product bug.)*

---

## 2. Top Bottlenecks Ranked by Impact

### #1 — `LLMClient.stream_chat()` wastes 2.66s and returns empty content
- **Impact:** **Critical (Latency + UX)**
- **Evidence:** `stream_chat()` does **not** accept `reasoning_effort="none"`, unlike `chat()` (`169.8 ms`). Without it, `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` burns **`2,665.4 ms`** and yields `events=1` with `content=''`.
- **Fix:** Add `reasoning_effort` support to `LLMClient.stream_chat()` (defaulting to `"none"` for fast/UI chat), and add an automatic fallback to `chat()` when a stream closes with empty `content`.

### #2 — Uncached HTTP 400 retry overhead in `generate_json()` (`1.58s` vs `0.17s`)
- **Impact:** **High (Latency)**
- **Evidence:** LM Studio rejects `response_format={"type": "json_object"}` with HTTP 400 (`must be 'json_schema' or 'text'`). Every fresh `LLMClient` instance pays an extra failed HTTP round-trip before setting `_json_object_unsupported = True`.
- **Fix:** Use `response_format={"type": "json_schema", "json_schema": ...}` when supported by LM Studio, and skip `json_object` immediately when `provider == "lmstudio"`.

### #3 — 4 GB VRAM Ceiling & Unnecessary Context Size (`14848`)
- **Impact:** **High (Memory + Throughput)**
- **Evidence:** `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` uses `3,539 / 4,096 MiB` VRAM with `14848` context — leaving only `231 MiB` free (cannot co-load a second vision model on GPU).
- **Fix:** Lower LM Studio context length to `4096`–`8192` for daily desktop tasks to free VRAM headroom and speed up prompt evaluation.

### #4 — Vision Click Accuracy (`2/5` exact hits on `800×600` UI)
- **Impact:** **Medium–High (Reliability)**
- **Evidence:** In our 5-scenario test, the model hit high-contrast buttons (`Save`, `Upload`), missed `Close X` by 4px, and returned `found: false` on low-contrast widgets (`Cancel` gray button, white `Search` input).
- **Fix:** Keep **AT-SPI accessibility trees first** (exact coordinates, <10 ms, zero vision error). Use vision strictly as a fallback and enable `draw_grid=True` (cyan pixel coordinate grid) for precision clicking.

### #5 — Cold Embedding Latency (`1,360.7 ms` per call)
- **Impact:** **Medium (Latency)**
- **Evidence:** `/v1/embeddings` now works (`dim=768`), but takes `1.36s` for a single `"test"` string.
- **Fix:** Batch embeddings and cache vectors in SQLite (`kb_index.db` / `index.db`); rely on SQLite FTS5 for instant lexical queries.

---

## 3. Summary
Switching to the unified **`deepseek-v4-pro-qwen3.5-4b-uncensored-heretic`** setup eliminated model-swap latency, fixed native tool calling (`1.02s`), fixed structured JSON (`1.58s`), and achieved **`169.8 ms`** chat latency with `reasoning_effort="none"`. Fixing **`stream_chat()`** (adding `reasoning_effort="none"` + empty-stream fallback) is now the single highest-ROI performance and reliability improvement in the entire app.
