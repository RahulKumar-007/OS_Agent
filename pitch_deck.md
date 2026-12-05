# AEGIS — Pitch Deck Content

**Deck flow:** Problem → What it is (plain language) → Demo → Features → Trust/Privacy → *transition* → Architecture → Pipeline → Tools → Stack → Security → Services → Testing → Roadmap → Q&A

---

## Slide 1 — Title
**AEGIS**
*Autonomous OS Intelligence Agent*

Subtitle: "Your computer, controlled in plain English — 100% private, 100% on your machine."

Small footer: *AEGIS • Autonomous OS Intelligence Agent*

**Animation:** Title text fade-in, then subtitle slides up 0.4s later.
**Transition (to next):** Fade.

---

## Slide 2 — The Problem (non-tech friendly)
**"Computers should work for us. Not the other way around."**

- We juggle folders, files, apps, and repetitive tasks every day
- Want to do something → remember where → find the file → open the app → type the command
- The powerful things your computer *can* do stay hidden behind technical knowledge
- Current AI assistants need internet, send your data to the cloud, and can't really *touch* your machine

**Speaker note:** This is the hook — everyone in the room has felt this.

**Animation:** Three text lines appear sequentially (fly-in one at a time).
**Transition:** Push (slide left).

---

## Slide 3 — What is AEGIS? (plain language)
**"An AI that lives on your computer and does what you ask — in your own words."**

Big analogy on the right:

> "Talk to your computer like you'd talk to an assistant. It listens, makes a plan, shows it to you for approval, and then does the work — safely."

**Speaker note:** Compare to a smart personal assistant (Jarvis analogy). Emphasize: you stay in control — nothing happens without your approval.

**Animation:** Analogy card zooms in after headline.
**Transition:** Fade.

---

## Slide 4 — Watch it work (Demo)
**"From words to work — live."**

- Type (or *say*) a request in plain English
- Watch AEGIS think out loud and build a plan
- Approve it with one click
- Watch each step execute in real time

Suggested demo prompts:
- *"Run my backend tests and open the failing files in VS Code"*
- *"Every Friday, back up my Documents and notify me"*

**Speaker note:** Run the live demo here — this is the money slide. Hands-Free Voice mode for extra wow.

**Animation:** Screenshot/video plays with a soft zoom. Add a "step 1 → 2 → 3 → 4" progress reveal.
**Transition:** Slide left (keeps demo energy).

---

## Slide 5 — What you can do with it (non-tech)
**"If you can say it, AEGIS can do it."**

- **Find anything** — search files by name, by what's *inside* them, or even by describing what you want
- **Understand documents** — summarize PDFs, spreadsheets, and images; extract tables
- **Automate the boring** — schedule tasks ("back up Documents every Friday")
- **Explore the web** — search, read pages, save research to your knowledge base
- **Talk to it** — fully offline voice in and voice out

**Animation:** Icons pop in one-by-one (staggered bounce).
**Transition:** Fade.

---

## Slide 6 — Trust: Privacy & Safety First (non-tech)
**"Your data never leaves your machine."**

- **100% offline** — no cloud, no accounts, no data upload
- **You approve everything** — AEGIS proposes, you decide
- **A safety "fence"** — the agent can only touch areas you allow, and can *never* reach sensitive folders
- **Every action is logged** — a full audit trail of what happened

**Speaker note:** This is your strongest differentiator vs. cloud AI assistants. Hammer it home.

**Animation:** A shield/lock icon draws itself (SVG stroke), then bullet list fades in.
**Transition:** Fade.

---

## Slide 7 — Section Divider (transition moment)
**"Now let's go under the hood."**

One line: *For our technical friends.*

**Animation:** Full-screen color wipe.
**Transition:** Zoom or 3D flip — signals "mode change" to the audience.

---

## Slide 8 — Architecture Overview (tech)
Diagram (adapt the README mermaid):

```
Browser (Alpine.js UI)
   │  WebSocket + REST
   ▼
FastAPI Backend (:8000)
   ├── Planner      → NL → JSON plan   ──→ Local LLM
   ├── Executor     → runs each step    ──→ Policy Engine → 100+ Tools
   └── Synthesizer  → summarizes results ─→ Local LLM
          Services: Scheduler, Knowledge Base, Cache, Indexer, Memory
```

Key points:
- Any OpenAI-compatible LLM: **LM Studio, Ollama, vLLM** — model is swappable in config
- Real-time updates over **WebSocket**, REST for the rest

**Animation:** Build the diagram layer-by-layer (backend fades in, then services).
**Transition:** Slide left.

---

## Slide 9 — Agent Pipeline: Plan → Approve → Execute → Explain (tech)

Four-step flow:
1. **Planner** — NL → structured JSON plan; each step = one tool, with `depends_on` result chaining; self-healing (3-attempt JSON repair loop)
2. **Human Approval** — destructive actions (`delete`, `move`) are flagged and require explicit approval
3. **Executor** — runs each step through the **Policy Engine** first; per-step timeout (60s default); full execution log + audit trail; unresolved placeholders fail fast instead of executing garbage
4. **Synthesizer** — LLM post-filters raw output ("exclude folders", "only PDFs > 10MB") and writes a natural-language summary

