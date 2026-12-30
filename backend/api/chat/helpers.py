"""
Shared helper functions for chat, GUI state capture/resolution, DB persistence,
and cancellation/takeover notifications.
"""
import asyncio
import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

from agent.run_controller import run_controller
from api.chat.schemas import _GUI_CONTROL_TOOLS
from api.deps import deps
from api.event_hub import hub
from database.models import get_db
from tools.base import RISK_DESTRUCTIVE, RISK_READ_ONLY, RISK_SYSTEM_MUTATION, registry as _base_registry
from voice.neural_tts import normalize_for_speech


# Benign basic desktop control tools that are safe to auto-run in `allow_safe` mode
# after passing PolicyEngine checks (e.g., terminal/system apps still require approval).
_SAFE_DESKTOP_ACTION_TOOLS = {
    "launch_app",
    "media_control",
    "volume_control",
    "focus_window",
    "focus_ui_element",
}

_UNSAFE_OPEN_EXTS = (
    ".desktop", ".sh", ".bash", ".zsh", ".py", ".pl", ".rb", ".php",
    ".js", ".mjs", ".cjs", ".exe", ".appimage", ".run", ".bin", ".elf",
    ".bat", ".cmd", ".ps1", ".vbs", ".jar", ".msi", ".deb", ".rpm",
    ".so", ".dll",
)

_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")

# Executables, shells, interpreters, terminal emulators, privilege/system/network CLIs
# that must never be auto-launched without explicit user approval.
_UNSAFE_LAUNCH_NAMES = {
    # Shells & command wrappers
    "sh", "bash", "zsh", "dash", "fish", "csh", "tcsh", "ksh",
    "env", "exec", "nohup", "xargs", "eval", "pwsh", "powershell", "cmd",
    # Interpreters & runtimes
    "python", "python3", "perl", "ruby", "node", "nodejs", "php", "lua",
    # Terminals
    "gnome-terminal", "terminal", "xterm", "konsole", "kitty", "alacritty",
    "wezterm", "tilix", "terminator", "xfce4-terminal", "mate-terminal",
    "lxterminal", "urxvt", "rxvt", "foot", "ghostty", "sakura", "guake",
    "yakuake", "tilda", "st", "hyper", "tabby", "cool-retro-term", "rio", "contour",
    # Privilege escalation / destructive / system administration
    "sudo", "su", "pkexec", "doas", "rm", "rmdir", "mv", "dd", "mkfs",
    "fdisk", "parted", "gparted", "gnome-disks", "disks", "timeshift",
    "synaptic", "dconf-editor", "chmod", "chown", "systemctl", "service",
    "kill", "pkill", "killall", "reboot", "shutdown", "poweroff", "gufw",
    "firewall-config", "passwd", "visudo", "mount", "umount",
    # Network / arbitrary opener / container / package managers
    "curl", "wget", "nc", "netcat", "socat", "ssh", "scp", "sftp", "rsync",
    "xdg-open", "gio", "dbus-send", "docker", "podman", "apt", "apt-get",
    "dnf", "yum", "pacman", "pip", "pip3", "npm", "npx", "snap", "flatpak",
    # CLI editors, multiplexers, debuggers, and shell utilities
    "vi", "vim", "nvim", "nano", "emacs", "git", "tmux", "screen",
    "strace", "gdb", "lsof", "crontab", "at", "chroot", "nmap", "tcpdump",
    "iptables", "ufw", "ls", "cat", "cp", "find", "awk", "sed", "grep",
    "tee", "make", "gcc", "clang", "tar", "unzip", "zip", "ssh-keygen",
    "useradd", "usermod", "userdel", "groupadd", "chgrp", "insmod",
    "modprobe", "rmmod", "sysctl", "ip", "tclsh", "wish",
}

_VERSIONED_INTERP_RE = re.compile(
    r"^(?:python|ruby|perl|php|node|nodejs|bash|sh|zsh|dash|fish|csh|tcsh|ksh|lua|tclsh|wish|pwsh)\d*(?:\.\d+)*$",
    re.IGNORECASE,
)


def _is_unsafe_launch_target(token: str, policy_engine=None) -> bool:
    t = (token or "").strip().lower()
    if not t:
        return True
    base = os.path.basename(t)
    if base.endswith(".desktop"):
        base = base[:-8]
    if base in _UNSAFE_LAUNCH_NAMES or _VERSIONED_INTERP_RE.match(base) or base.endswith(_UNSAFE_OPEN_EXTS):
        return True
    destructive_apps = getattr(policy_engine, "_GUI_DESTRUCTIVE_APPS", ()) or ()
    return any(d in t for d in destructive_apps)


