"""HMAC-SHA256 signed expiring URL tickets for `/api/media/*` endpoints."""

import hashlib
import hmac
import secrets
import time
from typing import Optional

from fastapi import HTTPException, status

from config import get_settings

_EPHEMERAL_FALLBACK_SECRET = secrets.token_urlsafe(32)


def _get_signing_key() -> bytes:
    secret = get_settings().media_signing_secret
    if secret:
        return secret.encode("utf-8")
    return _EPHEMERAL_FALLBACK_SECRET.encode("utf-8")


def _compute_sig(embedding_id: str, action: str, exp: int) -> str:
    msg = f"{embedding_id}:{action}:{exp}".encode("utf-8")
    return hmac.new(_get_signing_key(), msg, hashlib.sha256).hexdigest()[:32]


def sign_media_path(
    embedding_id: str,
    for_download: bool = False,
    ttl_seconds: Optional[int] = None,
) -> str:
    """Build a short-lived HMAC-signed `/api/media/...` path."""
    ttl = ttl_seconds if ttl_seconds is not None else get_settings().media_url_ttl_seconds
    exp = int(time.time()) + max(1, int(ttl))
    action = "download" if for_download else "view"
    sig = _compute_sig(embedding_id, action, exp)
    suffix = "/download" if for_download else ""
    return f"/api/media/{embedding_id}{suffix}?exp={exp}&sig={sig}"


def verify_media_signature(
    embedding_id: str,
    exp: Optional[int],
    sig: Optional[str],
    for_download: bool = False,
) -> None:
    """Validate that the request carries an unexpired HMAC ticket for this exact photo and action."""
    if exp is None or not sig:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: valid signed photo ticket required.",
        )
    if int(time.time()) > int(exp):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Photo link expired. Please scan again to refresh your photos.",
        )
    action = "download" if for_download else "view"
    expected = _compute_sig(embedding_id, action, int(exp))
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: invalid photo ticket signature.",
        )

