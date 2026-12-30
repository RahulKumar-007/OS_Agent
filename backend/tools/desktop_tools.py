"""
Desktop Environment Awareness & Control Tools (Linux X11/XTest + Native OS).

Gives the agent fast, interruptible control over the Linux desktop:
  - Clipboard read/write/history
  - Screenshots (full / region / cropped active window)
  - Desktop notifications
  - Window management (list / focus / minimize via XIconifyWindow / maximize / restore / close / active)
  - Display/monitor info (with +x+y offsets and refresh rates)
  - Fast X11/XTest mouse & keyboard primitives (mouse_move, mouse_click, type_text, press_hotkey, scroll)
  - App discovery & launching (list_installed_apps, launch_app)
  - Deterministic OS media & volume controls (media_control, volume_control)
"""

import asyncio
import base64
import configparser
import os
import re
import shlex
import shutil
import subprocess
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from agent.run_controller import get_current_run, get_current_run_events
from api.event_hub import hub
from desktop.app_profiles import get_launch_flags_for_app
from desktop.element_cache import get_element_cache
from desktop.x11_input import UserAbortError, get_default_cursor_speed, get_x11_driver
from tools.base import Tool, ToolResult


# ── Helpers ──────────────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: float = 5.0, input_data: Optional[bytes] = None) -> subprocess.CompletedProcess:
    """Run a subprocess synchronously, capturing output."""
    return subprocess.run(
        cmd,
        capture_output=True,
        input=input_data,
        timeout=timeout,
    )


def _has(*cmds: str) -> Optional[str]:
    """Return the first available command from the list, or None."""
    for cmd in cmds:
        if shutil.which(cmd):
            return cmd
    return None


def _make_cursor_tick_cb(
    loop: Optional[asyncio.AbstractEventLoop],
    speed: str,
    task_id: Optional[str],
    min_interval_s: float = 0.025,
) -> Optional[Callable[[int, int], None]]:
    """Build a throttled thread-safe callback that broadcasts overlay_cursor updates."""
    if loop is None or loop.is_closed():
        return None
    last_emit = [0.0]

    def _on_tick(x: int, y: int) -> None:
        now = time.monotonic()
        if now - last_emit[0] < min_interval_s:
            return
        last_emit[0] = now
        hub.schedule_broadcast(
            {
                "type": "overlay_cursor",
                "x": int(x),
                "y": int(y),
                "speed": speed,
                "clicking": False,
                "task_id": task_id,
            },
            loop=loop,
        )

    return _on_tick


def _abort_result(exc: UserAbortError) -> ToolResult:
    user_takeover = exc.reason in ("user_mouse", "user_key")
    return ToolResult(
        success=False,
        data={
            "aborted": True,
            "reason": exc.reason,
            "user_takeover": user_takeover,
        },
        message=str(exc),
    )


# ── Clipboard ────────────────────────────────────────────────────────────────

_CLIP_HISTORY: List[dict] = []  # in-process history (up to 50 entries)
_MAX_HISTORY = 50


class ClipboardReadTool(Tool):
    name = "clipboard_read"
    domain = "desktop"
    description = "Read the current text content of the system clipboard."
    parameters_schema = {}

    async def execute(self, args: Dict) -> ToolResult:
        content = await asyncio.to_thread(self._read)
        if content is None:
            return ToolResult(success=False, message="No clipboard tool found (install xclip or xsel).")
        return ToolResult(success=True, data={"content": content}, message="Clipboard read successfully.")

    @staticmethod
    def _read() -> Optional[str]:
        for tool, flag in [("xclip", ["-selection", "clipboard", "-o"]),
                           ("xsel",  ["--clipboard", "--output"]),
                           ("wl-paste", [])]:
            if shutil.which(tool):
                try:
                    r = subprocess.run([tool] + flag, capture_output=True, timeout=3)
                    if r.returncode == 0:
                        return r.stdout.decode(errors="replace")
                    err_low = (r.stderr or b"").decode(errors="replace").lower()
                    if any(tok in err_low for tok in (
                        "target string not available",
                        "no selection",
                        "nothing is copied",
                        "clipboard is empty",
                    )):
                        return ""
                except Exception:
                    pass
        return None


