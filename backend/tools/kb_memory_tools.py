"""
Knowledge Base & Persistent Memory tools for the AEGIS agent.
Allows the agent to search, read, create, update, and delete personal KB notes
and store/recall/forget persistent user preferences and facts.
"""
from typing import Dict, Optional

from knowledge.kb import kb
from memory.memory_store import MemoryStore
from tools.base import RISK_READ_ONLY, RISK_WRITE_REVERSIBLE, Tool, ToolResult


class KBCreateNoteTool(Tool):
    name = "kb_create_note"
    description = "Create a new Markdown note in the NetRunner Knowledge Base."
    domain = "knowledge"
    risk_tier = RISK_WRITE_REVERSIBLE
    parameters_schema = {
        "title": "Note title",
        "content": "Markdown body content",
        "tags": "(optional) List of tags or comma-separated string",
        "project": "(optional) Project folder/namespace",
    }

    async def execute(self, args: Dict) -> ToolResult:
        title = (args.get("title") or "").strip()
        content = args.get("content") or ""
        raw_tags = args.get("tags") or []
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
        else:
            tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        project = (args.get("project") or "").strip()

        if not title:
            return ToolResult(success=False, message="title is required")

        note = await kb.create_note(title=title, content=content, tags=tags, project=project)
        return ToolResult(
            success=True,
            data=note,
            message=f"Created KB note '{note['title']}' ({note['slug']})",
            files_affected=[note["file_path"]],
        )


