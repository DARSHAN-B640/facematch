"""
Face detection, 128-d embedding generation, and vectorized similarity matching service.

Engine priority:
1. `face_recognition` (dlib ResNet-34) when installed
2. OpenCV YuNet (`FaceDetectorYN`) + SFace (`FaceRecognizerSF`) ONNX deep models
3. Thread-local OpenCV Haar cascade + CLAHE descriptor fallback
"""

import io
import logging
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Optional, Sequence

import cv2
import numpy as np
from PIL import Image

from config import get_settings
from services.db import db_manager, utc_now
from utils.embeddings import encode_thumbnail, validate_and_load_image
from utils.media_auth import sign_media_path

logger = logging.getLogger(__name__)

try:
    import face_recognition as dlib_face_recognition  # type: ignore

    HAS_DLIB_FACE_RECOGNITION = True
except ImportError:
    dlib_face_recognition = None
    HAS_DLIB_FACE_RECOGNITION = False

_thread_local = threading.local()

# In-memory vectorized embedding cache keyed by (db_instance_id, version_counter)
_vector_cache: dict[str, Any] = {
    "key": None,
    "engine": None,
    "docs": [],
    "matrix": None,
    "unit_matrix": None,
    "total_docs": 0,
}


def get_active_engine() -> str:
    """Return the active face recognition engine identifier."""
    if HAS_DLIB_FACE_RECOGNITION:
        return "dlib"
    settings = get_settings()
    if settings.yunet_model_path.exists() and settings.sface_model_path.exists():
        return "sface"
    return "opencv_haar"


def _get_thread_yunet_sface():
    """Return thread-local (FaceDetectorYN, FaceRecognizerSF) instances."""
    if not hasattr(_thread_local, "yunet"):
        settings = get_settings()
        _thread_local.yunet = cv2.FaceDetectorYN.create(
            str(settings.yunet_model_path), "", (320, 320), 0.72, 0.3, 5000
        )
        _thread_local.sface = cv2.FaceRecognizerSF.create(
            str(settings.sface_model_path), ""
        )
    return _thread_local.yunet, _thread_local.sface


def _get_thread_haar_cascades() -> tuple[cv2.CascadeClassifier, cv2.CascadeClassifier]:
    """Return thread-local OpenCV Haar cascade classifiers."""
    if not hasattr(_thread_local, "haar_default"):
        _thread_local.haar_default = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        _thread_local.haar_alt = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
        )
    return _thread_local.haar_default, _thread_local.haar_alt


def _get_thread_human_detectors():
    """Return thread-local multi-detector bundle to filter humans out of Decor / No-Face albums."""
    if not hasattr(_thread_local, "human_detectors"):
        settings = get_settings()
        yunet_sensitive = None
        if settings.yunet_model_path.exists():
            yunet_sensitive = cv2.FaceDetectorYN.create(
                str(settings.yunet_model_path), "", (320, 320), 0.35, 0.3, 5000
            )
        profile_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_profileface.xml"
        )
        alt2_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
        )
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        _thread_local.human_detectors = (
            yunet_sensitive,
            profile_cascade,
            alt2_cascade,
            hog,
        )
    return _thread_local.human_detectors