class ClipboardWriteTool(Tool):
    name = "clipboard_write"
    domain = "desktop"
    description = "Write text to the system clipboard."
    parameters_schema = {
        "text": "The text to copy to the clipboard.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        text = args.get("text", "")
        success = await asyncio.to_thread(self._write, text)
        if not success:
            return ToolResult(success=False, message="No clipboard tool found (install xclip or xsel).")
        _CLIP_HISTORY.insert(0, {"content": text, "timestamp": datetime.now().isoformat()})
        if len(_CLIP_HISTORY) > _MAX_HISTORY:
            _CLIP_HISTORY.pop()
        return ToolResult(success=True, data={"written": len(text)}, message="Text copied to clipboard.")

    @staticmethod
    def _write(text: str) -> bool:
        for tool, flag in [("xclip", ["-selection", "clipboard"]),
                           ("xsel",  ["--clipboard", "--input"]),
                           ("wl-copy", [])]:
            if shutil.which(tool):
                try:
                    r = subprocess.run([tool] + flag, input=text.encode(), capture_output=True, timeout=3)
                    return r.returncode == 0
                except Exception:
                    pass
        return False


class ClipboardHistoryTool(Tool):
    name = "clipboard_history"
    domain = "desktop"
    description = "Get in-session clipboard history (content copied via clipboard_write)."
    parameters_schema = {
        "limit": "(optional) Number of entries to return. Default 20.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        limit = int(args.get("limit", 20))
        return ToolResult(
            success=True,
            data={"history": _CLIP_HISTORY[:limit], "total": len(_CLIP_HISTORY)},
            message=f"{min(limit, len(_CLIP_HISTORY))} clipboard entries.",
        )


# ── Screenshots ──────────────────────────────────────────────────────────────

class ScreenshotTool(Tool):
    name = "take_screenshot"
    domain = "desktop"
    description = (
        "Take a screenshot and save it to disk. Supports full screen, active window, "
        "or a region (x,y,width,height). Returns the saved file path and base64-encoded image."
    )
    parameters_schema = {
        "mode": "(optional) 'full' | 'window' | 'region'. Default 'full'.",
        "x":      "(optional, region) Left pixel.",
        "y":      "(optional, region) Top pixel.",
        "width":  "(optional, region) Width in pixels.",
        "height": "(optional, region) Height in pixels.",
        "output": "(optional) Destination file path. Defaults to ~/Screenshots/<timestamp>.png.",
        "delay":  "(optional) Seconds to wait before capturing. Default 0.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        mode   = args.get("mode", "full")
        delay  = int(args.get("delay", 0))
        output = args.get("output") or os.path.join(
            os.path.expanduser("~"), "Screenshots",
            f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png",
        )
        os.makedirs(os.path.dirname(output), exist_ok=True)

        region = None
        if mode == "region":
            region = (
                int(args.get("x", 0)),
                int(args.get("y", 0)),
                int(args.get("width", 800)),
                int(args.get("height", 600)),
            )

        ok, msg = await asyncio.to_thread(self._capture, mode, delay, output, region)
        if not ok:
            return ToolResult(success=False, message=msg)

        b64 = ""
        try:
            with open(output, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
        except Exception:
            pass

        return ToolResult(
            success=True,
            data={"path": output, "image_base64": b64},
            message=f"Screenshot saved to {output}",
        )

    @staticmethod
    def _get_active_window_bbox() -> Optional[Tuple[int, int, int, int]]:
        """Return (x, y, width, height) of the active window via X11."""
        try:
            info = get_x11_driver().get_active_window()
            if info and isinstance(info.get("geometry"), dict):
                g = info["geometry"]
                w = int(g.get("width", 0))
                h = int(g.get("height", 0))
                if w > 0 and h > 0:
                    return int(g.get("x", 0)), int(g.get("y", 0)), w, h
        except Exception:
            pass
        return None

    @classmethod
    def _capture(cls, mode: str, delay: int, output: str, region) -> tuple[bool, str]:
        if delay:
            time.sleep(delay)

        # Try scrot if available
        if shutil.which("scrot"):
            cmd = ["scrot", output]
            if mode == "window":
                cmd = ["scrot", "--focused", output]
            elif mode == "region" and region:
                x, y, w, h = region
                cmd = ["scrot", "--area", f"{x},{y},{w},{h}", output]
            r = subprocess.run(cmd, capture_output=True, timeout=10)
            if r.returncode == 0:
                return True, "scrot capture"

        # Try gnome-screenshot if available
        if shutil.which("gnome-screenshot"):
            cmd = ["gnome-screenshot", f"--file={output}"]
            if mode == "window":
                cmd.append("--window")
            elif mode == "region":
                cmd.append("--area")
            r = subprocess.run(cmd, capture_output=True, timeout=10)
            if r.returncode == 0:
                return True, "gnome-screenshot capture"

        # Try import (ImageMagick)
        if shutil.which("import"):
            if mode == "region" and region:
                x, y, w, h = region
                cx = max(0, int(x))
                cy = max(0, int(y))
                cw = max(1, int(w) - (cx - int(x)))
                ch = max(1, int(h) - (cy - int(y)))
                cmd = ["import", "-window", "root", "-crop", f"{cw}x{ch}+{cx}+{cy}", "+repage", output]
                r = subprocess.run(cmd, capture_output=True, timeout=10)
                if r.returncode == 0:
                    return True, "ImageMagick capture"
            elif mode == "window":
                bbox = cls._get_active_window_bbox()
                if bbox:
                    x, y, w, h = bbox
                    cx = max(0, int(x))
                    cy = max(0, int(y))
                    cw = max(1, int(w) - (cx - int(x)))
                    ch = max(1, int(h) - (cy - int(y)))
                    cmd = ["import", "-window", "root", "-crop", f"{cw}x{ch}+{cx}+{cy}", "+repage", output]
                    r = subprocess.run(cmd, capture_output=True, timeout=10)
                    if r.returncode == 0:
                        return True, "ImageMagick window capture"
            else:
                cmd = ["import", "-window", "root", output]
                r = subprocess.run(cmd, capture_output=True, timeout=10)
                if r.returncode == 0:
                    return True, "ImageMagick capture"

        # Python PIL/Pillow + X11 active window crop
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab()
            if mode == "region" and region:
                x, y, w, h = region
                left = max(0, x)
                top = max(0, y)
                right = min(img.width, x + w)
                bottom = min(img.height, y + h)
                if right > left and bottom > top:
                    img = img.crop((left, top, right, bottom))
            elif mode == "window":
                bbox = cls._get_active_window_bbox()
                if bbox is None:
                    return False, "Could not determine active window geometry for window screenshot."
                x, y, w, h = bbox
                left = max(0, x)
                top = max(0, y)
                right = min(img.width, x + w)
                bottom = min(img.height, y + h)
                if right <= left or bottom <= top:
                    return False, "Active window is outside screen bounds."
                img = img.crop((left, top, right, bottom))
            img.save(output)
            return True, f"PIL {mode} capture"
        except Exception as exc:
            return False, f"Screenshot capture failed: {exc}"


# ── Desktop Notifications ─────────────────────────────────────────────────────

class DesktopNotificationTool(Tool):
    name = "desktop_notify"
    domain = "desktop"
    description = "Send a native Linux desktop notification via notify-send."
    parameters_schema = {
        "title":   "Notification title.",
        "body":    "(optional) Notification body text.",
        "urgency": "(optional) 'low' | 'normal' | 'critical'. Default 'normal'.",
        "icon":    "(optional) Icon name or path.",
        "timeout": "(optional) Duration in milliseconds. Default 5000.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        title   = args.get("title", "NetRunner Notification")
        body    = args.get("body", "")
        urgency = args.get("urgency", "normal")
        icon    = args.get("icon", "dialog-information")
        timeout = int(args.get("timeout", 5000))

        if not shutil.which("notify-send"):
            return ToolResult(success=False, message="notify-send not found. Install libnotify-bin.")

        cmd = [
            "notify-send",
            "--urgency", urgency,
            "--icon", icon,
            f"--expire-time={timeout}",
            title,
        ]
        if body:
            cmd.append(body)

        r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, timeout=5)
        if r.returncode != 0:
            return ToolResult(success=False, message=r.stderr.decode(errors="replace") or "notify-send failed.")
        return ToolResult(success=True, message=f"Notification sent: {title}")


# ── Window Management ─────────────────────────────────────────────────────────

class ListWindowsTool(Tool):
    name = "list_windows"
    domain = "desktop"
    description = "List all open windows on the desktop (title, class, PID, geometry, window ID)."
    parameters_schema = {}

    async def execute(self, args: Dict) -> ToolResult:
        windows = await asyncio.to_thread(self._list)
        if windows is None:
            return ToolResult(
                success=False,
                message="Window listing failed (no X11 display, wmctrl, or xdotool available).",
            )
        return ToolResult(
            success=True,
            data={"windows": windows, "count": len(windows)},
            message=f"{len(windows)} window(s) found.",
        )

    @staticmethod
    def _list() -> Optional[list]:
        try:
            wins = get_x11_driver().list_windows()
            if wins:
                return wins
        except Exception:
            pass

        if shutil.which("wmctrl"):
            r = subprocess.run(["wmctrl", "-l", "-p"], capture_output=True, timeout=5)
            if r.returncode == 0:
                windows = []
                for line in r.stdout.decode(errors="replace").strip().splitlines():
                    parts = line.split(None, 4)
                    if len(parts) >= 5:
                        windows.append({
                            "id":      parts[0],
                            "window_id": parts[0],
                            "desktop": parts[1],
                            "pid":     parts[2],
                            "host":    parts[3],
                            "title":   parts[4],
                        })
                return windows

        if shutil.which("xdotool"):
            r = subprocess.run(
                ["xdotool", "search", "--onlyvisible", "--name", ""],
                capture_output=True, timeout=5,
            )
            if r.returncode == 0:
                ids = r.stdout.decode().strip().splitlines()
                windows = []
                for wid in ids[:50]:
                    rn = subprocess.run(["xdotool", "getwindowname", wid], capture_output=True, timeout=2)
                    windows.append({"id": wid, "window_id": wid, "title": rn.stdout.decode().strip()})
                return windows
        return None


class FocusWindowTool(Tool):
    name = "focus_window"
    domain = "desktop"
    description = "Focus/raise a window by title substring, class, or window ID."
    parameters_schema = {
        "title":     "(optional) Window title or class substring to match.",
        "window_id": "(optional) Exact window ID (hex) from list_windows.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        title     = args.get("title", "")
        window_id = args.get("window_id", "")
        ok, msg = await asyncio.to_thread(self._focus, title, window_id)
        if ok:
            get_element_cache().invalidate_all()
        return ToolResult(success=ok, message=msg)

    @staticmethod
    def _focus(title: str, window_id: str) -> tuple[bool, str]:
        try:
            ok, msg = get_x11_driver().focus_window(window_id=window_id, title=title)
            if ok:
                return True, msg
        except Exception:
            pass

        if shutil.which("wmctrl"):
            if window_id:
                r = subprocess.run(["wmctrl", "-ia", window_id], capture_output=True, timeout=5)
            else:
                r = subprocess.run(["wmctrl", "-a", title], capture_output=True, timeout=5)
            if r.returncode == 0:
                return True, f"Focused: {title or window_id}"
        if shutil.which("xdotool") and title:
            r = subprocess.run(
                ["xdotool", "search", "--name", title, "windowfocus", "--sync"],
                capture_output=True, timeout=5,
            )
            if r.returncode == 0:
                return True, f"Focused: {title}"
        return False, "Could not focus window."


class WindowActionTool(Tool):
    name = "window_action"
    domain = "desktop"
    description = "Minimize, maximize, restore, or close a window by title or window ID."
    parameters_schema = {
        "action":    "'minimize' | 'maximize' | 'restore' | 'close'",
        "title":     "(optional) Window title substring.",
        "window_id": "(optional) Exact window ID from list_windows.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        action    = args.get("action", "minimize")
        title     = args.get("title", "")
        window_id = args.get("window_id", "")
        ok, msg = await asyncio.to_thread(self._action, action, title, window_id)
        if ok:
            get_element_cache().invalidate_all()
        return ToolResult(success=ok, message=msg)

    @staticmethod
    def _action(action: str, title: str, window_id: str) -> tuple[bool, str]:
        act = (action or "").lower()
        if act not in ("minimize", "maximize", "restore", "close"):
            return False, f"Unknown action: {action}"

        # Prefer direct X11 (uses XIconifyWindow for minimize so GNOME Mutter obeys)
        try:
            ok, msg = get_x11_driver().window_action(act, window_id=window_id, title=title)
            if ok:
                return True, msg
        except Exception:
            pass

        if act == "minimize":
            if shutil.which("xdotool"):
                if window_id:
                    wid = str(int(window_id, 16)) if str(window_id).startswith("0x") else str(window_id)
                    r = subprocess.run(["xdotool", "windowminimize", wid], capture_output=True, timeout=5)
                else:
                    r = subprocess.run(["xdotool", "search", "--name", title, "windowminimize"], capture_output=True, timeout=5)
                if r.returncode == 0:
                    return True, "minimize applied"
            if shutil.which("wmctrl"):
                if window_id:
                    r = subprocess.run(["wmctrl", "-ir", window_id, "-b", "add,hidden"], capture_output=True, timeout=5)
                else:
                    r = subprocess.run(["wmctrl", "-r", title, "-b", "add,hidden"], capture_output=True, timeout=5)
                return (r.returncode == 0), (r.stderr.decode(errors="replace") or "minimize applied")
            return False, "Could not minimize window."

        if not shutil.which("wmctrl"):
            return False, "wmctrl is required as fallback for window actions."

        _map = {
            "maximize": "add,maximized_vert,maximized_horz",
            "restore":  "remove,maximized_vert,maximized_horz",
        }
        if act == "close":
            cmd = ["wmctrl", "-ic", window_id] if window_id else ["wmctrl", "-c", title]
        else:
            prop = _map[act]
            cmd = ["wmctrl", "-ir", window_id, "-b", prop] if window_id else ["wmctrl", "-r", title, "-b", prop]

        r = subprocess.run(cmd, capture_output=True, timeout=5)
        return (r.returncode == 0), (r.stderr.decode(errors="replace") or f"{act} applied")


class GetActiveWindowTool(Tool):
    name = "get_active_window"
    domain = "desktop"
    description = "Get the currently focused/active window title, WM_CLASS, PID, and geometry."
    parameters_schema = {}

    async def execute(self, args: Dict) -> ToolResult:
        info = await asyncio.to_thread(self._active)
        if info is None:
            return ToolResult(success=False, message="Could not retrieve active window.")
        return ToolResult(success=True, data=info, message="Active window retrieved.")

    @staticmethod
    def _active() -> Optional[dict]:
        try:
            info = get_x11_driver().get_active_window()
            if info:
                return info
        except Exception:
            pass

        if shutil.which("xdotool"):
            wid_r = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, timeout=3)
            if wid_r.returncode == 0:
                wid = wid_r.stdout.decode().strip()
                name_r = subprocess.run(["xdotool", "getwindowname", wid], capture_output=True, timeout=3)
                pid_r  = subprocess.run(["xdotool", "getwindowpid",  wid], capture_output=True, timeout=3)
                return {
                    "window_id": wid,
                    "title": name_r.stdout.decode().strip(),
                    "pid":   pid_r.stdout.decode().strip(),
                }
        if shutil.which("xprop"):
            r = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, timeout=3)
            if r.returncode == 0:
                return {"raw": r.stdout.decode().strip()}
        return None


# ── Display / Monitor Info ────────────────────────────────────────────────────

class DisplayInfoTool(Tool):
    name = "display_info"
    domain = "desktop"
    description = "Get information about connected monitors: resolution, +x+y offset, refresh rate, primary status."
    parameters_schema = {}

    async def execute(self, args: Dict) -> ToolResult:
        monitors = await asyncio.to_thread(self._monitors)
        if monitors is None:
            return ToolResult(success=False, message="xrandr is required. Install x11-xserver-utils.")
        return ToolResult(
            success=True,
            data={"monitors": monitors, "count": len(monitors)},
            message=f"{len(monitors)} monitor(s) detected.",
        )

    @staticmethod
    def _parse_xrandr(output: str) -> list:
        monitors = []
        current = None
        geom_re = re.compile(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)")
        rate_re = re.compile(r"(\d+(?:\.\d+)?)\*")

        for line in output.splitlines():
            if " connected" in line or " disconnected" in line:
                if current:
                    monitors.append(current)
                connected = " connected" in line
                parts = line.split()
                name = parts[0]
                m = geom_re.search(line)
                x = int(m.group(3)) if m else 0
                y = int(m.group(4)) if m else 0
                w = int(m.group(1)) if m else None
                h = int(m.group(2)) if m else None
                res = f"{w}x{h}" if (w is not None and h is not None) else None
                current = {
                    "name": name,
                    "connected": connected,
                    "primary": "primary" in parts,
                    "resolution": res,
                    "width": w,
                    "height": h,
                    "x": x,
                    "y": y,
                    "offset": f"{x:+d}{y:+d}" if m else "+0+0",
                    "refresh_rate": None,
                }
            elif current and "*" in line:
                parts = line.strip().split()
                if parts and "x" in parts[0] and not current.get("resolution"):
                    current["resolution"] = parts[0]
                    dims = parts[0].split("x", 1)
                    if len(dims) == 2 and dims[0].isdigit() and dims[1].isdigit():
                        current["width"] = int(dims[0])
                        current["height"] = int(dims[1])
                rm = rate_re.search(line)
                if rm:
                    current["refresh_rate"] = float(rm.group(1))

        if current:
            monitors.append(current)
        return monitors

    @classmethod
    def _monitors(cls) -> Optional[list]:
        if not shutil.which("xrandr"):
            return None
        r = subprocess.run(["xrandr", "--query"], capture_output=True, timeout=5)
        if r.returncode != 0:
            return None
        return cls._parse_xrandr(r.stdout.decode(errors="replace"))


# ── Fast X11/XTest GUI Input Tools ───────────────────────────────────────────

def _to_int(val, field: str) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for '{field}': {val!r}") from exc


class MouseMoveTool(Tool):
    name = "mouse_move"
    domain = "desktop"
    description = "Move the mouse cursor smoothly to (x, y) using configurable cursor speed."
    parameters_schema = {
        "x": "Target X pixel coordinate.",
        "y": "Target Y pixel coordinate.",
        "speed": "(optional) 'instant' | 'fast' | 'normal' | 'human'. Default 'fast'.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        if "x" not in args or "y" not in args:
            return ToolResult(success=False, message="Both 'x' and 'y' coordinates are required.")
        try:
            x = _to_int(args["x"], "x")
            y = _to_int(args["y"], "y")
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        speed = str(args.get("speed") or get_default_cursor_speed()).lower()
        abort_ev, pause_ev = get_current_run_events()
        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        loop = asyncio.get_running_loop()

        await hub.emit_overlay_status("executing", f"Moving cursor to ({x}, {y})", speed=speed, task_id=task_id)
        on_tick = _make_cursor_tick_cb(loop, speed, task_id)
        try:
            fx, fy = await asyncio.to_thread(
                get_x11_driver().move_mouse, x, y, speed, abort_ev, pause_ev, on_tick
            )
        except UserAbortError as exc:
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)

        await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=False, task_id=task_id)
        return ToolResult(success=True, data={"x": fx, "y": fy, "speed": speed}, message=f"Cursor moved to ({fx}, {fy}).")


class MouseClickTool(Tool):
    name = "mouse_click"
    domain = "desktop"
    description = "Click, double-click, right-click, or drag with the mouse at (x, y) or current cursor position."
    parameters_schema = {
        "x": "(optional) Target X coordinate. Uses current cursor if omitted.",
        "y": "(optional) Target Y coordinate. Uses current cursor if omitted.",
        "button": "(optional) 'left' | 'right' | 'middle'. Default 'left'.",
        "clicks": "(optional) Number of clicks (1 or 2). Default 1.",
        "action": "(optional) 'click' | 'double_click' | 'right_click' | 'middle_click' | 'drag'.",
        "end_x": "(optional, drag) Destination X coordinate.",
        "end_y": "(optional, drag) Destination Y coordinate.",
        "speed": "(optional) 'instant' | 'fast' | 'normal' | 'human'. Default 'fast'.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        action = str(args.get("action") or "click").lower()
        button = str(args.get("button") or "left").lower()
        try:
            clicks = _to_int(args.get("clicks", 1), "clicks")
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        speed = str(args.get("speed") or get_default_cursor_speed()).lower()

        if action == "double_click":
            clicks = 2
            button = "left"
        elif action == "right_click":
            button = "right"
            clicks = 1
        elif action == "middle_click":
            button = "middle"
            clicks = 1

        try:
            x = _to_int(args["x"], "x") if args.get("x") is not None else None
            y = _to_int(args["y"], "y") if args.get("y") is not None else None
            end_x = _to_int(args["end_x"], "end_x") if args.get("end_x") is not None else None
            end_y = _to_int(args["end_y"], "end_y") if args.get("end_y") is not None else None
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))

        abort_ev, pause_ev = get_current_run_events()
        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        loop = asyncio.get_running_loop()
        on_tick = _make_cursor_tick_cb(loop, speed, task_id)

        is_drag = action == "drag" or (end_x is not None and end_y is not None)
        if is_drag:
            if x is None or y is None or end_x is None or end_y is None:
                return ToolResult(success=False, message="Drag requires x, y, end_x, and end_y.")
            await hub.emit_overlay_status("executing", f"Dragging ({x},{y}) → ({end_x},{end_y})", speed=speed, task_id=task_id)
            await hub.emit_overlay_highlight(x - 18, y - 18, 36, 36, label="Drag Start", task_id=task_id)
            try:
                fx, fy = await asyncio.to_thread(
                    get_x11_driver().drag, x, y, end_x, end_y, button, speed, abort_ev, pause_ev, on_tick
                )
            except UserAbortError as exc:
                await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
                return _abort_result(exc)
            await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=True, button=button, task_id=task_id)
            return ToolResult(
                success=True,
                data={"action": "drag", "start": [x, y], "end": [fx, fy], "button": button},
                message=f"Dragged {button} from ({x}, {y}) to ({fx}, {fy}).",
            )

        if x is not None and y is not None:
            await hub.emit_overlay_highlight(x - 20, y - 20, 40, 40, label=f"{button} click", task_id=task_id)
        await hub.emit_overlay_status("executing", f"Clicking {button}", speed=speed, task_id=task_id)
        try:
            fx, fy = await asyncio.to_thread(
                get_x11_driver().click, x, y, button, clicks, speed, abort_ev, pause_ev, on_tick
            )
        except UserAbortError as exc:
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)

        await hub.emit_overlay_cursor(fx, fy, speed=speed, clicking=True, button=button, task_id=task_id)
        get_element_cache().invalidate_all()
        return ToolResult(
            success=True,
            data={"x": fx, "y": fy, "button": button, "clicks": clicks},
            message=f"Clicked {button} ({clicks}x) at ({fx}, {fy}).",
        )