def _is_safe_launch_app(targs: dict, policy_engine) -> bool:
    """Strictly verify launch_app requests before auto-approving in `allow_safe` mode."""
    if policy_engine is None or not hasattr(policy_engine, "validate_gui_action"):
        return False
    raw_app = str(targs.get("app") or "").strip()
    if not raw_app:
        return False
    # Never auto-launch explicit file paths or arbitrary extra CLI args
    if "/" in raw_app or "\\" in raw_app:
        return False
    if targs.get("args"):
        return False
    if _is_unsafe_launch_target(raw_app, policy_engine):
        return False

    gui_pol = policy_engine.validate_gui_action("launch_app", targs)
    if not gui_pol.get("allowed", False) or gui_pol.get("requires_approval", False):
        return False

    # Inspect resolved .desktop entry (when installed) so aliases like
    # "org.gnome.DiskUtility" or custom .sh launchers are still gated.
    try:
        from tools.desktop_tools import LaunchAppTool
        argv, matched = LaunchAppTool._resolve_launch_argv(raw_app)
        if argv:
            resolved_bin = os.path.basename(argv[0]).lower()
            # Allow flatpak/snap wrappers only when resolved from a matched .desktop entry
            if matched is not None:
                if _is_unsafe_launch_target(matched.get("name", ""), policy_engine):
                    return False
                if _is_unsafe_launch_target(matched.get("id", ""), policy_engine):
                    return False
                if resolved_bin not in ("flatpak", "snap") and _is_unsafe_launch_target(argv[0], policy_engine):
                    return False
            elif _is_unsafe_launch_target(argv[0], policy_engine):
                return False
    except Exception:
        return False

    return True


def is_step_auto_safe(tool_name: str, args: Optional[dict], policy_engine=None) -> bool:
    """Return True if a single step is genuinely safe to auto-run in `allow_safe` mode.

    Fail-closed: missing policy_engine, destructive, system_mutation, network_egress,
    file writes/moves, ungrounded clicks, text entry, shells/interpreters/CLI/dangerous
    apps, extra launch args, unsafe open targets, and denied paths all return False.
    """
    tname = (tool_name or "").strip()
    if not tname or policy_engine is None:
        return False
    targs = args if isinstance(args, dict) else {}
    tier = _base_registry.get_risk_tier(tname)

    if tier == RISK_DESTRUCTIVE:
        return False

    # Reversible window-state actions (minimize/maximize/restore) are safe after PolicyEngine validation;
    # closing windows (`action="close"`) and all other system_mutation tools remain gated.
    if tname == "window_action":
        act = str(targs.get("action") or "").strip().lower()
        if act not in ("minimize", "maximize", "restore"):
            return False
        if not hasattr(policy_engine, "validate_gui_action"):
            return False
        gui_pol = policy_engine.validate_gui_action(tname, targs)
        return bool(gui_pol.get("allowed", False) and not gui_pol.get("requires_approval", False))

    if tier == RISK_SYSTEM_MUTATION:
        return False

    # Check path policy when applicable
    from agent.executor import Executor
    paths = Executor._extract_paths_from_args(tname, targs)
    if paths:
        pol = policy_engine.validate_action(tname, paths)
        if not pol.get("allowed", False) or pol.get("requires_approval", False):
            return False

    # Extra guard for open_file: never auto-open URL schemes or executable/script/desktop files
    # (including symlinks resolving to unsafe targets).
    if tname == "open_file":
        raw_path = str(targs.get("path") or "").strip()
        if not raw_path or "://" in raw_path or _URL_SCHEME_RE.match(raw_path):
            return False
        expanded = os.path.expanduser(raw_path)
        resolved = os.path.realpath(expanded)
        if expanded.lower().endswith(_UNSAFE_OPEN_EXTS) or resolved.lower().endswith(_UNSAFE_OPEN_EXTS):
            return False
        return True

    if tier == RISK_READ_ONLY:
        return True

    if tname == "launch_app":
        return _is_safe_launch_app(targs, policy_engine)

    if tname in _SAFE_DESKTOP_ACTION_TOOLS:
        if not hasattr(policy_engine, "validate_gui_action"):
            return False
        gui_pol = policy_engine.validate_gui_action(tname, targs)
        if not gui_pol.get("allowed", False) or gui_pol.get("requires_approval", False):
            return False
        return True

    return False


