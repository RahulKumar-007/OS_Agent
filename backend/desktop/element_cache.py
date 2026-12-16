"""
Short-Lived Per-Window Element & Coordinate Cache for AEGIS Skydive (Phase 4).

Keyed by normalized `(wm_class, title, geometry, pid)` so consecutive steps in an
unchanged window skip redundant AT-SPI2 / VLM queries, while automatically
invalidating on window title, geometry, or PID changes and on mutating actions.
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Any, Dict, Optional, Tuple


WindowKey = Tuple[str, str, Tuple[int, int, int, int], Optional[int]]


def make_window_key(window_info: Optional[Dict[str, Any]]) -> Optional[WindowKey]:
    """Build a normalized `(wm_class, title, (x, y, w, h), pid)` key from window metadata."""
    if not isinstance(window_info, dict) or not window_info:
        return None
    wm_class = str(window_info.get("wm_class") or window_info.get("app_name") or "").strip().lower()
    title = str(window_info.get("title") or "").strip()
    pid_raw = window_info.get("pid")
    try:
        pid = int(pid_raw) if pid_raw is not None else None
    except (TypeError, ValueError):
        pid = None

    raw_geom = window_info.get("content_geometry") or window_info.get("geometry")
    if isinstance(raw_geom, dict):
        try:
            gx = int(raw_geom.get("x", 0))
            gy = int(raw_geom.get("y", 0))
            gw = int(raw_geom.get("width", raw_geom.get("w", 0)) or 0)
            gh = int(raw_geom.get("height", raw_geom.get("h", 0)) or 0)
            geom = (gx, gy, gw, gh)
        except (TypeError, ValueError):
            geom = (0, 0, 0, 0)
    else:
        geom = (0, 0, 0, 0)

    if not wm_class and not title and pid is None and geom == (0, 0, 0, 0):
        return None
    return (wm_class, title, geom, pid)


class WindowElementCache:
    """Thread-safe short-lived cache of UI trees, resolved elements, and vision hits."""

    def __init__(self, ttl_sec: float = 4.0, max_windows: int = 16) -> None:
        self.ttl_sec = max(0.1, float(ttl_sec))
        self.max_windows = max(1, int(max_windows))
        self._lock = threading.Lock()
        self._entries: Dict[WindowKey, Dict[str, Any]] = {}
        self._hits = 0
        self._misses = 0
        self._invalidations = 0

    def _get_valid_entry(self, key: Optional[WindowKey], now: float) -> Optional[Dict[str, Any]]:
        if key is None:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if (now - entry["created_at"]) > self.ttl_sec:
            self._entries.pop(key, None)
            self._invalidations += 1
            return None
        return entry

    def _ensure_entry(self, key: WindowKey, now: float) -> Dict[str, Any]:
        # Prune stale entries for the same PID (if title/geometry changed)
        pid = key[3]
        if pid is not None:
            stale_keys = [k for k in self._entries if k != key and k[3] == pid]
            for sk in stale_keys:
                self._entries.pop(sk, None)
                self._invalidations += 1

        entry = self._get_valid_entry(key, now)
        if entry is None:
            if len(self._entries) >= self.max_windows:
                oldest_key = min(self._entries.items(), key=lambda kv: kv[1]["created_at"])[0]
                self._entries.pop(oldest_key, None)
            entry = {
                "created_at": now,
                "trees": {},
                "elements": {},
                "vision": {},
            }
            self._entries[key] = entry
        return entry

    # ── UI Tree Cache ────────────────────────────────────────────────────────

    def get_tree(
        self,
        window_info: Optional[Dict[str, Any]],
        *,
        max_nodes: int = 60,
        max_depth: int = 12,
        include_labels: bool = False,
    ) -> Optional[Dict[str, Any]]:
        key = make_window_key(window_info)
        now = time.monotonic()
        with self._lock:
            entry = self._get_valid_entry(key, now)
            if entry is None:
                self._misses += 1
                return None
            tkey = (int(max_nodes), int(max_depth), bool(include_labels))
            cached = entry["trees"].get(tkey)
            if cached is None:
                self._misses += 1
                return None
            self._hits += 1
            return copy.deepcopy(cached)

    def put_tree(
        self,
        window_info: Optional[Dict[str, Any]],
        data: Dict[str, Any],
        *,
        max_nodes: int = 60,
        max_depth: int = 12,
        include_labels: bool = False,
    ) -> None:
        key = make_window_key(window_info)
        if key is None or not isinstance(data, dict):
            return
        now = time.monotonic()
        with self._lock:
            entry = self._ensure_entry(key, now)
            tkey = (int(max_nodes), int(max_depth), bool(include_labels))
            entry["trees"][tkey] = copy.deepcopy(data)

    # ── Resolved Element Cache ───────────────────────────────────────────────

    def get_element(
        self,
        window_info: Optional[Dict[str, Any]],
        *,
        query: str = "",
        role: str = "",
        node_id: str = "",
    ) -> Optional[Dict[str, Any]]:
        key = make_window_key(window_info)
        ekey = (node_id.strip(), query.strip().lower(), role.strip().lower())
        if not any(ekey):
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._get_valid_entry(key, now)
            if entry is None:
                self._misses += 1
                return None
            cached = entry["elements"].get(ekey)
            if cached is None:
                self._misses += 1
                return None
            self._hits += 1
            return copy.deepcopy(cached)

    def put_element(
        self,
        window_info: Optional[Dict[str, Any]],
        element: Dict[str, Any],
        *,
        query: str = "",
        role: str = "",
        node_id: str = "",
    ) -> None:
        key = make_window_key(window_info)
        ekey = (node_id.strip(), query.strip().lower(), role.strip().lower())
        if key is None or not isinstance(element, dict) or not any(ekey):
            return
        now = time.monotonic()
        with self._lock:
            entry = self._ensure_entry(key, now)
            entry["elements"][ekey] = copy.deepcopy(element)

    # ── Vision Locate Cache ──────────────────────────────────────────────────

    def get_vision(
        self,
        window_info: Optional[Dict[str, Any]],
        target: str,
    ) -> Optional[Dict[str, Any]]:
        key = make_window_key(window_info)
        tkey = str(target or "").strip().lower()
        if not tkey:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._get_valid_entry(key, now)
            if entry is None:
                self._misses += 1
                return None
            cached = entry["vision"].get(tkey)
            if cached is None:
                self._misses += 1
                return None
            self._hits += 1
            return copy.deepcopy(cached)

    def put_vision(
        self,
        window_info: Optional[Dict[str, Any]],
        target: str,
        result: Dict[str, Any],
    ) -> None:
        key = make_window_key(window_info)
        tkey = str(target or "").strip().lower()
        if key is None or not tkey or not isinstance(result, dict):
            return
        now = time.monotonic()
        with self._lock:
            entry = self._ensure_entry(key, now)
            entry["vision"][tkey] = copy.deepcopy(result)

    # ── Invalidation & Stats ─────────────────────────────────────────────────

    def invalidate_window(self, window_info: Optional[Dict[str, Any]] = None) -> int:
        with self._lock:
            if window_info is None:
                count = len(self._entries)
                self._entries.clear()
                self._invalidations += count
                return count
            key = make_window_key(window_info)
            if key is None:
                return 0
            removed = 0
            if key in self._entries:
                self._entries.pop(key, None)
                removed += 1
            pid = key[3]
            if pid is not None:
                for k in [k for k in self._entries if k[3] == pid]:
                    self._entries.pop(k, None)
                    removed += 1
            self._invalidations += removed
            return removed

    def invalidate_all(self) -> int:
        return self.invalidate_window(None)

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "windows": len(self._entries),
                "hits": self._hits,
                "misses": self._misses,
                "invalidations": self._invalidations,
            }


_ELEMENT_CACHE = WindowElementCache()


def get_element_cache() -> WindowElementCache:
    return _ELEMENT_CACHE