def has_human_presence(image_rgb: np.ndarray) -> bool:
    """
    Return True if any face, side profile, person silhouette, or partial human figure
    is likely present, so No-Face / Decor galleries stay restricted to pure non-human photos.
    """
    if image_rgb is None or image_rgb.size == 0:
        return False

    h, w = image_rgb.shape[:2]
    max_side = max(h, w)
    if max_side < 720:
        scale = 720.0 / float(max_side)
        work_rgb = cv2.resize(
            image_rgb,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_CUBIC,
        )
    elif max_side > 960:
        scale = 960.0 / float(max_side)
        work_rgb = cv2.resize(
            image_rgb,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        work_rgb = image_rgb

    wh, ww = work_rgb.shape[:2]
    bgr = cv2.cvtColor(work_rgb, cv2.COLOR_RGB2BGR)
    yunet_sensitive, profile_cascade, alt2_cascade, hog = _get_thread_human_detectors()

    # 1. Sensitive YuNet catch for small/angled/partially occluded faces (>= 0.58)
    if yunet_sensitive is not None:
        yunet_sensitive.setInputSize((ww, wh))
        _, faces = yunet_sensitive.detect(bgr)
        if faces is not None and len(faces) > 0:
            if any(float(face[-1]) >= 0.58 for face in faces):
                return True

    # 2. Haar frontal alt2 & side-profile cascades (normal + horizontally mirrored)
    gray = cv2.equalizeHist(cv2.cvtColor(work_rgb, cv2.COLOR_RGB2GRAY))
    if not alt2_cascade.empty():
        alt_hits = alt2_cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24)
        )
        if len(alt_hits) > 0:
            return True

    if not profile_cascade.empty():
        prof_hits = profile_cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=4, minSize=(24, 24)
        )
        if len(prof_hits) > 0:
            return True
        prof_flip = profile_cascade.detectMultiScale(
            cv2.flip(gray, 1), scaleFactor=1.1, minNeighbors=4, minSize=(24, 24)
        )
        if len(prof_flip) > 0:
            return True

    # 3. HOG full-body / torso pedestrian detector
    if ww >= 64 and wh >= 128:
        _, weights = hog.detectMultiScale(
            bgr, winStride=(8, 8), padding=(8, 8), scale=1.05
        )
        if weights is not None and len(weights) > 0:
            if any(float(weight) >= 0.55 for weight in np.ravel(weights)):
                return True

    return False


