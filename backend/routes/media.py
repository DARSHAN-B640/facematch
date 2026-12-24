"""Media preview and direct download endpoints for matched/indexed photos."""

import asyncio
import base64
import mimetypes
import re
import tempfile
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from config import get_settings
from services.db import db_manager, to_object_id
from services.google_drive import DriveImageFile, GoogleDriveService, _upgrade_lh3_size
from utils.media_auth import verify_media_signature

router = APIRouter(prefix="/api/media", tags=["media"])

_CACHE_HEADERS = {"Cache-Control": "private, max-age=1200"}
_MEDIA_CACHE_MAX_BYTES = 64 * 1024 * 1024
_MEDIA_CACHE_MAX_ITEM_BYTES = 12 * 1024 * 1024
_media_download_cache: OrderedDict[str, tuple[bytes, str, str]] = OrderedDict()
_media_cache_bytes = 0


def _cache_get(key: str) -> tuple[bytes, str, str] | None:
    item = _media_download_cache.get(key)
    if item is not None:
        _media_download_cache.move_to_end(key)
    return item


def _cache_put(key: str, raw_bytes: bytes, media_type: str, filename: str) -> None:
    global _media_cache_bytes
    size = len(raw_bytes)
    if size == 0 or size > _MEDIA_CACHE_MAX_ITEM_BYTES:
        return
    if key in _media_download_cache:
        old = _media_download_cache.pop(key)
        _media_cache_bytes -= len(old[0])
    while _media_download_cache and (_media_cache_bytes + size > _MEDIA_CACHE_MAX_BYTES):
        _, evicted = _media_download_cache.popitem(last=False)
        _media_cache_bytes -= len(evicted[0])
    _media_download_cache[key] = (raw_bytes, media_type, filename)
    _media_cache_bytes += size


def _safe_attachment_filename(name: str) -> str:
    cleaned = re.sub(r'["\\\r\n;]', "_", Path(name).name).strip()
    return cleaned or "facematch-photo.jpg"


async def _fetch_image_url(
    url: str,
    timeout: float = 15.0,
    client: httpx.AsyncClient | None = None,
) -> tuple[bytes, str] | None:
    try:
        if client is not None:
            resp = await client.get(url, timeout=timeout)
            ctype = resp.headers.get("content-type", "").lower()
            if resp.status_code == 200 and "image/" in ctype and len(resp.content) > 0:
                return resp.content, ctype.split(";")[0]
            return None
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as owned_client:
            resp = await owned_client.get(url)
            ctype = resp.headers.get("content-type", "").lower()
            if resp.status_code == 200 and "image/" in ctype and len(resp.content) > 0:
                return resp.content, ctype.split(";")[0]
    except Exception:
        pass
    return None


def _extract_drive_file_id(doc: dict) -> str | None:
    drive_file_id = doc.get("drive_file_id")
    if drive_file_id:
        return str(drive_file_id)
    if doc.get("image_url"):
        m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", doc["image_url"])
        if m:
            return m.group(1)
    return None


def _permanent_cdn_preview_url(doc: dict, size: str = "s1200") -> str | None:
    """Return a non-expiring Google CDN URL (/d/{file_id}={size}) instead of expiring drive-storage links."""
    drive_file_id = _extract_drive_file_id(doc)
    if drive_file_id:
        return f"https://lh3.googleusercontent.com/d/{drive_file_id}={size}"
    preview_lh3 = doc.get("preview_lh3_url")
    if preview_lh3 and "/drive-storage/" not in preview_lh3:
        return preview_lh3
    return None


