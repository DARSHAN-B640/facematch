"""Pydantic models for public scan sessions, liveness checks, and match results."""

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


ChallengeType = Literal["blink", "turn-left", "turn-right", "smile"]


class ScanInitiateResponse(BaseModel):
    session_token: str
    challenge_type: ChallengeType
    challenge_prompt: str
    expires_in: int
    liveness_timeout: int


class VerifyLivenessRequest(BaseModel):
    session_token: str = Field(..., min_length=8)
    video_frames: list[str] = Field(..., min_length=5, max_length=30)


class VerifyLivenessResponse(BaseModel):
    liveness_passed: bool
    next_step: str
    reason: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)


class ScanSubmitRequest(BaseModel):
    session_token: str = Field(..., min_length=8)
    selfie_image: str = Field(..., min_length=10)
    selfie_frames: list[str] = Field(default_factory=list, max_length=10)


class MatchResult(BaseModel):
    embedding_id: str
    image_url: str
    image_filename: str
    confidence: float
    distance: float
    thumbnail: str
    preview_url: str = ""
    download_url: str = ""
    drive_location: Optional[str] = None
    drive_folder_url: Optional[str] = None
    source_type: str = "google_drive"
    label: Optional[str] = None


class ScanSubmitResponse(BaseModel):
    status: Literal["complete", "indexing", "queued"] = "complete"
    session_token: Optional[str] = None
    matches: list[MatchResult] = Field(default_factory=list)
    total_faces_searched: int = 0
    processing_time_ms: float = 0.0
    progress: Optional[dict[str, Any]] = None
    queue_position: Optional[int] = None
    queue_length: Optional[int] = None

