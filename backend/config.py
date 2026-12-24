"""Application configuration loaded from environment variables."""

import os
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Settings:
    """Centralized configuration for the FaceMatch backend."""

    def __init__(self) -> None:
        self.google_api_key: str = os.getenv("GOOGLE_API_KEY", "")
        self.google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
        self.google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")

        self.mongodb_uri: str = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
        self.database_name: str = os.getenv("DATABASE_NAME", "facematch")
        self.use_local_db: str = os.getenv("USE_LOCAL_DB", "auto").lower()
        self.local_db_path: Path = Path(
            os.getenv("LOCAL_DB_PATH", str(BASE_DIR / "data" / "facematch_db.json"))
        )
        self.media_dir: Path = Path(
            os.getenv("MEDIA_DIR", str(BASE_DIR / "data" / "media"))
        )

        self.admin_password: str = os.getenv("ADMIN_PASSWORD", "admin123")
        self.admin_session_ttl_hours: int = int(os.getenv("ADMIN_SESSION_TTL_HOURS", "12"))
        allowed_emails_raw = os.getenv("ADMIN_ALLOWED_EMAILS", "")
        self.admin_allowed_emails: list[str] = [
            e.strip().lower() for e in allowed_emails_raw.split(",") if e.strip()
        ]
        oauth_only_env = os.getenv("ADMIN_GOOGLE_OAUTH_ONLY", "auto").lower()
        if oauth_only_env == "true":
            self.admin_google_oauth_only: bool = True
        elif oauth_only_env == "false":
            self.admin_google_oauth_only: bool = False
        else:
            self.admin_google_oauth_only = bool(
                self.google_client_id and self.google_client_secret
            )

        self.face_match_threshold: float = float(os.getenv("FACE_MATCH_THRESHOLD", "0.75"))
        self.max_images_per_folder: int = int(os.getenv("MAX_IMAGES_PER_FOLDER", "10000"))
        self.shape_predictor_path: str = os.getenv(
            "SHAPE_PREDICTOR_PATH",
            str(BASE_DIR / "models_data" / "shape_predictor_68_face_landmarks.dat"),
        )
        self.yunet_model_path: Path = Path(
            os.getenv(
                "YUNET_MODEL_PATH",
                str(BASE_DIR / "models_data" / "face_detection_yunet_2023mar.onnx"),
            )
        )
        self.sface_model_path: Path = Path(
            os.getenv(
                "SFACE_MODEL_PATH",
                str(BASE_DIR / "models_data" / "face_recognition_sface_2021dec.onnx"),
            )
        )

        self.scan_rate_limit_per_minute: int = int(os.getenv("SCAN_RATE_LIMIT_PER_MINUTE", "300"))
        self.require_event_for_scan: bool = (
            os.getenv("REQUIRE_EVENT_FOR_SCAN", "true").lower() == "true"
        )
        self.max_concurrent_scans: int = int(os.getenv("MAX_CONCURRENT_SCANS", "16"))
        self.max_scan_queue_size: int = int(os.getenv("MAX_SCAN_QUEUE_SIZE", "300"))
        self.scan_session_ttl_seconds: int = int(os.getenv("SCAN_SESSION_TTL_SECONDS", "300"))
        self.liveness_timeout_seconds: int = int(os.getenv("LIVENESS_TIMEOUT_SECONDS", "30"))
        self.media_signing_secret: str = os.getenv("MEDIA_SIGNING_SECRET", "")
        self.media_url_ttl_seconds: int = int(os.getenv("MEDIA_URL_TTL_SECONDS", "1200"))

        self.frontend_url: str = os.getenv("FRONTEND_URL", "http://localhost:5173")
        self.backend_url: str = os.getenv("BACKEND_URL", "http://localhost:8000")

        allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
        if allowed_origins_env.strip():
            self.allowed_origins: list[str] = [
                origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()
            ]
        else:
            self.allowed_origins = [
                self.frontend_url,
                "https://localhost:5173",
                "http://localhost:5173",
                "https://127.0.0.1:5173",
                "http://127.0.0.1:5173",
                "https://localhost:4173",
                "http://localhost:4173",
            ]


@lru_cache()
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()

