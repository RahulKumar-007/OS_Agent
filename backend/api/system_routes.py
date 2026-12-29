"""
System Monitoring, Search Index, Settings, Permissions, Memory, Tools, Cache, Config, and Export routes.
"""
import io
import json
import os
import zipfile
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.deps import deps
from cache.cache import metadata_cache, search_cache
from database.models import get_db, set_setting
from knowledge.kb import kb
from scheduler.scheduler import scheduler_service
from tools.base import registry

router = APIRouter()


class LLMConfigUpdate(BaseModel):
    provider: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    fast_model: Optional[str] = None
    vision_model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None


class PermissionUpdate(BaseModel):
    allowed_paths: Optional[list] = None
    denied_paths: Optional[list] = None


class MemoryUpdate(BaseModel):
    key: str
    value: dict


class ToolToggleRequest(BaseModel):
    enabled: bool


# ─── LLM Settings ──────────────────────────────────────
@router.get("/api/settings/llm")
async def get_llm_settings():
    """Get current LLM configuration."""
    return deps.llm_client.get_config()


@router.put("/api/settings/llm")
async def update_llm_settings(config: LLMConfigUpdate):
    """Update LLM configuration at runtime and persist to config.yaml + SQLite."""
    updates = {k: v for k, v in config.model_dump().items() if v is not None}
    deps.llm_client.update_config(**updates)
    deps.llm_client.save_config()
    cfg = deps.llm_client.get_config()
    await set_setting("llm_config", cfg)
    return cfg


@router.get("/api/settings/llm/health")
async def llm_health():
    """Check LLM connection status."""
    return await deps.llm_client.health_check()


# ─── Permissions ────────────────────────────────────────
@router.get("/api/permissions")
async def get_permissions():
    """Get current permission configuration."""
    return deps.policy_engine.get_config()


@router.put("/api/permissions")
async def update_permissions(config: PermissionUpdate):
    """Update permission configuration and persist to config.yaml + SQLite."""
    if config.allowed_paths is not None:
        deps.policy_engine.allowed_paths = [
            deps.policy_engine._normalize_rule(p) for p in config.allowed_paths if str(p).strip()
        ]
    if config.denied_paths is not None:
        deps.policy_engine.denied_paths = [
            deps.policy_engine._normalize_rule(p) for p in config.denied_paths if str(p).strip()
        ]
    deps.policy_engine.save_config()
    await deps.policy_engine.sync_to_db()
    return deps.policy_engine.get_config()


# ─── Memory ────────────────────────────────────────────
@router.get("/api/memory")
async def get_memories():
    """Get all stored memories."""
    return await deps.memory_store.get_all()


@router.post("/api/memory")
async def set_memory(data: MemoryUpdate):
    """Set a memory value."""
    await deps.memory_store.set(data.key, data.value)
    return {"key": data.key, "status": "saved"}


@router.delete("/api/memory/{key}")
async def delete_memory(key: str):
    """Delete a memory."""
    await deps.memory_store.delete(key)
    return {"key": key, "status": "deleted"}


# ─── Tools ──────────────────────────────────────────────
@router.get("/api/tools")
async def list_tools(include_disabled: bool = True):
    """List all registered tools (with enabled status)."""
    return {"tools": registry.list_tools(include_disabled=include_disabled)}


@router.post("/api/tools/{tool_name}/toggle")
async def toggle_tool(tool_name: str, req: ToolToggleRequest):
    """Enable or disable a registered tool at runtime and persist disabled state."""
    ok = registry.enable(tool_name) if req.enabled else registry.disable(tool_name)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found")
    await set_setting("disabled_tools", sorted(registry._disabled))
    return {"tool": tool_name, "enabled": registry.is_enabled(tool_name)}


@router.get("/api/stats/summary")
async def stats_summary():
    """Lightweight summary stats for sidebar telemetry (replaces polling /api/tasks?limit=1000)."""
    memories = await deps.memory_store.get_all() if deps.memory_store else {}
    db = await get_db()
    try:
        cnt_cur = await db.execute("SELECT COUNT(*) FROM tasks")
        total = (await cnt_cur.fetchone())[0]
        last_cur = await db.execute("SELECT status FROM tasks ORDER BY created_at DESC LIMIT 1")
        last_row = await last_cur.fetchone()
        latest_status = last_row[0] if last_row else "idle"
    finally:
        await db.close()
    return {
        "tools_count": len(registry.list_tools(include_disabled=False)),
        "memory_count": len(memories or {}),
        "tasks_total": total,
        "latest_task_status": latest_status,
    }


# ─── System Monitoring ──────────────────────────────────
@router.get("/api/system/metrics")
async def system_metrics():
    tool = registry.get("system_metrics")
    if not tool:
        raise HTTPException(status_code=503, detail="system_metrics tool not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/system/processes")
async def system_processes(tree: bool = False, limit: int = 200):
    tool_name = "process_tree" if tree else "process_list"
    tool = registry.get(tool_name)
    if not tool:
        raise HTTPException(status_code=503, detail=f"{tool_name} tool not available")
    result = await tool.execute({"limit": limit})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/system/kill")
