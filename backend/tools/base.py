"""
Base tool interface and tool registry.
Every tool follows a standard interface for discovery, validation, and execution.
"""
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel


# Risk tiers enforced on the backend (ordered by privilege)
RISK_READ_ONLY = "read_only"
RISK_WRITE_REVERSIBLE = "write_reversible"
RISK_NETWORK_EGRESS = "network_egress"
RISK_SYSTEM_MUTATION = "system_mutation"
RISK_DESTRUCTIVE = "destructive"

RISK_ORDER = {
    RISK_READ_ONLY: 0,
    RISK_WRITE_REVERSIBLE: 1,
    RISK_NETWORK_EGRESS: 2,
    RISK_SYSTEM_MUTATION: 3,
    RISK_DESTRUCTIVE: 4,
}

# Authoritative fallback risk tiers by tool name so LLM output can never downgrade risky tools
TOOL_RISK_TIERS: Dict[str, str] = {
    # Destructive / irreversible
    "delete_file": RISK_DESTRUCTIVE,
    "secure_delete": RISK_DESTRUCTIVE,
    "delete_duplicates": RISK_DESTRUCTIVE,
    "kill_process": RISK_DESTRUCTIVE,
    # System / arbitrary execution mutations
    "terminal_session": RISK_SYSTEM_MUTATION,
    "docker_exec": RISK_SYSTEM_MUTATION,
    "docker_action": RISK_SYSTEM_MUTATION,
    "package_manager": RISK_SYSTEM_MUTATION,
    "edit_permissions": RISK_SYSTEM_MUTATION,
    "git_push": RISK_SYSTEM_MUTATION,
    "git_commit": RISK_SYSTEM_MUTATION,
    "git_checkout": RISK_SYSTEM_MUTATION,
    "git_branch": RISK_SYSTEM_MUTATION,
    "sqlite_query": RISK_SYSTEM_MUTATION,
    "create_scheduled_job": RISK_SYSTEM_MUTATION,
    "delete_scheduled_job": RISK_SYSTEM_MUTATION,
    "run_scheduled_job": RISK_SYSTEM_MUTATION,
    "window_action": RISK_SYSTEM_MUTATION,
    "vscode_run_command": RISK_SYSTEM_MUTATION,
    "press_hotkey": RISK_SYSTEM_MUTATION,
    # Network egress
    "http_request": RISK_NETWORK_EGRESS,
    "web_search": RISK_NETWORK_EGRESS,
    "web_scrape": RISK_NETWORK_EGRESS,
    "web_synthesize": RISK_NETWORK_EGRESS,
    # Read-only desktop primitives
    "list_installed_apps": RISK_READ_ONLY,
    "mouse_move": RISK_READ_ONLY,
    "scroll": RISK_READ_ONLY,
    "get_ui_tree": RISK_READ_ONLY,
    "find_ui_elements": RISK_READ_ONLY,
    "focus_ui_element": RISK_READ_ONLY,
    "vision_locate": RISK_READ_ONLY,
    # Reversible writes
    "create_file": RISK_WRITE_REVERSIBLE,
    "patch_file": RISK_WRITE_REVERSIBLE,
    "create_directory": RISK_WRITE_REVERSIBLE,
    "move_file": RISK_WRITE_REVERSIBLE,
    "copy_file": RISK_WRITE_REVERSIBLE,
    "rename_file": RISK_WRITE_REVERSIBLE,
    "trash_file": RISK_WRITE_REVERSIBLE,
    "restore_from_trash": RISK_WRITE_REVERSIBLE,
    "compress_files": RISK_WRITE_REVERSIBLE,
    "extract_archive": RISK_WRITE_REVERSIBLE,
    "batch_rename": RISK_WRITE_REVERSIBLE,
    "batch_move": RISK_WRITE_REVERSIBLE,
    "organize_by_extension": RISK_WRITE_REVERSIBLE,
    "organize_by_date": RISK_WRITE_REVERSIBLE,
    "organize_by_ai": RISK_WRITE_REVERSIBLE,
    "encrypt_file": RISK_WRITE_REVERSIBLE,
    "decrypt_file": RISK_WRITE_REVERSIBLE,
    "git_add": RISK_WRITE_REVERSIBLE,
    "git_pull": RISK_WRITE_REVERSIBLE,
    "clipboard_write": RISK_WRITE_REVERSIBLE,
    "mouse_click": RISK_SYSTEM_MUTATION,
    "type_text": RISK_SYSTEM_MUTATION,
    "click_ui_element": RISK_WRITE_REVERSIBLE,
    "set_ui_text": RISK_WRITE_REVERSIBLE,
    "launch_app": RISK_WRITE_REVERSIBLE,
    "media_control": RISK_WRITE_REVERSIBLE,
    "volume_control": RISK_WRITE_REVERSIBLE,
    "kb_create_note": RISK_WRITE_REVERSIBLE,
    "kb_update_note": RISK_WRITE_REVERSIBLE,
    "kb_delete_note": RISK_WRITE_REVERSIBLE,
    "memory_set": RISK_WRITE_REVERSIBLE,
    "memory_delete": RISK_WRITE_REVERSIBLE,
}

