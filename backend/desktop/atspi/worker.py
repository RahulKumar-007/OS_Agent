"""System-Python AT-SPI2 worker IPC loop."""

from __future__ import annotations

import os
import sys
from typing import Any, Dict

from desktop.atspi.actions import (
    perform_do_action,
    perform_focus_element,
    perform_set_text,
)
from desktop.atspi.framing import encode_frame, read_frame
from desktop.atspi.traversal import TreeCache, collect_tree, parse_origin, resolve_node


def _dispatch_request(atspi_mod: Any, cache: TreeCache, req: Dict[str, Any]) -> Dict[str, Any]:
    req_id = req.get("id")
    op = req.get("op")

    if op == "ping":
        return {"id": req_id, "ok": True, "pid": os.getpid()}

    if op == "status":
        desktop = atspi_mod.get_desktop(0)
        return {"id": req_id, "ok": True, "desktop_apps": int(desktop.get_child_count())}

    if op == "get_ui_tree":
        resp = collect_tree(
            atspi_mod,
            cache,
            window_title=str(req.get("window_title") or ""),
            pid=req.get("pid"),
            wm_class=str(req.get("wm_class") or ""),
            max_nodes=int(req.get("max_nodes") or 60),
            max_depth=int(req.get("max_depth") or 14),
            include_labels=bool(req.get("include_labels", False)),
            window_origin=parse_origin(req.get("window_origin")),
        )
        resp["id"] = req_id
        return resp

    if op in ("do_action", "set_text", "resolve_element", "focus_element"):
        node, meta = resolve_node(
            atspi_mod,
            cache,
            node_id=str(req.get("node_id") or ""),
            name=str(req.get("name") or ""),
            role=str(req.get("role") or ""),
            window_title=str(req.get("window_title") or ""),
            pid=req.get("pid"),
            window_origin=parse_origin(req.get("window_origin")) if op == "resolve_element" else None,
        )
        if op == "do_action":
            resp = perform_do_action(atspi_mod, node, meta, action_name=str(req.get("action_name") or ""))
        elif op == "set_text":
            resp = perform_set_text(node, meta, text=str(req.get("text") or ""))
        elif op == "resolve_element":
            resp = {"ok": False, "error": "UI element not found."} if node is None else {"ok": True, "element": meta}
        else:
            resp = perform_focus_element(node, meta)
        resp["id"] = req_id
        return resp

    return {"id": req_id, "ok": False, "error": f"Unknown op: {op}"}


def _worker_main() -> None:
    """Run the persistent length-prefixed JSON-lines AT-SPI2 worker loop on stdin/stdout."""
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

    cache = TreeCache()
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
            resp = _dispatch_request(Atspi, cache, req)
        except Exception as exc:
            resp = {"id": req_id, "ok": False, "error": str(exc)}

        stdout_buf.write(encode_frame(resp))
        stdout_buf.flush()
