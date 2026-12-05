# AEGIS → J.A.R.V.I.S. Capability Audit & Engineering Tracker

> **Purpose:** Living capability inventory and prioritized roadmap to evolve **AEGIS** from an offline filesystem/OS tool runner into a true **J.A.R.V.I.S.-class Linux Desktop Assistant**.  
> **Baseline Audited:** 103 registered tools · 13 UI workspaces · Electron v35.7.5 shell · FastAPI + SQLite backend  
> **Legend:** `[x]` Implemented · `[~]` Partial / Needs Hardening · `[ ]` Missing

---

## Overall Progress Tracker

| Priority Tier | Scope | Done | Partial | Missing | Total |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Baseline** | Present AEGIS Capabilities (Core + OS Tools) | 23 | 6 | — | 29 |
| **P0 — Critical** | Real-Time Voice, ReAct Loop, Daemon/Tray, Security, GUI Input | 0 | 0 | 5 | 5 |
| **P1 — High** | KB/Memory Tools, Vector RAG, Screen Context, Browser, Hardware/Media, Event Triggers | 0 | 0 | 6 | 6 |
| **P2 — Medium** | Calendar/Reminders, Email/Messaging, Spotlight HUD, MCP Plugins, Multi-Model, Coding Agent | 0 | 0 | 6 | 6 |
| **P3 — Polish** | Smart Home/IoT, Daily Briefings, Speaker/Biometric Auth, Companion Sync | 0 | 0 | 4 | 4 |

---

## Part 1: Present Capabilities (Verified Baseline)

### 1.1 Agent Reasoning & Orchestration (`backend/agent/`, `backend/llm/`)
- [x] **Local-First LLM Client** (`backend/llm/client.py`) — Supports LM Studio, Ollama, and OpenAI-compatible endpoints; SSE token streaming (`stream_chat`) and resilient JSON extraction/repair (`_repair_and_parse_json`).
- [x] **Structured Plan → Approve → Execute → Synthesize Pipeline** (`planner.py`, `executor.py`, `synthesizer.py`) — Separates planning from execution; streams tokens and per-step execution events over WebSocket (`/ws`).
- [x] **Multi-Step Result Chaining** (`executor.py`) — Passes outputs between steps using `depends_on`, `result_key`, and `{{step_N.field}}` dot-notation placeholders; auto-broadens empty recursive `search_files` from subpaths to `~`.
- [x] **Multi-Turn Conversation Context** (`chat_routes.py`, `database/models.py`) — Persists `conversations` and `conversation_turns` in SQLite and feeds the last 8 turns back into `Planner.create_plan()`.
- [x] **Reversible Action Undo / Rollback** (`executor.py`, `POST /api/tasks/{task_id}/undo`) — Records inverse operations in `undo_log` for `move_file`, `rename_file`, `create_file`, `copy_file`, and `trash_file`.
- [x] **Runtime Tool Registry Controls** (`backend/tools/base.py`, `/api/tools/{tool_name}/toggle`) — Dynamically enable/disable individual tools without restarting the server.
- [~] **Permission Policy Engine** (`backend/permissions/policy.py`) — Enforces `allowed_paths`, `denied_paths`, and `read_only_paths` (YAML + SQLite sync), **but** currently only inspects filesystem path arguments (`/`-prefixed); non-path tools (`terminal_session`, `http_request`, `docker_exec`, `package_manager`) bypass path policy.

