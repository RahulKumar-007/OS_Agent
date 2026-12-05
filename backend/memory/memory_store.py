"""
Memory store.
Persists user preferences and learned patterns to SQLite.
Allows the agent to remember things across sessions, backed by an in-process TTL cache.
"""
import asyncio
import json
import time
from typing import Any, Dict, Optional
import database.models as _models


class MemoryStore:
    """Persistent memory for user preferences and learned patterns."""

    def __init__(self, cache_ttl: float = 30.0):
        self._cache_ttl = cache_ttl
        self._cache: Optional[Dict[str, Any]] = None
        self._cache_expires: float = 0.0
        self._lock = asyncio.Lock()

    def invalidate_cache(self):
        """Clear the in-process memory cache."""
        self._cache = None
        self._cache_expires = 0.0

    async def get(self, key: str) -> Optional[Any]:
        """Get a memory value by key."""
        all_mem = await self.get_all()
        return all_mem.get(key)

    async def set(self, key: str, value: Any):
        """Set a memory value."""
        db = await _models.get_db()
        try:
            value_json = json.dumps(value)
            await db.execute(
                """INSERT INTO memories (key, value_json, updated_at) 
                   VALUES (?, ?, datetime('now'))
                   ON CONFLICT(key) DO UPDATE SET value_json=?, updated_at=datetime('now')""",
                (key, value_json, value_json),
            )
            await db.commit()
        finally:
            await db.close()
        self.invalidate_cache()

    async def delete(self, key: str):
        """Delete a memory."""
        db = await _models.get_db()
        try:
            await db.execute("DELETE FROM memories WHERE key = ?", (key,))
            await db.commit()
        finally:
            await db.close()
        self.invalidate_cache()

    async def get_all(self) -> Dict[str, Any]:
        """Get all memories (cached in-memory for cache_ttl seconds)."""
        now = time.monotonic()
        if self._cache is not None and now < self._cache_expires:
            return dict(self._cache)

        async with self._lock:
            now = time.monotonic()
            if self._cache is not None and now < self._cache_expires:
                return dict(self._cache)

            db = await _models.get_db()
            try:
                cursor = await db.execute("SELECT key, value_json FROM memories")
                rows = await cursor.fetchall()
                loaded = {row[0]: json.loads(row[1]) for row in rows}
            finally:
                await db.close()

            self._cache = loaded
            self._cache_expires = time.monotonic() + self._cache_ttl
            return dict(loaded)

    async def get_context_for_prompt(self) -> str:
        """Get memories formatted for LLM prompt context."""
        memories = await self.get_all()
        if not memories:
            return "No user preferences stored yet."
        
        lines = ["User preferences and learned patterns:"]
        for key, value in memories.items():
            if isinstance(value, dict):
                lines.append(f"- {key}: {json.dumps(value)}")
            else:
                lines.append(f"- {key}: {value}")
        return "\n".join(lines)