# Privilege-escalation & destructive patterns that must ALWAYS require approval.
_ROOT_OR_DESTRUCTIVE_CMD_RE = re.compile(
    r"(?:^|[;&|]\s*|\$\(\s*|`\s*)(?:sudo|su|pkexec|doas|run0|passwd|visudo|chown\s+root|chmod\s+[ugo+]*s)\b"
    r"|\b(?:mkfs|wipefs|fdisk|parted|shred|shutdown|reboot|poweroff|halt|init\s+[06])\b"
    r"|\bsystemctl\s+(?:poweroff|reboot|halt|kexec)\b"
    r"|\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|-[a-zA-Z]*r\b[^;&|]*-[a-zA-Z]*f)\b[^;&|]*\s+(?:/\s*$|/\*|~/?\s*$|~/?\*|\$HOME\b)"
    r"|\bdd\b[^;&|]*\bof=/dev/"
    r"|\b/dev/(?:sd[a-z]|nvme\d|vd[a-z]|hd[a-z]|disk/)"
    r"|:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;:"
    r"|\b(?:curl|wget)\b[^;&|]*\|\s*(?:sh|bash|zsh)\b"
    r"|>\s*/(?:etc|boot|usr|sys|proc)/"
    r"|~?/\.(?:ssh|gnupg|aws)(?:/|\b)"
    r"|/etc/(?:shadow|sudoers)\b",
    re.IGNORECASE,
)


def is_safe_non_root_command(command: str) -> bool:
    """
    Return True when a shell command is a non-root command without destructive
    system-wipe, privilege-escalation, pipe-to-shell, or sensitive-credential access.
    """
    cmd = (command or "").strip()
    if not cmd or len(cmd) > 1000:
        return False
    if "\x00" in cmd:
        return False
    return not bool(_ROOT_OR_DESTRUCTIVE_CMD_RE.search(cmd))


async def _try_match_onscreen_followup(user_message: str, reg) -> Optional[Dict[str, Any]]:
    """
    Screen-aware follow-up resolver: if the user says e.g. 'open Guest Profile',
    'click Continue', or 'select Work', check the active window's AT-SPI tree
    quickly (<=0.6s timeout) and return a direct `click_ui_element` fast-path
    action when a visible match exists on screen.
    """
    from agent.fast_path import extract_onscreen_click_target, pick_best_onscreen_match

    target = extract_onscreen_click_target(user_message)
    if not target:
        return None
    if reg.get("click_ui_element") is None:
        return None

    try:
        from desktop.atspi_bridge import get_atspi_bridge
        from tools.gui_tools import _active_window_hints, _window_origin_from_hints

        hints = await asyncio.wait_for(
            asyncio.to_thread(_active_window_hints, ""),
            timeout=0.35,
        )
        win_origin = _window_origin_from_hints(hints)
        bridge = get_atspi_bridge()
        find_kw: Dict[str, Any] = {
            "query": target,
            "window_title": hints.get("title") or "",
            "pid": hints.get("pid"),
            "wm_class": hints.get("wm_class") or "",
            "limit": 12,
        }
        if win_origin is not None:
            find_kw["window_origin"] = win_origin
        res = await asyncio.wait_for(bridge.find_ui_elements(**find_kw), timeout=0.6)
    except Exception:
        return None

    if not isinstance(res, dict) or not res.get("ok"):
        return None
    elements = res.get("elements") or res.get("matches") or []
    match = pick_best_onscreen_match(target, elements)
    if not match:
        return None

    label = str(match.get("name") or match.get("text") or match.get("label") or target).strip()
    win_title = str(hints.get("title") or "").strip()
    args: Dict[str, Any] = {
        "node_id": str(match["node_id"]),
        "name": label,
        "gui_mode": "drive",
    }
    if win_title:
        args["window_title"] = win_title
    role = str(match.get("role") or "").strip()
    if role:
        args["role"] = role

    return {
        "tool": "click_ui_element",
        "args": args,
        "goal": f"Click '{label}' on screen",
        "description": f"Click on-screen control '{label}'" + (f" in {win_title}" if win_title else ""),
        "spoken_ack": f"Opening {label}.",
        "onscreen_followup": True,
        "matched_node": match,
    }


def is_plan_auto_safe(plan: dict, policy_engine=None) -> bool:
    """Return True if every step in a non-empty plan is safe to auto-run in `allow_safe` mode."""
    if not isinstance(plan, dict):
        return False
    if plan.get("has_destructive_steps"):
        return False
    max_tier = plan.get("max_risk_tier")
    # Allow safe window_action (minimize/maximize/restore) even though tool-level tier is system_mutation
    if max_tier == RISK_DESTRUCTIVE:
        return False
    steps = plan.get("steps") or []
    if not steps:
        return False
    if max_tier == RISK_SYSTEM_MUTATION and not all(
        isinstance(s, dict)
        and s.get("tool") == "window_action"
        and str((s.get("args") or {}).get("action") or "").strip().lower() in ("minimize", "maximize", "restore")
        for s in steps
    ):
        return False
    for step in steps:
        if not isinstance(step, dict):
            return False
        if step.get("is_destructive") and not (
            step.get("tool") == "window_action"
            and str((step.get("args") or {}).get("action") or "").strip().lower() in ("minimize", "maximize", "restore")
        ):
            return False
        st_tier = step.get("risk_tier")
        if st_tier == RISK_DESTRUCTIVE:
            return False
        if st_tier == RISK_SYSTEM_MUTATION and not (
            step.get("tool") == "window_action"
            and str((step.get("args") or {}).get("action") or "").strip().lower() in ("minimize", "maximize", "restore")
        ):
            return False
        if not is_step_auto_safe(step.get("tool", ""), step.get("args") or {}, policy_engine):
            return False
    return True


