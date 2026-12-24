"""Admin authentication, Google Drive indexing, manual uploads, and face management routes."""

import asyncio
import hashlib
import hmac
import logging
import secrets
import shutil
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

import httpx

from config import get_settings
from models.folder import (
    AdminAuthRequest,
    AdminAuthResponse,
    AdminScanRequest,
    AdminSelfieRequest,
    AutoSyncUpdateRequest,
    EventCreateRequest,
    FaceEmbeddingUpdate,
    GoogleOAuthCallbackRequest,
    IndexFolderRequest,
    IndexFolderResponse,
)
from models.scan import MatchResult, ScanSubmitResponse
from services.db import db_manager, to_object_id, utc_now
from services.face_recognition import (
    FaceMatcher,
    has_human_presence,
    inspect_drive_image_bytes,
)
from services.google_drive import GoogleDriveService, extract_folder_id
from services.liveness import verify_liveness
from utils.embeddings import decode_base64_image, validate_and_load_image
from utils.media_auth import sign_media_path

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])

# Keep strong references to background indexing tasks keyed by folder_id
_active_jobs: dict[str, asyncio.Task] = {}
_auto_sync_task: Optional[asyncio.Task] = None


async def _auto_sync_worker_loop() -> None:
    """Periodically trigger incremental Drive sync, purge expired 24h trash, and clean sessions."""
    ticks = 0
    while True:
        try:
            await asyncio.sleep(60)
            ticks += 1
            await purge_expired_deleted_events()
            if ticks % 15 == 0:
                await db_manager.cleanup_expired_sessions()
            now = utc_now()
            active_event_docs = await db_manager.db.events.find({}).to_list(length=None)
            soft_deleted_ids = {
                str(ev["_id"]) for ev in active_event_docs if ev.get("deleted_at")
            }
            docs = await db_manager.db.indexed_folders.find(
                {
                    "source_type": "google_drive",
                    "status": "complete",
                }
            ).to_list(length=None)
            for doc in docs:
                if doc.get("event_id") and str(doc.get("event_id")) in soft_deleted_ids:
                    continue
                interval_mins = int(doc.get("auto_sync_minutes") or 0)
                if interval_mins <= 0:
                    continue
                fid = str(doc["_id"])
                drive_id = doc.get("drive_folder_id")
                if not drive_id or fid in _active_jobs:
                    continue
                last_sync = doc.get("last_synced_at") or doc.get("completed_at") or doc.get("created_at")
                if last_sync and (now - last_sync) < timedelta(minutes=interval_mins):
                    continue
                logger.info("Auto-syncing Drive folder %s (%s, every %dm)", fid, drive_id, interval_mins)
                await db_manager.db.indexed_folders.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"status": "pending", "error_message": None}},
                )
                _schedule_drive_job(fid, drive_id)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Auto-sync loop error: %s", exc)


def start_auto_sync_loop() -> None:
    """Start the background auto-sync scheduler if not already running."""
    global _auto_sync_task
    if _auto_sync_task is None or _auto_sync_task.done():
        _auto_sync_task = asyncio.create_task(_auto_sync_worker_loop())


async def stop_auto_sync_loop() -> None:
    """Cancel the background auto-sync scheduler on shutdown."""
    global _auto_sync_task
    if _auto_sync_task is not None and not _auto_sync_task.done():
        _auto_sync_task.cancel()
        try:
            await _auto_sync_task
        except asyncio.CancelledError:
            pass
    _auto_sync_task = None


def _schedule_drive_job(folder_doc_id: str, drive_folder_id: str) -> None:
    """Cancel any prior job for folder_doc_id and schedule a fresh indexing task."""
    prev = _active_jobs.pop(folder_doc_id, None)
    if prev and not prev.done():
        prev.cancel()

    task = asyncio.create_task(_run_drive_indexing_job(folder_doc_id, drive_folder_id))
    _active_jobs[folder_doc_id] = task

    def _cleanup(done_task: asyncio.Task) -> None:
        if _active_jobs.get(folder_doc_id) is done_task:
            _active_jobs.pop(folder_doc_id, None)

    task.add_done_callback(_cleanup)


def _hash_session_token(raw_token: str) -> str:
    """Hash admin session tokens before DB storage so DB dumps do not grant sessions."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def require_admin(authorization: Optional[str] = Header(default=None)) -> dict:
    """Validate Bearer token from admin_sessions collection."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )

    token = authorization.removeprefix("Bearer ").strip()
    token_hash = _hash_session_token(token)
    session = await db_manager.db.admin_sessions.find_one({"session_token": token_hash})
    if not session or session.get("is_oauth_state") or session["expires_at"] < utc_now():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session is invalid or expired",
        )
    return session


def _validate_redirect_uri(redirect_uri: str) -> str:
    """Ensure the OAuth redirect_uri matches an allowed frontend origin."""
    parsed = urlparse(redirect_uri)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    settings = get_settings()
    allowed = {o.rstrip("/") for o in settings.allowed_origins}
    if origin not in allowed or not parsed.path.startswith("/admin"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Redirect URI origin '{origin}' is not allowed for Admin OAuth",
        )
    return redirect_uri


@router.get("/auth/config")
async def get_admin_auth_config() -> dict:
    """Return whether Google OAuth is enabled and whether passphrase login is disabled."""
    settings = get_settings()
    oauth_ready = bool(settings.google_client_id and settings.google_client_secret)
    return {
        "google_oauth_enabled": oauth_ready,
        "google_oauth_only": settings.admin_google_oauth_only,
    }


@router.get("/auth/google/start")
async def start_google_oauth(redirect_uri: str = Query(..., min_length=8)) -> dict:
    """Create a CSRF-protected Google OAuth 2.0 authorization URL for Admin login."""
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on the server",
        )

    safe_redirect = _validate_redirect_uri(redirect_uri.strip())
    state = secrets.token_urlsafe(24)
    now = utc_now()
    await db_manager.db.admin_sessions.insert_one(
        {
            "session_token": f"state:{state}",
            "is_oauth_state": True,
            "redirect_uri": safe_redirect,
            "created_at": now,
            "expires_at": now + timedelta(minutes=10),
        }
    )

    params = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": safe_redirect,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
            "access_type": "online",
        }
    )
    return {
        "auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        "state": state,
    }


