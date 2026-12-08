"""Phase 3 / US4 tests: 5-user concurrent load, mid-flight withdrawal race, callbacks & export."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.collaboration.feedback.models import FeedbackCandidate
from src.modules.collaboration.feedback.service import FeedbackService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.callbacks import CallbackManager, MetricsCollectorCallback
from src.shared.contracts import (
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    QuotaStatus,
)
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    FeedbackReason,
    PolicyLifecycleStatus,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _passage(pid: str, status: PolicyLifecycleStatus) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-001",
        document_version_id="VER-001",
        title="Chính sách Báo giá",
        content="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
        source_ref="DOC-001#1.2",
        page_number=2,
        clause_ref="Điều 1.2",
        language="vi",
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
        audience=["reader"],
        status=status,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
    )


def _candidate() -> ApplicabilityCandidate:
    return ApplicabilityCandidate(
        version_id="PVER-001",
        policy_id="POL-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
    )


def _cf() -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id="CF-004",
        policy_id="POL-001",
        policy_version_id="PVER-001",
        document_version_id="VER-001",
        field_name="quote_validity_days",
        field_type=CriticalFieldType.DURATION,
        operator=ComparisonOperator.LE,
        value="15",
        unit="ngày làm việc",
        approval_role="sales",
        source_clause="Điều 1.2",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


@pytest.mark.asyncio
async def test_5_concurrent_users_with_mid_flight_withdrawal_blocks_withdrawn_answers() -> None:
    """5 concurrent requests: mid-flight withdrawal on PAS-W blocks 100% of citing requests."""
    state: dict[str, PolicyLifecycleStatus] = {
        "PAS-LIVE": PolicyLifecycleStatus.EFFECTIVE,
        "PAS-WITHDRAW": PolicyLifecycleStatus.EFFECTIVE,
    }
    in_flight_started = asyncio.Event()
    withdrawal_committed = asyncio.Event()

    class _RaceRetrieval:
        def compute_rrf_score(self, vector_rank, fts_rank, trgm_rank=None, *, k=60) -> float:
            return 1.0 / (k + (fts_rank or 1))

        async def search_hybrid(
            self, user, spec: HybridQuerySpec, *, db=None, query_embedding=None
        ):
            _ = (user, db, query_embedding)
            pid = "PAS-WITHDRAW" if "rút" in spec.query.lower() else "PAS-LIVE"
            return [_passage(pid, state[pid])]

        async def fetch_authoritative_passages(self, user, passage_ids, db=None):
            _ = (user, db)
            return {pid: _passage(pid, state[pid]) for pid in passage_ids if pid in state}

    class _SlowLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            p = request.passages[0]
            if p.passage_id == "PAS-WITHDRAW":
                in_flight_started.set()
                await withdrawal_committed.wait()
            else:
                await asyncio.sleep(0.01)
            return LLMGenerationResult(
                guidance_text="Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                verbatim_quotes=[p.content],
                citations=(
                    AnswerCitation(
                        document_id=p.document_id,
                        document_version_id=p.document_version_id,
                        passage_id=p.passage_id,
                        title=p.title,
                        page_number=p.page_number,
                        clause_ref=p.clause_ref,
                        quoted_text=p.content,
                        evidence_url=f"/api/v1/knowledge/passages/{p.passage_id}",
                    ),
                ),
                input_tokens=300,
                output_tokens=90,
                llm_calls_used=1,
            )

    class _NoopAudit:
        async def check_monthly_quota(self, db=None, month_key=None) -> QuotaStatus:
            _ = (db, month_key)
            return QuotaStatus("2026-12", 1, 1000, 1, 2000, True)

        async def record_usage_meter(self, db=None, **kwargs) -> None:
            _ = (db, kwargs)

        async def record_audit_event(self, db=None, **kwargs) -> None:
            _ = (db, kwargs)

    callbacks = CallbackManager()
    collector = MetricsCollectorCallback()
    callbacks.register(collector)

    orch = AnswerOrchestratorService(
        retrieval_port=_RaceRetrieval(),
        llm_generator=_SlowLLM(),
        audit_meter=_NoopAudit(),
        callback_manager=callbacks,
    )

    async def _run_user(idx: int, question: str):
        user = AuthenticatedUser(
            user_id=f"p4-user-{idx}",
            email=f"p4-{idx}@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        return await orch.execute_pipeline_with_timings(
            user,
            AnswerQueryRequest(question=question),
            candidates=[_candidate()],
            critical_fields=[_cf()],
        )

    async def _trigger_withdrawal() -> None:
        await in_flight_started.wait()
        state["PAS-WITHDRAW"] = PolicyLifecycleStatus.WITHDRAWN
        withdrawal_committed.set()

    results = await asyncio.gather(
        _run_user(1, "Hỏi chính sách đang bị rút giữa chừng?"),
        _run_user(2, "Hỏi hiệu lực báo giá chuẩn cho đại lý?"),
        _run_user(3, "Hỏi thời hạn báo giá tiêu chuẩn?"),
        _run_user(4, "Hỏi hiệu lực báo giá B2B?"),
        _run_user(5, "Hỏi chính sách bị rút khẩn cấp?"),
        _trigger_withdrawal(),
    )

    user_results = results[:5]
    # Users 1 and 5 cited PAS-WITHDRAW -> MUST be blocked fail-closed (STALE/HOLD, 0 citations)
    for idx in (0, 4):
        pkg, timings = user_results[idx]
        assert pkg.status in {AnswerStatus.STALE, AnswerStatus.HOLD}
        assert pkg.citations == []
        assert timings.total_ms < 25_000.0
        assert timings.repair_attempted is False

    # Users 2, 3, 4 cited PAS-LIVE -> MUST succeed within latency budget
    for idx in (1, 2, 3):
        pkg, timings = user_results[idx]
        assert pkg.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
        assert len(pkg.citations) == 1
        assert timings.total_ms < 25_000.0

    # Stage callbacks collected all 5 runs with zero PII/email strings
    assert len(collector.events) == 5
    for ev in collector.events:
        dumped = str(ev.to_dict())
        assert "@songnhat.vn" not in dumped


@pytest.mark.asyncio
async def test_curation_export_enforces_pii_redaction_k5_and_no_auto_apply() -> None:
    """KNW 06 curation export redacts PII, enforces auto_applied=False, and keeps k>=5 topics."""
    now = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    rows = [
        FeedbackCandidate(
            id=f"FBK-{i}",
            task_id=f"TASK-{i}",
            answer_package_id=f"ANS-{i}",
            reporter_id=f"u-{i}",
            reason=FeedbackReason.MISSING_SOURCE.value,
            unanswered_topic="Chiết khấu dự án đặc thù",
            comment="Liên hệ khach@example.com hoặc 0901234567 cần bổ sung quy định.",
            candidate_status=PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
            auto_applied=False,
            created_at=now,
        )
        for i in range(5)
    ]
    rows.append(
        FeedbackCandidate(
            id="FBK-RARE",
            task_id="TASK-RARE",
            answer_package_id="ANS-RARE",
            reporter_id="u-rare",
            reason=FeedbackReason.WRONG_SCOPE.value,
            unanswered_topic="Chủ đề hiếm gặp chỉ 1 lần",
            comment="Cần làm rõ thêm.",
            candidate_status=PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
            auto_applied=False,
            created_at=now,
        )
    )

    class _FakeScalars:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

    class _FakeExecResult:
        def __init__(self, items):
            self._items = items

        def scalars(self):
            return _FakeScalars(self._items)

    class _FakeDB:
        def __init__(self) -> None:
            self._call = 0

        async def execute(self, stmt):
            _ = stmt
            self._call += 1
            if self._call == 1:
                return _FakeExecResult(rows)
            return _FakeExecResult([r.unanswered_topic for r in rows])

    export = await FeedbackService().build_curation_export(_FakeDB())  # type: ignore[arg-type]
    assert export.auto_applied is False
    assert export.k_anonymity_threshold == 5
    assert export.total_candidates == 6
    assert all(c.auto_applied is False for c in export.candidates)
    assert all("khach@example.com" not in c.comment for c in export.candidates)
    assert all("0901234567" not in c.comment for c in export.candidates)
    assert len(export.unanswered_topics) == 1
    assert export.unanswered_topics[0].count == 5
