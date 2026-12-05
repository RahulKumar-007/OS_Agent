"""
Shared helper utilities for AEGIS tools.
"""
import os
from typing import Iterable, Iterator, Optional, Set

DEFAULT_SKIP_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".cache",
    ".npm",
    ".cargo",
    "site-packages",
    ".Trash",
    "$RECYCLE.BIN",
}


def format_size(size_bytes: int) -> str:
    """Human-readable byte size formatting."""
    if not size_bytes:
        return "0 B"
    val = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024:
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024
    return f"{val:.1f} PB"


def iter_files(
    root: str,
    recursive: bool = True,
    include_hidden: bool = False,
    skip_dirs: Optional[Iterable[str]] = None,
) -> Iterator[str]:
    """Yield file paths under `root`, skipping hidden/build directories consistently."""
    skip = set(skip_dirs) if skip_dirs is not None else DEFAULT_SKIP_DIRS
    root_exp = os.path.expanduser(root)
    if os.path.isfile(root_exp):
        yield root_exp
        return
    if not os.path.isdir(root_exp):
        return

    if not recursive:
        try:
            for entry in os.scandir(root_exp):
                if not include_hidden and entry.name.startswith("."):
                    continue
                if entry.is_file():
                    yield entry.path
        except OSError:
            return
        return

    for dirpath, dirnames, filenames in os.walk(root_exp, topdown=True, onerror=lambda _e: None):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in skip and (include_hidden or not d.startswith("."))
        ]
        for fname in filenames:
            if not include_hidden and fname.startswith("."):
                continue
            yield os.path.join(dirpath, fname)