@router.post("/auth/google/callback", response_model=AdminAuthResponse)
async def complete_google_oauth(payload: GoogleOAuthCallbackRequest) -> AdminAuthResponse:
    """Exchange Google authorization code, verify ID token, and enforce allowed admin emails."""
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on the server",
        )

    state_key = f"state:{payload.state}"
    state_doc = await db_manager.db.admin_sessions.find_one({"session_token": state_key})
    now = utc_now()
    if not state_doc or state_doc["expires_at"] < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state. Please try signing in again.",
        )

    # Single-use CSRF state
    await db_manager.db.admin_sessions.delete_one({"session_token": state_key})

    if state_doc.get("redirect_uri") != payload.redirect_uri:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth redirect_uri mismatch",
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        token_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": payload.code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": payload.redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    if token_resp.status_code != 200:
        logger.warning("Google token exchange failed: %s", token_resp.text)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google sign-in verification failed. Please try again.",
        )

    raw_id_token = token_resp.json().get("id_token")
    if not raw_id_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google did not return an ID token",
        )

    try:
        id_info = await asyncio.to_thread(
            google_id_token.verify_oauth2_token,
            raw_id_token,
            google_requests.Request(),
            settings.google_client_id,
        )
    except Exception as exc:
        logger.warning("Invalid Google ID token: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google ID token",
        ) from exc

    email = (id_info.get("email") or "").strip().lower()
    if not id_info.get("email_verified") or not email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google account email is not verified",
        )

    if not settings.admin_allowed_emails or email not in settings.admin_allowed_emails:
        await db_manager.db.audit_logs.insert_one(
            {
                "action": "admin_google_oauth_denied",
                "email": email,
                "created_at": now,
            }
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: {email} is not authorized as an administrator.",
        )

    session_token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(hours=settings.admin_session_ttl_hours)
    admin_profile = {
        "email": email,
        "name": id_info.get("name") or email,
        "picture": id_info.get("picture"),
    }

    await db_manager.db.admin_sessions.insert_one(
        {
            "session_token": _hash_session_token(session_token),
            "auth_method": "google_oauth",
            **admin_profile,
            "created_at": now,
            "expires_at": expires_at,
        }
    )
    return AdminAuthResponse(
        session_token=session_token,
        expires_at=expires_at,
        admin=admin_profile,
    )


@router.get("/me")
async def get_current_admin(admin: dict = Depends(require_admin)) -> dict:
    """Return profile metadata for the currently signed-in admin."""
    return {
        "email": admin.get("email"),
        "name": admin.get("name") or "Administrator",
        "picture": admin.get("picture"),
        "auth_method": admin.get("auth_method", "password"),
    }


@router.post("/logout")
async def logout_admin(admin: dict = Depends(require_admin)) -> dict:
    """Immediately revoke the current admin session token on the server."""
    await db_manager.db.admin_sessions.delete_one({"session_token": admin["session_token"]})
    return {"success": True}


@router.post("/authenticate", response_model=AdminAuthResponse)
async def authenticate_admin(payload: AdminAuthRequest) -> AdminAuthResponse:
    """Verify ADMIN_PASSWORD when Google OAuth-only mode is not active."""
    settings = get_settings()
    if settings.admin_google_oauth_only:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Passphrase login is disabled. Please sign in with Google.",
        )
    if not hmac.compare_digest(payload.password, settings.admin_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect admin password",
        )

    token = secrets.token_urlsafe(32)
    now = utc_now()
    expires_at = now + timedelta(hours=settings.admin_session_ttl_hours)

    await db_manager.db.admin_sessions.insert_one(
        {
            "session_token": _hash_session_token(token),
            "created_at": now,
            "expires_at": expires_at,
        }
    )
    return AdminAuthResponse(session_token=token, expires_at=expires_at)


async def migrate_unassigned_folders_to_default_event() -> None:
    """Ensure every event has a share_token and wrap any orphaned folders in a starter Event."""
    existing_events_docs = await db_manager.db.events.find({}).to_list(length=None)
    for ev in existing_events_docs:
        if not ev.get("share_token"):
            await db_manager.db.events.update_one(
                {"_id": ev["_id"]},
                {"$set": {"share_token": secrets.token_urlsafe(16)}},
            )
    if existing_events_docs:
        return
    unassigned_folders = await db_manager.db.indexed_folders.find({}).to_list(length=None)
    if not unassigned_folders:
        return

    first = unassigned_folders[0]
    event_name = first.get("drive_folder_name") or "Imported Event Archive"
    created_dt = first.get("created_at") or utc_now()
    event_date = created_dt.strftime("%Y-%m-%d") if hasattr(created_dt, "strftime") else utc_now().strftime("%Y-%m-%d")

    ev_res = await db_manager.db.events.insert_one(
        {
            "name": event_name,
            "event_date": event_date,
            "creator_name": "Admin",
            "share_token": secrets.token_urlsafe(16),
            "created_at": created_dt,
            "admin_session_id": "migrated",
        }
    )
    event_id = str(ev_res.inserted_id)
    for folder in unassigned_folders:
        if not folder.get("event_id"):
            await db_manager.db.indexed_folders.update_one(
                {"_id": folder["_id"]},
                {"$set": {"event_id": event_id}},
            )
    all_faces = await db_manager.db.face_embeddings.find({}, {"event_id": 1}).to_list(length=None)
    for face in all_faces:
        if not face.get("event_id"):
            await db_manager.db.face_embeddings.update_one(
                {"_id": face["_id"]},
                {"$set": {"event_id": event_id}},
            )
    logger.info("Migrated %d existing folder(s) into Event '%s' (%s)", len(unassigned_folders), event_name, event_id)


