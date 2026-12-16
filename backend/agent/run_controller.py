"""
Agent Run Controller for non-blocking execution, pause/resume, and instant interrupts.

Links asyncio task lifecycle (`cancel_event`, `resumed_event`) with worker-thread
input preemption (`threading.Event`: `input_abort`, `input_pause`) so WebSocket
`cancel`, `pause`, `resume`, and `user_takeover` take effect within milliseconds.
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass, field
from datetime import datetime
import threading
from typing import Deque, Dict, List, Optional, Tuple

from database.models import get_db


@dataclass
class RunHandle:
    task_id: str
    task: Optional[asyncio.Task] = None
    is_gui: bool = False
    state: str = "running"  # running | paused | cancelled | takeover | completed | error
    reason: Optional[str] = None
    cancel_notified: bool = False
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    resumed_event: asyncio.Event = field(default_factory=asyncio.Event)
    input_abort: threading.Event = field(default_factory=threading.Event)
    input_pause: threading.Event = field(default_factory=threading.Event)
    redirect_queue: Deque[str] = field(default_factory=deque)
    redirect_event: asyncio.Event = field(default_factory=asyncio.Event)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def __post_init__(self) -> None:
        # Running initially -> not paused
        self.resumed_event.set()

    def queue_redirect(self, instruction: str) -> None:
        clean = str(instruction or "").strip()
        if clean:
            self.redirect_queue.append(clean)
            self.redirect_event.set()

    def has_redirect(self) -> bool:
        return bool(self.redirect_queue)

    def pop_redirect(self) -> Optional[str]:
        if not self.redirect_queue:
            self.redirect_event.clear()
            return None
        items: List[str] = []
        while self.redirect_queue:
            items.append(self.redirect_queue.popleft())
        self.redirect_event.clear()
        return " | ".join(items)


_CURRENT_RUN: contextvars.ContextVar[Optional[RunHandle]] = contextvars.ContextVar(
    "aegis_current_run", default=None
)


def get_current_run() -> Optional[RunHandle]:
    return _CURRENT_RUN.get()


def get_current_run_events() -> Tuple[Optional[threading.Event], Optional[threading.Event]]:
    """Return (abort_event, pause_event) for the current async/thread context."""
    handle = _CURRENT_RUN.get()
    if handle is None:
        return None, None
    return handle.input_abort, handle.input_pause


class AgentRunController:
    """Registry & coordinator for active agent runs."""

    def __init__(self) -> None:
        self._runs: Dict[str, RunHandle] = {}
        self._order: List[str] = []

    def start_run(
        self,
        task_id: str,
        task: Optional[asyncio.Task] = None,
        is_gui: bool = False,
    ) -> RunHandle:
        existing = self._runs.get(task_id)
        if existing and existing.state in ("running", "paused"):
            if task is not None:
                existing.task = task
            if is_gui:
                existing.is_gui = True
            return existing

        handle = RunHandle(task_id=task_id, task=task, is_gui=is_gui)
        self._runs[task_id] = handle
        if task_id in self._order:
            self._order.remove(task_id)
        self._order.append(task_id)
        return handle

    def attach_task(self, task_id: str, task: asyncio.Task) -> Optional[RunHandle]:
        handle = self._runs.get(task_id)
        if handle:
            handle.task = task
        return handle

    @contextmanager
    def bind_run(self, handle: Optional[RunHandle]):
        token = _CURRENT_RUN.set(handle)
        try:
            yield handle
        finally:
            _CURRENT_RUN.reset(token)

    def get_run(self, task_id: Optional[str] = None) -> Optional[RunHandle]:
        if task_id:
            return self._runs.get(task_id)
        for tid in reversed(self._order):
            h = self._runs.get(tid)
            if h and h.state in ("running", "paused"):
                return h
        return None

    def get_active_runs(self) -> List[RunHandle]:
        return [
            self._runs[tid]
            for tid in self._order
            if tid in self._runs and self._runs[tid].state in ("running", "paused")
        ]

    @staticmethod
    async def mark_cancelled_in_db(task_id: Optional[str] = None) -> List[str]:
        """Update SQLite tasks.status = 'cancelled' for task_id or all in-flight tasks."""
        now = datetime.now().isoformat()
        updated_ids: List[str] = []
        db = await get_db()
        try:
            if task_id:
                cur = await db.execute(
                    """UPDATE tasks SET status='cancelled', updated_at=?
                       WHERE id=? AND status IN ('pending', 'awaiting_approval', 'executing')""",
                    (now, task_id),
                )
                if cur.rowcount and cur.rowcount > 0:
                    updated_ids.append(task_id)
            else:
                cur = await db.execute(
                    "SELECT id FROM tasks WHERE status IN ('pending', 'awaiting_approval', 'executing')"
                )
                rows = await cur.fetchall()
                updated_ids = [r["id"] for r in rows]
                if updated_ids:
                    await db.execute(
                        """UPDATE tasks SET status='cancelled', updated_at=?
                           WHERE status IN ('pending', 'awaiting_approval', 'executing')""",
                        (now,),
                    )
            await db.commit()
        finally:
            await db.close()
        return updated_ids

    async def cancel(
        self,
        task_id: Optional[str] = None,
        reason: str = "cancelled",
        user_takeover: bool = False,
        mark_notified: bool = False,
    ) -> List[str]:
        """
        Immediately signal abort to any worker thread and cancel the asyncio Task(s).
        If task_id is None, cancels all active runs and marks in-flight DB tasks cancelled.
        """
        targets: List[RunHandle] = []
        if task_id:
            h = self._runs.get(task_id)
            if h:
                targets.append(h)
        else:
            targets = self.get_active_runs()

        cancelled_ids: List[str] = []
        for h in targets:
            h.reason = reason
            h.state = "takeover" if user_takeover else "cancelled"
            if mark_notified:
                h.cancel_notified = True
            h.input_abort.set()
            h.input_pause.clear()
            h.pause_event.clear()
            h.resumed_event.set()
            h.cancel_event.set()
            if h.task and not h.task.done():
                h.task.cancel()
            cancelled_ids.append(h.task_id)

        db_ids = await self.mark_cancelled_in_db(task_id)
        for tid in db_ids:
            if tid not in cancelled_ids:
                cancelled_ids.append(tid)
        if task_id and task_id not in cancelled_ids:
            cancelled_ids.append(task_id)
        return cancelled_ids

    async def pause(self, task_id: Optional[str] = None) -> Optional[RunHandle]:
        h = self.get_run(task_id)
        if not h or h.state not in ("running", "paused"):
            return None
        h.state = "paused"
        h.input_pause.set()
        h.pause_event.set()
        h.resumed_event.clear()
        return h

    async def resume(self, task_id: Optional[str] = None) -> Optional[RunHandle]:
        h = self.get_run(task_id)
        if not h or h.state != "paused":
            return None
        h.state = "running"
        h.input_pause.clear()
        h.pause_event.clear()
        h.resumed_event.set()
        return h

    async def redirect(self, instruction: str, task_id: Optional[str] = None) -> Optional[RunHandle]:
        """Queue a mid-run spoken/typed redirection without restarting the task."""
        clean = str(instruction or "").strip()
        if not clean:
            return None
        h = self.get_run(task_id)
        if not h or h.state not in ("running", "paused"):
            return None
        h.queue_redirect(clean)
        if h.state == "paused":
            h.state = "running"
            h.input_pause.clear()
            h.pause_event.clear()
            h.resumed_event.set()
        return h

    def mark_cancel_notified(self, task_id: Optional[str] = None) -> None:
        if task_id:
            h = self._runs.get(task_id)
            if h:
                h.cancel_notified = True
            return
        for h in self._runs.values():
            if h.state in ("cancelled", "takeover"):
                h.cancel_notified = True

    def finish_run(self, task_id: str, state: str = "completed") -> None:
        h = self._runs.get(task_id)
        if h:
            if h.state in ("running", "paused"):
                h.state = state
            self._runs.pop(task_id, None)
        if task_id in self._order:
            self._order.remove(task_id)


run_controller = AgentRunController()
