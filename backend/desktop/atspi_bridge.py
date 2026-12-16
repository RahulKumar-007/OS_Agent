"""
Persistent AT-SPI2 Accessibility Bridge for AEGIS Skydive (Phase 2).

Runs a lightweight persistent `/usr/bin/python3` worker (which has access to
system `gi.repository.Atspi` without modifying `backend/venv`) over
length-prefixed JSON-lines IPC on clean stdin/stdout pipes, with GLib/dbind
stderr warnings isolated on a drained stderr pipe.

Also provides pure, X11-independent helpers for:
- Length-prefixed JSON-lines framing (`encode_frame`, `read_frame`)
- Stub/empty AT-SPI tree detection (`classify_ui_tree`, `is_browser_or_electron`)
- Token-compact node filtering (`filter_ui_nodes`)
"""

from __future__ import annotations

import asyncio
from collections import deque
import json
import os
import select
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, BinaryIO, Deque, Dict, List, Optional, Sequence, Tuple


DEFAULT_SYSTEM_PYTHON = "/usr/bin/python3"

BROWSER_OR_ELECTRON_HINTS: Tuple[str, ...] = (
    "chrome",
    "chromium",
    "google-chrome",
    "firefox",
    "firefox-nightly",
    "navigator",
    "electron",
    "code",
    "vscode",
    "antigravity",
    "lm-studio",
    "lm studio",
    "discord",
    "slack",
    "spotify",
    "obsidian",
    "aegis-desktop",
    "brave",
    "vivaldi",
    "opera",
)

INTERACTIVE_ROLES = {
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "text",
    "password text",
    "entry",
    "combo box",
    "list item",
    "menu item",
    "check menu item",
    "radio menu item",
    "menu",
    "page tab",
    "link",
    "slider",
    "spin button",
    "table cell",
    "tree item",
    "switch",
    "scroll bar",
    "icon",
    "document web",
    "paragraph",
    "heading",
    "terminal",
}

TEXT_INPUT_ROLES = {"text", "password text", "entry", "combo box", "spin button"}

IMPORTANT_STATES = {
    "focused",
    "editable",
    "checked",
    "selected",
    "expanded",
    "sensitive",
    "enabled",
    "pressed",
    "active",
    "multi-line",
}


# ── Length-Prefixed JSON-Lines Framing ───────────────────────────────────────

def encode_frame(payload: Dict[str, Any]) -> bytes:
    """Encode a JSON dict as `<byte_len>\\n<json_utf8>\\n`."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header = f"{len(body)}\n".encode("ascii")
    return header + body + b"\n"


def _wait_readable(fd: Optional[int], deadline: Optional[float]) -> None:
    if fd is None or deadline is None:
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Timed out waiting for AT-SPI worker response")
    ready, _, _ = select.select([fd], [], [], remaining)
    if not ready:
        raise TimeoutError("Timed out waiting for AT-SPI worker response")


def _read_exact(stream: BinaryIO, n: int, fd: Optional[int] = None, deadline: Optional[float] = None) -> bytes:
    chunks: List[bytes] = []
    remaining = n
    while remaining > 0:
        _wait_readable(fd, deadline)
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError("Unexpected EOF while reading framed payload")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_frame(stream: BinaryIO, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Read one length-prefixed JSON-lines frame, or return None on clean EOF."""
    deadline = (time.monotonic() + float(timeout)) if timeout is not None else None
    fd: Optional[int] = None
    if deadline is not None:
        try:
            fd = stream.fileno()
        except Exception:
            fd = None

    while True:
        _wait_readable(fd, deadline)
        header = stream.readline()
        if not header:
            return None
        stripped = header.strip()
        if not stripped:
            continue
        length = int(stripped)
        if length < 0 or length > 32 * 1024 * 1024:
            raise ValueError(f"Invalid frame length: {length}")
        raw = _read_exact(stream, length, fd=fd, deadline=deadline)
        # Consume the trailing newline delimiter if present
        _wait_readable(fd, deadline)
        trail = stream.read(1)
        if trail and trail != b"\n":
            raise ValueError(f"Expected newline after frame payload, got {trail!r}")
        return json.loads(raw.decode("utf-8"))


