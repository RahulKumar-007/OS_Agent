"""
Local Filesystem Agent — Main Application Entry Point.
"""

import asyncio
import os
import sys
from contextlib import asynccontextmanager

import yaml
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# Add backend to path for imports
sys.path.insert(0, os.path.dirname(__file__))

from api.routes import init_dependencies, router
from auth import (
    configure_auth,
    extract_token_from_request,
    get_api_token,
    is_auth_enabled,
    verify_token,
)
from database.models import get_setting, init_db
from llm.client import LLMClient
from memory.memory_store import MemoryStore
from permissions.policy import PolicyEngine
from tools.base import DiscoverToolsTool, registry
from tools.document_understanding_tools import ALL_DOCUMENT_UNDERSTANDING_TOOLS
from tools.duplicate_tools import ALL_DUPLICATE_TOOLS
from tools.exif_tools import ALL_EXIF_TOOLS
from tools.extraction_tools import ALL_EXTRACTION_TOOLS
from tools.file_tools import ALL_FILE_TOOLS
from tools.fileops_tools import ALL_FILEOPS_TOOLS
from tools.git_tools import ALL_GIT_TOOLS
from tools.image_understanding_tools import ALL_IMAGE_UNDERSTANDING_TOOLS
from tools.index_tools import ALL_INDEX_TOOLS
from tools.navigation_tools import ALL_NAVIGATION_TOOLS
from tools.search_tools import ALL_SEARCH_TOOLS
from tools.security_tools import ALL_SECURITY_TOOLS
from tools.system_tools import ALL_SYSTEM_TOOLS
from tools.terminal_tools import ALL_TERMINAL_TOOLS
from tools.web_tools import ALL_WEB_TOOLS
# Phase 2 tools
from tools.desktop_tools import ALL_DESKTOP_TOOLS
from tools.gui_tools import ALL_GUI_TOOLS
from tools.plugin_tools import ALL_PLUGIN_TOOLS
from tools.scheduler_tools import ALL_SCHEDULER_TOOLS
# Phase 3 tools
from tools.voice_tools import ALL_VOICE_TOOLS
from tools.kb_memory_tools import ALL_KB_MEMORY_TOOLS
from indexing.index_store import IndexStore
from indexing.indexer import IndexerService
# Phase 2 services
from scheduler.scheduler import scheduler_service
from knowledge.kb import init_kb_db
from desktop.atspi_bridge import close_atspi_bridge
from desktop.x11_input import CURSOR_SPEEDS, set_default_cursor_speed

# ─── Configuration ──────────────────────────────────────
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.yaml")


def load_config():
    """Load YAML configuration."""
    with open(CONFIG_PATH, "r") as f:
        return yaml.safe_load(f)


