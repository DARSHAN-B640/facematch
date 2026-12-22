"""Public face scan and anti-spoofing liveness endpoints."""

import asyncio
import hmac
import logging
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from config import get_settings
from models.scan import (
    ChallengeType,
    MatchResult,
    ScanInitiateResponse,
    ScanSubmitRequest,
    ScanSubmitResponse,
    VerifyLivenessRequest,
    VerifyLivenessResponse,
)
from services.db import db_manager, to_object_id, utc_now
from services.face_recognition import FaceMatcher
from services.liveness import verify_liveness
from utils.embeddings import decode_base64_image

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/scan", tags=["scan"])

CHALLENGE_PROMPTS: dict[ChallengeType, str] = {
    "blink": "Please blink your eyes naturally",
    "turn-left": "Slowly turn your head slightly to the left",
    "turn-right": "Slowly turn your head slightly to the right",
    "smile": "Please smile at the camera",
}
CHALLENGE_TYPES: tuple[ChallengeType, ...] = ("blink", "turn-left", "turn-right", "smile")

# Simple sliding-window per-IP rate limiter
_rate_buckets: dict[str, list[float]] = defaultdict(list)

# Strict FIFO scan concurrency queue (protects CPU/RAM during 100-300+ user bursts)
_active_scan_count: int = 0
_scan_fifo_queue: deque[tuple[str, Any, str | None]] = deque()
_scan_queue_state_lock: tuple[asyncio.AbstractEventLoop | None, asyncio.Lock | None] = (None, None)
_scan_worker_tasks: set[asyncio.Task] = set()


def _get_queue_lock() -> asyncio.Lock:
    """Return an asyncio.Lock bound to the current running event loop."""
    global _scan_queue_state_lock
    loop = asyncio.get_running_loop()
    cached_loop, cached_lock = _scan_queue_state_lock
    if cached_loop is not loop or cached_lock is None:
        cached_lock = asyncio.Lock()
        _scan_queue_state_lock = (loop, cached_lock)
    return cached_lock


def _get_client_ip(request: Request) -> str:
    """Resolve real client IP across Cloudflare, Nginx, and cloud load balancers."""
    for header in ("cf-connecting-ip", "x-real-ip"):
        val = request.headers.get(header, "").strip()
        if val:
            return val
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


def _enforce_rate_limit(request: Request) -> None:
    """Limit public scan requests per client IP per minute."""
    settings = get_settings()
    limit = settings.scan_rate_limit_per_minute
    if limit <= 0:
        return

    client_ip = _get_client_ip(request)
    now = time.monotonic()
    window_start = now - 60.0
    timestamps = [ts for ts in _rate_buckets[client_ip] if ts > window_start]
    if len(timestamps) >= limit:
        _rate_buckets[client_ip] = timestamps
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many scan requests. Please wait a minute and try again.",
        )
    timestamps.append(now)
    _rate_buckets[client_ip] = timestamps


