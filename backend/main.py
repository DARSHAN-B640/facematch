"""FastAPI application entry point for FaceMatch."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import get_settings
from routes.admin import (
    migrate_unassigned_folders_to_default_event,
    purge_expired_deleted_events,
    resume_pending_drive_jobs,
    router as admin_router,
    start_auto_sync_loop,
    stop_auto_sync_loop,
)
from routes.health import router as health_router
from routes.media import router as media_router
from routes.scan import router as scan_router
from services.db import db_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize database connection on startup, clean sessions, and resume active Drive jobs."""
    await db_manager.connect()
    await db_manager.cleanup_expired_sessions()
    await migrate_unassigned_folders_to_default_event()
    await purge_expired_deleted_events()
    await resume_pending_drive_jobs()
    start_auto_sync_loop()
    logger.info("FaceMatch backend started (DB: %s)", db_manager.backend_type)
    try:
        yield
    finally:
        await stop_auto_sync_loop()
        await db_manager.close()


settings = get_settings()

app = FastAPI(
    title="FaceMatch API",
    description="Facial recognition and anti-spoofing image discovery from Google Drive.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(scan_router)
app.include_router(admin_router)
app.include_router(media_router)