def _facade(name: str, default: Any) -> Any:
    """Resolve an attribute via the api.chat_routes facade if loaded, so test patches on chat_routes take effect."""
    mod = sys.modules.get("api.chat_routes")
    return getattr(mod, name, default) if mod is not None else default


def _build_permission_spoken_prompt(plan: dict) -> str:
    """Build a concise spoken prompt describing the pending permission request."""
    summary = normalize_for_speech(plan.get("summary") or plan.get("goal") or "Execute planned actions", max_chars=180)
    tier = plan.get("max_risk_tier", "read_only")
    has_destructive = bool(plan.get("has_destructive_steps"))
    if has_destructive or tier == RISK_DESTRUCTIVE:
        return f"Warning, destructive action requires your permission: {summary}. Say confirm delete to proceed, or cancel."
    if tier == RISK_SYSTEM_MUTATION:
        return f"System action requires permission: {summary}. Say confirm execution to proceed, or cancel."
    return f"Permission needed: {summary}. Say approve or cancel."


def _plan_uses_gui(plan: dict) -> bool:
    """Return True if the plan targets GUI mode or includes any GUI control tool."""
    if (plan.get("mode") or "").lower() == "gui":
        return True
    for s in (plan.get("steps") or []):
        if (s.get("tool") or "") in _GUI_CONTROL_TOOLS:
            return True
    return False


async def _capture_gui_desktop_state() -> dict:
    """Capture compact active-window + pruned AT-SPI2 UI state + app profile (best-effort)."""
    from desktop.app_profiles import get_compact_profile_hint
    from tools.base import registry as _reg

    _deps = _facade("deps", deps)
    state: dict = {}
    ui_tool = _reg.get("get_ui_tree")
    if ui_tool:
        try:
            res = await asyncio.wait_for(ui_tool.execute({"max_nodes": 45}), timeout=3.0)
            if res.success and isinstance(res.data, dict):
                nodes = res.data.get("nodes") or []
                win_meta = res.data.get("window")
                state = {
                    "window": win_meta,
                    "app_profile": get_compact_profile_hint(win_meta),
                    "is_stub": res.data.get("is_stub", False),
                    "stub_reason": res.data.get("stub_reason"),
                    "guidance": res.data.get("guidance"),
                    "vision_available": bool(
                        getattr(_deps.llm_client, "vision_model", None)
                        or getattr(_deps.llm_client, "supports_vision", False)
                    ),
                    "nodes": nodes[:40],
                }
                return state
        except Exception:
            pass

    win_tool = _reg.get("get_active_window")
    if win_tool:
        try:
            res = await asyncio.wait_for(win_tool.execute({}), timeout=2.0)
            if res.success and isinstance(res.data, dict):
                state["window"] = res.data
                state["app_profile"] = get_compact_profile_hint(res.data)
        except Exception:
            pass
    return state


def _match_vision_obs_at_point(px: int, py: int, obs_list: Optional[list]) -> Optional[dict]:
    """Find the most recent vision_locate observation whose bounds contain (px, py)."""
    if not obs_list:
        return None
    for obs in reversed(obs_list):
        if not isinstance(obs, dict) or obs.get("tool") != "vision_locate" or not obs.get("success"):
            continue
        data = obs.get("data")
        if not isinstance(data, dict) or not data.get("ok"):
            continue
        b = data.get("bounds")
        if not isinstance(b, dict):
            continue
        try:
            bx, by, bw, bh = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
        except (TypeError, ValueError):
            continue
        if bw > 0 and bh > 0 and (bx - 6) <= px <= (bx + bw + 6) and (by - 6) <= py <= (by + bh + 6):
            return {
                "node_id": "vision",
                "role": "visual element",
                "name": str(data.get("label") or data.get("target") or ""),
                "text": str(data.get("target") or ""),
                "bounds": {"x": bx, "y": by, "w": bw, "h": bh},
                "vision_used": True,
            }
    return None


