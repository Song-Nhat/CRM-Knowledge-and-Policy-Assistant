"""Focused hardening tests for answer validation, batch passage lookup, and orchestrator guards."""

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.answer.validation.router import verify_authoritative_state
from src.modules.answer.validation.schemas import CitationCheckInput, FinalValidationRequest
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.knowledge.schemas import PassageSummary
from src.modules.knowledge.service import KnowledgeService
from src.modules.policy.schemas import ApplicabilityCandidate
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import LLMGenerationResult, QuotaStatus
from src.shared.enums import AnswerStatus, AuthorityTier, PolicyLifecycleStatus, UserRole
from src.shared.exceptions import AccessDenied, PolicyWithdrawn


class _SessionAdapter:
    """Expose sync SQLite session methods through the async service interface."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: type, identity: str):
        return self.session.get(entity, identity)

    async def execute(self, statement):
        return self.session.execute(statement)

    def add(self, entity: object) -> None:
        self.session.add(entity)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


def _create_session(tables: list[object]) -> tuple[object, Session]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=tables)
    return engine, Session(engine)


def _reader_user(user_id: str = "USER-1") -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id.lower()}@example.test",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def _sample_citation(passage_id: str = "PAS-1") -> CitationCheckInput:
    return CitationCheckInput(
        passage_id=passage_id,
        document_id="DOC-1",
        document_version_id="DOC-1:VER-1",
        quoted_text="Chính sách hiện hành.",
    )


@pytest.mark.asyncio
async def test_verify_authoritative_state_fails_closed_when_package_missing() -> None:
    engine, session = _create_session([AnswerPackageRecord.__table__])
    try:
        resp = await verify_authoritative_state(
            FinalValidationRequest(
                answer_id="ANS-MISSING",
                citations=[_sample_citation()],
            ),
            _SessionAdapter(session),
            _reader_user(),
        )
        assert resp.is_valid is False
        assert resp.stale is True
        assert resp.verified_citations_count == 0
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_verify_authoritative_state_fails_closed_when_stored_citations_empty() -> None:
    engine, session = _create_session([AnswerPackageRecord.__table__])
    try:
        session.add(
            AnswerPackageRecord(
                id="ANS-EMPTY-CIT",
                task_id="TASK-EMPTY",
                user_id="USER-1",
                original_question="Question?",
                governing_date=date(2026, 12, 2),
                scope="company:SN",
                status=AnswerStatus.ANSWERED.value,
                guidance_text="Answer",
                is_stale=False,
                package_payload={"citations": []},
            )
        )
        session.flush()

        resp = await verify_authoritative_state(
            FinalValidationRequest(
                answer_id="ANS-EMPTY-CIT",
                citations=[_sample_citation()],
            ),
            _SessionAdapter(session),
            _reader_user(),
        )
        assert resp.is_valid is False
        assert resp.stale is False
        assert resp.verified_citations_count == 0
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_verify_authoritative_state_uses_batch_passage_lookup(monkeypatch) -> None:
    from src.modules.answer.validation import router as val_router

    tables = [AnswerPackageRecord.__table__, AnswerCitationRecord.__table__]
    engine, session = _create_session(tables)
    try:
        cit1 = _sample_citation("PAS-1")
        cit2 = _sample_citation("PAS-2")
        session.add(
            AnswerPackageRecord(
                id="ANS-BATCH",
                task_id="TASK-BATCH",
                user_id="USER-1",
                original_question="Question?",
                governing_date=date(2026, 12, 2),
                scope="company:SN",
                status=AnswerStatus.ANSWERED.value,
                guidance_text="Answer",
                is_stale=False,
                package_payload={
                    "citations": [cit1.model_dump(mode="json"), cit2.model_dump(mode="json")]
                },
            )
        )
        session.flush()

        batch_calls: list[tuple[list[str], bool]] = []

        async def _fake_get_passages_batch(db, user, passage_ids, *, allow_historical=False):
            batch_calls.append((list(passage_ids), allow_historical))
            return {
                pid: PassageSummary(
                    passage_id=pid,
                    document_id="DOC-1",
                    document_version_id="DOC-1:VER-1",
                    title="Policy 1",
                    content="Chính sách hiện hành.",
                    source_ref="REF-1",
                    page_number=1,
                    clause_ref="1.1",
                    language="vi",
                    scope="company:SN",
                    audience=["reader"],
                    status=PolicyLifecycleStatus.EFFECTIVE,
                    has_essential_attachments=True,
                    effective_from=datetime(2026, 1, 1, tzinfo=UTC),
                    effective_to=None,
                    supersedes=None,
                    is_tombstoned=False,
                )
                for pid in passage_ids
            }

        monkeypatch.setattr(
            val_router.knowledge_service, "get_passages_batch", _fake_get_passages_batch
        )
        monkeypatch.setattr(
            val_router.knowledge_service,
            "get_passage",
            AsyncMock(side_effect=AssertionError("N+1 get_passage should not be called")),
        )

        resp = await verify_authoritative_state(
            FinalValidationRequest(
                answer_id="ANS-BATCH",
                citations=[cit1, cit2],
                allow_historical=True,
            ),
            _SessionAdapter(session),
            _reader_user(),
        )
        assert resp.is_valid is True
        assert resp.verified_citations_count == 2
        assert batch_calls == [(["PAS-1", "PAS-2"], True)]
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_knowledge_get_passages_batch_and_rbac_filtering() -> None:
    tables = [Document.__table__, DocumentVersion.__table__, Passage.__table__]
    engine, session = _create_session(tables)
    try:
        session.add(
            Document(
                id="DOC-B",
                title="Batch Doc",
                policy_family="discount",
                owner="OWNER-1",
                source_ref="REF-B",
            )
        )
        session.add_all(
            [
                DocumentVersion(
                    id="DOC-B:V1",
                    document_id="DOC-B",
                    recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=datetime(2026, 1, 1, tzinfo=UTC),
                ),
                DocumentVersion(
                    id="DOC-B:V2",
                    document_id="DOC-B",
                    recorded_at=datetime(2025, 1, 1, tzinfo=UTC),
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    effective_from=datetime(2025, 1, 1, tzinfo=UTC),
                ),
                DocumentVersion(
                    id="DOC-B:V3",
                    document_id="DOC-B",
                    recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
                    status=PolicyLifecycleStatus.WITHDRAWN.value,
                    effective_from=datetime(2026, 1, 1, tzinfo=UTC),
                ),
            ]
        )
        session.add_all(
            [
                Passage(
                    id="PAS-EFF-1",
                    document_id="DOC-B",
                    document_version_id="DOC-B:V1",
                    title="Effective 1",
                    content="Content 1",
                    source_ref="S1",
                    page_number=1,
                    clause_ref="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-EFF-2",
                    document_id="DOC-B",
                    document_version_id="DOC-B:V1",
                    title="Effective 2",
                    content="Content 2",
                    source_ref="S2",
                    page_number=2,
                    clause_ref="1.2",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-SUP",
                    document_id="DOC-B",
                    document_version_id="DOC-B:V2",
                    title="Superseded",
                    content="Old",
                    source_ref="S3",
                    page_number=1,
                    clause_ref="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                ),
                Passage(
                    id="PAS-WD",
                    document_id="DOC-B",
                    document_version_id="DOC-B:V3",
                    title="Withdrawn",
                    content="Gone",
                    source_ref="S4",
                    page_number=1,
                    clause_ref="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.WITHDRAWN.value,
                ),
            ]
        )
        session.flush()

        svc = KnowledgeService()
        db = _SessionAdapter(session)
        user = _reader_user()

        assert await svc.get_passages_batch(db, user, []) == {}

        result = await svc.get_passages_batch(
            db, user, ["PAS-EFF-1", "PAS-EFF-2", "PAS-MISSING"]
        )
        assert set(result.keys()) == {"PAS-EFF-1", "PAS-EFF-2"}

        with pytest.raises(AccessDenied):
            await svc.get_passages_batch(db, user, ["PAS-SUP"], allow_historical=False)

        hist_result = await svc.get_passages_batch(
            db, user, ["PAS-SUP"], allow_historical=True
        )
        assert "PAS-SUP" in hist_result

        with pytest.raises(PolicyWithdrawn):
            await svc.get_passages_batch(db, user, ["PAS-WD"])
    finally:
        session.close()
        engine.dispose()


def test_detect_out_of_scope_uses_word_boundaries() -> None:
    svc = AnswerOrchestratorService()
    assert svc._detect_out_of_scope("Tư vấn thuế doanh nghiệp") is not None
    assert svc._detect_out_of_scope("Tư vấn luật lao động") is not None
    assert svc._detect_out_of_scope("Kiểm tra thuếnhập hoặc luậtpháp") is None


@pytest.mark.asyncio
async def test_execute_pipeline_rejects_foreign_task_id() -> None:
    engine, session = _create_session([AnswerPackageRecord.__table__])
    try:
        session.add(
            AnswerPackageRecord(
                id="ANS-OWNED",
                task_id="TASK-SHARED",
                user_id="OWNER-1",
                original_question="Original",
                governing_date=date(2026, 12, 2),
                scope="company:SN",
                status=AnswerStatus.ANSWERED.value,
                guidance_text="Owned",
            )
        )
        session.flush()

        svc = AnswerOrchestratorService()
        req = AnswerQueryRequest(question="Follow-up?", task_id="TASK-SHARED")
        with pytest.raises(AccessDenied):
            await svc.execute_pipeline(
                _reader_user("ATTACKER-2"),
                req,
                db=_SessionAdapter(session),
            )
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_execute_pipeline_passes_gate_is_historical_and_scans_all_llm_fields() -> None:
    captured_allow_historical: list[bool] = []

    class _RecordingSelectionService:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

        def run_selection(self, *args, **kwargs):
            captured_allow_historical.append(kwargs["allow_historical"])
            return self._inner.run_selection(*args, **kwargs)

    class _LeakingLLM:
        def __init__(
            self, *, uncertainty_note: str | None = None, missing_facts: tuple[str, ...] = ()
        ) -> None:
            self._uncertainty_note = uncertainty_note
            self._missing_facts = missing_facts

        async def generate(self, req) -> LLMGenerationResult:
            return LLMGenerationResult(
                guidance_text="Hướng dẫn hợp lệ.",
                citations=(),
                missing_facts=self._missing_facts,
                uncertainty_note=self._uncertainty_note,
                llm_calls_used=1,
            )

    passage = PassageSummary(
        passage_id="PAS-1",
        document_id="DOC-1",
        document_version_id="DOC-1:VER-1",
        title="Policy 1",
        content="Chính sách hiện hành.",
        source_ref="REF-1",
        page_number=1,
        clause_ref="1.1",
        language="vi",
        scope="company:SN",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
        supersedes=None,
        is_tombstoned=False,
    )
    retrieval = MagicMock()
    retrieval.search_hybrid = AsyncMock(return_value=[passage])

    cand = ApplicabilityCandidate(
        version_id="DOC-1:VER-1",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
        scope="company:SN",
    )

    class _AllowAllAuditMeter:
        async def check_monthly_quota(self, *args, **kwargs) -> QuotaStatus:
            return QuotaStatus(
                month_key="2026-12",
                packages_used=0,
                package_quota=1000,
                llm_calls_used=0,
                llm_call_quota=2000,
                allowed=True,
            )

        async def record_usage_meter(self, *args, **kwargs) -> None:
            return None

        async def record_audit_event(self, *args, **kwargs) -> None:
            return None

    # Case 1: leak in uncertainty_note triggers SC-09 HOLD; allow_historical=gate.is_historical
    svc_note = AnswerOrchestratorService(
        retrieval_port=retrieval,
        llm_generator=_LeakingLLM(uncertainty_note="APP_SECRET_KEY=leaked123"),
        audit_meter=_AllowAllAuditMeter(),
    )
    svc_note._selection_service = _RecordingSelectionService(svc_note._selection_service)
    pkg_note = await svc_note.execute_pipeline(
        _reader_user(),
        AnswerQueryRequest(question="Chính sách bảo hành hiện hành?"),
        candidates=[cand],
    )
    assert captured_allow_historical == [False]
    assert pkg_note.status == AnswerStatus.HOLD
    assert "SC-09" in (pkg_note.hold_reason or "")

    # Case 2: leak in missing_facts triggers SC-09 HOLD
    svc_facts = AnswerOrchestratorService(
        retrieval_port=retrieval,
        llm_generator=_LeakingLLM(missing_facts=("sk-12345678901234567890abcd",)),
        audit_meter=_AllowAllAuditMeter(),
    )
    pkg_facts = await svc_facts.execute_pipeline(
        _reader_user(),
        AnswerQueryRequest(question="Chính sách bảo hành hiện hành?"),
        candidates=[cand],
    )
    assert pkg_facts.status == AnswerStatus.HOLD
    assert "SC-09" in (pkg_facts.hold_reason or "")


def test_scope_customer_category_and_customer_group_two_way_parity() -> None:
    """scope_matches_filter and compute_soft_scope_overlap treat customer_category/group equally."""
    from src.shared.scope import compute_soft_scope_overlap, scope_matches_filter

    # 1. Soft-dimension normalization in scope_matches_filter (two-way alias parity)
    for cand_key, req_key in (
        ("customer_category", "customer_group"),
        ("customer_group", "customer_category"),
        ("customer_category", "customer_category"),
        ("customer_group", "customer_group"),
    ):
        cand_b2b_vip = f"company:SN;{cand_key}:b2b_vip"
        req_b2b_sme = f"company:SN;{req_key}:b2b_sme"
        req_b2c = f"company:SN;{req_key}:b2c"

        # Hard match rejects distinct sub-segments within B2B
        assert scope_matches_filter(cand_b2b_vip, req_b2b_sme) is False
        # Soft match with either alias allows within-family B2B match
        assert (
            scope_matches_filter(
                cand_b2b_vip,
                req_b2b_sme,
                soft_dimensions=frozenset({"customer_category"}),
            )
            is True
        )
        assert (
            scope_matches_filter(
                cand_b2b_vip,
                req_b2b_sme,
                soft_dimensions=frozenset({"customer_group"}),
            )
            is True
        )
        # Cross-family b2b <-> b2c remains strictly blocked even in soft mode
        assert (
            scope_matches_filter(
                cand_b2b_vip,
                req_b2c,
                soft_dimensions=frozenset({"customer_category"}),
            )
            is False
        )
        assert (
            scope_matches_filter(
                cand_b2b_vip,
                req_b2c,
                soft_dimensions=frozenset({"customer_group"}),
            )
            is False
        )

    # Unstructured candidate scope also respects soft_dimensions alias normalization
    assert (
        scope_matches_filter(
            "general text without key",
            "customer_category:b2b_vip",
            soft_dimensions=frozenset({"customer_category"}),
        )
        is True
    )

    # 2. Soft-overlap scoring parity across both aliases & deduplication when both passed
    for cand_key, req_key in (
        ("customer_category", "customer_group"),
        ("customer_group", "customer_category"),
        ("customer_category", "customer_category"),
        ("customer_group", "customer_group"),
    ):
        exact_cand = f"company:SN;{cand_key}:b2b_vip"
        exact_req = f"company:SN;{req_key}:b2b_vip"
        sibling_req = f"company:SN;{req_key}:b2b_sme"

        score_cat = compute_soft_scope_overlap(
            exact_cand, exact_req, dimensions=frozenset({"customer_category"})
        )
        score_grp = compute_soft_scope_overlap(
            exact_cand, exact_req, dimensions=frozenset({"customer_group"})
        )
        score_both = compute_soft_scope_overlap(
            exact_cand,
            exact_req,
            dimensions=frozenset({"customer_category", "customer_group"}),
        )
        assert score_cat == pytest.approx(1.0)
        assert score_grp == pytest.approx(1.0)
        assert score_both == pytest.approx(1.0)

        sib_cat = compute_soft_scope_overlap(
            exact_cand, sibling_req, dimensions=frozenset({"customer_category"})
        )
        sib_grp = compute_soft_scope_overlap(
            exact_cand, sibling_req, dimensions=frozenset({"customer_group"})
        )
        assert sib_cat == pytest.approx(0.65)
        assert sib_grp == pytest.approx(0.65)