@router.post("/events")
async def create_event(
    payload: EventCreateRequest, admin: dict = Depends(require_admin)
) -> dict:
    """Create a new Event container (name, date, creator_name)."""
    now = utc_now()
    share_token = secrets.token_urlsafe(16)
    res = await db_manager.db.events.insert_one(
        {
            "name": payload.name.strip(),
            "event_date": payload.event_date.strip(),
            "creator_name": payload.creator_name.strip(),
            "share_token": share_token,
            "created_at": now,
            "admin_session_id": admin["session_token"][:12],
        }
    )
    event_id = str(res.inserted_id)
    return {
        "event": {
            "id": event_id,
            "name": payload.name.strip(),
            "event_date": payload.event_date.strip(),
            "creator_name": payload.creator_name.strip(),
            "share_token": share_token,
            "sources_count": 0,
            "image_count": 0,
            "face_count": 0,
            "processing_queue": 0,
            "created_at": now,
        }
    }


@router.get("/events")
async def list_events(_admin: dict = Depends(require_admin)) -> dict:
    """List active Events and soft-deleted Events inside the 24-hour restore window."""
    await purge_expired_deleted_events()
    now = utc_now()
    event_docs = await db_manager.db.events.find({}).sort("created_at", -1).to_list(length=None)
    folder_docs = await db_manager.db.indexed_folders.find({}).to_list(length=None)

    by_event: dict[str, dict[str, int]] = {}
    for folder in folder_docs:
        ev_id = str(folder.get("event_id") or "")
        bucket = by_event.setdefault(
            ev_id,
            {
                "sources_count": 0,
                "image_count": 0,
                "face_count": 0,
                "no_face_count": 0,
                "processing_queue": 0,
            },
        )
        bucket["sources_count"] += 1
        bucket["image_count"] += int(folder.get("image_count", 0))
        bucket["face_count"] += int(folder.get("face_count", 0))
        bucket["no_face_count"] += int(folder.get("no_face_count", 0))
        if folder.get("status") in ("pending", "indexing"):
            bucket["processing_queue"] += 1

    events = []
    deleted_events = []
    total_images = 0
    total_faces = 0
    total_no_face = 0
    processing_queue = 0
    for ev in event_docs:
        eid = str(ev["_id"])
        share_token = ev.get("share_token")
        if not share_token:
            share_token = secrets.token_urlsafe(16)
            await db_manager.db.events.update_one(
                {"_id": ev["_id"]},
                {"$set": {"share_token": share_token}},
            )
        counts = by_event.get(
            eid,
            {
                "sources_count": 0,
                "image_count": 0,
                "face_count": 0,
                "no_face_count": 0,
                "processing_queue": 0,
            },
        )
        base_item = {
            "id": eid,
            "name": ev.get("name", "Untitled Event"),
            "event_date": ev.get("event_date", ""),
            "creator_name": ev.get("creator_name", "Admin"),
            "share_token": share_token,
            "created_at": ev.get("created_at"),
            **counts,
        }
        if ev.get("deleted_at"):
            purge_after = ev.get("purge_after")
            remaining_seconds = (
                max(0, int((purge_after - now).total_seconds())) if purge_after else 0
            )
            deleted_events.append(
                {
                    **base_item,
                    "deleted_at": ev.get("deleted_at"),
                    "purge_after": purge_after,
                    "remaining_seconds": remaining_seconds,
                }
            )
        else:
            total_images += counts["image_count"]
            total_faces += counts["face_count"]
            total_no_face += counts["no_face_count"]
            processing_queue += counts["processing_queue"]
            events.append(base_item)

    return {
        "events": events,
        "deleted_events": deleted_events,
        "stats": {
            "total_events": len(events),
            "total_images": total_images,
            "total_faces": total_faces,
            "total_no_face": total_no_face,
            "processing_queue": processing_queue,
        },
    }


async def _permanently_purge_event(event_id: str) -> int:
    """Permanently delete an Event and all its folders, face embeddings, and cached media."""
    ev_del = await db_manager.db.events.delete_one({"_id": to_object_id(event_id)})
    event_folders = await db_manager.db.indexed_folders.find({"event_id": event_id}).to_list(
        length=None
    )
    media_root = get_settings().media_dir
    for folder in event_folders:
        fid = str(folder["_id"])
        active_task = _active_jobs.pop(fid, None)
        if active_task and not active_task.done():
            active_task.cancel()
        media_folder = media_root / fid
        if media_folder.exists():
            shutil.rmtree(media_folder, ignore_errors=True)

    await db_manager.db.indexed_folders.delete_many({"event_id": event_id})
    faces_del = await db_manager.db.face_embeddings.delete_many({"event_id": event_id})
    await db_manager.db.no_face_photos.delete_many({"event_id": event_id})
    if ev_del.deleted_count == 0 and not event_folders and faces_del.deleted_count == 0:
        return -1
    return faces_del.deleted_count


async def purge_expired_deleted_events() -> int:
    """Permanently erase any soft-deleted Events whose 24-hour restore window has expired."""
    now = utc_now()
    event_docs = await db_manager.db.events.find({}).to_list(length=None)
    purged = 0
    for ev in event_docs:
        if ev.get("deleted_at") and ev.get("purge_after") and ev["purge_after"] <= now:
            eid = str(ev["_id"])
            await _permanently_purge_event(eid)
            purged += 1
            logger.info("Auto-purged expired event %s (%s) after 24h trash window", eid, ev.get("name"))
    return purged


@router.delete("/events/{event_id}")
async def delete_event(
    event_id: str,
    permanent: bool = Query(default=False),
    _admin: dict = Depends(require_admin),
) -> dict:
    """
    Soft-delete an Event into a 24-hour restore bin (`permanent=false`),
    or wipe it permanently forever (`permanent=true`).
    """
    query_id = to_object_id(event_id)
    ev = await db_manager.db.events.find_one({"_id": query_id})
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    if permanent:
        deleted_faces = await _permanently_purge_event(event_id)
        return {"success": True, "soft_deleted": False, "deleted_faces": max(0, deleted_faces)}

    now = utc_now()
    purge_after = now + timedelta(hours=24)

    # Cancel active Drive indexing jobs while in Trash
    event_folders = await db_manager.db.indexed_folders.find({"event_id": event_id}).to_list(
        length=None
    )
    for folder in event_folders:
        fid = str(folder["_id"])
        active_task = _active_jobs.pop(fid, None)
        if active_task and not active_task.done():
            active_task.cancel()

    await db_manager.db.events.update_one(
        {"_id": query_id},
        {"$set": {"deleted_at": now, "purge_after": purge_after}},
    )
    return {
        "success": True,
        "soft_deleted": True,
        "deleted_at": now,
        "purge_after": purge_after,
    }