async def _verify_event_access(event_id: str | None, share_token: str | None) -> dict | None:
    """Ensure public scan requests are scoped to a valid Event and share_token."""
    settings = get_settings()
    if not event_id:
        if settings.require_event_for_scan:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="A valid event QR link is required to start a scan.",
            )
        return None

    ev = await db_manager.db.events.find_one({"_id": to_object_id(event_id)})
    if not ev or ev.get("deleted_at"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    if settings.require_event_for_scan:
        expected = str(ev.get("share_token") or "")
        if not expected or not share_token or not hmac.compare_digest(share_token, expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing event invite token. Please scan the event QR code again.",
            )
    return ev


@router.get("/event/{event_id}")
async def get_public_event_info(event_id: str, k: str | None = None) -> dict:
    """Return public event display details (name, date) for verified guest scan landing."""
    ev = await _verify_event_access(event_id, k)
    assert ev is not None
    return {
        "id": str(ev["_id"]),
        "name": ev.get("name", ""),
        "event_date": ev.get("event_date", ""),
    }


@router.post("/initiate", response_model=ScanInitiateResponse)
async def initiate_scan(
    request: Request,
    event_id: str | None = None,
    k: str | None = None,
) -> ScanInitiateResponse:
    """Create a short-lived event-scoped scan session with a randomized liveness challenge."""
    _enforce_rate_limit(request)
    settings = get_settings()
    await _verify_event_access(event_id, k)

    session_token = secrets.token_urlsafe(24)
    challenge_type: ChallengeType = secrets.choice(CHALLENGE_TYPES)
    now = utc_now()
    expires_at = now + timedelta(seconds=settings.scan_session_ttl_seconds)
    liveness_deadline = now + timedelta(seconds=settings.liveness_timeout_seconds)

    await db_manager.db.scan_sessions.insert_one(
        {
            "session_token": session_token,
            "event_id": event_id,
            "challenge_type": challenge_type,
            "selfie_embedding": None,
            "liveness_passed": False,
            "consumed": False,
            "matched_image_ids": [],
            "created_at": now,
            "liveness_deadline": liveness_deadline,
            "expires_at": expires_at,
        }
    )

    return ScanInitiateResponse(
        session_token=session_token,
        challenge_type=challenge_type,
        challenge_prompt=CHALLENGE_PROMPTS[challenge_type],
        expires_in=settings.scan_session_ttl_seconds,
        liveness_timeout=settings.liveness_timeout_seconds,
    )


@router.post("/verify-liveness", response_model=VerifyLivenessResponse)
async def verify_scan_liveness(
    payload: VerifyLivenessRequest,
) -> VerifyLivenessResponse:
    """Validate captured video frames against anti-spoofing and challenge checks."""
    session = await db_manager.db.scan_sessions.find_one({"session_token": payload.session_token})
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid scan session")

    now = utc_now()
    if session.get("consumed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Scan session has already been used",
        )
    if session["expires_at"] < now:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Scan session expired")
    if session.get("liveness_deadline") and session["liveness_deadline"] < now:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Liveness timeout exceeded (30s). Please restart the scan.",
        )

    try:
        frames_rgb = [decode_base64_image(frame) for frame in payload.video_frames]
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    result = await asyncio.to_thread(
        verify_liveness, frames_rgb, challenge_type=session["challenge_type"]
    )
    passed = bool(result["liveness_passed"])

    if passed:
        await db_manager.db.scan_sessions.update_one(
            {"session_token": payload.session_token},
            {"$set": {"liveness_passed": True, "liveness_verified_at": now}},
        )

    return VerifyLivenessResponse(
        liveness_passed=passed,
        next_step="submit_selfie" if passed else "retry_liveness",
        reason=result.get("reason"),
        details=result.get("details", {}),
    )


async def _get_active_indexing_progress(event_id: str | None = None) -> dict | None:
    """Return aggregate progress if any folder is currently pending/indexing, else None."""
    query: dict = {"status": {"$in": ["pending", "indexing"]}}
    if event_id:
        query["event_id"] = event_id
    active_docs = await db_manager.db.indexed_folders.find(query).to_list(length=None)
    if not active_docs:
        return None
    return {
        "active_folders": len(active_docs),
        "total_images": sum(int(d.get("image_count", 0)) for d in active_docs),
        "processed_images": sum(int(d.get("processed_images", 0)) for d in active_docs),
        "subfolders_count": sum(int(d.get("subfolders_count", 1)) for d in active_docs),
        "total_faces": sum(int(d.get("face_count", 0)) for d in active_docs),
    }


async def _execute_scan_matching(
    session_token: str,
    selfie_frames_rgb: list[Any],
    event_id: str | None,
    started: float,
    from_queue: bool = False,
) -> ScanSubmitResponse | None:
    """Run multi-frame face embedding extraction off-loop and match against indexed gallery."""
    matcher = FaceMatcher()
    try:
        selfie_embeddings = await asyncio.to_thread(
            matcher.extract_multi_selfie_embeddings, selfie_frames_rgb
        )
    except ValueError as exc:
        if from_queue:
            await db_manager.db.scan_sessions.update_one(
                {"session_token": session_token},
                {"$set": {"queue_status": "error", "queue_error": str(exc)}},
            )
            return None
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    selfie_embedding = selfie_embeddings[0]
    raw_matches, total_searched = await matcher.find_matches_multi(
        selfie_embeddings, event_id=event_id
    )
    matched_ids = [m["embedding_id"] for m in raw_matches]
    now = utc_now()
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    progress = await _get_active_indexing_progress(event_id=event_id)

    if progress is not None:
        await db_manager.db.scan_sessions.update_one(
            {"session_token": session_token},
            {
                "$set": {
                    "selfie_embedding": selfie_embedding,
                    "selfie_embeddings": selfie_embeddings,
                    "matched_image_ids": matched_ids,
                    "queue_status": "indexing",
                    "expires_at": now + timedelta(minutes=30),
                }
            },
        )
        return ScanSubmitResponse(
            status="indexing",
            session_token=session_token,
            matches=[MatchResult(**m) for m in raw_matches],
            total_faces_searched=total_searched,
            processing_time_ms=elapsed_ms,
            progress=progress,
        )

    if from_queue:
        # Leave consumed=False until the polling client collects the completed result once.
        await db_manager.db.scan_sessions.update_one(
            {"session_token": session_token},
            {
                "$set": {
                    "selfie_embedding": selfie_embedding,
                    "selfie_embeddings": selfie_embeddings,
                    "matched_image_ids": matched_ids,
                    "queued_matches": raw_matches,
                    "total_faces_searched": total_searched,
                    "processing_time_ms": elapsed_ms,
                    "queue_status": "ready",
                    "completed_at": now,
                }
            },
        )
        return None

    await db_manager.db.scan_sessions.update_one(
        {"session_token": session_token},
        {
            "$set": {
                "selfie_embedding": selfie_embedding,
                "selfie_embeddings": selfie_embeddings,
                "matched_image_ids": matched_ids,
                "queue_status": "complete",
                "consumed": True,
                "completed_at": now,
            }
        },
    )
    return ScanSubmitResponse(
        status="complete",
        session_token=session_token,
        matches=[MatchResult(**m) for m in raw_matches],
        total_faces_searched=total_searched,
        processing_time_ms=elapsed_ms,
    )


