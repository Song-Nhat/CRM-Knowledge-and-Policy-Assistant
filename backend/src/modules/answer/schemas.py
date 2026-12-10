"""Pydantic schemas for the mandatory 7-part AnswerPackage (ANS 01, ANS 03, SRS-FR-06.1) [CKPA-17, CKPA-91]."""  # noqa: E501

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.modules.policy.schemas import CriticalFieldItem
from src.modules.policy.selection.o1_context import CustomerContextO1
from src.shared.enums import AnswerStatus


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


class AnswerQueryRequest(BaseModel):
    """Staff policy query with optional VN governing date & Base Scope filters."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=2, max_length=2000)
    task_id: str | None = Field(default=None, max_length=64)
    governing_date: date | None = None
    scope: str = Field(
        default=(
            "company:SN;branch:all;role:all;"
            "customer_category:all;product:all;transaction_scope:all"
        )
    )
    allow_future_preview: bool = False
    o1_context: CustomerContextO1 | None = None

    @field_validator("question", mode="before")
    @classmethod
    def _strip_question(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AnswerPackage(BaseModel):
    """Complete 7-part verified response returned only AFTER post-generation validation.

    Strictly frozen under Gate G1, SRS Mục 4.3, 7.2, SRS-FR-06.1
    | RFP: ANS03, ANS04, DEL02 [CKPA-17, CKPA-91].
    """

    model_config = ConfigDict(extra="forbid")

    answer_id: str
    task_id: str
    status: AnswerStatus

    # Part 1: Original question
    original_question: str

    # Part 2: Governing date (Asia/Ho_Chi_Minh) & matched 6-dim scope flags
    governing_date: date
    timezone: str = "Asia/Ho_Chi_Minh"
    scope: str
    scope_matched_dimensions: dict[str, str] = Field(default_factory=dict)
    is_historical: bool = False
    is_future_preview: bool = False

    # Part 3: Concise Vietnamese explanation (normally 100-250w) & separated verbatim quotes
    guidance_text: str
    guidance_word_count: int = Field(default=0, ge=0)
    verbatim_quotes: list[str] = Field(default_factory=list)

    # Part 4: Grounded source citations (<= 8 entries)
    citations: list[AnswerCitation] = Field(default_factory=list)

    # Part 5: Deterministic structured critical fields (<= 8 entries / <= 6000 Unicode chars)
    critical_fields: list[CriticalFieldItem] = Field(default_factory=list)
    critical_field_cap_warning: str | None = None

    # Part 6: Missing facts, Hold reason & uncertainty/clarification guidance
    missing_facts: list[str] = Field(default_factory=list)
    hold_reason: str | None = None
    uncertainty_note: str | None = None

    # Part 7: Local referral target & mandatory internal-use disclaimer
    referral_target: str | None = None
    internal_use_warning: str

    # Option O1 (only populated when ENABLE_O1_CONTEXT_IMPORT is True)
    o1_enabled: bool = False
    o1_record: CustomerContextO1 | None = None

    # Runtime governance metadata
    pii_warning: str | None = None
    snapshot_age_hours: float | None = None
    llm_calls_used: int = Field(default=0, ge=0, le=2)
