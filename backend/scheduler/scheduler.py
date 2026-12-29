"""
Task Scheduler — SQLite-backed cron-like automation engine.

Features:
  - Schedule tasks at intervals, cron expressions, or specific datetime
  - File-change triggers (via polling or watchdog)
  - Folder watchers
  - Persistent storage of all scheduled jobs
  - Background worker loop
"""

import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timedelta
from typing import Callable, Optional

import aiosqlite

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "scheduler.db")


# ── DB helpers ────────────────────────────────────────────────────────────────

async def _get_db() -> aiosqlite.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("PRAGMA busy_timeout=5000;")
    return db


async def init_scheduler_db():
    """Create scheduler tables if they don't exist."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys=ON")
        await db.execute("PRAGMA busy_timeout=5000;")
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS scheduled_jobs (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                description TEXT,
                trigger_type TEXT NOT NULL,
                trigger_data TEXT NOT NULL,
                action_type  TEXT NOT NULL,
                action_data  TEXT NOT NULL,
                enabled      INTEGER DEFAULT 1,
                last_run     TEXT,
                next_run     TEXT,
                run_count    INTEGER DEFAULT 0,
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_runs (
                id          TEXT PRIMARY KEY,
                job_id      TEXT NOT NULL,
                started_at  TEXT NOT NULL,
                finished_at TEXT,
                status      TEXT,
                output      TEXT,
                error       TEXT,
                FOREIGN KEY (job_id) REFERENCES scheduled_jobs(id)
            );
        """)
        await db.commit()


# ── Cron & Interval next-run calculation ──────────────────────────────────────

def _parse_cron_field(field: str, min_val: int, max_val: int) -> set:
    """Parse one 5-field cron component (*, */n, a-b, a-b/n, comma-separated)."""
    values = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError(f"Invalid cron step: {part}")
        else:
            base = part

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = int(a), int(b)
        else:
            val = int(base)
            if val < min_val or val > max_val:
                raise ValueError(f"Cron value {val} out of range [{min_val}, {max_val}]")
            values.add(val)
            continue

        if start < min_val or end > max_val or start > end:
            raise ValueError(f"Cron range {start}-{end} out of range [{min_val}, {max_val}]")
        values.update(range(start, end + 1, step))

    if not values:
        raise ValueError(f"Empty cron field: {field}")
    return values


def _next_run_from_cron(expr: str, after: Optional[datetime] = None) -> datetime:
    """Compute the next execution datetime for a standard 5-field cron expression."""
    parts = expr.strip().split()
    if len(parts) != 5:
        raise ValueError(f"Cron expression must have 5 fields (min hour dom month dow): '{expr}'")

    minutes = _parse_cron_field(parts[0], 0, 59)
    hours = _parse_cron_field(parts[1], 0, 23)
    doms = _parse_cron_field(parts[2], 1, 31)
    months = _parse_cron_field(parts[3], 1, 12)
    # Standard cron allows 0-7 where 0 and 7 are both Sunday; Python weekday(): Mon=0..Sun=6
    raw_dows = _parse_cron_field(parts[4], 0, 7)
    dows = {(d - 1) % 7 if d != 0 else 6 for d in raw_dows}  # map cron Sun=0/7->6, Mon=1->0..Sat=6->5

    dom_wildcard = parts[2].strip() == "*"
    dow_wildcard = parts[4].strip() == "*"

    cursor = (after or datetime.now()).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = cursor + timedelta(days=366)

    while cursor <= limit:
        if cursor.month not in months:
            # Advance to 1st of next month
            if cursor.month == 12:
                cursor = cursor.replace(year=cursor.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                cursor = cursor.replace(month=cursor.month + 1, day=1, hour=0, minute=0)
            continue

        dom_match = cursor.day in doms
        dow_match = cursor.weekday() in dows
        if dom_wildcard and dow_wildcard:
            day_ok = True
        elif dom_wildcard:
            day_ok = dow_match
        elif dow_wildcard:
            day_ok = dom_match
        else:
            day_ok = dom_match or dow_match

        if not day_ok:
            cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0)
            continue

        if cursor.hour not in hours:
            cursor = (cursor + timedelta(hours=1)).replace(minute=0)
            continue

        if cursor.minute not in minutes:
            cursor += timedelta(minutes=1)
            continue

        return cursor

    raise ValueError(f"No matching run time within 1 year for cron '{expr}'")