@router.post("/events/{event_id}/restore")
async def restore_event(event_id: str, _admin: dict = Depends(require_admin)) -> dict:
    """Restore a soft-deleted Event within its 24-hour recovery window."""
    query_id = to_object_id(event_id)
    ev = await db_manager.db.events.find_one({"_id": query_id})
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    if not ev.get("deleted_at"):
        return {"success": True, "restored": True}

    now = utc_now()
    if ev.get("purge_after") and ev["purge_after"] <= now:
        await _permanently_purge_event(event_id)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="24-hour restore window has expired; this event was permanently deleted.",
        )

    await db_manager.db.events.update_one(
        {"_id": query_id},
        {"$set": {"deleted_at": None, "purge_after": None}},
    )
    return {"success": True, "restored": True}


async def resume_pending_drive_jobs() -> None:
    """Resume any Google Drive folders left in pending/indexing state on startup."""
    event_docs = await db_manager.db.events.find({}).to_list(length=None)
    soft_deleted_ids = {str(ev["_id"]) for ev in event_docs if ev.get("deleted_at")}
    pending = await db_manager.db.indexed_folders.find(
        {"source_type": "google_drive", "status": {"$in": ["pending", "indexing"]}}
    ).to_list(length=None)
    for doc in pending:
        if doc.get("event_id") and str(doc.get("event_id")) in soft_deleted_ids:
            continue
        fid = str(doc["_id"])
        drive_id = doc.get("drive_folder_id")
        if drive_id and fid not in _active_jobs:
            logger.info("Resuming interrupted Drive indexing job %s (%s)", fid, drive_id)
            _schedule_drive_job(fid, drive_id)


async def _run_drive_indexing_job(
    folder_doc_id: str, drive_folder_id: str, event_id: Optional[str] = None
) -> None:
    """Background task to recursively crawl Google Drive folders & batch-index faces fast."""
    drive_service = GoogleDriveService()
    query_id = to_object_id(folder_doc_id)

    try:
        folder_doc = await db_manager.db.indexed_folders.find_one({"_id": query_id})
        if event_id is None and folder_doc:
            event_id = folder_doc.get("event_id")

        folder_info = await drive_service.get_folder_info(drive_folder_id)
        drive_folder_name = folder_info["folder_name"]

        # Preserve progress & 0-face checked files for fast non-destructive Sync New
        existing_faces_docs = await db_manager.db.face_embeddings.find(
            {"folder_id": folder_doc_id}, {"drive_file_id": 1}
        ).to_list(length=None)
        scanned_file_ids: set[str] = set(folder_doc.get("scanned_file_ids") or []) if folder_doc else set()
        already_indexed_ids = {
            d["drive_file_id"] for d in existing_faces_docs if d.get("drive_file_id")
        } | scanned_file_ids
        total_faces = len(existing_faces_docs)
        total_no_face = await db_manager.db.no_face_photos.count_documents(
            {"folder_id": folder_doc_id}
        )

        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {
                "$set": {
                    "status": "indexing",
                    "drive_folder_name": drive_folder_name,
                    "subfolders_count": 1,
                    "face_count": total_faces,
                    "no_face_count": total_no_face,
                }
            },
        )

        async def on_discovery_progress(subfolders_seen: int, imgs_seen: int) -> None:
            await db_manager.db.indexed_folders.update_one(
                {"_id": query_id},
                {
                    "$set": {
                        "subfolders_count": subfolders_seen,
                        "image_count": imgs_seen,
                    }
                },
            )

        image_files = await drive_service.list_folder_images(
            drive_folder_id,
            root_name=drive_folder_name,
            on_progress=on_discovery_progress,
        )
        total_images = len(image_files)

        remaining_files = [
            img for img in image_files if img.file_id not in already_indexed_ids
        ]
        processed_images = total_images - len(remaining_files)

        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {
                "$set": {
                    "image_count": total_images,
                    "processed_images": processed_images,
                }
            },
        )

        batch_size = 48
        semaphore = asyncio.Semaphore(32)
        limits = httpx.Limits(max_connections=45, max_keepalive_connections=32)

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, limits=limits) as client:
            for start in range(0, len(remaining_files), batch_size):
                still_exists = await db_manager.db.indexed_folders.find_one({"_id": query_id})
                if not still_exists:
                    logger.info("Stopping indexing job for deleted folder %s", folder_doc_id)
                    return

                batch = remaining_files[start : start + batch_size]

                async def process_one(img_file):
                    async with semaphore:
                        try:
                            raw_bytes = await drive_service.download_image_bytes(
                                img_file, client=client, prefer_fast=True
                            )
                            sub_url = (
                                f"https://drive.google.com/drive/folders/{img_file.folder_id}"
                                if img_file.folder_id
                                else folder_info["folder_url"]
                            )
                            docs, is_pure_decor = await asyncio.to_thread(
                                inspect_drive_image_bytes,
                                image_bytes=raw_bytes,
                                folder_id=folder_doc_id,
                                image_url=img_file.web_view_link,
                                image_filename=img_file.name,
                                drive_folder_name=img_file.folder_path or drive_folder_name,
                                drive_folder_url=sub_url,
                                drive_file_id=img_file.file_id,
                                preview_lh3_url=img_file.preview_lh3_url,
                                event_id=event_id,
                            )
                            return img_file, True, docs, is_pure_decor
                        except Exception as exc:
                            logger.warning("Failed processing Drive image %s: %s", img_file.name, exc)
                            return img_file, False, [], False

                batch_results = await asyncio.gather(*(process_one(img) for img in batch))
                docs_to_insert = [doc for _, _, docs, _ in batch_results for doc in docs]
                no_face_to_insert = []
                batch_time = utc_now()
                for img_file, ok, docs, is_pure_decor in batch_results:
                    if ok and img_file.file_id:
                        scanned_file_ids.add(img_file.file_id)
                        if not docs and is_pure_decor:
                            sub_url = (
                                f"https://drive.google.com/drive/folders/{img_file.folder_id}"
                                if img_file.folder_id
                                else folder_info["folder_url"]
                            )
                            folder_display = img_file.folder_path or drive_folder_name
                            no_face_to_insert.append(
                                {
                                    "folder_id": folder_doc_id,
                                    "event_id": str(event_id) if event_id else None,
                                    "source_type": "google_drive",
                                    "image_url": img_file.web_view_link,
                                    "image_filename": img_file.name,
                                    "drive_file_id": img_file.file_id,
                                    "drive_folder_name": folder_display,
                                    "drive_folder_url": sub_url,
                                    "drive_location": f"{folder_display} / {img_file.name}",
                                    "preview_lh3_url": img_file.preview_lh3_url
                                    or f"https://lh3.googleusercontent.com/d/{img_file.file_id}=s1200",
                                    "indexed_at": batch_time,
                                }
                            )
                if docs_to_insert:
                    await db_manager.db.face_embeddings.insert_many(docs_to_insert)
                    total_faces += len(docs_to_insert)
                if no_face_to_insert:
                    await db_manager.db.no_face_photos.insert_many(no_face_to_insert)
                    total_no_face += len(no_face_to_insert)

                processed_images += len(batch)
                await db_manager.db.indexed_folders.update_one(
                    {"_id": query_id},
                    {
                        "$set": {
                            "processed_images": processed_images,
                            "face_count": total_faces,
                            "no_face_count": total_no_face,
                            "scanned_file_ids": list(scanned_file_ids),
                        }
                    },
                )

        now_complete = utc_now()
        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {
                "$set": {
                    "status": "complete",
                    "image_count": total_images,
                    "processed_images": total_images,
                    "face_count": total_faces,
                    "no_face_count": total_no_face,
                    "scanned_file_ids": list(scanned_file_ids),
                    "completed_at": now_complete,
                    "last_synced_at": now_complete,
                }
            },
        )
        logger.info(
            "Drive indexing complete for %s: %d images, %d faces",
            drive_folder_id,
            total_images,
            total_faces,
        )
    except asyncio.CancelledError:
        logger.info("Drive indexing cancelled for folder %s", folder_doc_id)
        raise
    except Exception as exc:
        logger.exception("Drive indexing failed for %s: %s", drive_folder_id, exc)
        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {"$set": {"status": "error", "error_message": str(exc)}},
        )