async def _run_queued_item(
    session_token: str, selfie_frames_rgb: list[Any], event_id: str | None
) -> None:
    """Process one FIFO-queued scan item and trigger the next waiter when done."""
    global _active_scan_count
    try:
        await db_manager.db.scan_sessions.update_one(
            {"session_token": session_token},
            {"$set": {"queue_status": "processing"}},
        )
        await _execute_scan_matching(
            session_token=session_token,
            selfie_frames_rgb=selfie_frames_rgb,
            event_id=event_id,
            started=time.perf_counter(),
            from_queue=True,
        )
    except Exception as exc:
        logger.exception("Queued scan failed for %s: %s", session_token, exc)
        await db_manager.db.scan_sessions.update_one(
            {"session_token": session_token},
            {"$set": {"queue_status": "error", "queue_error": "Scan processing failed"}},
        )
    finally:
        async with _get_queue_lock():
            _active_scan_count = max(0, _active_scan_count - 1)
        await _drain_fifo_queue()


async def _drain_fifo_queue() -> None:
    """Dispatch waiting FIFO scans while concurrent capacity is available."""
    global _active_scan_count
    max_concurrent = max(1, get_settings().max_concurrent_scans)
    async with _get_queue_lock():
        while _scan_fifo_queue and _active_scan_count < max_concurrent:
            next_token, next_rgb, next_event_id = _scan_fifo_queue.popleft()
            _active_scan_count += 1
            task = asyncio.create_task(_run_queued_item(next_token, next_rgb, next_event_id))
            _scan_worker_tasks.add(task)
            task.add_done_callback(_scan_worker_tasks.discard)


