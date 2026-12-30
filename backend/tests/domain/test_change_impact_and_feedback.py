"""Focused CKPA-94 regression tests for stale invalidation and anonymous feedback topics."""

import threading
import unicodedata
from collections import OrderedDict
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import src.ai_gateway.local_onnx as local_onnx_module
from src.ai_gateway.local_onnx import LocalOnnxEmbedder
from src.db import Base, get_db
from src.main import app
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerPackage
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.collaboration.feedback.models import FeedbackCandidate
from src.modules.collaboration.feedback.schemas import FeedbackCreateRequest
from src.modules.collaboration.feedback.service import FeedbackService
from src.modules.knowledge.change_impact import ChangeImpactService
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.policy.admin.service import AdminService
from src.modules.policy.models import CriticalField, Policy, PolicyLifecycleEvent, PolicyVersion
from src.shared.auth import DEV_ROLE_USERS_DIRECTORY, AuthenticatedUser, create_access_token
from src.shared.enums import AnswerStatus, FeedbackReason, PolicyLifecycleStatus, UserRole
from src.shared.exceptions import AccessDenied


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

    async def commit(self) -> None:
        self.session.commit()

    async def refresh(self, entity: object) -> None:
        self.session.refresh(entity)


def _create_session(tables: list[object]) -> tuple[object, Session]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=tables)
    return engine, Session(engine)


