"""
Multi-client WebSocket Event Hub for synchronizing Main Workspace,
Companion Window, and background Scheduler / Task notifications.
"""
import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi import WebSocket

from database.models import get_db


class EventHub:
    """Thread-safe / asyncio-safe WebSocket broadcast hub."""

    def __init__(self):
        self._clients: Dict[WebSocket, str] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, client_type: str = "web") -> None:
        async with self._lock:
            self._clients[websocket] = client_type

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.pop(websocket, None)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def broadcast(
        self,
        payload: Dict[str, Any],
        exclude: Optional[WebSocket] = None,
    ) -> None:
        """Broadcast JSON payload to all connected WebSocket clients."""
        async with self._lock:
            targets = [ws for ws in self._clients if ws is not exclude]

        if not targets:
            return

        dead: List[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.pop(ws, None)

    async def send_to(self, websocket: WebSocket, payload: Dict[str, Any]) -> None:
        """Send JSON payload to a specific WebSocket client safely."""
        try:
            await websocket.send_json(payload)
        except Exception:
            await self.disconnect(websocket)

    async def build_initial_sync(self, conversation_id: Optional[str] = None) -> Dict[str, Any]:
        """Build state snapshot so newly connected Main/Companion clients sync immediately."""
        db = await get_db()
        try:
            active_conv = conversation_id
            if not active_conv:
                cur = await db.execute(
                    "SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1"
                )
                row = await cur.fetchone()
                if row:
                    active_conv = row["id"]

            turns: List[Dict[str, Any]] = []
            if active_conv:
                cur = await db.execute(
                    """SELECT role, content, task_id, created_at
                       FROM conversation_turns
                       WHERE conversation_id = ?
                       ORDER BY id DESC LIMIT 24""",
                    (active_conv,),
                )
                rows = await cur.fetchall()
                turns = [dict(r) for r in reversed(rows)]

            cur = await db.execute(
                """SELECT id, user_input, goal, status, plan_json, conversation_id, created_at
                   FROM tasks
                   WHERE status IN ('awaiting_approval', 'executing')
                   ORDER BY updated_at DESC LIMIT 5"""
            )
            pending_rows = await cur.fetchall()
            pending_tasks = []
            for r in pending_rows:
                item = dict(r)
                if item.get("plan_json"):
                    try:
                        item["plan"] = json.loads(item["plan_json"])
                    except Exception:
                        item["plan"] = None
                item.pop("plan_json", None)
                pending_tasks.append(item)

            return {
                "type": "initial_sync",
                "conversation_id": active_conv,
                "turns": turns,
                "pending_tasks": pending_tasks,
            }
        finally:
            await db.close()

    async def emit_permission_required(
        self,
        task_id: str,
        conversation_id: Optional[str],
        plan: Dict[str, Any],
        spoken_prompt: str,
    ) -> None:
        """Broadcast a proactive permission request for Companion wake-up."""
        await self.broadcast({
            "type": "permission_required",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "max_risk_tier": plan.get("max_risk_tier", "read_only"),
            "has_destructive_steps": bool(plan.get("has_destructive_steps")),
            "step_count": len(plan.get("steps") or []),
            "spoken_prompt": spoken_prompt,
            "plan": plan,
        })

    async def emit_task_notification(
        self,
        task_id: str,
        status: str,
        title: str,
        summary: str,
        spoken_summary: str,
        reversible_steps: int = 0,
        source: str = "task",
        conversation_id: Optional[str] = None,
    ) -> None:
        """Broadcast task or scheduled job completion/failure to wake Companion."""
        await self.broadcast({
            "type": "task_notification",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": status,
            "title": title,
            "summary": summary,
            "spoken_summary": spoken_summary,
            "reversible_steps": reversible_steps,
            "source": source,
        })


hub = EventHub()
