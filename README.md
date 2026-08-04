# 🤖 AEGIS — Autonomous OS Intelligence Agent

Natural language → Plan → Safe execution on your entire desktop.  
Powered by **any local LLM** (LM Studio, Ollama, or any OpenAI-compatible API).  
**100% offline. No data leaves your machine.**

## UI & Demo

Single-page **Alpine.js** interface with a startup mode selector (**🎙️ Hands-Free Voice** / **💻 Manual Console**), streaming plan generation with visible model reasoning, and 12 built-in views: Chat, Explorer, System Monitor, Terminal, Web Intelligence, History, Settings, Permissions, Desktop Control, Scheduler, Knowledge Base & Plugins.

Demo video:

https://github.com/user-attachments/assets/07e15044-990c-4bf5-a85f-23fc8e1a8d4e



---

## ✨ Feature Overview

### Core Intelligence
| Feature | Description |
|---------|-------------|
| 🧠 **AI Chat Agent** | Natural language → structured plan → user approval → safe execution, with streaming steps + visible model reasoning |
| 🗂️ **File Explorer** | Full file manager: browse, search, create, move, copy, rename, trash, restore |
| 📄 **Document Understanding** | Summarize, explain, compare, extract tables (PDF, DOCX, XLSX, PPTX, images) |
| 🖼️ **Image Intelligence** | Describe, OCR, find similar, search by description |
| 🔐 **Security & Privacy** | Sensitive data detection, AES-256 encryption, secure delete, permission management |
| 🔍 **Advanced Search** | Full-text, semantic, code-aware, document-internal, FTS5-indexed instant search |
| 🌿 **Git Integration** | status, add, commit, diff, log, branch, checkout, push, pull |
| 💻 **Interactive Terminal** | Full PTY shell via xterm.js — nano, htop, git — all work |
| 🌐 **Web Intelligence** | DuckDuckGo search + BeautifulSoup scraper |
| 📊 **System Monitor** | CPU/core, RAM, Disk I/O, Network, GPU (nvidia-smi), process tree |
| 🔢 **Multi-Step Reasoning** | Auto-chains: search → filter → act. No file paths needed |

### OS Assistant
| Feature | Description |
|---------|-------------|
| 🖥️ **Desktop Control** | Clipboard R/W + history, screenshots (full/window/region), native notifications, window management (list/focus/minimize/maximize/close), monitor detection |
| 🔌 **App Plugins** | VS Code open/jump-to-line, Docker (list/start/stop/exec/logs), Package managers (apt/pip/npm/snap/flatpak), HTTP API tester, SQLite query interface |
| ⏰ **Task Scheduler** | SQLite-persisted cron-like jobs: interval, one-shot datetime, or manual. Actions: shell, agent task, desktop notification. Full run history |
| 📚 **Knowledge Base** | Personal markdown wiki with FTS5 search, tag/project organization, backlinks, YAML frontmatter, import arbitrary text |
| ⚡ **Performance Layer** | TTL+LRU metadata cache (5000 entries), parallel async directory scanner (8 workers) |
| ⚙️ **Config Management** | Dotfile enumeration, installed package export, safe env var inspection |

### Voice & Audio Intelligence
| Feature | Description |
|---------|-------------|
| 🎙️ **Offline STT** | 100% Offline Speech-to-Text (`faster-whisper` / `openai-whisper`) |
| 🔊 **Offline TTS** | Offline Text-to-Speech (`pyttsx3` / `espeak`) for agent responses |
| 🎵 **Audio Library** | Audio Metadata Extraction (`ffprobe` / `mutagen`), batch transcription |

---

## 🚀 Quick Start

Please refer to `Usage_instructions.md` for complete setup and execution commands.

---

## 🏗️ Architecture

```mermaid
graph TD
    User["User (Browser)"] -->|WebSocket / REST| Frontend
    Frontend["Frontend (Alpine.js / xterm.js)"] -->|API Calls| Backend
    
    subgraph Backend ["FastAPI Backend (port 8000)"]
        AgentPlanner["Agent Planner"]
        AgentExecutor["Agent Executor"]
        Synthesizer["Synthesizer"]
        
        AgentPlanner -->|NL → JSON| LocalLLM["Local LLM"]
        AgentExecutor --> PolicyEngine["Policy Engine"]
        PolicyEngine --> Tools
        Synthesizer -->|Post-processing| LocalLLM
        
        Tools["Tools (100+)"]
        
        subgraph Services ["Core Services"]
            Scheduler["Scheduler (SQLite-backed)"]
            Knowledge["Knowledge Base (Markdown + FTS5)"]
            Cache["Cache (TTL+LRU)"]
            Indexer["Indexer (Background FTS)"]
            Memory["Memory Store"]
        end
    end
    
    AgentExecutor -.-> Services
```

