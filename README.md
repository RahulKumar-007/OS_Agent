# AEGIS / NetRunner — Autonomous OS Intelligence

**Local-first Linux desktop agent and OS workstation.**  
Natural language → adaptive routing (`Chat`, `Plan & Approve`, `ReAct`, or `GUI`) → policy-enforced execution across files, documents, terminal, Knowledge Base, dev tools, and desktop workflows.

Powered by any local OpenAI-compatible LLM (**LM Studio**, **Ollama**, **vLLM**). **100% local — no cloud telemetry.**

https://github.com/user-attachments/assets/07e15044-990c-4bf5-a85f-23fc8e1a8d4e

---

## Why AEGIS?

| Capability | How It Works |
| :--- | :--- |
| **Dual-Mode Intent Router** | Pure questions stream directly via `fast_model`/`model`; actionable OS tasks route to **Plan & Approve**, an iterative **ReAct** loop (`observe → reason → act`), or **GUI** automation with mid-flight cancellation. |
| **Top-K Tool Retrieval** | Selects the top ~16 relevant tools per query (out of 110+ registered tools) + `discover_tools` meta-tool, keeping prompts compact (~1.2K tokens) so 4B–27B local models stay fast and accurate. |
| **Skydive-Inspired UI & Companion Mode** | Airy floating-glass workspace (`styles.css`), modular ES/Alpine frontend (`frontend/assets/js/`), and a draggable, always-on-top floating Companion pill/orb/drawer (`companion.css`, `Ctrl+Shift+A`) with custom **record-to-enroll wake word** and **Kokoro-82M** neural voice. |
| **Safe-by-Design Execution** | Backend-enforced `risk_tier` gates, recursive `PolicyEngine` path/command validation (`allow` / `deny` / `read_only`), `127.0.0.1` + session bearer token auth, password/frame redaction, and transactional `undo_log` rollback. |
| **Incremental Rust Modernization** | Strangler-fig Rust workspace (`rust/aegis-core`, `rust/aegis-server`, `rust/aegis-native`) paired with `backend/desktop/rust_bridge.py` for fast native primitives with graceful Python fallback. |

---

## Architecture

```mermaid
flowchart LR
    UI["Electron / Browser UI<br/>(Skydive Glass UI + xterm.js)"] <-->|"WS + REST<br/>Bearer Token Auth"| API["FastAPI Server<br/>(127.0.0.1:8000)"]
    API --> Router["Intent Router<br/>(Chat / Plan / ReAct / GUI)"]
    Router -->|"Top-K Tools"| LLM["Local LLM<br/>(LM Studio / Ollama)"]
    Router --> Exec["Executor + PolicyEngine<br/>(Risk Tiers + Undo Log)"]
    Exec --> Tools["110+ Async Tools<br/>(Files, Desktop X11/AT-SPI, KB, PTY, Git, Vision)"]
    Exec --> Bridge["rust_bridge.py<br/>(aegis-native / Python fallback)"]
    Rust["Rust Workspace<br/>(aegis-core, aegis-server, aegis-native)"] -.->|"Strangler-Fig"| API
```

---

## Quick Start

### 1. Setup
```bash
git clone https://github.com/RahulKumar-007/OS_Agent.git
cd OS_Agent
./setup.sh

# Install Electron desktop shell dependencies (first time only)
cd desktop && npm install && cd ..
```

### 2. Start a Local LLM
- **LM Studio:** Load a model → Start Local Server (`http://localhost:1234/v1`)
- **Ollama:** `ollama serve` (`http://localhost:11434/v1`)

Configure provider/models in `backend/config.yaml` or **Settings** in the UI (persisted to SQLite & YAML).

### 3. Launch AEGIS
- **Desktop App (Recommended):**
  ```bash
  ./launch.sh
  ```
  Starts the FastAPI backend on `127.0.0.1:8000`, injects a per-session bearer token via Electron IPC, and opens the frameless desktop window.

- **Standalone Backend + Browser:**
  ```bash
  cd backend && venv/bin/python main.py
  ```
  Open the tokenized `http://127.0.0.1:8000/#token=...` URL printed at startup.

---

## Core Capabilities

- **Files & Targeted Editing:** Browse, search, compress/extract (Zip/Tar-Slip guarded), deduplicate, batch organize, `patch_file` (exact search/replace + unified diff + undo), and streaming **AES-256-GCM** file encryption.
- **Desktop GUI Automation (X11 & AT-SPI):** Modular `backend/desktop/x11/` (`driver`, `mouse`, `keyboard`, `window`, `backend`) and `backend/desktop/atspi/` (`bridge`, `traversal`, `matching`, `actions`, `worker`, `framing`) packages with element caching, six-clock latency telemetry, `doctor.py` diagnostics, and vision fallback.
- **Document & Vision AI:** Extract/summarize/explain PDF, DOCX, XLSX, PPTX, and OCR images (`pytesseract`); multimodal `describe_image` via configured `vision_model` with OCR fallback.
- **Knowledge Base & Persistent Memory:** FTS5-backed Markdown notes (`kb_*` tools) and persistent key-value memory (`memory_*` tools) directly accessible to the agent.
- **Developer & System Tools:** Interactive PTY shell (`xterm.js`), Git workflow tools, Docker/VS Code/SQLite/HTTP (SSRF-guarded) plugins, `psutil` + `nvidia-smi` telemetry, and SQLite cron/interval Task Scheduler.
- **Companion Mode & Neural Voice:** Floating desktop companion (Orb / Voice Pill / Thread Drawer / Wake-Up Alerts) with `Ctrl+Shift+Space` Push-to-Talk, **custom record-to-enroll wake word** (Log-Mel DTW + cached `faster-whisper`), **Kokoro-82M ONNX** assistant voice, and risk-gated voice approvals.

