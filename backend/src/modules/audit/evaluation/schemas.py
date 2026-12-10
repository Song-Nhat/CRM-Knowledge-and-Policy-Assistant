"""Pydantic schemas for Chinese-Wall evaluation runs and Section 8 threshold gates."""

from pydantic import BaseModel, Field, model_validator

from src.shared.enums import EvalPartition, ReleaseGate


class EvaluationCaseOutcome(BaseModel):
    """Single evaluated case outcome recorded under Chinese Wall isolation."""

    case_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=64)
    is_answerable: bool = True
    passed: bool = False
    critical_error: bool = False
    recall_at_5_hit: bool | None = None
    applicability_ok: bool | None = None
    grounding_ok: bool | None = None
    completeness_ok: bool | None = None
    useful_ok: bool | None = None
    fabricated_on_unanswerable: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)
    detail: str | None = None


class EvaluationCaseResultResponse(BaseModel):
    """Persisted per-case evaluation diagnostic returned by GET /evaluation/runs/{run_id}/cases."""

    id: int
    run_id: str
    case_id: str
    partition: EvalPartition
    category: str
    is_answerable: bool
    passed: bool
    critical_error: bool
    detail: str | None = None


class EvaluationRunCreateRequest(BaseModel):
    """Submit isolated partition metrics (never mixes challenges with real_200)."""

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
    """Evaluation summary with explicit Section 8 threshold pass/fail checks."""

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