async def system_kill_process(pid: int, force: bool = False, confirmed: bool = False):
    if deps.policy_engine:
        pol = deps.policy_engine.validate_action("kill_process", [])
        if not pol.get("allowed", False):
            raise HTTPException(status_code=403, detail=pol.get("reason", "Policy denied kill_process"))
        if pol.get("requires_approval") and not confirmed:
            raise HTTPException(
                status_code=403,
                detail="Killing a process requires explicit confirmation (pass confirmed=true).",
            )
    tool = registry.get("kill_process")
    if not tool:
        raise HTTPException(status_code=503, detail="kill_process tool not available")
    result = await tool.execute({"pid": pid, "force": force})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/system/connections")
async def system_connections(kind: str = "inet", limit: int = 100):
    tool = registry.get("network_connections")
    if not tool:
        raise HTTPException(status_code=503, detail="network_connections tool not available")
    result = await tool.execute({"kind": kind, "limit": limit})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


# ─── Filesystem Search Index ────────────────────────────
@router.get("/api/index/status")
async def index_status():
    tool = registry.get("index_status")
    if not tool:
        raise HTTPException(status_code=503, detail="index_status tool not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/index/rebuild")
async def index_rebuild():
    tool = registry.get("rebuild_index")
    if not tool:
        raise HTTPException(status_code=503, detail="rebuild_index tool not available")
    result = await tool.execute({})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.get("/api/index/search")
async def index_search(q: str, limit: int = 50):
    tool = registry.get("indexed_search")
    if not tool:
        raise HTTPException(status_code=503, detail="indexed_search tool not available")
    result = await tool.execute({"query": q, "limit": limit})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


# ─── Cache / Performance ────────────────────────────────
@router.get("/api/cache/stats")
async def cache_stats():
    return {
        "metadata_cache": await metadata_cache.stats(),
        "search_cache": await search_cache.stats(),
    }


@router.delete("/api/cache/clear")
async def cache_clear():
    await metadata_cache.clear()
    await search_cache.clear()
    return {"status": "cleared"}


# ─── Config / Settings Management ───────────────────────
@router.get("/api/config/dotfiles")
async def config_list_dotfiles():
    home = os.path.expanduser("~")
    common = [
        ".bashrc", ".zshrc", ".profile", ".bash_profile", ".bash_aliases",
        ".vimrc", ".gitconfig", ".gitignore_global",
        ".tmux.conf", ".ssh/config", ".npmrc",
        ".config/git/config",
    ]
    result = []
    for f in common:
        full = os.path.join(home, f)
        if deps.policy_engine and not deps.policy_engine.validate(full, "read_file")["allowed"]:
            continue
        if os.path.exists(full):
            stat = os.stat(full)
            result.append({
                "path": full,
                "name": f,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
    config_dir = os.path.join(home, ".config")
    if os.path.isdir(config_dir) and (
        not deps.policy_engine or deps.policy_engine.validate(config_dir, "read_file")["allowed"]
    ):
        for item in sorted(os.listdir(config_dir))[:30]:
            full = os.path.join(config_dir, item)
            if deps.policy_engine and not deps.policy_engine.validate(full, "read_file")["allowed"]:
                continue
            if os.path.isdir(full):
                result.append({"path": full, "name": f".config/{item}", "is_dir": True})
    return {"dotfiles": result, "count": len(result)}


@router.get("/api/config/installed-packages")
async def config_installed_packages(manager: str = "pip"):
    tool = registry.get("package_manager")
    if not tool:
        raise HTTPException(status_code=503, detail="package_manager not available")
    result = await tool.execute({"manager": manager, "action": "list"})
    return {"manager": manager, "packages": result.data.get("stdout", "") if result.success else result.message}


@router.get("/api/config/env")
async def config_env_vars():
    safe_prefixes = (
        "PATH", "HOME", "USER", "SHELL", "LANG", "TERM",
        "XDG", "DISPLAY", "WAYLAND", "GTK", "QT", "DBUS",
        "PYTHON", "NODE", "NPM", "JAVA",
    )
    env = {k: v for k, v in os.environ.items() if any(k.startswith(p) for p in safe_prefixes)}
    return {"env": env, "count": len(env)}


# ─── Backup / Export ────────────────────────────────────
@router.get("/api/export")
async def export_backup(format: str = "zip"):
    """Export KB notes, task history, scheduled jobs, and memories as a zip or JSON bundle."""
    memories = await deps.memory_store.get_all()
    jobs = await scheduler_service.list_jobs()
    notes = await kb.list_notes(limit=1000)

    db = await get_db()
    try:
        cur = await db.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT 500")
        tasks = [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()

    bundle = {
        "exported_at": datetime.now().isoformat(),
        "memories": memories,
        "scheduler_jobs": jobs,
        "tasks": tasks,
        "notes_count": len(notes),
    }

    if format == "json":
        return bundle

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("aegis_backup.json", json.dumps(bundle, indent=2, default=str))
        for n in notes:
            fp = n.get("file_path")
            if fp and os.path.exists(fp):
                zf.write(fp, os.path.join("knowledge_base", f"{n['slug']}.md"))
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="aegis_backup.zip"'},
    )
