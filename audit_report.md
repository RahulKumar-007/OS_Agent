# AEGIS (OS_Agent) — Independent Technical, Architectural & Product Audit

**Audit Date:** 2026-12-05  
**Repository:** `OS_Agent` (`AEGIS — Autonomous OS Intelligence Agent`)  
**Scope:** Full-repository inspection (Backend FastAPI/Python, 19 tool modules / 103 tools, Electron + GTK3/WebKit2 desktop shells, Alpine.js + Vanilla JS SPA frontend, SQLite databases, tests, and launch scripts).

---

## 1. Executive Summary

**AEGIS** is an ambitious local-first Linux desktop agent and workstation dashboard that translates natural language into multi-step execution plans backed by 103 Python tools, a FastAPI server, SQLite persistence, an Alpine.js/Vanilla-JS SPA, and dual desktop wrappers (Electron and GTK3/WebKit2GTK).

The project demonstrates genuine engineering drive: the developer has built a working end-to-end pipeline (`Planner -> Approval -> Executor -> Synthesizer`), a real interactive PTY terminal (`xterm.js` + `pty.fork`), FTS5-backed file and knowledge-base indexing, undo/rollback logging for basic file mutations, and an impressive breadth of OS integrations.

However, viewed through the lens of a CTO conducting technical due diligence, **AEGIS is currently a feature-rich prototype trapped inside a brittle architecture and an insecure default perimeter**. The core agent loop forces *every* query—including simple conversation—through a monolithic JSON planner whose system prompt injects all 103 tool schemas (~31,309 characters / ~7,827 tokens) on every request, crippling local 4B–27B models. Security boundaries are illusory: the server binds `0.0.0.0:8000` with zero authentication, `PolicyEngine` only checks string arguments starting with `/` (completely bypassing `terminal_session`, `http_request`, `docker_exec`, `package_manager`, `sqlite_query`, and list-typed path args), and `ExtractArchiveTool` is vulnerable to Zip-Slip/Tar-Slip path traversal. Meanwhile, the frontend is split awkwardly between a 553-line Alpine.js migration and a 3,771-line vanilla DOM monolith (`frontend/app.js`), and the flagship "100% offline hands-free voice" feature actually relies on Chromium's online `webkitSpeechRecognition` API—which fails offline and inside Electron on Linux.

AEGIS does **not** need a rewrite, nor does it need another 20 tools. It needs **consolidation, real security boundaries, an adaptive ReAct/conversational core, and a sharper product wedge**.

### Overall Scorecard

| Dimension | Score | Justification (Observed Evidence) |
| :--- | :---: | :--- |
| **Architecture** | **5.0 / 10** | Clean separation of `agent/`, `api/`, `tools/`, `permissions/`, `database/`, and services in Python, but undermined by a rigid single-shot `Planner -> Executor -> Synthesizer` pipeline, a 3,771-line imperative frontend monolith (`frontend/app.js`), two competing desktop shells (`desktop/main.js` + `desktop_app.py`), and zero isolation between agent runtime and host OS. |
| **Code Quality** | **5.0 / 10** | Modular backend routers (`backend/api/*.py`) and consistent `Tool`/`ToolResult` abstractions (`backend/tools/base.py`), offset by duplicated helpers (`_format_size` in 4 files), dead/placeholder tools (`DetectObjectsTool`, `DescribeImageTool`, `transcribeAudio`), broken SQL queries (`ViewAuditLogTool` querying nonexistent columns on `tasks`), and half-migrated Alpine/Vanilla UI code referencing nonexistent DOM IDs (`#bgCanvas`, `#globeCanvas`). |
| **Security** | **2.5 / 10** | Critical exposure: unauthenticated `0.0.0.0:8000` bind (`backend/config.yaml`) with full PTY WebSocket (`/ws/terminal`) and shell execution; `Executor` path policy bypassed by `terminal_session`, `http_request` (SSRF), `docker_exec`, `package_manager`, `env_vars` (leaks all secrets), and list-based path args; Zip-Slip/Tar-Slip in `ExtractArchiveTool`; DOM XSS in `renderStepData` `onclick` attributes; Electron `--no-sandbox` + `sandbox: false`. |
| **Performance** | **4.5 / 10** | Good async foundations (`aiosqlite`, `TTLCache`, `IndexerService` worker thread), but severely degraded by: ~9,000-token planner prompt per request; synchronous blocking I/O (`subprocess.run`, `os.walk`, `rglob`, `pytesseract`, PBKDF2/fsync) inside `async def execute()`; full `~` re-walk + `DELETE FROM file_index` on every server startup (122 MB `index.db` + WAL); aggressive global 3s `nvidia-smi`/metrics polling and 30s `/api/tasks?limit=1000` polling. |
| **Reliability** | **4.5 / 10** | Graceful dependency checks (`HAS_BS4`, `HAS_TESSERACT`, `shutil.which`) and LLM JSON repair (`_repair_and_parse_json`) are thoughtful, but reliability breaks under concurrency and edge cases: `SchedulerService._tick()` double-fires jobs taking >10s; `PtySession.close()` leaks zombie processes; `LLMClient` creates a new `httpx.AsyncClient` per call; UI LLM/tool-toggle settings don't persist across restarts. |
| **UX** | **5.5 / 10** | Polished dark Obsidian-Glass visual aesthetic (`frontend/styles.css`), `Ctrl+K` Command Palette, and readable plan/report cards, but hurt by missing onboarding (`startupMode` template missing from `index.html`), 13 overwhelming sidebar views, broken offline live voice (`webkitSpeechRecognition`), non-functional "Minimize" window action (`remove,shaded`), and modal/JSON-heavy interactions instead of inline workflows. |
| **Extensibility** | **4.0 / 10** | `Tool` base class and `ToolRegistry` make adding Python tools easy for the author, and runtime tool toggling exists, but all 103 tools are hardcoded in `backend/main.py`. There is no plugin loader, no MCP client/server support, no user-defined workflow/macro schema, and no tool capability/risk metadata. |
| **Product Maturity** | **4.5 / 10** | Functions well as a personal developer workbench / hackathon showcase, with strong filesystem, document extraction, and PTY terminal utilities. Not yet shippable to external users due to Linux/X11-only assumptions, silent persistence bugs, security defaults, and identity split between "Local Filesystem Agent", "AEGIS", and "J.A.R.V.I.S.". |

---

## 2. Product Understanding

### What AEGIS Actually Does
AEGIS is a **local-first Linux OS assistant and control center** combining:
1. **Natural-Language Task Automation:** Converts user requests into multi-step JSON plans targeting 103 local tools (`backend/agent/planner.py`), presents them for human approval, executes them sequentially (`backend/agent/executor.py`), and post-processes results via a second LLM call (`backend/agent/synthesizer.py`).
2. **13-View Desktop Control Workbench:** Embeds a File Explorer, Markdown Knowledge Base, Web Search/Scrape/Synthesis hub, System Monitor, PTY Terminal, Task Scheduler, Desktop/Window Controls, Dev Plugins (VS Code, Docker, apt/pip/npm/snap/flatpak, HTTP tester, SQLite browser), Voice/Audio workbench, Task History, Permissions editor, and LLM/Tool Settings in a single-window app.

### Intended Users & Primary Use Cases
- **Intended Users:** Linux power users, developers, and privacy-conscious enthusiasts running local LLMs (LM Studio, Ollama, vLLM) who want natural-language control over local files, documents, dev tools, and desktop workflows without cloud telemetry.
- **Primary Use Cases:**
  1. Finding and analyzing local files/documents (`search_files`, `indexed_search`, `search_documents`, `summarize_document`, `explain_document`).
  2. Organizing/deduplicating directories and batch-renaming/archiving files (`fileops_tools.py`, `exif_tools.py`).
  3. Executing dev/sysadmin workflows via chat or direct UI tabs (PTY terminal, Git, Docker, SQLite, HTTP requests, package management).
  4. Automating recurring shell, notification, or AI agent tasks (`scheduler/scheduler.py`).

### Maturity Map (Verified Implementation vs. Partial vs. Planned)

| Component | Status | Reality Check |
| :--- | :--- | :--- |
| **Core Plan → Approve → Execute → Synthesize** | **Implemented (Rigid)** | Works end-to-end over WebSocket (`/ws`) and REST (`/api/chat`, `/api/approve`), with `{{step_N.key}}` chaining and `undo_log` for 5 basic file tools. No ReAct loop or direct chat mode. |
| **Filesystem, Extraction & Search Tools** | **Mature (Needs Async/Safety)** | `file_tools.py`, `fileops_tools.py`, `extraction_tools.py`, `search_tools.py`, `navigation_tools.py`, `duplicate_tools.py` are deeply implemented, though synchronous and missing policy/Zip-Slip guards. |
| **PTY Terminal & System Monitor** | **Mature (Linux-only)** | `terminal/pty_session.py` + `xterm.js` gives a real interactive shell; `system_tools.py` provides accurate `psutil` + `nvidia-smi` telemetry. |
| **FTS5 Indexer & Knowledge Base** | **Implemented (Isolated from Agent)** | `indexing/indexer.py` + `knowledge/kb.py` work via REST/UI, but `KnowledgeBase` has **zero** agent tools registered in `main.py`, and `IndexerService` wastes startup/disk rebuilding `~`. |
| **Task Scheduler** | **Implemented (Race-prone)** | Cron, interval, datetime, manual triggers + `shell`, `notify`, `agent_task` actions work, but `_tick()` can double-spawn slow jobs and bypasses `PolicyEngine`. |
| **Voice & Audio Intelligence** | **Split: File STT Mature / Live Voice Broken Offline** | File-based `faster-whisper` transcription & `pyttsx3`/`espeak-ng` work (`voice_tools.py`, `voice_routes.py`). However, live microphone dictation and "Hands-Free Mode" (`frontend/app.js`) rely on `window.SpeechRecognition` (online Google speech service; fails offline/in Electron). |
| **Image Understanding** | **Experimental / Stubbed** | `ocr_image` and `find_similar_images` work. `DescribeImageTool` ignores `llm_client` and falls back to metadata + OCR; `DetectObjectsTool` is a hardcoded empty placeholder (`objects: []`). |
| **Desktop Control** | **Partial (X11-only, Buggy)** | Relies on `xclip`/`xsel`/`scrot`/`wmctrl`/`xdotool`/`xrandr`. Wayland support is minimal (`wl-paste`/`wl-copy` only), `minimize` sends `remove,shaded` (wrong), and clipboard history only tracks `clipboard_write` calls. |
| **Startup Mode Selector & J.A.R.V.I.S. Roadmap** | **Incomplete / Planned** | `startupMode` Alpine component exists in `alpine-components.js` but is absent from `index.html`. `JARVIS_CAPABILITY_TRACKER.md` lists 21 missing P0–P3 features (wake word, ReAct, tray/hotkey, MCP, vector RAG, GUI input). |