---

## Security Model

- **Network & Auth:** Binds `127.0.0.1:8000` by default; `/api/*`, `/ws`, and `/ws/terminal` require a per-session bearer token (`AEGIS_API_TOKEN` or auto-generated at startup).
- **Policy Engine:** Configure `allowed_paths`, `denied_paths`, and `read_only_paths` in `backend/config.yaml` or the **Permissions** view. Deny rules always take priority across agent tools, direct file/plugin REST routes, and `aegis-core` policy checks.
- **Backend Approval Tiers:** `allow_safe` auto-runs strictly `read_only` plans; `system_mutation` and `destructive` steps always require explicit user approval.

---

## Project Layout

```text
OS_Agent/
├── backend/
│   ├── agent/              # Intent router, Top-K planner, ReAct, decider, run_controller, synthesizer
│   ├── api/
│   │   ├── chat/           # Modularized chat routes (http_routes, ws_routes, terminal_ws, gui_loop, execution, schemas, helpers)
│   │   └── *.py            # Modular FastAPI REST routers & EventHub
│   ├── desktop/
│   │   ├── x11/            # Modular X11 input/window driver (backend, driver, mouse, keyboard, window, constants)
│   │   ├── atspi/          # Modular AT-SPI accessibility bridge (bridge, traversal, matching, actions, worker, framing)
│   │   ├── rust_bridge.py  # Native bridge to aegis-native with pure-Python fallback
│   │   └── *.py            # App profiles, element cache, telemetry, doctor diagnostics, vision locator
│   ├── voice/              # Neural TTS (Kokoro ONNX + DSP) & custom Wake Word engine
│   ├── tools/              # 110+ async tools + shared helpers
│   ├── permissions/        # PolicyEngine (allow / deny / read_only)
│   ├── indexing/           # Bounded FTS5 indexer + watchdog live updates
│   ├── knowledge/          # Markdown + FTS5 Knowledge Base
│   ├── scheduler/          # SQLite cron/interval/manual job runner
│   ├── terminal/           # PTY session manager
│   ├── llm/                # Pooled OpenAI-compatible async LLM client
│   ├── tests/              # pytest & unittest test suite
│   ├── auth.py             # Constant-time bearer token verification
│   ├── config.yaml         # LLM, filesystem policy & server config
│   └── main.py             # FastAPI entry point & lifespan
├── frontend/
│   ├── assets/js/
│   │   ├── app/            # Modular workspace panels (explorer, plugins, system-monitor, terminal, voice-companion, voice-studio, utils)
│   │   └── companion/      # Modular companion UI (drawer, ui-state, voice)
│   ├── styles.css          # Skydive-inspired floating-glass workspace styles
│   ├── companion.css       # Floating companion pill/orb/drawer styles
│   ├── overlay.css         # HUD overlay styles
│   └── *.html / *.js       # Alpine.js + xterm.js SPA, Companion, and Overlay entry points
├── rust/
│   ├── aegis-core/         # Shared config schemas, structured errors, and PolicyEngine
│   ├── aegis-server/       # Axum + Tokio HTTP API gateway (/health, /api/rust/status)
│   ├── aegis-native/       # Fast native CLI/JSON-RPC primitives (ping, interpolate-cursor, check-path)
│   ├── Cargo.toml          # Rust workspace manifest
│   └── README.md           # Strangler-fig modernization plan & commands
├── desktop/                # Electron shell, Companion window, System Tray & hotkeys
├── .github/workflows/
│   └── ci.yml              # GitHub Actions CI (backend, frontend, rust)
├── launch.sh               # Electron desktop launcher
└── setup.sh                # Environment & dependency setup
```

---

## Testing & CI

### Backend (Python)
```bash
# Run pytest suite
PYTHONPATH=backend backend/venv/bin/python -m pytest backend/tests -v

# Run unittest discovery
PYTHONPATH=backend backend/venv/bin/python -m unittest discover -s backend/tests -p "test_*.py" -v
```

### Frontend (JavaScript)
```bash
node --check frontend/app.js
```

### Rust Workspace
```bash
cd rust
cargo fmt --check
cargo clippy --workspace --all-targets
cargo test --workspace
```

### GitHub Actions CI
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request across three jobs:
- **`backend`**: `compileall` syntax check, `ruff check` lint, `pytest`, and `unittest` discovery on Python 3.12.
- **`frontend`**: `node --check` syntax verification on Node.js 20.
- **`rust`**: `cargo fmt --check`, `cargo clippy --workspace --all-targets`, and `cargo test --workspace`.

---

## License

MIT