@router.post("/index-folder", response_model=IndexFolderResponse)
async def index_drive_folder(
    payload: IndexFolderRequest, admin: dict = Depends(require_admin)
) -> IndexFolderResponse:
    """Queue a public Google Drive folder for background face indexing."""
    try:
        drive_folder_id = extract_folder_id(payload.drive_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    res = await db_manager.db.indexed_folders.insert_one(
        {
            "event_id": payload.event_id,
            "source_type": "google_drive",
            "drive_url": payload.drive_url.strip(),
            "drive_folder_id": drive_folder_id,
            "status": "pending",
            "image_count": 0,
            "face_count": 0,
            "error_message": None,
            "created_at": utc_now(),
            "admin_session_id": admin["session_token"][:12],
        }
    )
    job_id = str(res.inserted_id)
    _schedule_drive_job(job_id, drive_folder_id)

    return IndexFolderResponse(job_id=job_id, status="queued")


@router.get("/folders")
async def list_folders(
    event_id: Optional[str] = None, _admin: dict = Depends(require_admin)
) -> dict:
    """Return indexed sources/folders (optionally filtered by event_id) and aggregate stats."""
    query = {"event_id": event_id} if event_id else {}
    docs = await db_manager.db.indexed_folders.find(query).sort("created_at", -1).to_list(length=None)
    folders = []
    total_images = 0
    total_faces = 0
    total_no_face = 0
    processing_queue = 0

    for doc in docs:
        img_count = int(doc.get("image_count", 0))
        face_count = int(doc.get("face_count", 0))
        no_face_count = int(doc.get("no_face_count", 0))
        st = doc.get("status", "pending")
        total_images += img_count
        total_faces += face_count
        total_no_face += no_face_count
        if st in ("pending", "indexing"):
            processing_queue += 1

        folders.append(
            {
                "id": str(doc["_id"]),
                "source_type": doc.get("source_type", "google_drive"),
                "drive_url": doc.get("drive_url"),
                "drive_folder_id": doc.get("drive_folder_id"),
                "drive_folder_name": doc.get("drive_folder_name"),
                "status": st,
                "image_count": img_count,
                "processed_images": int(doc.get("processed_images", img_count if st == "complete" else 0)),
                "subfolders_count": int(doc.get("subfolders_count", 1)),
                "face_count": face_count,
                "no_face_count": no_face_count,
                "auto_sync_minutes": int(doc.get("auto_sync_minutes") or 0),
                "last_synced_at": doc.get("last_synced_at"),
                "error_message": doc.get("error_message"),
                "created_at": doc.get("created_at"),
            }
        )

    return {
        "folders": folders,
        "stats": {
            "total_folders": len(folders),
            "total_images": total_images,
            "total_faces": total_faces,
            "total_no_face": total_no_face,
            "processing_queue": processing_queue,
        },
    }


@router.delete("/folders/{folder_id}")
async def delete_folder(folder_id: str, _admin: dict = Depends(require_admin)) -> dict:
    """Cancel any active job, delete folder record, and remove all stored face embeddings."""
    active_task = _active_jobs.pop(folder_id, None)
    if active_task and not active_task.done():
        active_task.cancel()

    query_id = to_object_id(folder_id)
    folder_del = await db_manager.db.indexed_folders.delete_one({"_id": query_id})
    if folder_del.deleted_count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")

    faces_del = await db_manager.db.face_embeddings.delete_many({"folder_id": folder_id})
    await db_manager.db.no_face_photos.delete_many({"folder_id": folder_id})
    media_folder = get_settings().media_dir / str(folder_id)
    if media_folder.exists():
        shutil.rmtree(media_folder, ignore_errors=True)
    return {"success": True, "deleted_faces": faces_del.deleted_count}


@router.post("/folders/{folder_id}/reindex", response_model=IndexFolderResponse)
async def reindex_folder(
    folder_id: str,
    mode: Literal["sync_new", "full"] = Query(default="sync_new"),
    _admin: dict = Depends(require_admin),
) -> IndexFolderResponse:
    """
    Sync newly added photos from Google Drive without wiping live matches (`mode=sync_new`),
    or wipe and rebuild from scratch (`mode=full`).
    """
    query_id = to_object_id(folder_id)
    doc = await db_manager.db.indexed_folders.find_one({"_id": query_id})
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    if doc.get("source_type") != "google_drive" or not doc.get("drive_folder_id"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only Google Drive folders can be re-indexed",
        )

    existing_job = _active_jobs.get(folder_id)
    if existing_job and not existing_job.done():
        return IndexFolderResponse(job_id=folder_id, status="indexing")

    if mode == "full":
        await db_manager.db.face_embeddings.delete_many({"folder_id": folder_id})
        await db_manager.db.no_face_photos.delete_many({"folder_id": folder_id})
        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {
                "$set": {
                    "status": "pending",
                    "image_count": 0,
                    "processed_images": 0,
                    "face_count": 0,
                    "no_face_count": 0,
                    "scanned_file_ids": [],
                    "error_message": None,
                }
            },
        )
    else:
        await db_manager.db.indexed_folders.update_one(
            {"_id": query_id},
            {"$set": {"status": "pending", "error_message": None}},
        )

    _schedule_drive_job(folder_id, doc["drive_folder_id"])
    return IndexFolderResponse(job_id=folder_id, status="queued")