def _next_run_from_interval(interval_seconds: float, last_run: Optional[str]) -> datetime:
    if last_run:
        lr = datetime.fromisoformat(last_run)
        nxt = lr + timedelta(seconds=interval_seconds)
        if nxt < datetime.now():
            nxt = datetime.now() + timedelta(seconds=interval_seconds)
        return nxt
    return datetime.now() + timedelta(seconds=interval_seconds)


def _parse_interval(spec: str) -> float:
    """Parse human-readable intervals like '5m', '2h', '1d', '30s'."""
    spec = spec.strip().lower()
    if spec.endswith("s"):
        return float(spec[:-1])
    if spec.endswith("m"):
        return float(spec[:-1]) * 60
    if spec.endswith("h"):
        return float(spec[:-1]) * 3600
    if spec.endswith("d"):
        return float(spec[:-1]) * 86400
    try:
        return float(spec)
    except ValueError:
        return 3600.0


def _compute_next_run(trigger_type: str, trigger_data: dict, now: Optional[datetime] = None) -> Optional[str]:
    ref = now or datetime.now()
    if trigger_type == "interval":
        interval = _parse_interval(str(trigger_data.get("interval", "1h")))
        return (ref + timedelta(seconds=interval)).isoformat()
    if trigger_type == "datetime":
        return trigger_data.get("datetime", ref.isoformat())
    if trigger_type == "cron":
        expr = trigger_data.get("cron", "")
        if not expr:
            raise ValueError("Cron trigger requires 'cron' expression in trigger_data")
        return _next_run_from_cron(expr, ref).isoformat()
    return None


# ── Scheduler Service ─────────────────────────────────────────────────────────

