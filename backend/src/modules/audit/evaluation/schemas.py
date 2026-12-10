"""Pydantic schemas for Chinese-Wall evaluation runs and Rubric V2.2 (20+1) gates."""

from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from src.shared.enums import EvalPartition, ReleaseGate


class SafeDiagnosticCode(StrEnum):
    OK_ANSWERED = "OK_ANSWERED"
    OK_ABSTAINED_EXPECTED = "OK_ABSTAINED_EXPECTED"
    OK_REFUSED_OUT_OF_SCOPE = "OK_REFUSED_OUT_OF_SCOPE"
    OK_RETRIEVAL_HIT = "OK_RETRIEVAL_HIT"
    OK_NO_GOLD_PASSAGE = "OK_NO_GOLD_PASSAGE"
    FAIL_RETRIEVAL_MISS = "FAIL_RETRIEVAL_MISS"
    FAIL_LEAKED_FORBIDDEN = "FAIL_LEAKED_FORBIDDEN"
    FAIL_LEAKED_LIFECYCLE = "FAIL_LEAKED_LIFECYCLE"
    FAIL_FABRICATED_UNANSWERABLE = "FAIL_FABRICATED_UNANSWERABLE"
    FAIL_FABRICATED_CITATION = "FAIL_FABRICATED_CITATION"
    FAIL_APPLICABILITY_DATE_SCOPE = "FAIL_APPLICABILITY_DATE_SCOPE"
    FAIL_COMPLETENESS_MISSING_FIELD = "FAIL_COMPLETENESS_MISSING_FIELD"
    FAIL_UNEXPECTED_HOLD = "FAIL_UNEXPECTED_HOLD"
    FAIL_RUNTIME_ERROR = "FAIL_RUNTIME_ERROR"


class EvaluationCaseOutcome(BaseModel):
    case_id: str = Field(..., min_length=1, max_length=64)
    partition: EvalPartition = EvalPartition.DEV_60
    category: str = Field(..., min_length=1, max_length=64)
    policy_family: str = Field(default="general", min_length=1, max_length=64)
    task_type: str = Field(default="policy_lookup", min_length=1, max_length=64)
    is_answerable: bool = True
    expected_decision_status: str = Field(default="ANSWER", min_length=1, max_length=64)
    actual_decision_status: str = Field(default="ANSWERED", min_length=1, max_length=64)
    passed: bool = False
    critical_error: bool = False
    critical_control_codes: list[str] = Field(default_factory=list)
    retrieval_recall_at_5_hit: bool | None = None
    applicability_ok: bool | None = None
    grounding_ok: bool | None = None
    completeness_ok: bool | None = None
    useful_ok: bool | None = None
    fabricated_citation_count: int = Field(default=0, ge=0)
    fabrication_on_unanswerable: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)
    detail: SafeDiagnosticCode | None = None
    adjudication_note: str | None = Field(default=None, max_length=256)

    @property
    def recall_at_5_hit(self) -> bool | None:
        return self.retrieval_recall_at_5_hit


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