@router.patch("/folders/{folder_id}/auto-sync")
async def update_folder_auto_sync(
    folder_id: str,
    payload: AutoSyncUpdateRequest,
    _admin: dict = Depends(require_admin),
) -> dict:
    """Configure periodic background Sync New interval (0 disables auto-sync)."""
    query_id = to_object_id(folder_id)
    doc = await db_manager.db.indexed_folders.find_one({"_id": query_id})
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    if doc.get("source_type") != "google_drive":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Auto-sync is only available for Google Drive folders",
        )

    await db_manager.db.indexed_folders.update_one(
        {"_id": query_id},
        {"$set": {"auto_sync_minutes": payload.auto_sync_minutes}},
    )
    return {"folder_id": folder_id, "auto_sync_minutes": payload.auto_sync_minutes}


@router.post("/index-image")
async def index_manual_image(
    file: UploadFile = File(...),
    label: Optional[str] = Form(default=None),
    event_id: Optional[str] = Form(default=None),
    admin: dict = Depends(require_admin),
) -> dict:
    """Upload a static image file, detect faces, and store embeddings."""
    raw_bytes = await file.read()
    try:
        image_rgb = validate_and_load_image(raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    filename = file.filename or "uploaded_face.jpg"
    folder_res = await db_manager.db.indexed_folders.insert_one(
        {
            "event_id": event_id,
            "source_type": "manual_upload",
            "drive_url": None,
            "drive_folder_id": label or filename,
            "status": "indexing",
            "image_count": 1,
            "face_count": 0,
            "error_message": None,
            "created_at": utc_now(),
            "admin_session_id": admin["session_token"][:12],
        }
    )
    folder_id = str(folder_res.inserted_id)

    matcher = FaceMatcher()
    faces_found = await matcher.index_image_array(
        image_rgb=image_rgb,
        folder_id=folder_id,
        image_url=f"manual://{folder_id}/{filename}",
        image_filename=filename,
        source_type="manual_upload",
        label=label,
        event_id=event_id,
    )

    if faces_found == 0:
        await db_manager.db.indexed_folders.delete_one({"_id": to_object_id(folder_id)})
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No faces detected in uploaded image",
        )

    await db_manager.db.indexed_folders.update_one(
        {"_id": to_object_id(folder_id)},
        {"$set": {"status": "complete", "face_count": faces_found}},
    )

    return {
        "success": True,
        "folder_id": folder_id,
        "faces_found": faces_found,
        "embeddings_stored": faces_found,
    }


@router.post("/index-selfie")
async def index_admin_selfie(
    payload: AdminSelfieRequest, admin: dict = Depends(require_admin)
) -> dict:
    """Capture an admin live selfie, optionally verify liveness, and store embeddings."""
    liveness_verified: Optional[bool] = None

    if payload.check_liveness:
        frames_input = payload.video_frames or []
        if len(frames_input) < 2:
            await db_manager.db.audit_logs.insert_one(
                {
                    "action": "admin_selfie_liveness",
                    "passed": False,
                    "reason": "Insufficient frames for admin liveness verification",
                    "admin_session_id": admin["session_token"][:12],
                    "created_at": utc_now(),
                }
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Admin liveness verification requires video frames for blink test",
            )

        try:
            frames_rgb = [decode_base64_image(f) for f in frames_input]
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        liveness_result = verify_liveness(frames_rgb, challenge_type="blink")
        liveness_verified = bool(liveness_result["liveness_passed"])
        await db_manager.db.audit_logs.insert_one(
            {
                "action": "admin_selfie_liveness",
                "passed": liveness_verified,
                "reason": liveness_result.get("reason"),
                "admin_session_id": admin["session_token"][:12],
                "created_at": utc_now(),
            }
        )
        if not liveness_verified:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=liveness_result.get("reason", "Admin liveness verification failed"),
            )

    try:
        selfie_rgb = decode_base64_image(payload.selfie_image)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    label = payload.label or f"Admin Selfie {utc_now().strftime('%Y-%m-%d %H:%M')}"
    folder_res = await db_manager.db.indexed_folders.insert_one(
        {
            "event_id": payload.event_id,
            "source_type": "manual_selfie",
            "drive_url": None,
            "drive_folder_id": label,
            "status": "indexing",
            "image_count": 1,
            "face_count": 0,
            "error_message": None,
            "created_at": utc_now(),
            "admin_session_id": admin["session_token"][:12],
        }
    )
    folder_id = str(folder_res.inserted_id)

    matcher = FaceMatcher()
    faces_found = await matcher.index_image_array(
        image_rgb=selfie_rgb,
        folder_id=folder_id,
        image_url=f"selfie://{folder_id}",
        image_filename=f"{label}.jpg",
        source_type="manual_selfie",
        label=label,
        event_id=payload.event_id,
    )

    if faces_found == 0:
        await db_manager.db.indexed_folders.delete_one({"_id": to_object_id(folder_id)})
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No face detected in captured selfie",
        )

    await db_manager.db.indexed_folders.update_one(
        {"_id": to_object_id(folder_id)},
        {"$set": {"status": "complete", "face_count": faces_found}},
    )

    response = {
        "success": True,
        "folder_id": folder_id,
        "faces_found": faces_found,
        "embeddings_stored": faces_found,
    }
    if payload.check_liveness:
        response["liveness_verified"] = liveness_verified
    return response


