"""Pydantic schemas for curated documents, passages, lineage, and snapshot freshness."""

from datetime import datetime

from pydantic import BaseModel, Field

from src.shared.dto import PassageSummary
from src.shared.enums import AuthorityTier, PolicyFamily

__all__ = [
    "DocumentLineageResponse",
    "PassageSummary",
    "SnapshotAgeResponse",
]


class DocumentLineageResponse(BaseModel):
    """Document header and chronological version lineage (including superseded/withdrawn)."""

    document_id: str
    title: str
    policy_family: PolicyFamily
    authority_tier: AuthorityTier
    owner: str
    versions: list[dict[str, object]] = Field(default_factory=list)


class SnapshotAgeResponse(BaseModel):
    """Latest ingestion freshness metric shown on user & admin screens (DAT 02, OPS 01)."""

    last_successful_import_at: datetime | None = None
    snapshot_age_hours: float | None = None
    snapshot_age_seconds: int | None = None
    staleness_threshold_hours: int
    is_stale: bool