def _extract_opencv_128d_embedding(face_rgb: np.ndarray) -> list[float]:
    """Fallback 128-d descriptor when neither dlib nor SFace ONNX models are available."""
    h, w = face_rgb.shape[:2]
    my, mx = max(0, int(h * 0.1)), max(0, int(w * 0.1))
    inner = face_rgb[my : h - my or h, mx : w - mx or w]
    if inner.size == 0:
        inner = face_rgb

    gray = cv2.cvtColor(inner, cv2.COLOR_RGB2GRAY)
    resized = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    normalized = clahe.apply(resized).astype(np.float32) / 255.0

    grid_stats: list[float] = []
    for r in range(0, 64, 16):
        for c in range(0, 64, 16):
            patch = normalized[r : r + 16, c : c + 16]
            grid_stats.append(float(np.mean(patch)))
            grid_stats.append(float(np.std(patch)))

    gx = cv2.Sobel(normalized, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(normalized, cv2.CV_32F, 0, 1, ksize=3)
    mag, angle = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    grad_hist: list[float] = []
    for r in (0, 32):
        for c in (0, 32):
            ang_patch = angle[r : r + 32, c : c + 32]
            mag_patch = mag[r : r + 32, c : c + 32]
            hist, _ = np.histogram(ang_patch, bins=8, range=(0.0, 360.0), weights=mag_patch)
            hist_norm = np.linalg.norm(hist) + 1e-6
            grad_hist.extend((hist / hist_norm).tolist())

    dct = cv2.dct(normalized)
    low_dct = dct[:8, :8].flatten()[1:]
    rgb_norm = cv2.resize(face_rgb, (32, 32)).astype(np.float32) / 255.0
    color_diff = float(np.mean(rgb_norm[:, :, 0] - rgb_norm[:, :, 2]))

    vec = np.concatenate(
        [
            np.asarray(grid_stats, dtype=np.float32),
            np.asarray(grad_hist, dtype=np.float32),
            np.asarray(low_dct, dtype=np.float32) * 0.25,
            np.asarray([color_diff], dtype=np.float32),
        ]
    )
    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec = vec / norm
    return vec.astype(float).tolist()


def detect_faces_and_embeddings(
    image_rgb: np.ndarray,
    thumb_size: tuple[int, int] = (120, 120),
) -> list[tuple[tuple[int, int, int, int], list[float], str]]:
    """
    Detect faces in an RGB image and return list of
    ((top, right, bottom, left), 128-d embedding, base64_thumbnail).
    """
    engine = get_active_engine()
    height, width = image_rgb.shape[:2]

    if engine == "dlib":
        locations = dlib_face_recognition.face_locations(image_rgb)
        encodings = dlib_face_recognition.face_encodings(image_rgb, locations)
        results = []
        for (top, right, bottom, left), enc in zip(locations, encodings):
            crop = image_rgb[max(0, top) : bottom, max(0, left) : right]
            if crop.size == 0:
                continue
            thumb = encode_thumbnail(crop, size=thumb_size)
            results.append(((top, right, bottom, left), enc.tolist(), thumb))
        return results

    if engine == "sface":
        yunet, sface = _get_thread_yunet_sface()
        bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
        yunet.setInputSize((width, height))
        _, faces = yunet.detect(bgr)
        if faces is None or len(faces) == 0:
            return []

        results = []
        for face in faces:
            x, y, w, h = [int(v) for v in face[:4]]
            score = float(face[-1])
            if score < 0.72 or w < 20 or h < 20:
                continue

            aligned = sface.alignCrop(bgr, face)
            feat = sface.feature(aligned).flatten().astype(np.float32)
            norm = float(np.linalg.norm(feat))
            if norm > 1e-8:
                feat = feat / norm

            # Pad crop slightly so face thumbnails look natural
            pad_x = int(w * 0.15)
            pad_y = int(h * 0.15)
            top = max(0, y - pad_y)
            left = max(0, x - pad_x)
            bottom = min(height, y + h + pad_y)
            right = min(width, x + w + pad_x)
            crop = image_rgb[top:bottom, left:right]
            if crop.size == 0:
                continue

            thumb = encode_thumbnail(crop, size=thumb_size)
            results.append(
                (
                    (max(0, y), min(width, x + w), min(height, y + h), max(0, x)),
                    feat.astype(float).tolist(),
                    thumb,
                )
            )
        return results

    # Haar fallback (thread-local classifiers)
    face_cascade, alt_cascade = _get_thread_haar_cascades()
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)
    min_dim = max(28, min(gray.shape[:2]) // 12)
    detections = face_cascade.detectMultiScale(
        gray, scaleFactor=1.12, minNeighbors=5, minSize=(min_dim, min_dim)
    )
    if len(detections) == 0 and not alt_cascade.empty():
        detections = alt_cascade.detectMultiScale(
            gray, scaleFactor=1.12, minNeighbors=4, minSize=(min_dim, min_dim)
        )

    results = []
    for x, y, w, h in detections:
        top = max(0, int(y))
        left = max(0, int(x))
        bottom = min(height, int(y + h))
        right = min(width, int(x + w))
        crop = image_rgb[top:bottom, left:right]
        if crop.size == 0:
            continue
        embedding = _extract_opencv_128d_embedding(crop)
        thumb = encode_thumbnail(crop, size=thumb_size)
        results.append(((top, right, bottom, left), embedding, thumb))
    return results


def save_media_bytes(image_bytes: bytes, folder_id: str, filename: str) -> str:
    """Persist full original image bytes locally so manual uploads can be viewed/downloaded."""
    settings = get_settings()
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(filename).name) or "photo.jpg"
    folder_dir = settings.media_dir / str(folder_id)
    folder_dir.mkdir(parents=True, exist_ok=True)
    dest = folder_dir / f"{uuid.uuid4().hex[:8]}_{safe_name}"
    dest.write_bytes(image_bytes)
    return str(dest)


def save_media_array(image_rgb: np.ndarray, folder_id: str, filename: str) -> str:
    """Encode an RGB array as JPEG and persist it locally for viewing/downloading."""
    buf = io.BytesIO()
    Image.fromarray(image_rgb.astype(np.uint8)).save(buf, format="JPEG", quality=92)
    base_name = Path(filename).stem + ".jpg"
    return save_media_bytes(buf.getvalue(), folder_id, base_name)