---

## 3. Current Architecture Overview

### Entry Points & Execution Flow
1. **Desktop Launchers (2 competing shells):**
   - **Primary (`launch.sh` -> `desktop/main.js`):** Spawns `backend/venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000` (if `/health` fails), opens frameless Electron `BrowserWindow` (`1380x860`), injects `window.aegisDesktop` via `desktop/preload.js`.
   - **Secondary (`desktop_app.py`):** Alternative Python GTK3 + `WebKit2` (`4.1`) shell doing the exact same thing (`_start_backend()`, `window.aegisDesktop` bridge). Both are maintained in the repo root.
2. **Backend Entry (`backend/main.py`):**
   - Loads `backend/config.yaml`, initializes `agent.db`, registers 103 tools into global `registry`, instantiates `LLMClient`, `PolicyEngine` (with DB override), `MemoryStore`, `IndexStore`/`IndexerService` (immediately kicking off `asyncio.create_task(indexer.build_index([~]))` + `watchdog` observer), `KnowledgeBase`, and `SchedulerService`.
   - Serves FastAPI REST + WebSocket routes (`backend/api/routes.py`) AND static frontend assets (`/`, `/styles.css`, `/app.js`, `/alpine-components.js`, `/vendor/*`, `/assets/*`).
3. **Agent Execution Flow (WebSocket `/ws` or REST `/api/chat` + `/api/approve`):**
   - `chat_routes.py` fetches `MemoryStore.get_all()` + last 8 `conversation_turns` from `agent.db`.
   - `Planner.create_plan()` builds a ~9,000-token system prompt (`PLANNER_SYSTEM_PROMPT` + `registry.get_tools_for_prompt()`), streams tokens via `LLMClient.stream_chat()` (attempt 0) or `generate_json()` (attempts 1–2), repairs JSON, validates tool names, and saves the task as `awaiting_approval` in `agent.db`.
   - On `approve`, `Executor.execute_plan()` iterates steps sequentially, resolves `{{step_N...}}` placeholders, runs `PolicyEngine.validate_action()` on `/`-prefixed string args, invokes `tool.execute(args)` with a 60s timeout, logs to `executions` and `undo_log`, and emits `step_complete`.
   - `Synthesizer.process()` sends slimmed tool outputs back to the LLM to filter/summarize into natural language, records the assistant turn, and sends `execution_complete`.

### Persistence & Storage Map
AEGIS uses **three separate SQLite databases** plus YAML and Markdown files under `backend/data/`:
- `backend/data/agent.db` (1.4 MB observed): `tasks`, `executions`, `permissions`, `memories`, `file_index` (unused legacy table!), `conversations`, `conversation_turns`, `undo_log`.
- `backend/data/index.db` + `-wal` (122 MB observed): FTS5 `file_index` virtual table + `index_meta` (`IndexStore`).
- `backend/data/kb_index.db` (36 KB) + `backend/data/knowledge_base/*.md`: Markdown notes with YAML frontmatter + FTS5 `notes_fts`.
- `backend/data/scheduler.db` (20 KB): `scheduled_jobs`, `job_runs`.
- `backend/config.yaml`: Static/mutable config for `llm`, `filesystem`, `database`, `server`.

---

## 4. Architecture & Code Quality Audit

### A. Architectural Weaknesses
1. **Rigid Single-Shot Planning Architecture (`backend/agent/planner.py`, `executor.py`, `synthesizer.py`):**
   - *Evidence:* `chat_routes.py` routes **every** message through `deps.planner.create_plan()`, requiring `awaiting_approval` and a 2-LLM-call round-trip (`Planner` + `Synthesizer`) even for pure questions (*"What is Docker?"*) or exploratory lookups where step 2 depends on inspecting step 1's actual output structure.
   - *Impact:* High latency, inability to recover/re-plan when a command fails or returns unexpected output, and poor conversational feel.
2. **Context-Window Blowup via Monolithic Tool Injection (`backend/tools/base.py:90-100`, `planner.py:129`):**
   - *Evidence:* Measured directly: `registry.get_tools_for_prompt()` emits **31,309 characters (~7,827 tokens)** for all 103 tools. Combined with `PLANNER_SYSTEM_PROMPT` (~4,500 chars) + context + 8 conversation turns, every single `/api/chat` call sends **~9,000+ input tokens** before the user prompt.
   - *Impact:* Exceeds or crowds 8K context windows common in local `gemma-3-4b-it` / small GGUF models, degrades JSON compliance, and adds multi-second prompt-eval latency on local hardware.
3. **Domain & Identity Drift ("Filesystem Agent" vs. "AEGIS" vs. "J.A.R.V.I.S."):**
   - *Evidence:* `PLANNER_SYSTEM_PROMPT` (`planner.py:13`) still tells the LLM: *"You are a filesystem planning agent. Your job is to take a user's natural language request about file operations..."* despite 60+ non-filesystem tools (`docker_*`, `vscode_*`, `web_*`, `transcribe_audio`, `system_metrics`, `create_scheduled_job`). `SYNTHESIZER_PROMPT` (`synthesizer.py:16`) similarly calls itself *"a results post-processor for a filesystem agent"* and strips keys outside `{"name", "path", "size", "size_formatted", "extension", "modified", "is_dir"}` (`synthesizer.py:81`) for list-shaped tool outputs—potentially discarding fields for non-file tools that return lists!
   - *Impact:* The planner is prompt-biased toward file tools and under-instructed on OS/dev/scheduler/desktop tools; `setup.sh:56` even creates `~/.jarvis/knowledge_base` while `kb.py:24` actually uses `backend/data/knowledge_base`.
4. **Disconnected Core Services:**
   - *Evidence:* `KnowledgeBase` (`backend/knowledge/kb.py`) has REST routes (`kb_routes.py`) and a UI view, but **zero** tools in `backend/tools/`, so the chat agent cannot read, search, or write notes. `MemoryStore` (`backend/memory/memory_store.py`) is injected read-only into `Planner` context (`chat_routes.py:80-82`), but has no agent tools to remember or forget facts during conversation.
5. **Half-Migrated Dual Frontend Architecture (`frontend/alpine-components.js` + `frontend/app.js`):**
   - *Evidence:* `alpine-components.js` (553 lines) manages `startupMode`, `chat`, and `webIntel` via reactive Alpine stores, while `app.js` (3,771 lines) manages the remaining 10 views, Command Palette, Titlebar, and `Explorer` (936 lines inside an IIFE) via imperative `document.getElementById`, raw HTML string templates, and global `onclick="..."` handlers. Both share mutable global state (`API_BASE`, `permissionMode`, `jarvisVoiceEnabled`, `showToast`, `setAiState`).
6. **Duplicate Desktop Entry Points (`desktop/main.js` vs. `desktop_app.py`):**
   - Maintaining both an Electron shell (with `node_modules` and `package.json`) and a GTK3/WebKit2GTK Python shell doubles surface area for subtle IPC/windowing divergence.
7. **Unused / Redundant Schema & Configuration:**
   - `database/models.py:79-88` creates a `file_index` table in `agent.db` that is never queried anywhere; real indexing uses `index.db` (`IndexStore`).
   - `config.yaml` defines `database.path: "./data/agent.db"` and `server.host`/`port`, yet `database/models.py:10` hardcodes `DB_PATH`, and `desktop/main.js:36` & `desktop_app.py:47` hardcode `--host 127.0.0.1 --port 8000`.

### B. Code Quality Findings
1. **Broken Implementation — `ViewAuditLogTool` (`backend/tools/security_tools.py:516-540`):**
   - Queries `SELECT * FROM tasks WHERE 1=1` and appends `AND tool_name = ?` and `AND files_affected LIKE ?`, plus reads `e.get("tool_name")` in Python. The `tasks` table (`database/models.py:38-48`) has **neither** `tool_name` nor `files_affected`—those live on `executions` (`tool_name`, `args_json`, `result_json`). Calling `view_audit_log` with `tool_name` or `file_path` raises `sqlite3.OperationalError: no such column`.
2. **Stub / Placeholder Tools & Dead Code in Production Registry:**
   - `DetectObjectsTool` (`image_understanding_tools.py:294-307`) is a hardcoded stub returning `"objects": []` and `"Object detection not yet implemented"`.
   - `DescribeImageTool` (`image_understanding_tools.py:129-166`) receives `llm_client` in `main.py:127-130`, builds a prompt, **never sends it to `llm_client`**, and returns metadata + OCR instead. `image_to_base64()` (`image_understanding_tools.py:35-59`) is dead code.
   - `transcribeAudio()` (`frontend/app.js:477-491`), `speakSuggestion()` (`3671`), `insertSuggestion()` (`3690`), `synthesizeIntelligentSpokenSummary()` (`3703`), `speakJarvisOffline()` (`3726`), `initBackgroundFX()` (`209`, looks for missing `#bgCanvas`), and `initGlobe()` (`280`, looks for missing `#globeCanvas`) are dead/orphaned frontend functions.
   - `Alpine.data("startupMode")` (`alpine-components.js:335-341`) is never mounted in `index.html`, and `index.html:197-199` still carries invisible `<span style="display:none">` stubs (`#aiCore`, `#heroStatus`, `#initJarvisVoiceBtn`) to avoid breaking legacy `app.js` selectors.
   - `frontend/test-scroll.html` is a leftover scratch file in the served frontend directory.
3. **Non-Persistent Settings & Tool Toggles:**
   - `PUT /api/settings/llm` (`system_routes.py:54-59`) updates `deps.llm_client` in memory only—changes made in the Settings UI vanish on restart.
   - `POST /api/tools/{tool_name}/toggle` (`system_routes.py:119-125`) mutates an in-memory `set()` on `ToolRegistry` (`tools/base.py:48`)—also lost on restart.
4. **Duplicated Logic:**
   - `_format_size()` is copy-pasted identically across 4 files: `navigation_tools.py:62`, `extraction_tools.py:14`, `fileops_tools.py:19`, and `search_tools.py:27`.
   - `SearchFilesTool` (`file_tools.py`), `AdvancedSearchTool` (`search_tools.py`), `SearchDocumentsTool`, `SemanticSearchTool`, `SearchCodeTool`, `BatchExtractTextTool`, and `BatchTranscribeTool` each re-implement their own `os.walk` / `rglob` directory traversal with inconsistent `SKIP_DIRS` and hidden-file filters (`SearchCodeTool` even defines `"rust"` twice in `LANG_EXTS` at lines 935 & 947, overwriting `.rlib`).
   - Chat planning/execution DB logic is duplicated between REST (`/api/chat`, `/api/approve` in `chat_routes.py:69-186`) and WebSocket (`/ws` in `chat_routes.py:286-408`).
