"""
Bridge to the optional compiled `aegis-native` Rust binary.

Invokes the native `aegis-native` CLI when available for fast primitives
(cursor path interpolation, path checks, health ping) and falls back
gracefully to pure-Python implementations when the binary is absent or fails.
"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .x11.constants import DEFAULT_TICK_SEC
from .x11.mouse import interpolate_cursor_path as _py_interpolate_cursor_path

_REPO_ROOT = Path(__file__).resolve().parents[2]


def find_native_binary() -> Optional[str]:
    """Locate the compiled `aegis-native` executable if present."""
    env_bin = os.environ.get("AEGIS_NATIVE_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin

    candidates = (
        _REPO_ROOT / "rust" / "target" / "release" / "aegis-native",
        _REPO_ROOT / "rust" / "target" / "debug" / "aegis-native",
        _REPO_ROOT / "rust" / "aegis-native" / "target" / "release" / "aegis-native",
        _REPO_ROOT / "rust" / "aegis-native" / "target" / "debug" / "aegis-native",
    )
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)

    return shutil.which("aegis-native")


def _matches_rule_py(normalized_target: str, rule: str) -> bool:
    if any(ch in rule for ch in ("*", "?")):
        norm_rule = os.path.normpath(rule)
        return fnmatch.fnmatch(normalized_target, norm_rule)
    norm_rule = os.path.realpath(rule)
    if normalized_target == norm_rule:
        return True
    prefix = norm_rule if norm_rule.endswith(os.sep) else norm_rule + os.sep
    return normalized_target.startswith(prefix)


def _py_check_path(
    path: str,
    allowed: Sequence[str] = (),
    denied: Sequence[str] = (),
) -> Dict[str, Any]:
    """Pure-Python fallback for `aegis-native check-path`."""
    if not path or not path.strip():
        return {
            "path": path,
            "normalized": "",
            "allowed": False,
            "exists": False,
            "is_dir": False,
            "is_file": False,
            "reason": "empty path",
            "native": False,
        }
    if "\0" in path:
        return {
            "path": path,
            "normalized": "",
            "allowed": False,
            "exists": False,
            "is_dir": False,
            "is_file": False,
            "reason": "null byte in path",
            "native": False,
        }

    normalized = os.path.realpath(path)
    exists = os.path.exists(normalized)
    is_dir = os.path.isdir(normalized)
    is_file = os.path.isfile(normalized)

    for rule in denied:
        if rule and rule.strip() and _matches_rule_py(normalized, rule):
            return {
                "path": path,
                "normalized": normalized,
                "allowed": False,
                "exists": exists,
                "is_dir": is_dir,
                "is_file": is_file,
                "reason": f"matched denied rule: {rule}",
                "native": False,
            }

    non_empty_allowed = [r for r in allowed if r and r.strip()]
    if non_empty_allowed and not any(
        _matches_rule_py(normalized, rule) for rule in non_empty_allowed
    ):
        return {
            "path": path,
            "normalized": normalized,
            "allowed": False,
            "exists": exists,
            "is_dir": is_dir,
            "is_file": is_file,
            "reason": "not in allowed paths",
            "native": False,
        }

    return {
        "path": path,
        "normalized": normalized,
        "allowed": True,
        "exists": exists,
        "is_dir": is_dir,
        "is_file": is_file,
        "reason": "ok",
        "native": False,
    }


class RustBridge:
    """Wrapper around `aegis-native` with transparent Python fallbacks."""

    def __init__(self, binary_path: Optional[str] = None, timeout: float = 2.0):
        self.binary_path = binary_path if binary_path is not None else find_native_binary()
        self.timeout = timeout

    def is_available(self) -> bool:
        """Return True if the `aegis-native` binary is present and executable."""
        return bool(
            self.binary_path
            and os.path.isfile(self.binary_path)
            and os.access(self.binary_path, os.X_OK)
        )

    def _run_json(self, args: List[str], timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        if not self.is_available():
            return None
        try:
            proc = subprocess.run(
                [self.binary_path, *args],
                capture_output=True,
                text=True,
                timeout=timeout if timeout is not None else self.timeout,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return None
            parsed = json.loads(proc.stdout)
            return parsed if isinstance(parsed, dict) else None
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return None

    def ping(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Check native binary health, falling back to a status dict if unavailable."""
        data = self._run_json(["ping"], timeout=timeout)
        if data is not None:
            data["native"] = True
            return data
        return {
            "status": "fallback",
            "service": "aegis-native",
            "native": False,
        }

    def interpolate_cursor(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        speed: str = "fast",
        tick_sec: float = DEFAULT_TICK_SEC,
        timeout: Optional[float] = None,
    ) -> List[Tuple[int, int, float]]:
        """Generate cursor waypoints via `aegis-native` or Python fallback."""
        data = self._run_json(
            [
                "interpolate-cursor",
                "--start-x",
                str(float(start_x)),
                "--start-y",
                str(float(start_y)),
                "--end-x",
                str(float(end_x)),
                "--end-y",
                str(float(end_y)),
                "--speed",
                str(speed or "fast"),
                "--tick-sec",
                str(float(tick_sec)),
            ],
            timeout=timeout,
        )
        if data and isinstance(data.get("waypoints"), list) and data["waypoints"]:
            try:
                return [
                    (int(wp["x"]), int(wp["y"]), float(wp["sleep_after_sec"]))
                    for wp in data["waypoints"]
                ]
            except (KeyError, TypeError, ValueError):
                pass

        return _py_interpolate_cursor_path(
            start_x, start_y, end_x, end_y, speed=speed, tick_sec=tick_sec
        )

    def check_path(
        self,
        path: str,
        allowed: Optional[Iterable[str]] = None,
        denied: Optional[Iterable[str]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Validate a filesystem path via `aegis-native` or Python fallback."""
        allowed_list = list(allowed or ())
        denied_list = list(denied or ())

        args = ["check-path", "--path", path]
        for rule in allowed_list:
            args.extend(["--allow", rule])
        for rule in denied_list:
            args.extend(["--deny", rule])

        data = self._run_json(args, timeout=timeout)
        if data is not None and "allowed" in data:
            data["native"] = True
            return data

        return _py_check_path(path, allowed=allowed_list, denied=denied_list)


_default_bridge: Optional[RustBridge] = None


def get_rust_bridge() -> RustBridge:
    """Return a shared default `RustBridge` instance."""
    global _default_bridge
    if _default_bridge is None:
        _default_bridge = RustBridge()
    return _default_bridge


def ping() -> Dict[str, Any]:
    """Module-level convenience wrapper for `RustBridge.ping()`."""
    return get_rust_bridge().ping()


def interpolate_cursor(
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    speed: str = "fast",
    tick_sec: float = DEFAULT_TICK_SEC,
) -> List[Tuple[int, int, float]]:
    """Module-level convenience wrapper for `RustBridge.interpolate_cursor()`."""
    return get_rust_bridge().interpolate_cursor(
        start_x, start_y, end_x, end_y, speed=speed, tick_sec=tick_sec
    )


def check_path(
    path: str,
    allowed: Optional[Iterable[str]] = None,
    denied: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Module-level convenience wrapper for `RustBridge.check_path()`."""
    return get_rust_bridge().check_path(path, allowed=allowed, denied=denied)