def _resolve_target_node_from_state(
    tname: str,
    targs: dict,
    desktop_state: dict,
    obs_list: Optional[list] = None,
) -> Optional[dict]:
    """Match the target AT-SPI node (or recent vision_locate target) for guardrail & highlight checks."""
    nodes = desktop_state.get("nodes") or []
    if not isinstance(nodes, list):
        nodes = []
    nid = str(targs.get("node_id") or "").strip()
    name = str(targs.get("name") or targs.get("target") or "").strip().lower()
    if nid:
        for n in nodes:
            if isinstance(n, dict) and n.get("node_id") == nid:
                if not name or name in str(n.get("name") or "").lower() or name in str(n.get("text") or "").lower():
                    return n
    if name:
        for n in nodes:
            if not isinstance(n, dict):
                continue
            nn = str(n.get("name") or "").strip().lower()
            nt = str(n.get("text") or "").strip().lower()
            if nn == name or name in nn or (nt and name in nt):
                return n
        # Fallback: match recent vision_locate observation for highlight bounds on stub windows
        for obs in reversed(obs_list or []):
            if not isinstance(obs, dict) or obs.get("tool") != "vision_locate" or not obs.get("success"):
                continue
            data = obs.get("data")
            if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("bounds"), dict):
                continue
            vl = str(data.get("label") or "").strip().lower()
            vt = str(data.get("target") or "").strip().lower()
            if name in vl or name in vt or (vl and vl in name) or (vt and vt in name):
                return {
                    "node_id": "vision",
                    "role": "visual element",
                    "name": str(data.get("label") or data.get("target") or ""),
                    "text": str(data.get("target") or ""),
                    "bounds": data["bounds"],
                    "vision_used": True,
                }
    if tname == "type_text":
        for n in nodes:
            if isinstance(n, dict) and "focused" in (n.get("states") or []):
                return n
        # On stub windows without AT-SPI focused nodes, infer target from the most recent focus/click step
        for obs in reversed(obs_list or []):
            if not isinstance(obs, dict) or not obs.get("success"):
                continue
            otool = obs.get("tool")
            if otool in ("get_ui_tree", "find_ui_elements", "mouse_move", "scroll"):
                continue
            if otool == "mouse_click":
                oargs = obs.get("args") or {}
                if oargs.get("x") is not None and oargs.get("y") is not None:
                    try:
                        return _match_vision_obs_at_point(int(float(oargs["x"])), int(float(oargs["y"])), obs_list)
                    except (TypeError, ValueError):
                        return None
                return None
            if otool in ("click_ui_element", "set_ui_text", "focus_ui_element"):
                odata = obs.get("data") or {}
                if isinstance(odata, dict) and isinstance(odata.get("element"), dict):
                    return odata["element"]
                oargs = obs.get("args") or {}
                return {
                    "role": str(oargs.get("role") or ""),
                    "name": str(oargs.get("name") or ""),
                }
            if otool == "vision_locate":
                odata = obs.get("data") or {}
                if isinstance(odata, dict) and odata.get("ok"):
                    return {
                        "node_id": "vision",
                        "role": "visual element",
                        "name": str(odata.get("label") or odata.get("target") or ""),
                        "text": str(odata.get("target") or ""),
                        "bounds": odata.get("bounds"),
                        "vision_used": True,
                    }
            break
    if tname == "mouse_click" and targs.get("x") is not None and targs.get("y") is not None:
        try:
            px, py = int(float(targs["x"])), int(float(targs["y"]))
            best = None
            best_area = 10**12
            for n in nodes:
                if not isinstance(n, dict) or not isinstance(n.get("bounds"), dict):
                    continue
                b = n["bounds"]
                bx, by, bw, bh = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
                if bw > 0 and bh > 0 and bx <= px <= bx + bw and by <= py <= by + bh:
                    area = bw * bh
                    if area < best_area:
                        best_area = area
                        best = n
            if best is not None:
                return best
            vis_match = _match_vision_obs_at_point(px, py, obs_list)
            if vis_match is not None:
                return vis_match
        except (TypeError, ValueError):
            pass
    return None


def _compact_gui_observation(step_idx: int, tool_name: str, args: dict, success: bool, message: str, data) -> dict:
    """Compact a GUI tool execution result for planner observation history."""
    compact_data = data
    if isinstance(data, dict) and "nodes" in data and isinstance(data["nodes"], list):
        compact_data = {
            "count": data.get("count", len(data["nodes"])),
            "is_stub": data.get("is_stub"),
            "stub_reason": data.get("stub_reason"),
            "window": data.get("window"),
            "nodes": data["nodes"][:20],
        }
    return {
        "step": step_idx,
        "tool": tool_name,
        "args": args,
        "success": success,
        "message": message,
        "data": compact_data,
    }


