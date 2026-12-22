"""Google Drive API v3 and recursive public folder crawler for FaceMatch."""

import asyncio
import html
import logging
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qs, urlparse

import httpx

from config import get_settings

logger = logging.getLogger(__name__)

SUPPORTED_MIME_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
}
SUPPORTED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"


@dataclass
class DriveImageFile:
    """Metadata for an image file discovered anywhere in a Google Drive folder tree."""

    file_id: str
    name: str
    mime_type: str
    web_view_link: str
    download_url: str
    folder_id: str = ""
    folder_path: str = ""
    fast_index_url: Optional[str] = None
    preview_lh3_url: Optional[str] = None


def extract_folder_id(drive_url: str) -> str:
    """
    Extract a Google Drive folder ID from common Drive sharing URLs.

    Supported formats:
    - https://drive.google.com/drive/folders/<ID>
    - https://drive.google.com/drive/u/0/folders/<ID>?usp=sharing
    - https://drive.google.com/folder/d/<ID>
    - https://drive.google.com/open?id=<ID>
    """
    if not drive_url or not isinstance(drive_url, str):
        raise ValueError("Google Drive URL is required")

    cleaned = drive_url.strip()
    patterns = [
        r"drive\.google\.com/drive/(?:u/\d+/)?folders/([a-zA-Z0-9_-]+)",
        r"drive\.google\.com/folder/d/([a-zA-Z0-9_-]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            return match.group(1)

    parsed = urlparse(cleaned)
    if "drive.google.com" in parsed.netloc:
        query_id = parse_qs(parsed.query).get("id")
        if query_id and re.match(r"^[a-zA-Z0-9_-]+$", query_id[0]):
            return query_id[0]

    raise ValueError("Invalid Google Drive folder URL")


def _upgrade_lh3_size(url: str, size_param: str) -> str:
    """Replace the trailing =sNNN size token on a googleusercontent URL."""
    if re.search(r"=s\d+(?:-[a-zA-Z0-9]+)?$", url):
        return re.sub(r"=s\d+(?:-[a-zA-Z0-9]+)?$", f"={size_param}", url)
    return url


def _parse_embedded_folder_html(
    page_html: str, current_folder_id: str, current_path: str
) -> tuple[list[tuple[str, str]], list[DriveImageFile]]:
    """
    Parse Drive embeddedfolderview HTML into (subfolders, image_files).
    Each subfolder is (subfolder_id, nested_path).
    """
    subfolders: list[tuple[str, str]] = []
    images: list[DriveImageFile] = []

    # Split by entry blocks for reliable per-item matching
    parts = page_html.split('<div class="flip-entry"')
    for block in parts[1:]:
        title_match = re.search(r'<div class="flip-entry-title">([^<]+)</div>', block)
        if not title_match:
            continue
        title = html.unescape(title_match.group(1)).strip()

        folder_match = re.search(
            r'href="https://drive\.google\.com/drive/(?:u/\d+/)?folders/([a-zA-Z0-9_-]+)',
            block,
        )
        if folder_match:
            sub_id = folder_match.group(1)
            nested_path = f"{current_path} / {title}" if current_path else title
            subfolders.append((sub_id, nested_path))
            continue

        file_match = re.search(
            r'href="https://drive\.google\.com/file/d/([a-zA-Z0-9_-]+)/view',
            block,
        )
        if not file_match:
            continue

        file_id = file_match.group(1)
        if not title.lower().endswith(SUPPORTED_EXTENSIONS):
            continue

        thumb_match = re.search(r'src="(https://lh3\.googleusercontent\.com/[^"]+)"', block)
        lh3_raw = thumb_match.group(1) if thumb_match else None
        fast_url = _upgrade_lh3_size(lh3_raw, "s360") if lh3_raw else None
        preview_url = f"https://lh3.googleusercontent.com/d/{file_id}=s1200"

        images.append(
            DriveImageFile(
                file_id=file_id,
                name=title,
                mime_type="image/jpeg",
                web_view_link=f"https://drive.google.com/file/d/{file_id}/view",
                download_url=f"https://drive.google.com/uc?export=download&id={file_id}",
                folder_id=current_folder_id,
                folder_path=current_path,
                fast_index_url=fast_url,
                preview_lh3_url=preview_url,
            )
        )

    return subfolders, images


class GoogleDriveService:
    """Wrapper around Google Drive API v3 with recursive public folder fallback."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.google_api_key
        self.max_images = settings.max_images_per_folder

    async def get_folder_info(self, folder_id: str) -> dict[str, str]:
        """Return folder display name and Drive URL for a folder ID."""
        folder_url = f"https://drive.google.com/drive/folders/{folder_id}"
        if self.api_key:
            try:
                name = await asyncio.to_thread(self._get_folder_name_v3, folder_id)
                return {"folder_id": folder_id, "folder_name": name, "folder_url": folder_url}
            except Exception as exc:
                logger.warning("Could not fetch Drive folder metadata for %s: %s", folder_id, exc)

        try:
            url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    title_match = re.search(r"<title>([^<]+)</title>", resp.text, re.IGNORECASE)
                    if title_match:
                        raw_title = html.unescape(title_match.group(1)).strip()
                        clean_name = re.sub(r"\s*-\s*Google Drive$", "", raw_title).strip()
                        if clean_name:
                            return {
                                "folder_id": folder_id,
                                "folder_name": clean_name,
                                "folder_url": folder_url,
                            }
        except Exception as exc:
            logger.warning("Public folder title lookup failed for %s: %s", folder_id, exc)

        return {"folder_id": folder_id, "folder_name": folder_id, "folder_url": folder_url}

    def _get_folder_name_v3(self, folder_id: str) -> str:
        from googleapiclient.discovery import build

        service = build("drive", "v3", developerKey=self.api_key, cache_discovery=False)
        meta = (
            service.files()
            .get(fileId=folder_id, fields="id, name", supportsAllDrives=True)
            .execute()
        )
        return meta.get("name") or folder_id

    async def list_folder_images(
        self,
        folder_id: str,
        root_name: Optional[str] = None,
        on_progress: Optional[Callable[[int, int], Awaitable[None]]] = None,
    ) -> list[DriveImageFile]:
        """Recursively list all image files across the folder and all subfolders."""
        if self.api_key:
            return await asyncio.to_thread(
                self._list_via_api_v3_recursive, folder_id, root_name or folder_id
            )

        logger.info(
            "GOOGLE_API_KEY not configured; recursively crawling public Drive folder %s",
            folder_id,
        )
        return await self._list_public_embedded_recursive(
            folder_id, root_name=root_name or folder_id, on_progress=on_progress
        )

    def _list_via_api_v3_recursive(self, root_folder_id: str, root_name: str) -> list[DriveImageFile]:
        """Use google-api-python-client Drive v3 recursively with pagination."""
        from googleapiclient.discovery import build

        service = build("drive", "v3", developerKey=self.api_key, cache_discovery=False)
        images: list[DriveImageFile] = []
        seen_files: set[str] = set()
        visited_folders: set[str] = set()
        queue: list[tuple[str, str]] = [(root_folder_id, root_name)]

        while queue and len(images) < self.max_images:
            current_id, current_path = queue.pop(0)
            if current_id in visited_folders:
                continue
            visited_folders.add(current_id)

            query = (
                f"'{current_id}' in parents and trashed = false and ("
                f"mimeType = '{FOLDER_MIME_TYPE}' or "
                "mimeType = 'image/jpeg' or mimeType = 'image/png' or mimeType = 'image/webp'"
                ")"
            )

            page_token: Optional[str] = None
            while len(images) < self.max_images:
                response = (
                    service.files()
                    .list(
                        q=query,
                        spaces="drive",
                        fields="nextPageToken, files(id, name, mimeType, webViewLink, thumbnailLink)",
                        pageSize=200,
                        pageToken=page_token,
                        supportsAllDrives=True,
                        includeItemsFromAllDrives=True,
                    )
                    .execute()
                )

                for item in response.get("files", []):
                    item_id = item["id"]
                    name = item.get("name", f"{item_id}.jpg")
                    mime_type = item.get("mimeType", "")

                    if mime_type == FOLDER_MIME_TYPE:
                        queue.append((item_id, f"{current_path} / {name}"))
                        continue

                    if item_id in seen_files:
                        continue
                    if mime_type not in SUPPORTED_MIME_TYPES and not name.lower().endswith(
                        SUPPORTED_EXTENSIONS
                    ):
                        continue

                    seen_files.add(item_id)
                    web_link = (
                        item.get("webViewLink") or f"https://drive.google.com/file/d/{item_id}/view"
                    )
                    thumb_link = item.get("thumbnailLink")
                    fast_url = _upgrade_lh3_size(thumb_link, "s480") if thumb_link else None
                    preview_url = _upgrade_lh3_size(thumb_link, "s1200") if thumb_link else None
                    download_url = (
                        f"https://www.googleapis.com/drive/v3/files/{item_id}?alt=media&key={self.api_key}"
                    )
                    images.append(
                        DriveImageFile(
                            file_id=item_id,
                            name=name,
                            mime_type=mime_type or "image/jpeg",
                            web_view_link=web_link,
                            download_url=download_url,
                            folder_id=current_id,
                            folder_path=current_path,
                            fast_index_url=fast_url,
                            preview_lh3_url=preview_url,
                        )
                    )
                    if len(images) >= self.max_images:
                        break

                page_token = response.get("nextPageToken")
                if not page_token:
                    break

        return images

    async def _list_public_embedded_recursive(
        self,
        root_folder_id: str,
        root_name: str,
        on_progress: Optional[Callable[[int, int], Awaitable[None]]] = None,
    ) -> list[DriveImageFile]:
        """Concurrently crawl all public Drive subfolders via embeddedfolderview."""
        visited_folders: set[str] = set()
        seen_files: set[str] = set()
        images: list[DriveImageFile] = []
        queue: list[tuple[str, str]] = [(root_folder_id, root_name)]

        limits = httpx.Limits(max_connections=30, max_keepalive_connections=20)
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, limits=limits) as client:
            while queue and len(images) < self.max_images:
                batch: list[tuple[str, str]] = []
                while queue and len(batch) < 10:
                    fid, fpath = queue.pop(0)
                    if fid not in visited_folders:
                        visited_folders.add(fid)
                        batch.append((fid, fpath))

                if not batch:
                    break

                async def fetch_one(fid: str, fpath: str):
                    url = f"https://drive.google.com/embeddedfolderview?id={fid}#grid"
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        logger.warning("Failed listing Drive folder %s (HTTP %s)", fid, resp.status_code)
                        return [], []
                    return _parse_embedded_folder_html(resp.text, fid, fpath)

                results = await asyncio.gather(*(fetch_one(fid, p) for fid, p in batch))
                for subfolders, found_imgs in results:
                    for sub_id, sub_path in subfolders:
                        if sub_id not in visited_folders:
                            queue.append((sub_id, sub_path))
                    for img in found_imgs:
                        if img.file_id not in seen_files:
                            seen_files.add(img.file_id)
                            images.append(img)
                            if len(images) >= self.max_images:
                                break

                if on_progress:
                    await on_progress(len(visited_folders), len(images))

        return images

    async def download_image_bytes(
        self,
        image_file: DriveImageFile,
        client: Optional[httpx.AsyncClient] = None,
        prefer_fast: bool = False,
    ) -> bytes:
        """
        Download image bytes from Google Drive.
        When prefer_fast=True, uses the fast ~480px CDN thumbnail URL for rapid indexing.
        """
        urls_to_try: list[str] = []
        if prefer_fast and image_file.fast_index_url:
            urls_to_try.append(image_file.fast_index_url)
            urls_to_try.append(_upgrade_lh3_size(image_file.fast_index_url, "s480"))
        else:
            urls_to_try.append(image_file.download_url)
            if image_file.preview_lh3_url:
                urls_to_try.append(_upgrade_lh3_size(image_file.preview_lh3_url, "s0"))

        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)

        try:
            last_exc: Optional[Exception] = None
            for url in urls_to_try:
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    ctype = resp.headers.get("content-type", "").lower()
                    if "text/html" in ctype:
                        # Google Drive virus-scan interstitial for large files: extract direct link if present
                        confirm_match = re.search(
                            r'href="(/uc\?export=download[^"]+)"', resp.text
                        )
                        if confirm_match:
                            direct = "https://drive.google.com" + html.unescape(confirm_match.group(1))
                            resp2 = await client.get(direct)
                            resp2.raise_for_status()
                            if "text/html" not in resp2.headers.get("content-type", "").lower():
                                return resp2.content
                        continue
                    return resp.content
                except Exception as exc:
                    last_exc = exc
            raise last_exc or RuntimeError(f"Failed downloading {image_file.name}")
        finally:
            if owns_client:
                await client.aclose()
