"""
Anti-spoofing liveness detection service.

Supports:
- Blink detection (dlib 68-landmark EAR, YuNet eye-patch dynamics, or OpenCV Haar eyes)
- Head turn challenge (dlib pose, YuNet nose-to-eyes offset, or face centroid shift)
- Smile challenge (YuNet mouth-width ratio or Haar smile detector)
- Texture anti-spoofing check (rejects static/frozen frames and flat/blurry captures)
"""

import logging
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.spatial import distance as dist

from config import get_settings

logger = logging.getLogger(__name__)

try:
    import dlib  # type: ignore

    _DLIB_DETECTOR = dlib.get_frontal_face_detector()
    _predictor_path = Path(get_settings().shape_predictor_path)
    _DLIB_PREDICTOR = (
        dlib.shape_predictor(str(_predictor_path)) if _predictor_path.exists() else None
    )
except ImportError:
    dlib = None
    _DLIB_DETECTOR = None
    _DLIB_PREDICTOR = None

_thread_local = threading.local()


def _get_yunet_detector():
    settings = get_settings()
    if not settings.yunet_model_path.exists():
        return None
    if not hasattr(_thread_local, "liveness_yunet"):
        _thread_local.liveness_yunet = cv2.FaceDetectorYN.create(
            str(settings.yunet_model_path), "", (320, 320), 0.65, 0.3, 100
        )
    return _thread_local.liveness_yunet


def _get_cascades():
    if not hasattr(_thread_local, "face_cascade"):
        _thread_local.face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        _thread_local.eye_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_eye.xml"
        )
        _thread_local.smile_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_smile.xml"
        )
    return (
        _thread_local.face_cascade,
        _thread_local.eye_cascade,
        _thread_local.smile_cascade,
    )


def calculate_eye_aspect_ratio(eye_landmarks: list[tuple[int, int]]) -> float:
    """Compute Eye Aspect Ratio (EAR) from 6 eye landmark coordinates."""
    v1 = dist.euclidean(eye_landmarks[1], eye_landmarks[5])
    v2 = dist.euclidean(eye_landmarks[2], eye_landmarks[4])
    h = dist.euclidean(eye_landmarks[0], eye_landmarks[3])
    if h <= 1e-6:
        return 0.0
    return float((v1 + v2) / (2.0 * h))


def check_head_turn(landmarks: Any) -> bool:
    """Detect if user turned head left/right based on nose tip offset relative to cheeks."""
    nose_tip_x = landmarks.part(30).x
    left_cheek_x = landmarks.part(1).x
    right_cheek_x = landmarks.part(15).x
    face_width = right_cheek_x - left_cheek_x
    if face_width <= 0:
        return False
    nose_offset = abs(nose_tip_x - left_cheek_x - face_width / 2.0)
    return bool(nose_offset > face_width * 0.15)


def analyze_texture_antispoof(frames_rgb: list[np.ndarray]) -> tuple[bool, dict[str, Any]]:
    """
    Analyze frames to reject static photos-of-photos, flat printed sheets,
    or replayed identical frames.
    """
    if len(frames_rgb) < 2:
        return False, {"reason": "Need at least 5 live frames for anti-spoofing analysis"}

    grays = [cv2.cvtColor(cv2.resize(f, (256, 256)), cv2.COLOR_RGB2GRAY) for f in frames_rgb]

    frame_diffs = [
        float(np.mean(cv2.absdiff(grays[i], grays[i - 1]))) for i in range(1, len(grays))
    ]
    avg_motion = float(np.mean(frame_diffs))
    max_motion = float(np.max(frame_diffs))

    lap_vars = [float(cv2.Laplacian(g, cv2.CV_64F).var()) for g in grays]
    avg_sharpness = float(np.mean(lap_vars))

    metrics = {
        "frame_count": len(frames_rgb),
        "avg_interframe_diff": round(avg_motion, 3),
        "max_interframe_diff": round(max_motion, 3),
        "avg_sharpness": round(avg_sharpness, 2),
    }

    if max_motion < 0.75:
        metrics["reason"] = "Static frames detected (possible photo spoofing)"
        return False, metrics

    if avg_motion < 0.25:
        metrics["reason"] = "Insufficient continuous live motion detected"
        return False, metrics

    if avg_sharpness < 14.0:
        metrics["reason"] = "Image too flat or blurry for depth verification"
        return False, metrics

    if len(frames_rgb) < 5:
        metrics["reason"] = "Need at least 5 live frames for anti-spoofing analysis"
        return False, metrics

    return True, metrics


