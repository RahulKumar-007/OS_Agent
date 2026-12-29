"""
Permission / Policy engine.
Validates every filesystem action against allowed/denied path rules.
No bypass. Ever.
"""
import os
import fnmatch
import re
import yaml
from typing import Any, Dict, List, Optional


class PolicyEngine:
    """Filesystem permission policy engine."""

    def __init__(self, config_path: str = None):
        self.allowed_paths: List[str] = []
        self.denied_paths: List[str] = []
        self.read_only_paths: List[str] = []
        self._config_path: Optional[str] = config_path

        if config_path:
            self.load_config(config_path)

    def _normalize_rule(self, path: str) -> str:
        """Expand ~ and normalize rule paths while preserving glob patterns."""
        expanded = os.path.expanduser(path)
        if any(c in expanded for c in ("*", "?", "[")):
            return os.path.normpath(expanded)
        return os.path.realpath(expanded)

    def load_config(self, config_path: str):
        """Load permissions from YAML config file."""
        self._config_path = config_path
        with open(config_path, "r") as f:
            config = yaml.safe_load(f) or {}

        fs_config = config.get("filesystem", {})
        self.allowed_paths = [
            self._normalize_rule(str(p)) for p in (fs_config.get("allowed_paths") or []) if p
        ]
        self.denied_paths = [
            self._normalize_rule(str(p)) for p in (fs_config.get("denied_paths") or []) if p
        ]
        self.read_only_paths = [
            self._normalize_rule(str(p)) for p in (fs_config.get("read_only_paths") or []) if p
        ]

    def save_config(self, config_path: Optional[str] = None) -> bool:
        """Persist current permission lists back to config.yaml."""
        target = config_path or self._config_path
        if not target:
            return False
        try:
            with open(target, "r") as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            data = {}

        fs = data.setdefault("filesystem", {})
        fs["allowed_paths"] = list(self.allowed_paths)
        fs["denied_paths"] = list(self.denied_paths)
        if self.read_only_paths:
            fs["read_only_paths"] = list(self.read_only_paths)

        with open(target, "w") as f:
            yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)
        return True

    async def sync_to_db(self):
        """Persist current permission rules into the SQLite permissions table."""
        from database.models import get_db
        db = await get_db()
        try:
            await db.execute("DELETE FROM permissions")
            rows = (
                [(p, "allow") for p in self.allowed_paths]
                + [(p, "deny") for p in self.denied_paths]
                + [(p, "read_only") for p in self.read_only_paths]
            )
            if rows:
                await db.executemany(
                    "INSERT INTO permissions (path_pattern, permission_type) VALUES (?, ?)",
                    rows,
                )
            await db.commit()
        finally:
            await db.close()

    async def load_from_db(self) -> bool:
        """Load persisted permission overrides from SQLite if present."""
        from database.models import get_db
        db = await get_db()
        try:
            cursor = await db.execute(
                "SELECT path_pattern, permission_type FROM permissions ORDER BY id"
            )
            rows = await cursor.fetchall()
            if not rows:
                return False
            allowed, denied, read_only = [], [], []
            for row in rows:
                pat = self._normalize_rule(row[0])
                ptype = row[1]
                if ptype == "allow":
                    allowed.append(pat)
                elif ptype == "deny":
                    denied.append(pat)
                elif ptype == "read_only":
                    read_only.append(pat)
            self.allowed_paths = allowed
            self.denied_paths = denied
            self.read_only_paths = read_only
            return True
        finally:
            await db.close()

    def _normalize_path(self, path: str) -> str:
        """Normalize, expand and resolve symlinks for a path to prevent escape attacks."""
        expanded = os.path.expanduser(path)
        # Use realpath if file/dir exists or parent exists
        try:
            return os.path.realpath(expanded)
        except Exception:
            return os.path.normpath(expanded)

    def _is_under_path(self, target: str, base: str) -> bool:
        """Check if target is under base path (or is the base path itself).

        Supports glob patterns in base (e.g. '~/.*' to match hidden dirs).
        """
        target_norm = self._normalize_path(target)
        base_expanded = os.path.expanduser(base)

        # If the base contains a glob wildcard, use fnmatch on the full path
        # and also check every ancestor segment.
        if any(c in base_expanded for c in ("*", "?", "[")):
            path_to_test = target_norm
            while True:
                if fnmatch.fnmatch(path_to_test, base_expanded):
                    return True
                parent = os.path.dirname(path_to_test)
                if parent == path_to_test:  # reached filesystem root
                    break
                path_to_test = parent
            return False

        base_norm = self._normalize_path(base)
        return target_norm == base_norm or target_norm.startswith(base_norm + os.sep)

    def validate(self, path: str, action: str = "access") -> dict:
        """
        Validate if an action on a path is permitted.
        
        Returns:
            dict with 'allowed' (bool) and 'reason' (str)
        """
        normalized = self._normalize_path(path)

        # Check denied paths first (deny takes priority)
        for denied in self.denied_paths:
            if self._is_under_path(normalized, denied):
                return {
                    "allowed": False,
                    "reason": f"Path '{path}' is in denied zone: {denied}",
                }

        # Check read-only paths for write actions
        write_actions = {
            "delete_file",
            "move_file",
            "rename_file",
            "create_file",
            "write_file",
            "create_directory",
            "copy_file",
            "patch_file",
            "compress_files",
            "extract_archive",
            "trash_file",
            "delete_duplicates",
            "batch_move",
            "organize_by_extension",
            "organize_by_date",
            "organize_by_ai",
            "encrypt_file",
            "decrypt_file",
            "secure_delete",
            "sqlite_query",
            "fileop",
        }
        if any(act in action for act in write_actions):
            for ro_path in self.read_only_paths:
                if self._is_under_path(normalized, ro_path):
                    return {
                        "allowed": False,
                        "reason": f"Path '{path}' is in read-only zone: {ro_path}",
                    }

        # Check allowed paths
        if self.allowed_paths:
            for allowed in self.allowed_paths:
                if self._is_under_path(normalized, allowed):
                    return {
                        "allowed": True,
                        "reason": f"Path '{path}' is in allowed zone: {allowed}",
                    }
            # If we have allowed paths but none matched
            return {
                "allowed": False,
                "reason": f"Path '{path}' is not in any allowed zone",
            }

        # Fail-closed when no allowed paths are configured
        return {
            "allowed": False,
            "reason": "No allowed paths configured (fail-closed policy)",
        }

    def validate_action(self, action: str, paths: List[str]) -> dict:
        """
        Validate an entire action with multiple paths.
        
        Args:
            action: The action name (e.g., "move_file", "delete_file")
            paths: List of paths involved in the action
            
        Returns:
            dict with 'allowed' (bool), 'reason' (str), and 'details' (list)
        """
        details = []
        all_allowed = True

        for path in paths:
            result = self.validate(path, action)
            details.append({"path": path, **result})
            if not result["allowed"]:
                all_allowed = False

        # Extra safety: destructive actions get flagged
        destructive_actions = {
            "delete_file",
            "move_file",
            "secure_delete",
            "delete_duplicates",
            "terminal_session",
            "kill_process",
            "edit_permissions",
            "docker_action",
            "docker_exec",
            "package_manager",
            "git_push",
            "sqlite_query",
            "create_scheduled_job",
            "delete_scheduled_job",
            "run_scheduled_job",
            "vscode_run_command",
            "batch_move",
            "organize_by_extension",
            "organize_by_date",
            "organize_by_ai",
        }
        requires_approval = action in destructive_actions

        return {
            "allowed": all_allowed,
            "requires_approval": requires_approval,
            "reason": "All paths validated" if all_allowed else "One or more paths denied",
            "details": details,
        }

    def add_allowed_path(self, path: str):
        """Dynamically add an allowed path."""
        expanded = os.path.expanduser(path)
        if expanded not in self.allowed_paths:
            self.allowed_paths.append(expanded)

    def remove_allowed_path(self, path: str):
        """Remove an allowed path."""
        expanded = os.path.expanduser(path)
        self.allowed_paths = [p for p in self.allowed_paths if p != expanded]

    def get_config(self) -> dict:
        """Return current permission configuration."""
        return {
            "allowed_paths": self.allowed_paths,
            "denied_paths": self.denied_paths,
            "read_only_paths": self.read_only_paths,
        }

    # ── Context-Aware GUI & Skydive Safety Guardrails (Phase 3) ────────────

    _GUI_SAFE_READ_TOOLS = {
        "get_ui_tree",
        "find_ui_elements",
        "focus_ui_element",
        "vision_locate",
        "list_windows",
        "get_active_window",
        "display_info",
        "list_installed_apps",
        "clipboard_read",
        "clipboard_history",
        "mouse_move",
        "scroll",
        "focus_window",
        "media_control",
        "volume_control",
    }

    _GUI_DESTRUCTIVE_LABEL_RE = re.compile(
        r"\b("
        r"delete|remove|send|submit|pay|checkout|purchase|buy\s+now|"
        r"confirm|format|empty\s+trash|erase|wipe|destroy|uninstall|"
        r"revoke|overwrite|permanently|factory\s+reset|reset\s+all"
        r")\b",
        re.IGNORECASE,
    )

    _GUI_PASSWORD_RE = re.compile(
        r"\b(password|passphrase|pin\s*code|secret\s*key|master\s*key)\b",
        re.IGNORECASE,
    )

    _GUI_SAFE_HOTKEYS = {
        "ctrl+l", "ctrl+f", "ctrl+t", "ctrl+c", "ctrl+v", "ctrl+a", "ctrl+z",
        "ctrl+y", "ctrl+r", "ctrl+tab", "ctrl+shift+tab", "alt+left", "alt+right",
        "tab", "shift+tab", "return", "enter", "escape", "esc", "space",
        "backspace", "up", "down", "left", "right", "home", "end",
        "page_up", "pageup", "page_down", "pagedown", "f5",
    }

    _GUI_DANGEROUS_HOTKEY_SET = {
        "alt+f4",
        "ctrl+q",
        "ctrl+shift+q",
        "ctrl+shift+delete",
        "ctrl+shift+del",
        "ctrl+alt+delete",
        "ctrl+alt+del",
        "ctrl+alt+backspace",
        "shift+delete",
        "shift+del",
    }

    _GUI_DESTRUCTIVE_APPS = {
        "gnome-terminal", "terminal", "xterm", "konsole", "kitty", "alacritty",
        "wezterm", "tilix", "terminator", "gparted", "gnome-disks", "disks",
        "timeshift", "synaptic", "dconf-editor",
    }

    _GUI_SYSTEM_SETTINGS_WIN_RE = re.compile(
        r"(settings|control-center|gparted|disks|partition|firewall|users|privacy|authentication|polkit)",
        re.IGNORECASE,
    )

    _GUI_SYSTEM_RISKY_LABEL_RE = re.compile(
        r"\b(reset|format|erase|factory|unlock|password|remove|disable|uninstall|partition|bootloader|firewall|privileges|administrator)\b",
        re.IGNORECASE,
    )

    @staticmethod
    def _normalize_hotkey(keys: Any) -> str:
        if isinstance(keys, (list, tuple)):
            parts = [str(k).strip().lower() for k in keys if str(k).strip()]
        else:
            parts = [p.strip().lower() for p in re.split(r"[+\s]+", str(keys or "")) if p.strip()]
        alias = {
            "control": "ctrl",
            "control_l": "ctrl",
            "control_r": "ctrl",
            "ctrl_l": "ctrl",
            "ctrl_r": "ctrl",
            "alt_l": "alt",
            "alt_r": "alt",
            "shift_l": "shift",
            "shift_r": "shift",
            "super_l": "super",
            "super_r": "super",
            "del": "delete",
            "ret": "return",
        }
        norm_parts = [alias.get(p, p) for p in parts]
        mods = [m for m in ("ctrl", "alt", "shift", "super") if m in norm_parts]
        non_mods = [p for p in norm_parts if p not in ("ctrl", "alt", "shift", "super")]
        return "+".join(mods + non_mods)

    def validate_gui_action(
        self,
        tool_name: str,
        args: Optional[Dict[str, Any]] = None,
        active_window: Optional[Dict[str, Any]] = None,
        target_node: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Classify a GUI/desktop action into auto-safe vs mandatory pause & review.

        Returns dict:
            {
                "allowed": bool,
                "requires_approval": bool,
                "risk_level": "safe" | "review" | "high_risk" | "destructive",
                "category": str,
                "reason": str,
            }
        """
        tname = (tool_name or "").strip().lower()
        args = args if isinstance(args, dict) else {}
        win = active_window if isinstance(active_window, dict) else {}
        node = target_node if isinstance(target_node, dict) else {}

        # Also validate any filesystem paths embedded in args (denied zones still block)
        paths_in_args: List[str] = []
        for k, v in args.items():
            if isinstance(v, str) and (v.startswith("/") or v.startswith("~")) and k in (
                "path", "source", "target", "output", "cwd", "file_path", "directory"
            ):
                paths_in_args.append(v)
        if paths_in_args:
            path_pol = self.validate_action(tname, paths_in_args)
            if not path_pol["allowed"]:
                return {
                    "allowed": False,
                    "requires_approval": True,
                    "risk_level": "destructive",
                    "category": "denied_path",
                    "reason": path_pol["reason"],
                }

        win_title = str(win.get("title") or "").strip()
        win_class = str(win.get("wm_class") or win.get("app_name") or "").strip()
        win_ctx = f"{win_title} {win_class}".strip()

        node_role = str(node.get("role") or args.get("role") or "").strip().lower()
        node_name = str(
            node.get("name")
            or node.get("text")
            or args.get("name")
            or args.get("target")
            or args.get("label")
            or ""
        ).strip()
        combined_label = " ".join(
            part for part in (
                str(node.get("name") or ""),
                str(node.get("text") or ""),
                str(args.get("name") or ""),
                str(args.get("target") or ""),
                str(args.get("label") or ""),
            ) if part
        ).strip()

        # 1. Terminal / arbitrary execution / destructive system tools
        if tname in (
            "terminal_session",
            "docker_exec",
            "docker_action",
            "package_manager",
            "kill_process",
            "edit_permissions",
            "vscode_run_command",
            "run_scheduled_job",
            "delete_scheduled_job",
            "git_push",
        ):
            return {
                "allowed": True,
                "requires_approval": True,
                "risk_level": "destructive" if tname == "kill_process" else "high_risk",
                "category": "terminal" if tname == "terminal_session" else "system_mutation",
                "reason": f"High-risk tool '{tname}' requires confirmation.",
            }

        # 2. Auto-safe read-only & non-destructive navigation/media controls
        if tname in self._GUI_SAFE_READ_TOOLS:
            return {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "safe",
                "category": "safe_read",
                "reason": f"Auto-safe GUI operation '{tname}'.",
            }

        # 3. Password / secret text entry
        if tname in ("type_text", "set_ui_text"):
            is_pw_field = (
                "password" in node_role
                or bool(args.get("is_password"))
                or bool(self._GUI_PASSWORD_RE.search(combined_label))
            )
            if is_pw_field:
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "password_entry",
                    "reason": "Typing into a password or secret field requires confirmation.",
                }
            if args.get("press_enter") and self._GUI_DESTRUCTIVE_LABEL_RE.search(combined_label):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "destructive",
                    "category": "destructive_label",
                    "reason": f"Submitting into '{node_name or combined_label}' requires confirmation.",
                }
            if self._GUI_SYSTEM_SETTINGS_WIN_RE.search(win_ctx) and self._GUI_SYSTEM_RISKY_LABEL_RE.search(combined_label):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "system_settings",
                    "reason": f"Modifying sensitive system setting '{node_name or combined_label}' requires confirmation.",
                }
            return {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "safe",
                "category": "safe_text_entry",
                "reason": "Non-sensitive text input.",
            }

        # 4. Dangerous hotkeys
        if tname == "press_hotkey":
            norm_hk = self._normalize_hotkey(args.get("keys"))
            if norm_hk in self._GUI_DANGEROUS_HOTKEY_SET or (
                "delete" in norm_hk and ("ctrl" in norm_hk or "shift" in norm_hk or "alt" in norm_hk)
            ) or norm_hk.endswith("+f4"):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "destructive",
                    "category": "dangerous_hotkey",
                    "reason": f"Dangerous hotkey '{norm_hk}' requires confirmation.",
                }
            if norm_hk in self._GUI_SAFE_HOTKEYS:
                return {
                    "allowed": True,
                    "requires_approval": False,
                    "risk_level": "safe",
                    "category": "safe_navigation",
                    "reason": f"Safe navigation hotkey '{norm_hk}'.",
                }
            return {
                "allowed": True,
                "requires_approval": True,
                "risk_level": "review",
                "category": "hotkey_review",
                "reason": f"Hotkey '{norm_hk}' requires review.",
            }

        # 5. Window actions
        if tname == "window_action":
            act = str(args.get("action") or "").strip().lower()
            if act == "close":
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "destructive",
                    "category": "window_close",
                    "reason": "Closing a window may discard unsaved work.",
                }
            return {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "safe",
                "category": "safe_window_action",
                "reason": f"Safe window action '{act or 'minimize'}'.",
            }

        # 6. App launching
        if tname == "launch_app":
            app_name = str(args.get("app") or "").strip().lower()
            if any(d in app_name for d in self._GUI_DESTRUCTIVE_APPS):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "system_settings",
                    "reason": f"Launching terminal/system utility '{args.get('app')}' requires confirmation.",
                }
            return {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "safe",
                "category": "safe_launch",
                "reason": f"Launching benign application '{args.get('app', '')}'.",
            }

        # 7. Clicking UI elements / coordinates
        if tname in ("click_ui_element", "mouse_click"):
            if "password" in node_role or self._GUI_PASSWORD_RE.search(combined_label):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "password_entry",
                    "reason": f"Interacting with password field '{node_name or 'password'}' requires confirmation.",
                }
            m_destr = self._GUI_DESTRUCTIVE_LABEL_RE.search(combined_label)
            if m_destr:
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "destructive",
                    "category": "destructive_label",
                    "reason": f"Destructive/irreversible action '{node_name or m_destr.group(1)}' requires confirmation.",
                }
            if self._GUI_SYSTEM_SETTINGS_WIN_RE.search(win_ctx) and self._GUI_SYSTEM_RISKY_LABEL_RE.search(combined_label):
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "system_settings",
                    "reason": f"System-sensitive setting '{node_name or combined_label}' in '{win_title or win_class}' requires confirmation.",
                }
            if tname == "mouse_click" and target_node is None and not combined_label.strip():
                return {
                    "allowed": True,
                    "requires_approval": True,
                    "risk_level": "high_risk",
                    "category": "ungrounded_click",
                    "reason": "Raw coordinate click without accessibility node or label grounding requires confirmation.",
                }
            return {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "safe",
                "category": "safe_click",
                "reason": f"Non-destructive click on '{node_name or 'target'}'.",
            }

        # Default fallback for other tools
        act_pol = self.validate_action(tname, [])
        if act_pol.get("requires_approval"):
            return {
                "allowed": True,
                "requires_approval": True,
                "risk_level": "high_risk",
                "category": "system_mutation",
                "reason": f"Tool '{tname}' requires confirmation.",
            }
        return {
            "allowed": True,
            "requires_approval": False,
            "risk_level": "safe",
            "category": "safe_other",
            "reason": f"Auto-safe operation '{tname}'.",
        }