# ─── Lifespan ───────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup/shutdown lifecycle."""
    # ── Startup ──
    print("🚀 Starting NetRunner (Autonomous OS Intelligence)...")
    if is_auth_enabled():
        port = config.get("server", {}).get("port", 8000)
        host = config.get("server", {}).get("host", "127.0.0.1")
        if not os.environ.get("AEGIS_API_TOKEN"):
            print(f"🔑 Session API Token active. Open: http://{host}:{port}/#token={get_api_token()}")

    # Initialize database
    await init_db()
    try:
        from agent.background_runner import background_runner
        await background_runner.cleanup_stale_jobs()
    except Exception:
        pass
    print("✅ Database initialized")

    # Register all tools
    all_tools = (
        ALL_FILE_TOOLS
        + ALL_DUPLICATE_TOOLS
        + ALL_NAVIGATION_TOOLS
        + ALL_SEARCH_TOOLS
        + ALL_FILEOPS_TOOLS
        + ALL_EXTRACTION_TOOLS
        + ALL_DOCUMENT_UNDERSTANDING_TOOLS
        + ALL_IMAGE_UNDERSTANDING_TOOLS
        + ALL_SECURITY_TOOLS
        + ALL_GIT_TOOLS
        + ALL_TERMINAL_TOOLS
        + ALL_EXIF_TOOLS
        + ALL_SYSTEM_TOOLS
        + ALL_INDEX_TOOLS
        + ALL_WEB_TOOLS
        # Phase 2
        + ALL_DESKTOP_TOOLS
        + ALL_GUI_TOOLS
        + ALL_PLUGIN_TOOLS
        + ALL_SCHEDULER_TOOLS
        # Phase 3: Voice & Audio Intelligence
        + ALL_VOICE_TOOLS
        # Knowledge Base, Memory, & Tool Discovery
        + ALL_KB_MEMORY_TOOLS
        + [DiscoverToolsTool()]
    )
    for tool in all_tools:
        registry.register(tool)
    print(f"✅ Registered {len(registry._tools)} tools")

    # Restore persisted tool toggles
    saved_disabled = await get_setting("disabled_tools", default=[])
    if isinstance(saved_disabled, list):
        for tname in saved_disabled:
            registry.disable(tname)

    # Initialize LLM client (restore persisted UI overrides if present)
    llm_client = LLMClient(config_path=CONFIG_PATH)
    saved_llm = await get_setting("llm_config")
    if isinstance(saved_llm, dict) and saved_llm:
        llm_client.update_config(**{
            k: v for k, v in saved_llm.items()
            if v is not None or k in ("fast_model", "vision_model")
        })
    if llm_client._is_auto_model(llm_client.model):
        try:
            detected = await llm_client.resolve_active_model(force_refresh=True)
        except Exception:
            detected = None
        print(f"✅ LLM client ready ({llm_client.provider}: auto -> {detected or 'no model loaded'})")
    else:
        print(f"✅ LLM client ready ({llm_client.provider}: {llm_client.model})")

    # Inject LLM client into tools that need it
    semantic_tool = registry.get("semantic_search")
    if semantic_tool:
        semantic_tool.llm_client = llm_client
    organize_ai_tool = registry.get("organize_by_ai")
    if organize_ai_tool:
        organize_ai_tool.llm_client = llm_client

    # Document understanding tools
    for tool_name in [
        "summarize_document",
        "explain_document",
        "compare_documents",
        "find_similar_documents",
        "summarize_folder",
    ]:
        tool = registry.get(tool_name)
        if tool:
            tool.llm_client = llm_client

    # Image understanding tools
    for tool_name in ["describe_image", "search_images_by_description"]:
        tool = registry.get(tool_name)
        if tool:
            tool.llm_client = llm_client

    # Selective vision UI locator tool
    vision_tool = registry.get("vision_locate")
    if vision_tool:
        vision_tool.llm_client = llm_client

    # Restore Skydive desktop settings
    saved_desktop = await get_setting("desktop_settings")
    if isinstance(saved_desktop, dict) and saved_desktop.get("cursor_speed") in CURSOR_SPEEDS:
        set_default_cursor_speed(saved_desktop["cursor_speed"])

    # Initialize policy engine (and apply DB overrides if saved from UI)
    policy_engine = PolicyEngine(config_path=CONFIG_PATH)
    await policy_engine.load_from_db()
    print(
        f"✅ Policy engine loaded ({len(policy_engine.allowed_paths)} allowed, {len(policy_engine.denied_paths)} denied)"
    )

    # Initialize memory store
    memory_store = MemoryStore()
    for mem_tool_name in ("memory_set", "memory_get", "memory_delete"):
        mtool = registry.get(mem_tool_name, include_disabled=True)
        if mtool:
            mtool.memory_store = memory_store
    print("✅ Memory store ready")

    # ── Filesystem search index ──
    index_store = IndexStore()
    await index_store.init()
    indexer = IndexerService(index_store, policy_engine=policy_engine)

    # Bound default indexing roots to explicit user directories instead of walking all of ~
    candidate_roots = [
        os.path.expanduser(p)
        for p in (
            config.get("indexing", {}).get("roots")
            or ["~/Documents", "~/Downloads", "~/Desktop", "~/Projects"]
        )
    ]
    indexer.default_roots = [
        p for p in candidate_roots
        if os.path.isdir(p) and policy_engine.validate(p).get("allowed", True)
    ]

    indexed_search_tool = registry.get("indexed_search")
    if indexed_search_tool:
        indexed_search_tool.store = index_store
    rebuild_index_tool = registry.get("rebuild_index")
    if rebuild_index_tool:
        rebuild_index_tool.indexer = indexer
    index_status_tool = registry.get("index_status")
    if index_status_tool:
        index_status_tool.indexer = indexer
        index_status_tool.store = index_store

    # Only rebuild on startup if missing or stale (>24h), and never during test runs with AEGIS_SKIP_STARTUP_INDEX=1
    if os.environ.get("AEGIS_SKIP_STARTUP_INDEX") != "1" and indexer.default_roots:
        if await indexer.should_rebuild(max_age_seconds=86400):
            asyncio.create_task(indexer.build_index(indexer.default_roots))
            print(f"✅ Filesystem index building in background ({len(indexer.default_roots)} root(s))")
        else:
            print(f"✅ Filesystem index is warm ({len(indexer.default_roots)} root(s))")

    # Enable real-time incremental updates if 'watchdog' is installed
    loop = asyncio.get_event_loop()
    if os.environ.get("AEGIS_SKIP_STARTUP_INDEX") != "1" and indexer.default_roots:
        if indexer.start_watching(indexer.default_roots, loop):
            print("✅ Live filesystem watch enabled")
        else:
            print("⚠️  Live filesystem watch disabled (install 'watchdog' to enable)")

    # Wire up dependencies
    init_dependencies(llm_client, policy_engine, memory_store)

    # ── Phase 2: Knowledge Base ──
    await init_kb_db()
    print("✅ Knowledge Base initialized")

    # ── Phase 2: Scheduler ──
    await scheduler_service.start()
    print("✅ Task scheduler started")

    print("✅ All systems operational\n")

    yield

    # ── Shutdown ──
    scheduler_service.stop()
    close_atspi_bridge()
    indexer.cancel_build()
    indexer.stop_watching()
    await index_store.close()
    await llm_client.close()
    print("👋 Shutting down...")