---

## 📁 Project Structure

```
OS_Agent/
├── backend/
│   ├── agent/            # NL → JSON plan, executor, synthesizer
│   ├── api/              # REST + WebSocket endpoints (routes.py)
│   ├── tools/            # 100+ tools (file, search, desktop, voice, etc.)
│   ├── scheduler/        # SQLite-backed task scheduler
│   ├── knowledge/        # Personal markdown wiki
│   ├── cache/            # TTL+LRU cache layer
│   ├── indexing/         # Background filesystem indexer (FTS5)
│   ├── permissions/      # Allow/deny path validation (policy.py)
│   ├── llm/              # OpenAI-compatible LLM client
│   ├── memory/           # Persistent user preferences
│   ├── terminal/         # Interactive PTY shell sessions
│   ├── database/         # SQLite schema & init
│   ├── tests/            # Backend test suite (pytest/unittest)
│   ├── config.yaml       # Configuration
│   ├── main.py           # FastAPI app entry point
│   └── requirements.txt
├── frontend/
│   ├── index.html        # Single-page UI (Alpine.js + xterm.js)
│   ├── styles.css        # Design system
│   ├── app.js            # Frontend logic
│   └── alpine-components.js  # Alpine.js components
├── setup.sh
├── capability_test.py    # Live API capability smoke test
├── run_test.sh           # Quick transcript-search test runner
├── prompt_test.md        # Manual end-to-end prompt guide
├── Usage_instructions.md
└── README.md
```

---

## ⚙️ LLM Configuration

Edit `backend/config.yaml` or use the **Settings** page in the UI:

```yaml
llm:
  provider: "lmstudio"           # lmstudio | ollama | openai_compatible
  base_url: "http://localhost:1234/v1"
  model: "gemma-3-4b-it"         # Your loaded model name
  temperature: 0.3
  max_tokens: 4096
```

| Provider | Default URL | Notes |
|----------|-------------|-------|
| LM Studio | `http://localhost:1234/v1` | Load any GGUF model |
| Ollama | `http://localhost:11434/v1` | `ollama pull <model>` first |
| OpenAI-compatible | Varies | vLLM, text-generation-webui, etc. |

---

## 🔌 API Reference

### Core Agent
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/chat` | Natural language → plan |
| POST | `/api/approve` | Approve & execute plan |
| POST | `/api/reject/{id}` | Reject plan |
| GET | `/api/tasks` | Task history |
| GET | `/api/tasks/{id}` | Task detail + executions |
| WS | `/ws` | Real-time plan/execution updates |
| WS | `/ws/terminal` | Interactive PTY shell |

### File Explorer
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/browse` | List directory contents |
| POST | `/api/fileop/*` | create-file, create-folder, rename, copy, move, trash, delete, compress, extract, restore, organize |

### Search & Indexing
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/search` | Advanced metadata search |
| POST | `/api/search/content` | Grep inside file content |
| POST | `/api/search/documents` | Search inside PDFs/Office/OCR |
| POST | `/api/search/semantic` | LLM-powered semantic search |
| POST | `/api/search/code` | Code-aware search |
| GET | `/api/index/search` | Instant indexed filename search |
| GET/POST | `/api/index/status`, `/api/index/rebuild` | Index health & rebuild |

### System & Desktop
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/system/metrics` | CPU/RAM/disk/network/GPU |
| GET | `/api/system/processes` | Process tree + live stats |
| POST | `/api/system/kill` | Kill a process |
| GET | `/api/desktop/clipboard` | Read clipboard content |
| GET | `/api/desktop/clipboard/history` | Clipboard history |
| POST | `/api/desktop/screenshot` | Full/window/region screenshot |
| POST | `/api/desktop/notify` | Native desktop notification |
| GET | `/api/desktop/windows` | List / focus / control windows |

### Scheduler & Knowledge Base
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET/POST | `/api/scheduler/jobs` | Manage scheduled jobs |
| GET/POST | `/api/kb/notes` | Manage markdown notes |

### Web Intelligence
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/web/search` | DuckDuckGo web search |
| POST | `/api/web/scrape` | Scrape & extract page content |
| POST | `/api/web/synthesize` | Research answer from multiple sources |
| POST | `/api/web/save-to-kb` | Save scraped page to knowledge base |

### App Plugins
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/plugin/vscode/open` | Open file/folder in VS Code |
| GET/POST | `/api/plugin/docker/*` | List, start/stop, exec, logs |
| POST | `/api/plugin/packages` | apt/pip/npm/snap/flatpak package manager |
| POST | `/api/plugin/http` | HTTP API tester |
| GET/POST | `/api/plugin/sqlite/*` | Query SQLite databases |

