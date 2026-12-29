"""
Plain-English environment diagnostic (`doctor`) for NetRunner desktop automation.

Checks:
  1. X11 display server & input/windowing tools
  2. AT-SPI toolkit-accessibility bridge & bus
  3. LM Studio local inference server health
  4. Filesystem, runtime, and input permissions
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any
import urllib.error
import urllib.request

DEFAULT_LM_STUDIO_URL = "http://127.0.0.1:1234/v1"


@dataclass
class CheckResult:
    """Result of a single environment diagnostic check."""

    name: str
    status: str  # "ok", "warn", "fail"
    summary: str
    details: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DoctorReport:
    """Aggregated diagnostic report across all checks."""

    overall_status: str
    checks: list[CheckResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "checks": [c.to_dict() for c in self.checks],
        }

    def format_plain_english(self) -> str:
        lines = [f"NetRunner Doctor Report (overall: {self.overall_status.upper()})", ""]
        badge = {"ok": "[OK]", "warn": "[WARN]", "fail": "[FAIL]"}
        for check in self.checks:
            lines.append(f"{badge.get(check.status, '[?]')} {check.name}: {check.summary}")
            for detail in check.details:
                lines.append(f"    - {detail}")
        return "\n".join(lines)


def check_x11() -> CheckResult:
    display = os.environ.get("DISPLAY")
    session_type = os.environ.get("XDG_SESSION_TYPE", "")
    wayland_display = os.environ.get("WAYLAND_DISPLAY")
    details: list[str] = []

    if not display:
        if wayland_display or session_type == "wayland":
            return CheckResult(
                name="x11",
                status="fail",
                summary="No X11 DISPLAY is set; session appears to be pure Wayland.",
                details=[
                    f"XDG_SESSION_TYPE={session_type or 'unset'}, WAYLAND_DISPLAY={wayland_display or 'unset'}",
                    "Start an X11 or XWayland session and ensure DISPLAY is exported (e.g., DISPLAY=:0).",
                ],
            )
        return CheckResult(
            name="x11",
            status="fail",
            summary="DISPLAY environment variable is not set.",
            details=["Export DISPLAY (for example, DISPLAY=:0) or run inside a graphical X11 session."],
        )

    details.append(f"DISPLAY={display}")
    if session_type == "wayland" or wayland_display:
        details.append("Running under Wayland/XWayland; XTest input may be restricted to XWayland windows.")

    import ctypes.util

    has_libx11 = ctypes.util.find_library("X11") is not None
    has_libxtst = ctypes.util.find_library("Xtst") is not None
    if not has_libx11:
        try:
            ctypes.CDLL("libX11.so.6")
            has_libx11 = True
        except OSError:
            pass
    if not has_libxtst:
        try:
            ctypes.CDLL("libXtst.so.6")
            has_libxtst = True
        except OSError:
            pass

    has_xlib = importlib.util.find_spec("Xlib") is not None
    has_xdotool = shutil.which("xdotool") is not None
    has_xprop = shutil.which("xprop") is not None

    if not has_libx11 or not has_libxtst:
        missing = []
        if not has_libx11:
            missing.append("libX11.so.6")
        if not has_libxtst:
            missing.append("libXtst.so.6")
        return CheckResult(
            name="x11",
            status="fail",
            summary=f"DISPLAY={display} is set, but required native libraries are missing: {', '.join(missing)}.",
            details=details + ["Install libx11-6 and libxtst6 for AEGIS's ctypes X11/XTest backend."],
        )

    if not has_xlib and not has_xdotool:
        details.append("Note: python-xlib/xdotool not installed (optional; native libX11/libXtst backend is available).")

    if has_xprop:
        try:
            proc = subprocess.run(
                ["xprop", "-root", "-notype", "WM_NAME"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode != 0:
                return CheckResult(
                    name="x11",
                    status="fail",
                    summary=f"Cannot connect to X11 display {display}.",
                    details=details + [proc.stderr.strip() or "xprop failed to query root window."],
                )
        except Exception as exc:
            details.append(f"xprop check skipped: {exc}")

    return CheckResult(
        name="x11",
        status="ok",
        summary=f"X11 display {display} is available.",
        details=details,
    )


def check_atspi() -> CheckResult:
    details: list[str] = []
    has_gi = importlib.util.find_spec("gi") is not None
    has_pyatspi = importlib.util.find_spec("pyatspi") is not None

    if not has_gi and not has_pyatspi:
        return CheckResult(
            name="atspi",
            status="warn",
            summary="AT-SPI Python bindings (gi/pyatspi) are not installed.",
            details=[
                "Install python3-gi and gir1.2-atspi-2.0 (or python3-pyatspi) for UI-tree accessibility.",
            ],
        )

    gtk_modules = os.environ.get("GTK_MODULES", "")
    qt_a11y = os.environ.get("QT_ACCESSIBILITY", "")
    a11y_enabled = os.environ.get("ACCESSIBILITY_ENABLED", "")
    if "gail" in gtk_modules or "atk-bridge" in gtk_modules:
        details.append(f"GTK_MODULES={gtk_modules}")
    if qt_a11y:
        details.append(f"QT_ACCESSIBILITY={qt_a11y}")
    if a11y_enabled:
        details.append(f"ACCESSIBILITY_ENABLED={a11y_enabled}")

    bus_running = False
    try:
        proc = subprocess.run(
            ["pgrep", "-f", "at-spi"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        bus_running = proc.returncode == 0 and bool(proc.stdout.strip())
    except Exception:
        bus_running = False

    if not bus_running:
        return CheckResult(
            name="atspi",
            status="warn",
            summary="AT-SPI bindings found, but no running at-spi bus process was detected.",
            details=details + ["Ensure at-spi-bus-launcher / at-spi2-registryd is running in your desktop session."],
        )

    return CheckResult(
        name="atspi",
        status="ok",
        summary="AT-SPI accessibility bindings and bus are available.",
        details=details,
    )


def check_lm_studio(base_url: str | None = None, timeout: float = 2.0) -> CheckResult:
    url = (base_url or os.environ.get("LM_STUDIO_URL") or DEFAULT_LM_STUDIO_URL).rstrip("/")
    models_url = f"{url}/models"
    try:
        req = urllib.request.Request(models_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        return CheckResult(
            name="lm_studio",
            status="fail",
            summary=f"LM Studio is not reachable at {url}.",
            details=[
                f"Connection error: {exc.reason}",
                "Start LM Studio and enable the local server (default port 1234).",
            ],
        )
    except Exception as exc:
        return CheckResult(
            name="lm_studio",
            status="fail",
            summary=f"Failed to query LM Studio at {url}.",
            details=[str(exc)],
        )

    if status_code >= 400:
        return CheckResult(
            name="lm_studio",
            status="fail",
            summary=f"LM Studio returned HTTP {status_code} at {models_url}.",
            details=[],
        )

    models: list[str] = []
    try:
        payload = json.loads(body)
        models = [str(m.get("id", "")) for m in payload.get("data", []) if m.get("id")]
    except Exception:
        pass

    if not models:
        return CheckResult(
            name="lm_studio",
            status="warn",
            summary=f"LM Studio is reachable at {url}, but no models are currently loaded.",
            details=["Load a model in LM Studio before running inference."],
        )

    return CheckResult(
        name="lm_studio",
        status="ok",
        summary=f"LM Studio is healthy at {url} ({len(models)} model(s) loaded).",
        details=[f"Loaded models: {', '.join(models[:5])}"],
    )


def check_permissions(telemetry_dir: Path | None = None) -> CheckResult:
    details: list[str] = []
    issues: list[str] = []

    target_dir = telemetry_dir or (Path.home() / ".aegis" / "telemetry")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        probe = target_dir / ".doctor_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        details.append(f"Telemetry directory writable: {target_dir}")
    except Exception as exc:
        issues.append(f"Cannot write to telemetry directory {target_dir}: {exc}")

    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        runtime_path = Path(xdg_runtime)
        if runtime_path.exists() and os.access(runtime_path, os.R_OK | os.W_OK):
            details.append(f"XDG_RUNTIME_DIR accessible: {xdg_runtime}")
        else:
            issues.append(f"XDG_RUNTIME_DIR is not readable/writable: {xdg_runtime}")

    uinput = Path("/dev/uinput")
    if uinput.exists():
        if os.access(uinput, os.W_OK):
            details.append("/dev/uinput is writable.")
        else:
            details.append("/dev/uinput exists but is not writable (XTest will still work under X11).")

    if issues:
        return CheckResult(
            name="permissions",
            status="fail",
            summary="One or more required runtime/filesystem permissions are missing.",
            details=issues + details,
        )

    return CheckResult(
        name="permissions",
        status="ok",
        summary="Filesystem and runtime permissions look good.",
        details=details,
    )


def run_doctor(lm_studio_url: str | None = None) -> DoctorReport:
    checks = [
        check_x11(),
        check_atspi(),
        check_lm_studio(base_url=lm_studio_url),
        check_permissions(),
    ]
    statuses = {c.status for c in checks}
    if "fail" in statuses:
        overall = "fail"
    elif "warn" in statuses:
        overall = "warn"
    else:
        overall = "ok"
    return DoctorReport(overall_status=overall, checks=checks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NetRunner Desktop Doctor Diagnostic")
    parser.add_argument("--json", action="store_true", help="Output report as JSON")
    parser.add_argument("--lm-url", default=None, help="Override LM Studio base URL")
    args = parser.parse_args(argv)

    report = run_doctor(lm_studio_url=args.lm_url)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(report.format_plain_english())
    return 1 if report.overall_status == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