# ─── App ────────────────────────────────────────────────
config = load_config()

app = FastAPI(
    title="Local Filesystem Agent",
    description="Natural language → Plan → Safe execution on files",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS for frontend
server_config = config.get("server", {})
configure_auth(enabled=server_config.get("auth_enabled", True))
app.add_middleware(
    CORSMiddleware,
    allow_origins=server_config.get("cors_origins", ["http://localhost:3000"]),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def api_token_auth_middleware(request: Request, call_next):
    """Require valid bearer token on /api/* endpoints when auth is enabled."""
    if (
        is_auth_enabled()
        and request.method != "OPTIONS"
        and request.url.path.startswith("/api/")
    ):
        token = extract_token_from_request(request)
        if not verify_token(token):
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized: missing or invalid API token"},
            )
    return await call_next(request)

import logging

# Configure structured logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("aegis")

# Include routes
app.include_router(router)

# Serve frontend assets directly so the desktop app runs from a single server
FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
_NO_CACHE_HEADERS = {"Cache-Control": "no-store, max-age=0"}
if os.path.isdir(FRONTEND_DIR):
    for sub in ("vendor", "assets"):
        sub_dir = os.path.join(FRONTEND_DIR, sub)
        if os.path.isdir(sub_dir):
            app.mount(f"/{sub}", StaticFiles(directory=sub_dir), name=f"frontend-{sub}")

    @app.get("/")
    async def serve_index():
        return FileResponse(os.path.join(FRONTEND_DIR, "index.html"), headers=_NO_CACHE_HEADERS)

    @app.get("/styles.css")
    async def serve_styles():
        return FileResponse(os.path.join(FRONTEND_DIR, "styles.css"), media_type="text/css", headers=_NO_CACHE_HEADERS)

    @app.get("/app.js")
    async def serve_app_js():
        return FileResponse(os.path.join(FRONTEND_DIR, "app.js"), media_type="application/javascript", headers=_NO_CACHE_HEADERS)

    @app.get("/alpine-components.js")
    async def serve_alpine_js():
        return FileResponse(os.path.join(FRONTEND_DIR, "alpine-components.js"), media_type="application/javascript", headers=_NO_CACHE_HEADERS)

    @app.get("/shared-client.js")
    async def serve_shared_client_js():
        return FileResponse(os.path.join(FRONTEND_DIR, "shared-client.js"), media_type="application/javascript", headers=_NO_CACHE_HEADERS)

    @app.get("/companion.html")
    async def serve_companion_html():
        return FileResponse(os.path.join(FRONTEND_DIR, "companion.html"), headers=_NO_CACHE_HEADERS)

    @app.get("/companion.css")
    async def serve_companion_css():
        return FileResponse(os.path.join(FRONTEND_DIR, "companion.css"), media_type="text/css", headers=_NO_CACHE_HEADERS)

    @app.get("/companion.js")
    async def serve_companion_js():
        return FileResponse(os.path.join(FRONTEND_DIR, "companion.js"), media_type="application/javascript", headers=_NO_CACHE_HEADERS)

    @app.get("/overlay.html")
    async def serve_overlay_html():
        return FileResponse(os.path.join(FRONTEND_DIR, "overlay.html"), headers=_NO_CACHE_HEADERS)

    @app.get("/overlay.css")
    async def serve_overlay_css():
        return FileResponse(os.path.join(FRONTEND_DIR, "overlay.css"), media_type="text/css", headers=_NO_CACHE_HEADERS)

    @app.get("/overlay.js")
    async def serve_overlay_js():
        return FileResponse(os.path.join(FRONTEND_DIR, "overlay.js"), media_type="application/javascript", headers=_NO_CACHE_HEADERS)


# Global Exception Handler (RFC 7807 problem details format)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception on {request.method} {request.url}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "type": "about:blank",
            "title": "Internal Server Error",
            "status": 500,
            "detail": str(exc),
            "instance": str(request.url.path),
        },
    )

# ─── Health check ───────────────────────────────────────
@app.get("/health")
async def health():
    return {"status": "healthy", "service": "Local Filesystem Agent (NetRunner)"}


if __name__ == "__main__":
    import uvicorn

    host = server_config.get("host", "127.0.0.1")
    port = server_config.get("port", 8000)
    enable_reload = os.environ.get("AEGIS_RELOAD", "").strip() in ("1", "true", "yes")

    # Configure reload to only watch Python source files when explicitly enabled
    run_kwargs = {
        "host": host,
        "port": port,
        "reload": enable_reload,
    }
    if enable_reload:
        run_kwargs["reload_includes"] = ["*.py"]
        run_kwargs["reload_excludes"] = ["**/data/**", "**/*.db*", "**/venv/**"]
    uvicorn.run("main:app", **run_kwargs)