### 1.2 Registered Agent Toolset (103 Tools across 19 Modules in `backend/tools/`)
- [x] **File Core (10)** (`file_tools.py`): `list_directory`, `read_file_metadata`, `search_files`, `move_file`, `copy_file`, `rename_file`, `delete_file`, `create_directory`, `open_file`, `read_file_content`
- [x] **File Operations & Organization (11)** (`fileops_tools.py`): `create_file`, `compress_files`, `extract_archive`, `trash_file`, `restore_from_trash`, `batch_rename`, `organize_by_extension`, `organize_by_date`, `batch_move`, `delete_duplicates`, `organize_by_ai`
- [x] **Navigation (3)** (`navigation_tools.py`): `browse_directory`, `get_directory_info`, `get_common_folders`
- [x] **Deduplication (2)** (`duplicate_tools.py`): `hash_file`, `find_duplicates`
- [x] **Search (5)** (`search_tools.py`): `advanced_search`, `search_by_content`, `search_documents`, `search_code`, `semantic_search`
- [x] **Fast Filesystem Index (3)** (`index_tools.py`, `backend/indexing/`): `indexed_search`, `rebuild_index`, `index_status` backed by SQLite + live `watchdog` updates
- [x] **Document Extraction & AI Understanding (8)** (`extraction_tools.py`, `document_understanding_tools.py`): `extract_document_text`, `batch_extract_text`, `summarize_document`, `explain_document`, `extract_tables`, `compare_documents`, `find_similar_documents`, `summarize_folder` (PDF, DOCX, XLSX, PPTX, OCR, text)
- [~] **Image & Vision Understanding (5)** (`image_understanding_tools.py`): `describe_image`, `ocr_image` (Tesseract), `detect_objects`, `find_similar_images`, `search_images_by_description` *(vision description/object detection depends on configuring a multimodal-capable local model)*
- [x] **EXIF & Media Metadata (2)** (`exif_tools.py`): `extract_exif`, `batch_rename_by_exif`
- [x] **Security & Audit (7)** (`security_tools.py`): `view_permissions`, `edit_permissions`, `detect_sensitive_files`, `encrypt_file`, `decrypt_file`, `secure_delete`, `view_audit_log`
- [x] **Git Operations (9)** (`git_tools.py`): `git_status`, `git_add`, `git_commit`, `git_diff`, `git_log`, `git_branch`, `git_checkout`, `git_push`, `git_pull`
- [x] **Terminal & Processes (5)** (`terminal_tools.py`): `terminal_session`, `terminal_history`, `process_list`, `kill_process`, `env_vars`
- [x] **System Telemetry (3)** (`system_tools.py`): `system_metrics` (CPU/RAM/Disk/Net/GPU via `nvidia-smi`), `process_tree`, `network_connections`
- [x] **Web Intelligence (2)** (`web_tools.py`): `web_search` (DuckDuckGo), `web_scrape` (BeautifulSoup) + `/api/web/synthesize` & `/api/web/save-to-kb`
- [~] **Desktop Environment Control (10)** (`desktop_tools.py`): `clipboard_read`, `clipboard_write`, `clipboard_history` *(in-session writes only)*, `take_screenshot`, `desktop_notify`, `list_windows`, `focus_window`, `window_action`, `get_active_window`, `display_info` *(requires X11 utilities `xclip`/`scrot`/`wmctrl`/`xdotool`; partial Wayland support)*
- [x] **App & Dev Plugins (10)** (`plugin_tools.py`): `vscode_open`, `vscode_run_command`, `docker_list`, `docker_action`, `docker_logs`, `docker_exec`, `package_manager` (`apt`/`pip`/`npm`/`snap`/`flatpak`), `http_request`, `sqlite_query`, `sqlite_list_tables`
- [x] **Scheduler Tools (2)** (`scheduler_tools.py`, `backend/scheduler/`): `create_scheduled_job`, `list_scheduled_jobs` (cron, interval, one-shot, manual; shell, notification, or `agent_task` actions)
- [~] **Voice & Audio Tools (6)** (`voice_tools.py`): `transcribe_audio`, `batch_transcribe` (`faster-whisper`/`whisper`), `text_to_speech`, `save_speech_to_file` (`pyttsx3`/`espeak`), `audio_info`, `list_audio_files` *(file-based offline STT/TTS works, but live browser/Electron voice relies on Chromium Web Speech API)*

### 1.3 Desktop Shell, Knowledge, Memory & UI (`desktop/`, `frontend/`, `backend/knowledge/`, `backend/memory/`)
- [x] **Native Electron Desktop Shell** (`desktop/main.js`, `desktop/preload.js`, `launch.sh`) — Frameless dark window, auto-spawns `uvicorn` backend, native OS file/folder pickers, external URL handling.
- [x] **Obsidian-Glass Desktop UI (13 Views)** (`frontend/index.html`, `styles.css`, `app.js`, `alpine-components.js`):
  - `chat` (Command), `explorer` (multi-select, bulk compress/move/trash, media preview), `knowledge`, `webintel`, `system` (telemetry + processes), `terminal` (live PTY via `xterm.js` + `/ws/terminal`), `scheduler`, `desktop`, `plugins`, `voice`, `history`, `permissions`, `settings`
  - Global Command Palette (`Ctrl+K`), live titlebar vitals tray, offline vendored Alpine.js + xterm.js.
- [~] **Knowledge Base** (`backend/knowledge/kb.py`) — Markdown notes with YAML frontmatter, FTS5 search, projects, tags, backlinks, and file/text import via UI/API — **not yet exposed as Planner tools**.
- [~] **Preference Memory Store** (`backend/memory/memory_store.py`) — SQLite key-value store with 30s TTL cache injected read-only into Planner context — **no autonomous memory extraction or agent read/write tools**.