async def _upsert_gui_task(
    task_id: str,
    user_input: str,
    goal: str,
    status: str,
    conversation_id: Optional[str],
    plan: Optional[dict] = None,
    result_obj: Optional[dict] = None,
) -> None:
    """Insert or update a GUI task row in SQLite."""
    now = datetime.now().isoformat()
    plan_json = json.dumps(plan) if plan is not None else None
    result_json = json.dumps(result_obj) if result_obj is not None else None
    db = await _facade("get_db", get_db)()
    try:
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, result_json, conversation_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   status = excluded.status,
                   plan_json = COALESCE(excluded.plan_json, tasks.plan_json),
                   result_json = COALESCE(excluded.result_json, tasks.result_json),
                   updated_at = excluded.updated_at""",
            (task_id, user_input, goal, status, plan_json, result_json, conversation_id, now, now),
        )
        await db.commit()
    finally:
        await db.close()


async def _load_conversation_history(conversation_id: Optional[str], limit: int = 8) -> List[dict]:
    """Load the most recent conversation turns in chronological order."""
    if not conversation_id:
        return []
    db = await _facade("get_db", get_db)()
    try:
        cursor = await db.execute(
            """SELECT role, content FROM conversation_turns
               WHERE conversation_id = ?
               ORDER BY id DESC LIMIT ?""",
            (conversation_id, limit),
        )
        rows = await cursor.fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    finally:
        await db.close()


async def _record_conversation_turn(
    conversation_id: str, role: str, content: str, task_id: Optional[str] = None
):
    """Persist a single conversation turn and update the conversation timestamp."""
    now = datetime.now().isoformat()
    db = await _facade("get_db", get_db)()
    try:
        await db.execute(
            """INSERT INTO conversations (id, title, created_at, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET updated_at = excluded.updated_at""",
            (conversation_id, content[:80], now, now),
        )
        await db.execute(
            """INSERT INTO conversation_turns (conversation_id, task_id, role, content, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (conversation_id, task_id, role, content, now),
        )
        await db.commit()
    finally:
        await db.close()


async def _load_user_context() -> dict:
    """Load user preference memories into a planner context dict (best-effort)."""
    context: dict = {}
    try:
        memories = await _facade("deps", deps).memory_store.get_all()
        if memories:
            context["user_preferences"] = memories
    except Exception:
        pass
    return context


async def _save_planned_task(
    task_id: str,
    user_message: str,
    plan: dict,
    conversation_id: str,
) -> None:
    """Persist an awaiting_approval plan and record its user/assistant conversation turns."""
    now = datetime.now().isoformat()
    db = await _facade("get_db", get_db)()
    try:
        await db.execute(
            """INSERT INTO tasks (id, user_input, goal, status, plan_json, conversation_id, created_at, updated_at)
               VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?, ?)""",
            (
                task_id,
                user_message,
                plan.get("goal", ""),
                json.dumps(plan),
                conversation_id,
                now,
                now,
            ),
        )
        await db.commit()
    finally:
        await db.close()

    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    await record_turn(conversation_id, "user", user_message, task_id=task_id)
    await record_turn(
        conversation_id,
        "assistant",
        f"Planned goal: {plan.get('goal', '')}. Summary: {plan.get('summary', '')}",
        task_id=task_id,
    )


async def _try_execute_fast_path(
    *,
    task_id: str,
    user_message: str,
    conversation_id: str,
    perm_mode: str,
    req_mode: str,
    origin_client: str,
    chat_handle=None,
    emit_ws: bool = True,
) -> Optional[dict]:
    """
    Attempt deterministic sub-second execution for unambiguous single-step OS commands.
    Strictly preserves PolicyEngine and `is_step_auto_safe()` approval gates.
    Returns None if not matched (caller proceeds to normal LLM/GUI flow).
    """
    import time as _time
    from agent.fast_path import match_fast_path
    from tools.base import registry as _reg

    _hub = _facade("hub", hub)
    _deps = _facade("deps", deps)
    _rc = _facade("run_controller", run_controller)
    record_turn = _facade("_record_conversation_turn", _record_conversation_turn)
    build_prompt = _facade("_build_permission_spoken_prompt", _build_permission_spoken_prompt)

    # Preserve compatibility when tests monkeypatch planner methods on the instance
    planner = getattr(_deps, "planner", None)
    if planner is None:
        return None
    if req_mode == "gui" and "gui_step" in getattr(planner, "__dict__", {}):
        return None
    if req_mode in ("plan", "auto") and "create_plan" in getattr(planner, "__dict__", {}):
        return None

    t0 = _time.perf_counter()
    fp = match_fast_path(user_message)
    # Screen-aware follow-up check: if no built-in fast-path app/system command
    # matched (e.g. "open Guest Profile" on Chrome's profile picker), check the
    # active window's AT-SPI tree before falling back to the 10-15s LLM planner.
    if not fp:
        fp = await _try_match_onscreen_followup(user_message, _reg)
    if not fp:
        return None

    tname = fp["tool"]
    targs = fp["args"]
    tool_obj = _reg.get(tname)
    if tool_obj is None:
        return None

    # Validate path policy if applicable (fail-closed)
    from agent.executor import Executor
    paths = Executor._extract_paths_from_args(tname, targs)
    if paths and _deps.policy_engine is not None:
        pol = _deps.policy_engine.validate_action(tname, paths)
        if not pol.get("allowed", False):
            return None

    plan = planner._validate_plan({
        "goal": fp["goal"],
        "summary": fp["description"],
        "steps": [{
            "step_index": 0,
            "tool": tname,
            "description": fp["description"],
            "args": targs,
        }],
    })
    plan["fast_path"] = True
    if fp.get("onscreen_followup"):
        plan["onscreen_followup"] = True
    if req_mode == "gui":
        plan["mode"] = "gui"

    onscreen_safe = False
    if fp.get("onscreen_followup") and _deps.policy_engine is not None and hasattr(_deps.policy_engine, "validate_gui_action"):
        gpol = _deps.policy_engine.validate_gui_action(tname, targs, target_node=fp.get("matched_node"))
        onscreen_safe = bool(gpol.get("allowed", False) and not gpol.get("requires_approval", False))

    non_root_cmd_safe = (
        tname == "terminal_session"
        and _deps.policy_engine is not None
        and is_safe_non_root_command(str(targs.get("command") or ""))
    )

    auto_ok = (
        perm_mode == "allow_session"
        or (perm_mode == "allow_non_root" and (onscreen_safe or non_root_cmd_safe or is_step_auto_safe(tname, targs, _deps.policy_engine)))
        or (perm_mode == "allow_safe" and (onscreen_safe or is_step_auto_safe(tname, targs, _deps.policy_engine)))
    )

    if not auto_ok:
        # Clean 1-step approval gate in <10ms (no LLM hallucination, no bypass)
        await _save_planned_task(task_id, user_message, plan, conversation_id)
        spoken_prompt = build_prompt(plan)
        elapsed_ms = round((_time.perf_counter() - t0) * 1000.0, 1)
        if emit_ws:
            await _hub.broadcast({
                "type": "plan",
                "task_id": task_id,
                "conversation_id": conversation_id,
                "plan": plan,
                "auto_approved": False,
                "spoken_prompt": spoken_prompt,
                "origin": origin_client,
                "fast_path": True,
                "elapsed_ms": elapsed_ms,
            })
            await _hub.emit_permission_required(task_id, conversation_id, plan, spoken_prompt)
        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "mode": "gui" if req_mode == "gui" else "plan",
            "status": "awaiting_approval",
            "auto_approved": False,
            "plan": plan,
            "spoken_prompt": spoken_prompt,
            "fast_path": True,
            "elapsed_ms": elapsed_ms,
        }

    # Execute immediately in-process (<50ms typical)
    await record_turn(conversation_id, "user", user_message, task_id=task_id)
    if chat_handle is not None:
        with _rc.bind_run(chat_handle):
            res = await asyncio.wait_for(tool_obj.execute(targs), timeout=15.0)
    else:
        res = await asyncio.wait_for(tool_obj.execute(targs), timeout=15.0)

    elapsed_ms = round((_time.perf_counter() - t0) * 1000.0, 1)

    if res.success:
        if tname == "system_metrics" and isinstance(res.data, dict):
            cpu = res.data.get("cpu_percent")
            if cpu is None:
                cpu = (res.data.get("cpu") or {}).get("percent")
            ram = res.data.get("memory_percent")
            if ram is None:
                ram = (res.data.get("memory") or {}).get("percent")
            disk = res.data.get("disk_percent")
            if disk is None:
                disk = (res.data.get("disk") or {}).get("percent")
            if disk is None and isinstance(res.data.get("disks"), list) and res.data["disks"]:
                root_disk = next(
                    (d for d in res.data["disks"] if isinstance(d, dict) and d.get("mountpoint") == "/"),
                    res.data["disks"][0],
                )
                if isinstance(root_disk, dict):
                    disk = root_disk.get("percent")
            parts = []
            if cpu is not None:
                parts.append(f"CPU {cpu}%")
            if ram is not None:
                parts.append(f"RAM {ram}%")
            if disk is not None:
                parts.append(f"disk {disk}%")
            reply = ("System status: " + ", ".join(parts) + ".") if parts else (res.message or "Metrics ready.")
            spoken = reply
        elif tname == "clipboard_read" and isinstance(res.data, dict):
            clip = str(res.data.get("content") or "").strip()
            reply = f"Clipboard: {clip}" if clip else "Clipboard is empty."
            spoken = normalize_for_speech(reply, max_chars=180)
        elif tname == "list_windows" and isinstance(res.data, dict):
            wins = res.data.get("windows") or []
            titles = [str(w.get("title") or w.get("wm_class") or "").strip() for w in wins if isinstance(w, dict)]
            titles = [t for t in titles if t][:6]
            reply = f"{len(wins)} open window(s)" + (": " + ", ".join(titles) if titles else ".")
            spoken = normalize_for_speech(reply, max_chars=180)
        elif tname == "list_installed_apps" and isinstance(res.data, dict):
            total = res.data.get("total", len(res.data.get("apps") or []))
            reply = f"Found {total} installed applications."
            spoken = reply
        else:
            ack = (fp.get("spoken_ack") or "").strip()
            reply = ack if ack else (res.message or f"Done: {fp['goal']}.")
            spoken = ack if ack else normalize_for_speech(reply, max_chars=180)
    else:
        reply = f"Could not complete '{fp['goal']}': {res.message}"
        spoken = normalize_for_speech(res.message or f"Could not {fp['goal'].lower()}.", max_chars=180)

    step_result = {
        "step_index": 0,
        "tool": tname,
        "args": targs,
        "status": "completed" if res.success else "failed",
        "message": res.message,
        "data": res.data,
    }
    report = {
        "task_id": task_id,
        "status": "completed" if res.success else "failed",
        "duration_seconds": round(elapsed_ms / 1000.0, 3),
        "total_steps": 1,
        "completed_steps": 1 if res.success else 0,
        "failed_steps": 0 if res.success else 1,
        "steps": [step_result],
        "synthesis": {"summary": reply, "total_results": 0},
        "spoken_summary": spoken,
        "fast_path": True,
        "elapsed_ms": elapsed_ms,
    }
    await _upsert_gui_task(
        task_id,
        user_message,
        plan["goal"],
        "completed" if res.success else "failed",
        conversation_id,
        plan=plan,
        result_obj=report,
    )
    await record_turn(conversation_id, "assistant", reply, task_id=task_id)

    if emit_ws:
        await _hub.broadcast({
            "type": "step_complete",
            "task_id": task_id,
            "step_index": 0,
            "result": step_result,
        })
        await _hub.broadcast({
            "type": "chat_complete",
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "completed" if res.success else "failed",
            "reply": reply,
            "spoken_summary": spoken,
            "origin": origin_client,
            "fast_path": True,
            "elapsed_ms": elapsed_ms,
            "tool": tname,
        })

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "mode": "gui" if req_mode == "gui" else "chat",
        "status": "completed" if res.success else "failed",
        "reply": reply,
        "spoken_summary": spoken,
        "report": report,
        "fast_path": True,
        "elapsed_ms": elapsed_ms,
        "tool": tname,
    }


