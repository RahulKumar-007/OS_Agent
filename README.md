# AEGIS / NetRunner

<p align="center">
  <img src="assets/aegis-flow.svg" alt="AEGIS Voice-First Companion to Background Mission Control Workflow" width="100%" />
</p>

**A local-first, voice-first Linux desktop companion and background agent.**  
Speak a task (*"Summarize my resumes folder into a final report"*), let AEGIS slip into a minimal floating **background orb** while you keep working, and open **Mission Control** anytime to inspect its live **Thinking Trace**, approve sensitive actions, or read the generated Markdown report.

> **100% local · Zero cloud telemetry · Linux X11 desktop automation**

---

## Highlights

| Feature | What It Does |
| :--- | :--- |
| **Voice-First Companion (Skydive Style)** | Obsidian-glass floating pill & orb (`Ctrl+Shift+Space` / custom Log-Mel DTW wake word + `faster-whisper` + **Kokoro-82M** neural voice). |
| **Background Delegation (`folder_report` & `agent_task`)** | Hand off folder summarization or multi-step OS tasks; the companion runs asynchronously in the background and alerts you when done or awaiting approval. |
| **Mission Control & Thinking Trace** | Inspect live step-by-step reasoning, inline **Approve / Reject** controls, hardened Markdown report preview, cancellation, and startup stale-job recovery. |
| **Fail-Closed Security** | `127.0.0.1` + session bearer token auth, fail-closed `PolicyEngine` (`allow` / `deny` / `read_only`), elevated click/type risk tiers, password redaction, SSRF guards, Electron IPC/redirect hardening, and transactional `undo_log`. |
| **Desktop Control (X11 + AT-SPI + Vision)** | Deterministic AT-SPI accessibility traversal first, with cyan coordinate-grid (`draw_grid=True`) vision fallback and strict JSON output contract. |
| **Zero-Swap Local LLM Setup** | Tuned for consumer GPUs (4 GB RTX 3050 Ti) via a unified `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` config — `reasoning_effort="none"` streaming with empty-stream fallback, and skipped HTTP 400 `json_object` retries on LM Studio. |

---

## Quick Start

```bash
git clone https://github.com/RahulKumar-007/OS_Agent.git
cd OS_Agent
./setup.sh
cd desktop && npm install && cd ..
```

1. **Start LM Studio** (or Ollama/vLLM) on `http://127.0.0.1:1234/v1` with your model loaded (configured in [`backend/config.yaml`](backend/config.yaml)).
2. **Launch the desktop app:**
   ```bash
   ./launch.sh
   ```
   Or run the backend standalone:
   ```bash
   cd backend && venv/bin/python main.py
   ```
   Open the tokenized `http://127.0.0.1:8000/#token=...` URL printed at startup.

---

## Architecture

```text
Voice Pill / Orb (companion.html) ──┐
                                    ├──► FastAPI (127.0.0.1:8000, Bearer Auth)
Mission Control (index.html) ───────┘         │
                                              ├── BackgroundRunner (folder_report / agent_task)
                                              ├── Intent Router (Chat / Plan / ReAct / GUI)
                                              ├── PolicyEngine (fail-closed) + Risk Gates + Undo Log
                                              ├── LLMClient (LM Studio / Ollama, unified 4B config)
                                              └── 128 Tools + X11/AT-SPI + Kokoro TTS + FTS5 KB
```

---

## Project Layout

```text
OS_Agent/
├── assets/aegis-flow.svg       # Animated workflow diagram
├── backend/
│   ├── agent/                  # BackgroundRunner, planner, executor, decider, synthesizer
│   ├── api/                    # FastAPI routers (background, chat/ws, files, plugins, system, voice)
│   ├── desktop/                # X11 input, AT-SPI bridge, vision_locator (draw_grid=True), doctor
│   ├── llm/client.py           # OpenAI-compat client (reasoning_effort, stream fallback, LM Studio fast-path)
│   ├── permissions/policy.py   # Fail-closed PolicyEngine & GUI guardrails
│   ├── tools/                  # 128 concrete async tools (files, docs, git, docker, web, desktop, KB)
│   ├── voice/                  # Log-Mel DTW wake word + Kokoro-82M ONNX TTS
│   └── tests/                  # pytest suite (324 passing)
├── desktop/                    # Electron shell, tray, global shortcuts, IPC & navigation guards
├── frontend/                   # Obsidian-glass Companion (pill/orb/drawer) & Mission Control SPA
├── rust/                       # Experimental Rust workspace (aegis-core, aegis-server, aegis-native)
├── LIVE_TEST_REPORT.md         # Live LM Studio probe logs & root-cause analysis
├── UNIFIED_MODEL_BENCHMARK_REPORT.md  # Latency benchmark & bottleneck report
└── YC_INTERVIEW_FEEDBACK.md    # Technical due-diligence audit & roadmap
```

---

## Benchmarks & Verification

Verified live against `deepseek-v4-pro-qwen3.5-4b-uncensored-heretic` on LM Studio (4 GB RTX 3050 Ti):

- **Health check:** `18.9 ms` · **Chat (`reasoning_effort="none"`):** `169.8 ms` · **Native tool call:** `1,019 ms`
- **Structured JSON (`generate_json`):** `1,456 ms` (no wasted HTTP 400 retry) · **Embeddings (768-dim):** `1,361 ms`
- **Streaming (`stream_chat`):** streams live tokens with automatic non-streaming fallback
- **End-to-end `folder_report`:** summarized 2 resumes into a saved Markdown report in `39.7 s` (`9` thinking steps)

```bash
# Backend tests (324 passed)
PYTHONPATH=backend backend/venv/bin/python -m pytest backend/tests -q

# Frontend & Electron JS syntax checks (18/18 OK)
find frontend desktop -name '*.js' -not -path '*/node_modules/*' -not -path '*/vendor/*' -print0 | xargs -0 -n1 node --check
```

---

## Current Limitations

- **Linux / X11 first:** Input automation uses `libX11` / `libXtst` + AT-SPI; Wayland is limited to XWayland windows.
- **Vision fallback:** High-contrast UI buttons work reliably, but low-contrast/tiny controls can still miss — AT-SPI stays primary.
- **Rust workspace:** Experimental (`aegis-core` / `aegis-server` / `aegis-native`) and not yet wired into the production Python runtime.

---

## License

MIT
