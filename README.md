# AEGIS — Autonomous OS Intelligence

**Local-first Linux desktop agent and OS workstation.**  
Natural language → adaptive routing (`Chat`, `Plan & Approve`, or `ReAct`) → policy-enforced execution across files, documents, terminal, Knowledge Base, dev tools, and desktop workflows.

Powered by any local OpenAI-compatible LLM (**LM Studio**, **Ollama**, **vLLM**). **100% local — no cloud telemetry.**

https://github.com/user-attachments/assets/07e15044-990c-4bf5-a85f-23fc8e1a8d4e

---

## Why AEGIS?

| Capability | How It Works |
| :--- | :--- |
| **Dual-Mode Intent Router** | Pure questions stream directly via `fast_model`/`model`; actionable OS tasks route to **Plan & Approve** or an iterative **ReAct** loop (`observe → reason → act`) with mid-flight cancellation. |
| **Top-K Tool Retrieval** | Selects the top ~16 relevant tools per query (out of 110+ registered tools) + `discover_tools` meta-tool, keeping prompts compact (~1.2K tokens) so 4B–27B local models stay fast and accurate. |
| **Voice-Centric Companion Mode** | Minimizes the workspace into a draggable, always-on-top floating orb/pill (`Ctrl+Shift+A`) with tap-to-view thread drawer, custom **record-to-enroll wake word**, **Kokoro-82M** neural voice, and proactive voice wake-ups for permissions & task completions. |
| **Safe-by-Design Execution** | Backend-enforced `risk_tier` gates, recursive `PolicyEngine` path/command validation (`allow` / `deny` / `read_only`), `127.0.0.1` + session bearer token auth, and transactional `undo_log` rollback (including `patch_file` diffs). |
| **Unified OS Workbench** | Electron desktop shell + Alpine.js/xterm.js SPA with Command Workspace, File Explorer, Markdown Knowledge Base, FTS5 File Indexer, Interactive PTY Terminal, System Monitor, Task Scheduler, and Offline Voice/Vision tools. |

---

## Architecture

```mermaid
flowchart LR
    UI["Electron / Browser UI<br/>(Alpine.js + xterm.js)"] <-->|"WS + REST<br/>Bearer Token Auth"| API["FastAPI Server<br/>(127.0.0.1:8000)"]
    API --> Router["Intent Router<br/>(Chat / Plan / ReAct)"]
    Router -->|"Top-K Tools"| LLM["Local LLM<br/>(LM Studio / Ollama)"]
    Router --> Exec["Executor + PolicyEngine<br/>(Risk Tiers + Undo Log)"]
    Exec --> Tools["110+ Async Tools<br/>(Files, Patch, KB, Memory, PTY, Git, Docker, Vision)"]
    Exec --> Synth["Synthesizer"]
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
- **Document & Vision AI:** Extract/summarize/explain PDF, DOCX, XLSX, PPTX, and OCR images (`pytesseract`); multimodal `describe_image` via configured `vision_model` with OCR fallback.
- **Knowledge Base & Persistent Memory:** FTS5-backed Markdown notes (`kb_*` tools) and persistent key-value memory (`memory_*` tools) directly accessible to the agent.
- **Developer & System Tools:** Interactive PTY shell (`xterm.js`), Git workflow tools, Docker/VS Code/SQLite/HTTP (SSRF-guarded) plugins, `psutil` + `nvidia-smi` telemetry, and SQLite cron/interval Task Scheduler.
- **Companion Mode & Neural Voice:** Explicit floating desktop companion (Orb / Voice Pill / Thread Drawer / Wake-Up Alerts) with `Ctrl+Shift+Space` Push-to-Talk, **custom record-to-enroll wake word** (Log-Mel DTW + cached `faster-whisper`), **Kokoro-82M ONNX** human-grade assistant voice with studio vocal DSP, and risk-gated voice approvals (requiring explicit `"confirm delete"` / `"confirm execution"` for high-risk actions).
- **Offline Audio & Desktop:** `faster-whisper` file & streaming transcription, neural/Piper/fallback TTS, clipboard, screenshots, and window management.

---

## Security Model

- **Network & Auth:** Binds `127.0.0.1:8000` by default; `/api/*`, `/ws`, and `/ws/terminal` require a per-session bearer token (`AEGIS_API_TOKEN` or auto-generated at startup).
- **Policy Engine:** Configure `allowed_paths`, `denied_paths`, and `read_only_paths` in `backend/config.yaml` or the **Permissions** view. Deny rules always take priority across both agent tools (including `list` args and shell command paths) and direct file/plugin REST routes.
- **Backend Approval Tiers:** `allow_safe` auto-runs strictly `read_only` plans; `system_mutation` and `destructive` steps always require explicit user approval.

---

## Project Layout

```text
OS_Agent/
├── backend/
│   ├── agent/          # Intent router, Top-K planner, ReAct, executor, synthesizer
│   ├── api/            # Modular FastAPI REST & WebSocket routers (incl. EventHub)
│   ├── voice/          # Neural TTS (Kokoro ONNX + DSP) & custom Wake Word engine
│   ├── tools/          # 110+ async tools + shared helpers (common.py, kb_memory_tools.py)
│   ├── permissions/    # PolicyEngine (allow / deny / read_only)
│   ├── indexing/       # Bounded FTS5 indexer + watchdog live updates
│   ├── knowledge/      # Markdown + FTS5 Knowledge Base
│   ├── scheduler/      # SQLite cron/interval/manual job runner
│   ├── terminal/       # PTY session manager
│   ├── llm/            # Pooled OpenAI-compatible async LLM client
│   ├── tests/          # Unit & remediation test suite
│   ├── auth.py         # Constant-time bearer token verification
│   ├── config.yaml     # LLM, filesystem policy & server config
│   └── main.py         # FastAPI entry point & lifespan
├── desktop/            # Electron shell, Companion window, System Tray & hotkeys
├── frontend/           # Alpine.js + xterm.js SPA & Companion floating UI
├── launch.sh           # Electron desktop launcher
└── setup.sh            # Environment & dependency setup
```

---

## Testing

```bash
backend/venv/bin/python -m unittest discover -s backend/tests -p "test_*.py" -v
```

---

## License

MIT