5. **Fragile / Incorrect Implementations:**
   - `WindowActionTool` (`desktop_tools.py:380`) maps `"minimize"` to `wmctrl ... -b remove,shaded`—which unshades a window instead of minimizing/iconifying it.
   - `EncryptFileTool` (`security_tools.py:315, 350`) advertises "AES-256" in its description and README, but uses `cryptography.fernet.Fernet` (which is **AES-128-CBC** with HMAC-SHA256) and derives a 32-byte key only because Fernet splits 32 bytes into 16-byte signing + 16-byte AES-128 encryption keys.
   - `kb.py:128-137` interpolates `title` and `project` raw into YAML frontmatter (`title: {title}`) without escaping colons, quotes, or newlines.
   - `verification` drift: `verify_fixes.sh:9` checks `grep -q "reload_dirs=" backend/main.py` and fails because `main.py:283-284` uses `reload_includes`/`reload_excludes`; `backend/requirements.txt` omits `pytest` even though `README.md` instructs running `python -m pytest tests/ -v`.

---

## 5. Performance & Reliability Audit

### Performance Bottlenecks
1. **Startup Full-Home Index Rebuild & Watchdog Exhaustion (`backend/main.py:160-169`, `indexing/indexer.py`):**
   - *Evidence:* On every backend start, `lifespan()` launches `indexer.build_index(indexer.default_roots)` where `default_roots` defaults to `["~"]` (`config.yaml:13`). `_sync_build()` runs `DELETE FROM file_index` and re-walks the entire home directory, bloating `backend/data/index.db` + `-wal` to **122 MB** observed on disk, and attaches a recursive `watchdog` `Observer` over all of `~` (risking Linux `fs.inotify.max_user_watches` exhaustion). Even the unit test `test_audit_fixes.py` took **25.10 seconds** for 8 tests because `TestClient(app_main.app)` triggered this real unmocked `~` index build!
2. **Synchronous Blocking I/O Inside `async def execute()` Across Tool Modules:**
   - FastAPI runs on a single asyncio event loop, yet `TerminalSessionTool` (`terminal_tools.py:34`, up to 30s), `SearchByContentTool` (`search_tools.py:385`, up to 30s `grep`), `ExtractDocumentTextTool` (`extraction_tools.py:128`, `pdftotext` + `pytesseract`), `OCRImageTool` (`image_understanding_tools.py:230-235`, calls `pytesseract` **twice** per image!), `Git*Tool` (`git_tools.py:16`), `FindDuplicatesTool` & `DeleteDuplicatesTool` (SHA-256 hashing entire trees), `EncryptFileTool`/`SecureDeleteTool` (PBKDF2 + `fsync`), and `TrashFileTool` (`gio trash`) all execute synchronously on the event loop, freezing WebSocket heartbeats and all concurrent HTTP requests.
3. **Excessive Background Polling & Unpooled Connections (`frontend/app.js`, `backend/llm/client.py`):**
   - `SystemMonitor.initGlobal()` (`app.js:1146-1150, 1436`) polls `/api/system/metrics` every **3 seconds** globally—even when the user is in Chat or Terminal—spawning `nvidia-smi` and sleeping 200ms (`psutil.cpu_percent(interval=0.2)`) every 3s.
   - `loadSystemStatus()` (`app.js:1079-1123`) polls `/api/tasks?limit=1000` every **30 seconds**, forcing SQLite to read and `json.loads()` up to 1,000 `plan_json` and `result_json` blobs just to read `total` and `tasks[0].status`.
   - `LLMClient` (`llm/client.py:75, 132, 243`) instantiates and tears down a new `httpx.AsyncClient` on every request instead of maintaining a pooled singleton client.
4. **In-Memory Whole-File Buffering for Crypto:**
   - `EncryptFileTool` / `DecryptFileTool` (`security_tools.py:352, 407`) load entire files into RAM (`f.read()`), risking OOM on large files/ISOs/videos.

### Reliability & Concurrency Failures
1. **Scheduler Double-Execution Race Condition (`backend/scheduler/scheduler.py:252-267`):**
   - `_tick()` runs every 10 seconds, selects `next_run <= now`, and calls `asyncio.create_task(self._run_job(job))`. `next_run` is **not** updated until *after* `_execute_action()` finishes (`scheduler.py:309`). Any job taking >10s (virtually all `agent_task` jobs or `tar`/backup shell jobs) will be picked up again by the next tick and executed concurrently multiple times.
2. **PTY Zombie Process Leak (`backend/terminal/pty_session.py:87-98`):**
   - `PtySession.close()` sends `SIGTERM` to `self.pid` and closes `self.fd`, but never calls `os.waitpid(self.pid, ...)` (nor `SIGKILL` fallback). Every closed terminal tab/WebSocket leaves a `<defunct>` zombie shell process until the FastAPI parent exits.
3. **Uncancellable Index Build & Unclosed DB Connection on Shutdown (`indexer.py:55`, `index_store.py:67`, `main.py:187-189`):**
   - `IndexerService._cancel_requested` is initialized to `False` (`indexer.py:55`) and never read or set anywhere. `main.py` shutdown calls `indexer.stop_watching()` but never closes `IndexStore._conn` and never cancels an active `_sync_build()`.
   - Furthermore, `IndexStore` (`index_store.py`) holds a single long-lived connection while `IndexerService._sync_build()` deletes the entire `file_index` table up front (`indexer.py:126`), leaving `indexed_search` returning empty/partial results for the entire rebuild duration.
4. **LLM Offline / Dependency Failure Behavior:**
   - *Positive:* Optional dependencies (`bs4`, `tesseract`, `faster_whisper`, `pyttsx3`, `xclip`, `scrot`, `wmctrl`) are checked gracefully at runtime with actionable install hints. `LLMClient` catches `ConnectError` cleanly, and `Synthesizer` falls back to `_fallback_response` if LLM post-processing fails.
   - *Gap:* `Planner.create_plan()` has no retry/backoff on transient HTTP 5xx/timeout errors (only on JSON parse errors), `stream_chat()` swallows `usage` stats (unlike `chat()`), and `main.py` runs `uvicorn.run(..., reload=True)` unconditionally when executed directly (`python main.py`), which restarts the whole server if any `.py` file is touched.
5. **SQLite Connection Churn:**
   - `database/models.py:get_db()`, `knowledge/kb.py:_get_db()`, and `scheduler/scheduler.py:_get_db()` open and close a fresh SQLite connection per query/step (with `scheduler.db` and `kb_index.db` not even enabling `PRAGMA journal_mode=WAL`).

---

## 6. Security Audit (Threat-Oriented Review)

> **Threat Model Context:** AEGIS runs as a local desktop process with full user-level OS privileges (`shell`, `PTY`, `filesystem`, `docker`, `sudo` package managers, `SQLite`, `HTTP`). In this class of application, there are **two distinct threat boundaries**: (1) **Remote/Local-Network Exposure** (untrusted actors reaching the HTTP/WS server), and (2) **Untrusted Data / Prompt Injection** (malicious filenames, web pages, documents, or LLM outputs triggering unintended tool execution).

| Severity | Finding | Codebase Evidence | Concrete Exploit / Impact |
| :---: | :--- | :--- | :--- |
| **CRITICAL** | **Unauthenticated `0.0.0.0:8000` Bind Exposing RCE & Full PTY Shell** | `backend/config.yaml:27-28` (`host: "0.0.0.0"`, `port: 8000`), `backend/main.py:274-281`, `backend/api/chat_routes.py:427-498` (`/ws/terminal`), `backend/api/files_routes.py:461`, `backend/api/plugins_routes.py:102,137` | When launched via `python main.py`, AEGIS listens on **all network interfaces** with zero authentication/tokens. Any device on the same Wi-Fi/LAN can connect to `ws://<host>:8000/ws/terminal` for an interactive bash shell, run `POST /api/fileop/delete`, or query arbitrary SQLite DBs. (Note: `desktop/main.js:36` and `desktop_app.py:47` override `--host 127.0.0.1`, masking this in desktop mode, while `main.py` exposes the LAN.) |
| **CRITICAL** | **PolicyEngine Bypassed by Non-Path Tools & List Arguments** | `backend/agent/executor.py:201-208` (`if not isinstance(val, str) or not val.strip(): continue` + `if expanded.startswith("/"): paths_to_check.append(expanded)`) | 1. **`terminal_session`**, **`docker_exec`**, **`package_manager`**, **`http_request`**, **`sqlite_query`**, and **`create_scheduled_job` (`shell`)** pass commands/URLs/SQL—not `/`-prefixed strings—so `paths_to_check` is empty and `PolicyEngine` never runs.<br>2. Even `cat ~/.ssh/id_rsa` inside `terminal_session` passes `command: "cat ~/.ssh/id_rsa"` (starts with `c`, not `/`), completely bypassing `denied_paths: ["~/.*"]`.<br>3. `CompressFilesTool` (`sources: [...]`) and `BatchPathsRequest` pass `list` values, which `Executor` skips via `isinstance(val, str)`. |
| **CRITICAL** | **Arbitrary File Overwrite via Zip-Slip / Tar-Slip** | `backend/tools/fileops_tools.py:168-175` (`zf.extractall(output_dir)` and `tf.extractall(output_dir)`) | Extracting an untrusted `.zip` or `.tar*` containing `../../.ssh/authorized_keys` or `../../.bashrc` writes outside `output_dir` with zero member path validation (`filter="data"` is not used on `tarfile`, nor prefix check on `zipfile`). |
| **HIGH** | **Unfiltered Secret Exfiltration via `env_vars` + `http_request` (SSRF & Egress)** | `backend/tools/terminal_tools.py:224-261` (`EnvVarsTool` dumps all `os.environ`), `backend/tools/plugin_tools.py:309-370` (`HTTPRequestTool` has no URL/IP/domain guard) | Unlike `system_routes.py:265-270` (which filters env vars by `safe_prefixes`), `EnvVarsTool` gives the LLM raw access to every secret (`OPENAI_API_KEY`, `AWS_*`, tokens) in `os.environ`. Combined with `HTTPRequestTool` (no SSRF block on `127.0.0.1`/`169.254.169.254` and no egress approval), prompt injection in a scraped web page or PDF can trigger secret exfiltration. |
| **HIGH** | **PolicyEngine Doesn't Protect Direct UI/API File Routes Uniformly & Leaks Denied Paths** | `backend/api/files_routes.py:140-228` (`browse_directory`, `advanced_search`, `search_by_content`, `search_documents`, `semantic_search`, `search_code` never call `_check_policy()`), `backend/tools/file_tools.py:154` (`SearchFilesTool` `rglob('*')`) | 1. Direct REST endpoints `/api/browse`, `/api/search*`, `/api/extract/*`, `/api/open` skip `_check_policy()`, allowing any local/LAN caller to browse `/etc` or `~/.ssh` even though `config.yaml` denies them.<br>2. Even through `Executor`, `search_files(path="~", pattern="**/*")` passes `~` (allowed), then `rglob('*')` traverses `~/.ssh` and `~/.gnupg` because `SearchFilesTool` never filters against `PolicyEngine` or skips dotfiles! |
| **HIGH** | **Frontend `permissionMode` (`allow_safe` / `allow_session`) Is Client-Side Only & Auto-Executes** | `frontend/alpine-components.js:137-150`, `backend/api/chat_routes.py` | Approval enforcement is purely a frontend `setTimeout(() => this.approve(taskId), 500)`. Worse, `Planner._validate_plan()` (`planner.py:243`) **only** auto-marks `delete_file` and `move_file` as `is_destructive=True`—meaning `terminal_session`, `secure_delete`, `edit_permissions`, `kill_process`, `docker_action(rm)`, `package_manager(remove)`, `git_push`, and `sqlite_query` can all be marked `is_destructive: false` by the LLM and **auto-executed without confirmation** under `"Auto-run safe"` mode! |
| **HIGH** | **Scheduler Bypasses Human Approval & PolicyEngine** | `backend/scheduler/scheduler.py:325-380`, `backend/tools/scheduler_tools.py:10-82` | `create_scheduled_job` lets the agent schedule arbitrary `shell` commands or autonomous `agent_task` jobs that run `Executor` unattended with zero approval and zero `PolicyEngine` checks on `shell` actions. |
| **HIGH** | **DOM XSS via Unescaped Filenames & Tool Payloads in UI** | `frontend/app.js:528-529` (`onclick="openFile('${escapedPath}')"`), `551` (`data:image/png;base64,${data.image_base64}`), `alpine-components.js:334` (`x-html="renderStepData(...)"`) | `renderStepData()` only escapes `\` and `'` in `escapedPath`, leaving `"` unescaped inside an `onclick="..."` double-quoted attribute! A malicious filename like `foo" onmouseover="alert(1).txt` or crafted web-scrape/tool data breaks out of HTML attributes inside the Electron/WebKit renderer. |
| **MEDIUM** | **Weakened Desktop Sandboxing & Unconditional WebKit Permissions** | `launch.sh:7` (`--no-sandbox`), `desktop/main.js:87` (`sandbox: false`), `desktop_app.py:157-159` (`request.allow()` on all `permission-request` signals) | Disabling Electron's renderer sandbox combined with `x-html` XSS risks turns any renderer XSS into elevated IPC abuse; `desktop_app.py` blindly allows every WebKit permission prompt without checking origin/type. |
| **MEDIUM** | **Permissive Default `allowed_paths: ["~"]` + `0.0.0.0` CORS Gap + Unquoted SQL PRAGMA** | `backend/config.yaml:12-13`, `backend/tools/plugin_tools.py:442` (`PRAGMA table_info({t})`), `backend/tools/fileops_tools.py:892` (`OrganizeByAITool` joins unsanitized LLM category into path) | Allowing all of `~` exposes user configs not starting with `.` (e.g., `~/Desktop`, `~/Documents`, `~/Projects`); `OrganizeByAITool` can move files outside target dir if LLM emits `../../` as a category name. |