---

## Part 2: Missing Capabilities Ranked by Requirement

### P0 — Critical (Required for a Usable Jarvis Desktop Assistant)

#### [ ] P0.1 — True Offline Live Voice Pipeline & Wake-Word Detection
- **Current Gap:** `frontend/app.js` uses `window.SpeechRecognition || window.webkitSpeechRecognition` for push-to-talk and Hands-Free mode, which fails offline or in Electron on Linux (Chromium Web Speech requires Google keys/internet). Backend `faster-whisper` only transcribes saved/uploaded files (`voice_routes.py`), and `pyttsx3`/`espeak` sounds robotic compared to modern neural TTS.
- **Required Work:**
  - [ ] Stream live microphone PCM/WebM chunks from Electron renderer to backend over `/ws/voice` with Voice Activity Detection (`webrtcvad` / Silero VAD).
  - [ ] Run real-time `faster-whisper` transcription locally without external speech APIs.
  - [ ] Add local always-on wake-word engine (`openWakeWord` or Porcupine) for *"Hey Jarvis"* / *"Hey Aegis"* activation with minimal CPU usage.
  - [ ] Upgrade TTS to natural neural local voices (**Piper TTS** or **Kokoro**) streamed back to the UI with barge-in/interrupt support while speaking.
- **Done Criteria:** Hands-free wake-word → offline transcription → streamed neural TTS response works with zero internet inside Electron.

#### [ ] P0.2 — Dynamic ReAct / Multi-Turn Tool Loop & Direct Conversational Mode
- **Current Gap:** `Planner.create_plan()` forces **every** user message into a single upfront JSON plan (`awaiting_approval` → execute all steps → `Synthesizer.process()`). There is no fast conversational reply path (asking *"What time is it?"* or *"Explain recursion"* builds a JSON tool plan) and no iterative **observe → reason → adjust** loop if step 1 yields unexpected output or errors.
- **Required Work:**
  - [ ] Add intent router / dual-mode response: fast streaming Q&A / chat directly when no OS tools are needed, vs. tool-calling mode when actions are required.
  - [ ] Replace/augment static upfront plan with an iterative **ReAct loop** (`think → call_tool → observe result → next tool or final answer`), allowing recovery from failed commands or dynamic branching.
  - [ ] Support selective approval policies inside the loop (auto-execute safe read-only observations, pause only before mutating/destructive calls based on user policy mode).
- **Done Criteria:** Casual questions stream immediate natural replies; complex multi-step troubleshooting adapts dynamically when tool outputs change.

#### [ ] P0.3 — Background Daemon Mode, System Tray & Global Hotkey
- **Current Gap:** Closing the Electron window terminates the app and backend (`window-all-closed` calls `stopBackend()` and `app.quit()` in `desktop/main.js`). There is no system tray icon, no global shortcut (e.g., `Super+Space` / `Ctrl+Shift+Space`), and no autostart on login.
- **Required Work:**
  - [ ] Add Electron `Tray` icon with quick status indicator (LLM online, active jobs, mic mute) and context menu (Open AEGIS, Quick Command, Quit).
  - [ ] Hide window to tray on close (configurable preference) so Scheduler, Watchdog, and Wake-Word stay alive 24/7.
  - [ ] Register Electron `globalShortcut` (`Ctrl+Shift+Space` / configurable) to summon AEGIS / spotlight bar from anywhere on the desktop.
  - [ ] Add XDG autostart `.desktop` installer toggle (`~/.config/autostart/aegis.desktop`).
- **Done Criteria:** User can press a global hotkey from any app to summon AEGIS, and scheduled/background tasks continue running when the main window is closed.

#### [ ] P0.4 — Security Guardrails for Shell, HTTP, Docker & Package Tools
- **Current Gap:** `Executor` only runs `PolicyEngine.validate_action()` on arguments that look like `/` paths. Commands inside `terminal_session` (`rm -rf ~`, `curl | sh`), `docker_exec`, `package_manager`, and `http_request` have no command/domain/risk classifier or dry-run guardrails.
- **Required Work:**
  - [ ] Classify every tool into risk tiers (`READ_ONLY`, `WRITE_REVERSIBLE`, `SYSTEM_MUTATION`, `NETWORK_EGRESS`, `DESTRUCTIVE`).
  - [ ] Add command parser / AST inspection for `terminal_session` to detect destructive commands, privilege escalation (`sudo`), and denied-path references.
  - [ ] Add domain allowlist/blocklist and secret-exfiltration warnings for `http_request` and `web_scrape`.
  - [ ] Enforce approval mode (`ask_each`, `allow_safe`, `allow_session`) in the backend (currently `#permissionMode` is mostly frontend UI state — verify backend enforcement on `/api/chat` and `/ws`).
