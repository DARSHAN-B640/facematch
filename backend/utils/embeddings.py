"""Image decoding, thumbnail encoding, and embedding similarity helpers."""

import base64
import io
import logging
from typing import Sequence

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP", "MPO"}


def validate_and_load_image(image_bytes: bytes) -> np.ndarray:
    """
    Validate raw image bytes via Pillow and return an RGB uint8 numpy array.
    Raises ValueError if the payload is not a supported image format.
    """
    if not image_bytes:
        raise ValueError("Empty image payload")

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            if img.format not in ALLOWED_IMAGE_FORMATS:
                raise ValueError(f"Unsupported image format: {img.format}")
            # Normalize EXIF orientation so rotated mobile photos align properly
            img = ImageOps.exif_transpose(img)
            rgb_img = img.convert("RGB")
            return np.asarray(rgb_img, dtype=np.uint8)
    except UnidentifiedImageError as exc:
        raise ValueError("Invalid or corrupted image file") from exc


def decode_base64_image(data: str) -> np.ndarray:
    """
    Decode a base64 image string (with or without data URL prefix) into RGB numpy array.
    """
    if not data or not isinstance(data, str):
        raise ValueError("Image data must be a non-empty base64 string")

    payload = data.strip()
    if "," in payload and payload.startswith("data:"):
        header, payload = payload.split(",", 1)
        if "image/" not in header.lower():
            raise ValueError("Data URL does not represent an image")

    try:
        raw_bytes = base64.b64decode(payload, validate=True)
    except Exception:
        # Fallback for unpadded or whitespace-containing base64
        try:
            raw_bytes = base64.b64decode(payload)
        except Exception as exc:
            raise ValueError("Malformed base64 image payload") from exc

    return validate_and_load_image(raw_bytes)


def encode_thumbnail(face_rgb: np.ndarray, size: tuple[int, int] = (150, 150)) -> str:
    """
    Crop/resize an RGB face numpy array and encode it as a JPEG base64 string.
    """
    if face_rgb.size == 0:
        raise ValueError("Cannot encode empty face crop")

    img = Image.fromarray(face_rgb.astype(np.uint8))
    img.thumbnail(size)
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=82)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def compute_euclidean_distance(
    embedding_a: Sequence[float] | np.ndarray,
    embedding_b: Sequence[float] | np.ndarray,
) -> float:
    """Compute Euclidean distance between two face embedding vectors."""
    vec_a = np.asarray(embedding_a, dtype=np.float32)
    vec_b = np.asarray(embedding_b, dtype=np.float32)
    if vec_a.shape != vec_b.shape:
        raise ValueError(f"Embedding dimension mismatch: {vec_a.shape} vs {vec_b.shape}")
    return float(np.linalg.norm(vec_a - vec_b))


def compute_similarity_score(distance: float) -> float:
    """
    Convert Euclidean distance (0 = identical) into a [0.0, 1.0] similarity score.
    Scaled so dlib's standard 0.6 distance cutoff maps directly to 0.60 (60%).
    """
    return float(max(0.0, min(1.0, 1.0 - (distance / 1.5))))