@router.get("/faces")
async def list_faces(
    folder_id: Optional[str] = None,
    event_id: Optional[str] = None,
    _admin: dict = Depends(require_admin),
) -> dict:
    """List stored face embeddings (optionally filtered by folder_id or event_id)."""
    query: dict = {}
    if folder_id:
        query["folder_id"] = folder_id
    if event_id:
        query["event_id"] = event_id
    docs = (
        await db_manager.db.face_embeddings.find(
            query,
            {
                "folder_id": 1,
                "source_type": 1,
                "image_url": 1,
                "image_filename": 1,
                "label": 1,
                "thumbnail": 1,
                "drive_location": 1,
                "drive_folder_name": 1,
                "drive_folder_url": 1,
                "indexed_at": 1,
            },
        )
        .sort("indexed_at", -1)
        .to_list(length=200)
    )

    faces = []
    for doc in docs:
        fid = str(doc["_id"])
        faces.append(
            {
                "id": fid,
                "folder_id": str(doc.get("folder_id", "")),
                "source_type": doc.get("source_type", "google_drive"),
                "image_url": doc.get("image_url", ""),
                "image_filename": doc.get("image_filename", ""),
                "label": doc.get("label"),
                "thumbnail": doc.get("thumbnail", ""),
                "preview_url": sign_media_path(fid, for_download=False),
                "download_url": sign_media_path(fid, for_download=True),
                "drive_location": doc.get("drive_location"),
                "drive_folder_name": doc.get("drive_folder_name"),
                "drive_folder_url": doc.get("drive_folder_url"),
                "indexed_at": doc.get("indexed_at"),
            }
        )
    return {"faces": faces}


@router.get("/no-face-photos")
async def list_no_face_photos(
    folder_id: Optional[str] = None,
    event_id: Optional[str] = None,
    _admin: dict = Depends(require_admin),
) -> dict:
    """List event photos where zero faces were detected (decor, venue, stage, food, scenic shots)."""
    query: dict = {}
    if folder_id:
        query["folder_id"] = folder_id
    if event_id:
        query["event_id"] = event_id

    total_count = await db_manager.db.no_face_photos.count_documents(query)
    docs = (
        await db_manager.db.no_face_photos.find(query)
        .sort("indexed_at", -1)
        .to_list(length=200)
    )

    photos = []
    for doc in docs:
        pid = str(doc["_id"])
        photos.append(
            {
                "id": pid,
                "folder_id": str(doc.get("folder_id", "")),
                "source_type": doc.get("source_type", "google_drive"),
                "image_url": doc.get("image_url", ""),
                "image_filename": doc.get("image_filename", ""),
                "preview_url": sign_media_path(pid, for_download=False),
                "download_url": sign_media_path(pid, for_download=True),
                "drive_location": doc.get("drive_location"),
                "drive_folder_name": doc.get("drive_folder_name"),
                "drive_folder_url": doc.get("drive_folder_url"),
                "indexed_at": doc.get("indexed_at"),
            }
        )
    return {"photos": photos, "total": total_count}


async def purge_humans_from_no_face_collection(
    event_id: Optional[str] = None, folder_id: Optional[str] = None
) -> dict[str, int]:
    """
    Scan existing no_face_photos at higher resolution and remove any photo that
    contains human faces, profiles, people, or hands so only pure decor stays.
    """
    query: dict = {}
    if folder_id:
        query["folder_id"] = folder_id
    if event_id:
        query["event_id"] = event_id

    docs = await db_manager.db.no_face_photos.find(query).to_list(length=None)
    if not docs:
        return {"checked": 0, "removed": 0, "remaining": 0}

    semaphore = asyncio.Semaphore(24)
    limits = httpx.Limits(max_connections=32, max_keepalive_connections=24)

    async def check_one(doc: dict, client: httpx.AsyncClient) -> tuple[Any, Optional[str], bool]:
        async with semaphore:
            raw_bytes: Optional[bytes] = None
            media_path = doc.get("media_path")
            if media_path and Path(media_path).is_file():
                raw_bytes = Path(media_path).read_bytes()
            else:
                drive_file_id = doc.get("drive_file_id")
                candidate_url = (
                    f"https://lh3.googleusercontent.com/d/{drive_file_id}=s720"
                    if drive_file_id
                    else doc.get("preview_lh3_url")
                )
                if candidate_url:
                    try:
                        resp = await client.get(candidate_url)
                        if resp.status_code == 200 and resp.content:
                            raw_bytes = resp.content
                    except Exception as exc:
                        logger.debug(
                            "Decor human-filter download failed for %s: %s",
                            doc.get("image_filename"),
                            exc,
                        )

            if not raw_bytes:
                return doc["_id"], doc.get("folder_id"), False

            try:
                image_rgb = await asyncio.to_thread(validate_and_load_image, raw_bytes)
                has_human = await asyncio.to_thread(has_human_presence, image_rgb)
                return doc["_id"], doc.get("folder_id"), has_human
            except Exception as exc:
                logger.debug(
                    "Decor human-filter decode failed for %s: %s",
                    doc.get("image_filename"),
                    exc,
                )
                return doc["_id"], doc.get("folder_id"), False

    to_delete_ids: list[Any] = []
    affected_folders: set[str] = set()
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, limits=limits) as client:
        for start in range(0, len(docs), 120):
            batch = docs[start : start + 120]
            results = await asyncio.gather(*(check_one(doc, client) for doc in batch))
            for doc_id, doc_folder_id, is_human in results:
                if is_human:
                    to_delete_ids.append(doc_id)
                    if doc_folder_id:
                        affected_folders.add(str(doc_folder_id))

    if to_delete_ids:
        for start in range(0, len(to_delete_ids), 500):
            chunk = to_delete_ids[start : start + 500]
            await db_manager.db.no_face_photos.delete_many({"_id": {"$in": chunk}})
        for fid in affected_folders:
            exact_count = await db_manager.db.no_face_photos.count_documents({"folder_id": fid})
            await db_manager.db.indexed_folders.update_one(
                {"_id": to_object_id(fid)},
                {"$set": {"no_face_count": exact_count}},
            )

    removed = len(to_delete_ids)
    return {"checked": len(docs), "removed": removed, "remaining": len(docs) - removed}