class TypeTextTool(Tool):
    name = "type_text"
    domain = "desktop"
    description = "Type text into the currently focused window via XTest keyboard events."
    parameters_schema = {
        "text": "Text string to type.",
        "interval_ms": "(optional) Delay between keystrokes in ms. Default 12.",
        "press_enter": "(optional) Whether to press Return after typing. Default false.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        text = str(args.get("text") or "")
        interval_ms = int(args.get("interval_ms", 12))
        press_enter = bool(args.get("press_enter", False))
        if not text and not press_enter:
            return ToolResult(success=False, message="Provide 'text' or 'press_enter=true'.")

        abort_ev, pause_ev = get_current_run_events()
        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        await hub.emit_overlay_status("executing", f"Typing {len(text)} char(s)…", task_id=task_id)
        try:
            count = await asyncio.to_thread(
                get_x11_driver().type_text, text, interval_ms, press_enter, abort_ev, pause_ev
            )
        except UserAbortError as exc:
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)

        get_element_cache().invalidate_all()
        return ToolResult(
            success=True,
            data={"typed_chars": count, "press_enter": press_enter},
            message=f"Typed {count} keystroke(s).",
        )


class PressHotkeyTool(Tool):
    name = "press_hotkey"
    domain = "desktop"
    description = "Press a keyboard shortcut or key (e.g. 'ctrl+c', 'ctrl+shift+t', 'alt+tab', 'Return')."
    parameters_schema = {
        "keys": "Shortcut string like 'ctrl+l' or list of keys like ['ctrl', 'shift', 't'].",
    }

    async def execute(self, args: Dict) -> ToolResult:
        keys = args.get("keys")
        if not keys:
            return ToolResult(success=False, message="'keys' is required (e.g. 'ctrl+c' or ['ctrl', 'c']).")

        abort_ev, pause_ev = get_current_run_events()
        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        label = "+".join(keys) if isinstance(keys, (list, tuple)) else str(keys)
        await hub.emit_overlay_status("executing", f"Pressing {label}", task_id=task_id)
        try:
            pressed = await asyncio.to_thread(
                get_x11_driver().press_hotkey, keys, abort_ev, pause_ev
            )
        except UserAbortError as exc:
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))

        get_element_cache().invalidate_all()
        return ToolResult(success=True, data={"keys": pressed}, message=f"Pressed hotkey: {'+'.join(pressed)}.")