class KBSearchNotesTool(Tool):
    name = "kb_search_notes"
    description = "Full-text search across notes in the NetRunner Knowledge Base."
    domain = "knowledge"
    risk_tier = RISK_READ_ONLY
    parameters_schema = {
        "query": "Search query keywords",
        "limit": "(optional) Max results. Default 10.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        query = (args.get("query") or "").strip()
        limit = int(args.get("limit", 10))
        if not query:
            return ToolResult(success=False, message="query is required")
        results = await kb.search_notes(query=query, limit=limit)
        return ToolResult(
            success=True,
            data={"results": results, "count": len(results)},
            message=f"Found {len(results)} matching note(s)",
        )


class KBGetNoteTool(Tool):
    name = "kb_get_note"
    description = "Read the full content of a Knowledge Base note by ID or slug."
    domain = "knowledge"
    risk_tier = RISK_READ_ONLY
    parameters_schema = {
        "note_id": "(optional) Note UUID",
        "slug": "(optional) Note slug",
    }

    async def execute(self, args: Dict) -> ToolResult:
        note_id = args.get("note_id")
        slug = args.get("slug")
        if not note_id and not slug:
            return ToolResult(success=False, message="note_id or slug is required")
        note = await kb.get_note(note_id=note_id, slug=slug)
        if not note:
            return ToolResult(success=False, message="Note not found")
        return ToolResult(
            success=True,
            data=note,
            message=f"Loaded note '{note['title']}'",
        )


class KBListNotesTool(Tool):
    name = "kb_list_notes"
    description = "List Knowledge Base notes, optionally filtered by project or tag."
    domain = "knowledge"
    risk_tier = RISK_READ_ONLY
    parameters_schema = {
        "project": "(optional) Filter by project",
        "tag": "(optional) Filter by tag",
        "limit": "(optional) Max results. Default 50.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        notes = await kb.list_notes(
            project=args.get("project", ""),
            tag=args.get("tag", ""),
            limit=int(args.get("limit", 50)),
        )
        return ToolResult(
            success=True,
            data={"notes": notes, "count": len(notes)},
            message=f"Found {len(notes)} note(s)",
        )


class KBUpdateNoteTool(Tool):
    name = "kb_update_note"
    description = "Update an existing Knowledge Base note's title, content, tags, or project."
    domain = "knowledge"
    risk_tier = RISK_WRITE_REVERSIBLE
    parameters_schema = {
        "note_id": "Note UUID to update",
        "title": "(optional) New title",
        "content": "(optional) New Markdown content",
        "tags": "(optional) New list of tags",
        "project": "(optional) New project",
    }

    async def execute(self, args: Dict) -> ToolResult:
        note_id = args.get("note_id", "")
        if not note_id:
            return ToolResult(success=False, message="note_id is required")
        updated = await kb.update_note(
            note_id=note_id,
            title=args.get("title"),
            content=args.get("content"),
            tags=args.get("tags"),
            project=args.get("project"),
        )
        if not updated:
            return ToolResult(success=False, message=f"Note not found: {note_id}")
        return ToolResult(
            success=True,
            data=updated,
            message=f"Updated KB note '{updated['title']}'",
            files_affected=[updated["file_path"]],
        )


class KBDeleteNoteTool(Tool):
    name = "kb_delete_note"
    description = "Delete a note from the NetRunner Knowledge Base by ID."
    domain = "knowledge"
    risk_tier = RISK_WRITE_REVERSIBLE
    parameters_schema = {
        "note_id": "Note UUID to delete",
    }

    async def execute(self, args: Dict) -> ToolResult:
        note_id = args.get("note_id", "")
        if not note_id:
            return ToolResult(success=False, message="note_id is required")
        ok = await kb.delete_note(note_id)
        if not ok:
            return ToolResult(success=False, message=f"Note not found: {note_id}")
        return ToolResult(success=True, data={"deleted": note_id}, message=f"Deleted note {note_id}")


class _MemoryToolBase(Tool):
    domain = "knowledge"

    def __init__(self):
        super().__init__()
        self.memory_store: Optional[MemoryStore] = None

    def _store(self) -> MemoryStore:
        if self.memory_store is None:
            self.memory_store = MemoryStore()
        return self.memory_store


class MemorySetTool(_MemoryToolBase):
    name = "memory_set"
    description = "Store or update a persistent fact or user preference in NetRunner memory."
    risk_tier = RISK_WRITE_REVERSIBLE
    parameters_schema = {
        "key": "Memory key (e.g. 'staging_ip', 'preferred_editor')",
        "value": "JSON value (string, number, list, or dict) to remember",
    }

    async def execute(self, args: Dict) -> ToolResult:
        key = (args.get("key") or "").strip()
        if not key:
            return ToolResult(success=False, message="key is required")
        value = args.get("value")
        await self._store().set(key, value)
        return ToolResult(
            success=True,
            data={"key": key, "value": value},
            message=f"Remembered '{key}'",
        )


class MemoryGetTool(_MemoryToolBase):
    name = "memory_get"
    description = "Recall a specific memory key or list all stored persistent memories."
    risk_tier = RISK_READ_ONLY
    parameters_schema = {
        "key": "(optional) Specific key to look up. If omitted, returns all memories.",
    }

    async def execute(self, args: Dict) -> ToolResult:
        key = (args.get("key") or "").strip()
        store = self._store()
        if key:
            val = await store.get(key)
            if val is None:
                return ToolResult(success=False, message=f"No memory found for '{key}'")
            return ToolResult(success=True, data={"key": key, "value": val}, message=f"{key}: {val}")
        all_mem = await store.get_all()
        return ToolResult(
            success=True,
            data={"memories": all_mem, "count": len(all_mem)},
            message=f"Retrieved {len(all_mem)} memory item(s)",
        )


class MemoryDeleteTool(_MemoryToolBase):
    name = "memory_delete"
    description = "Forget (delete) a stored memory key."
    risk_tier = RISK_WRITE_REVERSIBLE
    parameters_schema = {
        "key": "Memory key to delete",
    }

    async def execute(self, args: Dict) -> ToolResult:
        key = (args.get("key") or "").strip()
        if not key:
            return ToolResult(success=False, message="key is required")
        await self._store().delete(key)
        return ToolResult(success=True, data={"deleted": key}, message=f"Forgot '{key}'")


ALL_KB_MEMORY_TOOLS = [
    KBCreateNoteTool(),
    KBSearchNotesTool(),
    KBGetNoteTool(),
    KBListNotesTool(),
    KBUpdateNoteTool(),
    KBDeleteNoteTool(),
    MemorySetTool(),
    MemoryGetTool(),
    MemoryDeleteTool(),
]
