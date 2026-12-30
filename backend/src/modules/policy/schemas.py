"""Pydantic schemas for critical fields, governing-date applicability, and authority tiers [CKPA-17]."""  # noqa: E501

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from src.shared.dto import ApplicabilityCandidate, CriticalFieldItem
from src.shared.enums import (
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
)

__all__ = [
    "ApplicabilityCandidate",
    "ApplicabilityResult",
    "AuthorityEntryResponse",
    "ComparisonOperator",
    "CriticalFieldItem",
    "CriticalFieldType",
    "PolicyFamily",
    "PolicyLifecycleStatus",
    "ThresholdCheckRequest",
    "ThresholdCheckResponse",
]


class AuthorityEntryResponse(BaseModel):
    """Authority matrix entry separating company policy from staff notes (DAT 03)."""

    id: str
    authority_tier: AuthorityTier
    policy_family: PolicyFamily
    owner_name: str
    owner_role: str
    backup_owner: str | None = None
    escalation_sla_hours: int


class ApplicabilityResult(BaseModel):
    """Deterministic applicability and conflict-hold result (DAT 04, DAT 05, OPS 03)."""

    governing_date: date
    timezone: str = "Asia/Ho_Chi_Minh"
    is_historical: bool = False
    is_future_preview: bool = False
    applicable_version_ids: list[str] = Field(default_factory=list)
    has_conflict: bool = False
    hold_reason: str | None = None


class ThresholdCheckRequest(BaseModel):
    """Deterministic threshold comparison input (OPS 04)."""

    operator: ComparisonOperator
    actual_value: Decimal
    threshold_value: str


class ThresholdCheckResponse(BaseModel):
    """Exact code-computed threshold comparison result."""

    satisfied: bool
    operator: ComparisonOperator
    actual_value: Decimal
    threshold_value: str