class SchedulerService:
    """Background task scheduler."""

    def __init__(self):
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._on_execute: Optional[Callable] = None  # callback(job, run_result)
        self._planner = None
        self._executor = None
        self._synthesizer = None
        self._policy_engine = None
        self._in_flight: set = set()

    def set_executor(self, callback: Callable):
        self._on_execute = callback

    def set_agent(self, planner, executor, synthesizer=None):
        """Inject Planner, Executor, and optional Synthesizer for agent_task jobs."""
        self._planner = planner
        self._executor = executor
        self._synthesizer = synthesizer
        self._policy_engine = getattr(executor, "policy", None)

    async def start(self):
        await init_scheduler_db()
        self._running = True
        self._task = asyncio.create_task(self._loop())

    def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()

    async def _loop(self):
        """Main scheduler loop — runs every 10 seconds."""
        while self._running:
            try:
                await self._tick()
            except Exception as e:
                print(f"⚠️  Scheduler error: {e}")
            await asyncio.sleep(10)

    async def _tick(self):
        """Check and execute due jobs (ignoring manual/disabled/unscheduled jobs)."""
        now = datetime.now()
        db = await _get_db()
        try:
            cursor = await db.execute(
                "SELECT * FROM scheduled_jobs WHERE enabled=1 AND next_run IS NOT NULL AND next_run <= ?",
                (now.isoformat(),),
            )
            jobs = [dict(r) for r in await cursor.fetchall()]
        finally:
            await db.close()

        for job in jobs:
            job_id = job["id"]
            if job_id in self._in_flight:
                continue
            self._in_flight.add(job_id)
            asyncio.create_task(self._run_job(job))

    async def _run_job(self, job: dict):
        job_id = job["id"]
        self._in_flight.add(job_id)
        try:
            await self._run_job_inner(job)
        finally:
            self._in_flight.discard(job_id)

    async def _run_job_inner(self, job: dict):
        run_id = _uuid()
        started = datetime.now().isoformat()
        action_data = json.loads(job["action_data"])
        trigger_data = json.loads(job["trigger_data"])

        output, error, status = "", "", "success"
        try:
            result = await self._execute_action(job["action_type"], action_data, job_name=job.get("name", ""))
            output = str(result)
        except Exception as e:
            error = str(e)
            status = "error"

        finished_dt = datetime.now()
        finished = finished_dt.isoformat()

        # Calculate next run (and disable one-shot datetime jobs after firing)
        next_run = None
        new_enabled = job.get("enabled", 1)
        if job["trigger_type"] == "interval":
            interval = _parse_interval(str(trigger_data.get("interval", "1h")))
            next_run = (finished_dt + timedelta(seconds=interval)).isoformat()
        elif job["trigger_type"] == "cron":
            try:
                next_run = _next_run_from_cron(trigger_data.get("cron", ""), finished_dt).isoformat()
            except Exception as e:
                error = (error + f" | Cron next_run error: {e}").strip(" |")
                new_enabled = 0
        elif job["trigger_type"] == "datetime":
            next_run = None
            new_enabled = 0  # one-shot completed

        db = await _get_db()
        try:
            await db.execute(
                """INSERT INTO job_runs (id, job_id, started_at, finished_at, status, output, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, job["id"], started, finished, status, output[:4096], error[:2048]),
            )
            await db.execute(
                """UPDATE scheduled_jobs SET last_run=?, next_run=?, enabled=?, run_count=run_count+1,
                   updated_at=? WHERE id=?""",
                (finished, next_run, new_enabled, finished, job["id"]),
            )
            await db.commit()
        finally:
            await db.close()

        # Fire callback if set
        if self._on_execute:
            try:
                await self._on_execute(job, {"status": status, "output": output, "error": error})
            except Exception:
                pass

    async def _execute_action(self, action_type: str, action_data: dict, job_name: str = "") -> str:
        if action_type == "shell":
            cmd = action_data.get("command", "")
            if self._policy_engine:
                from agent.executor import Executor
                paths = Executor._extract_paths_from_args("terminal_session", {"command": cmd})
                pol = self._policy_engine.validate_action("terminal_session", paths)
                if not pol["allowed"]:
                    raise PermissionError(f"Policy denied scheduled shell command: {pol['reason']}")
                if pol.get("requires_approval") and not action_data.get("approved"):
                    raise PermissionError(
                        "Scheduled shell command requires explicit pre-approval (set action_data.approved=true)."
                    )
            r = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(r.communicate(), timeout=300)
            out_s = stdout.decode(errors="replace")
            err_s = stderr.decode(errors="replace")
            if r.returncode != 0:
                raise RuntimeError(f"Exit code {r.returncode}: {err_s or out_s}")
            return out_s or err_s

        elif action_type == "agent_task":
            message = (action_data.get("message") or "").strip()
            if not message:
                raise ValueError("agent_task requires 'message' in action_data")
            if not self._planner or not self._executor:
                raise RuntimeError("Agent planner/executor is not initialized on SchedulerService")

            plan_result = await self._planner.create_plan(message)
            if not plan_result.get("success") or not plan_result.get("plan"):
                raise RuntimeError(plan_result.get("error", "Planning failed for scheduled agent_task"))

            plan = plan_result["plan"]
            task_id = str(uuid.uuid4())
            now_iso = datetime.now().isoformat()

            from database.models import get_db
            db = await get_db()
            try:
                await db.execute(
                    """INSERT INTO tasks (id, user_input, goal, status, plan_json, created_at, updated_at)
                       VALUES (?, ?, ?, 'executing', ?, ?, ?)""",
                    (task_id, f"[Scheduled: {job_name}] {message}", plan.get("goal", ""), json.dumps(plan), now_iso, now_iso),
                )
                await db.commit()
            finally:
                await db.close()

            report = await self._executor.execute_plan(task_id, plan, approved=False)
            if report.get("status") == "awaiting_approval" or report.get("awaiting_approval"):
                raise PermissionError(
                    f"Scheduled agent_task '{job_name}' paused: step requires user approval."
                )
            summary = f"Task {task_id}: {report.get('completed_steps', 0)}/{report.get('total_steps', 0)} steps completed"
            if self._synthesizer:
                try:
                    synth = await self._synthesizer.process(message, plan, report)
                    synth_summary = synth.get("synthesis", {}).get("summary")
                    if synth_summary:
                        summary = synth_summary
                except Exception:
                    pass

            if report.get("failed_steps", 0) > 0:
                raise RuntimeError(f"{summary} | Errors: {report.get('errors')}")
            return summary

        elif action_type == "notify":
            import shutil as _sh
            import subprocess as _sp
            if _sh.which("notify-send"):
                _sp.run(
                    ["notify-send", action_data.get("title", "NetRunner"), action_data.get("body", "")],
                    timeout=3,
                )
            return "Notification sent"

        return f"Unknown action type: {action_type}"

    # ── CRUD API ────────────────────────────────────────────────────────

    async def create_job(self, job_data: dict) -> dict:
        """Create and persist a new scheduled job."""
        job_id = str(uuid.uuid4())
        now_dt = datetime.now()
        now = now_dt.isoformat()

        trigger_data = job_data.get("trigger_data", {})
        trigger_type = job_data.get("trigger_type", "interval")
        next_run = _compute_next_run(trigger_type, trigger_data, now_dt)

        db = await _get_db()
        try:
            await db.execute(
                """INSERT INTO scheduled_jobs
                   (id, name, description, trigger_type, trigger_data, action_type, action_data,
                    enabled, next_run, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (
                    job_id,
                    job_data.get("name", "Unnamed Job"),
                    job_data.get("description", ""),
                    trigger_type,
                    json.dumps(trigger_data),
                    job_data.get("action_type", "shell"),
                    json.dumps(job_data.get("action_data", {})),
                    next_run,
                    now,
                    now,
                ),
            )
            await db.commit()
        finally:
            await db.close()

        return await self.get_job(job_id)

    async def get_job(self, job_id: str) -> Optional[dict]:
        db = await _get_db()
        try:
            cursor = await db.execute("SELECT * FROM scheduled_jobs WHERE id=?", (job_id,))
            row = await cursor.fetchone()
            return _deserialize_job(dict(row)) if row else None
        finally:
            await db.close()

    async def list_jobs(self) -> list:
        db = await _get_db()
        try:
            cursor = await db.execute("SELECT * FROM scheduled_jobs ORDER BY created_at DESC")
            return [_deserialize_job(dict(r)) for r in await cursor.fetchall()]
        finally:
            await db.close()

    async def update_job(self, job_id: str, updates: dict) -> Optional[dict]:
        existing = await self.get_job(job_id)
        if not existing:
            return None

        db = await _get_db()
        now = datetime.now().isoformat()
        try:
            column_queries = {
                "name": "UPDATE scheduled_jobs SET name=?, updated_at=? WHERE id=?",
                "description": "UPDATE scheduled_jobs SET description=?, updated_at=? WHERE id=?",
                "enabled": "UPDATE scheduled_jobs SET enabled=?, updated_at=? WHERE id=?",
                "trigger_data": "UPDATE scheduled_jobs SET trigger_data=?, updated_at=? WHERE id=?",
                "action_data": "UPDATE scheduled_jobs SET action_data=?, updated_at=? WHERE id=?",
            }
            for key, val in updates.items():
                if key in column_queries:
                    v = json.dumps(val) if isinstance(val, dict) else val
                    await db.execute(column_queries[key], (v, now, job_id))

            if "trigger_data" in updates:
                new_next = _compute_next_run(existing["trigger_type"], updates["trigger_data"])
                await db.execute(
                    "UPDATE scheduled_jobs SET next_run=?, updated_at=? WHERE id=?",
                    (new_next, now, job_id),
                )
            await db.commit()
        finally:
            await db.close()
        return await self.get_job(job_id)

    async def delete_job(self, job_id: str):
        db = await _get_db()
        try:
            await db.execute("DELETE FROM job_runs WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM scheduled_jobs WHERE id=?", (job_id,))
            await db.commit()
        finally:
            await db.close()

    async def get_job_runs(self, job_id: str, limit: int = 20) -> list:
        db = await _get_db()
        try:
            cursor = await db.execute(
                "SELECT * FROM job_runs WHERE job_id=? ORDER BY started_at DESC LIMIT ?",
                (job_id, limit),
            )
            return [dict(r) for r in await cursor.fetchall()]
        finally:
            await db.close()

    async def run_now(self, job_id: str):
        """Trigger a job immediately (regardless of schedule)."""
        job = await self.get_job(job_id)
        if job:
            asyncio.create_task(self._run_job(job))


def _deserialize_job(row: dict) -> dict:
    for field in ("trigger_data", "action_data"):
        if isinstance(row.get(field), str):
            try:
                row[field] = json.loads(row[field])
            except Exception:
                pass
    return row


def _uuid() -> str:
    import uuid
    return str(uuid.uuid4())


# Global instance
scheduler_service = SchedulerService()
