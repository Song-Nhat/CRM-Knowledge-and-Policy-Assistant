"""Regression tests for Issue #78: SelectionService.evaluate_hold DAT 05 conflict grouping."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import LLMGenerationResult, PolicyGateDecision, QuotaStatus
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
GOV_DATE = date(2026, 6, 1)
DEFAULT_SCOPE = (
    "company=SONGNHAT_HN;branch=all;role=all;"
    "customer_category=all;product=all;transaction_scope=all"
)


def _cand(
    *,
    version_id: str,
    policy_id: str | None,
    authority_tier: AuthorityTier = AuthorityTier.POLICY,
    scope: str = DEFAULT_SCOPE,
) -> ApplicabilityCandidate:
    return ApplicabilityCandidate(
        version_id=version_id,
        policy_id=policy_id,
        authority_tier=authority_tier,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
        effective_to=None,
        scope=scope,
    )


def _cf(version_id: str = "PV-001", policy_id: str = "POL-001") -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id=f"CF-{version_id}",
        policy_id=policy_id,
        policy_version_id=version_id,
        document_version_id=version_id,
        field_name="Tỷ lệ chiết khấu",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="15",
        unit="%",
        currency=None,
        approval_role="Sales Director",
        source_clause="Điều 2.3 (PAS-001)",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


def _run_evaluate_hold(
    candidates: list[ApplicabilityCandidate],
    *,
    has_conflict: bool = False,
    hold_reason: str | None = None,
):
    svc = SelectionService()
    version_ids = tuple(c.version_id for c in candidates)
    gate = PolicyGateDecision(
        governing_date=GOV_DATE,
        timezone="Asia/Ho_Chi_Minh",
        is_historical=False,
        is_future_preview=False,
        applicable_version_ids=version_ids,
        has_conflict=has_conflict,
        hold_reason=hold_reason,
        can_proceed=not has_conflict,
    )
    return svc.evaluate_hold(
        gate_decision=gate,
        critical_field_results=[],
        applicable_version_ids=version_ids,
        matched_candidates=candidates,
    )


# ---------------------------------------------------------------------------
# Unit tests: SelectionService.evaluate_hold
# ---------------------------------------------------------------------------


def test_evaluate_hold_no_false_hold_for_different_policy_ids() -> None:
    """Two effective policies from different policy families must NOT trigger DAT 05 Hold."""
    decision = _run_evaluate_hold(
        [
            _cand(version_id="PV-001", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
            _cand(version_id="PV-002", policy_id="POL-002", authority_tier=AuthorityTier.POLICY),
        ]
    )
    assert decision.must_hold is False
    assert decision.triggers == []


def test_evaluate_hold_no_false_hold_for_different_authority_tiers() -> None:
    """Same policy_id across distinct non-conflicting tiers must NOT trigger DAT 05 Hold."""
    decision = _run_evaluate_hold(
        [
            _cand(version_id="PV-003", policy_id="POL-003", authority_tier=AuthorityTier.POLICY),
            _cand(
                version_id="PV-003-MFR",
                policy_id="POL-003",
                authority_tier=AuthorityTier.MANUFACTURER_TERMS,
            ),
        ]
    )
    assert decision.must_hold is False
    assert decision.triggers == []


def test_evaluate_hold_still_holds_customer_contract_vs_policy() -> None:
    """customer_contract + policy must STILL fail-closed with DAT 05 Hold."""
    decision = _run_evaluate_hold(
        [
            _cand(version_id="PV-001", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
            _cand(
                version_id="CT-001",
                policy_id="CON-001",
                authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
            ),
        ]
    )
    assert decision.must_hold is True
    assert any(t.code == "DAT05_SOURCE_CONFLICT" for t in decision.triggers)


@pytest.mark.parametrize("policy_id", ["POL-001", None])
def test_evaluate_hold_still_holds_overlapping_same_policy_and_tier(
    policy_id: str | None,
) -> None:
    """Multiple versions sharing (policy_id, authority_tier) must STILL fail-closed."""
    decision = _run_evaluate_hold(
        [
            _cand(version_id="PV-001-A", policy_id=policy_id, authority_tier=AuthorityTier.POLICY),
            _cand(version_id="PV-001-B", policy_id=policy_id, authority_tier=AuthorityTier.POLICY),
        ]
    )
    assert decision.must_hold is True
    assert any(t.code == "DAT05_SOURCE_CONFLICT" for t in decision.triggers)


# ---------------------------------------------------------------------------
# E2E tests: AnswerOrchestratorService with real PolicyService + SelectionService
# ---------------------------------------------------------------------------


def _build_orchestrator(passage: PassageSummary) -> AnswerOrchestratorService:
    class _StubAudit:
        async def check_monthly_quota(
            self, db: object = None, month_key: str | None = None
        ) -> QuotaStatus:
            return QuotaStatus(
                month_key="2026-06",
                packages_used=0,
                package_quota=1000,
                llm_calls_used=0,
                llm_call_quota=2000,
                allowed=True,
            )

        async def record_usage_meter(self, db: object = None, **kwargs: object) -> None:
            return None

        async def record_audit_event(self, db: object = None, **kwargs: object) -> None:
            return None

    class _StubRetrieval:
        async def search_hybrid(
            self, user: object, spec: object, db: object = None
        ) -> list[PassageSummary]:
            return [passage]

        async def fetch_authoritative_passages(
            self, user: object, passage_ids: list[str], db: object = None
        ) -> dict[str, PassageSummary]:
            return {passage.passage_id: passage}

    class _StubLLM:
        async def generate(self, request: object) -> LLMGenerationResult:
            return LLMGenerationResult(
                guidance_text="Tỷ lệ chiết khấu tối đa 15% cần Giám đốc Kinh doanh phê duyệt.",
                verbatim_quotes=(passage.content,),
                citations=(
                    AnswerCitation(
                        passage_id=passage.passage_id,
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url=f"/api/v1/knowledge/passages/{passage.passage_id}",
                    ),
                ),
                llm_calls_used=1,
                input_tokens=400,
                output_tokens=120,
            )

    return AnswerOrchestratorService(
        policy_gate=PolicyService(),
        selection_service=SelectionService(),
        retrieval_port=_StubRetrieval(),
        llm_generator=_StubLLM(),
        audit_meter=_StubAudit(),
    )


def _e2e_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="u-78",
        email="u78@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader", "sales"}),
    )


def _e2e_passage() -> PassageSummary:
    return PassageSummary(
        passage_id="PAS-001",
        document_id="DOC-001",
        document_version_id="PV-001",
        title="Chính sách Chiết khấu",
        content="Tỷ lệ chiết khấu tối đa 15% cần Giám đốc Kinh doanh phê duyệt.",
        source_ref="POL-001",
        page_number=1,
        clause_ref="Điều 2.3 (PAS-001)",
        language="vi",
        scope=DEFAULT_SCOPE,
        audience=["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
    )


@pytest.mark.asyncio
async def test_orchestrator_e2e_answers_when_multiple_distinct_policies_retrieved() -> None:
    """E2E: distinct policy_ids from top-K retrieval must produce ANSWERED, not false Hold."""
    passage = _e2e_passage()
    svc = _build_orchestrator(passage)
    req = AnswerQueryRequest(
        question="Tỷ lệ chiết khấu tối đa cho khách hàng B2B là bao nhiêu?",
        governing_date=GOV_DATE,
    )
    pkg = await svc.execute_pipeline(
        _e2e_user(),
        req,
        db=None,
        candidates=[
            _cand(version_id="PV-001", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
            _cand(version_id="PV-002", policy_id="POL-002", authority_tier=AuthorityTier.POLICY),
        ],
        critical_fields=[_cf("PV-001", "POL-001")],
    )
    assert pkg.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
    assert pkg.hold_reason is None


@pytest.mark.asyncio
async def test_orchestrator_e2e_holds_on_same_policy_tier_conflict() -> None:
    """E2E: overlapping versions in same (policy_id, authority_tier) must HOLD with DAT 05."""
    passage = _e2e_passage()
    svc = _build_orchestrator(passage)
    req = AnswerQueryRequest(
        question="Tỷ lệ chiết khấu tối đa cho khách hàng B2B là bao nhiêu?",
        governing_date=GOV_DATE,
    )
    pkg = await svc.execute_pipeline(
        _e2e_user(),
        req,
        db=None,
        candidates=[
            _cand(version_id="PV-001-A", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
            _cand(version_id="PV-001-B", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
        ],
        critical_fields=[_cf("PV-001-A", "POL-001")],
    )
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.hold_reason and "DAT 05" in pkg.hold_reason


@pytest.mark.asyncio
async def test_orchestrator_e2e_holds_on_contract_vs_policy_conflict() -> None:
    """E2E: customer_contract + policy must HOLD with DAT 05."""
    passage = _e2e_passage()
    svc = _build_orchestrator(passage)
    req = AnswerQueryRequest(
        question="Tỷ lệ chiết khấu tối đa cho khách hàng B2B là bao nhiêu?",
        governing_date=GOV_DATE,
    )
    pkg = await svc.execute_pipeline(
        _e2e_user(),
        req,
        db=None,
        candidates=[
            _cand(version_id="PV-001", policy_id="POL-001", authority_tier=AuthorityTier.POLICY),
            _cand(
                version_id="CT-001",
                policy_id="CON-001",
                authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
            ),
        ],
        critical_fields=[_cf("PV-001", "POL-001")],
    )
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.hold_reason and "DAT 05" in pkg.hold_reason