---

## 7. UI / UX Audit

Evaluating AEGIS strictly from an end-user perspective against modern desktop application standards (Raycast, Warp, Jan, Cursor):

### What Works Well
- **Visual Design System (`frontend/styles.css`):** The "Obsidian-Glass" palette (`#090b10` canvas, `#6366f1` indigo + `#38bdf8` cyan accents, subtle borders, crisp monospace/sans typography) looks cohesive, calm, and intentional—avoiding the tacky neon sci-fi clutter suggested by the legacy J.A.R.V.I.S. comments.
- **Global Command Palette (`Ctrl+K`) & Native Window Chrome:** Custom frameless titlebar (`desktop/main.js`, `desktop_app.py`), `Ctrl+K` quick switcher with an instant *"Ask AEGIS: ..."* fallback (`frontend/app.js:117-130`), and live CPU/RAM/Disk/LLM vitals in the titlebar give it genuine desktop-app ergonomics.
- **Plan Transparency & Step Cards:** Rendering structured plan cards with numbered steps, destructive badges, execution duration, and an inline **Undo Actions** button (`index.html:257-348`) builds user trust before mutations occur.

### Critical UX & Product Friction
1. **Broken Onboarding & Identity Confusion:**
   - The `README.md` promises a *"startup mode selector (Hands-Free Voice / Manual Console)"* and `alpine-components.js:335-341` defines `Alpine.data("startupMode")`, **but it is not rendered anywhere in `index.html`**.
   - On first launch, a user sees *"AEGIS Workspace"* in the UI, *"JARVIS Notification"* in desktop alerts (`desktop_tools.py:246`), *"Boss, plan generated"* in voice output (`app.js:3453`), and *"Local Filesystem Agent"* in backend logs (`main.py:68`). The product lacks a clear, consistent identity.
2. **Every Prompt Feels Slow and Heavy (No Conversational Mode):**
   - Typing *"hi"* or *"explain what docker ps does"* triggers `"Reasoning & planning…"` -> streams raw JSON tokens into `.thinking-stream` -> renders an `EXECUTION PLAN` card -> waits for the user to click **Approve** (or runs 0 steps) -> runs `Synthesizer`. For non-action queries, this is ~5–15 seconds of ceremony for zero value.
3. **Raw JSON Token Streaming in Thinking Box (`index.html:368-370`):**
   - While planning, the UI dumps the last 260 characters of raw JSON syntax (`{"step_index": 0, "tool": ...`) into `.thinking-stream`. Regular users don't want to watch malformed partial JSON stream across their screen; they want clean status or human-readable reasoning/progress.
4. **13-View Feature Sprawl ("Swiss Army Knife Overload"):**
   - The left sidebar (`index.html:85-169`) exposes **13 top-level pages** (`Command`, `Explorer`, `Knowledge`, `Web Intel`, `Monitor`, `Terminal`, `Scheduler`, `Desktop`, `Plugins`, `Voice & Audio`, `History`, `Permissions`, `Settings`).
   - Several pages feel like thin developer test harnesses rather than polished user workflows: **Desktop Control** (`index.html:842-901`) is literally 4 cards dumping JSON into `<pre class="output-box">` (`List Windows` prints raw JSON instead of clickable window rows with Focus/Close buttons!); **Plugins** (`987-1085`) dumps raw `apt`/`pip` stdout into `<pre>`; **History** reloads tasks into the chat feed but doesn't seamlessly continue multi-turn conversations across restarts.
5. **Broken Live Voice UX in Desktop App:**
   - The prominent Voice button (`#voiceBtn`), Voice toggle (`#jarvisVoiceToggle`), and Hands-Free bar (`#jarvisVoiceHudStrip`) rely on `window.SpeechRecognition` (`app.js:427, 3540`), which fails offline and in Electron on Linux. Additionally, the voice command interceptor (`app.js:3595`) uses naive `.includes("execute")` / `.includes("approve")` substring matching on interim/final speech—meaning normal spoken sentences containing those words can accidentally trigger plan execution!
6. **Missing Polish & Accessibility Gaps:**
   - No keyboard-first chat navigation (e.g., `Up` arrow to recall last prompt, `Ctrl+Enter` to approve top pending plan, `Esc` to cancel active stream).
   - No **Cancel / Abort** button while a plan is thinking or a 60s tool step is running.
   - No confirmation modal on destructive UI actions like `SystemMonitor.killProcess()` or `Explorer.bulkTrash()`.
   - Native Electron file pickers (`native-only`) are hidden in browser mode, and custom `alert()` dialogs (`app.js:430, 484, 500`) still exist alongside `showToast()`.

---

## 8. Modernization Opportunities (Technology & Ecosystem Assessment)

