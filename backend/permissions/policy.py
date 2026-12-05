"""
Permission / Policy engine.
Validates every filesystem action against allowed/denied path rules.
No bypass. Ever.
"""
import os
import fnmatch
import yaml
from typing import List, Optional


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

        # No restrictions configured — allow by default
        return {
            "allowed": True,
            "reason": "No path restrictions configured",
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