@pytest.mark.asyncio
async def test_answer_citations_are_persisted_and_change_impact_marks_answer_stale() -> None:
    tables = [
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
        ChangeImpactReport.__table__,
        PolicyVersion.__table__,
    ]
    engine, session = _create_session(tables)
    try:
        db = _SessionAdapter(session)
        package = AnswerPackage(
            answer_id="ANS-CKPA94-01",
            task_id="TASK-CKPA94",
            status=AnswerStatus.ANSWERED,
            original_question="Quy trình hiện hành là gì?",
            governing_date=date(2026, 12, 28),
            scope="company:SN",
            guidance_text="Thực hiện theo nguồn được phê duyệt.",
            citations=[
                AnswerCitation(
                    document_id="DOC-94",
                    document_version_id="DOC-94:VER-1",
                    passage_id="PAS-94",
                    title="Policy 94",
                    page_number=1,
                    clause_ref="1.1",
                    quoted_text="Nguồn được phê duyệt.",
                    evidence_url="/evidence?passage_id=PAS-94",
                )
            ],
            internal_use_warning="Nội bộ.",
        )
        user = AuthenticatedUser(
            user_id="USER-94",
            email="user@example.test",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )

        await AnswerOrchestratorService()._persist_answer_package(db, user, package)
        session.flush()
        citation = session.execute(select(AnswerCitationRecord)).scalar_one()
        assert citation.document_version_id == "DOC-94:VER-1"
        citation.policy_version_id = "PVER-94"
        session.flush()

        report = await ChangeImpactService().record_impact(
            db,
            event_type="source_updated",
            source_type="ingestion_passages",
            source_id="BATCH-94",
            document_version_id=None,
            policy_version_id="PVER-94",
            actor_id="STEWARD-94",
            reason="Authoritative passage changed.",
        )
        session.flush()

        stored_answer = session.get(AnswerPackageRecord, "ANS-CKPA94-01")
        assert stored_answer is not None and stored_answer.is_stale
        assert report.stale_answers_marked == 1
        assert session.get(ChangeImpactReport, report.id) is not None
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_change_impact_marks_each_matching_answer_once_across_both_version_keys() -> None:
    tables = [
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
        ChangeImpactReport.__table__,
        PolicyVersion.__table__,
    ]
    engine, session = _create_session(tables)
    try:
        session.add_all(
            [
                AnswerPackageRecord(
                    id="ANS-MATCHED",
                    task_id="TASK-MATCHED",
                    user_id="USER-94",
                    original_question="Question",
                    governing_date=date(2026, 12, 2),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="Answer",
                    is_stale=False,
                ),
                AnswerPackageRecord(
                    id="ANS-UNRELATED",
                    task_id="TASK-UNRELATED",
                    user_id="USER-94",
                    original_question="Other question",
                    governing_date=date(2026, 12, 2),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="Other answer",
                    is_stale=False,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                AnswerCitationRecord(
                    answer_package_id="ANS-MATCHED",
                    passage_id="PAS-MATCHED-1",
                    document_version_id="DOC-94:VER-1",
                    policy_version_id="PVER-94",
                    page_number=1,
                    clause_ref="1.1",
                ),
                AnswerCitationRecord(
                    answer_package_id="ANS-MATCHED",
                    passage_id="PAS-MATCHED-2",
                    document_version_id="DOC-94:VER-1",
                    policy_version_id="PVER-94",
                    page_number=1,
                    clause_ref="1.2",
                ),
                AnswerCitationRecord(
                    answer_package_id="ANS-UNRELATED",
                    passage_id="PAS-OTHER",
                    document_version_id="DOC-OTHER:VER-1",
                    policy_version_id="PVER-OTHER",
                    page_number=1,
                    clause_ref="2.1",
                ),
            ]
        )
        session.flush()

        report = await ChangeImpactService().record_impact(
            _SessionAdapter(session),
            event_type="source_updated",
            source_type="ingestion_passages",
            source_id="BATCH-94",
            document_version_id="DOC-94:VER-1",
            policy_version_id="PVER-94",
            actor_id="STEWARD-94",
            reason="Authoritative source changed.",
        )
        session.flush()

        assert report.stale_answers_marked == 1
        assert session.get(AnswerPackageRecord, "ANS-MATCHED").is_stale is True
        assert session.get(AnswerPackageRecord, "ANS-UNRELATED").is_stale is False
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_stale_answer_is_blocked_and_reports_active_view_refresh_limit() -> None:
    from src.modules.answer.validation.router import verify_authoritative_state
    from src.modules.answer.validation.schemas import (
        CitationCheckInput,
        FinalValidationRequest,
    )
    from src.modules.knowledge.change_impact import ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS

    tables = [
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
        ChangeImpactReport.__table__,
        PolicyVersion.__table__,
    ]
    engine, session = _create_session(tables)
    try:
        session.add(
            AnswerPackageRecord(
                id="ANS-STALE",
                task_id="TASK-STALE",
                user_id="USER-94",
                original_question="Question",
                governing_date=date(2026, 12, 2),
                scope="company:SN",
                status=AnswerStatus.ANSWERED.value,
                guidance_text="Potentially outdated answer",
                is_stale=False,
            )
        )
        session.flush()
        session.add(
            AnswerCitationRecord(
                answer_package_id="ANS-STALE",
                passage_id="PAS-STALE",
                document_version_id="DOC-STALE:VER-1",
                policy_version_id="PVER-STALE",
                page_number=1,
                clause_ref="1.1",
            )
        )
        session.flush()

        report = await ChangeImpactService().record_impact(
            _SessionAdapter(session),
            event_type="withdrawn",
            source_type="policy_lifecycle",
            source_id="PVER-STALE",
            document_version_id=None,
            policy_version_id="PVER-STALE",
            actor_id="OWNER-94",
            reason="Policy withdrawn.",
        )
        session.flush()

        user = AuthenticatedUser(
            user_id="USER-94",
            email="user@example.test",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        response = await verify_authoritative_state(
            FinalValidationRequest(
                answer_id="ANS-STALE",
                citations=[
                    CitationCheckInput(
                        passage_id="PAS-STALE",
                        document_id="DOC-STALE",
                        document_version_id="DOC-STALE:VER-1",
                        quoted_text="Potentially outdated answer",
                    )
                ],
            ),
            _SessionAdapter(session),
            user,
        )

        assert report.stale_answers_marked == 1
        assert response.is_valid is False
        assert response.stale is True
        assert response.verified_citations_count == 0
        assert (
            response.active_view_refresh_interval_seconds
            == ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
            <= 60
        )
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_unanswered_topic_counts_are_suppressed_until_k_five_and_redact_pii() -> None:
    engine, session = _create_session([FeedbackCandidate.__table__])
    try:
        for index in range(4):
            session.add(
                FeedbackCandidate(
                    id=f"FBK-{index}",
                    task_id=f"TASK-{index}",
                    reporter_id=f"USER-{index}",
                    reason=FeedbackReason.MISSING_SOURCE.value,
                    unanswered_topic="Hỏi chính sách qua email staff@example.com",
                    comment="Thiếu nguồn căn cứ.",
                    auto_applied=False,
                )
            )
        session.flush()
        service = FeedbackService()
        db = _SessionAdapter(session)
        assert await service.unanswered_topic_counts(db) == []

        session.add(
            FeedbackCandidate(
                id="FBK-4",
                task_id="TASK-4",
                reporter_id="USER-4",
                reason=FeedbackReason.MISSING_SOURCE.value,
                unanswered_topic="Hỏi chính sách qua email staff@example.com",
                comment="Thiếu nguồn căn cứ.",
                auto_applied=False,
            )
        )
        session.flush()

        topics = await service.unanswered_topic_counts(db)
        assert len(topics) == 1
        assert topics[0].count == 5
        assert "staff@example.com" not in topics[0].topic
        assert "[redacted_email]" in topics[0].topic
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", list(FeedbackReason))
async def test_feedback_reasons_are_queued_without_auto_application(
    reason: FeedbackReason,
) -> None:
    engine, session = _create_session([FeedbackCandidate.__table__])
    try:
        user = AuthenticatedUser(
            user_id="STEWARD-94",
            email="steward@example.test",
            roles=frozenset({UserRole.STEWARD}),
            allowed_audiences=frozenset({"reader", "steward"}),
        )
        item = await FeedbackService().submit_feedback(
            _SessionAdapter(session),
            user,
            FeedbackCreateRequest(
                task_id="TASK-FEEDBACK-94",
                reason=reason,
                comment="Review this source feedback.",
            ),
        )

        assert item.reason == reason
        assert item.candidate_status == "feedback_candidate"
        assert item.auto_applied is False
        stored = session.get(FeedbackCandidate, item.id)
        assert stored is not None
        assert stored.auto_applied is False
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_validation_does_not_disclose_another_users_answer_state() -> None:
    from src.modules.answer.validation.router import verify_authoritative_state
    from src.modules.answer.validation.schemas import FinalValidationRequest

    engine, session = _create_session([AnswerPackageRecord.__table__])
    try:
        session.add(
            AnswerPackageRecord(
                id="ANS-PRIVATE",
                task_id="TASK-PRIVATE",
                user_id="OWNER",
                original_question="Private question",
                governing_date=date(2026, 12, 28),
                scope="company:SN",
                status=AnswerStatus.ANSWERED.value,
                guidance_text="Private answer",
            )
        )
        session.flush()
        user = AuthenticatedUser(
            user_id="OTHER",
            email="other@example.test",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )

        with pytest.raises(AccessDenied):
            await verify_authoritative_state(
                FinalValidationRequest(answer_id="ANS-PRIVATE"),
                _SessionAdapter(session),
                user,
            )
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_m08_unanswered_topics_requires_five_distinct_reporters_and_normalizes_variants() -> (
    None
):
    """M-08: k>=5 counts distinct normalized non-empty reporters, never raw submission rows."""
    engine, session = _create_session([FeedbackCandidate.__table__])
    try:
        db = _SessionAdapter(session)
        service = FeedbackService()
        topic_base = "Ngoại lệ chiết khấu dự án 0912\u200b345678"
        topic_nfd = unicodedata.normalize("NFD", topic_base)

        # 1) Single user submitting 6 times -> MUST stay suppressed ([]).
        for idx in range(6):
            session.add(
                FeedbackCandidate(
                    id=f"FB-U1-{idx}",
                    task_id=f"T-U1-{idx}",
                    reporter_id="User-Alpha" if idx % 2 == 0 else "  user-alpha  ",
                    reason=FeedbackReason.MISSING_SOURCE.value,
                    unanswered_topic=topic_nfd if idx % 2 == 0 else topic_base,
                    comment="Repeat submission from single user.",
                    auto_applied=False,
                )
            )
        session.flush()
        assert await service.unanswered_topic_counts(db) == []  # type: ignore[arg-type]

        # 2) Blank / whitespace reporter_ids are ignored even across 10 rows.
        for idx in range(10):
            session.add(
                FeedbackCandidate(
                    id=f"FB-BLANK-{idx}",
                    task_id=f"T-BLANK-{idx}",
                    reporter_id="" if idx % 2 == 0 else "   \t  ",
                    reason=FeedbackReason.MISSING_SOURCE.value,
                    unanswered_topic=topic_base,
                    comment="Blank reporter must not count toward k=5.",
                    auto_applied=False,
                )
            )
        session.flush()
        assert await service.unanswered_topic_counts(db) == []  # type: ignore[arg-type]

        # 3) 4 distinct users across 10+ total rows -> STILL suppressed ([]).
        for user_num, rep_variants in (
            (2, ["user-beta", "USER-BETA", " user-beta "]),
            (3, ["Nhân-Viên-3", unicodedata.normalize("NFD", "nhân-viên-3")]),
            (4, ["user-delta", "user-delta"]),
        ):
            for dup_idx, rep_id in enumerate(rep_variants):
                session.add(
                    FeedbackCandidate(
                        id=f"FB-U{user_num}-{dup_idx}",
                        task_id=f"T-U{user_num}-{dup_idx}",
                        reporter_id=rep_id,
                        reason=FeedbackReason.MISSING_EXCEPTION.value,
                        unanswered_topic=f"  {topic_nfd.upper()}  ",
                        comment="Sub-threshold distinct reporters.",
                        auto_applied=False,
                    )
                )
        session.flush()
        assert await service.unanswered_topic_counts(db) == []  # type: ignore[arg-type]

        # 4) 5th distinct user submits (plus a duplicate) -> exposed with count == 5 (not raw rows).
        for dup_idx in range(2):
            session.add(
                FeedbackCandidate(
                    id=f"FB-U5-{dup_idx}",
                    task_id=f"T-U5-{dup_idx}",
                    reporter_id="user-epsilon" if dup_idx == 0 else " USER-EPSILON ",
                    reason=FeedbackReason.OUTDATED_RULE.value,
                    unanswered_topic=topic_base.replace(" ", "   "),
                    comment="5th distinct reporter clears k=5.",
                    auto_applied=False,
                )
            )
        session.flush()

        topics = await service.unanswered_topic_counts(db)  # type: ignore[arg-type]
        assert len(topics) == 1
        assert topics[0].count == 5
        assert unicodedata.is_normalized("NFC", topics[0].topic)
        assert "\u200b" not in topics[0].topic
        assert "0912345678" not in topics[0].topic
        assert "[redacted_phone]" in topics[0].topic

        # Curation export shares the exact same distinct-reporter k=5 contract.
        export = await service.build_curation_export(db)  # type: ignore[arg-type]
        assert export.auto_applied is False
        assert export.k_anonymity_threshold == 5
        assert len(export.unanswered_topics) == 1
        assert export.unanswered_topics[0].count == 5
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_m06_withdrawal_marks_stale_records_impact_and_evicts_loaded_onnx_embedder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-06: immediate withdrawal marks stale answers, records audit/impact, and evicts ONNX."""
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
        ChangeImpactReport.__table__,
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
    ]
    engine, session = _create_session(tables)
    now = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)

    loaded_embedder = LocalOnnxEmbedder.__new__(LocalOnnxEmbedder)
    loaded_embedder._passage_cache = OrderedDict(
        [
            (("PAS-M06-CI-1", "digest-1"), "vec-1"),
            (("PAS-M06-KEEP", "digest-keep"), "vec-keep"),
        ]
    )
    loaded_embedder._cache_epoch = 0
    loaded_embedder._lock = threading.Lock()
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", loaded_embedder)

    class _NoOpPurger:
        async def purge_policy_caches(self, policy_version_id: str, document_version_id: str):
            _ = policy_version_id, document_version_id
            return 1

    try:
        session.add_all(
            [
                Document(
                    id="DOC-M06-CI",
                    title="Policy M06",
                    policy_family="commercial_quoting_approval",
                    owner="owner-01",
                    source_ref="POL-M06-CI",
                ),
                DocumentVersion(
                    id="DVER-M06-CI",
                    document_id="DOC-M06-CI",
                    recorded_at=now - timedelta(days=2),
                    effective_from=now - timedelta(days=1),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Policy(
                    id="POL-M06-CI",
                    title="Policy M06",
                    policy_family="commercial_quoting_approval",
                ),
                PolicyVersion(
                    id="PVER-M06-CI",
                    policy_id="POL-M06-CI",
                    document_version_id="DVER-M06-CI",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=now - timedelta(days=1),
                    recorded_at=now - timedelta(days=2),
                    owner="owner-01",
                ),
                Passage(
                    id="PAS-M06-CI-1",
                    document_id="DOC-M06-CI",
                    document_version_id="DVER-M06-CI",
                    title="Policy M06",
                    content="Nội dung sắp thu hồi.",
                    source_ref="POL-M06-CI",
                    page_number=1,
                    clause_ref="Điều 1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                AnswerPackageRecord(
                    id="ANS-M06-CI",
                    task_id="TASK-M06-CI",
                    user_id="reader-01",
                    original_question="Hỏi chính sách M06?",
                    governing_date=date(2026, 12, 28),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="Theo Điều 1.",
                    is_stale=False,
                ),
            ]
        )
        session.flush()
        session.add(
            AnswerCitationRecord(
                answer_package_id="ANS-M06-CI",
                passage_id="PAS-M06-CI-1",
                document_version_id="DVER-M06-CI",
                policy_version_id="PVER-M06-CI",
                page_number=1,
                clause_ref="Điều 1",
            )
        )
        session.commit()

        owner = AuthenticatedUser(
            user_id="owner-02",
            email="owner-02@songnhat.vn",
            roles=frozenset({UserRole.POLICY_OWNER}),
        )
        resp = await AdminService().withdraw_policy_immediately(
            _SessionAdapter(session),  # type: ignore[arg-type]
            owner,
            "PVER-M06-CI",
            "Thu hồi khẩn cấp để kiểm tra M-06.",
            cache_purger=_NoOpPurger(),
        )

        assert resp.status == PolicyLifecycleStatus.WITHDRAWN
        assert resp.stale_answers_marked == 1
        assert session.get(AnswerPackageRecord, "ANS-M06-CI").is_stale is True
        assert session.get(ChangeImpactReport, resp.change_impact_report_id) is not None
        events = session.scalars(select(PolicyLifecycleEvent)).all()
        assert len(events) == 1
        assert (events[0].from_status, events[0].to_status) == ("effective", "withdrawn")
        assert {pid for pid, _ in loaded_embedder._passage_cache} == {"PAS-M06-KEEP"}
        assert loaded_embedder._cache_epoch == 1
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_m02_feedback_endpoints_redact_reporter_and_task_id_by_role() -> None:
    """M-02: /candidates & /curation-export redact reporter_id/task_id for STEWARD/POLICY_OWNER."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[FeedbackCandidate.__table__])
    session = Session(engine)
    adapter = _SessionAdapter(session)

    async def _override_get_db() -> AsyncIterator[_SessionAdapter]:
        yield adapter

    def _auth_headers(role: UserRole) -> dict[str, str]:
        token = create_access_token(DEV_ROLE_USERS_DIRECTORY[role.value])
        return {"Authorization": f"Bearer {token}"}

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            reader_user = DEV_ROLE_USERS_DIRECTORY[UserRole.READER.value]
            post_resp = await client.post(
                "/api/v1/feedback",
                headers=_auth_headers(UserRole.READER),
                json={
                    "task_id": "TASK-M02-SECRET",
                    "answer_package_id": "ANS-M02-01",
                    "reason": FeedbackReason.MISSING_SOURCE.value,
                    "unanswered_topic": "Chính sách hoàn cọc đặc biệt",
                    "comment": "Cần bổ sung hướng dẫn hoàn cọc.",
                },
            )
            assert post_resp.status_code == 201
            created = post_resp.json()
            assert created["reporter_id"] == reader_user.user_id
            assert created["task_id"] == "TASK-M02-SECRET"
            assert created["answer_package_id"] == "ANS-M02-01"

            for redacted_role in (UserRole.STEWARD, UserRole.POLICY_OWNER):
                cand_resp = await client.get(
                    "/api/v1/feedback/candidates",
                    headers=_auth_headers(redacted_role),
                )
                assert cand_resp.status_code == 200
                candidates = cand_resp.json()
                assert len(candidates) == 1
                assert candidates[0]["reporter_id"] == "[REDACTED]"
                assert candidates[0]["task_id"] == "[REDACTED]"
                assert candidates[0]["answer_package_id"] == "[REDACTED]"

                export_resp = await client.get(
                    "/api/v1/feedback/curation-export",
                    headers=_auth_headers(redacted_role),
                )
                assert export_resp.status_code == 200
                export_body = export_resp.json()
                assert len(export_body["candidates"]) == 1
                assert export_body["candidates"][0]["reporter_id"] == "[REDACTED]"
                assert export_body["candidates"][0]["task_id"] == "[REDACTED]"
                assert export_body["candidates"][0]["answer_package_id"] == "[REDACTED]"

            admin_cand_resp = await client.get(
                "/api/v1/feedback/candidates",
                headers=_auth_headers(UserRole.ADMINISTRATOR),
            )
            assert admin_cand_resp.status_code == 200
            admin_candidates = admin_cand_resp.json()
            assert len(admin_candidates) == 1
            assert admin_candidates[0]["reporter_id"] == reader_user.user_id
            assert admin_candidates[0]["task_id"] == "TASK-M02-SECRET"
            assert admin_candidates[0]["answer_package_id"] == "ANS-M02-01"

            admin_export_resp = await client.get(
                "/api/v1/feedback/curation-export",
                headers=_auth_headers(UserRole.ADMINISTRATOR),
            )
            assert admin_export_resp.status_code == 200
            admin_export_body = admin_export_resp.json()
            assert len(admin_export_body["candidates"]) == 1
            assert admin_export_body["candidates"][0]["reporter_id"] == reader_user.user_id
            assert admin_export_body["candidates"][0]["task_id"] == "TASK-M02-SECRET"
            assert admin_export_body["candidates"][0]["answer_package_id"] == "ANS-M02-01"

            # CKPA-17 EP-22: PRIVACY_SECURITY_OWNER is denied (HTTP 403) on both curation endpoints.
            pso_cand_resp = await client.get(
                "/api/v1/feedback/candidates",
                headers=_auth_headers(UserRole.PRIVACY_SECURITY_OWNER),
            )
            assert pso_cand_resp.status_code == 403

            pso_export_resp = await client.get(
                "/api/v1/feedback/curation-export",
                headers=_auth_headers(UserRole.PRIVACY_SECURITY_OWNER),
            )
            assert pso_export_resp.status_code == 403

        # Fail-closed default and strict ADMINISTRATOR-only reporter identity visibility.
        service = FeedbackService()
        assert (
            service._can_view_reporter_identity(
                DEV_ROLE_USERS_DIRECTORY[UserRole.ADMINISTRATOR.value]
            )
            is True
        )
        assert (
            service._can_view_reporter_identity(
                DEV_ROLE_USERS_DIRECTORY[UserRole.PRIVACY_SECURITY_OWNER.value]
            )
            is False
        )
        assert service._can_view_reporter_identity(None) is False
        direct_candidates = await service.list_candidates(adapter)  # type: ignore[arg-type]
        assert len(direct_candidates) == 1
        assert direct_candidates[0].reporter_id == "[REDACTED]"
        assert direct_candidates[0].task_id == "[REDACTED]"
        assert direct_candidates[0].answer_package_id == "[REDACTED]"
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
        session.close()
        engine.dispose()