**Animation:** Pipeline steps light up left→right (one at a time).
**Transition:** Fade.

---

## Slide 10 — The Tool Ecosystem: 100+ capabilities (tech)

Table (grouped):

| Category | Examples |
|---|---|
| Files & Docs | move/copy/rename, compress, summarize, explain, extract tables (PDF/DOCX/XLSX/PPTX) |
| Search | FTS5 indexed, content grep, in-document, semantic, code-aware |
| Desktop | clipboard + history, screenshots, native notifications, window management |
| Voice & Audio | offline STT (faster-whisper), TTS, batch transcription |
| System | CPU/RAM/disk/network/GPU, process tree, kill |
| Dev & Apps | Git, interactive PTY terminal, VS Code, Docker, apt/pip/npm, HTTP, SQLite |
| Web | DuckDuckGo search, scraping, multi-source synthesis |
| Security | AES-256 encrypt/decrypt, secure delete, sensitive-data detection |

**Animation:** Rows slide in one-by-one.
**Transition:** Slide left.

---

## Slide 11 — Tech Stack (tech)

| Layer | Stack |
|---|---|
| Backend | **Python / FastAPI + uvicorn**, WebSocket |
| Agent core | Planner → Executor → Synthesizer (JSON-schema plans) |
| LLM | Any OpenAI-compatible API (LM Studio / Ollama / vLLM) |
| Data | **SQLite + aiosqlite**, FTS5 full-text search |
| Tools | httpx, psutil, watchdog, BeautifulSoup, pytesseract, python-docx/openpyxl/pptx/pypdf |
| Security | cryptography (AES-256), PolicyEngine path rules |
| Voice | faster-whisper / whisper, pyttsx3 / espeak, mutagen, ffprobe |
| Frontend | **Alpine.js SPA + xterm.js** (no framework, no build step) |
| System deps | xclip, scrot, wmctrl, xdotool, libnotify |

**Speaker note:** Call out two things: (1) no heavy frontend framework — a single HTML file; (2) every optional dependency degrades gracefully.

**Animation:** Cards flip in sequentially.
**Transition:** Fade.

---

## Slide 12 — Security: You're Always in Control (tech)

- **Policy Engine** — allow/deny path rules in `config.yaml`; **deny always wins**; symlink-resolution prevents path-escape attacks
- **Multi-layer checks** — Planner flags destructive steps → Executor re-validates against policy before every tool call
- **Fail-safe** — unresolved placeholder arguments abort before execution, never passed as garbage
- **Audit** — every task, execution, and decision stored in SQLite
- **Encryption** — AES-256 for sensitive files, secure delete

**Animation:** Lock icon + layered shield build-up.
**Transition:** Fade.

---

## Slide 13 — Services & Performance (tech)

- **Scheduler** — SQLite-backed cron-like jobs: interval (`5m`, `2h`, `1d`), one-shot datetime, manual; actions = shell / agent task / notification
- **Knowledge Base** — markdown wiki with FTS5, tags, projects, backlinks, YAML frontmatter
- **Indexer** — background parallel filesystem scanner (8 workers) for instant filename search
- **Cache** — TTL + LRU metadata cache (5000 entries)
- **Memory** — persistent user preferences across sessions

**Animation:** Service tiles scale-in staggered.
**Transition:** Slide left.

---

## Slide 14 — Quality & Testing (tech)

- **pytest** suite — unit + capability tests
- **Live API smoke test** (`capability_test.py`) — hits every endpoint against a running backend
- **End-to-end transcript trace** (`run_test.sh`) — verifies full request → plan → execute flow
- Graceful degradation — optional features (voice, desktop, web) degrade cleanly when system tools are missing

**Animation:** Checklist items check themselves.
**Transition:** Fade.

---

## Slide 15 — Roadmap (both)

- More plugins (IDE, browser, email, Slack)
- Voice-first full duplex conversation
- Improved cross-platform support (Windows/macOS desktop tools)
- Community plugin marketplace
- Mobile companion app

**Animation:** Roadmap path draws itself.
**Transition:** Fade.

---

## Slide 16 — Thank You / Q&A

**"AEGIS — your computer, your words, your privacy."**

Contact line + repo reference.

**Animation:** Title fade-in, gentle logo pulse.
**Transition:** None (end).

---

## Build tips
- Aim for **3–5 sec/slide**; slides 4 and 7 are the pacing anchors.
- Use a **dark, "console" theme** (matches the product). One accent color (cyan) for highlights.
- Keep slides 2–6 free of code and jargon; save all technical detail for 8–14.
- Record the demo video from your README as a fallback if live demo fails.
- Transitions summary: Fade for calm/trust slides (2, 3, 6, 12), Push/Slide for momentum (4, 8, 10, 13), Zoom/Flip for the section divider (7).
