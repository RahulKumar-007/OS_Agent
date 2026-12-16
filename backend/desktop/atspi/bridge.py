"""Host-side persistent client wrapper for the `/usr/bin/python3` AT-SPI2 worker."""

from __future__ import annotations

import asyncio
from collections import deque
import os
import subprocess
import sys
import threading
from typing import Any, Deque, Dict, List, Optional, Sequence

from desktop.atspi.constants import DEFAULT_SYSTEM_PYTHON
from desktop.atspi.framing import encode_frame, read_frame
from desktop.atspi.matching import (
    check_toolkit_accessibility,
    classify_ui_tree,
    filter_ui_nodes,
)

_DEFAULT_WORKER_SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "atspi_bridge.py",
)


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
        self._worker_script = worker_script or _DEFAULT_WORKER_SCRIPT
        self._request_timeout = float(request_timeout)
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._stderr_lines: Deque[str] = deque(maxlen=40)
        self._stderr_thread: Optional[threading.Thread] = None
        self._req_counter = 0

    def _drain_stderr(self, pipe: Any) -> None:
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
            raise RuntimeError(
                f"AT-SPI worker failed ({op}): {last_err}"
                + (f" [stderr: {stderr_tail}]" if stderr_tail else "")
            )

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
