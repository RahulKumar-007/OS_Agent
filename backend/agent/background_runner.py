"""
Autonomous Background Task Delegation & Folder Report Runner.

Allows the voice-first Companion to accept delegated multi-step work
(e.g., "look at the resume folder, summarize each, and make a final report"),
immediately free the user's screen by running asynchronously in the background,
stream live thinking/progress updates to Mission Control over WebSocket,
persist full audit trails in SQLite, and emit a wake-up notification when done.
"""
import asyncio
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from api.event_hub import hub
from database.models import get_db
from tools.base import RISK_READ_ONLY
from tools.extraction_tools import (
    BINARY_DOCUMENT_EXTENSIONS,
    IMAGE_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    extract_text_from_file,
)
from voice.neural_tts import normalize_for_speech

READABLE_DOC_EXTENSIONS = (
    SUPPORTED_EXTENSIONS | BINARY_DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS
)
REPORT_PREFIX = "NetRunner_Report_"
MAX_FILES_DEFAULT = 40
MAX_FILE_CHARS = 7500


def _now_iso() -> str:
    return datetime.now().isoformat()


def _slugify(text: str, max_len: int = 42) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip()).strip("_").lower()
    return (cleaned[:max_len] or "task").strip("_")


def _extract_folder_candidate_from_text(instruction: str) -> Optional[str]:
    """Best-effort extraction of an explicit path or named folder from a spoken/typed directive."""
    text = (instruction or "").strip()
    if not text:
        return None

    # 1. Explicit quoted path or ~/ or /path
    m_path = re.search(r'(["\'])((?:~|/|\./)[^"\']+)\1', text)
    if m_path:
        return os.path.expanduser(m_path.group(2).strip())

    m_raw = re.search(r'(?:^|\s)((?:~/|/)[A-Za-z0-9_.\-/]+)', text)
    if m_raw:
        cand = os.path.expanduser(m_raw.group(1).rstrip(".,;:!?"))
        if os.path.exists(cand):
            return cand

    # 2. Named folder phrases: "the resume folder", "my Q4 reports folder", "folder called invoices"
    name_patterns = [
        r'\b(?:folder|directory|dir)\s+(?:called|named)\s+["\']?([A-Za-z0-9_\- ]{1,48}?)["\']?(?:\s+(?:and|to|then|with)\b|[.,;]|$)',
        r'\b(?:the|my|our|in|at|from)\s+(?:the\s+|my\s+)?([A-Za-z0-9_\-]+(?:\s+[A-Za-z0-9_\-]+){0,3})\s+(?:folder|directory|dir)\b',
        r'\b(?:downloads|documents|desktop|pictures|resumes|resume)\b',
    ]
    stopwords = {"the", "this", "that", "a", "an", "my", "our", "each", "all", "new", "inside", "look", "at", "in", "from"}
    raw_names: List[str] = []
    seen_names = set()
    for pat in name_patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            val = m.group(1) if m.lastindex else m.group(0)
            val = val.strip(" \"'.,;:")
            # Trim leading filler words from multi-word captures
            parts = val.split()
            while parts and parts[0].lower() in stopwords:
                parts.pop(0)
            val = " ".join(parts).strip()
            low_val = val.lower()
            if val and low_val not in stopwords and low_val not in seen_names:
                seen_names.add(low_val)
                raw_names.append(val)

    home = Path.home()
    search_roots = [home, home / "Documents", home / "Downloads", home / "Desktop"]

    for name in raw_names:
        low = name.lower()
        exact_matches: List[str] = []
        plural_matches: List[str] = []
        token_matches: List[str] = []

        for root in search_roots:
            if not root.is_dir():
                continue
            direct = root / name
            if direct.is_dir():
                return str(direct)
            try:
                for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                    if not entry.is_dir() or entry.name.startswith("."):
                        continue
                    en = entry.name.lower()
                    if en == low:
                        exact_matches.append(str(entry))
                    elif en == f"{low}s" or f"{en}s" == low:
                        plural_matches.append(str(entry))
                    elif len(low) >= 4:
                        tokens = set(re.split(r"[\s_\-]+", en))
                        query_tokens = [t for t in re.split(r"[\s_\-]+", low) if t]
                        if query_tokens and all(
                            (qt in tokens or f"{qt}s" in tokens or (qt.endswith("s") and qt[:-1] in tokens))
                            for qt in query_tokens
                        ):
                            token_matches.append(str(entry))
            except OSError:
                continue

        if exact_matches:
            return exact_matches[0]
        if plural_matches:
            return plural_matches[0]
        # Only accept a token match when unambiguous (prevents picking an unrelated sibling folder)
        if len(token_matches) == 1:
            return token_matches[0]
    return None