@router.post("/no-face-photos/filter-humans")
async def filter_humans_from_no_face_photos(
    folder_id: Optional[str] = None,
    event_id: Optional[str] = None,
    _admin: dict = Depends(require_admin),
) -> dict:
    """Remove any human-containing images from the No-Face / Decor collection."""
    result = await purge_humans_from_no_face_collection(
        event_id=event_id, folder_id=folder_id
    )
    return {"success": True, **result}


@router.delete("/no-face-photos/{photo_id}")
async def delete_no_face_photo(
    photo_id: str, _admin: dict = Depends(require_admin)
) -> dict:
    """Remove a decor / no-face photo record and decrement its parent folder no_face_count."""
    query_id = to_object_id(photo_id)
    doc = await db_manager.db.no_face_photos.find_one({"_id": query_id})
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No-face photo not found"
        )

    await db_manager.db.no_face_photos.delete_one({"_id": query_id})
    folder_id = doc.get("folder_id")
    if folder_id:
        await db_manager.db.indexed_folders.update_one(
            {"_id": to_object_id(str(folder_id))},
            {"$inc": {"no_face_count": -1}},
        )
    return {"success": True}


@router.post("/scan", response_model=ScanSubmitResponse)
async def scan_as_admin(
    payload: AdminScanRequest, admin: dict = Depends(require_admin)
) -> ScanSubmitResponse:
    """Allow an authenticated admin to scan their face and view matches with Drive locations."""
    started = time.perf_counter()

    if payload.check_liveness:
        frames_input = payload.video_frames or []
        if len(frames_input) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Admin liveness check requires video frames",
            )
        try:
            frames_rgb = [decode_base64_image(f) for f in frames_input]
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        liveness_result = verify_liveness(frames_rgb, challenge_type="blink")
        if not liveness_result["liveness_passed"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=liveness_result.get("reason", "Admin liveness verification failed"),
            )

    try:
        selfie_rgb = decode_base64_image(payload.selfie_image)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    matcher = FaceMatcher()
    try:
        selfie_embedding = matcher.extract_selfie_embedding(selfie_rgb)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    raw_matches, total_searched = await matcher.find_matches(
        selfie_embedding, event_id=payload.event_id
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

    active_query: dict = {"status": {"$in": ["pending", "indexing"]}}
    if payload.event_id:
        active_query["event_id"] = payload.event_id
    active_docs = await db_manager.db.indexed_folders.find(active_query).to_list(length=None)
    if active_docs:
        session_token = secrets.token_urlsafe(24)
        now = utc_now()
        await db_manager.db.scan_sessions.insert_one(
            {
                "session_token": session_token,
                "event_id": payload.event_id,
                "challenge_type": "admin",
                "selfie_embedding": selfie_embedding,
                "liveness_passed": True,
                "consumed": False,
                "matched_image_ids": [m["embedding_id"] for m in raw_matches],
                "created_at": now,
                "expires_at": now + timedelta(minutes=30),
            }
        )
        return ScanSubmitResponse(
            status="indexing",
            session_token=session_token,
            matches=[MatchResult(**m) for m in raw_matches],
            total_faces_searched=total_searched,
            processing_time_ms=elapsed_ms,
            progress={
                "active_folders": len(active_docs),
                "total_images": sum(int(d.get("image_count", 0)) for d in active_docs),
                "processed_images": sum(int(d.get("processed_images", 0)) for d in active_docs),
                "total_faces": sum(int(d.get("face_count", 0)) for d in active_docs),
            },
        )

    return ScanSubmitResponse(
        status="complete",
        matches=[MatchResult(**m) for m in raw_matches],
        total_faces_searched=total_searched,
        processing_time_ms=elapsed_ms,
    )


@router.patch("/faces/{face_id}")
async def update_face(
    face_id: str, payload: FaceEmbeddingUpdate, _admin: dict = Depends(require_admin)
) -> dict:
    """Edit metadata (label, filename, or URL) of an individual face embedding."""
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No fields to update")

    result = await db_manager.db.face_embeddings.update_one(
        {"_id": to_object_id(face_id)},
        {"$set": updates},
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Face embedding not found")

    return {"success": True, "updated_fields": list(updates.keys())}


@router.delete("/faces/{face_id}")
async def delete_face(face_id: str, _admin: dict = Depends(require_admin)) -> dict:
    """Remove an individual face embedding and decrement its parent folder face_count."""
    query_id = to_object_id(face_id)
    doc = await db_manager.db.face_embeddings.find_one({"_id": query_id})
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Face embedding not found")

    await db_manager.db.face_embeddings.delete_one({"_id": query_id})
    media_path = doc.get("media_path")
    if media_path:
        still_used = await db_manager.db.face_embeddings.find_one({"media_path": media_path})
        if not still_used:
            Path(media_path).unlink(missing_ok=True)
    folder_id = doc.get("folder_id")
    if folder_id:
        await db_manager.db.indexed_folders.update_one(
            {"_id": to_object_id(str(folder_id))},
            {"$inc": {"face_count": -1}},
        )

    return {"success": True}