class ScrollTool(Tool):
    name = "scroll"
    domain = "desktop"
    description = "Scroll up, down, left, or right at the current cursor or specified (x, y) coordinates."
    parameters_schema = {
        "direction": "(optional) 'up' | 'down' | 'left' | 'right'. Default 'down'.",
        "amount": "(optional) Scroll ticks (1-50). Default 3.",
        "x": "(optional) Move to X before scrolling.",
        "y": "(optional) Move to Y before scrolling.",
        "speed": "(optional) Cursor speed if x/y specified. Default 'fast'.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        direction = str(args.get("direction") or "down").lower()
        if direction not in ("up", "down", "left", "right"):
            return ToolResult(success=False, message=f"Invalid scroll direction: {direction}")
        try:
            amount = _to_int(args.get("amount", 3), "amount")
            x = _to_int(args["x"], "x") if args.get("x") is not None else None
            y = _to_int(args["y"], "y") if args.get("y") is not None else None
        except ValueError as exc:
            return ToolResult(success=False, message=str(exc))
        speed = str(args.get("speed") or get_default_cursor_speed()).lower()

        abort_ev, pause_ev = get_current_run_events()
        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        loop = asyncio.get_running_loop()
        on_tick = _make_cursor_tick_cb(loop, speed, task_id)

        await hub.emit_overlay_status("executing", f"Scrolling {direction} ({amount})", speed=speed, task_id=task_id)
        try:
            fx, fy = await asyncio.to_thread(
                get_x11_driver().scroll, direction, amount, x, y, speed, abort_ev, pause_ev, on_tick
            )
        except UserAbortError as exc:
            await hub.emit_overlay_clear(reason=exc.reason, task_id=task_id)
            return _abort_result(exc)

        get_element_cache().invalidate_all()
        return ToolResult(
            success=True,
            data={"direction": direction, "amount": amount, "x": fx, "y": fy},
            message=f"Scrolled {direction} {amount} tick(s) at ({fx}, {fy}).",
        )


# ── App Discovery & Launching ────────────────────────────────────────────────

DEFAULT_DESKTOP_ENTRY_DIRS: Tuple[str, ...] = (
    os.path.expanduser("~/.local/share/applications"),
    "/usr/local/share/applications",
    "/usr/share/applications",
    os.path.expanduser("~/.local/share/flatpak/exports/share/applications"),
    "/var/lib/flatpak/exports/share/applications",
    "/var/lib/snapd/desktop/applications",
)

_FIELD_CODE_RE = re.compile(r"(?<!%)%[fFuUdDnNickvm]")
_DESKTOP_CACHE: Dict[str, object] = {"ts": 0.0, "apps": None}
_DESKTOP_CACHE_TTL_S = 60.0


def invalidate_desktop_entries_cache() -> None:
    _DESKTOP_CACHE["ts"] = 0.0
    _DESKTOP_CACHE["apps"] = None


def _clean_exec_command(raw_exec: str) -> str:
    """Strip XDG desktop entry field codes (%u, %U, %f, %F, etc.) cleanly."""
    cleaned = _FIELD_CODE_RE.sub("", raw_exec or "")
    cleaned = cleaned.replace("%%", "%").strip()
    return re.sub(r"\s+", " ", cleaned)


def scan_desktop_entries(
    dirs: Optional[Sequence[str]] = None,
    query: str = "",
    use_cache: bool = True,
) -> List[Dict]:
    """Scan XDG, Flatpak, and Snap .desktop files into structured app descriptors."""
    needle = (query or "").strip().lower()
    if dirs is None and use_cache:
        now = time.monotonic()
        cached_apps = _DESKTOP_CACHE.get("apps")
        if cached_apps is not None and (now - float(_DESKTOP_CACHE.get("ts") or 0.0)) < _DESKTOP_CACHE_TTL_S:
            if not needle:
                return list(cached_apps)  # type: ignore[arg-type]
            return [
                a for a in cached_apps  # type: ignore[union-attr]
                if needle in f"{a['id']} {a['name']} {a['command']} {a['comment']} {' '.join(a['categories'])}".lower()
            ]

    search_dirs = list(dirs) if dirs is not None else list(DEFAULT_DESKTOP_ENTRY_DIRS)
    seen_ids = set()
    apps: List[Dict] = []

    for directory in search_dirs:
        if not directory or not os.path.isdir(directory):
            continue
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue

        for fname in entries:
            if not fname.endswith(".desktop"):
                continue
            desktop_id = fname[:-8]
            if desktop_id in seen_ids:
                continue

            fpath = os.path.join(directory, fname)
            if not os.path.isfile(fpath):
                continue

            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(fpath, encoding="utf-8")
            except Exception:
                continue

            if not cp.has_section("Desktop Entry"):
                continue
            sec = cp["Desktop Entry"]
            if sec.get("Type", "").strip() != "Application":
                continue
            if sec.get("NoDisplay", "").strip().lower() == "true":
                continue
            if sec.get("Hidden", "").strip().lower() == "true":
                continue

            name = sec.get("Name", "").strip()
            raw_exec = sec.get("Exec", "").strip()
            if not name or not raw_exec:
                continue

            command = _clean_exec_command(raw_exec)
            if not command:
                continue

            try:
                argv = shlex.split(command)
            except ValueError:
                argv = command.split()

            if not argv:
                continue

            comment = sec.get("Comment", "").strip()
            categories = [c for c in sec.get("Categories", "").split(";") if c]
            icon = sec.get("Icon", "").strip()

            if needle:
                haystack = f"{desktop_id} {name} {command} {comment} {' '.join(categories)}".lower()
                if needle not in haystack:
                    continue

            seen_ids.add(desktop_id)
            apps.append({
                "id": desktop_id,
                "name": name,
                "exec": raw_exec,
                "command": command,
                "argv": argv,
                "categories": categories,
                "comment": comment,
                "icon": icon,
                "desktop_file": fpath,
            })

    apps.sort(key=lambda a: (a["name"].lower(), a["id"].lower()))
    if dirs is None and not needle and use_cache:
        _DESKTOP_CACHE["apps"] = list(apps)
        _DESKTOP_CACHE["ts"] = time.monotonic()
    return apps


class ListInstalledAppsTool(Tool):
    name = "list_installed_apps"
    domain = "desktop"
    description = "List installed desktop applications from .desktop, Flatpak, and Snap entries."
    parameters_schema = {
        "query": "(optional) Filter applications by name, ID, or category.",
        "limit": "(optional) Max apps to return. Default 50.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        query = str(args.get("query") or "")
        limit = max(1, min(int(args.get("limit", 50)), 250))
        apps = await asyncio.to_thread(scan_desktop_entries, None, query)
        trimmed = [
            {k: v for k, v in a.items() if k != "argv"}
            for a in apps[:limit]
        ]
        return ToolResult(
            success=True,
            data={"apps": trimmed, "total": len(apps)},
            message=f"Found {len(apps)} application(s).",
        )


class LaunchAppTool(Tool):
    name = "launch_app"
    domain = "desktop"
    description = "Launch an installed Linux desktop application by name, desktop ID, or command (e.g. Google Chrome, Firefox, VS Code, Calculator, Files, Settings, Spotify, Terminal)."
    parameters_schema = {
        "app": "Application name, .desktop ID, or executable (e.g. 'google-chrome', 'firefox', 'code', 'Files', 'Calculator').",
        "args": "(optional) Additional argument(s) or file/URL to pass to the application.",
        "enable_accessibility": "(optional boolean) Pass renderer accessibility flags (e.g. --force-renderer-accessibility) when supported.",
    }

    @staticmethod
    def _resolve_launch_argv(
        app_query: str,
        extra_args: Optional[str | list] = None,
        apps: Optional[List[Dict]] = None,
        enable_accessibility: bool = False,
    ) -> Tuple[Optional[List[str]], Optional[Dict]]:
        q = (app_query or "").strip()
        if not q:
            return None, None
        q_low = q.lower()
        q_no_ext = q_low[:-8] if q_low.endswith(".desktop") else q_low

        candidates = apps if apps is not None else scan_desktop_entries()
        matched: Optional[Dict] = None

        # 1. Exact desktop ID
        for a in candidates:
            if a["id"].lower() == q_no_ext:
                matched = a
                break
        # 2. Exact display name
        if matched is None:
            for a in candidates:
                if a["name"].lower() == q_low:
                    matched = a
                    break
        # 3. Exact binary basename
        if matched is None:
            for a in candidates:
                if a["argv"] and os.path.basename(a["argv"][0]).lower() == q_low:
                    matched = a
                    break
        # 4. Substring match on name or ID
        if matched is None:
            for a in candidates:
                if q_no_ext in a["name"].lower() or q_no_ext in a["id"].lower():
                    matched = a
                    break

        if matched is not None:
            argv = list(matched["argv"])
        else:
            exe = shutil.which(q)
            if not exe:
                return None, None
            argv = [exe]

        if extra_args:
            if isinstance(extra_args, (list, tuple)):
                argv.extend(str(x) for x in extra_args)
            else:
                argv.extend(shlex.split(str(extra_args)))

        if enable_accessibility:
            a11y_flags = get_launch_flags_for_app(
                desktop_id=matched["id"] if matched else "",
                app_name=matched["name"] if matched else app_query,
                executable=argv[0],
                enable_accessibility=True,
            )
            for flag in a11y_flags:
                if flag not in argv:
                    argv.append(flag)

        return argv, matched

    async def execute(self, args: Dict) -> ToolResult:
        app_query = str(args.get("app") or "").strip()
        if not app_query:
            return ToolResult(success=False, message="'app' name or command is required.")
        extra_args = args.get("args")
        raw_a11y = args.get("enable_accessibility", False)
        if isinstance(raw_a11y, str):
            enable_a11y = raw_a11y.strip().lower() in ("true", "1", "yes", "on")
        else:
            enable_a11y = bool(raw_a11y)

        argv, matched = await asyncio.to_thread(
            self._resolve_launch_argv, app_query, extra_args, None, enable_a11y
        )
        if not argv:
            return ToolResult(success=False, message=f"Application not found: {app_query}")

        run_handle = get_current_run()
        task_id = run_handle.task_id if run_handle else None
        display_name = matched["name"] if matched else os.path.basename(argv[0])
        await hub.emit_overlay_status("executing", f"Launching {display_name}…", task_id=task_id)

        try:
            proc = await asyncio.to_thread(
                subprocess.Popen,
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:
            return ToolResult(success=False, message=f"Failed to launch {display_name}: {exc}")

        get_element_cache().invalidate_all()
        return ToolResult(
            success=True,
            data={
                "app": display_name,
                "desktop_id": matched["id"] if matched else None,
                "pid": proc.pid,
                "argv": argv,
                "enable_accessibility": enable_a11y,
            },
            message=f"Launched {display_name} (PID {proc.pid}).",
        )


# ── Deterministic Media & Volume Controls ────────────────────────────────────

class MediaControlTool(Tool):
    name = "media_control"
    domain = "desktop"
    description = "Control MPRIS media playback (play, pause, play_pause, next, previous, stop, status) via playerctl."
    parameters_schema = {
        "action": "'play' | 'pause' | 'play_pause' | 'next' | 'previous' | 'stop' | 'status'",
        "player": "(optional) Specific MPRIS player name.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        action = str(args.get("action") or "status").lower()
        player = str(args.get("player") or "").strip()
        valid = {"play", "pause", "play_pause", "next", "previous", "stop", "status"}
        if action not in valid:
            return ToolResult(success=False, message=f"Unsupported media action: {action}")

        if not shutil.which("playerctl"):
            return ToolResult(success=False, message="playerctl is not installed.")

        ok, data, msg = await asyncio.to_thread(self._control, action, player)
        return ToolResult(success=ok, data=data, message=msg)

    @staticmethod
    def _control(action: str, player: str) -> Tuple[bool, dict, str]:
        base = ["playerctl"]
        if player:
            base.extend(["-p", player])

        if action == "status":
            r = subprocess.run(base + ["status"], capture_output=True, timeout=3)
            if r.returncode != 0:
                err = r.stderr.decode(errors="replace").strip() or "No active media player."
                return False, {}, err
            status = r.stdout.decode(errors="replace").strip()
            meta_r = subprocess.run(
                base + ["metadata", "--format", "{{artist}} - {{title}} ({{album}})"],
                capture_output=True, timeout=3,
            )
            meta = meta_r.stdout.decode(errors="replace").strip() if meta_r.returncode == 0 else ""
            return True, {"status": status, "metadata": meta}, f"Media status: {status}" + (f" · {meta}" if meta else "")

        cmd_map = {
            "play": "play",
            "pause": "pause",
            "play_pause": "play-pause",
            "next": "next",
            "previous": "previous",
            "stop": "stop",
        }
        r = subprocess.run(base + [cmd_map[action]], capture_output=True, timeout=3)
        if r.returncode != 0:
            err = r.stderr.decode(errors="replace").strip() or f"playerctl {action} failed"
            return False, {}, err
        return True, {"action": action}, f"Media {action} executed."


class VolumeControlTool(Tool):
    name = "volume_control"
    domain = "desktop"
    description = "Get or adjust system audio volume and mute state via wpctl or pactl."
    parameters_schema = {
        "action": "'get' | 'set' | 'up' | 'down' | 'mute' | 'unmute' | 'toggle_mute'",
        "level": "(optional) Volume percentage (0-150) for 'set', or step % (default 5) for 'up'/'down'.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        action = str(args.get("action") or "get").lower()
        if action not in ("get", "set", "up", "down", "mute", "unmute", "toggle_mute"):
            return ToolResult(success=False, message=f"Invalid volume action: {action}")
        level = args.get("level")
        ok, data, msg = await asyncio.to_thread(self._control, action, level)
        return ToolResult(success=ok, data=data, message=msg)

    @staticmethod
    def _parse_wpctl_volume(output: str) -> Optional[Dict]:
        # e.g. "Volume: 0.55" or "Volume: 0.55 [MUTED]"
        m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", output)
        if not m:
            return None
        vol_pct = int(round(float(m.group(1)) * 100))
        muted = "[MUTED]" in output.upper()
        return {"volume_percent": vol_pct, "muted": muted}

    @classmethod
    def _control(cls, action: str, level: Optional[int | float]) -> Tuple[bool, dict, str]:
        if shutil.which("wpctl"):
            sink = "@DEFAULT_AUDIO_SINK@"
            if action == "set":
                if level is None:
                    return False, {}, "'level' (0-150) is required for 'set'."
                pct = max(0, min(int(level), 150))
                subprocess.run(["wpctl", "set-volume", sink, f"{pct}%"], capture_output=True, timeout=3)
            elif action == "up":
                step = max(1, min(int(level if level is not None else 5), 50))
                subprocess.run(["wpctl", "set-volume", "-l", "1.5", sink, f"{step}%+"], capture_output=True, timeout=3)
            elif action == "down":
                step = max(1, min(int(level if level is not None else 5), 50))
                subprocess.run(["wpctl", "set-volume", sink, f"{step}%-"], capture_output=True, timeout=3)
            elif action == "mute":
                subprocess.run(["wpctl", "set-mute", sink, "1"], capture_output=True, timeout=3)
            elif action == "unmute":
                subprocess.run(["wpctl", "set-mute", sink, "0"], capture_output=True, timeout=3)
            elif action == "toggle_mute":
                subprocess.run(["wpctl", "set-mute", sink, "toggle"], capture_output=True, timeout=3)

            r = subprocess.run(["wpctl", "get-volume", sink], capture_output=True, timeout=3)
            if r.returncode == 0:
                parsed = cls._parse_wpctl_volume(r.stdout.decode(errors="replace"))
                if parsed:
                    state_txt = f"{parsed['volume_percent']}%" + (" (muted)" if parsed["muted"] else "")
                    return True, parsed, f"Volume: {state_txt}"

        if shutil.which("pactl"):
            sink = "@DEFAULT_SINK@"
            if action == "set":
                if level is None:
                    return False, {}, "'level' (0-150) is required for 'set'."
                pct = max(0, min(int(level), 150))
                subprocess.run(["pactl", "set-sink-volume", sink, f"{pct}%"], capture_output=True, timeout=3)
            elif action == "up":
                step = max(1, min(int(level if level is not None else 5), 50))
                subprocess.run(["pactl", "set-sink-volume", sink, f"+{step}%"], capture_output=True, timeout=3)
            elif action == "down":
                step = max(1, min(int(level if level is not None else 5), 50))
                subprocess.run(["pactl", "set-sink-volume", sink, f"-{step}%"], capture_output=True, timeout=3)
            elif action == "mute":
                subprocess.run(["pactl", "set-sink-mute", sink, "1"], capture_output=True, timeout=3)
            elif action == "unmute":
                subprocess.run(["pactl", "set-sink-mute", sink, "0"], capture_output=True, timeout=3)
            elif action == "toggle_mute":
                subprocess.run(["pactl", "set-sink-mute", sink, "toggle"], capture_output=True, timeout=3)

            rv = subprocess.run(["pactl", "get-sink-volume", sink], capture_output=True, timeout=3)
            rm = subprocess.run(["pactl", "get-sink-mute", sink], capture_output=True, timeout=3)
            if rv.returncode == 0:
                m = re.search(r"(\d+)%", rv.stdout.decode(errors="replace"))
                vol_pct = int(m.group(1)) if m else 0
                muted = "yes" in rm.stdout.decode(errors="replace").lower() if rm.returncode == 0 else False
                state_txt = f"{vol_pct}%" + (" (muted)" if muted else "")
                return True, {"volume_percent": vol_pct, "muted": muted}, f"Volume: {state_txt}"

        return False, {}, "Neither wpctl nor pactl is available."


# ── Registry ─────────────────────────────────────────────────────────────────

ALL_DESKTOP_TOOLS = [
    ClipboardReadTool(),
    ClipboardWriteTool(),
    ClipboardHistoryTool(),
    ScreenshotTool(),
    DesktopNotificationTool(),
    ListWindowsTool(),
    FocusWindowTool(),
    WindowActionTool(),
    GetActiveWindowTool(),
    DisplayInfoTool(),
    MouseMoveTool(),
    MouseClickTool(),
    TypeTextTool(),
    PressHotkeyTool(),
    ScrollTool(),
    ListInstalledAppsTool(),
    LaunchAppTool(),
    MediaControlTool(),
    VolumeControlTool(),
]