| Technology / Pattern | What It Brings to AEGIS | Solves Existing Problem? | Complexity | Operational Overhead | Potential Drawbacks | Recommendation |
| :--- | :--- | :--- | :---: | :---: | :--- | :---: |
| **Intent Router + Iterative ReAct Tool Loop** | Separates fast conversational Q&A from tool execution; allows agent to observe tool output/errors and adapt next step instead of blind upfront JSON plans. | **Yes (Core Pain):** Fixes slow Q&A, brittle multi-step guesses, and inability to recover from failed commands. | Medium | Low (no new infra; uses existing `LLMClient`). | Multi-step loops need strict step budgets & approval gates so local models don't loop infinitely. | **ADOPT (P0)** |
| **Dynamic Tool Retrieval / Tiered Tool Loading** | Injects only top-K relevant tools (~10–15 tools, ~1K tokens) via intent/BM25/embedding routing instead of all 103 tools (~7,827 tokens). | **Yes:** Directly fixes 8K context-window overflow and multi-second prompt prefill latency on 4B–27B local models. | Low–Medium | Low | Risk of missing an edge-case tool if router threshold is too tight (mitigate with fallback `"request_more_tools"` meta-tool). | **ADOPT (P0)** |
| **Model Context Protocol (MCP) Client (`modelcontextprotocol/python-sdk`)** | Standardizes external tool plugins (`stdio` / Streamable HTTP) for GitHub, Slack, Postgres, Calendar, Browser, etc., without editing Python core. | **Yes:** Solves hardcoded 103-tool coupling and opens community ecosystem. | Medium | Low–Medium (spawns local stdio MCP child processes). | MCP server processes need lifecycle cleanup & per-server policy/permission scoping. | **ADOPT (P1)** |
| **Native Function Calling (`tools` API) + Structured Outputs** | Uses OpenAI-compatible `tools` / `tool_choice` where supported by LM Studio/Ollama, falling back to JSON repair only for legacy models. | **Yes:** Reduces JSON syntax failures and eliminates brittle custom `{{step_N}}` placeholder escaping. | Medium | Low | Not all small local GGUF templates handle `tools` cleanly—must retain JSON fallback. | **ADOPT (P1)** |
| **Local Vector Embeddings + Hybrid RAG (`fastembed` / `sqlite-vec` or Ollama embeddings)** | True semantic retrieval across Knowledge Base notes, documents, and codebases in <100ms instead of keyword + LLM-rerank hacks. | **Yes:** Replaces naive `SemanticSearchTool` (which currently fails when concepts don't share filename keywords) and connects KB to agent. | Medium | Low–Medium (100–300MB ONNX/embedding model on disk). | Indexing document contents takes initial CPU/disk budget; must exclude `node_modules`/caches/binaries. | **ADOPT (P1)** |
| **Streaming Local Voice Pipeline (`webrtcvad`/Silero VAD + `faster-whisper` + Piper Neural TTS `OHF-Voice/piper1-gpl`)** | Genuine 100% offline live microphone STT and fast natural neural TTS over `/ws/voice`, working inside Electron on Linux. | **Yes:** Replaces broken `webkitSpeechRecognition` and robotic `pyttsx3`/`espeak`. | Medium–High | Medium (Piper ONNX voice ~60MB + Whisper int8 model ~150MB). | Continuous mic capture raises privacy/CPU concerns if always-on without clear mute/VAD gating. | **ADOPT (P1)** (Keep wake-word optional) |
| **OS-Level Sandboxing (`bubblewrap` / `firejail` / Landlock)** | Wraps untrusted shell/script/archive execution inside kernel-enforced filesystem/network namespaces instead of trusting Python regexes. | **Yes:** Closes `terminal_session` & `scheduler` `PolicyEngine` bypasses at the OS boundary. | Medium | Low on Linux (`bwrap` is lightweight, rootless). | Linux-specific (macOS needs `sandbox-exec`/Seatbelt; Windows needs Job Objects/containers). | **ADOPT (P0/P1)** |
| **Event-Driven Automation Bus (`watchdog` + system thresholds)** | Emits internal async events (`file.created`, `disk.high`, `git.dirty`, `job.completed`) consumed by Scheduler triggers & UI WebSocket push. | **Yes:** Replaces 3s/30s UI polling and enables proactive rules without cron-only polling. | Medium | Low | Needs debounce/rate-limiting so `watchdog` bursts don't flood the LLM. | **ADOPT (P1)** |
| **Cross-Platform Desktop Shell Consolidation (Electron OR Tauri vs. Dual Electron+GTK)** | Pick ONE desktop shell (keep Electron with Tray + `globalShortcut` + Spotlight window, OR migrate shell to Tauri later) and drop `desktop_app.py`. | **Yes:** Removes duplicate maintenance and enables tray/global hotkey/multi-window Spotlight HUD. | Low (keep Electron, remove `desktop_app.py`) | Low | Keeping Electron has ~150MB RAM footprint, but rewriting to Tauri now yields low product ROI compared to fixing core agent/security. | **ADOPT (Consolidate on Electron now; POSTPONE Tauri)** |
| **Modern Bundled Frontend Framework (React/Svelte/Vite migration)** | Replaces the 3,771-line `app.js` + `index.html` hybrid with typed components, virtualized tables, and clean state. | **Partially:** Improves maintainability, though finishing Alpine.js migration is much cheaper short-term. | High | Medium (adds Node build pipeline). | Big-bang UI rewrite stalls product velocity for weeks. | **POSTPONE** (Finish Alpine component extraction first; migrate to Svelte/Vite only at v2) |
| **Cloud / Telemetry SaaS Analytics** | Remote crash/usage telemetry. | **No** (Directly violates AEGIS's core "100% offline, no data leaves your machine" promise). | Low | Medium | Destroys user trust if enabled without explicit opt-in; instead use **local** structured JSONL logs + SQLite metrics. | **REJECT** (Use local-only observability) |

---

## 9. Competitive & Open-Source Benchmarking

To benchmark realistically, AEGIS is compared against active, technically relevant open-source projects in the local AI / OS agent space rather than mega-corp cloud suites:

1. **Open Interpreter (`openinterpreter/openinterpreter` & `openinterpreter/interpreter-workstation`)**
   - *What it does:* Local OS/coding agent with terminal, desktop workstation UI (`interpreter-workstation`), native OS sandboxing, `AGENTS.md` / `.agents/skills` portability, and a "Harness Emulation Layer" that adapts prompts/tool schemas to what local open models were trained on.
   - *Lesson for AEGIS:* AEGIS beats Open Interpreter's CLI on visual OS dashboards (Explorer, System Monitor, KB, Scheduler), **but** trails badly on adaptive ReAct execution, OS sandboxing (`read-only`/`workspace` modes), and local-model harness tuning.
2. **Goose by Block (`aaif-goose/goose`)**
   - *URL:* [github.com/aaif-goose/goose](https://github.com/aaif-goose/goose) | Docs: [block.github.io/goose](https://block.github.io/goose/)
   - *What it does:* Local-first desktop + CLI AI agent built natively around **Model Context Protocol (MCP)** extensions, developer-friendly tool approvals, and recipe/workflow sharing.
   - *Lesson for AEGIS:* Instead of hand-writing 103 bespoke Python tools (`plugin_tools.py`, `git_tools.py`, etc.), adopting MCP as the extension bus lets AEGIS tap hundreds of existing MCP servers while keeping AEGIS's superior desktop UI & local privacy focus.
3. **Leon (`leon-ai/leon`)**
   - *URL:* [github.com/leon-ai/leon](https://github.com/leon-ai/leon)
   - *What it does:* MIT-licensed, privacy-first personal assistant (Node + Python) with offline STT/TTS, modular skills, and a 2.0 `develop` rewrite moving from static intents to tools, layered context/memory, and smart/controlled/agent execution modes.
   - *Lesson for AEGIS:* Leon's evolution mirrors AEGIS's exact inflection point—moving from rigid intent routing to layered memory + adaptive tool execution + true offline voice.
4. **Jan (`janhq/jan`) & Open WebUI (`open-webui/open-webui`)**
   - *URLs:* [github.com/janhq/jan](https://github.com/janhq/jan) · [github.com/open-webui/open-webui](https://github.com/open-webui/open-webui)
   - *What they do:* Jan delivers a polished offline-first desktop AI app with MCP integration and zero-setup local model management; Open WebUI provides FastAPI + Svelte UI, multi-model routing, and hybrid RAG (Chroma/Qdrant + document chunking) + Python pipeline plugins.
   - *Lesson for AEGIS:* AEGIS differentiates by controlling the *local OS* (files, PTY, windows, scheduler), not just chatting—but should borrow Open WebUI's multi-model profile routing & RAG chunking and Jan's desktop polish.
5. **Piper Neural TTS (`OHF-Voice/piper1-gpl`)**
   - *URL:* [github.com/OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl)
   - *What it does:* Fast, 100% local ONNX neural TTS (`pip install piper-tts`) used by Home Assistant.

### Benchmarking Synthesis: Adopt vs. Adapt vs. Avoid

| Category | Specific Capabilities | Rationale |
| :--- | :--- | :--- |
| **Worth Adopting** | - **MCP Client Support** (Goose, Jan)<br>- **OS Sandboxing via `bubblewrap`/permission tiers** (Open Interpreter)<br>- **Piper Neural TTS + Local Live Whisper** (Piper, Leon)<br>- **Multi-Model Routing** (fast/planner/vision/embed profiles — Open WebUI)<br>- **Local Vector RAG** (`fastembed` / `sqlite-vec`) | Solves AEGIS's biggest real-world gaps (extensibility, shell safety, broken offline voice, 8K context limits, weak semantic search) with minimal architectural friction. |
| **Worth Adapting** | - **Harness / Prompt Profiles per Model Family** (Open Interpreter): tailor tool formatting for Gemma/Qwen/Llama vs. native OpenAI tool-calling.<br>- **Actionable Approval Diffs & Risk Badges** (Cursor/Goose): show exact shell command risk tier or file diff before execution.<br>- **Layered Memory + Recipes/Macros** (Leon, Goose): turn successful plans into 1-click repeatable workflows. | Adapts best-in-class agent UX to AEGIS's existing `Plan -> Approve -> Execute` trust model without copying heavy enterprise abstractions. |
| **Unnecessary Complexity (Avoid)** | - **Bundling a C++/llama.cpp Inference Runtime Inside AEGIS** (Jan): LM Studio and Ollama already solve GGUF management well.<br>- **PostgreSQL/Redis/Kubernetes Multi-Tenant RBAC** (Open WebUI): AEGIS is a single-user local desktop assistant.<br>- **Rust Rewrite of Core Runtime** (Open Interpreter v2): premature and stalls product progress. | Adding embedded model engines, multi-user enterprise DBs, or a Rust rewrite would bury a solo/small team in maintenance unrelated to AEGIS's desktop-OS differentiator. |

---

## 10. Product & Technical Improvement Opportunities (18 Concrete Ideas)

Each opportunity below is tagged as **`[Code-Justified]`** (directly derived from observed codebase gaps/limitations) or **`[Speculative]`** (creative product expansion beyond current scope).

| # | Category | Basis | Idea | Problem | User Value | Technical Approach | Dependencies | Complexity | Impact | Priority |
| :-: | :--- | :---: | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :---: |
| **1** | **Core Functionality** | `[Code-Justified]` | **Dual-Mode Intent Router + Iterative ReAct Execution Loop** | `Planner.create_plan()` forces every query into an upfront JSON plan + approval + 2nd LLM synthesis (`chat_routes.py`, `planner.py`). | Instant streaming answers for questions; automatic recovery when step 1 outputs unexpected paths/errors. | Add lightweight intent classifier (`chat` vs. `act`); stream direct answers for `chat`; wrap `Executor` in a bounded `observe -> reason -> act` loop with per-tier approval gates. | `planner.py`, `executor.py`, `chat_routes.py`, `alpine-components.js` | High | High | **P0** |
| **2** | **Core Functionality** | `[Code-Justified]` | **Dynamic Tool Retrieval (Top-K Tool Injection)** | `ToolRegistry.get_tools_for_prompt()` injects 31,309 chars (~7,827 tokens) of all 103 tools on every call (`tools/base.py:90`). | 3–5× faster local LLM response times; stops overflowing 8K context windows on 4B–14B models. | Group tools into ~12 domains (`files`, `search`, `git`, `docker`, `desktop`, `voice`, etc.); score query + keyword/BM25 match to inject top 10–15 tools + a `discover_tools` meta-tool. | `tools/base.py`, `planner.py` | Low | High | **P0** |
| **3** | **Infrastructure** | `[Code-Justified]` | **Capability-Based Policy & `bubblewrap` Shell Sandbox** | `Executor` skips `PolicyEngine` for non-`/` args (`terminal_session`, `http_request`, `docker_exec`, lists) (`executor.py:201`). | Prevents accidental/injected `rm -rf`, `.ssh` leaks, or SSRF; makes `"Auto-run safe"` genuinely safe. | Assign every `Tool` a `risk_tier` (`READ_ONLY`, `WRITE_REVERSIBLE`, `SYSTEM_MUTATION`, `NETWORK_EGRESS`, `DESTRUCTIVE`); enforce backend approval state; run `terminal_session` inside `bwrap` ro-bind/tmpfs/denied-path mounts. | `permissions/policy.py`, `executor.py`, `tools/base.py`, `terminal_tools.py`, `scheduler.py` | Medium | High | **P0** |
| **4** | **Infrastructure** | `[Code-Justified]` | **Token-Authenticated Localhost Server & Secure Bindings** | `config.yaml:27` binds `0.0.0.0:8000` with zero auth on `/ws/terminal` and `/api/fileop/*`. | Stops any LAN user from opening a bash PTY or deleting files on the user's machine. | Default `config.yaml` `host: "127.0.0.1"`; generate a per-run random bearer token passed via Electron env/IPC when LAN mode is explicitly enabled; require token on REST + WS. | `config.yaml`, `main.py`, `desktop/main.js`, `api/*.py` | Low | High | **P0** |
| **5** | **Core Functionality** | `[Code-Justified]` | **True Offline Live Voice Pipeline (WebSocket Audio -> Whisper + Piper)** | Live mic/Hands-Free uses Chromium `webkitSpeechRecognition` (`app.js:427, 3540`), which fails offline and in Electron. | Hands-free voice actually works 100% offline inside Electron with natural neural speech. | Stream 16kHz PCM/WebM chunks over `/ws/voice`; run Silero/webrtcvad + `faster-whisper`; synthesize replies with `piper-tts` streamed back as audio buffers with barge-in cancel. | `voice_routes.py`, `voice_tools.py`, `frontend/app.js` | High | High | **P1** |
| **6** | **AI Integration** | `[Code-Justified]` | **Multi-Model Profiles + Real Multimodal Vision Tooling** | Single global `model` (`llm/client.py`); `DescribeImageTool` ignores `llm_client` (`image_understanding_tools.py:129`). | Fast tiny models handle routing/summaries while vision models actually read screenshots/diagrams/charts. | Configure `fast_model`, `planner_model`, `vision_model`, `embed_model` in `config.yaml`; send `image_to_base64()` via OpenAI `image_url` payloads to `vision_model` with OCR fallback. | `llm/client.py`, `image_understanding_tools.py`, `system_routes.py` | Medium | High | **P1** |
| **7** | **AI Integration** | `[Code-Justified]` | **Wire Knowledge Base & Memory Tools + Hybrid Local Vector RAG** | `kb.py` and `memory_store.py` are isolated from the agent (`main.py` registers 0 KB/Memory tools); `semantic_search` lacks embeddings. | Agent remembers user facts (*"staging IP is 10.0.1.5"*), cites personal wiki notes, and finds docs by meaning in <100ms. | Register `kb_*` & `memory_*` tools; embed KB notes & `~/Documents` chunks via `fastembed` (or Ollama embed endpoint) into SQLite `sqlite-vec` alongside FTS5 BM25. | `knowledge/kb.py`, `memory/memory_store.py`, `search_tools.py`, `indexing/` | Medium | High | **P1** |
| **8** | **Differentiation** | `[Speculative]` | **Active Screen & Workspace Context ("Ask About What I'm Looking At")** | Agent has zero awareness of the user's active app, terminal error, or selected text unless explicitly typed. | Press hotkey while staring at a stack trace or PDF and say *"Fix this error"* or *"Summarize this page"*. | Combine `get_active_window`, X11/Wayland primary selection (`xclip -o -selection primary`), active window screenshot (`take_screenshot`), and `vision_model`/OCR into one context attachment. | `desktop_tools.py`, `desktop/main.js`, `chat_routes.py` | Medium | High | **P1** |
| **9** | **Automation** | `[Code-Justified]` | **Event-Driven Automation Triggers (Watchdog + System Thresholds)** | `scheduler.py` only supports time-based (`cron`, `interval`, `datetime`) and `manual` triggers. | True proactive OS automation: auto-file downloaded invoices, alert on disk >90%, auto-summarize new recordings. | Connect `IndexerService`'s `watchdog` stream and `SystemMetricsTool` thresholds to an internal async event bus feeding `SchedulerService` triggers with debounce + quiet hours. | `scheduler/scheduler.py`, `indexing/indexer.py`, `system_tools.py` | Medium | Medium | **P1** |
| **10** | **Extensibility** | `[Code-Justified]` | **Model Context Protocol (MCP) Client Integration** | All 103 tools are hardcoded Python classes in `backend/tools/`; zero external plugin loading (`main.py:75`). | Users can attach community MCP servers (GitHub, Postgres, Slack, Playwright, Google Calendar) via UI/JSON without touching Python. | Add `backend/mcp/client_manager.py` using `modelcontextprotocol/python-sdk` (`stdio` + SSE); dynamically wrap discovered MCP tools as `Tool` instances with explicit risk tiers in `ToolRegistry`. | `tools/base.py`, `main.py`, `plugins_routes.py`, `config.yaml` | Medium | High | **P1** |
| **11** | **Advanced Functionality** | `[Speculative]` | **System Tray + Global Hotkey Floating Spotlight Launcher** | Closing Electron kills the backend (`desktop/main.js:189`); quick commands require opening a `1380×860` dashboard. | Summon a sleek Spotlight command/voice pill from any app via `Ctrl+Shift+Space`; scheduler runs 24/7 in tray. | Add Electron `Tray`, minimize-to-tray preference, `globalShortcut`, and a compact frameless second `BrowserWindow` (`560×420`) wired to the same `/ws` backend. | `desktop/main.js`, `frontend/` | Medium | High | **P1** |
| **12** | **Advanced Functionality** | `[Code-Justified]` | **Targeted Code/File Diff Editing (`patch_file`) & Approval Diff Preview** | Only `create_file` exists (`fileops_tools.py:33`, fails if file exists); no line-level or search-replace edit tool. | Safely edit config files, scripts, and source code with a visual red/green diff in the approval card. | Implement `patch_file` (exact search/replace block + unified diff generation + automatic backup in `undo_log`) and render diff hunks inside the chat plan card. | `fileops_tools.py`, `executor.py`, `index.html` | Low | Medium | **P2** |
| **13** | **Developer Experience** | `[Code-Justified]` | **Execution Trace Inspector, Live Step Dry-Run & Plan Replay** | When a multi-step plan fails or mis-chains `{{step_0}}`, users can only inspect a coarse status summary (`history`). | Developers and power users can inspect exact LLM prompts, raw tool payloads, token counts, and edit/re-run failed steps. | Store prompt/response tokens, latency, and step args/outputs per `executions` row; expose an expandable "Trace" drawer in Chat/History and a "Re-run from step N" endpoint. | `database/models.py`, `planner.py`, `executor.py`, `chat_routes.py` | Low | Medium | **P2** |
| **14** | **Automation** | `[Speculative]` | **Plan-to-Macro Recorder ("Save Successful Plan as 1-Click Workflow")** | Users must re-type complex multi-step directives or manually write raw Scheduler cron JSON. | Turn any successful multi-step chat plan into a reusable parameterized shortcut (Cmd Palette, button, or scheduled job). | Add `workflows` table storing parameterized step templates (`{{input.dir}}`); expose in `Ctrl+K` Command Palette and Scheduler `action_type: "workflow"`. | `database/models.py`, `scheduler.py`, `frontend/app.js` | Low | Medium | **P2** |
| **15** | **Core Functionality** | `[Code-Justified]` | **Expanded Transactional Undo (Snapshots for Batch Ops & Deletes)** | `undo_log` (`executor.py:29-55`) only covers 5 single-file tools; `batch_move`, `organize_*`, `delete_file`, `delete_duplicates` are irreversible. | Eliminates fear of letting AI organize or clean up important folders. | Auto-route `delete_file`/`delete_duplicates` through `trash_file` (with restore metadata), record array inverse moves for `batch_move`/`organize_*`, and add pre-edit file backups. | `executor.py`, `fileops_tools.py`, `file_tools.py` | Medium | High | **P1** |
| **16** | **Advanced Functionality** | `[Speculative]` | **Sandboxed Playwright Browser Automation (`web_browse`)** | `web_tools.py` only uses static BeautifulSoup HTML fetch, failing on JS-rendered SPAs, dashboards, or authenticated pages. | Automate web research on JS apps, capture rendered page screenshots, or monitor dashboards locally. | Add optional Playwright worker tool (`web_browse`, `web_extract_dom`, `web_screenshot`) using isolated ephemeral contexts and strict approval before form submits/POSTs. | `web_tools.py`, `web_routes.py` | Medium | Medium | **P2** |
| **17** | **Infrastructure** | `[Code-Justified]` | **Async Non-Blocking Tool Runtime & Event-Driven UI Telemetry** | Tools run sync `subprocess`/`os.walk`/`pytesseract` on the event loop; UI polls `/api/system/metrics` (3s) & `/api/tasks?limit=1000` (30s). | Eliminates UI/WS freezes during scans/OCR and drops idle CPU/battery usage near zero. | Enforce `asyncio.to_thread()` or `asyncio.create_subprocess_exec` across all tools; replace `/api/tasks?limit=1000` polling with `/api/stats/summary` + WebSocket server push. | `tools/*.py`, `system_routes.py`, `frontend/app.js` | Medium | High | **P0** |
| **18** | **Differentiation** | `[Speculative]` | **Local Hardware, Audio, Media & Power Control Suite** | AEGIS is positioned as an OS assistant but cannot mute audio, pause media, dim brightness, toggle Wi-Fi/BT, or check battery. | Delivers genuine "OS Assistant" utility (*"Mute audio, dim screen to 40%, and pause Spotify"*). | Wrap standard Linux user-space CLIs (`wpctl`/`pactl`, `playerctl`, `brightnessctl`, `nmcli`, `bluetoothctl`, `upower`) with graceful fallback checks and confirmation tiers for lock/suspend. | New `backend/tools/hardware_tools.py`, `desktop_routes.py` | Low | Medium | **P2** |

---

## 11. Technical Debt Register

| ID | Severity | Area | Exact Location | Description of Debt | Impact |
| :-: | :---: | :--- | :--- | :--- | :--- |
| **TD-01** | **Critical** | Security / Auth | `backend/config.yaml:27`, `backend/main.py:274` | `server.host` defaults to `0.0.0.0` with zero authentication on PTY, file delete, and SQL endpoints. | LAN RCE & full filesystem compromise when started via `python main.py`. |
| **TD-02** | **Critical** | Security / Policy | `backend/agent/executor.py:201-208` | Policy check only inspects string args starting with `/`, skipping `list` args and shell/HTTP/Docker/SQL tools. | Complete bypass of `denied_paths` and write protections. |
| **TD-03** | **Critical** | Security / Files | `backend/tools/fileops_tools.py:168-175` | `ExtractArchiveTool` calls `zipfile.extractall()` / `tarfile.extractall()` with no path traversal validation. | Zip-Slip / Tar-Slip arbitrary file overwrite. |
| **TD-04** | **High** | Reliability | `backend/scheduler/scheduler.py:252-267` | `_tick()` spawns `_run_job()` every 10s without claiming a lock or advancing `next_run` first. | Duplicate concurrent execution for any job lasting >10s. |
| **TD-05** | **High** | Broken Feature | `backend/tools/security_tools.py:516-540` | `ViewAuditLogTool` queries `tool_name` and `files_affected` on `tasks` table where those columns don't exist. | Runtime `OperationalError` whenever filtering audit logs. |
| **TD-06** | **High** | Performance / UX | `backend/tools/base.py:90`, `backend/agent/planner.py:129` | Injects all 103 tools (31,309 chars / ~7,827 tokens) into system prompt on every request. | Slow inference & context overflow on local 4B–14B models. |
| **TD-07** | **High** | Performance | `backend/main.py:161`, `backend/indexing/indexer.py:106` | Rebuilds full `~` FTS5 index (122 MB DB+WAL) on every boot, deletes table up front, `_cancel_requested` unused, `IndexStore._conn` never closed. | Slow startup, 25s test suite runs, empty searches during rebuild, shutdown hang. |
| **TD-08** | **High** | Performance | `backend/tools/*.py` (file, git, extraction, security, terminal, search, dup) | Blocking sync I/O and `subprocess.run` directly inside `async def execute()`. | Freezes FastAPI event loop & WebSocket streams during heavy operations. |
| **TD-09** | **High** | Security / XSS | `frontend/app.js:528-529, 551` | Unescaped `"` inside `onclick="openFile('${escapedPath}')"` and raw `data.image_base64` via `x-html`. | DOM XSS inside Electron/WebKit from crafted filenames/tool data. |
| **TD-10** | **High** | Persistence | `backend/api/system_routes.py:54-59, 119-125` | LLM settings (`PUT /api/settings/llm`) and tool toggles (`POST /api/tools/*/toggle`) are in-memory only. | User configuration silently lost on every restart. |
| **TD-11** | **Medium** | Resource Leak | `backend/terminal/pty_session.py:87-98` | `PtySession.close()` sends `SIGTERM` without `os.waitpid()`. | `<defunct>` zombie shell processes accumulate per closed terminal. |
| **TD-12** | **Medium** | Architecture | `frontend/app.js` (3,771 lines) + `alpine-components.js` | Hybrid Alpine/Vanilla DOM architecture, 3s global metrics polling, 30s `/api/tasks?limit=1000` polling, dead `#bgCanvas`/`#globeCanvas` code. | High maintenance cost, wasted CPU/battery, stale DOM couplings. |
| **TD-13** | **Medium** | Dead / Broken Code | `image_understanding_tools.py:129,294`, `desktop_tools.py:380`, `index.html` | `DetectObjectsTool` stub, `DescribeImageTool` skips LLM, `wmctrl` minimize uses `remove,shaded`, `startupMode` missing from HTML, `test-scroll.html` present. | Misleading tool registry and broken UI promises. |
| **TD-14** | **Medium** | Duplication / Hygiene | `desktop/main.js` vs `desktop_app.py`, `setup.sh:56`, `verify_fixes.sh:9`, `requirements.txt` | Two desktop shells; `~/.jarvis/knowledge_base` vs `backend/data/knowledge_base`; `_format_size` duplicated 4×; `pytest` missing from `requirements.txt`. | Confusing contributor/user setup and broken verification scripts. |
| **TD-15** | **Medium** | Correctness / Crypto | `backend/tools/security_tools.py:315,350`, `search_tools.py:947` | `EncryptFileTool` claims AES-256 while using Fernet (AES-128-CBC) & buffers entire file in RAM; `SearchCodeTool` duplicates `"rust"` dict key. | Misrepresented cryptographic guarantee, OOM on large files, silent `.rlib` drop. |

---

## 12. Prioritized Modernization Roadmap

### Phase A: Immediate Fixes (Days 1–3 — Security, Critical Bugs & Hygiene)
1. **Lock Down Network & Auth Defaults:**
   - *Change:* Set `server.host: "127.0.0.1"` in `backend/config.yaml`; add per-session bearer token middleware (required if non-loopback) protecting `/api/*`, `/ws`, `/ws/terminal`.
   - *Files:* `backend/config.yaml`, `backend/main.py`, `desktop/main.js`, `frontend/app.js`, `frontend/alpine-components.js`.
   - *Verification:* Verify `curl http://127.0.0.1:8000/api/tasks` without token returns `401` when auth is enabled; Electron passes token cleanly. *Breaking change:* External LAN clients without token are rejected (intended).
2. **Close Critical Policy, Zip-Slip, Env-Leak & XSS Holes:**
   - *Change:* Enforce `_check_policy` across all `files_routes.py` endpoints; recursively inspect list/dict path args in `Executor`; validate archive member paths in `ExtractArchiveTool` (`tarfile(..., filter="data")` + `realpath` prefix check for zip); filter `EnvVarsTool` with `safe_prefixes` (matching `system_routes.py`); remove inline `onclick="openFile('${escapedPath}')"` in `app.js:529` in favor of `data-path` + event delegation; sanitize `OrganizeByAITool` category names.
   - *Files:* `backend/agent/executor.py`, `backend/api/files_routes.py`, `backend/tools/fileops_tools.py`, `backend/tools/terminal_tools.py`, `frontend/app.js`.
   - *Verification:* Unit tests for Zip-Slip (`../../evil`), list-arg policy denial, `EnvVarsTool` secret redaction, and quote-containing filenames. *Breaking change:* `env_vars` no longer exposes secrets like `*_KEY`/`*_TOKEN` by default.
3. **Fix Broken/Misleading Code & Scheduler Race:**
   - *Change:* Fix `SchedulerService._tick()` to atomically mark a job `in_flight` / advance `next_run` before spawning `_run_job()`, and route `shell`/`agent_task` through `PolicyEngine`; fix `ViewAuditLogTool` to query `executions` joined with `tasks`; add `os.waitpid` reaping in `PtySession.close()`; fix `WindowActionTool` minimize (`xdotool windowminimize`); remove/disable stub `DetectObjectsTool` and `frontend/test-scroll.html`.
   - *Files:* `backend/scheduler/scheduler.py`, `backend/tools/security_tools.py`, `backend/terminal/pty_session.py`, `backend/tools/desktop_tools.py`.
   - *Verification:* Regression tests for slow (>10s) scheduler job non-duplication, `view_audit_log(tool_name=...)`, and zero `<defunct>` processes after PTY close.

### Phase B: Short-Term Improvements (Weeks 1–2 — Speed, Persistence & Stability)
1. **Unblock the Event Loop & Fix Startup Indexing:**
   - *Change:* Wrap all sync file/subprocess/OCR/crypto/git tool bodies in `asyncio.to_thread()` or `asyncio.create_subprocess_exec()`; move `IndexerService` default roots from `~` to explicit user folders (`~/Documents`, `~/Downloads`, `~/Desktop`, `~/Projects`) and only rebuild on startup if `index_meta` is missing or stale (>24h), using atomic table swap or incremental sync instead of `DELETE FROM file_index`; wire `_cancel_requested` and `await index_store.close()` on shutdown; isolate DB paths properly in `test_audit_fixes.py`.
   - *Files:* `backend/main.py`, `backend/indexing/indexer.py`, `backend/indexing/index_store.py`, `backend/tools/*.py`, `backend/tests/test_audit_fixes.py`.
   - *Success Metric:* Cold startup <1.5s; `test_audit_fixes.py` runtime drops from 25.1s to <2s; WebSocket `/ws` stays responsive during 5GB hash/OCR jobs.
2. **Persist Settings & Tool Toggles + Pool HTTP Client:**
   - *Change:* Persist `PUT /api/settings/llm` to `config.yaml` (or SQLite `settings` table) and `ToolRegistry` disabled tools to SQLite; share a singleton `httpx.AsyncClient` in `LLMClient`; extract shared `_format_size` and safe directory walker into `backend/tools/common.py`.
   - *Files:* `backend/api/system_routes.py`, `backend/llm/client.py`, `backend/tools/base.py`, `backend/tools/common.py`.
3. **Stop Wasteful UI Polling & Reduce Prompt Token Overhead (Phase 1):**
   - *Change:* Replace `/api/tasks?limit=1000` 30s polling with a lightweight `/api/stats/summary` endpoint; pause `SystemMonitor.fetchMetrics()` unless Monitor page is active or push deltas every 5–10s via `/ws`; implement domain-based **Tool Retrieval** in `ToolRegistry`/`Planner` to shrink tool prompt from ~7,827 tokens to ~1,200 tokens.
   - *Files:* `backend/api/system_routes.py`, `backend/tools/base.py`, `backend/agent/planner.py`, `frontend/app.js`.
   - *Success Metric:* Planner prompt tokens reduced by >75%; idle CPU near 0%.

### Phase C: Medium-Term Improvements (Weeks 3–6 — Core Agent & Offline UX Leap)
1. **Dual-Mode Conversational + ReAct Execution Engine + Backend Risk Tiers:**
   - *Change:* Add intent router (`direct_chat` vs. `agent_loop`), streaming natural language answers for non-tool queries, iterative `think -> tool -> observe` execution with per-tool `risk_tier` enforced on the backend (`ask_each`, `allow_safe`, `allow_session`), and `patch_file` with diff previews.
   - *Files:* `backend/agent/planner.py`, `backend/agent/executor.py`, `backend/agent/synthesizer.py`, `backend/api/chat_routes.py`, `frontend/alpine-components.js`.
   - *Migration Risk:* Moderate—requires updating `/ws` event schema (`chat_token`, `tool_call`, `approval_required`, `tool_result`) while keeping REST compatibility.
2. **True Offline Live Voice & Vision Integration:**
   - *Change:* Replace `webkitSpeechRecognition` with `/ws/voice` PCM streaming -> Silero VAD -> `faster-whisper` + `piper-tts` audio playback; wire `DescribeImageTool` to multimodal `vision_model` profile via `image_to_base64()`.
   - *Files:* `backend/api/voice_routes.py`, `backend/tools/voice_tools.py`, `backend/tools/image_understanding_tools.py`, `backend/llm/client.py`, `frontend/app.js`.
3. **Connect Knowledge Base, Memory & Local Vector RAG:**
   - *Change:* Register `kb_*` and `memory_*` tools; add chunked `fastembed` + `sqlite-vec` hybrid index over KB notes and documents; support multi-model profiles (`fast`, `planner`, `vision`, `embed`).
   - *Files:* `backend/knowledge/kb.py`, `backend/memory/memory_store.py`, `backend/tools/kb_tools.py`, `backend/tools/search_tools.py`.
4. **Consolidate Desktop Shell & Finish Frontend Migration:**
   - *Change:* Deprecate `desktop_app.py` (keep Electron as canonical shell); add Electron System Tray, minimize-to-tray daemon mode, `globalShortcut` (`Ctrl+Shift+Space`), and Spotlight HUD window; finish migrating remaining `app.js` panels into clean modular Alpine components and delete dead code (`#bgCanvas`, `#globeCanvas`, `startupMode` mismatch, `test-scroll.html`).
   - *Files:* `desktop/main.js`, `desktop_app.py` (remove), `frontend/app.js`, `frontend/alpine-components.js`, `frontend/index.html`.

### Phase D: Long-Term Direction (Months 2–4 — Ecosystem & Differentiation)
1. **MCP Client & Sandboxed Extensions:** Integrate `modelcontextprotocol/python-sdk` so users can plug in external `stdio`/HTTP MCP servers with scoped permissions, plus `bubblewrap` OS-level sandboxing for shell/MCP subprocesses.
2. **Event-Driven Proactive Engine & Parameterized Workflows:** Upgrade `SchedulerService` to react to `watchdog` filesystem events, system thresholds, and webhook triggers; allow saving any verified multi-step plan as a reusable 1-click macro.
3. **Active Workspace Context & Cross-Platform Parity:** Capture active window/selection/error context via hotkey, add Linux hardware/media controls (`wpctl`, `playerctl`, `brightnessctl`, `nmcli`), and abstract OS adapters (Wayland `grim`/`wlrctl`, macOS/Windows backends).

---

## 13. Critical Decisions You Should Reconsider (Challenging the Product)

### 1. What is fundamentally wrong with the current application?
It tries to be a **13-tab OS control panel + J.A.R.V.I.S. voice clone + autonomous agent** before nailing the **core agent loop and security model**. Almost every subsystem is ~70% complete: the agent can't have a normal conversation or recover from a failed step; the "offline" live voice relies on Google's online Web Speech API; the "unbypassable" policy engine is trivially bypassed by shell/HTTP/list args; and the most valuable personal context stores (`KnowledgeBase` and `MemoryStore`) aren't even wired to the agent as tools.

### 2. Which architectural decisions would you reverse if starting from scratch?
1. **Upfront All-at-Once JSON Planning (`Planner -> Execute All -> Synthesizer`):** Replace from day one with an **intent router + iterative ReAct loop** (plus native tool-calling where supported), pausing only on risky mutations.
2. **Dumping All 103 Tool Schemas Into Every Prompt:** Injecting ~7,827 tokens of tool docs makes small local models slow and error-prone. Start with domain-scoped tool retrieval (10–15 tools max per turn).
3. **Path-Prefix String Inspection as "Security" (`Executor`):** Checking `isinstance(val, str) and val.startswith("/")` creates a false sense of security. Security must be **capability-based** (every tool declares risk tier + resource types) backed by an OS sandbox (`bubblewrap`) for shell execution and token auth on localhost.
4. **Imperative Vanilla JS Monolith + No-Build Hybrid (`app.js` 3,771 lines):** Maintain one clean reactive pattern across the whole UI rather than mixing `alpine-components.js` with `innerHTML` string interpolation and `onclick="..."` globals.
5. **Running a Full `~` FTS5 Re-Walk on Every Boot:** Indexing should be explicit/incremental on user-chosen directories, never wiping and re-walking the entire home directory on startup.

### 3. Which existing features are unnecessary or poorly implemented?
- **Unnecessary / Duplicate:** Maintaining both Electron (`desktop/main.js`) and GTK3/WebKit (`desktop_app.py`); the raw-JSON `<pre>` wrappers on the **Desktop Control** and **Plugins** pages (HTTP Tester, SQLite browser, `apt` wrapper—users already have Postman, DBeaver, and the built-in PTY terminal!).
- **Poorly Implemented / Misleading:** `DetectObjectsTool` (empty placeholder), `DescribeImageTool` (ignores LLM), `ViewAuditLogTool` (broken SQL columns), `WindowActionTool("minimize")` (`remove,shaded`), `EncryptFileTool` (claims AES-256, uses Fernet AES-128), `startupMode` (missing HTML), and `webkitSpeechRecognition` live voice (fails offline/in Electron).

### 4. What is the biggest technical risk?
**Unconstrained execution + false safety guarantees.** Between `0.0.0.0:8000` unauthenticated bind (`config.yaml`), `PolicyEngine` bypasses across `terminal_session` / `http_request` / `docker_exec` / `scheduler` / list-args, `env_vars` secret exposure, Zip-Slip in `ExtractArchiveTool`, and frontend `"Auto-run safe"` trusting the LLM's own `is_destructive` flag, **one prompt-injected document/webpage or one untrusted LAN connection can compromise the user's entire machine** while the UI reassures them *"No bypass. Ever."*

### 5. What is the biggest product weakness?
**Lack of a sharp daily-driver wedge.** Right now AEGIS is an impressive *feature catalog* (103 tools, 13 views), not an *indispensable workflow*. A developer already has VS Code, a terminal, Docker CLI, and a file manager; a non-developer is intimidated by 13 technical tabs (`SQLite`, `HTTP`, `Permissions`, `PTY`). Neither persona has a single compelling *"I keep AEGIS running in my tray all day because..."* hook—until it gets a global hotkey Spotlight launcher, screen/workspace context, and reliable autonomous workflows.

### 6. What would prevent this application from being adopted by actual users?
1. **Setup & Runtime Friction:** Linux/X11-only desktop tools (`xclip`, `scrot`, `wmctrl`, `xdotool`, `gio`), broken Wayland window control, manual external LLM server setup, and Electron `--no-sandbox` workarounds.
2. **Broken Core Promises on First Try:** Opening the app expecting offline voice (hits Web Speech API failure), changing LLM settings in UI (resets on restart), or running a small local model like `gemma-3-4b-it` (slow/confused by a 9,000-token system prompt).
3. **Fear of Data Loss / Security:** Giving an unboxed LLM access to `~`, `delete_file`, `terminal_session`, and `sudo apt` without transactional undo for batch operations.

### 7. Which parts are unnecessarily complicated?
- **The 2-LLM-call ceremony (`Planner` -> `Synthesizer`) for simple queries** and `Synthesizer` hardcoding `KEEP_FIELDS` for file objects while sitting in front of 103 non-file tools.
- **Four separate SQLite databases** (`agent.db`, `index.db`, `kb_index.db`, `scheduler.db`) with inconsistent WAL settings and per-query open/close boilerplate, plus an unused `file_index` table left inside `agent.db`.
- **Re-implementing standard dev GUIs poorly** (HTTP tester, SQLite table browser, package GUI) inside `frontend/app.js` instead of focusing on agent-native UX.

### 8. What important capabilities have you overlooked?
1. **Targeted File Patching (`patch_file` / diff preview):** You can create new files (`create_file`) or move/rename them, but the agent cannot safely edit 5 lines inside an existing script/config without rewriting the whole file or shelling out to `sed`.
2. **Active Screen / Selection Awareness:** No way to say *"Explain this terminal error"* or *"Summarize what's on my screen"* via hotkey.
3. **True Vector Embeddings + Agent Access to KB/Memory:** Personal memory and the Knowledge Base exist as silos instead of the agent's long-term brain.
4. **Hardware / Media / Power OS Controls:** Volume, mic mute, playback (`playerctl`), brightness, Wi-Fi/Bluetooth, and battery—essential for a true OS assistant.
5. **Streaming Cancel / Abort & Step Retry:** No UI or WebSocket mechanism to cancel a runaway LLM plan or retry a single failed step.

### 9. If you had complete ownership of this project, what would you change first?
In strict order during Week 1:
1. **Fix the security perimeter immediately:** Bind `127.0.0.1` + session token auth, close Zip-Slip/XSS/`env_vars` leaks, enforce capability risk tiers on the backend, and wrap `terminal_session` in `PolicyEngine` + `bubblewrap`.
2. **Cut the dead weight & fix broken lies:** Remove `desktop_app.py`, `DetectObjectsTool` stub, `test-scroll.html`, dead `#bgCanvas`/`#globeCanvas` JS, and broken `minimize` command; fix `ViewAuditLogTool` and persist LLM/tool-toggle settings.
3. **Fix the brain:** Add domain-based tool retrieval (cut prompt from 7,827 tokens to ~1,200), add a direct conversational fast-path, and wire `KnowledgeBase` + `MemoryStore` as agent tools.

### 10. Is the current direction worth pursuing, or should the product direction evolve?
**Yes—the core vision is worth pursuing, but the positioning must evolve from "13-tab dashboard with 103 hardcoded tools" to "Privacy-First Local OS Companion."**

Cloud assistants (ChatGPT, Claude) cannot safely touch your local filesystem, local processes, offline documents, or private personal wiki without uploading your life to third-party servers. Open-source CLI agents (Open Interpreter, Goose) are great for engineers in a terminal, but lack a cohesive visual desktop shell, built-in local knowledge base, visual approval/undo cards, and OS telemetry. **AEGIS sits right in that gap.** If you trim the bloated dev-panel distractions, harden security, fix the local LLM loop + offline voice, and ship a global-hotkey Spotlight HUD + System Tray daemon, AEGIS has a genuinely compelling reason to exist.

---

## 14. Recommended Future Direction

**Strategic Thesis:** Position AEGIS as **the open-source, offline-first Linux Desktop Companion & Safe Automation Layer**—a lightweight tray daemon + `Ctrl+Shift+Space` Spotlight HUD backed by a secure, MCP-extensible ReAct agent and a personal Knowledge Base.

### Three Pillars to Win
1. **Trustworthy Execution ("Safe by Construction"):** Make AEGIS the *only* local OS agent non-paranoid engineers trust with their home directory—via kernel-enforced `bubblewrap` sandboxing, capability risk tiers, unified backend approval policies, and **100% transactional undo** (trash-first deletes + snapshots for batch edits/moves).
2. **Optimized for Real Local Models (4B–32B):** Stop designing prompts as if every user runs GPT-4 with 128K context. With dynamic top-K tool retrieval (~1,200 tokens), intent routing (fast chat vs. ReAct), model profiles (`fast` / `planner` / `vision`), and native tool-calling with JSON fallback, AEGIS will feel snappy even on an 8GB VRAM laptop running Ollama or LM Studio.
3. **Always-Available Desktop Native UX (Not Just a Big Window):** Move from a 13-tab web page opened manually to an always-on **System Tray + Floating Spotlight Bar** that understands your active window/selection, runs real offline voice (`faster-whisper` + `piper-tts`), and connects to the broader ecosystem via **MCP**.

### Concrete Next Milestone (Recommended 14-Day Sprint)
1. **Days 1–3:** Execute **Phase A (Security & Correctness Hotfixes)** — `127.0.0.1` + token auth, policy unification, Zip-Slip/XSS fixes, scheduler lock, PTY reaping, and settings persistence.
2. **Days 4–7:** Execute **Phase B (Speed & Architecture Cleanup)** — async tool wrappers, bounded indexer startup, top-K tool retrieval, stop polling `/api/tasks?limit=1000`, drop `desktop_app.py` and dead stubs.
3. **Days 8–14:** Ship **Dual-Mode Intent Router + ReAct Loop + KB/Memory Tools + Electron Tray/Hotkey**, turning AEGIS from a fragile prototype into a fast, daily-usable local assistant.
