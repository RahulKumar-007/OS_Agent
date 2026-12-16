"""
Window listing, lookup, focus, and window action helpers for X11Driver.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple


class WindowMixin:
    """Window metadata and management methods for X11Driver."""

    def get_active_window(self) -> Optional[Dict]:
        wid = self.backend.get_active_window_id()
        if not wid:
            return None
        return self.backend.get_window_info(wid)

    def list_windows(self) -> List[Dict]:
        wids = self.backend.list_client_window_ids()
        out: List[Dict] = []
        for wid in wids:
            info = self.backend.get_window_info(wid)
            if info:
                out.append(info)
        return out

    def find_window(self, window_id: str = "", title: str = "") -> Optional[int]:
        if window_id:
            try:
                return int(str(window_id), 16) if str(window_id).startswith("0x") else int(str(window_id))
            except ValueError:
                pass
        if title:
            needle = title.lower()
            for w in self.list_windows():
                if needle in (w.get("title") or "").lower() or needle in (w.get("wm_class") or "").lower():
                    return w["window_id_int"]
        return None

    def focus_window(self, window_id: str = "", title: str = "") -> Tuple[bool, str]:
        wid = self.find_window(window_id=window_id, title=title)
        if not wid:
            return False, f"Window not found: {title or window_id}"
        ok = self.backend.focus_window(wid)
        return ok, (f"Focused window {hex(wid)}" if ok else f"Failed to focus {hex(wid)}")

    def window_action(self, action: str, window_id: str = "", title: str = "") -> Tuple[bool, str]:
        wid = self.find_window(window_id=window_id, title=title)
        if not wid:
            return False, f"Window not found: {title or window_id}"

        act = (action or "").lower()
        if act == "minimize":
            ok = self.backend.iconify_window(wid)
            return ok, ("minimize applied" if ok else "XIconifyWindow failed")
        if act == "maximize":
            ok = self.backend.set_maximized(wid, True)
            return ok, ("maximize applied" if ok else "maximize failed")
        if act == "restore":
            ok = self.backend.set_maximized(wid, False)
            self.backend.focus_window(wid)
            return ok, ("restore applied" if ok else "restore failed")
        if act == "close":
            ok = self.backend.close_window(wid)
            return ok, ("close applied" if ok else "close failed")
        return False, f"Unknown action: {action}"