# Domain grouping & trigger keywords for Top-K dynamic tool retrieval
DOMAIN_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "files": ("file", "folder", "dir", "directory", "move", "copy", "rename", "delete", "trash", "create", "patch", "edit", "write", "zip", "tar", "archive", "compress", "extract", "organize", "duplicate", "hash", "list", "browse"),
    "search": ("search", "find", "locate", "grep", "code", "semantic", "index", "indexed", "query", "pattern", "glob", "pdf", "docx", "doc"),
    "documents": ("document", "pdf", "docx", "xlsx", "pptx", "summarize", "explain", "compare", "table", "extract", "text", "transcript", "read", "report"),
    "images": ("image", "photo", "picture", "png", "jpg", "screenshot", "ocr", "describe", "similar", "exif", "camera", "gps"),
    "knowledge": ("note", "notes", "kb", "knowledge", "wiki", "markdown", "remember", "memory", "memories", "fact", "preference", "forget"),
    "terminal": ("terminal", "shell", "bash", "command", "process", "pid", "kill", "env", "history", "ps"),
    "git": ("git", "commit", "branch", "diff", "status", "push", "pull", "checkout", "repo"),
    "plugins": ("docker", "container", "vscode", "code", "apt", "pip", "npm", "snap", "flatpak", "package", "http", "api", "curl", "sqlite", "sql", "database"),
    "system": ("system", "cpu", "ram", "memory", "disk", "gpu", "metrics", "network", "port", "drive", "uptime", "hardware", "audit", "permission"),
    "desktop": (
        "window", "clipboard", "paste", "screenshot", "notify", "notification",
        "desktop", "focus", "minimize", "maximize", "open", "start", "mouse", "click",
        "move", "cursor", "drag", "type", "keyboard", "hotkey", "shortcut",
        "key", "press", "scroll", "app", "launch", "application", "browser",
        "chrome", "chromium", "firefox", "brave", "edge", "calculator", "spotify",
        "vlc", "discord", "slack", "telegram", "files", "nautilus", "settings",
        "gimp", "blender", "media", "play", "pause", "volume", "mute", "audio",
        "sound", "display", "monitor", "screen", "ui", "tree", "element", "button",
        "field", "input", "textbox", "menu", "tab", "checkbox", "dialog", "gui",
        "accessibility", "atspi", "vision", "visual", "locate",
    ),
    "scheduler": ("schedule", "cron", "timer", "interval", "recurring", "remind", "job", "automate", "automation"),
    "web": ("web", "internet", "google", "url", "scrape", "webpage", "online", "synthesize", "research"),
    "voice": ("voice", "audio", "transcribe", "whisper", "speak", "tts", "mp3", "wav", "podcast", "recording"),
    "security": ("encrypt", "decrypt", "password", "chmod", "permission", "audit", "secret", "scan", "secure"),
}

CORE_TOOL_NAMES = {
    "discover_tools",
    "search_files",
    "indexed_search",
    "list_directory",
    "read_file_content",
}


class ToolResult(BaseModel):
    """Standard result from tool execution."""
    success: bool
    data: Optional[Any] = None
    message: str = ""
    files_affected: list = []