def _embedding_docs_from_rgb(
    image_rgb: np.ndarray,
    image_bytes: bytes,
    folder_id: str,
    image_url: str,
    image_filename: str,
    source_type: str = "google_drive",
    label: Optional[str] = None,
    drive_folder_name: Optional[str] = None,
    drive_folder_url: Optional[str] = None,
    drive_file_id: Optional[str] = None,
    preview_lh3_url: Optional[str] = None,
    save_local_copy: bool = False,
    event_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Build database face-embedding documents from an already decoded RGB image array."""
    thumb_size = (96, 96) if source_type == "google_drive" else (150, 150)
    detected = detect_faces_and_embeddings(image_rgb, thumb_size=thumb_size)
    if not detected:
        return []

    media_path = save_media_bytes(image_bytes, folder_id, image_filename) if save_local_copy else None

    drive_location = None
    if source_type == "google_drive":
        folder_display = drive_folder_name or str(folder_id)
        drive_location = f"{folder_display} / {image_filename}"

    now = utc_now()
    engine = get_active_engine()
    docs: list[dict[str, Any]] = []
    for (top, right, bottom, left), embedding, thumbnail in detected:
        docs.append(
            {
                "folder_id": str(folder_id),
                "event_id": str(event_id) if event_id else None,
                "source_type": source_type,
                "engine": engine,
                "image_url": image_url,
                "image_filename": image_filename,
                "label": label,
                "media_path": media_path,
                "drive_folder_name": drive_folder_name,
                "drive_folder_url": drive_folder_url,
                "drive_file_id": drive_file_id,
                "preview_lh3_url": preview_lh3_url,
                "drive_location": drive_location,
                "embedding": embedding,
                "face_location": {
                    "top": int(top),
                    "right": int(right),
                    "bottom": int(bottom),
                    "left": int(left),
                },
                "thumbnail": thumbnail,
                "indexed_at": now,
            }
        )
    return docs


def build_embedding_docs_from_bytes(
    image_bytes: bytes,
    folder_id: str,
    image_url: str,
    image_filename: str,
    source_type: str = "google_drive",
    label: Optional[str] = None,
    drive_folder_name: Optional[str] = None,
    drive_folder_url: Optional[str] = None,
    drive_file_id: Optional[str] = None,
    preview_lh3_url: Optional[str] = None,
    save_local_copy: bool = False,
    event_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """
    Synchronous CPU-bound helper: decode image bytes, detect faces, and return
    database embedding documents ready for batch insert.
    """
    image_rgb = validate_and_load_image(image_bytes)
    return _embedding_docs_from_rgb(
        image_rgb=image_rgb,
        image_bytes=image_bytes,
        folder_id=folder_id,
        image_url=image_url,
        image_filename=image_filename,
        source_type=source_type,
        label=label,
        drive_folder_name=drive_folder_name,
        drive_folder_url=drive_folder_url,
        drive_file_id=drive_file_id,
        preview_lh3_url=preview_lh3_url,
        save_local_copy=save_local_copy,
        event_id=event_id,
    )


def inspect_drive_image_bytes(
    image_bytes: bytes,
    folder_id: str,
    image_url: str,
    image_filename: str,
    drive_folder_name: Optional[str] = None,
    drive_folder_url: Optional[str] = None,
    drive_file_id: Optional[str] = None,
    preview_lh3_url: Optional[str] = None,
    event_id: Optional[str] = None,
) -> tuple[list[dict[str, Any]], bool]:
    """
    Decode Drive image once: return (face_docs, is_pure_decor).
    `is_pure_decor` is True only when 0 indexed faces AND no human presence was detected.
    """
    image_rgb = validate_and_load_image(image_bytes)
    docs = _embedding_docs_from_rgb(
        image_rgb=image_rgb,
        image_bytes=image_bytes,
        folder_id=folder_id,
        image_url=image_url,
        image_filename=image_filename,
        source_type="google_drive",
        drive_folder_name=drive_folder_name,
        drive_folder_url=drive_folder_url,
        drive_file_id=drive_file_id,
        preview_lh3_url=preview_lh3_url,
        save_local_copy=False,
        event_id=event_id,
    )
    if docs:
        return docs, False
    return [], not has_human_presence(image_rgb)


class FaceMatcher:
    """Handles face indexing and fast vectorized embedding similarity search."""

    def __init__(self, threshold: Optional[float] = None) -> None:
        settings = get_settings()
        self.threshold = threshold if threshold is not None else settings.face_match_threshold

    async def index_image_array(
        self,
        image_rgb: np.ndarray,
        folder_id: Any,
        image_url: str,
        image_filename: str,
        source_type: str = "google_drive",
        label: Optional[str] = None,
        media_path: Optional[str] = None,
        drive_folder_name: Optional[str] = None,
        drive_folder_url: Optional[str] = None,
        drive_file_id: Optional[str] = None,
        preview_lh3_url: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> int:
        """
        Detect faces in an RGB image array, generate embeddings + thumbnails,
        and insert them into `face_embeddings`. Returns number of faces stored.
        """
        detected = detect_faces_and_embeddings(image_rgb)
        if not detected:
            return 0

        if not media_path and source_type != "google_drive":
            media_path = save_media_array(image_rgb, str(folder_id), image_filename)

        drive_location = None
        if source_type == "google_drive":
            folder_display = drive_folder_name or str(folder_id)
            drive_location = f"{folder_display} / {image_filename}"

        now = utc_now()
        engine = get_active_engine()
        docs: list[dict[str, Any]] = []
        for (top, right, bottom, left), embedding, thumbnail in detected:
            docs.append(
                {
                    "folder_id": str(folder_id),
                    "event_id": str(event_id) if event_id else None,
                    "source_type": source_type,
                    "engine": engine,
                    "image_url": image_url,
                    "image_filename": image_filename,
                    "label": label,
                    "media_path": media_path,
                    "drive_folder_name": drive_folder_name,
                    "drive_folder_url": drive_folder_url,
                    "drive_file_id": drive_file_id,
                    "preview_lh3_url": preview_lh3_url,
                    "drive_location": drive_location,
                    "embedding": embedding,
                    "face_location": {
                        "top": int(top),
                        "right": int(right),
                        "bottom": int(bottom),
                        "left": int(left),
                    },
                    "thumbnail": thumbnail,
                    "indexed_at": now,
                }
            )

        await db_manager.db.face_embeddings.insert_many(docs)
        return len(docs)

    async def index_image_bytes(
        self,
        image_bytes: bytes,
        folder_id: Any,
        image_url: str,
        image_filename: str,
        source_type: str = "google_drive",
        label: Optional[str] = None,
        drive_folder_name: Optional[str] = None,
        drive_folder_url: Optional[str] = None,
        drive_file_id: Optional[str] = None,
        preview_lh3_url: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> int:
        """Validate raw image bytes, detect faces, and store embeddings."""
        docs = build_embedding_docs_from_bytes(
            image_bytes=image_bytes,
            folder_id=str(folder_id),
            image_url=image_url,
            image_filename=image_filename,
            source_type=source_type,
            label=label,
            drive_folder_name=drive_folder_name,
            drive_folder_url=drive_folder_url,
            drive_file_id=drive_file_id,
            preview_lh3_url=preview_lh3_url,
            save_local_copy=(source_type != "google_drive"),
            event_id=event_id,
        )
        if not docs:
            return 0
        await db_manager.db.face_embeddings.insert_many(docs)
        return len(docs)

    def extract_selfie_embedding(self, selfie_rgb: np.ndarray) -> list[float]:
        """
        Detect the primary face in a user selfie and return its 128-d embedding.
        Raises ValueError if no face is detected.
        """
        detected = detect_faces_and_embeddings(selfie_rgb)
        if not detected:
            raise ValueError("No face detected in selfie. Please center your face in the frame.")

        best = max(
            detected,
            key=lambda item: (item[0][2] - item[0][0]) * (item[0][1] - item[0][3]),
        )
        return best[1]

    def extract_multi_selfie_embeddings(
        self, images_rgb: Sequence[np.ndarray]
    ) -> list[list[float]]:
        """
        Extract normalized embeddings across multiple live selfie frames and prepend
        their normalized centroid vector for stable first-scan recall.
        """
        vectors: list[np.ndarray] = []
        for img in images_rgb[:8]:
            try:
                emb = self.extract_selfie_embedding(img)
                arr = np.asarray(emb, dtype=np.float32)
                norm = float(np.linalg.norm(arr))
                if norm > 1e-8:
                    vectors.append(arr / norm)
            except ValueError:
                continue

        if not vectors:
            raise ValueError("No face detected in the captured selfie frames. Please look at the camera and retry.")

        results: list[list[float]] = []
        if len(vectors) >= 2:
            centroid = np.mean(np.stack(vectors, axis=0), axis=0)
            c_norm = float(np.linalg.norm(centroid))
            if c_norm > 1e-8:
                results.append((centroid / c_norm).astype(float).tolist())

        for vec in vectors:
            results.append(vec.astype(float).tolist())
        return results

    async def find_matches(
        self,
        selfie_encoding: Sequence[float],
        threshold: Optional[float] = None,
        event_id: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Match a single selfie embedding against stored face embeddings."""
        return await self.find_matches_multi(
            [selfie_encoding], threshold=threshold, event_id=event_id
        )

    async def find_matches_multi(
        self,
        selfie_encodings: Sequence[Sequence[float]],
        threshold: Optional[float] = None,
        event_id: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """
        Vectorized multi-pose comparison + ultra-strict anchor expansion so a user's
        first live scan recovers candid/angled event photos without false positives.
        """
        if not selfie_encodings:
            return [], 0
        cutoff = threshold if threshold is not None else self.threshold
        current_engine = get_active_engine()
        expected_dim = len(selfie_encodings[0])
        db = db_manager.db
        db_version = getattr(db, "versions", {}).get("face_embeddings")
        cache_key = (id(db), db_version, current_engine) if db_version is not None else None

        if cache_key is not None and _vector_cache["key"] == cache_key:
            valid_docs = _vector_cache["docs"]
            matrix = _vector_cache["matrix"]
            unit_matrix = _vector_cache["unit_matrix"]
            total_docs = _vector_cache["total_docs"]
        else:
            all_docs = await db.face_embeddings.find(
                {},
                {
                    "embedding": 1,
                    "engine": 1,
                    "event_id": 1,
                    "image_url": 1,
                    "image_filename": 1,
                    "thumbnail": 1,
                    "source_type": 1,
                    "label": 1,
                    "drive_location": 1,
                    "drive_folder_url": 1,
                },
            ).to_list(length=None)
            total_docs = len(all_docs)

            valid_docs = []
            vectors: list[Sequence[float]] = []
            for doc in all_docs:
                doc_engine = doc.get("engine")
                if doc_engine and doc_engine != current_engine:
                    continue
                emb = doc.get("embedding")
                if isinstance(emb, list) and len(emb) == expected_dim:
                    valid_docs.append({k: v for k, v in doc.items() if k != "embedding"})
                    vectors.append(emb)

            if vectors:
                matrix = np.asarray(vectors, dtype=np.float32)
                row_norms = np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-8)
                unit_matrix = matrix / row_norms
            else:
                matrix = None
                unit_matrix = None

            if cache_key is not None:
                _vector_cache.update(
                    {
                        "key": cache_key,
                        "engine": current_engine,
                        "docs": valid_docs,
                        "matrix": matrix,
                        "unit_matrix": unit_matrix,
                        "total_docs": total_docs,
                    }
                )

        if not valid_docs or matrix is None:
            return [], 0

        if event_id:
            event_mask = np.array([d.get("event_id") == event_id for d in valid_docs], dtype=bool)
            if not np.any(event_mask):
                return [], 0
            scoped_indices = np.where(event_mask)[0]
            scoped_matrix = matrix[scoped_indices]
            scoped_unit = unit_matrix[scoped_indices] if unit_matrix is not None else None
            scoped_total = int(len(scoped_indices))
        else:
            scoped_indices = None
            scoped_matrix = matrix
            scoped_unit = unit_matrix
            scoped_total = total_docs

        live_raw = np.asarray(selfie_encodings, dtype=np.float32)
        if live_raw.ndim == 1:
            live_raw = live_raw[None, :]
        live_norms = np.maximum(np.linalg.norm(live_raw, axis=1, keepdims=True), 1e-8)
        live_unit = live_raw / live_norms

        # Min distance across supplied live vectors for reporting & non-SFace fallback
        diff_sq = np.sum((scoped_matrix[:, None, :] - live_raw[None, :, :]) ** 2, axis=2)
        distances = np.sqrt(np.maximum(0.0, np.min(diff_sq, axis=1)))

        if current_engine == "sface" and scoped_unit is not None:
            cos_sims = np.max(scoped_unit @ live_unit.T, axis=1)
            # High-precision SFace curve: cos >= 0.54 -> 90%-100%, cos >= 0.4805 -> 80%+
            similarities = np.where(
                cos_sims >= 0.54,
                0.90 + (cos_sims - 0.54) * (0.10 / 0.24),
                cos_sims * (0.899 / 0.54),
            )
            similarities = np.clip(similarities, 0.0, 1.0)

            # High-confidence DSLR anchor expansion:
            # Recover candid/angled event photos of the exact same verified person by checking
            # similarity against top verified anchors (cos >= 0.62 to live), while STILL
            # requiring direct live similarity >= 0.44 to prevent any identity drift.
            anchor_candidates = np.where(cos_sims >= 0.62)[0]
            if len(anchor_candidates) > 0:
                top_anchor_idx = anchor_candidates[np.argsort(-cos_sims[anchor_candidates])[:6]]
                anchor_unit = scoped_unit[top_anchor_idx]
                anchor_cos = np.max(scoped_unit @ anchor_unit.T, axis=1)
                expanded_mask = (anchor_cos >= 0.62) & (cos_sims >= 0.44)
                expanded_sims = np.where(
                    expanded_mask,
                    np.clip(0.90 + (anchor_cos - 0.62) * (0.06 / 0.38), 0.90, 0.96),
                    0.0,
                )
                similarities = np.maximum(similarities, expanded_sims)
        else:
            # Strict Euclidean mapping so distance <= 0.35 maps to 90% - 100%
            similarities = np.where(
                distances <= 0.35,
                0.90 + (0.35 - distances) * (0.10 / 0.35),
                np.maximum(0.0, 0.899 - (distances - 0.35) * 0.6),
            )
            similarities = np.clip(similarities, 0.0, 1.0)

        matched_indices = np.where(similarities >= cutoff)[0]
        if len(matched_indices) == 0:
            return [], scoped_total

        sorted_indices = matched_indices[np.argsort(-similarities[matched_indices])]

        matches: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for local_idx in sorted_indices:
            orig_idx = int(scoped_indices[int(local_idx)]) if scoped_indices is not None else int(local_idx)
            doc = valid_docs[orig_idx]
            img_url = doc.get("image_url", "")
            dedup_key = img_url or str(doc["_id"])
            if dedup_key in seen_urls:
                continue
            seen_urls.add(dedup_key)

            eid = str(doc["_id"])
            sim = float(similarities[int(local_idx)])
            dist_val = float(distances[int(local_idx)])
            matches.append(
                {
                    "embedding_id": eid,
                    "image_url": img_url,
                    "image_filename": doc.get("image_filename", "Unknown"),
                    "confidence": round(sim * 100.0, 1),
                    "distance": round(dist_val, 4),
                    "thumbnail": doc.get("thumbnail", ""),
                    "preview_url": sign_media_path(eid, for_download=False),
                    "download_url": sign_media_path(eid, for_download=True),
                    "drive_location": doc.get("drive_location"),
                    "drive_folder_url": doc.get("drive_folder_url"),
                    "source_type": doc.get("source_type", "google_drive"),
                    "label": doc.get("label"),
                }
            )

        return matches, scoped_total