# ── Stub Detection & Filtering ───────────────────────────────────────────────

def is_browser_or_electron(app_name: str = "", wm_class: str = "") -> bool:
    haystack = f"{app_name} {wm_class}".lower()
    return any(hint in haystack for hint in BROWSER_OR_ELECTRON_HINTS)


def classify_ui_tree(
    nodes: Sequence[Dict[str, Any]],
    app_name: str = "",
    wm_class: str = "",
    toolkit_accessibility: Optional[bool] = None,
    window_title: str = "",
) -> Dict[str, Any]:
    """
    Detect stub/empty AT-SPI trees (`<= 2` interactive nodes on browsers/Electron,
    or 0 nodes when accessibility is disabled or window exposes no tree).
    """
    interactive_nodes = [
        n for n in nodes
        if (n.get("role") or "").lower() in INTERACTIVE_ROLES
        or bool(n.get("actions"))
    ]
    interactive_count = len(interactive_nodes)
    browser_like = is_browser_or_electron(app_name=app_name, wm_class=wm_class)

    if browser_like and interactive_count <= 2:
        return {
            "is_stub": True,
            "stub_reason": "browser_or_electron_stub",
            "interactive_count": interactive_count,
            "guidance": (
                f"'{wm_class or app_name or window_title}' exposed only {interactive_count} interactive "
                "AT-SPI node(s) (renderer accessibility disabled/stubbed). Do not retry get_ui_tree or find_ui_elements; "
                "use vision_locate, click_ui_element (with name), or keyboard shortcuts (press_hotkey like Ctrl+L, Ctrl+F, Tab)."
            ),
        }

    if interactive_count == 0 and len(nodes) == 0:
        if toolkit_accessibility is False:
            return {
                "is_stub": True,
                "stub_reason": "toolkit_accessibility_disabled",
                "interactive_count": 0,
                "guidance": (
                    "Window exposed 0 AT-SPI nodes (GNOME toolkit-accessibility is false; optional system setting: "
                    "gsettings set org.gnome.desktop.interface toolkit-accessibility true). "
                    "Do NOT stop or repeat AT-SPI calls: use vision_locate / click_ui_element(name=...) "
                    "or keyboard shortcuts / XTest mouse coordinates."
                ),
            }
        return {
            "is_stub": True,
            "stub_reason": "empty_tree",
            "interactive_count": 0,
            "guidance": (
                "Window exposed 0 AT-SPI nodes (custom canvas or non-accessible toolkit). "
                "Use vision_locate / click_ui_element(name=...) or keyboard shortcuts / coordinate-based mouse actions."
            ),
        }

    return {
        "is_stub": False,
        "stub_reason": None,
        "interactive_count": interactive_count,
        "guidance": None,
    }