async def _resolve_media_bytes(
    doc: dict,
    for_download: bool = False,
    quality: Literal["hd", "original"] = "original",
    client: httpx.AsyncClient | None = None,
) -> tuple[bytes | None, Path | None, str, str]:
    """Return (bytes_if_fetched, local_path_if_exists, media_type, filename)."""
    filename = _safe_attachment_filename(doc.get("image_filename") or "facematch-photo.jpg")
    media_path_str = doc.get("media_path")
    if media_path_str:
        path = Path(media_path_str)
        if path.exists() and path.is_file():
            guessed, _ = mimetypes.guess_type(path.name)
            return None, path, guessed or "image/jpeg", filename

    preview_lh3 = doc.get("preview_lh3_url")
    drive_file_id = _extract_drive_file_id(doc)
    cdn_url = _permanent_cdn_preview_url(doc, size="s2048" if (for_download and quality == "hd") else "s1200")

    # Fast HD path or inline preview: fetch crisp 2048px/1200px image straight from Google's CDN
    if (not for_download or quality == "hd") and cdn_url:
        fetched = await _fetch_image_url(cdn_url, timeout=15.0, client=client)
        if fetched:
            return fetched[0], None, fetched[1], filename

    # Original download: fetch full-resolution Drive file
    if drive_file_id:
        settings = get_settings()
        drive = GoogleDriveService()
        download_url = (
            f"https://www.googleapis.com/drive/v3/files/{drive_file_id}?alt=media&key={settings.google_api_key}"
            if settings.google_api_key
            else f"https://drive.google.com/uc?export=download&id={drive_file_id}"
        )
        try:
            raw = await drive.download_image_bytes(
                DriveImageFile(
                    file_id=drive_file_id,
                    name=filename,
                    mime_type="image/jpeg",
                    web_view_link=doc.get("image_url", ""),
                    download_url=download_url,
                    preview_lh3_url=preview_lh3,
                ),
                client=client,
            )
            if raw:
                return raw, None, "image/jpeg", filename
        except Exception:
            pass

    if preview_lh3:
        sizes = ("s2048", "s1600", "s1200") if quality == "hd" else ("s0", "s1600", "s1200")
        for size in sizes:
            fetched = await _fetch_image_url(
                _upgrade_lh3_size(preview_lh3, size), timeout=15.0, client=client
            )
            if fetched:
                return fetched[0], None, fetched[1], filename

    # Last-resort fallback: decode stored thumbnail crop
    thumb_b64 = doc.get("thumbnail")
    if thumb_b64:
        return base64.b64decode(thumb_b64), None, "image/jpeg", filename

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo file not available")


class ZipItemRequest(BaseModel):
    embedding_id: str = Field(..., min_length=1)
    exp: int
    sig: str = Field(..., min_length=8)


class ZipDownloadRequest(BaseModel):
    items: list[ZipItemRequest] = Field(..., min_length=1, max_length=500)
    filename: Optional[str] = None
    quality: Literal["hd", "original"] = "hd"


def _unique_zip_filename(raw_name: str, seen_names: set[str]) -> str:
    cleaned = _safe_attachment_filename(raw_name)
    if cleaned.lower() not in seen_names:
        seen_names.add(cleaned.lower())
        return cleaned
    stem = Path(cleaned).stem or "photo"
    ext = Path(cleaned).suffix or ".jpg"
    idx = 2
    while f"{stem} ({idx}){ext}".lower() in seen_names:
        idx += 1
    candidate = f"{stem} ({idx}){ext}"
    seen_names.add(candidate.lower())
    return candidate


async def _find_media_doc(embedding_id: str) -> dict | None:
    obj_id = to_object_id(embedding_id)
    doc = await db_manager.db.face_embeddings.find_one({"_id": obj_id})
    if doc:
        return doc
    return await db_manager.db.no_face_photos.find_one({"_id": obj_id})


