# AEGIS / OS_Agent Codebase Audit: Gaps & Solutions

> **Audit Date:** 2026-12-16  
> **Scope:** Static & structural audit of `/home/geek69/Projects/OS_Agent` (`backend/`, `frontend/`, `desktop/`).

---

## Executive Summary

| Priority | Category | Issue | Location |
|---|---|---|---|
| **High** | Security | Policy bypass in plugin REST endpoints | `backend/api/plugins_routes.py` |
| **High** | Security (XSS) | Unescaped `innerHTML` interpolations | `frontend/app.js` |
| **Medium** | Reliability | Missing SQLite `busy_timeout` (and `WAL` in `kb.py`) | `models.py`, `kb.py`, `scheduler.py` |
| **Medium** | Reliability | Bare `except:` clauses swallowing system signals | `security_tools.py`, `image_understanding_tools.py`, `terminal_tools.py` |
| **Medium** | Tooling / CI | `pytest` missing from `backend/venv`; no CI workflow | `backend/requirements.txt`, `.github/workflows/` |
| **Low** | Maintainability | Monolithic files (>1,100–3,800 lines) | `app.js`, `chat_routes.py`, `x11_input.py`, `companion.js`, `atspi_bridge.py` |

---

## 1. Security: Policy Bypass in Plugin REST Endpoints (High)

### Gap
In `backend/api/plugins_routes.py`, `plugin_sqlite_query` and `plugin_sqlite_tables` (lines 146–167) call `_check_plugin_policy(...)` before executing. However, the following endpoints invoke `tool.execute(...)` **without** calling `_check_plugin_policy(...)`:
- `plugin_docker_exec` (`backend/api/plugins_routes.py#L111-L119`)
- `plugin_packages` (`backend/api/plugins_routes.py#L122-L132`)
- `plugin_http_request` (`backend/api/plugins_routes.py#L135-L143`)

**Impact:** Any authenticated caller (or compromised frontend) can execute arbitrary Docker commands, install/remove system packages, or trigger SSRF via `http_request` while bypassing `PolicyEngine` rules.

### Solution
Add `_check_plugin_policy(...)` checks to `plugin_docker_exec`, `plugin_packages`, and `plugin_http_request`, and audit all remaining plugin routes in `backend/api/plugins_routes.py` to ensure uniform policy enforcement.

---

## 2. Security: Unescaped `innerHTML` Interpolations / XSS (High)

### Gap
Unescaped dynamic values are interpolated directly into `innerHTML` in `frontend/app.js`:
- `frontend/app.js#L2639` — `r.data.detail`
- `frontend/app.js#L2860` — `Error: ${r.data.detail || 'Docker not available'}`
- `frontend/app.js#L2867` — `keys.map(k => \`<th>${k}</th>\`)`
- `frontend/app.js#L3184` — `r.data.detail`

**Impact:** Malicious or crafted error details or column names returned from backend/plugin responses can execute arbitrary JavaScript in the frontend/Electron context.

### Solution
Wrap all dynamic interpolations (`r.data.detail`, `k`, etc.) with `escapeHtml(...)` or use `textContent` / DOM element creation (`document.createElement`) instead of raw `innerHTML` template strings.

---

## 3. Reliability: SQLite Concurrency & Locking (Medium)

### Gap
- `PRAGMA busy_timeout` is missing in:
  - `backend/database/models.py#L13-L20` (`get_db()`)
  - `backend/knowledge/kb.py#L30-L58` (`init_kb_db()` and `_get_db()`)
  - `backend/scheduler/scheduler.py#L29-L42`
- Additionally, `backend/knowledge/kb.py` `_get_db()` (lines 55–58) does not set `PRAGMA journal_mode=WAL`.

**Impact:** Concurrent reads/writes across FastAPI async handlers, background scheduler tasks, and knowledge base operations can fail immediately with `sqlite3.OperationalError: database is locked`.

### Solution
Set `PRAGMA busy_timeout=5000;` on every SQLite connection in `models.py`, `kb.py`, and `scheduler.py`, and ensure `PRAGMA journal_mode=WAL;` is enabled in `kb.py:_get_db()`.

---

## 4. Reliability: Bare `except:` Clauses (Medium)

### Gap
8 bare `except:` blocks were found across:
- `backend/tools/security_tools.py` (lines 63, 71, 93, 149, 282, 315)
- `backend/tools/image_understanding_tools.py` (line 534)
- `backend/tools/terminal_tools.py` (line 95)

**Impact:** Bare `except:` catches `KeyboardInterrupt`, `SystemExit`, and `asyncio.CancelledError`, which can mask shutdown signals and hide unexpected bugs.

### Solution
Replace all bare `except:` clauses with `except Exception:` (or specific exception types) and log or handle errors explicitly.

---

## 5. Tooling & CI: Missing `pytest` in `venv` and No CI Workflow (Medium)

### Gap
- `pytest>=8.0.0` is listed in `backend/requirements.txt#L10`, but `./backend/venv/bin/python -m pytest --version` fails with `No module named pytest`.
- No `.github/workflows/` CI pipeline exists to run tests or linters automatically.

### Solution
1. Install `pytest` in `backend/venv` (or split dev dependencies into `backend/requirements-dev.txt`).
2. Add a `.github/workflows/ci.yml` workflow to run `unittest` / `pytest` and linting on pull requests and pushes.

---

## 6. Maintainability: Monolithic Files (Low)

### Gap
Several core files have grown very large (verified via `wc -l`):
- `frontend/app.js` — 3,868 lines
- `backend/api/chat_routes.py` — 1,916 lines
- `backend/desktop/x11_input.py` — 1,200 lines
- `frontend/companion.js` — 1,140 lines
- `backend/desktop/atspi_bridge.py` — 1,103 lines

### Solution
Incrementally split these modules by responsibility (e.g., separate `chat_routes.py` into streaming, session, and tool-execution routers; split `app.js` into feature modules).

---

## Areas Not Covered / Follow-Up Verification
- **Live GUI / Wayland vs X11:** `x11_input.py`, `atspi_bridge.py`, and Electron `desktop/main.js` were not executed against a live display server.
- **Live LLM & Voice:** Live LM Studio / Ollama inference and `faster-whisper` / `kokoro-onnx` audio streaming were not tested against live models or hardware.
- **Sync `subprocess.run` in Async Paths:** `backend/tools/desktop_tools.py` contains synchronous `subprocess.run` calls; verify which ones run directly on the event loop vs `asyncio.to_thread`.