def filter_ui_nodes(
    nodes: Sequence[Dict[str, Any]],
    query: str = "",
    role: str = "",
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Filter UI tree nodes case-insensitively by role and/or name/text query."""
    q = (query or "").strip().lower()
    r = (role or "").strip().lower()
    matches: List[Dict[str, Any]] = []
    for n in nodes:
        n_role = (n.get("role") or "").lower()
        n_name = (n.get("name") or "").lower()
        n_text = (n.get("text") or "").lower()
        if r and r not in n_role:
            continue
        if q and q not in n_name and q not in n_text and q not in n_role:
            continue
        matches.append(dict(n))
        if len(matches) >= max(1, limit):
            break
    return matches


def check_toolkit_accessibility() -> Dict[str, Any]:
    """Check GNOME `org.gnome.desktop.interface toolkit-accessibility` setting."""
    if not shutil.which("gsettings"):
        return {
            "enabled": None,
            "raw": None,
            "guidance": "gsettings not found; unable to query toolkit-accessibility.",
        }
    try:
        res = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "toolkit-accessibility"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        raw = res.stdout.strip().lower()
        if res.returncode == 0 and raw in ("true", "false"):
            enabled = raw == "true"
            guidance = (
                "AT-SPI toolkit accessibility is enabled."
                if enabled
                else "GNOME toolkit-accessibility is false. Enable with: gsettings set org.gnome.desktop.interface toolkit-accessibility true"
            )
            return {"enabled": enabled, "raw": raw, "guidance": guidance}
        return {"enabled": None, "raw": raw, "guidance": res.stderr.strip() or "Unable to read gsettings."}
    except Exception as exc:
        return {"enabled": None, "raw": None, "guidance": str(exc)}


# ── Host-Side Persistent Worker Client ───────────────────────────────────────

class AtspiBridge:
    """Manages a persistent `/usr/bin/python3` AT-SPI2 worker process."""

    def __init__(
        self,
        python_exe: Optional[str] = None,
        worker_script: Optional[str] = None,
        request_timeout: float = 8.0,
    ):
        self._python_exe = python_exe or (
            DEFAULT_SYSTEM_PYTHON if os.path.exists(DEFAULT_SYSTEM_PYTHON) else sys.executable
        )
        self._worker_script = worker_script or os.path.abspath(__file__)
        self._request_timeout = float(request_timeout)
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._stderr_lines: Deque[str] = deque(maxlen=40)
        self._stderr_thread: Optional[threading.Thread] = None
        self._req_counter = 0

    def _drain_stderr(self, pipe) -> None:
        try:
            for raw in iter(pipe.readline, b""):
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._stderr_lines.append(line)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def _ensure_worker(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc

        self._stderr_lines.clear()
        env = os.environ.copy()
        # Ensure worker itself can inspect AT-SPI registry even if parent shell had NO_AT_BRIDGE=1
        env.pop("NO_AT_BRIDGE", None)
        env.setdefault("PYTHONUNBUFFERED", "1")
        proc = subprocess.Popen(
            [self._python_exe, "-u", self._worker_script, "--worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=env,
        )
        self._proc = proc
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, args=(proc.stderr,), daemon=True
        )
        self._stderr_thread.start()
        return proc

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            if proc is not None:
                try:
                    if proc.poll() is None and proc.stdin:
                        try:
                            proc.stdin.write(encode_frame({"id": 0, "op": "shutdown"}))
                            proc.stdin.flush()
                        except Exception:
                            pass
                        proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                finally:
                    for pipe in (proc.stdin, proc.stdout):
                        if pipe is not None:
                            try:
                                pipe.close()
                            except Exception:
                                pass

    def recent_stderr(self) -> List[str]:
        return list(self._stderr_lines)

    def _request_sync(self, op: str, **params: Any) -> Dict[str, Any]:
        with self._lock:
            last_err: Optional[Exception] = None
            for attempt in range(2):
                proc = self._ensure_worker()
                self._req_counter += 1
                req_id = self._req_counter
                payload = {"id": req_id, "op": op, **params}
                try:
                    assert proc.stdin is not None and proc.stdout is not None
                    proc.stdin.write(encode_frame(payload))
                    proc.stdin.flush()
                    resp = read_frame(proc.stdout, timeout=self._request_timeout)
                    if resp is None:
                        raise EOFError("AT-SPI worker closed stdout")
                    return resp
                except Exception as exc:
                    last_err = exc
                    self.close()
                    if attempt == 0:
                        continue
            stderr_tail = " | ".join(list(self._stderr_lines)[-5:])
            raise RuntimeError(f"AT-SPI worker failed ({op}): {last_err}" + (f" [stderr: {stderr_tail}]" if stderr_tail else ""))

    def status_sync(self) -> Dict[str, Any]:
        a11y = check_toolkit_accessibility()
        resp = self._request_sync("status")
        resp["toolkit_accessibility"] = a11y["enabled"]
        resp["toolkit_guidance"] = a11y["guidance"]
        return resp

    def get_ui_tree_sync(
        self,
        window_title: str = "",
        pid: Optional[int] = None,
        wm_class: str = "",
        max_nodes: int = 60,
        max_depth: int = 14,
        include_labels: bool = False,
        window_origin: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        a11y = check_toolkit_accessibility()
        resp = self._request_sync(
            "get_ui_tree",
            window_title=window_title,
            pid=pid,
            wm_class=wm_class,
            max_nodes=int(max_nodes),
            max_depth=int(max_depth),
            include_labels=bool(include_labels),
            window_origin=list(window_origin) if window_origin else None,
        )
        if not resp.get("ok"):
            return resp

        nodes = resp.get("nodes") or []
        app_name = resp.get("app_name") or ""
        resolved_title = resp.get("window_title") or window_title or ""
        resolved_wm_class = wm_class or app_name
        stub_info = classify_ui_tree(
            nodes,
            app_name=app_name,
            wm_class=resolved_wm_class,
            toolkit_accessibility=a11y["enabled"],
            window_title=resolved_title,
        )
        resp.update(stub_info)
        resp["toolkit_accessibility"] = a11y["enabled"]
        resp["toolkit_guidance"] = a11y["guidance"]
        return resp

    def find_ui_elements_sync(
        self,
        query: str = "",
        role: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
        wm_class: str = "",
        limit: int = 20,
        window_origin: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        tree = self.get_ui_tree_sync(
            window_title=window_title,
            pid=pid,
            wm_class=wm_class,
            max_nodes=140,
            include_labels=True,
            window_origin=window_origin,
        )
        if not tree.get("ok"):
            return tree
        matches = filter_ui_nodes(tree.get("nodes") or [], query=query, role=role, limit=limit)
        return {
            "ok": True,
            "app_name": tree.get("app_name", ""),
            "window_title": tree.get("window_title", ""),
            "pid": tree.get("pid"),
            "matches": matches,
            "count": len(matches),
            "total_nodes": len(tree.get("nodes") or []),
            "is_stub": tree.get("is_stub", False),
            "stub_reason": tree.get("stub_reason"),
            "guidance": tree.get("guidance"),
        }

    def do_action_sync(
        self,
        node_id: str = "",
        name: str = "",
        role: str = "",
        action_name: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
    ) -> Dict[str, Any]:
        return self._request_sync(
            "do_action",
            node_id=node_id,
            name=name,
            role=role,
            action_name=action_name,
            window_title=window_title,
            pid=pid,
        )

    def set_text_sync(
        self,
        text: str,
        node_id: str = "",
        name: str = "",
        role: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
    ) -> Dict[str, Any]:
        return self._request_sync(
            "set_text",
            text=text,
            node_id=node_id,
            name=name,
            role=role,
            window_title=window_title,
            pid=pid,
        )

    def focus_element_sync(
        self,
        node_id: str = "",
        name: str = "",
        role: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
    ) -> Dict[str, Any]:
        return self._request_sync(
            "focus_element",
            node_id=node_id,
            name=name,
            role=role,
            window_title=window_title,
            pid=pid,
        )

    def resolve_element_sync(
        self,
        node_id: str = "",
        name: str = "",
        role: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
        window_origin: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        return self._request_sync(
            "resolve_element",
            node_id=node_id,
            name=name,
            role=role,
            window_title=window_title,
            pid=pid,
            window_origin=list(window_origin) if window_origin else None,
        )

    # Async wrappers
    async def status(self) -> Dict[str, Any]:
        return await asyncio.to_thread(self.status_sync)

    async def get_ui_tree(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.get_ui_tree_sync, **kwargs)

    async def find_ui_elements(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.find_ui_elements_sync, **kwargs)

    async def do_action(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.do_action_sync, **kwargs)

    async def set_text(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.set_text_sync, **kwargs)

    async def focus_element(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.focus_element_sync, **kwargs)

    async def resolve_element(self, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(self.resolve_element_sync, **kwargs)


_BRIDGE: Optional[AtspiBridge] = None
_BRIDGE_LOCK = threading.Lock()


def get_atspi_bridge() -> AtspiBridge:
    global _BRIDGE
    with _BRIDGE_LOCK:
        if _BRIDGE is None:
            _BRIDGE = AtspiBridge()
        return _BRIDGE


def close_atspi_bridge() -> None:
    global _BRIDGE
    with _BRIDGE_LOCK:
        if _BRIDGE is not None:
            _BRIDGE.close()
            _BRIDGE = None


# ── System-Python AT-SPI2 Worker Implementation ──────────────────────────────

def _worker_main() -> None:
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except Exception as exc:
        # Send fatal error only on request
        Atspi = None  # type: ignore
        import_err = str(exc)
    else:
        import_err = None

    node_cache: Dict[str, Any] = {}
    node_meta_cache: Dict[str, Dict[str, Any]] = {}
    cache_scope: Dict[str, Any] = {"pid": None, "window_title": "", "wm_class": "", "window_origin": None}
    activation_actions = {"click", "press", "activate", "toggle", "open", "jump", "select"}

    def _safe_states(node) -> List[str]:
        out: List[str] = []
        try:
            st_set = node.get_state_set()
            if st_set:
                for st in st_set.get_states():
                    sname = str(getattr(st, "value_nick", st)).lower().replace("_", "-")
                    if sname in IMPORTANT_STATES:
                        out.append(sname)
        except Exception:
            pass
        return sorted(set(out))

    def _safe_bounds(node, window_origin: Optional[Tuple[int, int]] = None) -> Optional[Dict[str, int]]:
        try:
            comp = node.get_component_iface()
            if not comp:
                return None
            rect_scr = comp.get_extents(Atspi.CoordType.SCREEN)
            sx, sy, sw, sh = int(rect_scr.x), int(rect_scr.y), int(rect_scr.width), int(rect_scr.height)
            if sx != 0 or sy != 0:
                return {"x": sx, "y": sy, "w": sw, "h": sh}

            # GTK4 on X11 often returns (0, 0) for CoordType.SCREEN while CoordType.WINDOW is accurate.
            rect_win = comp.get_extents(Atspi.CoordType.WINDOW)
            wx, wy, ww, wh = int(rect_win.x), int(rect_win.y), int(rect_win.width), int(rect_win.height)
            if window_origin is not None and (wx != 0 or wy != 0 or window_origin != (0, 0)):
                return {
                    "x": int(window_origin[0]) + wx,
                    "y": int(window_origin[1]) + wy,
                    "w": ww if ww > 0 else sw,
                    "h": wh if wh > 0 else sh,
                }
            if wx != 0 or wy != 0:
                # Window-relative coords exist, but screen origin is unknown; omit fake (0, 0) screen bounds
                return None
            return {"x": sx, "y": sy, "w": sw, "h": sh}
        except Exception:
            return None

    def _safe_actions(node) -> List[str]:
        actions: List[str] = []
        try:
            act = node.get_action_iface()
            if act:
                n = Atspi.Action.get_n_actions(act)
                for idx in range(min(n, 8)):
                    aname = Atspi.Action.get_action_name(act, idx)
                    if aname:
                        actions.append(str(aname))
        except Exception:
            pass
        return actions

    def _safe_text(node, role_name: str) -> str:
        role_l = (role_name or "").strip().lower()
        if role_l in ("password text", "password"):
            return "***"
        try:
            st_set = node.get_state_set()
            if st_set is not None:
                for s in st_set.get_states():
                    sn = str(s.value_nick if hasattr(s, "value_nick") else s).lower()
                    if sn in ("protected", "secret"):
                        return "***"
        except Exception:
            pass
        try:
            txt = node.get_text_iface()
            if txt:
                cnt = Atspi.Text.get_character_count(txt)
                if cnt > 0:
                    return str(Atspi.Text.get_text(txt, 0, min(cnt, 160)))
        except Exception:
            pass
        try:
            val = node.get_value_iface()
            if val:
                return str(val.get_current_value())
        except Exception:
            pass
        return ""

    def _find_target_window(window_title: str = "", pid: Optional[int] = None, wm_class: str = ""):
        desktop = Atspi.get_desktop(0)
        n_apps = desktop.get_child_count()
        needle_title = (window_title or "").strip().lower()
        needle_class = (wm_class or "").strip().lower()

        candidates: List[Tuple[int, str, Any, Any]] = []
        for i in range(n_apps):
            app = desktop.get_child_at_index(i)
            if app is None:
                continue
            try:
                app_name = str(app.get_name() or "")
                app_pid = int(app.get_process_id())
                n_wins = app.get_child_count()
            except Exception:
                continue

            if app_name in ("gnome-shell", "mutter-x11-frames", "gsd-keyboard", "ibus-x11"):
                if not needle_title or needle_title not in app_name.lower():
                    continue

            for w_idx in range(n_wins):
                win = app.get_child_at_index(w_idx)
                if win is None:
                    continue
                try:
                    w_title = str(win.get_name() or "")
                    states = _safe_states(win)
                    score = 0
                    if pid is not None and app_pid == int(pid):
                        score += 100
                    if needle_title and needle_title == w_title.lower():
                        score += 80
                    elif needle_title and needle_title in w_title.lower():
                        score += 45
                    if needle_class and (needle_class in app_name.lower() or app_name.lower() in needle_class):
                        score += 35
                    if "active" in states:
                        score += 25
                    candidates.append((score, app_name, app, win))
                except Exception:
                    continue

        candidates.sort(key=lambda item: item[0], reverse=True)
        has_explicit_filter = pid is not None or bool(needle_title) or bool(needle_class)
        if not candidates or (has_explicit_filter and candidates[0][0] < 35):
            # Also check matching app with 0 exposed window children (stub app!)
            for i in range(n_apps):
                app = desktop.get_child_at_index(i)
                if app is None:
                    continue
                try:
                    app_name = str(app.get_name() or "")
                    app_pid = int(app.get_process_id())
                    if (pid is not None and app_pid == int(pid)) or (
                        needle_class and needle_class in app_name.lower()
                    ):
                        return app_name, app_pid, app, None
                except Exception:
                    continue
            return "", pid, None, None

        _, best_app_name, best_app, best_win = candidates[0]
        try:
            best_pid = int(best_app.get_process_id())
        except Exception:
            best_pid = pid
        return best_app_name, best_pid, best_app, best_win

    def _collect_tree(
        window_title: str = "",
        pid: Optional[int] = None,
        wm_class: str = "",
        max_nodes: int = 60,
        max_depth: int = 14,
        include_labels: bool = False,
        window_origin: Optional[Tuple[int, int]] = None,
    ) -> Dict[str, Any]:
        node_cache.clear()
        node_meta_cache.clear()
        cache_scope["pid"] = pid
        cache_scope["window_title"] = (window_title or "").strip().lower()
        cache_scope["wm_class"] = (wm_class or "").strip().lower()
        cache_scope["window_origin"] = window_origin
        app_name, app_pid, app_obj, win_obj = _find_target_window(
            window_title=window_title, pid=pid, wm_class=wm_class
        )
        if win_obj is None:
            resolved_title = window_title
            if app_obj is not None:
                return {
                    "ok": True,
                    "app_name": app_name,
                    "window_title": resolved_title,
                    "pid": app_pid,
                    "nodes": [],
                }
            return {
                "ok": True,
                "app_name": app_name,
                "window_title": resolved_title,
                "pid": app_pid,
                "nodes": [],
            }

        try:
            resolved_title = str(win_obj.get_name() or window_title or "")
        except Exception:
            resolved_title = window_title or ""

        nodes: List[Dict[str, Any]] = []
        counter = 0

        def _walk(node, depth: int) -> None:
            nonlocal counter
            if node is None or depth > max_depth or len(nodes) >= max_nodes:
                return
            try:
                role_name = str(node.get_role_name() or "").lower()
                name = str(node.get_name() or "").strip()
            except Exception:
                return

            bounds = _safe_bounds(node, window_origin=window_origin)
            actions = _safe_actions(node)
            states = _safe_states(node)
            text_val = _safe_text(node, role_name)

            has_activation = any(a.lower() in activation_actions for a in actions)
            if role_name == "label":
                is_interactive = has_activation or "focused" in states or "editable" in states
            else:
                is_interactive = role_name in INTERACTIVE_ROLES or bool(actions) or "focused" in states or "editable" in states
            is_label = include_labels and role_name in ("label", "status bar") and bool(name or text_val)
            has_visible_box = bounds is None or (bounds["w"] > 0 and bounds["h"] > 0)

            if (is_interactive or is_label) and has_visible_box and (name or text_val or actions or role_name in TEXT_INPUT_ROLES):
                counter += 1
                nid = f"n{counter}"
                entry: Dict[str, Any] = {
                    "node_id": nid,
                    "role": role_name,
                    "name": name[:120],
                }
                if text_val:
                    entry["text"] = text_val[:160]
                if states:
                    entry["states"] = states
                if bounds:
                    entry["bounds"] = bounds
                if actions:
                    entry["actions"] = actions
                nodes.append(entry)
                node_cache[nid] = node
                node_meta_cache[nid] = entry

            try:
                n_children = node.get_child_count()
            except Exception:
                n_children = 0
            for idx in range(min(n_children, 200)):
                if len(nodes) >= max_nodes:
                    break
                try:
                    child = node.get_child_at_index(idx)
                except Exception:
                    child = None
                if child is not None:
                    _walk(child, depth + 1)

        _walk(win_obj, 0)
        return {
            "ok": True,
            "app_name": app_name,
            "window_title": resolved_title,
            "pid": app_pid,
            "nodes": nodes,
        }

    def _parse_origin(raw) -> Optional[Tuple[int, int]]:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            try:
                return int(raw[0]), int(raw[1])
            except Exception:
                return None
        return None

    def _resolve_node(
        node_id: str = "",
        name: str = "",
        role: str = "",
        window_title: str = "",
        pid: Optional[int] = None,
        window_origin: Optional[Tuple[int, int]] = None,
    ) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
        req_title = (window_title or "").strip().lower()
        scope_mismatch = (
            (pid is not None and cache_scope.get("pid") != pid)
            or (req_title and req_title != cache_scope.get("window_title"))
        )
        if node_id and node_id in node_cache and not scope_mismatch:
            return node_cache[node_id], node_meta_cache.get(node_id)

        if not node_cache or scope_mismatch or (node_id and node_id not in node_cache) or name or role:
            _collect_tree(
                window_title=window_title,
                pid=pid,
                max_nodes=140,
                include_labels=True,
                window_origin=window_origin if window_origin is not None else cache_scope.get("window_origin"),
            )

        if node_id and node_id in node_cache:
            return node_cache[node_id], node_meta_cache.get(node_id)

        q_name = (name or "").strip().lower()
        q_role = (role or "").strip().lower()
        # Exact name match first, then substring
        best_nid = None
        for nid, meta in node_meta_cache.items():
            if q_role and q_role not in (meta.get("role") or "").lower():
                continue
            m_name = (meta.get("name") or "").lower()
            m_text = (meta.get("text") or "").lower()
            if q_name and m_name == q_name:
                best_nid = nid
                break
            if q_name and (q_name in m_name or q_name in m_text) and best_nid is None:
                best_nid = nid
            elif not q_name and best_nid is None:
                best_nid = nid
        if best_nid:
            return node_cache.get(best_nid), node_meta_cache.get(best_nid)
        return None, None

    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer

    while True:
        try:
            req = read_frame(stdin_buf)
        except Exception as exc:
            err_frame = encode_frame({"id": None, "ok": False, "error": f"Frame decode error: {exc}"})
            stdout_buf.write(err_frame)
            stdout_buf.flush()
            continue

        if req is None:
            break

        req_id = req.get("id")
        op = req.get("op")
        if op == "shutdown":
            stdout_buf.write(encode_frame({"id": req_id, "ok": True}))
            stdout_buf.flush()
            break

        if import_err is not None or Atspi is None:
            stdout_buf.write(encode_frame({"id": req_id, "ok": False, "error": f"Atspi unavailable: {import_err}"}))
            stdout_buf.flush()
            continue

        try:
            if op == "ping":
                resp = {"id": req_id, "ok": True, "pid": os.getpid()}
            elif op == "status":
                desktop = Atspi.get_desktop(0)
                resp = {"id": req_id, "ok": True, "desktop_apps": int(desktop.get_child_count())}
            elif op == "get_ui_tree":
                resp = _collect_tree(
                    window_title=str(req.get("window_title") or ""),
                    pid=req.get("pid"),
                    wm_class=str(req.get("wm_class") or ""),
                    max_nodes=int(req.get("max_nodes") or 60),
                    max_depth=int(req.get("max_depth") or 14),
                    include_labels=bool(req.get("include_labels", False)),
                    window_origin=_parse_origin(req.get("window_origin")),
                )
                resp["id"] = req_id
            elif op == "do_action":
                node, meta = _resolve_node(
                    node_id=str(req.get("node_id") or ""),
                    name=str(req.get("name") or ""),
                    role=str(req.get("role") or ""),
                    window_title=str(req.get("window_title") or ""),
                    pid=req.get("pid"),
                )
                if node is None:
                    resp = {"id": req_id, "ok": False, "error": "UI element not found."}
                else:
                    invoked = False
                    invoked_name = ""
                    want = str(req.get("action_name") or "").strip().lower()
                    act = node.get_action_iface()
                    if act and Atspi.Action.get_n_actions(act) > 0:
                        chosen_idx = 0
                        n_act = Atspi.Action.get_n_actions(act)
                        for idx in range(n_act):
                            an = str(Atspi.Action.get_action_name(act, idx) or "").lower()
                            if want and want in an:
                                chosen_idx = idx
                                break
                            if not want and an in ("click", "press", "activate", "toggle"):
                                chosen_idx = idx
                                break
                        invoked_name = str(Atspi.Action.get_action_name(act, chosen_idx) or "")
                        invoked = bool(Atspi.Action.do_action(act, chosen_idx))
                    resp = {
                        "id": req_id,
                        "ok": True,
                        "invoked": invoked,
                        "action_name": invoked_name,
                        "element": meta,
                    }
            elif op == "set_text":
                node, meta = _resolve_node(
                    node_id=str(req.get("node_id") or ""),
                    name=str(req.get("name") or ""),
                    role=str(req.get("role") or ""),
                    window_title=str(req.get("window_title") or ""),
                    pid=req.get("pid"),
                )
                if node is None:
                    resp = {"id": req_id, "ok": False, "error": "UI text element not found."}
                else:
                    focused = False
                    edited = False
                    try:
                        comp = node.get_component_iface()
                        if comp:
                            focused = bool(comp.grab_focus())
                    except Exception:
                        pass
                    try:
                        ed = node.get_editable_text_iface()
                        if ed:
                            edited = bool(ed.set_text_contents(str(req.get("text") or "")))
                    except Exception:
                        pass
                    resp = {
                        "id": req_id,
                        "ok": True,
                        "focused": focused,
                        "atspi_edited": edited,
                        "element": meta,
                    }
            elif op == "resolve_element":
                node, meta = _resolve_node(
                    node_id=str(req.get("node_id") or ""),
                    name=str(req.get("name") or ""),
                    role=str(req.get("role") or ""),
                    window_title=str(req.get("window_title") or ""),
                    pid=req.get("pid"),
                    window_origin=_parse_origin(req.get("window_origin")),
                )
                if node is None:
                    resp = {"id": req_id, "ok": False, "error": "UI element not found."}
                else:
                    resp = {
                        "id": req_id,
                        "ok": True,
                        "element": meta,
                    }
            elif op == "focus_element":
                node, meta = _resolve_node(
                    node_id=str(req.get("node_id") or ""),
                    name=str(req.get("name") or ""),
                    role=str(req.get("role") or ""),
                    window_title=str(req.get("window_title") or ""),
                    pid=req.get("pid"),
                )
                if node is None:
                    resp = {"id": req_id, "ok": False, "error": "UI element not found."}
                else:
                    focused = False
                    try:
                        comp = node.get_component_iface()
                        if comp:
                            focused = bool(comp.grab_focus())
                    except Exception:
                        pass
                    resp = {
                        "id": req_id,
                        "ok": True,
                        "focused": focused,
                        "element": meta,
                    }
            else:
                resp = {"id": req_id, "ok": False, "error": f"Unknown op: {op}"}
        except Exception as exc:
            resp = {"id": req_id, "ok": False, "error": str(exc)}

        stdout_buf.write(encode_frame(resp))
        stdout_buf.flush()


if __name__ == "__main__":
    if "--worker" in sys.argv:
        _worker_main()
