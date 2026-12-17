"""Pydantic schemas for restricted audit inspection, OPS 06 metering, and OPS 08 export."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AuditLogResponse(BaseModel):
    """Serialized restricted audit entry."""

    id: int
    actor_id: str
    actor_role: str
    action: str
    resource_type: str
    resource_id: str
    outcome: str
    detail: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class CostMeterSummaryResponse(BaseModel):
    """Monthly usage & cost meter vs Common Bid Basis bounds (OPS 06)."""

    month_key: str
    total_packages: int
    package_quota: int
    total_llm_calls: int
    llm_call_quota: int
    total_input_tokens: int
    total_output_tokens: int
    hold_count: int
    error_count: int
    total_estimated_cost_vnd: float = Field(default=0.0, ge=0.0)


class TokenBudgetCheckResponse(BaseModel):
    """Hard token budget validation result (OPS 08: <=6000 in incl. instructions, <=900 out)."""

    allowed: bool
    input_tokens: int
    instruction_tokens: int
    total_input_tokens: int
    max_input_tokens: int
    output_tokens: int
    max_output_tokens: int
    silent_truncation_permitted: bool = False
    reason: str | None = None


class OpenExportResponse(BaseModel):
    """Standard non-proprietary exit/handover bundle metadata (OPS 08, DEL 06)."""

    format: str = "json"
    schema_version: str = "1.0"
    timezone: str = "Asia/Ho_Chi_Minh"
    included_datasets: list[str] = Field(
        default_factory=lambda: [
            "passages_utf8_csv",
            "critical_fields_utf8_csv",
            "policy_lifecycle_events",
            "referrals_and_feedback_candidates",
        ]
    )
    record_counts: dict[str, int] = Field(default_factory=dict)


class OpenExportFileEntry(BaseModel):
    """Per-file integrity metadata inside an OPS 08 open-format ZIP bundle."""

    path: str = Field(..., min_length=1)
    format: Literal["csv", "jsonl"]
    rows: int = Field(..., ge=0)
    bytes: int = Field(..., ge=0)
    sha256: str = Field(..., min_length=64, max_length=64)


class OpenExportBundleManifest(BaseModel):
    """Open non-proprietary handover archive metadata (OPS 08, DEL 04)."""

    schema_version: str = "2.0"
    format: str = "open_zip_utf8_csv_jsonl"
    timezone: str = "Asia/Ho_Chi_Minh"
    exported_at_vn: datetime
    exported_by_role: str
    o1_customer_records_excluded: bool = True
    audit_logs_included: bool = False
    files: list[OpenExportFileEntry] = Field(default_factory=list)


PilotEffortOutcome = Literal[
    "resolved",
    "needs_referral",
    "manual_lookup_needed",
    "unused_or_abandoned",
]
PilotArm = Literal["arm_b_ckpa", "arm_a_manual"]


class PilotEffortCreateRequest(BaseModel):
    """Per-task Gate G3 staff effort submission (PII-free note enforced in service)."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(..., min_length=1, max_length=64)
    answer_package_id: str | None = Field(default=None, max_length=64)
    pilot_arm: PilotArm = "arm_b_ckpa"
    outcome: PilotEffortOutcome
    lookup_seconds: int = Field(..., ge=0, le=7200)
    verify_seconds: int = Field(default=0, ge=0, le=7200)
    manual_rework_seconds: int = Field(default=0, ge=0, le=7200)
    note: str | None = Field(default=None, max_length=300)


class PilotEffortLogItem(BaseModel):
    """Serialized Gate G3 pilot effort record with VN timezone timestamp."""

    id: str
    task_id: str
    answer_package_id: str | None = None
    actor_id: str
    pilot_arm: PilotArm
    outcome: PilotEffortOutcome
    lookup_seconds: int
    verify_seconds: int
    manual_rework_seconds: int
    total_seconds: int
    is_lost_effort: bool
    note: str | None = None
    created_at: datetime


class PilotEffortSummary(BaseModel):
    """Aggregated Gate G3 effort and lost-effort metrics across all matching rows."""

    distinct_tasks: int
    total_logs: int
    avg_total_seconds: float
    resolved_count: int
    resolved_rate: float
    lost_effort_count: int
    total_lost_seconds: int
    by_outcome: dict[str, int]


class PilotEffortListResponse(BaseModel):
    """Pilot effort log listing paired with summary metrics in Asia/Ho_Chi_Minh."""

    timezone: str = "Asia/Ho_Chi_Minh"
    summary: PilotEffortSummary
    items: list[PilotEffortLogItem]