def _detect_primary_yunet_face(frame_rgb: np.ndarray):
    detector = _get_yunet_detector()
    if detector is None:
        return None
    h, w = frame_rgb.shape[:2]
    bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
    detector.setInputSize((w, h))
    _, faces = detector.detect(bgr)
    if faces is None or len(faces) == 0:
        return None
    return max(faces, key=lambda f: f[2] * f[3])


def _detect_face_boxes_cv(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    face_cascade, _, _ = _get_cascades()
    min_dim = max(30, min(gray.shape[:2]) // 8)
    boxes = face_cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=4, minSize=(min_dim, min_dim)
    )
    return [(int(x), int(y), int(w), int(h)) for (x, y, w, h) in boxes]


def detect_blink(video_frames_rgb: list[np.ndarray]) -> tuple[bool, dict[str, Any]]:
    """Analyze RGB frames for a natural blink / eye-region motion."""
    if _DLIB_DETECTOR is not None and _DLIB_PREDICTOR is not None:
        ear_values: list[float] = []
        for frame in video_frames_rgb:
            gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
            faces = _DLIB_DETECTOR(gray)
            if len(faces) > 0:
                landmarks = _DLIB_PREDICTOR(gray, faces[0])
                left_eye = [(landmarks.part(i).x, landmarks.part(i).y) for i in range(36, 42)]
                right_eye = [(landmarks.part(i).x, landmarks.part(i).y) for i in range(42, 48)]
                ear = (
                    calculate_eye_aspect_ratio(left_eye) + calculate_eye_aspect_ratio(right_eye)
                ) / 2.0
                ear_values.append(ear)

        low_ear_count = 0
        blink_detected = False
        for ear in ear_values:
            if ear < 0.21:
                low_ear_count += 1
            elif low_ear_count >= 1 and ear > 0.24:
                blink_detected = True
                break
        return blink_detected, {"method": "dlib_ear", "ear_samples": len(ear_values)}

    _, eye_cascade, _ = _get_cascades()
    eye_counts: list[int] = []
    eye_band_means: list[float] = []
    face_frames = 0

    for frame in video_frames_rgb:
        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        yface = _detect_primary_yunet_face(frame)
        if yface is not None:
            face_frames += 1
            x, y, w, h = [max(0, int(v)) for v in yface[:4]]
            upper_face = gray[y : y + int(h * 0.55), x : x + w]
        else:
            boxes = _detect_face_boxes_cv(gray)
            if not boxes:
                continue
            face_frames += 1
            x, y, w, h = max(boxes, key=lambda b: b[2] * b[3])
            upper_face = gray[y : y + int(h * 0.55), x : x + w]

        if upper_face.size == 0:
            continue
        eyes = eye_cascade.detectMultiScale(upper_face, scaleFactor=1.1, minNeighbors=3)
        eye_counts.append(len(eyes))
        eye_band_means.append(float(np.mean(upper_face)))

    if face_frames < 3:
        return False, {"method": "opencv_eye", "reason": "Face not clearly visible. Center your face in good lighting."}

    saw_open = any(c >= 1 for c in eye_counts)
    saw_closed = any(c == 0 for c in eye_counts)
    eye_std = float(np.std(eye_band_means)) if eye_band_means else 0.0
    blink_detected = (saw_open and saw_closed) or (eye_std > 0.95)
    return blink_detected, {
        "method": "opencv_eye",
        "face_frames": face_frames,
        "eye_std": round(eye_std, 3),
    }


def detect_head_turn_challenge(
    video_frames_rgb: list[np.ndarray], direction: str
) -> tuple[bool, dict[str, Any]]:
    """Verify head turn (left/right) across frames using landmarks or face tracking."""
    if _DLIB_DETECTOR is not None and _DLIB_PREDICTOR is not None:
        turn_hits = 0
        for frame in video_frames_rgb:
            gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
            faces = _DLIB_DETECTOR(gray)
            if len(faces) > 0:
                landmarks = _DLIB_PREDICTOR(gray, faces[0])
                if check_head_turn(landmarks):
                    turn_hits += 1
        return turn_hits >= 1, {"method": "dlib_pose", "turn_hits": turn_hits}

    centers_x: list[float] = []
    nose_ratios: list[float] = []
    for frame in video_frames_rgb:
        yface = _detect_primary_yunet_face(frame)
        if yface is not None:
            x, _, w, _ = yface[:4]
            right_eye_x, left_eye_x, nose_x = yface[4], yface[6], yface[8]
            eye_mid = (right_eye_x + left_eye_x) / 2.0
            eye_span = max(1.0, abs(left_eye_x - right_eye_x))
            nose_ratios.append(float((nose_x - eye_mid) / eye_span))
            centers_x.append(float((x + w / 2.0) / max(1, frame.shape[1])))
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        boxes = _detect_face_boxes_cv(gray)
        if boxes:
            x, _, w, _ = max(boxes, key=lambda b: b[2] * b[3])
            centers_x.append((x + w / 2.0) / max(1, gray.shape[1]))

    if len(centers_x) < 3:
        return False, {"method": "opencv_turn", "reason": "Face not tracked across frames"}

    shift = max(centers_x) - min(centers_x)
    nose_shift = (max(nose_ratios) - min(nose_ratios)) if len(nose_ratios) >= 3 else 0.0
    passed = shift >= 0.03 or nose_shift >= 0.08
    return passed, {
        "method": "yunet_turn" if nose_ratios else "opencv_turn",
        "direction": direction,
        "horizontal_shift": round(shift, 4),
        "nose_shift": round(nose_shift, 4),
    }


def detect_smile_challenge(video_frames_rgb: list[np.ndarray]) -> tuple[bool, dict[str, Any]]:
    """Verify smile expression via mouth-width ratio (YuNet landmarks) or Haar smile cascade."""
    _, _, smile_cascade = _get_cascades()
    smile_hits = 0
    face_frames = 0
    mouth_ratios: list[float] = []

    for frame in video_frames_rgb:
        yface = _detect_primary_yunet_face(frame)
        if yface is not None:
            face_frames += 1
            right_eye_x, left_eye_x = yface[4], yface[6]
            right_mouth_x, left_mouth_x = yface[10], yface[12]
            eye_dist = max(1.0, abs(left_eye_x - right_eye_x))
            mouth_w = abs(left_mouth_x - right_mouth_x)
            ratio = float(mouth_w / eye_dist)
            mouth_ratios.append(ratio)
            if ratio >= 0.78:
                smile_hits += 1
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        boxes = _detect_face_boxes_cv(gray)
        if not boxes:
            continue
        face_frames += 1
        x, y, w, h = max(boxes, key=lambda b: b[2] * b[3])
        lower_face = gray[y + int(h * 0.5) : y + h, x : x + w]
        smiles = smile_cascade.detectMultiScale(
            lower_face, scaleFactor=1.3, minNeighbors=8, minSize=(max(15, w // 4), max(10, h // 8))
        )
        if len(smiles) > 0:
            smile_hits += 1

    if face_frames < 3:
        return False, {"method": "opencv_smile", "reason": "Face not clearly visible"}

    mouth_delta = (max(mouth_ratios) - min(mouth_ratios)) if len(mouth_ratios) >= 3 else 0.0
    passed = smile_hits >= 2 or mouth_delta >= 0.05
    return passed, {
        "method": "yunet_smile" if mouth_ratios else "opencv_smile",
        "smile_hits": smile_hits,
        "mouth_delta": round(mouth_delta, 4),
    }


def verify_liveness(
    video_frames_rgb: list[np.ndarray],
    challenge_type: str = "blink",
) -> dict[str, Any]:
    """Run full anti-spoofing + challenge verification on captured video frames."""
    texture_ok, texture_metrics = analyze_texture_antispoof(video_frames_rgb)
    if not texture_ok:
        return {
            "liveness_passed": False,
            "reason": texture_metrics.get("reason", "Anti-spoofing check failed"),
            "details": {"texture": texture_metrics},
        }

    if challenge_type == "blink":
        challenge_ok, challenge_details = detect_blink(video_frames_rgb)
    elif challenge_type in ("turn-left", "turn-right"):
        challenge_ok, challenge_details = detect_head_turn_challenge(video_frames_rgb, challenge_type)
    elif challenge_type == "smile":
        challenge_ok, challenge_details = detect_smile_challenge(video_frames_rgb)
    else:
        challenge_ok, challenge_details = detect_blink(video_frames_rgb)

    if not challenge_ok:
        return {
            "liveness_passed": False,
            "reason": challenge_details.get(
                "reason", f"Liveness challenge '{challenge_type}' not detected. Please try again."
            ),
            "details": {"texture": texture_metrics, "challenge": challenge_details},
        }

    return {
        "liveness_passed": True,
        "reason": "Liveness verified",
        "details": {"texture": texture_metrics, "challenge": challenge_details},
    }
