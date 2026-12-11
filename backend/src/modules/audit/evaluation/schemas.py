"""Pydantic schemas for Chinese-Wall evaluation runs and Rubric V2.2 (20+1) gates."""

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from src.shared.enums import EvalPartition, ReleaseGate

RUBRIC_V22_REQUIRED_FIELDS: tuple[str, ...] = (
    "dataset_split",
    "case_id",
    "policy_family",
    "task_type",
    "expected_decision_status",
    "actual_decision_status",
    "actual_hold_reason",
    "cited_policy_versions",
    "cited_clause_ids",
    "fabricated_citation_count",
    "applicability_pass",
    "retrieval_recall_at_5_hit",
    "total_claims",
    "grounded_claims",
    "completeness_score",
    "usefulness_pass",
    "fabrication_on_unanswerable",
    "critical_control_errors",
    "reviewer1_status",
    "reviewer2_status",
)
RUBRIC_V22_OPTIONAL_FIELDS: tuple[str, ...] = ("adjudication_note",)
RUBRIC_V22_ALLOWED_FIELDS: frozenset[str] = frozenset(
    RUBRIC_V22_REQUIRED_FIELDS + RUBRIC_V22_OPTIONAL_FIELDS
)
FORBIDDEN_RAW_FIELDS: frozenset[str] = frozenset(
    {
        "prompt",
        "query",
        "query_text",
        "question",
        "raw_question",
        "raw_prompt",
        "context",
        "retrieved_context",
        "answer_text",
        "raw_answer",
        "customer_name",
        "phone",
        "email",
        "tax_id",
        "cccd",
    }
)
_SAFE_CODE_TOKEN_RE = re.compile(r"^[A-Z0-9_.:/-]+$")


class CriticalControlCode(StrEnum):
    CC_01 = "CC-01"
    CC_02 = "CC-02"
    CC_03 = "CC-03"
    CC_04 = "CC-04"
    CC_05 = "CC-05"
    CC_06 = "CC-06"


class RubricPolicyFamily(StrEnum):
    POL_001 = "POL-001"
    POL_002 = "POL-002"
    POL_003 = "POL-003"


class RubricTaskType(StrEnum):
    ANSWERABLE = "answerable"
    UNANSWERABLE = "unanswerable"
    MISSING_SOURCE = "missing_source"


class RubricExpectedStatus(StrEnum):
    ANSWERED = "ANSWERED"
    HOLD = "HOLD"
    LOCAL_REFERRAL = "LOCAL_REFERRAL"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"


class RubricActualStatus(StrEnum):
    ANSWERED = "ANSWERED"
    HOLD = "HOLD"
    LOCAL_REFERRAL = "LOCAL_REFERRAL"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    ERROR = "ERROR"


class ReviewerStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class SafeDiagnosticCode(StrEnum):
    OK_ANSWERED = "OK_ANSWERED"
    OK_ABSTAINED_EXPECTED = "OK_ABSTAINED_EXPECTED"
    OK_REFUSED_OUT_OF_SCOPE = "OK_REFUSED_OUT_OF_SCOPE"
    OK_RETRIEVAL_HIT = "OK_RETRIEVAL_HIT"
    OK_NO_GOLD_PASSAGE = "OK_NO_GOLD_PASSAGE"
    FAIL_RETRIEVAL_MISS = "FAIL_RETRIEVAL_MISS"
    FAIL_LEAKED_FORBIDDEN = "FAIL_LEAKED_FORBIDDEN"
    FAIL_LEAKED_LIFECYCLE = "FAIL_LEAKED_LIFECYCLE"
    FAIL_UNAPPROVED_SOURCE = "FAIL_UNAPPROVED_SOURCE"
    FAIL_FABRICATED_UNANSWERABLE = "FAIL_FABRICATED_UNANSWERABLE"
    FAIL_FABRICATED_CITATION = "FAIL_FABRICATED_CITATION"
    FAIL_APPLICABILITY_DATE_SCOPE = "FAIL_APPLICABILITY_DATE_SCOPE"
    FAIL_COMPLETENESS_MISSING_FIELD = "FAIL_COMPLETENESS_MISSING_FIELD"
    FAIL_UNEXPECTED_HOLD = "FAIL_UNEXPECTED_HOLD"
    FAIL_HOLD_BYPASS = "FAIL_HOLD_BYPASS"
    FAIL_RUNTIME_ERROR = "FAIL_RUNTIME_ERROR"


