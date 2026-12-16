"""Length-prefixed JSON-lines IPC framing helpers for the AT-SPI2 worker."""

from __future__ import annotations

import json
import select
import time
from typing import Any, BinaryIO, Dict, List, Optional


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


def _read_exact(
    stream: BinaryIO,
    n: int,
    fd: Optional[int] = None,
    deadline: Optional[float] = None,
) -> bytes:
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