- **Done Criteria:** Dangerous shell/network/container actions are flagged with explicit risk explanations and strictly require human approval regardless of path format.

#### [ ] P0.5 — GUI Input Automation & Application Launching
- **Current Gap:** `desktop_tools.py` can list/focus/resize X11 windows and take screenshots, but AEGIS cannot click UI elements, type keystrokes/shortcuts, scroll, or cleanly launch/quit desktop applications (only `open_file` via `xdg-open` and `vscode_open`).
- **Required Work:**
  - [ ] Add `launch_app` / `list_installed_apps` (parsing `.desktop` entries in `/usr/share/applications` & `~/.local/share/applications`).
  - [ ] Add controlled GUI input tools (`mouse_click`, `mouse_move`, `type_text`, `press_hotkey`, `scroll`) using `xdotool` (X11) / `ydotool` or `dotool` (Wayland) / `AT-SPI` accessibility tree.
  - [ ] Add Wayland parity alongside X11 (`grim`/`slurp` screenshots, `wlrctl`/compositor IPC for GNOME/KDE/Hyprland window control).
- **Done Criteria:** User can say *"Open Spotify and pause playback"* or *"Switch to Firefox and open a new tab"* and AEGIS executes reliably.

---

### P1 — High Priority (Turns a Tool Runner into a Proactive Assistant)

#### [ ] P1.1 — Knowledge Base & Autonomous Long-Term Memory Tools for the Agent
- **Current Gap:** Both `KnowledgeBase` (`kb.py`) and `MemoryStore` (`memory_store.py`) exist, **but zero KB or Memory tools are registered in `ALL_*_TOOLS` (`main.py`)**. The agent cannot search the user's personal wiki, save notes, or remember facts/preferences told in conversation (e.g., *"Remember my SSH staging server is 10.0.1.5"*).
- **Required Work:**
  - [ ] Register KB tools: `kb_search`, `kb_create_note`, `kb_update_note`, `kb_read_note`, `kb_list_notes`.
  - [ ] Register Memory tools: `memory_save`, `memory_recall`, `memory_forget`, plus automatic background fact extraction from conversation turns (semantic user profile).
- **Done Criteria:** Agent remembers user preferences, project facts, and notes across sessions and autonomously updates/queries its Knowledge Base.

#### [ ] P1.2 — Local Vector Embeddings & Hybrid RAG Search
- **Current Gap:** `semantic_search` and `find_similar_documents` rely on LLM prompts or keyword/FTS5 matching rather than true vector embeddings, limiting recall quality over thousands of documents, emails, and KB notes.
- **Required Work:**
  - [ ] Integrate local embedding runtime (`sentence-transformers` / `fastembed` / Ollama `nomic-embed-text` or `bge-small`).
  - [ ] Store chunk embeddings in SQLite (`sqlite-vec` or `faiss`/`numpy` index) tied to `IndexerService` and `KnowledgeBase`.
  - [ ] Expose hybrid BM25 (FTS5) + cosine similarity RAG retrieval to Planner/Synthesizer.
- **Done Criteria:** Querying *"where did I put the lease agreement for the Mumbai apartment?"* retrieves exact chunks in <200ms even if filenames don't match.

#### [ ] P1.3 — Active Screen & Workspace Context Awareness
- **Current Gap:** AEGIS does not automatically know what window/file/URL/error the user is currently looking at unless the user explicitly spells out paths or tells it to screenshot.
- **Required Work:**
  - [ ] Add "Ask about screen" / context attachment button & shortcut that captures active window metadata, selection (`xclip -o -selection primary`), or active window screenshot + OCR/VLM inspection.
  - [ ] Maintain rolling clipboard watcher daemon (with privacy filter for password managers like KeePassXC/Bitwarden) rather than recording only `clipboard_write`.
- **Done Criteria:** Pressing hotkey while reading a terminal error or PDF and saying *"Explain this error"* works without copy-pasting.