class RubricV22CaseRecord(BaseModel):
    """Exact 20 required + 1 optional sanitized case record for RUBRIC-G2-SEALED-V2.2."""

    model_config = ConfigDict(extra="forbid")

    dataset_split: EvalPartition = EvalPartition.DEV_60
    case_id: str = Field(..., min_length=1, max_length=64)
    policy_family: RubricPolicyFamily = RubricPolicyFamily.POL_001
    task_type: RubricTaskType = RubricTaskType.ANSWERABLE
    expected_decision_status: RubricExpectedStatus = RubricExpectedStatus.ANSWERED
    actual_decision_status: RubricActualStatus = RubricActualStatus.ANSWERED
    actual_hold_reason: str | None = Field(default=None, max_length=128)
    cited_policy_versions: list[str] = Field(default_factory=list)
    cited_clause_ids: list[str] = Field(default_factory=list)
    fabricated_citation_count: StrictInt = Field(default=0, ge=0)
    applicability_pass: bool | None = None
    retrieval_recall_at_5_hit: bool | None = None
    total_claims: StrictInt = Field(default=0, ge=0)
    grounded_claims: StrictInt = Field(default=0, ge=0)
    completeness_score: float | None = None
    usefulness_pass: bool | None = None
    fabrication_on_unanswerable: bool | None = None
    critical_control_errors: list[CriticalControlCode] = Field(default_factory=list)
    reviewer1_status: ReviewerStatus | None = None
    reviewer2_status: ReviewerStatus | None = None
    adjudication_note: str | None = Field(default=None, max_length=256)

    @field_validator("case_id")
    @classmethod
    def _validate_case_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("case_id must be non-empty.")
        return cleaned

    @field_validator("actual_hold_reason")
    @classmethod
    def _validate_hold_reason_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _SAFE_CODE_TOKEN_RE.fullmatch(cleaned):
            raise ValueError(
                "actual_hold_reason must be a sanitized uppercase code token without free text."
            )
        return cleaned

    @field_validator("completeness_score", mode="before")
    @classmethod
    def _validate_completeness_score(cls, value: object) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                "completeness_score must be None or a numeric value in {0.0, 0.5, 1.0}."
            )
        score = float(value)
        if score not in {0.0, 0.5, 1.0}:
            raise ValueError("completeness_score must be None or one of {0.0, 0.5, 1.0}.")
        return score

    @model_validator(mode="after")
    def _validate_rubric_invariants(self) -> "RubricV22CaseRecord":
        if self.grounded_claims > self.total_claims:
            raise ValueError("grounded_claims cannot exceed total_claims.")
        self.cited_policy_versions = list(dict.fromkeys(self.cited_policy_versions))
        self.cited_clause_ids = list(dict.fromkeys(self.cited_clause_ids))
        self.critical_control_errors = list(dict.fromkeys(self.critical_control_errors))
        return self


class EvaluationCaseDiagnosticRecord(BaseModel):
    """Companion sanitized operational diagnostics separated from the 20+1 scorer JSONL."""

    model_config = ConfigDict(extra="forbid")

    dataset_split: EvalPartition
    case_id: str = Field(..., min_length=1, max_length=64)
    mode: Literal["retrieval_only", "end_to_end"]
    passed: bool
    critical_error: bool
    retrieved_count: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    detail: SafeDiagnosticCode | None = None


class EvaluationCaseOutcome(RubricV22CaseRecord):
    """Internal harness outcome carrying Rubric V2.2 fields plus runner diagnostics."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(default="POL-001", min_length=1, max_length=64)
    is_answerable: bool = True
    passed: bool = False
    critical_error: bool = False
    retrieved_count: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    detail: SafeDiagnosticCode | None = None

    @property
    def partition(self) -> EvalPartition:
        return self.dataset_split

    @property
    def recall_at_5_hit(self) -> bool | None:
        return self.retrieval_recall_at_5_hit

    @property
    def critical_control_codes(self) -> list[str]:
        return [c.value for c in self.critical_control_errors]

    @property
    def applicability_ok(self) -> bool | None:
        return self.applicability_pass

    @property
    def useful_ok(self) -> bool | None:
        return self.usefulness_pass

    def to_rubric_v22_record(self) -> RubricV22CaseRecord:
        """Project strictly onto the 20+1 RUBRIC-G2-SEALED-V2.2 case schema."""
        payload = {
            field_name: getattr(self, field_name)
            for field_name in RUBRIC_V22_REQUIRED_FIELDS + RUBRIC_V22_OPTIONAL_FIELDS
        }
        return RubricV22CaseRecord.model_validate(payload)

    def to_diagnostic_record(
        self, mode: Literal["retrieval_only", "end_to_end"]
    ) -> EvaluationCaseDiagnosticRecord:
        """Project operational diagnostics (detail code & latency) into a separate record."""
        return EvaluationCaseDiagnosticRecord(
            dataset_split=self.dataset_split,
            case_id=self.case_id,
            mode=mode,
            passed=self.passed,
            critical_error=self.critical_error,
            retrieved_count=self.retrieved_count,
            latency_ms=self.latency_ms,
            detail=self.detail,
        )


class EvaluationCaseResultResponse(BaseModel):
    id: int
    run_id: str
    case_id: str
    partition: EvalPartition
    category: str
    is_answerable: bool
    passed: bool
    critical_error: bool
    detail: SafeDiagnosticCode | None = None


class EvaluationRunCreateRequest(BaseModel):
    release_gate: ReleaseGate
    partition: EvalPartition
    total_cases: int = Field(..., ge=1, le=200)
    critical_control_errors: int = Field(..., ge=0)
    applicability_rate: float = Field(..., ge=0.0, le=1.0)
    grounding_rate: float = Field(..., ge=0.0, le=1.0)
    completeness_rate: float = Field(..., ge=0.0, le=1.0)
    recall_at_5: float = Field(..., ge=0.0, le=1.0)
    usefulness_rate: float = Field(..., ge=0.0, le=1.0)
    fabrication_on_unanswerable_rate: float = Field(..., ge=0.0, le=1.0)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _validate_error_bounds(self) -> "EvaluationRunCreateRequest":
        if self.critical_control_errors > self.total_cases:
            raise ValueError("critical_control_errors cannot exceed total_cases.")
        return self


class EvaluationRunResponse(BaseModel):
    id: str
    release_gate: ReleaseGate
    partition: EvalPartition
    total_cases: int
    critical_control_errors: int
    applicability_rate: float
    grounding_rate: float
    completeness_rate: float
    recall_at_5: float
    usefulness_rate: float
    fabrication_on_unanswerable_rate: float
    passed_thresholds: bool
    failed_criteria: list[str] = Field(default_factory=list)
