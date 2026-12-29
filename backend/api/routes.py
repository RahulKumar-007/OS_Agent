"""
API router aggregator for the Local Filesystem Agent.
Mounts all modular feature routers and re-exports init_dependencies.
"""
from fastapi import APIRouter

from api.background_routes import router as background_router
from api.chat_routes import router as chat_router
from api.deps import init_dependencies  # noqa: F401
from api.desktop_routes import router as desktop_router
from api.files_routes import router as files_router
from api.kb_routes import router as kb_router
from api.plugins_routes import router as plugins_router
from api.scheduler_routes import router as scheduler_router
from api.system_routes import router as system_router
from api.voice_routes import router as voice_router
from api.web_routes import router as web_router

router = APIRouter()
router.include_router(chat_router)
router.include_router(files_router)
router.include_router(system_router)
router.include_router(web_router)
router.include_router(desktop_router)
router.include_router(plugins_router)
router.include_router(scheduler_router)
router.include_router(kb_router)
router.include_router(voice_router)
router.include_router(background_router)
