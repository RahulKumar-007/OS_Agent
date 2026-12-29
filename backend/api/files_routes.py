"""
File Browser, Search, Extraction, Bookmarks, Preview, and File Operation routes.
"""
import base64
import mimetypes
import os
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import deps
from tools.base import registry

router = APIRouter()


class SearchRequest(BaseModel):
    path: str
    query: Optional[str] = ""
    fuzzy: Optional[bool] = False
    regex: Optional[bool] = False
    extensions: Optional[str] = ""
    min_size: Optional[str] = ""
    max_size: Optional[str] = ""
    modified_after: Optional[str] = ""
    modified_before: Optional[str] = ""
    created_after: Optional[str] = ""
    created_before: Optional[str] = ""
    owner: Optional[str] = ""
    include_hidden: Optional[bool] = False
    include_dirs: Optional[bool] = False
    recursive: Optional[bool] = True
    max_results: Optional[int] = 200


class ContentSearchRequest(BaseModel):
    path: str
    content_query: str
    extensions: Optional[str] = ""
    case_sensitive: Optional[bool] = False
    regex: Optional[bool] = False
    max_results: Optional[int] = 50
    recursive: Optional[bool] = True


class DocumentSearchRequest(BaseModel):
    path: str
    query: str
    extensions: Optional[str] = ""
    case_sensitive: Optional[bool] = False
    max_files: Optional[int] = 50
    max_results: Optional[int] = 30
    recursive: Optional[bool] = True
    context_chars: Optional[int] = 100
    max_pages: Optional[int] = 20
    ocr_language: Optional[str] = "eng"


class SemanticSearchRequest(BaseModel):
    path: str
    query: str
    extensions: Optional[str] = ""
    max_files: Optional[int] = 50
    max_results: Optional[int] = 30
    recursive: Optional[bool] = True


class CodeSearchRequest(BaseModel):
    path: str
    query: str
    language: Optional[str] = ""
    search_in: Optional[str] = "all"
    max_results: Optional[int] = 30
    recursive: Optional[bool] = True
    include_tests: Optional[bool] = True


class ExtractTextRequest(BaseModel):
    path: str
    max_pages: Optional[int] = 20
    ocr_language: Optional[str] = "eng"


class BatchExtractRequest(BaseModel):
    path: str
    recursive: Optional[bool] = True
    extensions: Optional[str] = ""
    max_files: Optional[int] = 50
    max_pages: Optional[int] = 20
    ocr_language: Optional[str] = "eng"


class FileOpRequest(BaseModel):
    path: str
    new_name: Optional[str] = None
    target: Optional[str] = None
    content: Optional[str] = ""
    sources: Optional[list] = None
    output: Optional[str] = None
    format: Optional[str] = ""
    action: Optional[str] = ""
    original_path: Optional[str] = ""
    dry_run: Optional[bool] = False
    confirmed: Optional[bool] = False


class BatchPathsRequest(BaseModel):
    paths: List[str]
    target: Optional[str] = None


class DeleteDupRequest(BaseModel):
    path: str
    extension: Optional[str] = None
    dry_run: Optional[bool] = True
    keep_newest: Optional[bool] = False


class OrganizeAIRequest(BaseModel):
    path: str
    categories: Optional[str] = ""
    dry_run: Optional[bool] = False
    prompt: Optional[str] = ""


def _require_tool(name: str):
    tool = registry.get(name)
    if not tool:
        raise HTTPException(status_code=503, detail=f"{name} tool not available")
    return tool


def _check_policy(action: str, paths: List[str]):
    if deps.policy_engine and paths:
        res = deps.policy_engine.validate_action(action, paths)
        if not res["allowed"]:
            raise HTTPException(status_code=403, detail=res["reason"])


