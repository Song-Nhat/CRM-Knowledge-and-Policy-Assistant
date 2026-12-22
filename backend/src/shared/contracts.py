"""Shared 5-layer architecture value objects and runtime-checkable module ports."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.auth import AuthenticatedUser
from src.shared.dto import (
    AnswerCitation,
    ApplicabilityCandidate,
    CriticalFieldItem,
    PassageSummary,
)

if TYPE_CHECKING:
    from src.modules.answer.schemas import AnswerPackage


@dataclass(frozen=True, slots=True)
class QuotaStatus:
    """Common Bid Basis monthly package and LLM call budget check (OPS 06)."""

    month_key: str
    packages_used: int
    package_quota: int
    llm_calls_used: int
    llm_call_quota: int
    allowed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyGateDecision:
    """Layer 2 deterministic applicability, conflict, and critical-field gate result."""

    governing_date: date
    timezone: str
    is_historical: bool
    is_future_preview: bool
    applicable_version_ids: tuple[str, ...]
    has_conflict: bool
    can_proceed: bool
    hold_reason: str | None = None
    critical_fields: tuple[CriticalFieldItem, ...] = ()
    snapshot_age_hours: float | None = None
    is_snapshot_stale: bool = False


@dataclass(frozen=True, slots=True)
class HybridQuerySpec:
    """Layer 3 pre-filtered Vietnamese hybrid retrieval specification (ANS 02, VN 01)."""

    query: str
    governing_date: date | None = None
    scope_filter: str | None = None
    applicable_version_ids: tuple[str, ...] = ()
    allow_historical: bool = False
    allow_future_preview: bool = False
    top_k: int = 8


@dataclass(frozen=True, slots=True)
class LLMGenerationRequest:
    """Layer 4 bounded, prompt-isolated generation payload (ANS 04, ANS 08)."""

    task_id: str
    question: str
    system_prompt: str
    user_prompt_envelope: str
    governing_date: date
    passages: tuple[PassageSummary, ...]
    critical_fields: tuple[CriticalFieldItem, ...] = ()
    max_input_tokens: int = 6000
    max_output_tokens: int = 900
    timeout_seconds: int = 20


@dataclass(frozen=True, slots=True)
class LLMGenerationResult:
    """Layer 4 raw LLM response prior to Layer 5 deterministic validation."""

    guidance_text: str
    verbatim_quotes: tuple[str, ...] = ()
    citations: tuple[AnswerCitation, ...] = ()
    missing_facts: tuple[str, ...] = ()
    hold_reason: str | None = None
    uncertainty_note: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls_used: int = 1
    model_name: str = ""
    dropped_passage_ids: tuple[str, ...] = ()
    prompt_version: str = ""
    estimated_input_tokens: int = 0


@runtime_checkable
class PolicyGatePort(Protocol):
    """Layer 2 port for VN governing date, applicability conflict hold, and critical fields."""

    def resolve_governing_date_vn(self, requested_date: date | None) -> tuple[date, bool, bool]: ...

    def evaluate_policy_gate(
        self,
        candidates: list[ApplicabilityCandidate],
        *,
        requested_date: date | None = None,
        allow_future_preview: bool = False,
        critical_fields: list[CriticalFieldItem] | None = None,
        snapshot_age_hours: float | None = None,
        is_snapshot_stale: bool = False,
    ) -> PolicyGateDecision: ...


@runtime_checkable
class RetrievalPort(Protocol):
    """Layer 3 port for permission-prefiltered hybrid Vietnamese retrieval."""

    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float: ...

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        db: object | None = None,
        query_embedding: Sequence[float] | None = None,
    ) -> list[PassageSummary]: ...

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]: ...


@runtime_checkable
class LLMGeneratorPort(Protocol):
    """Layer 4 port for bounded non-streamed constrained RAG generation (Gate G1)."""

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult: ...


@runtime_checkable
class ValidationGatePort(Protocol):
    """Layer 5 port for post-generation citation, permission, and withdrawal checks."""

    def verify_critical_fields_integrity(
        self,
        guidance_text: str,
        critical_fields: list[CriticalFieldItem],
    ) -> tuple[str, ...]: ...

    def verify_final_delivery(
        self,
        user: AuthenticatedUser,
        package: AnswerPackage,
        authoritative_passages: dict[str, PassageSummary],
        *,
        emergency_disabled: bool = False,
    ) -> AnswerPackage: ...


@runtime_checkable
class AuditMeterPort(Protocol):
    """Layer 5 / OPS 06 port for monthly quota enforcement, cost metering, and audit logging."""

    async def check_monthly_quota(
        self,
        db: AsyncSession | None = None,
        month_key: str | None = None,
    ) -> QuotaStatus: ...

    async def record_usage_meter(
        self,
        db: AsyncSession | None = None,
        *,
        task_id: str,
        answer_package_id: str | None = None,
        llm_calls: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        is_hold: bool = False,
        is_error: bool = False,
        estimated_cost_vnd: float = 0.0,
    ) -> None: ...

    async def record_audit_event(
        self,
        db: AsyncSession | None = None,
        *,
        actor_id: str,
        actor_role: str,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        detail: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None: ...


@runtime_checkable
class UptimeProbeAuditPort(Protocol):
    """OPS 06 persistent uptime-probe storage port (atomic flush -> count -> commit)."""

    async def record_and_count_uptime_probes(
        self,
        db: AsyncSession,
        *,
        day_key: str,
        record_sample: bool,
        healthy: bool,
    ) -> tuple[int, int]: ...


@runtime_checkable
class IndexingDispatchPort(Protocol):
    """Port for best-effort async semantic indexing dispatch after accepted ingestion."""

    def enqueue_document_versions(self, document_version_ids: Sequence[str]) -> int: ...


@runtime_checkable
class CachePurgePort(Protocol):
    """Port for invalidating cached retrieval/answer entries within <= 5 minutes (KNW 04)."""

    async def purge_policy_caches(
        self,
        policy_version_id: str,
        document_version_id: str,
    ) -> int: ...


@runtime_checkable
class AnswerStalePort(Protocol):
    """Port for marking stored answer packages stale on KNW 04 source/policy changes."""

    async def mark_answers_stale(
        self,
        db: AsyncSession,
        *,
        document_version_id: str | None = None,
        policy_version_id: str | None = None,
    ) -> int: ...


_DEFAULT_ANSWER_STALE_PORT: AnswerStalePort | None = None


def register_default_answer_stale_port(port: AnswerStalePort) -> None:
    """Register the Answer BC implementation of AnswerStalePort without upward imports."""
    global _DEFAULT_ANSWER_STALE_PORT
    _DEFAULT_ANSWER_STALE_PORT = port


def get_default_answer_stale_port() -> AnswerStalePort | None:
    """Return the registered AnswerStalePort implementation if initialized."""
    return _DEFAULT_ANSWER_STALE_PORT


_DEFAULT_AUDIT_METER_PORT: AuditMeterPort | None = None


def register_default_audit_meter_port(port: AuditMeterPort) -> None:
    """Register the Audit BC implementation of AuditMeterPort without upward imports."""
    global _DEFAULT_AUDIT_METER_PORT
    _DEFAULT_AUDIT_METER_PORT = port


def get_default_audit_meter_port() -> AuditMeterPort | None:
    """Return the registered AuditMeterPort implementation if initialized."""
    return _DEFAULT_AUDIT_METER_PORT


@dataclass(frozen=True, slots=True)
class CriticalFieldRowSnapshot:
    """Read-only critical field row snapshot returned across bounded-context ports."""

    id: str
    policy_id: str
    policy_version_id: str
    document_version_id: str
    field_name: str
    field_type: str
    operator: str
    value: str
    unit: str | None
    currency: str | None
    approval_role: str
    time_limit: str | None
    exception_condition: str | None
    required_documents: str | None
    source_clause: str
    scope: str
    audience: str
    status: str


@runtime_checkable
class CriticalFieldReadPort(Protocol):
    """Port for reading critical fields by document versions without Policy ORM coupling."""

    async def fetch_for_document_versions(
        self,
        db: object,
        document_version_ids: Sequence[str],
        *,
        include_withdrawn: bool = False,
    ) -> list[CriticalFieldRowSnapshot]: ...


_DEFAULT_CRITICAL_FIELD_READ_PORT: CriticalFieldReadPort | None = None


def register_default_critical_field_read_port(port: CriticalFieldReadPort) -> None:
    """Register the Policy BC implementation of CriticalFieldReadPort."""
    global _DEFAULT_CRITICAL_FIELD_READ_PORT
    _DEFAULT_CRITICAL_FIELD_READ_PORT = port


def get_default_critical_field_read_port() -> CriticalFieldReadPort | None:
    """Return the registered CriticalFieldReadPort implementation if initialized."""
    return _DEFAULT_CRITICAL_FIELD_READ_PORT


@runtime_checkable
class PolicyIngestionPort(Protocol):
    """Port for Knowledge ingestion persistence into Policy BC tables without ORM coupling."""

    async def list_active_critical_field_ids(self, db: AsyncSession) -> set[str]: ...

    async def fetch_critical_fields_by_ids(
        self,
        db: AsyncSession,
        record_ids: Sequence[str],
    ) -> dict[str, Any]: ...

    async def fetch_all_critical_fields(self, db: AsyncSession) -> list[Any]: ...

    async def fetch_existing_policies(
        self,
        db: AsyncSession,
        policy_ids: Sequence[str],
    ) -> dict[str, Any]: ...

    async def fetch_all_policy_versions(
        self,
        db: AsyncSession,
    ) -> dict[str, Any]: ...

    async def fetch_policy_authority_by_family(
        self,
        db: AsyncSession,
    ) -> dict[str, str]: ...

    async def fetch_existing_policy_ids(
        self,
        db: AsyncSession,
        policy_ids: Sequence[str],
    ) -> set[str]: ...

    async def fetch_existing_policy_version_ids(
        self,
        db: AsyncSession,
        policy_version_ids: Sequence[str],
    ) -> set[str]: ...

    async def ensure_policy_and_version(
        self,
        db: AsyncSession,
        *,
        policy_id: str,
        policy_version_id: str,
        document_version_id: str,
        title: str,
        policy_family: str,
        scope: str,
        audience: str,
        status: str,
        effective_from: datetime,
        effective_to: datetime | None,
        recorded_at: datetime,
        owner: str,
        approver: str | None,
        seen_policies: set[str],
        seen_policy_versions: set[str],
        existing_policies: dict[str, Any] | None = None,
        existing_policy_versions: dict[str, Any] | None = None,
        policy_authority_by_family: dict[str, str] | None = None,
    ) -> None: ...

    def upsert_critical_field(
        self,
        db: AsyncSession,
        *,
        record_id: str,
        current: Any | None,
        payload: dict[str, Any],
    ) -> Any: ...


_DEFAULT_POLICY_INGESTION_PORT: PolicyIngestionPort | None = None


def register_default_policy_ingestion_port(port: PolicyIngestionPort) -> None:
    """Register the Policy BC implementation of PolicyIngestionPort."""
    global _DEFAULT_POLICY_INGESTION_PORT
    _DEFAULT_POLICY_INGESTION_PORT = port


def get_default_policy_ingestion_port() -> PolicyIngestionPort | None:
    """Return the registered PolicyIngestionPort implementation if initialized."""
    return _DEFAULT_POLICY_INGESTION_PORT