class Tool(ABC):
    """Base class for all agent tools."""

    name: str = ""
    description: str = ""
    parameters_schema: Dict = {}
    risk_tier: str = RISK_READ_ONLY
    domain: str = "general"

    @abstractmethod
    async def execute(self, args: Dict) -> ToolResult:
        """Execute the tool with given arguments."""
        pass

    def validate_args(self, args: Dict) -> bool:
        """Basic argument validation. Override for custom validation."""
        return True

    def get_risk_tier(self) -> str:
        """Return authoritative risk tier for this tool."""
        if self.name in TOOL_RISK_TIERS:
            return TOOL_RISK_TIERS[self.name]
        return self.risk_tier or RISK_READ_ONLY

    def to_dict(self) -> Dict:
        """Serialize tool info for LLM context."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters_schema,
            "risk_tier": self.get_risk_tier(),
            "domain": self.domain,
        }


class ToolRegistry:
    """Registry of all available tools."""

    def __init__(self):
        self._tools: Dict[str, Tool] = {}
        self._disabled: set = set()

    def register(self, tool: Tool):
        """Register a tool."""
        self._tools[tool.name] = tool

    def disable(self, name: str) -> bool:
        """Disable a registered tool at runtime."""
        if name not in self._tools:
            return False
        self._disabled.add(name)
        return True

    def enable(self, name: str) -> bool:
        """Re-enable a disabled tool at runtime."""
        if name not in self._tools:
            return False
        self._disabled.discard(name)
        return True

    def is_enabled(self, name: str) -> bool:
        """Check whether a registered tool is enabled."""
        return name in self._tools and name not in self._disabled

    def get(self, name: str, include_disabled: bool = False) -> Optional[Tool]:
        """Get a tool by name (returns None if disabled unless include_disabled=True)."""
        if not include_disabled and name in self._disabled:
            return None
        return self._tools.get(name)

    def get_risk_tier(self, name: str) -> str:
        """Return authoritative risk tier for a tool name."""
        if name in TOOL_RISK_TIERS:
            return TOOL_RISK_TIERS[name]
        tool = self._tools.get(name)
        if tool:
            return tool.get_risk_tier()
        return RISK_READ_ONLY

    def list_tools(self, include_disabled: bool = False) -> list:
        """List registered tools."""
        out = []
        for t in self._tools.values():
            enabled = t.name not in self._disabled
            if not include_disabled and not enabled:
                continue
            d = t.to_dict()
            d["enabled"] = enabled
            out.append(d)
        return out

    @staticmethod
    def _format_tool(tool: Tool) -> str:
        lines = [f"- **{tool.name}** [{tool.get_risk_tier()}]: {tool.description}"]
        if tool.parameters_schema:
            for param, desc in tool.parameters_schema.items():
                lines.append(f"  - `{param}`: {desc}")
        return "\n".join(lines)

    def get_tools_for_prompt(self) -> str:
        """Get formatted tool descriptions for all enabled tools."""
        return "\n".join(
            self._format_tool(tool)
            for tool in self._tools.values()
            if tool.name not in self._disabled
        )

    @staticmethod
    def _infer_domain(tool: Tool) -> str:
        if tool.domain and tool.domain != "general":
            return tool.domain
        n = tool.name.lower()
        if n.startswith("git_"):
            return "git"
        if n.startswith("docker_") or n.startswith("vscode_") or n.startswith("sqlite_") or n in ("package_manager", "http_request"):
            return "plugins"
        if n.startswith("kb_"):
            return "knowledge"
        if n.startswith("memory_"):
            return "knowledge"
        if n.startswith("web_"):
            return "web"
        if "scheduled_job" in n:
            return "scheduler"
        if n in ("transcribe_audio", "batch_transcribe", "text_to_speech", "audio_info", "list_audio_files"):
            return "voice"
        if n in ("describe_image", "ocr_image", "find_similar_images", "search_images_by_description") or "exif" in n:
            return "images"
        if any(k in n for k in ("document", "extract_text", "extract_tables", "summarize_", "explain_")):
            return "documents"
        if any(k in n for k in ("search", "index")):
            return "search"
        if any(k in n for k in (
            "clipboard", "window", "screenshot", "desktop_notify", "open_file",
            "mouse_", "type_text", "press_hotkey", "scroll", "launch_app",
            "list_installed_apps", "media_control", "volume_control", "display_info",
            "_ui_", "vision_locate",
        )):
            return "desktop"
        if any(k in n for k in ("terminal", "process", "kill_process", "env_vars")):
            return "terminal"
        if any(k in n for k in ("encrypt", "decrypt", "secure_delete", "permission", "audit_log", "sensitive")):
            return "security"
        if any(k in n for k in ("system_", "network_connections", "list_drives")):
            return "system"
        return "files"

    def get_relevant_tools_for_prompt(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        max_tools: int = 16,
        include_core: bool = True,
        domain_filter: Optional[str] = None,
    ) -> str:
        """Select top-K relevant enabled tools for the given query to keep prompts compact."""
        enabled_tools = [
            t for t in self._tools.values()
            if t.name not in self._disabled
            and (domain_filter is None or self._infer_domain(t) == domain_filter)
        ]
        if len(enabled_tools) <= max_tools:
            return "\n".join(self._format_tool(t) for t in enabled_tools)

        text_parts = [query or ""]
        if history:
            for turn in history[-3:]:
                if turn.get("role") == "user":
                    text_parts.append(turn.get("content", ""))
        combined = " ".join(text_parts).lower()
        tokens = set(re.findall(r"[a-z0-9_]{2,}", combined))

        # Score domains first
        domain_scores: Dict[str, float] = {}
        for dom, kws in DOMAIN_KEYWORDS.items():
            score = 0.0
            for kw in kws:
                if kw in tokens:
                    score += 3.0
                elif kw in combined:
                    score += 1.5
            domain_scores[dom] = score

        wants_app_launch = bool(tokens & {"open", "launch", "start", "switch", "focus", "chrome", "chromium", "firefox", "brave", "edge", "browser", "spotify", "vlc", "calculator", "discord", "slack", "telegram", "settings"})
        wants_media = bool(tokens & {"play", "pause", "resume", "next", "previous", "skip", "track", "song", "music", "media", "playback"})
        wants_volume = bool(tokens & {"volume", "mute", "unmute", "louder", "quieter", "sound", "audio"})
        wants_window = bool(tokens & {"window", "windows", "minimize", "maximize", "restore", "focus", "switch"})

        scored: List[Tuple[float, Tool]] = []
        for tool in enabled_tools:
            if include_core and tool.name in CORE_TOOL_NAMES:
                continue
            dom = self._infer_domain(tool)
            score = domain_scores.get(dom, 0.0)

            if wants_app_launch and tool.name in ("launch_app", "list_installed_apps", "focus_window"):
                score += 18.0 if tool.name == "launch_app" else 10.0
            if wants_media and tool.name == "media_control":
                score += 18.0
            if wants_volume and tool.name == "volume_control":
                score += 18.0
            if wants_window and tool.name in ("window_action", "focus_window", "list_windows", "get_active_window"):
                score += 14.0

            name_tokens = set(tool.name.lower().split("_"))
            desc_tokens = set(re.findall(r"[a-z0-9_]{2,}", (tool.description or "").lower()))
            param_tokens = set(
                re.findall(
                    r"[a-z0-9_]{2,}",
                    " ".join(f"{k} {v}" for k, v in (tool.parameters_schema or {}).items()).lower(),
                )
            )
            score += 6.0 * len(tokens & name_tokens)
            score += 2.0 * len(tokens & desc_tokens)
            score += 1.0 * len(tokens & param_tokens)
            if tool.name.lower() in combined:
                score += 12.0
            scored.append((score, tool))

        scored.sort(key=lambda pair: (-pair[0], pair[1].name))

        selected: List[Tool] = []
        seen = set()
        if include_core:
            # Always include core baseline tools if enabled
            for cname in ("discover_tools", "search_files", "indexed_search", "list_directory", "read_file_content"):
                t = self.get(cname)
                if t and t.name not in seen and (domain_filter is None or self._infer_domain(t) == domain_filter):
                    selected.append(t)
                    seen.add(t.name)

        for _score, t in scored:
            if len(selected) >= max_tools:
                break
            if t.name not in seen:
                selected.append(t)
                seen.add(t.name)

        return "\n".join(self._format_tool(t) for t in selected)


class DiscoverToolsTool(Tool):
    name = "discover_tools"
    description = "Search the full registry of NetRunner tools by keyword or domain when a needed tool is not listed."
    domain = "system"
    risk_tier = RISK_READ_ONLY
    parameters_schema = {
        "query": "Keyword or domain (e.g. 'docker', 'git', 'voice', 'encrypt', 'scheduler', 'desktop')",
    }

    async def execute(self, args: Dict) -> ToolResult:
        query = (args.get("query") or "").strip().lower()
        matches = []
        for tool in registry._tools.values():
            if tool.name in registry._disabled:
                continue
            dom = registry._infer_domain(tool)
            haystack = f"{tool.name} {dom} {tool.description}".lower()
            if not query or any(tok in haystack for tok in query.split()):
                matches.append({
                    "name": tool.name,
                    "domain": dom,
                    "risk_tier": tool.get_risk_tier(),
                    "description": tool.description,
                    "parameters": tool.parameters_schema,
                })
        return ToolResult(
            success=True,
            data={"tools": matches[:20], "total": len(matches)},
            message=f"Found {len(matches)} matching tool(s)",
        )


# Global registry
registry = ToolRegistry()