#### [ ] P1.4 — Headless & Live Browser Automation
- **Current Gap:** `web_tools.py` only does static DuckDuckGo HTML scraping + `BeautifulSoup` fetch. JS-rendered SPAs, authenticated workflows, form filling, price/dashboard monitoring, and multi-page web tasks fail.
- **Required Work:**
  - [ ] Integrate **Playwright** (`web_browse`, `web_click`, `web_fill`, `web_screenshot`, `web_extract_dom`) with optional persistent browser profile / session isolation.
  - [ ] Add approval prompts before submitting forms, logins, or purchases.
- **Done Criteria:** AEGIS can navigate JS-heavy sites, inspect rendered dashboards, and complete multi-step web research cleanly.

#### [ ] P1.5 — OS Hardware, Media, Audio & Power Controls
- **Current Gap:** Jarvis must control the machine itself — currently there are no tools for volume/mic mute, media playback, screen brightness, Wi-Fi/Bluetooth, power state, or battery telemetry.
- **Required Work:**
  - [ ] Audio & Media tools: `volume_control` (`pactl`/`wpctl`), `media_control` (`playerctl` play/pause/next/now-playing).
  - [ ] Display & Hardware tools: `brightness_control` (`brightnessctl`/DDC), `bluetooth_control` (`bluetoothctl`), `network_wifi_control` (`nmcli`).
  - [ ] Power & Session tools: `battery_status`, `power_action` (lock screen, suspend, restart, shutdown — always high-confirmation), `do_not_disturb_toggle`.
- **Done Criteria:** Voice/chat commands like *"Mute audio"*, *"Dim screen to 40%"*, *"Lock my PC"*, *"What's my battery?"* work out of the box.

#### [ ] P1.6 — Event-Driven Triggers & Proactive Assistant Engine
- **Current Gap:** `scheduler.py` only supports time-based (`cron`, `interval`, `datetime`) and `manual` triggers. A true Jarvis reacts to events (file dropped in `~/Downloads`, high CPU/disk alerts, battery low, git CI failure, notification arrival).
- **Required Work:**
  - [ ] Add event trigger types to `SchedulerService`: `filesystem_event` (via existing `watchdog`), `system_threshold` (CPU > X%, Disk > 90%, Battery < 15%), `clipboard_pattern`, `webhook`.
  - [ ] Add proactive suggestion & alert pipeline (toast + native notification + voice chime with quiet hours / DND respect).
  - [ ] Allow Scheduler UI (`frontend`) to create/edit/inspect event-driven rules cleanly.
- **Done Criteria:** e.g., Downloading an invoice PDF automatically files/summarizes it and pops up a confirmation card; disk >90% triggers proactive cleanup suggestion.

---

### P2 — Medium Priority (Personal Productivity & Extensibility)

#### [ ] P2.1 — Calendar, Reminders & To-Do Management (PIM Core)
- **Current Gap:** Scheduled jobs handle automation, not personal time management (meetings, deadlines, birthdays, snoozable reminders, natural language dates like *"Remind me tomorrow at 4pm to call Alex"*).
- **Required Work:**
  - [ ] Local SQLite Tasks/Reminders engine with natural-language date parsing (`dateparser`) + snooze/recurring rules.
  - [ ] **CalDAV / ICS Sync** (Google Calendar, Nextcloud, Thunderbird/Evolution local calendars) via `caldav`/`icalendar`.
  - [ ] Dedicated Agenda / Today widget in UI + morning briefing action.

#### [ ] P2.2 — Email & Messaging Integrations
- **Current Gap:** No email reading, drafting, triage, or messaging integration exists.
- **Required Work:**
  - [ ] Local-first **IMAP/SMTP** tools (`email_list`, `email_read`, `email_search`, `email_draft`, `email_send` — sending always requires approval).
  - [ ] Optional Thunderbird local profile / mbox / Maildir reader for zero-credential read-only triage.
  - [ ] Slack / Discord / Telegram / Matrix webhook or bot bridge for mobile/remote commands.

#### [ ] P2.3 — Spotlight Launcher & Compact Jarvis Overlay HUD
- **Current Gap:** AEGIS currently opens as a large `1380×860` full dashboard window. Quick desktop queries shouldn't require pulling up a full-screen IDE-like dashboard.
- **Required Work:**
  - [ ] Add a second lightweight Electron `BrowserWindow`: **Floating Spotlight / HUD Pill** (`alwaysOnTop`, transparent, compact prompt + voice waveform + compact answer card) summoned via global hotkey.
  - [ ] Seamlessly hand off complex results ("Expand in Workspace") into the main window.