@router.post("/submit", response_model=ScanSubmitResponse)
async def submit_selfie(payload: ScanSubmitRequest, request: Request) -> ScanSubmitResponse:
    """
    Extract selfie embedding after liveness passes.
    Uses a strict FIFO queue when active scans reach capacity so bursts of 100-300+
    guests never crash or time out.
    """
    global _active_scan_count
    _enforce_rate_limit(request)
    started = time.perf_counter()

    session = await db_manager.db.scan_sessions.find_one({"session_token": payload.session_token})
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid scan session")

    now = utc_now()
    if session.get("consumed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Replay detected: scan session has already been used",
        )
    if session["expires_at"] < now:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Scan session expired")
    if not session.get("liveness_passed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Liveness verification must pass before submitting a selfie",
        )

    raw_frames_input: list[str] = []
    if payload.selfie_frames:
        raw_frames_input.extend(payload.selfie_frames[:8])
    if payload.selfie_image and payload.selfie_image not in raw_frames_input:
        raw_frames_input.insert(0, payload.selfie_image)

    try:
        selfie_frames_rgb = [decode_base64_image(f) for f in raw_frames_input[:8]]
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    settings = get_settings()
    max_concurrent = max(1, settings.max_concurrent_scans)
    max_queue = max(1, settings.max_scan_queue_size)
    event_id = session.get("event_id")
    if settings.require_event_for_scan and not event_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Event scope is required for public face scans.",
        )

    acquired_directly = False
    queue_pos: int | None = None
    queue_len: int | None = None

    async with _get_queue_lock():
        if _active_scan_count < max_concurrent and not _scan_fifo_queue:
            _active_scan_count += 1
            acquired_directly = True
        else:
            if len(_scan_fifo_queue) >= max_queue:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Event queue is temporarily full. Please retry in a few seconds.",
                    headers={"Retry-After": "3"},
                )
            _scan_fifo_queue.append((payload.session_token, selfie_frames_rgb, event_id))
            queue_len = len(_scan_fifo_queue)
            queue_pos = queue_len

    if acquired_directly:
        try:
            resp = await _execute_scan_matching(
                session_token=payload.session_token,
                selfie_frames_rgb=selfie_frames_rgb,
                event_id=event_id,
                started=started,
                from_queue=False,
            )
            assert resp is not None
            return resp
        finally:
            async with _get_queue_lock():
                _active_scan_count = max(0, _active_scan_count - 1)
            await _drain_fifo_queue()

    await db_manager.db.scan_sessions.update_one(
        {"session_token": payload.session_token},
        {
            "$set": {
                "queue_status": "queued",
                "expires_at": now + timedelta(minutes=15),
            }
        },
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return ScanSubmitResponse(
        status="queued",
        session_token=payload.session_token,
        matches=[],
        total_faces_searched=0,
        processing_time_ms=elapsed_ms,
        queue_position=queue_pos,
        queue_length=queue_len,
    )


@router.get("/result/{session_token}", response_model=ScanSubmitResponse)
async def poll_scan_result(session_token: str) -> ScanSubmitResponse:
    """Poll FIFO queue progress or active Drive indexing until matches are ready."""
    started = time.perf_counter()
    session = await db_manager.db.scan_sessions.find_one({"session_token": session_token})
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid scan session")

    now = utc_now()
    if session.get("consumed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Replay detected: scan session has already been used",
        )
    if session["expires_at"] < now:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Scan session expired")
    if not session.get("liveness_passed"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Liveness verification has not passed for this session",
        )

    queue_status = session.get("queue_status")
    if queue_status == "error":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=session.get("queue_error") or "Scan failed",
        )

    # Check if still waiting in FIFO queue or currently running on a worker
    async with _get_queue_lock():
        queue_tokens = [item[0] for item in _scan_fifo_queue]
        if session_token in queue_tokens:
            pos = queue_tokens.index(session_token) + 1
            return ScanSubmitResponse(
                status="queued",
                session_token=session_token,
                matches=[],
                total_faces_searched=0,
                processing_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                queue_position=pos,
                queue_length=len(queue_tokens),
            )

    if queue_status in ("queued", "processing") and not session.get("selfie_embedding"):
        return ScanSubmitResponse(
            status="queued",
            session_token=session_token,
            matches=[],
            total_faces_searched=0,
            processing_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
            queue_position=0,
            queue_length=len(queue_tokens),
        )

    if not session.get("selfie_embedding"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Selfie has not been submitted for this session",
        )

    event_id = session.get("event_id")
    progress = await _get_active_indexing_progress(event_id=event_id)

    if queue_status == "ready" and progress is None:
        cached_matches = session.get("queued_matches", [])
        await db_manager.db.scan_sessions.update_one(
            {"session_token": session_token},
            {
                "$set": {
                    "queue_status": "complete",
                    "consumed": True,
                    "completed_at": now,
                }
            },
        )
        return ScanSubmitResponse(
            status="complete",
            session_token=session_token,
            matches=[MatchResult(**m) for m in cached_matches],
            total_faces_searched=int(session.get("total_faces_searched", 0)),
            processing_time_ms=float(session.get("processing_time_ms", 0.0)),
        )

    matcher = FaceMatcher()
    stored_vectors = session.get("selfie_embeddings") or [session["selfie_embedding"]]
    raw_matches, total_searched = await matcher.find_matches_multi(
        stored_vectors, event_id=event_id
    )
    matched_ids = [m["embedding_id"] for m in raw_matches]

    if progress is not None:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return ScanSubmitResponse(
            status="indexing",
            session_token=session_token,
            matches=[MatchResult(**m) for m in raw_matches],
            total_faces_searched=total_searched,
            processing_time_ms=elapsed_ms,
            progress=progress,
        )

    await db_manager.db.scan_sessions.update_one(
        {"session_token": session_token},
        {
            "$set": {
                "matched_image_ids": matched_ids,
                "queue_status": "complete",
                "consumed": True,
                "completed_at": now,
            }
        },
    )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return ScanSubmitResponse(
        status="complete",
        session_token=session_token,
        matches=[MatchResult(**m) for m in raw_matches],
        total_faces_searched=total_searched,
        processing_time_ms=elapsed_ms,
    )