def detect_delegation_mode(instruction: str, folder_path: Optional[str] = None, explicit_mode: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Classify a delegated task into 'folder_report' or 'agent_task'."""
    resolved_folder = os.path.expanduser(folder_path.strip()) if (folder_path and folder_path.strip()) else None
    if explicit_mode in ("folder_report", "agent_task"):
        if explicit_mode == "folder_report" and not resolved_folder:
            resolved_folder = _extract_folder_candidate_from_text(instruction)
        return explicit_mode, resolved_folder

    low = (instruction or "").lower()
    wants_summary_or_report = bool(
        re.search(r"\b(summari[sz]e|summary|report|digest|review|analy[sz]e|compare|rank|screen|brief)\b", low)
    )
    mentions_folder = bool(
        resolved_folder
        or re.search(r"\b(folder|directory|dir|each file|every file|all files|resumes?|documents?|invoices?|pdfs?)\b", low)
    )

    if not resolved_folder and (wants_summary_or_report or mentions_folder):
        resolved_folder = _extract_folder_candidate_from_text(instruction)

    if resolved_folder and os.path.isdir(resolved_folder) and wants_summary_or_report:
        return "folder_report", resolved_folder
    if resolved_folder and re.search(r"\b(summari[sz]e|report|digest|review|compare)\b", low):
        return "folder_report", resolved_folder
    return "agent_task", resolved_folder


def _build_job_title(instruction: str, mode: str, folder_path: Optional[str]) -> str:
    if mode == "folder_report" and folder_path:
        return f"Report: {Path(folder_path).name}"
    clean = re.sub(r"\s+", " ", (instruction or "Background Task").strip())
    return clean[:56] + ("…" if len(clean) > 56 else "")


def _format_size_kb(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class BackgroundRunner:
    """Manages asynchronous delegated background tasks with live thinking stream."""

    def __init__(self):
        self._tasks: Dict[str, asyncio.Task] = {}
        self._cancel_events: Dict[str, asyncio.Event] = {}
        self._cancel_broadcasted: set = set()
        self._llm = None
        self._policy = None
        self._planner = None
        self._executor = None
        self._synthesizer = None

    async def cleanup_stale_jobs(self) -> int:
        """Mark orphaned queued/running jobs (from before a restart) as failed."""
        now = _now_iso()
        db = await get_db()
        try:
            cur = await db.execute(
                "SELECT id, thinking_json FROM background_jobs WHERE status IN ('queued', 'running')"
            )
            rows = await cur.fetchall()
            updated = 0
            for row in rows:
                jid = row["id"]
                if self.is_running(jid):
                    continue
                thinking = self._safe_json_loads(row["thinking_json"], [])
                thinking.append({
                    "ts": now,
                    "phase": "error",
                    "message": "Interrupted by server restart.",
                    "detail": "",
                })
                await db.execute(
                    """UPDATE background_jobs
                       SET status='failed', error='Interrupted by server restart',
                           current_step='Interrupted', thinking_json=?,
                           updated_at=?, completed_at=?
                       WHERE id=? AND status IN ('queued', 'running')""",
                    (json.dumps(thinking[-120:]), now, now, jid),
                )
                updated += 1
            if updated:
                await db.commit()
            return updated
        finally:
            await db.close()

    def configure(self, llm_client=None, policy_engine=None, planner=None, executor=None, synthesizer=None) -> None:
        self._llm = llm_client
        self._policy = policy_engine
        self._planner = planner
        self._executor = executor
        self._synthesizer = synthesizer

    def _validate_policy(self, action: str, paths: List[str]) -> Tuple[bool, str]:
        if not self._policy:
            return True, "No policy engine configured"
        res = self._policy.validate_action(action, paths)
        return bool(res.get("allowed", False)), str(res.get("reason", "Policy denied"))

    def is_running(self, job_id: str) -> bool:
        t = self._tasks.get(job_id)
        return bool(t and not t.done())

    async def start_job(
        self,
        instruction: str,
        folder_path: Optional[str] = None,
        mode: Optional[str] = None,
        save_report: bool = True,
        max_files: int = MAX_FILES_DEFAULT,
    ) -> Dict[str, Any]:
        """Persist a new background job record and start it asynchronously."""
        clean_instruction = (instruction or "").strip()
        if not clean_instruction:
            raise ValueError("Instruction cannot be empty")

        if mode is not None and mode not in ("folder_report", "agent_task"):
            raise ValueError(f"Unsupported background mode: {mode!r}")

        if folder_path:
            folder_path = folder_path.strip().strip('"').strip("'") or None

        detected_mode, resolved_folder = detect_delegation_mode(
            clean_instruction, folder_path=folder_path, explicit_mode=mode
        )
        job_id = f"bg-{uuid.uuid4().hex[:10]}"
        title = _build_job_title(clean_instruction, detected_mode, resolved_folder)
        now = _now_iso()
        initial_thinking = [{
            "ts": now,
            "phase": "queued",
            "message": f"Delegated to background ({detected_mode.replace('_', ' ')}).",
            "detail": resolved_folder or "",
        }]

        db = await get_db()
        try:
            await db.execute(
                """INSERT INTO background_jobs
                   (id, title, instruction, mode, folder_path, status,
                    progress_current, progress_total, current_step,
                    thinking_json, summaries_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'queued', 0, 0, ?, ?, '[]', ?, ?)""",
                (
                    job_id,
                    title,
                    clean_instruction,
                    detected_mode,
                    resolved_folder,
                    "Queued for background execution",
                    json.dumps(initial_thinking),
                    now,
                    now,
                ),
            )
            await db.commit()
        finally:
            await db.close()

        job_summary = {
            "id": job_id,
            "title": title,
            "instruction": clean_instruction,
            "mode": detected_mode,
            "folder_path": resolved_folder,
            "status": "queued",
            "progress_current": 0,
            "progress_total": 0,
            "current_step": "Queued for background execution",
            "thinking": initial_thinking,
            "summaries": [],
            "report_markdown": None,
            "report_path": None,
            "spoken_summary": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
        }

        await hub.broadcast({"type": "bg_job_created", "job": job_summary})

        cancel_evt = asyncio.Event()
        self._cancel_events[job_id] = cancel_evt
        task = asyncio.create_task(
            self._run_job(
                job_id=job_id,
                title=title,
                instruction=clean_instruction,
                mode=detected_mode,
                folder_path=resolved_folder,
                save_report=bool(save_report),
                max_files=max(1, min(int(max_files or MAX_FILES_DEFAULT), 100)),
                cancel_evt=cancel_evt,
                initial_thinking=list(initial_thinking),
            )
        )
        self._tasks[job_id] = task
        return job_summary

    async def cancel_job(self, job_id: str) -> bool:
        evt = self._cancel_events.get(job_id)
        if evt:
            evt.set()
        task = self._tasks.get(job_id)
        if task and not task.done():
            task.cancel()

        now = _now_iso()
        should_broadcast = False
        db = await get_db()
        try:
            cur = await db.execute("SELECT status, thinking_json FROM background_jobs WHERE id = ?", (job_id,))
            row = await cur.fetchone()
            if not row:
                return False
            if row["status"] in ("completed", "failed", "cancelled"):
                return True
            thinking = self._safe_json_loads(row["thinking_json"], [])
            thinking.append({
                "ts": now,
                "phase": "cancelled",
                "message": "Background task cancelled by user.",
                "detail": "",
            })
            cur_upd = await db.execute(
                """UPDATE background_jobs
                   SET status='cancelled', current_step='Cancelled by user',
                       thinking_json=?, updated_at=?, completed_at=?
                   WHERE id=? AND status NOT IN ('completed', 'failed', 'cancelled')""",
                (json.dumps(thinking[-120:]), now, now, job_id),
            )
            should_broadcast = cur_upd.rowcount > 0
            # Keep sibling tasks row in sync if it was awaiting_approval or executing
            await db.execute(
                """UPDATE tasks
                   SET status='cancelled', updated_at=?
                   WHERE id=? AND status IN ('awaiting_approval', 'executing')""",
                (now, job_id),
            )
            await db.commit()
        finally:
            await db.close()

        if should_broadcast and job_id not in self._cancel_broadcasted:
            self._cancel_broadcasted.add(job_id)
            await hub.broadcast({"type": "bg_job_cancelled", "job_id": job_id})
            await hub.broadcast({"type": "cancelled", "task_id": job_id, "reason": "cancelled"})
        return True

    async def sync_external_event(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        phase: Optional[str] = None,
        message: Optional[str] = None,
        detail: str = "",
        current_step: Optional[str] = None,
        progress_current: Optional[int] = None,
        progress_total: Optional[int] = None,
        report_markdown: Optional[str] = None,
        spoken_summary: Optional[str] = None,
        error: Optional[str] = None,
        broadcast_type: Optional[str] = None,
        summary_text: Optional[str] = None,
    ) -> bool:
        """Sync state changes from the main /api/approve, /api/reject, or WS execution flows."""
        now = _now_iso()
        db = await get_db()
        try:
            cur = await db.execute(
                "SELECT id, title, status, thinking_json, progress_total FROM background_jobs WHERE id = ?",
                (job_id,),
            )
            row = await cur.fetchone()
            if not row:
                return False
            # Do not overwrite already-terminal records with non-terminal updates
            if row["status"] in ("completed", "failed", "cancelled", "rejected") and status in ("running", "queued"):
                return False

            thinking = self._safe_json_loads(row["thinking_json"], [])
            entry = None
            if message:
                entry = {"ts": now, "phase": phase or "step", "message": message, "detail": detail}
                thinking.append(entry)
                if len(thinking) > 120:
                    del thinking[:-120]

            fields = ["thinking_json = ?", "updated_at = ?"]
            vals: List[Any] = [json.dumps(thinking), now]
            if status is not None:
                fields.append("status = ?")
                vals.append(status)
                if status in ("completed", "failed", "cancelled", "rejected"):
                    fields.append("completed_at = ?")
                    vals.append(now)
            if current_step is not None:
                fields.append("current_step = ?")
                vals.append(current_step)
            if progress_current is not None:
                fields.append("progress_current = ?")
                vals.append(int(progress_current))
            if progress_total is not None:
                fields.append("progress_total = ?")
                vals.append(int(progress_total))
            if report_markdown is not None:
                fields.append("report_markdown = ?")
                vals.append(report_markdown)
            if spoken_summary is not None:
                fields.append("spoken_summary = ?")
                vals.append(spoken_summary)
            if error is not None:
                fields.append("error = ?")
                vals.append(error)
            vals.append(job_id)

            await db.execute(f"UPDATE background_jobs SET {', '.join(fields)} WHERE id = ?", tuple(vals))
            await db.commit()
            title = row["title"]
            total_out = progress_total if progress_total is not None else (row["progress_total"] or 1)
        finally:
            await db.close()

        if entry is not None:
            await hub.broadcast({
                "type": "bg_job_thinking",
                "job_id": job_id,
                "entry": entry,
                "status": status,
                "progress_current": progress_current,
                "progress_total": total_out,
                "current_step": current_step,
            })
        if broadcast_type == "bg_job_completed":
            await hub.broadcast({
                "type": "bg_job_completed",
                "job_id": job_id,
                "title": title,
                "report_path": None,
                "spoken_summary": spoken_summary or "",
                "summary": summary_text or "",
            })
        elif broadcast_type == "bg_job_failed":
            await hub.broadcast({
                "type": "bg_job_failed",
                "job_id": job_id,
                "title": title,
                "error": error or "Task failed",
            })
        elif broadcast_type == "bg_job_cancelled":
            await hub.broadcast({"type": "bg_job_cancelled", "job_id": job_id})
        return True

    async def list_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        db = await get_db()
        try:
            cur = await db.execute(
                """SELECT id, title, instruction, mode, folder_path, status,
                          progress_current, progress_total, current_step,
                          report_path, spoken_summary, error,
                          created_at, updated_at, completed_at,
                          thinking_json, summaries_json
                   FROM background_jobs
                   ORDER BY created_at DESC
                   LIMIT ?""",
                (max(1, min(limit, 100)),),
            )
            rows = await cur.fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["thinking"] = self._safe_json_loads(d.pop("thinking_json", "[]"), [])
                d["summaries"] = self._safe_json_loads(d.pop("summaries_json", "[]"), [])
                out.append(d)
            return out
        finally:
            await db.close()

    async def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        db = await get_db()
        try:
            cur = await db.execute("SELECT * FROM background_jobs WHERE id = ?", (job_id,))
            row = await cur.fetchone()
            if not row:
                return None
            d = dict(row)
            d["thinking"] = self._safe_json_loads(d.pop("thinking_json", "[]"), [])
            d["summaries"] = self._safe_json_loads(d.pop("summaries_json", "[]"), [])
            return d
        finally:
            await db.close()

    async def list_reports(self, limit: int = 40) -> List[Dict[str, Any]]:
        db = await get_db()
        try:
            cur = await db.execute(
                """SELECT id, title, instruction, folder_path, report_path, spoken_summary,
                          report_markdown, created_at, completed_at, summaries_json
                   FROM background_jobs
                   WHERE report_markdown IS NOT NULL AND report_markdown != ''
                   ORDER BY COALESCE(completed_at, updated_at) DESC
                   LIMIT ?""",
                (max(1, min(limit, 100)),),
            )
            rows = await cur.fetchall()
            out = []
            for r in rows:
                d = dict(r)
                summaries = self._safe_json_loads(d.pop("summaries_json", "[]"), [])
                d["item_count"] = len(summaries)
                d["preview"] = (d.get("report_markdown") or "")[:260].strip()
                out.append(d)
            return out
        finally:
            await db.close()

    @staticmethod
    def _safe_json_loads(raw: Any, fallback: Any) -> Any:
        if not raw:
            return fallback
        try:
            return json.loads(raw)
        except Exception:
            return fallback

    async def _append_thinking(
        self,
        job_id: str,
        thinking: List[Dict[str, str]],
        phase: str,
        message: str,
        detail: str = "",
        status: Optional[str] = None,
        progress_current: Optional[int] = None,
        progress_total: Optional[int] = None,
        current_step: Optional[str] = None,
    ) -> None:
        entry = {"ts": _now_iso(), "phase": phase, "message": message, "detail": detail}
        thinking.append(entry)
        # Keep the last 120 thinking entries so payload stays fast
        if len(thinking) > 120:
            del thinking[:-120]

        fields = ["thinking_json = ?", "updated_at = ?"]
        vals: List[Any] = [json.dumps(thinking), entry["ts"]]
        if status is not None:
            fields.append("status = ?")
            vals.append(status)
        if progress_current is not None:
            fields.append("progress_current = ?")
            vals.append(int(progress_current))
        if progress_total is not None:
            fields.append("progress_total = ?")
            vals.append(int(progress_total))
        if current_step is not None:
            fields.append("current_step = ?")
            vals.append(current_step)
        vals.append(job_id)

        db = await get_db()
        try:
            where = "id = ?"
            if status in ("queued", "running"):
                where += " AND status NOT IN ('cancelled', 'failed', 'completed', 'rejected')"
            await db.execute(f"UPDATE background_jobs SET {', '.join(fields)} WHERE {where}", tuple(vals))
            await db.commit()
        finally:
            await db.close()

        await hub.broadcast({
            "type": "bg_job_thinking",
            "job_id": job_id,
            "entry": entry,
            "status": status,
            "progress_current": progress_current,
            "progress_total": progress_total,
            "current_step": current_step,
        })

    async def _save_job_result(
        self,
        job_id: str,
        *,
        status: str,
        summaries: Optional[List[Dict[str, Any]]] = None,
        report_markdown: Optional[str] = None,
        report_path: Optional[str] = None,
        spoken_summary: Optional[str] = None,
        error: Optional[str] = None,
        current_step: Optional[str] = None,
        progress_current: Optional[int] = None,
        progress_total: Optional[int] = None,
    ) -> None:
        now = _now_iso()
        fields = ["status = ?", "updated_at = ?"]
        vals: List[Any] = [status, now]
        if summaries is not None:
            fields.append("summaries_json = ?")
            vals.append(json.dumps(summaries))
        if report_markdown is not None:
            fields.append("report_markdown = ?")
            vals.append(report_markdown)
        if report_path is not None:
            fields.append("report_path = ?")
            vals.append(report_path)
        if spoken_summary is not None:
            fields.append("spoken_summary = ?")
            vals.append(spoken_summary)
        if error is not None:
            fields.append("error = ?")
            vals.append(error)
        if current_step is not None:
            fields.append("current_step = ?")
            vals.append(current_step)
        if progress_current is not None:
            fields.append("progress_current = ?")
            vals.append(int(progress_current))
        if progress_total is not None:
            fields.append("progress_total = ?")
            vals.append(int(progress_total))
        if status in ("completed", "failed", "cancelled", "rejected"):
            fields.append("completed_at = ?")
            vals.append(now)
        vals.append(job_id)

        where_clause = "id = ?"
        if status in ("queued", "running"):
            where_clause += " AND status NOT IN ('cancelled', 'failed', 'completed', 'rejected')"

        db = await get_db()
        try:
            await db.execute(f"UPDATE background_jobs SET {', '.join(fields)} WHERE {where_clause}", tuple(vals))
            await db.commit()
        finally:
            await db.close()

    async def _run_job(
        self,
        *,
        job_id: str,
        title: str,
        instruction: str,
        mode: str,
        folder_path: Optional[str],
        save_report: bool,
        max_files: int,
        cancel_evt: asyncio.Event,
        initial_thinking: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        thinking: List[Dict[str, str]] = list(initial_thinking) if initial_thinking else [{
            "ts": _now_iso(),
            "phase": "queued",
            "message": f"Delegated to background ({mode.replace('_', ' ')}).",
            "detail": folder_path or "",
        }]
        try:
            if mode == "folder_report":
                await self._execute_folder_report(
                    job_id=job_id,
                    title=title,
                    instruction=instruction,
                    folder_path=folder_path,
                    save_report=save_report,
                    max_files=max_files,
                    thinking=thinking,
                    cancel_evt=cancel_evt,
                )
            else:
                await self._execute_agent_task(
                    job_id=job_id,
                    title=title,
                    instruction=instruction,
                    save_report=save_report,
                    thinking=thinking,
                    cancel_evt=cancel_evt,
                )
        except asyncio.CancelledError:
            already_broadcasted = job_id in self._cancel_broadcasted
            if not already_broadcasted:
                self._cancel_broadcasted.add(job_id)
                await self._append_thinking(
                    job_id, thinking, "cancelled", "Background task cancelled by user.",
                    status="cancelled", current_step="Cancelled by user",
                )
                await self._save_job_result(job_id, status="cancelled", current_step="Cancelled by user")
                await hub.broadcast({"type": "bg_job_cancelled", "job_id": job_id})
        except Exception as exc:
            err_msg = str(exc) or "Background execution failed"
            await self._append_thinking(
                job_id, thinking, "error", f"Task failed: {err_msg}",
                status="failed", current_step="Failed",
            )
            await self._save_job_result(job_id, status="failed", error=err_msg, current_step="Failed")
            await hub.broadcast({"type": "bg_job_failed", "job_id": job_id, "title": title, "error": err_msg})
            await hub.emit_task_notification(
                task_id=job_id,
                status="failed",
                title=title,
                summary=err_msg,
                spoken_summary=normalize_for_speech(f"Background task failed: {err_msg}", max_chars=200),
                source="background",
            )
        finally:
            self._tasks.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
            self._cancel_broadcasted.discard(job_id)

    def _discover_files(self, folder: str, max_files: int) -> List[Path]:
        root = Path(folder)
        found: List[Path] = []
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            if entry.name.startswith(".") or entry.name.startswith(REPORT_PREFIX):
                continue
            if entry.suffix.lower() in READABLE_DOC_EXTENSIONS:
                found.append(entry)
            if len(found) >= max_files:
                break
        return found

    async def _summarize_single_text(self, filename: str, text: str, instruction: str) -> str:
        snippet = text.strip()
        if len(snippet) > MAX_FILE_CHARS:
            snippet = snippet[:MAX_FILE_CHARS] + "\n[...truncated...]"

        if not self._llm:
            return snippet[:320].replace("\n", " ").strip() + ("…" if len(snippet) > 320 else "")

        prompt = (
            f"You are analyzing files in the background for the user's request:\n"
            f'"{instruction}"\n\n'
            f"Summarize the document below concisely (3-5 crisp bullet points: key profile/topic, "
            f"notable strengths/metrics, and any important dates/tags). Be strictly factual.\n\n"
            f"File: {filename}\n---\n{snippet}\n---"
        )
        res = await self._llm.chat(
            messages=[
                {"role": "system", "content": "You produce concise, accurate Markdown bullet summaries."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=512,
        )
        if res.get("error"):
            return f"*LLM summary unavailable ({res['error']}). Excerpt:* {snippet[:260].replace(chr(10), ' ')}"
        return (res.get("content") or "").strip() or snippet[:260].replace("\n", " ")

    async def _synthesize_final_report(
        self,
        title: str,
        instruction: str,
        folder_path: str,
        summaries: List[Dict[str, Any]],
    ) -> Tuple[str, str]:
        """Build final executive Markdown report + short spoken summary."""
        now_label = datetime.now().strftime("%Y-%m-%d %H:%M")
        digest_lines = []
        for idx, s in enumerate(summaries, 1):
            digest_lines.append(f"### {idx}. {s['name']}\n{s['summary']}")
        joined_digest = "\n\n".join(digest_lines)

        exec_summary = ""
        if self._llm and summaries:
            prompt = (
                f'User directive: "{instruction}"\n'
                f"Folder: {folder_path}\n"
                f"Documents analyzed ({len(summaries)}):\n\n"
                f"{joined_digest[:12000]}\n\n"
                "Write a concise **Executive Summary & Key Takeaways** section (1 short paragraph + 3-5 bullet takeaways, "
                "highlighting top standouts or patterns). Do NOT repeat every full bullet verbatim."
            )
            res = await self._llm.chat(
                messages=[
                    {"role": "system", "content": "You write crisp, executive-grade synthesis reports."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.25,
                max_tokens=700,
            )
            if not res.get("error"):
                exec_summary = (res.get("content") or "").strip()

        if not exec_summary:
            exec_summary = (
                f"Analyzed **{len(summaries)}** document(s) in `{folder_path}`. "
                "Review the individual summaries below for full details."
            )

        table_rows = "\n".join(
            f"| {i} | `{s['name']}` | {s['size_label']} | {s['method']} |"
            for i, s in enumerate(summaries, 1)
        )
        cards_md = "\n\n".join(
            f"### {i}. {s['name']}\n"
            f"- **Size:** {s['size_label']}  \n"
            f"- **Extraction:** {s['method']}\n\n"
            f"{s['summary']}"
            for i, s in enumerate(summaries, 1)
        )

        report_md = (
            f"# {title}\n\n"
            f"> Generated by NetRunner Background Companion on {now_label}  \n"
            f"> **Directive:** {instruction}  \n"
            f"> **Folder:** `{folder_path}`  \n"
            f"> **Documents Processed:** {len(summaries)}\n\n"
            f"## Executive Summary\n\n{exec_summary}\n\n"
            f"## Processed Files\n\n"
            f"| # | File | Size | Method |\n"
            f"|---|------|------|--------|\n"
            f"{table_rows}\n\n"
            f"## Individual Summaries\n\n{cards_md}\n"
        )

        first_sentence = re.split(r"(?<=[.!?])\s+", exec_summary.replace("**", "").strip())[0]
        spoken = normalize_for_speech(
            f"Finished analyzing {len(summaries)} files in {Path(folder_path).name}. "
            f"Your final report is ready. {first_sentence}",
            max_chars=240,
        )
        return report_md, spoken

    async def _write_report_safely(self, preferred_folder: str, title: str, content: str) -> Optional[str]:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{REPORT_PREFIX}{_slugify(title)}_{stamp}.md"
        candidates = [
            os.path.join(preferred_folder, filename),
            os.path.join(str(Path.home() / "Documents" / "NetRunner Reports"), filename),
        ]
        for target in candidates:
            allowed, _ = self._validate_policy("write_file", [target])
            if not allowed:
                continue
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(content)
                return target
            except OSError:
                continue
        return None

    async def _execute_folder_report(
        self,
        *,
        job_id: str,
        title: str,
        instruction: str,
        folder_path: Optional[str],
        save_report: bool,
        max_files: int,
        thinking: List[Dict[str, str]],
        cancel_evt: asyncio.Event,
    ) -> None:
        if not folder_path or not os.path.isdir(folder_path):
            raise ValueError(
                f"Folder not found: {folder_path or '(none detected)'}. "
                "Specify a valid folder path in your request or folder picker."
            )

        allowed, reason = self._validate_policy("read_file", [folder_path])
        if not allowed:
            raise PermissionError(f"Policy denied reading folder '{folder_path}': {reason}")

        await self._append_thinking(
            job_id, thinking, "scanning",
            f"Scanning folder {Path(folder_path).name} for readable documents…",
            detail=folder_path, status="running", progress_current=0, progress_total=1,
            current_step="Scanning folder…",
        )

        files = self._discover_files(folder_path, max_files)
        if not files:
            raise ValueError(f"No readable documents found in '{folder_path}'.")

        total = len(files) + 1  # +1 for final synthesis report
        await self._append_thinking(
            job_id, thinking, "planning",
            f"Found {len(files)} document(s). Reading and summarizing each in the background.",
            detail=", ".join(f.name for f in files[:8]) + ("…" if len(files) > 8 else ""),
            progress_current=0, progress_total=total,
            current_step=f"Queued {len(files)} files",
        )

        summaries: List[Dict[str, Any]] = []
        for idx, file_path in enumerate(files, 1):
            if cancel_evt.is_set():
                raise asyncio.CancelledError()

            f_str = str(file_path)
            ok, f_reason = self._validate_policy("read_file", [f_str])
            if not ok:
                await self._append_thinking(
                    job_id, thinking, "skip",
                    f"Skipped {file_path.name} (policy denied: {f_reason}).",
                    progress_current=idx, progress_total=total,
                    current_step=f"Skipped {file_path.name}",
                )
                continue

            await self._append_thinking(
                job_id, thinking, "reading",
                f"Reading [{idx}/{len(files)}] {file_path.name}…",
                detail=f_str,
                progress_current=idx - 1, progress_total=total,
                current_step=f"Analyzing {file_path.name}",
            )

            extraction = await asyncio.to_thread(extract_text_from_file, f_str, 20)
            raw_text = (extraction.get("text") or "").strip()
            size_label = _format_size_kb(file_path.stat().st_size)

            if not raw_text:
                summary_text = f"No extractable text ({extraction.get('error') or 'empty/unsupported content'})."
            else:
                await self._append_thinking(
                    job_id, thinking, "summarizing",
                    f"Summarizing {file_path.name} ({len(raw_text):,} chars)…",
                    detail=extraction.get("method", "unknown"),
                    progress_current=idx - 1, progress_total=total,
                    current_step=f"Summarizing {file_path.name}",
                )
                summary_text = await self._summarize_single_text(file_path.name, raw_text, instruction)

            summaries.append({
                "name": file_path.name,
                "path": f_str,
                "size_label": size_label,
                "method": extraction.get("method") or "unknown",
                "chars": len(raw_text),
                "summary": summary_text,
            })

            await self._save_job_result(
                job_id, status="running", summaries=summaries,
                progress_current=idx, progress_total=total,
                current_step=f"Summarized {file_path.name}",
            )
            await hub.broadcast({
                "type": "bg_job_progress",
                "job_id": job_id,
                "progress_current": idx,
                "progress_total": total,
                "percent": round((idx / total) * 100),
                "current_step": f"Summarized {file_path.name}",
                "item_count": len(summaries),
            })

        if cancel_evt.is_set():
            raise asyncio.CancelledError()

        if not summaries:
            raise PermissionError(
                f"No permitted readable documents remained in '{folder_path}' after policy checks."
            )

        await self._append_thinking(
            job_id, thinking, "synthesizing",
            f"Synthesizing final report across {len(summaries)} summarized document(s)…",
            progress_current=len(files), progress_total=total,
            current_step="Writing final report…",
        )

        report_md, spoken = await self._synthesize_final_report(title, instruction, folder_path, summaries)
        if cancel_evt.is_set():
            raise asyncio.CancelledError()
        report_path = await self._write_report_safely(folder_path, title, report_md) if save_report else None

        done_msg = f"Completed final report for {len(summaries)} file(s)."
        if report_path:
            done_msg += f" Saved to {report_path}."
        await self._append_thinking(
            job_id, thinking, "completed", done_msg,
            detail=report_path or "",
            status="completed", progress_current=total, progress_total=total,
            current_step="Report ready",
        )
        await self._save_job_result(
            job_id,
            status="completed",
            summaries=summaries,
            report_markdown=report_md,
            report_path=report_path,
            spoken_summary=spoken,
            progress_current=total,
            progress_total=total,
            current_step="Report ready",
        )

        await hub.broadcast({
            "type": "bg_job_completed",
            "job_id": job_id,
            "title": title,
            "report_path": report_path,
            "spoken_summary": spoken,
            "summary": f"Summarized {len(summaries)} document(s) in {Path(folder_path).name}.",
            "item_count": len(summaries),
        })
        await hub.emit_task_notification(
            task_id=job_id,
            status="completed",
            title=title,
            summary=f"Summarized {len(summaries)} document(s). Final report is ready.",
            spoken_summary=spoken,
            source="background",
        )

    async def _execute_agent_task(
        self,
        *,
        job_id: str,
        title: str,
        instruction: str,
        save_report: bool,
        thinking: List[Dict[str, str]],
        cancel_evt: asyncio.Event,
    ) -> None:
        if not self._planner or not self._executor:
            raise RuntimeError("Agent planner/executor not initialized")

        await self._append_thinking(
            job_id, thinking, "planning",
            "Planning autonomous execution steps…",
            status="running", progress_current=0, progress_total=2,
            current_step="Drafting plan…",
        )

        plan_res = await self._planner.create_plan(instruction)
        if not plan_res.get("success"):
            raise RuntimeError(plan_res.get("error", "Planning failed"))

        plan = plan_res["plan"]
        steps = plan.get("steps") or []
        tier = plan.get("max_risk_tier", RISK_READ_ONLY)
        total = max(len(steps) + 1, 2)

        await self._append_thinking(
            job_id, thinking, "plan_ready",
            f"Prepared {len(steps)} step(s) (risk tier: {tier}).",
            detail=plan.get("summary") or "",
            progress_current=0, progress_total=total,
            current_step=f"Plan ready ({len(steps)} steps)",
        )

        # Insert matching tasks row so executions FK and Companion approve flow work cleanly
        now_task = _now_iso()
        db_task = await get_db()
        try:
            task_status = (
                "awaiting_approval"
                if (plan.get("has_destructive_steps") or tier != RISK_READ_ONLY)
                else "executing"
            )
            await db_task.execute(
                """INSERT OR IGNORE INTO tasks
                   (id, user_input, goal, status, plan_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (job_id, instruction, plan.get("goal") or title, task_status, json.dumps(plan), now_task, now_task),
            )
            await db_task.commit()
        finally:
            await db_task.close()

        # Safety invariant: NEVER auto-run mutating or destructive plans in the background
        if plan.get("has_destructive_steps") or tier != RISK_READ_ONLY:
            msg = (
                f"Paused for your approval: plan includes '{tier}' action(s). "
                "Approve in Companion or Mission Control to proceed."
            )
            await self._append_thinking(
                job_id, thinking, "approval", msg,
                status="awaiting_approval", current_step="Awaiting approval",
            )
            await self._save_job_result(
                job_id, status="awaiting_approval", current_step="Awaiting approval",
                spoken_summary=normalize_for_speech(msg, max_chars=200),
            )
            await hub.emit_permission_required(
                task_id=job_id,
                conversation_id=None,
                plan=plan,
                spoken_prompt=normalize_for_speech(
                    f"Background task {title} needs approval before making changes. {plan.get('summary', '')}",
                    max_chars=220,
                ),
            )
            return

        done_count = 0

        async def _on_step(idx, result):
            nonlocal done_count
            done_count = idx + 1
            if cancel_evt.is_set():
                raise asyncio.CancelledError()
            await self._append_thinking(
                job_id, thinking, "step",
                f"Executed [{done_count}/{len(steps)}] {result.get('tool')}: {result.get('status')}",
                detail=str(result.get("message") or result.get("error") or "")[:240],
                progress_current=done_count, progress_total=total,
                current_step=f"Step {done_count}/{len(steps)}: {result.get('tool')}",
            )
            await hub.broadcast({
                "type": "bg_job_progress",
                "job_id": job_id,
                "progress_current": done_count,
                "progress_total": total,
                "percent": round((done_count / total) * 100),
                "current_step": f"Step {done_count}/{len(steps)}",
            })

        report = await self._executor.execute_plan(
            job_id, plan, on_step_complete=_on_step, approved=False
        )
        synthesis_summary = ""
        if self._synthesizer:
            syn_res = await self._synthesizer.process(instruction, plan, report)
            synthesis_summary = (syn_res.get("synthesis") or {}).get("summary", "")

        if not synthesis_summary:
            synthesis_summary = f"Completed {report.get('completed_steps', 0)} step(s)."

        now_label = datetime.now().strftime("%Y-%m-%d %H:%M")
        step_lines = "\n".join(
            f"- **Step {i + 1} (`{s.get('tool')}`)** — {s.get('status')}: {s.get('message') or s.get('error') or ''}"
            for i, s in enumerate(report.get("steps") or [])
        )
        report_md = (
            f"# {title}\n\n"
            f"> Completed by NetRunner Background Companion on {now_label}  \n"
            f"> **Directive:** {instruction}\n\n"
            f"## Summary\n\n{synthesis_summary}\n\n"
            f"## Execution Log\n\n{step_lines or '_No steps executed._'}\n"
        )
        report_path = (
            await self._write_report_safely(
                str(Path.home() / "Documents" / "NetRunner Reports"), title, report_md
            )
            if save_report
            else None
        )
        spoken = normalize_for_speech(f"Background task finished. {synthesis_summary}", max_chars=220)

        await self._append_thinking(
            job_id, thinking, "completed", "Background task finished and report compiled.",
            detail=report_path or "",
            status="completed", progress_current=total, progress_total=total,
            current_step="Complete",
        )
        await self._save_job_result(
            job_id,
            status="completed",
            report_markdown=report_md,
            report_path=report_path,
            spoken_summary=spoken,
            progress_current=total,
            progress_total=total,
            current_step="Complete",
        )
        db_done = await get_db()
        try:
            await db_done.execute(
                "UPDATE tasks SET status='completed', result_json=?, updated_at=? WHERE id=?",
                (json.dumps(report, default=str), _now_iso(), job_id),
            )
            await db_done.commit()
        finally:
            await db_done.close()
        await hub.broadcast({
            "type": "bg_job_completed",
            "job_id": job_id,
            "title": title,
            "report_path": report_path,
            "spoken_summary": spoken,
            "summary": synthesis_summary,
        })
        await hub.emit_task_notification(
            task_id=job_id,
            status="completed",
            title=title,
            summary=synthesis_summary,
            spoken_summary=spoken,
            source="background",
        )


background_runner = BackgroundRunner()