#### [ ] P2.4 — Plugin / MCP (Model Context Protocol) Client Support
- **Current Gap:** All 103 tools are hardcoded Python classes in `backend/tools/`. Users cannot drop in community integrations without editing Python source.
- **Required Work:**
  - [ ] Implement an **MCP Client** (`mcp` Python SDK) supporting stdio and SSE MCP servers configured in `config.yaml` / Plugins UI.
  - [ ] Dynamically register discovered MCP tools into `ToolRegistry` alongside policy metadata.
  - [ ] Add user-customizable Macro / Workflow builder (saved multi-step prompt/tool templates triggered by command or hotkey).

#### [ ] P2.5 — Multi-Model Routing (Fast / Reasoning / Vision / Code)
- **Current Gap:** `LLMClient` uses a single global `model` (`bonsai-27b` in `config.yaml`) for Planner, Synthesizer, document Q&A, and image understanding.
- **Required Work:**
  - [ ] Support model profiles in `config.yaml` & Settings UI: `fast_model` (intent routing, quick chat, summarization), `planner_model` (reasoning/tool use), `vision_model` (screenshots/images via `/v1/chat/completions` image_url), `embed_model`.
  - [ ] Upgrade `image_understanding_tools.py` & Planner to auto-route images cleanly to `vision_model` with OCR fallback.

#### [ ] P2.6 — Deep Coding & Workspace Agent Mode
- **Current Gap:** AEGIS has `git_*`, `search_code`, `vscode_open`, and `terminal_session`, but lacks structured file editing (`patch_file` / diff-based edits), LSP/symbol lookup, and sandboxed test-and-fix loops.
- **Required Work:**
  - [ ] Add targeted `edit_file` (line-range/search-replace with diff preview in approval card) rather than rewriting whole files with `create_file`.
  - [ ] Add git diff viewer inside chat approval cards before committing or patching code.

---

### P3 — Nice-to-Have (Iron-Man Polish & Future Vision)

#### [ ] P3.1 — Smart Home & IoT Control
- **Current Gap:** No IoT/home automation tools.
- **Required Work:** Home Assistant REST/WebSocket connector + MQTT client tools (`ha_call_service`, `ha_get_states`) for lights, AC/thermostat, scenes, and sensors.

#### [ ] P3.2 — Daily Briefings & Predictive Habit Suggestions
- **Current Gap:** Agent only acts on explicit instructions or static cron rules.
- **Required Work:** Morning/evening summary digest combining system health, git/project activity, calendar events, unread alerts, and recurring pattern detection (*"You usually start `docker compose` when opening `OS_Agent` — automate?"*).

#### [ ] P3.3 — Voice Profiles, Speaker Verification & Sensitive-Action Auth
- **Current Gap:** No user authentication or speaker recognition before executing high-risk commands via hands-free voice.
- **Required Work:** Local speaker embedding check / confirmation passphrase or Polkit/PAM biometric (`fprintd`) prompt for `SYSTEM_MUTATION` / `DESTRUCTIVE` voice commands.

#### [ ] P3.4 — Encrypted Cross-Device Companion Sync
- **Current Gap:** Accessible only locally on `:8000` (unauthenticated LAN bind `0.0.0.0:8000`).
- **Required Work:** Add bearer/mTLS auth middleware when non-localhost access is enabled + Tailscale/companion PWA client for sending commands or receiving alerts from phone.

---

## Suggested Implementation Sequence (Roadmap Milestones)

1. **Milestone 1 — "Always-Ready Desktop Companion" (`P0.2` + `P0.3` + `P0.4`):**
   - Dual-mode Conversational + ReAct loop, System Tray + `Ctrl+Shift+Space` Spotlight HUD (`P2.3`), and real backend risk/permission enforcement on shell/HTTP tools.
2. **Milestone 2 — "True Offline Voice & Hands" (`P0.1` + `P0.5` + `P1.5`):**
   - Live mic → `faster-whisper` + Piper TTS + wake word, app launcher, X11/Wayland GUI input, and audio/brightness/media/power controls.
3. **Milestone 3 — "Brain & Context" (`P1.1` + `P1.2` + `P1.3` + `P1.6`):**
   - KB & Memory tools wired to Planner, local vector RAG index, active-window/clipboard awareness, and `watchdog`/threshold event triggers.
4. **Milestone 4 — "Connected Jarvis" (`P1.4` + `P2.1` + `P2.2` + `P2.4` + `P2.5`):**
   - Playwright browser control, CalDAV/IMAP/Reminders, MCP client support, and multi-model routing.