@router.post("/download-zip")
async def download_media_zip(payload: ZipDownloadRequest) -> StreamingResponse:
    """Bundle verified signed photos into a fast ZIP archive using pooled keep-alive downloads."""
    unique_items: list[ZipItemRequest] = []
    seen_ids: set[str] = set()
    for item in payload.items:
        verify_media_signature(item.embedding_id, item.exp, item.sig, for_download=True)
        if item.embedding_id not in seen_ids:
            seen_ids.add(item.embedding_id)
            unique_items.append(item)

    # Batch-fetch all matched face or decor photo docs in DB queries
    doc_ids = [to_object_id(item.embedding_id) for item in unique_items]
    docs_list = await db_manager.db.face_embeddings.find({"_id": {"$in": doc_ids}}).to_list(
        length=None
    )
    docs_by_id = {str(d["_id"]): d for d in docs_list}
    missing_ids = [doc_id for doc_id, item in zip(doc_ids, unique_items) if item.embedding_id not in docs_by_id]
    if missing_ids:
        extra_docs = await db_manager.db.no_face_photos.find({"_id": {"$in": missing_ids}}).to_list(
            length=None
        )
        for d in extra_docs:
            docs_by_id[str(d["_id"])] = d

    sem = asyncio.Semaphore(24)
    limits = httpx.Limits(max_connections=32, max_keepalive_connections=24)

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, limits=limits) as shared_client:

        async def _fetch_one(item: ZipItemRequest) -> tuple[str, bytes] | None:
            cache_key = f"{item.embedding_id}:{payload.quality}"
            cached = _cache_get(cache_key)
            if cached is not None:
                return cached[2], cached[0]

            doc = docs_by_id.get(item.embedding_id)
            if not doc:
                return None

            async with sem:
                try:
                    raw_bytes, local_path, media_type, filename = await _resolve_media_bytes(
                        doc,
                        for_download=True,
                        quality=payload.quality,
                        client=shared_client,
                    )
                except HTTPException:
                    return None
                if local_path is not None:
                    data = await asyncio.to_thread(local_path.read_bytes)
                    return filename, data
                data = raw_bytes or b""
                if data:
                    _cache_put(cache_key, data, media_type, filename)
                return filename, data

        resolved = await asyncio.gather(*(_fetch_one(item) for item in unique_items))

    files_to_zip = [entry for entry in resolved if entry is not None and entry[1]]
    if not files_to_zip:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloadable photos were found for this archive.",
        )

    tmp = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    seen_names: set[str] = set()
    with zipfile.ZipFile(tmp, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for orig_name, file_bytes in files_to_zip:
            zf.writestr(_unique_zip_filename(orig_name, seen_names), file_bytes)
    tmp.seek(0)

    zip_filename = _safe_attachment_filename(payload.filename or "facematch-photos.zip")
    if not zip_filename.lower().endswith(".zip"):
        zip_filename = f"{zip_filename}.zip"

    def _stream_zip():
        try:
            while True:
                chunk = tmp.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            tmp.close()

    return StreamingResponse(
        _stream_zip(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{embedding_id}")
async def view_media(
    embedding_id: str,
    exp: int | None = Query(default=None),
    sig: str | None = Query(default=None),
    proxy: int = Query(default=0),
) -> Response:
    """Serve local photos or redirect Drive previews to permanent CDN after verifying HMAC ticket."""
    verify_media_signature(embedding_id, exp, sig, for_download=False)
    doc = await _find_media_doc(embedding_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found")

    media_path_str = doc.get("media_path")
    if media_path_str:
        path = Path(media_path_str)
        if path.exists() and path.is_file():
            guessed, _ = mimetypes.guess_type(path.name)
            filename = _safe_attachment_filename(doc.get("image_filename") or path.name)
            return FileResponse(
                path=path,
                media_type=guessed or "image/jpeg",
                filename=filename,
                headers=_CACHE_HEADERS,
            )

    if not proxy:
        cdn_url = _permanent_cdn_preview_url(doc)
        if cdn_url:
            return RedirectResponse(url=cdn_url, status_code=307, headers=_CACHE_HEADERS)

    raw_bytes, local_path, media_type, filename = await _resolve_media_bytes(doc, for_download=False)
    if local_path is not None:
        return FileResponse(
            path=local_path, media_type=media_type, filename=filename, headers=_CACHE_HEADERS
        )
    return Response(content=raw_bytes or b"", media_type=media_type, headers=_CACHE_HEADERS)


@router.get("/{embedding_id}/download")
async def download_media(
    embedding_id: str,
    exp: int | None = Query(default=None),
    sig: str | None = Query(default=None),
) -> Response:
    """Serve the full indexed photo as a downloadable attachment after verifying HMAC ticket."""
    verify_media_signature(embedding_id, exp, sig, for_download=True)
    cached = _cache_get(embedding_id)
    if cached is not None:
        raw_bytes, media_type, filename = cached
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            **_CACHE_HEADERS,
        }
        return Response(content=raw_bytes, media_type=media_type, headers=headers)

    doc = await _find_media_doc(embedding_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found")

    raw_bytes, local_path, media_type, filename = await _resolve_media_bytes(doc, for_download=True)
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        **_CACHE_HEADERS,
    }
    if local_path is not None:
        return FileResponse(
            path=local_path, media_type=media_type, filename=filename, headers=headers
        )
    payload = raw_bytes or b""
    _cache_put(embedding_id, payload, media_type, filename)
    return Response(content=payload, media_type=media_type, headers=headers)
