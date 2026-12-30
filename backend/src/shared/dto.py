"""Shared domain-neutral DTOs decoupled from module packages (CONST Architectural Constraint)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from src.shared.enums import (
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)


class CriticalFieldItem(BaseModel):
    """Typed structured policy parameter rendered deterministically by UI & validation.

    Strictly frozen under Gate G1, SRS Mục 4.3, SRS-FR-06.1 [CKPA-17].
    """

    model_config = ConfigDict(extra="forbid")

    field_id: str
    policy_id: str
    policy_version_id: str
    document_version_id: str
    field_name: str
    field_type: CriticalFieldType
    operator: ComparisonOperator
    value: str
    unit: str | None = None
    currency: str | None = None
    approval_role: str
    time_limit: str | None = None
    exception_condition: str | None = None
    required_documents: list[str] = Field(default_factory=list)
    source_clause: str
    status: PolicyLifecycleStatus


class ApplicabilityCandidate(BaseModel):
    """Minimal version candidate evaluated for governing-date and conflict rules."""

    version_id: str
    policy_id: str | None = None
    authority_tier: AuthorityTier
    status: PolicyLifecycleStatus
    effective_from: datetime
    effective_to: datetime | None = None
    scope: str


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


__all__ = [
    "AnswerCitation",
    "ApplicabilityCandidate",
    "CriticalFieldItem",
    "PassageSummary",
]
