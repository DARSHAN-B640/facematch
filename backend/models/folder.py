"""Pydantic models for admin folder indexing, manual uploads, and face management."""

from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field


class AdminAuthRequest(BaseModel):
    password: str = Field(..., min_length=1)


class GoogleOAuthCallbackRequest(BaseModel):
    code: str = Field(..., min_length=4)
    state: str = Field(..., min_length=8)
    redirect_uri: str = Field(..., min_length=8)


class AdminAuthResponse(BaseModel):
    session_token: str
    expires_at: datetime
    admin: Optional[dict] = None


class EventCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    event_date: str = Field(..., min_length=1, max_length=40)
    creator_name: str = Field(..., min_length=1, max_length=100)


class IndexFolderRequest(BaseModel):
    drive_url: str = Field(..., min_length=10)
    event_id: Optional[str] = None


class IndexFolderResponse(BaseModel):
    job_id: str
    status: Literal["queued", "pending", "indexing", "complete", "error"]


class AutoSyncUpdateRequest(BaseModel):
    auto_sync_minutes: int = Field(..., ge=0, le=1440)


class FolderRecord(BaseModel):
    id: str
    source_type: Literal["google_drive", "manual_upload", "manual_selfie"] = "google_drive"
    drive_url: Optional[str] = None
    drive_folder_id: Optional[str] = None
    status: Literal["pending", "indexing", "complete", "error"]
    image_count: int = 0
    face_count: int = 0
    error_message: Optional[str] = None
    created_at: datetime


class AdminSelfieRequest(BaseModel):
    selfie_image: str = Field(..., min_length=10)
    check_liveness: bool = False
    video_frames: Optional[list[str]] = None
    label: Optional[str] = None
    event_id: Optional[str] = None


class AdminScanRequest(BaseModel):
    selfie_image: str = Field(..., min_length=10)
    check_liveness: bool = False
    video_frames: Optional[list[str]] = None
    event_id: Optional[str] = None


class FaceEmbeddingUpdate(BaseModel):
    image_filename: Optional[str] = None
    image_url: Optional[str] = None
    label: Optional[str] = None