async def _notify_run_cancelled(task_id: str, handle) -> None:
    """Mark a run cancelled in DB and broadcast cancellation/takeover events once."""
    from agent.background_runner import background_runner
    _rc = _facade("run_controller", run_controller)
    _hub = _facade("hub", hub)
    await _rc.mark_cancelled_in_db(task_id)
    await background_runner.sync_external_event(
        task_id,
        status="cancelled",
        phase="cancelled",
        message="Background task cancelled.",
        current_step="Cancelled",
        broadcast_type="bg_job_cancelled",
    )
    if not handle.cancel_notified:
        handle.cancel_notified = True
        is_takeover = handle.state == "takeover"
        reason = handle.reason or "cancelled"
        if is_takeover:
            await _hub.broadcast({"type": "user_takeover", "task_id": task_id, "reason": reason})
        await _hub.broadcast({
            "type": "cancelled",
            "task_id": task_id,
            "reason": reason,
            "user_takeover": is_takeover,
        })
        await _hub.emit_overlay_clear(reason=reason, task_id=task_id)


async def _notify_report_cancelled(task_id: str, handle, report: dict) -> None:
    """Broadcast cancellation/takeover events when an executor report returns cancelled."""
    from agent.background_runner import background_runner
    _hub = _facade("hub", hub)
    await background_runner.sync_external_event(
        task_id,
        status="cancelled",
        phase="cancelled",
        message="Background task cancelled.",
        current_step="Cancelled",
        broadcast_type="bg_job_cancelled",
    )
    if not handle.cancel_notified:
        handle.cancel_notified = True
        is_takeover = bool(report.get("user_takeover"))
        reason = report.get("abort_reason") or "cancelled"
        if is_takeover:
            await _hub.broadcast({"type": "user_takeover", "task_id": task_id, "reason": reason})
        await _hub.broadcast({
            "type": "cancelled",
            "task_id": task_id,
            "reason": reason,
            "user_takeover": is_takeover,
        })
        await _hub.emit_overlay_clear(reason=reason, task_id=task_id)
