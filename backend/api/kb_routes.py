"""
Knowledge Base routes.
"""
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from knowledge.kb import kb

router = APIRouter()


class NoteCreateRequest(BaseModel):
    title: str
    content: str
    tags: Optional[List[str]] = None
    project: Optional[str] = ""


class NoteUpdateRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[List[str]] = None
    project: Optional[str] = None


class ImportTextRequest(BaseModel):
    title: str
    text: str
    tags: Optional[List[str]] = None
    project: Optional[str] = ""


@router.get("/api/kb/notes")
async def kb_list_notes(project: str = "", tag: str = "", limit: int = 100):
    notes = await kb.list_notes(project=project, tag=tag, limit=limit)
    return {"notes": notes, "count": len(notes)}


@router.post("/api/kb/notes")
async def kb_create_note(req: NoteCreateRequest):
    note = await kb.create_note(
        title=req.title,
        content=req.content,
        tags=req.tags,
        project=req.project,
    )
    return note


@router.get("/api/kb/search")
async def kb_search(q: str, limit: int = 20):
    results = await kb.search_notes(q, limit=limit)
    return {"results": results, "count": len(results)}


@router.get("/api/kb/projects")
async def kb_projects():
    projects = await kb.list_projects()
    return {"projects": projects}


@router.get("/api/kb/notes/{note_id}")
async def kb_get_note(note_id: str):
    note = await kb.get_note(note_id=note_id)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@router.put("/api/kb/notes/{note_id}")
async def kb_update_note(note_id: str, req: NoteUpdateRequest):
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    note = await kb.update_note(note_id, **updates)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@router.delete("/api/kb/notes/{note_id}")
async def kb_delete_note(note_id: str):
    ok = await kb.delete_note(note_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Note not found")
    return {"status": "deleted", "id": note_id}


@router.get("/api/kb/notes/{note_id}/backlinks")
async def kb_backlinks(note_id: str):
    note = await kb.get_note(note_id=note_id)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    links = await kb.get_backlinks(note["slug"])
    return {"backlinks": links, "count": len(links)}


@router.post("/api/kb/import")
async def kb_import(req: ImportTextRequest):
    note = await kb.import_text(req.title, req.text, req.tags, req.project)
    return note
