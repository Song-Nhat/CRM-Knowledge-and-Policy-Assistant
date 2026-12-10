"""Pydantic schemas for KNW 07 5-reason feedback and KNW 06 review queue."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from src.shared.enums import FeedbackReason


class FeedbackCreateRequest(BaseModel):
    """Staff feedback submission constrained to KNW 07 categories (never auto-updates rules)."""

    task_id: str = Field(..., min_length=1, max_length=64)
    answer_package_id: str | None = None
    reason: FeedbackReason
    unanswered_topic: str | None = Field(default=None, max_length=255)
    comment: str = Field(..., min_length=3, max_length=2000)

    @field_validator("task_id", "comment", mode="before")
    @classmethod
    def _strip_required_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class FeedbackCandidateResponse(BaseModel):
    """Governed feedback candidate awaiting steward & owner review."""

    id: str
    task_id: str
    answer_package_id: str | None = None
    reporter_id: str
    reason: FeedbackReason
    unanswered_topic: str | None = None
    comment: str
    candidate_status: str
    auto_applied: bool = False
    created_at: datetime


class UnansweredTopicCount(BaseModel):
    """Anonymous aggregated topic frequency, suppressed until k=5."""

    topic: str
    count: int = Field(..., ge=5)


class CurationExportResponse(BaseModel):
    """PII-redacted manual curation queue for Steward/Policy Owner review (KNW 06)."""

    exported_at_vn: datetime
    auto_applied: Literal[False] = False
    total_candidates: int = Field(..., ge=0)
    k_anonymity_threshold: int = Field(default=5, ge=5)
    candidates: list[FeedbackCandidateResponse] = Field(default_factory=list)
    unanswered_topics: list[UnansweredTopicCount] = Field(default_factory=list)