@router.get("/api/browse")
async def browse_directory(
    path: str = "~",
    show_hidden: bool = False,
    sort_by: str = "type",
    sort_desc: bool = False,
):
    """Browse a directory — returns full entry list with metadata."""
    _check_policy("browse_directory", [path])
    tool = _require_tool("browse_directory")
    result = await tool.execute({
        "path": path,
        "show_hidden": show_hidden,
        "sort_by": sort_by,
        "sort_desc": sort_desc,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/browse/info")
async def directory_info(path: str, max_depth: int = 3):
    """Get summary info for a directory."""
    _check_policy("get_directory_info", [path])
    tool = _require_tool("get_directory_info")
    result = await tool.execute({"path": path, "max_depth": max_depth})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/browse/common-folders")
async def common_folders():
    """Get paths to common user directories."""
    tool = _require_tool("get_common_folders")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/search")
async def search_files(request: SearchRequest):
    """Advanced file search with filters."""
    _check_policy("advanced_search", [request.path])
    tool = _require_tool("advanced_search")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/search/content")
async def search_content(request: ContentSearchRequest):
    """Search for text content inside files."""
    _check_policy("search_by_content", [request.path])
    tool = _require_tool("search_by_content")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/search/documents")
async def search_documents(request: DocumentSearchRequest):
    """Search for text content inside documents (PDF, Office, images via OCR, code/text files)."""
    _check_policy("search_documents", [request.path])
    tool = _require_tool("search_documents")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/search/semantic")
async def search_semantic(request: SemanticSearchRequest):
    """Natural language semantic search across files and document content."""
    _check_policy("semantic_search", [request.path])
    tool = _require_tool("semantic_search")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/search/code")
async def search_code(request: CodeSearchRequest):
    """Search inside code repositories by function/class names and patterns."""
    _check_policy("search_code", [request.path])
    tool = _require_tool("search_code")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/extract/text")
async def extract_text(request: ExtractTextRequest):
    """Extract text from a single document (PDF, Office, image via OCR, code/text)."""
    _check_policy("extract_document_text", [request.path])
    tool = _require_tool("extract_document_text")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/extract/batch")
async def extract_batch(request: BatchExtractRequest):
    """Extract text from all supported documents in a directory."""
    _check_policy("batch_extract_text", [request.path])
    tool = _require_tool("batch_extract_text")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/bookmarks")
async def get_bookmarks():
    """Get bookmarked folders."""
    data = await deps.memory_store.get_all()
    return data.get("bookmarks", [])


@router.post("/api/bookmarks")
async def add_bookmark(path: str):
    """Bookmark a folder."""
    _check_policy("add_bookmark", [path])
    data = await deps.memory_store.get_all()
    bookmarks = data.get("bookmarks", [])
    expanded = os.path.expanduser(path)
    if expanded not in bookmarks:
        bookmarks.append(expanded)
        await deps.memory_store.set("bookmarks", bookmarks)
    return bookmarks


@router.delete("/api/bookmarks")
async def remove_bookmark(path: str):
    """Remove a bookmarked folder."""
    data = await deps.memory_store.get_all()
    bookmarks = data.get("bookmarks", [])
    expanded = os.path.expanduser(path)
    bookmarks = [b for b in bookmarks if b != expanded]
    await deps.memory_store.set("bookmarks", bookmarks)
    return bookmarks


@router.get("/api/recent-folders")
async def get_recent_folders():
    """Get recently visited folders."""
    data = await deps.memory_store.get_all()
    return data.get("recent_folders", [])


@router.post("/api/recent-folders")
async def add_recent_folder(path: str):
    """Record a recently visited folder."""
    _check_policy("add_recent_folder", [path])
    data = await deps.memory_store.get_all()
    recent = data.get("recent_folders", [])
    expanded = os.path.expanduser(path)
    recent = [r for r in recent if r != expanded]
    recent.insert(0, expanded)
    recent = recent[:20]
    await deps.memory_store.set("recent_folders", recent)
    return recent


@router.post("/api/open")
async def open_file(path: str):
    """Open a file with the system's default application."""
    _check_policy("open_file", [path])
    tool = _require_tool("open_file")
    result = await tool.execute({"path": path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "opened", "path": path, "message": result.message}


@router.get("/api/preview")
async def preview_file(path: str, max_lines: int = 200):
    """Preview text, documents (PDF/Office), images (inline thumbnail), or audio metadata."""
    expanded = os.path.expanduser(path)
    _check_policy("read_file", [expanded])

    if not os.path.exists(expanded) or os.path.isdir(expanded):
        return {"success": False, "message": f"Invalid file path: {expanded}", "data": {}}

    ext = os.path.splitext(expanded)[1].lower()
    size = os.path.getsize(expanded)

    # 1. Image inline preview (up to 5MB)
    IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
    if ext in IMAGE_EXTS:
        if size > 5 * 1024 * 1024:
            return {"success": False, "message": "Image too large for inline preview", "data": {"too_large": True, "size": size}}
        mime, _ = mimetypes.guess_type(expanded)
        mime = mime or "image/png"
        try:
            with open(expanded, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            return {
                "success": True,
                "data": {
                    "kind": "image",
                    "path": expanded,
                    "extension": ext,
                    "size": size,
                    "mime": mime,
                    "image_base64": b64,
                },
            }
        except Exception as e:
            return {"success": False, "message": str(e), "data": {}}

    # 2. Audio/video metadata preview
    MEDIA_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".mp4", ".mkv", ".webm"}
    if ext in MEDIA_EXTS:
        audio_tool = registry.get("audio_info")
        if audio_tool:
            res = await audio_tool.execute({"path": expanded})
            if res.success:
                return {
                    "success": True,
                    "data": {"kind": "media", "extension": ext, "size": size, **res.data},
                }

    # 3. Text & document preview (PDF, DOCX, XLSX, PPTX, code, text)
    tool = _require_tool("read_file_content")
    result = await tool.execute({"path": path, "max_lines": max_lines})
    if not result.success:
        return {"success": False, "message": result.message, "data": result.data}
    return {"success": True, "data": {"kind": "text", **result.data}}


@router.post("/api/fileop/create-file")
async def fileop_create_file(req: FileOpRequest):
    _check_policy("create_file", [req.path])
    tool = _require_tool("create_file")
    result = await tool.execute({"path": req.path, "content": req.content or ""})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/create-folder")
async def fileop_create_folder(req: FileOpRequest):
    _check_policy("create_directory", [req.path])
    tool = _require_tool("create_directory")
    result = await tool.execute({"path": req.path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/rename")
async def fileop_rename(req: FileOpRequest):
    _check_policy("rename_file", [req.path])
    tool = _require_tool("rename_file")
    result = await tool.execute({"path": req.path, "new_name": req.new_name})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/copy")
async def fileop_copy(req: FileOpRequest):
    _check_policy("copy_file", [p for p in [req.path, req.target] if p])
    tool = _require_tool("copy_file")
    result = await tool.execute({"source": req.path, "target": req.target})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/move")
async def fileop_move(req: FileOpRequest):
    _check_policy("move_file", [p for p in [req.path, req.target] if p])
    tool = _require_tool("move_file")
    result = await tool.execute({"source": req.path, "target": req.target})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/trash")
async def fileop_trash(req: FileOpRequest):
    _check_policy("delete_file", [req.path])
    tool = _require_tool("trash_file")
    result = await tool.execute({"path": req.path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/batch-trash")
async def fileop_batch_trash(req: BatchPathsRequest):
    """Move multiple selected files/folders to Trash."""
    _check_policy("delete_file", req.paths)
    tool = _require_tool("trash_file")
    trashed, errors = [], []
    for p in req.paths:
        res = await tool.execute({"path": p})
        if res.success:
            trashed.append(p)
        else:
            errors.append({"path": p, "error": res.message})
    return {"status": "ok", "trashed": len(trashed), "errors": errors, "message": f"Moved {len(trashed)} item(s) to Trash"}


@router.post("/api/fileop/batch-move-paths")
async def fileop_batch_move_paths(req: BatchPathsRequest):
    """Move an explicit list of selected paths to a target directory."""
    if not req.target:
        raise HTTPException(status_code=400, detail="target directory is required")
    _check_policy("move_file", req.paths + [req.target])
    tool = _require_tool("move_file")
    target_dir = os.path.expanduser(req.target)
    os.makedirs(target_dir, exist_ok=True)
    moved, errors = [], []
    for p in req.paths:
        dst = os.path.join(target_dir, os.path.basename(os.path.expanduser(p)))
        res = await tool.execute({"source": p, "target": dst})
        if res.success:
            moved.append(dst)
        else:
            errors.append({"path": p, "error": res.message})
    return {"status": "ok", "moved": len(moved), "errors": errors, "message": f"Moved {len(moved)} item(s) to {target_dir}"}


@router.post("/api/fileop/delete")
async def fileop_delete(req: FileOpRequest):
    if deps.policy_engine:
        pol = deps.policy_engine.validate_action("delete_file", [req.path])
        if not pol.get("allowed", False):
            raise HTTPException(status_code=403, detail=pol.get("reason", "Policy denied delete_file"))
        if pol.get("requires_approval") and not req.confirmed:
            raise HTTPException(
                status_code=403,
                detail="Permanent file deletion requires explicit confirmation (pass confirmed=true).",
            )
    tool = _require_tool("delete_file")
    result = await tool.execute({"path": req.path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/compress")
async def fileop_compress(req: FileOpRequest):
    sources = req.sources or [req.path]
    output = req.output or (sources[0] + ".zip")
    _check_policy("create_file", sources + [output])
    tool = _require_tool("compress_files")
    result = await tool.execute({
        "sources": sources,
        "output": output,
        "format": req.format,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.post("/api/fileop/extract")
async def fileop_extract(req: FileOpRequest):
    _check_policy("create_file", [p for p in [req.path, req.target] if p])
    tool = _require_tool("extract_archive")
    result = await tool.execute({
        "path": req.path,
        "output_dir": req.target or "",
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.get("/api/fileop/trash-list")
async def fileop_trash_list():
    tool = _require_tool("restore_from_trash")
    result = await tool.execute({"action": "list"})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"items": result.data, "message": result.message}


@router.post("/api/fileop/restore")
async def fileop_restore(req: FileOpRequest):
    target_restore = req.original_path or req.path
    if target_restore:
        _check_policy("move_file", [target_restore])
    tool = _require_tool("restore_from_trash")
    result = await tool.execute({"action": "restore", "original_path": req.original_path or req.path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message}


@router.post("/api/fileop/organize-by-extension")
async def fileop_organize_ext(req: FileOpRequest):
    _check_policy("move_file", [req.path])
    tool = _require_tool("organize_by_extension")
    result = await tool.execute({"path": req.path, "dry_run": req.dry_run})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.post("/api/fileop/organize-by-date")
async def fileop_organize_date(req: FileOpRequest):
    _check_policy("move_file", [req.path])
    tool = _require_tool("organize_by_date")
    result = await tool.execute({"path": req.path, "format": req.format or "month", "dry_run": req.dry_run})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.post("/api/fileop/batch-move")
async def fileop_batch_move(req: FileOpRequest):
    _check_policy("move_file", [p for p in [req.path, req.target] if p])
    tool = _require_tool("batch_move")
    result = await tool.execute({
        "source_dir": req.path,
        "target_dir": req.target or "",
        "pattern": req.action or "",
        "extensions": req.format or "",
        "recursive": False,
        "dry_run": req.dry_run,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.post("/api/fileop/delete-duplicates")
async def fileop_delete_duplicates(req: DeleteDupRequest):
    _check_policy("delete_file", [req.path])
    tool = _require_tool("delete_duplicates")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}


@router.post("/api/fileop/organize-by-ai")
async def fileop_organize_ai(req: OrganizeAIRequest):
    _check_policy("move_file", [req.path])
    tool = _require_tool("organize_by_ai")
    result = await tool.execute(req.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return {"status": "ok", "message": result.message, "data": result.data}