### Voice & Audio Intelligence
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/voice/status` | STT/TTS engine availability |
| POST | `/api/voice/transcribe` | Transcribe a local audio/video file |
| POST | `/api/voice/transcribe-upload` | Transcribe an uploaded file |
| POST | `/api/voice/batch-transcribe` | Batch-transcribe a directory |
| POST | `/api/voice/speak` | Speak text aloud (local TTS) |
| POST | `/api/voice/save-speech` | Render TTS to a `.wav` file |
| POST | `/api/voice/list-audio` | List audio/video files in a directory |
| POST | `/api/voice/audio-info` | Audio/video metadata (ffprobe / mutagen) |

### Settings & Admin
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET/PUT | `/api/settings/llm` | Read/update LLM provider, model, URL |
| GET | `/api/settings/llm/health` | LLM connectivity check |
| GET/PUT | `/api/permissions` | Allow/deny path rules |
| GET/POST/DELETE | `/api/memory` | Persistent user preferences |
| GET | `/api/tools` | List registered tools |
| GET/DELETE | `/api/cache/*` | Cache stats & clear |
| GET | `/api/config/*` | Dotfiles, installed packages, env vars |

---

## 🛠️ Available Tools (100+)

### Desktop Environment
- `clipboard_read`, `clipboard_write`, `clipboard_history`
- `take_screenshot`, `desktop_notify`
- `list_windows`, `focus_window`, `window_action`, `get_active_window`
- `display_info`

### Application Plugins
- `vscode_open`, `vscode_run_command`
- `docker_list`, `docker_action`, `docker_logs`, `docker_exec`
- `package_manager` (apt/pip/npm/snap/flatpak)
- `http_request`, `sqlite_query`, `sqlite_list_tables`

### Voice & Audio Intelligence
- `transcribe_audio`, `batch_transcribe`
- `text_to_speech`, `save_speech_to_file`
- `audio_info`, `list_audio_files`

### File Operations
- `list_directory`, `read_file_metadata`, `search_files`, `advanced_search`
- `move_file`, `copy_file`, `rename_file`, `delete_file`, `create_directory`
- `compress_files`, `extract_archive`, `trash_file`, `restore_from_trash`

### Search & Document AI
- `search_by_content`, `search_documents`, `semantic_search`, `indexed_search`
- `summarize_document`, `explain_document`, `extract_tables`
- `describe_image`, `ocr_image`, `find_similar_images`

### Security & System
- `view_permissions`, `edit_permissions`, `encrypt_file`, `decrypt_file`
- `system_metrics`, `process_tree`, `terminal_session`, `kill_process`

### Git & Web
- `git_status`, `git_commit`, `git_diff`, `git_pull`, `git_push`
- `web_search`, `web_scrape`

---

## 🔒 Permission System

The agent **cannot bypass** the policy engine. Configure in `config.yaml`:

```yaml
filesystem:
  allowed_paths:
    - "~/Downloads"
    - "~/Documents"
    - "~/Projects"
  denied_paths:
    - "~/.ssh"
    - "/etc"
    - "~/.gnupg"
```

- **Deny rules always win** over allow rules
- Destructive actions (`delete`, `move`, `encrypt`) require explicit user approval
- Every action is logged to SQLite for audit

---

## 🧠 Multi-Step Reasoning

The agent chains operations intelligently. You never need to know file paths.

```
You: "Run backend tests, open failing files in VS Code"

Agent plan:
  Step 1: terminal_session(command="cd ~/Projects/myapp && pytest --tb=short")
  Step 2: semantic_search(query="failed test file")
  Step 3: vscode_open(path=<result from step 2>)
```

```
You: "Every Friday, backup Documents and notify me"

Scheduler job:
  Trigger: interval (7d)
  Action:  shell("tar -czf ~/backups/docs-$(date +%F).tar.gz ~/Documents")
  + notify: "Backup complete"
```

---

## 🧪 Testing

Backend must be running (`cd backend && python main.py`) for live API tests.

```bash
# Unit / capability tests (real ~/Desktop data for file tests)
cd backend && python -m pytest tests/ -v

# Live API smoke test (needs backend on :8000)
python capability_test.py

# Transcript search end-to-end trace
./run_test.sh

# Manual end-to-end prompt guide
# → prompt_test.md
```

---

## License

MIT
