"""Shared domain-neutral DTOs decoupled from module packages (CONST Architectural Constraint)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from src.shared.enums import PolicyLifecycleStatus


class AnswerCitation(BaseModel):
    """Verified clickable citation anchored to a curated document passage."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    document_version_id: str
    passage_id: str
    title: str
    page_number: int = Field(..., ge=1)
    clause_ref: str
    quoted_text: str
    evidence_url: str
    effective_date: date | None = None
    owner: str | None = None


class PassageSummary(BaseModel):
    """Curated passage representation guarded by audience & lifecycle filtering."""

    passage_id: str
    document_id: str
    document_version_id: str
    title: str
    content: str = Field(..., max_length=6000)
    source_ref: str
    page_number: int = Field(..., ge=1)
    clause_ref: str
    language: str = "vi"
    scope: str
    audience: list[str]
    status: PolicyLifecycleStatus
    has_essential_attachments: bool
    effective_from: datetime
    effective_to: datetime | None = None
    supersedes: str | None = None
    is_tombstoned: bool = False


__all__ = ["AnswerCitation", "PassageSummary"]
