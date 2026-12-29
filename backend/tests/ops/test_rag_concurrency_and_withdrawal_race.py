"""Phase 3 / US4 tests: 5-user concurrent load, mid-flight withdrawal race, callbacks & export."""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from kombu.exceptions import OperationalError as KombuOperationalError
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

import src.ai_gateway.local_onnx as local_onnx_module
import src.modules.policy.admin.service as admin_service_module
from src.ai_gateway.local_onnx import (
    LocalOnnxEmbedder,
    SlidingWindowConfig,
    evict_loaded_embedder_passages,
)
from src.config import settings
from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.collaboration.feedback.models import FeedbackCandidate
from src.modules.collaboration.feedback.service import FeedbackService
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.knowledge.retrieval.cache import (
    PermissionScopedRetrievalCache,
    get_shared_retrieval_cache,
)
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.admin.service import AdminService
from src.modules.policy.models import CriticalField, Policy, PolicyLifecycleEvent, PolicyVersion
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

        def all(self):
            return self._items

    class _FakeDB:
        def __init__(self) -> None:
            self._call = 0

        async def execute(self, stmt):
            _ = stmt
            self._call += 1
            if self._call == 1:
                return _FakeExecResult(rows)
            return _FakeExecResult([(r.unanswered_topic, r.reporter_id) for r in rows])

    export = await FeedbackService().build_curation_export(_FakeDB())  # type: ignore[arg-type]
    assert export.auto_applied is False
    assert export.k_anonymity_threshold == 5
    assert export.total_candidates == 6
    assert all(c.auto_applied is False for c in export.candidates)
    assert all("khach@example.com" not in c.comment for c in export.candidates)
    assert all("0901234567" not in c.comment for c in export.candidates)
    assert len(export.unanswered_topics) == 1
    assert export.unanswered_topics[0].count == 5


@pytest.mark.asyncio
async def test_curation_export_suppresses_single_user_five_submissions() -> None:
    """M-08: 1 user submitting 5+ feedback rows must NOT clear k=5 distinct-reporter threshold."""
    now = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    rows = [
        FeedbackCandidate(
            id=f"FBK-SAME-{i}",
            task_id=f"TASK-SAME-{i}",
            answer_package_id=f"ANS-SAME-{i}",
            reporter_id="same-reporter-01",
            reason=FeedbackReason.MISSING_SOURCE.value,
            unanswered_topic="Chiết khấu dự án đặc thù",
            comment="Cần bổ sung quy định.",
            candidate_status=PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
            auto_applied=False,
            created_at=now,
        )
        for i in range(6)
    ]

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

        def all(self):
            return self._items

    class _FakeDB:
        def __init__(self) -> None:
            self._call = 0

        async def execute(self, stmt):
            _ = stmt
            self._call += 1
            if self._call == 1:
                return _FakeExecResult(rows)
            return _FakeExecResult([(r.unanswered_topic, r.reporter_id) for r in rows])

    export = await FeedbackService().build_curation_export(_FakeDB())  # type: ignore[arg-type]
    assert export.auto_applied is False
    assert export.k_anonymity_threshold == 5
    assert export.total_candidates == 6
    assert export.unanswered_topics == []


def _make_harness_onnx_embedder(
    *,
    on_run_hook: Any | None = None,
) -> LocalOnnxEmbedder:
    """Build a real LocalOnnxEmbedder instance stubbing only ONNX runtime & tokenizer I/O."""
    embedder = LocalOnnxEmbedder.__new__(LocalOnnxEmbedder)
    embedder._np = np
    embedder._q_prefix = ""
    embedder._p_prefix = ""
    embedder._window_cfg = SlidingWindowConfig(
        max_length=128,
        window_tokens=128,
        stride_tokens=64,
        header_max_tokens=32,
        passage_max_chars=2000,
    )
    embedder._passage_cache = OrderedDict()
    embedder._cache_epoch = 0
    embedder._lock = threading.Lock()
    embedder._tokenizer = SimpleNamespace(
        encode=lambda text, add_special_tokens=True: SimpleNamespace(
            ids=[1, 2, 3],
            type_ids=[0, 0, 0],
        )
    )
    embedder._build_passage_windows = lambda text: [([1, 2, 3], [0, 0, 0])]  # type: ignore[method-assign]

    def _run_id_sequences(seqs: Any) -> Any:
        if callable(on_run_hook):
            on_run_hook(seqs)
        return np.tile(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), (len(seqs), 1))

    embedder._run_id_sequences = _run_id_sequences  # type: ignore[method-assign]
    return embedder


def test_m06_local_onnx_embedder_evict_passages_and_clear_cache() -> None:
    """M-06: evict_passages targets IDs, bumps epoch, and clear_passage_cache wipes all."""
    embedder = _make_harness_onnx_embedder()
    embedder.encode_passages(
        [
            ("PAS-A", "Quy định chiết khấu A"),
            ("PAS-B", "Quy định chiết khấu B"),
            ("PAS-C", "Quy định chiết khấu C"),
        ]
    )
    assert len(embedder._passage_cache) == 3
    assert embedder._cache_epoch == 0

    # Empty / blank targets must be no-op without bumping epoch.
    assert embedder.evict_passages([]) == 0
    assert embedder.evict_passages(["", ""]) == 0
    assert embedder._cache_epoch == 0

    # Non-empty target not currently cached still bumps epoch to block in-flight TOCTOU writes.
    assert embedder.evict_passages(["PAS-UNCACHED"]) == 0
    assert embedder._cache_epoch == 1
    assert len(embedder._passage_cache) == 3

    # Targeted eviction removes only PAS-A and PAS-B, leaving PAS-C intact.
    assert embedder.evict_passages(["PAS-A", "PAS-B"]) == 2
    assert embedder._cache_epoch == 2
    assert {pid for pid, _ in embedder._passage_cache} == {"PAS-C"}

    # Full cache clear removes remaining entries and bumps epoch.
    assert embedder.clear_passage_cache() == 1
    assert embedder._cache_epoch == 3
    assert len(embedder._passage_cache) == 0


def test_m06_local_onnx_embedder_mid_encode_epoch_toctou_prevents_resurrection() -> None:
    """M-06: mid-encode eviction bumps _cache_epoch so withdrawn vector never enters cache."""
    encode_started = threading.Event()
    eviction_done = threading.Event()
    hook_active = {"enabled": True}

    embedder = _make_harness_onnx_embedder()

    def _stack_with_toctou_pause(arrays: Any, axis: int = 0) -> Any:
        # Runs outside embedder._lock between ONNX forward pass and cache write-back.
        if hook_active["enabled"]:
            encode_started.set()
            assert eviction_done.wait(timeout=5.0)
        return np.stack(arrays, axis=axis)

    embedder._np = SimpleNamespace(stack=_stack_with_toctou_pause, float32=np.float32)
    result_box: dict[str, Any] = {}
    error_box: list[BaseException] = []

    def _worker() -> None:
        try:
            result_box.update(
                embedder.encode_passages([("PAS-RACE", "Chính sách đang bị thu hồi giữa chừng")])
            )
        except BaseException as exc:  # pragma: no cover
            error_box.append(exc)

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()
    assert encode_started.wait(timeout=5.0)

    # Withdrawal triggers eviction while _worker is between ONNX inference and cache write-back.
    evicted_now = embedder.evict_passages(["PAS-RACE"])
    assert evicted_now == 0
    assert embedder._cache_epoch == 1
    eviction_done.set()
    worker.join(timeout=5.0)

    assert not error_box
    assert "PAS-RACE" in result_box
    # Critical TOCTOU invariant: PAS-RACE MUST NOT be resurrected in RAM cache.
    assert embedder._passage_cache == OrderedDict()

    # Subsequent clean encode with stable epoch caches normally.
    hook_active["enabled"] = False
    embedder.encode_passages([("PAS-CLEAN", "Chính sách hiệu lực")])
    assert {pid for pid, _ in embedder._passage_cache} == {"PAS-CLEAN"}


def test_m06_evict_loaded_embedder_passages_is_cold_safe_without_lazy_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-06: evict_loaded_embedder_passages must never trigger lazy ONNX init when cold."""
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", None)
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INIT_ATTEMPTED", False)

    def _forbid_lazy_init() -> None:
        raise AssertionError("get_local_onnx_embedder must not be called when embedder is cold")

    monkeypatch.setattr(local_onnx_module, "get_local_onnx_embedder", _forbid_lazy_init)

    assert evict_loaded_embedder_passages(["PAS-COLD-1"]) == 0
    assert evict_loaded_embedder_passages(None) == 0
    assert local_onnx_module._EMBEDDER_INSTANCE is None
    assert local_onnx_module._EMBEDDER_INIT_ATTEMPTED is False

    # When already loaded, helper evicts targeted IDs or clears entire cache.
    loaded = _make_harness_onnx_embedder()
    loaded.encode_passages([("PAS-HOT-1", "Nội dung 1"), ("PAS-HOT-2", "Nội dung 2")])
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", loaded)

    assert evict_loaded_embedder_passages(["PAS-HOT-1"]) == 1
    assert {pid for pid, _ in loaded._passage_cache} == {"PAS-HOT-2"}
    assert evict_loaded_embedder_passages(None) == 1
    assert len(loaded._passage_cache) == 0


class _FakeRedisClient:
    """In-memory Redis stub supporting tombstones, reverse-index sets, and epoch counter."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def mget(self, keys: list[str]) -> list[str | None]:
        return [self.kv.get(k) for k in keys]

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = str(value)
        if ex is not None:
            self.ttls[key] = ex
        return True

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.kv[key] = str(value)
        self.ttls[key] = ttl
        return True

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    def sadd(self, key: str, *values: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(str(v) for v in values)
        return len(bucket) - before

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            k = key.decode("utf-8") if isinstance(key, bytes) else str(key)
            if k in self.kv:
                del self.kv[k]
                deleted += 1
            if k in self.sets:
                del self.sets[k]
                deleted += 1
        return deleted

    def incr(self, key: str) -> int:
        val = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(val)
        return val

    def pipeline(self, transaction: bool = True) -> Any:
        _ = transaction
        parent = self

        class _Pipe:
            def __init__(self) -> None:
                self._ops: list[Any] = []

            def setex(self, key: str, ttl: int, value: str) -> Any:
                self._ops.append(lambda: parent.setex(key, ttl, value))
                return self

            def set(self, key: str, value: str, ex: int | None = None) -> Any:
                self._ops.append(lambda: parent.set(key, value, ex=ex))
                return self

            def sadd(self, key: str, *values: str) -> Any:
                self._ops.append(lambda: parent.sadd(key, *values))
                return self

            def expire(self, key: str, ttl: int) -> Any:
                self._ops.append(lambda: parent.expire(key, ttl))
                return self

            def execute(self) -> list[Any]:
                return [op() for op in self._ops]

        return _Pipe()

    def close(self) -> None:
        return None


class _SQLiteAsyncSessionM06(AsyncSession):
    """Real AsyncSession backed by isolated SQLite for end-to-end M-06 lifecycle/retrieval tests."""

    def __init__(self, sync_session: Session) -> None:
        super().__init__()
        self._sync_session = sync_session

    @asynccontextmanager
    async def begin_nested(self):  # type: ignore[override]
        with self._sync_session.begin_nested():
            yield self

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        _ = args, kwargs
        return self._sync_session.execute(statement)

    async def get(self, entity: Any, ident: Any, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        _ = args, kwargs
        return self._sync_session.get(entity, ident)

    def add(self, instance: object, _warn: bool = True) -> None:  # type: ignore[override]
        _ = _warn
        self._sync_session.add(instance)

    async def flush(self, objects: Any | None = None) -> None:  # type: ignore[override]
        _ = objects
        self._sync_session.flush()

    async def commit(self) -> None:
        self._sync_session.commit()


@pytest.mark.asyncio
async def test_m06_e2e_onnx_scheduled_to_effective_supersede_and_withdrawal_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-06 E2E: ONNX retrieval + scheduled->effective auto-supersede + withdrawal full purge."""
    vn_now = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            return vn_now.astimezone(tz) if tz is not None else vn_now

    monkeypatch.setattr(admin_service_module, "datetime", _FrozenDateTime)
    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", True)

    fake_redis = _FakeRedisClient()
    retrieval_cache = PermissionScopedRetrievalCache(redis_client=fake_redis, use_redis=True)
    monkeypatch.setattr(
        "src.modules.policy.admin.service.get_shared_retrieval_cache",
        lambda: retrieval_cache,
    )
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_shared_retrieval_cache",
        lambda: retrieval_cache,
    )
    monkeypatch.setattr(admin_service_module.redis, "from_url", lambda *a, **kw: fake_redis)

    class _DownCelery:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _ = args, kwargs
            self.conf = SimpleNamespace()

        def send_task(self, *args: Any, **kwargs: Any) -> None:
            _ = args, kwargs
            raise KombuOperationalError("broker offline in test -> force direct Redis fallback")

        def close(self) -> None:
            return None

    monkeypatch.setattr(admin_service_module, "Celery", _DownCelery)

    embedder = _make_harness_onnx_embedder()
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", embedder)
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_local_onnx_embedder",
        lambda: embedder,
    )
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_local_onnx_reranker",
        lambda: None,
    )

    engine = create_engine("sqlite+pysqlite:///:memory:")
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
    Base.metadata.create_all(engine, tables=tables)

    reader = AuthenticatedUser(
        user_id="reader-m06",
        email="reader-m06@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader", "sales"}),
    )
    approver = AuthenticatedUser(
        user_id="owner-approver-m06",
        email="approver-m06@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
        allowed_audiences=frozenset({"reader", "sales", "policy_owner"}),
    )

    try:
        with Session(engine) as sync_session:
            sync_session.add_all(
                [
                    Document(
                        id="DOC-M06",
                        title="Chính sách chiết khấu báo giá B2B",
                        policy_family="commercial_quoting_approval",
                        authority_tier="policy",
                        owner="owner-author-m06",
                        source_ref="POL-M06",
                    ),
                    DocumentVersion(
                        id="DVER-M06-OLD",
                        document_id="DOC-M06",
                        recorded_at=vn_now - timedelta(days=30),
                        effective_from=vn_now - timedelta(days=20),
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                    ),
                    DocumentVersion(
                        id="DVER-M06-NEW",
                        document_id="DOC-M06",
                        recorded_at=vn_now - timedelta(days=2),
                        effective_from=vn_now - timedelta(hours=1),
                        status=PolicyLifecycleStatus.SCHEDULED.value,
                        supersedes_version_id="DVER-M06-OLD",
                    ),
                    Policy(
                        id="POL-M06",
                        title="Chính sách chiết khấu báo giá B2B",
                        policy_family="commercial_quoting_approval",
                    ),
                    PolicyVersion(
                        id="PVER-M06-OLD",
                        policy_id="POL-M06",
                        document_version_id="DVER-M06-OLD",
                        scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                        effective_from=vn_now - timedelta(days=20),
                        recorded_at=vn_now - timedelta(days=30),
                        owner="owner-author-m06",
                    ),
                    PolicyVersion(
                        id="PVER-M06-NEW",
                        policy_id="POL-M06",
                        document_version_id="DVER-M06-NEW",
                        supersedes_version_id="PVER-M06-OLD",
                        scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.SCHEDULED.value,
                        effective_from=vn_now - timedelta(hours=1),
                        recorded_at=vn_now - timedelta(days=2),
                        owner="owner-author-m06",
                    ),
                    Passage(
                        id="PAS-M06-OLD",
                        document_id="DOC-M06",
                        document_version_id="DVER-M06-OLD",
                        title="Chiết khấu B2B bản cũ",
                        content="Chiết khấu báo giá B2B chuẩn tối đa 10% áp dụng toàn quốc.",
                        source_ref="POL-M06#old",
                        page_number=1,
                        clause_ref="Điều 2.1",
                        language="vi",
                        scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                        has_essential_attachments=True,
                        is_tombstoned=False,
                    ),
                    Passage(
                        id="PAS-M06-NEW",
                        document_id="DOC-M06",
                        document_version_id="DVER-M06-NEW",
                        title="Chiết khấu B2B bản mới",
                        content="Chiết khấu báo giá B2B chuẩn tối đa 12% áp dụng toàn quốc.",
                        source_ref="POL-M06#new",
                        page_number=1,
                        clause_ref="Điều 2.1",
                        language="vi",
                        scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.SCHEDULED.value,
                        has_essential_attachments=True,
                        is_tombstoned=False,
                    ),
                    CriticalField(
                        id="CF-M06-OLD",
                        policy_id="POL-M06",
                        policy_version_id="PVER-M06-OLD",
                        document_version_id="DVER-M06-OLD",
                        field_name="max_discount_b2b",
                        field_type="number",
                        operator="<=",
                        value="10",
                        unit="%",
                        approval_role="sales",
                        source_clause="Điều 2.1",
                        scope="company:SN",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                    ),
                    CriticalField(
                        id="CF-M06-NEW",
                        policy_id="POL-M06",
                        policy_version_id="PVER-M06-NEW",
                        document_version_id="DVER-M06-NEW",
                        field_name="max_discount_b2b",
                        field_type="number",
                        operator="<=",
                        value="12",
                        unit="%",
                        approval_role="sales",
                        source_clause="Điều 2.1",
                        scope="company:SN",
                        audience="reader,sales",
                        status=PolicyLifecycleStatus.SCHEDULED.value,
                    ),
                    AnswerPackageRecord(
                        id="ANS-M06-OLD",
                        task_id="TASK-M06-OLD",
                        user_id=reader.user_id,
                        original_question="Chiết khấu báo giá B2B chuẩn tối đa bao nhiêu?",
                        governing_date=date(2026, 12, 28),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="Chiết khấu chuẩn tối đa 10%.",
                        is_stale=False,
                    ),
                ]
            )
            sync_session.flush()
            sync_session.add(
                AnswerCitationRecord(
                    answer_package_id="ANS-M06-OLD",
                    passage_id="PAS-M06-OLD",
                    document_version_id="DVER-M06-OLD",
                    policy_version_id="PVER-M06-OLD",
                    page_number=1,
                    clause_ref="Điều 2.1",
                )
            )
            sync_session.commit()

            db = _SQLiteAsyncSessionM06(sync_session)
            retrieval_svc = RetrievalService(cache=retrieval_cache)
            admin_svc = AdminService()
            query_spec = HybridQuerySpec(
                query="Chiết khấu báo giá B2B chuẩn tối đa bao nhiêu",
                governing_date=date(2026, 12, 28),
                top_k=5,
            )

            # Step 1: Before activation, ONNX-enabled retrieval returns PAS-M06-OLD and caches it.
            hits_before = await retrieval_svc.search_hybrid(reader, query_spec, db=db)
            assert [p.passage_id for p in hits_before] == ["PAS-M06-OLD"]
            assert "PAS-M06-OLD" in {pid for pid, _ in embedder._passage_cache}

            # Step 2: scheduled -> effective auto-supersedes PVER-M06-OLD & marks ANS-M06-OLD stale.
            trans_resp = await admin_svc.transition_policy_status(
                db,
                approver,
                "PVER-M06-NEW",
                PolicyLifecycleStatus.EFFECTIVE,
                "Kích hoạt phiên bản chiết khấu B2B mới.",
            )
            assert trans_resp.previous_status == PolicyLifecycleStatus.SCHEDULED
            assert trans_resp.current_status == PolicyLifecycleStatus.EFFECTIVE
            assert sync_session.get(PolicyVersion, "PVER-M06-OLD").status == "superseded"
            assert sync_session.get(Passage, "PAS-M06-OLD").status == "superseded"
            assert sync_session.get(CriticalField, "CF-M06-OLD").status == "superseded"
            assert sync_session.get(AnswerPackageRecord, "ANS-M06-OLD").is_stale is True

            # Step 3: Retrieval now serves PAS-M06-NEW and populates ONNX RAM + Redis cache.
            hits_active = await retrieval_svc.search_hybrid(reader, query_spec, db=db)
            assert [p.passage_id for p in hits_active] == ["PAS-M06-NEW"]
            assert "PAS-M06-NEW" in {pid for pid, _ in embedder._passage_cache}

            # Record an answer citing the newly effective version.
            sync_session.add(
                AnswerPackageRecord(
                    id="ANS-M06-NEW",
                    task_id="TASK-M06-NEW",
                    user_id=reader.user_id,
                    original_question=query_spec.query,
                    governing_date=date(2026, 12, 28),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="Chiết khấu chuẩn tối đa 12%.",
                    is_stale=False,
                )
            )
            sync_session.flush()
            sync_session.add(
                AnswerCitationRecord(
                    answer_package_id="ANS-M06-NEW",
                    passage_id="PAS-M06-NEW",
                    document_version_id="DVER-M06-NEW",
                    policy_version_id="PVER-M06-NEW",
                    page_number=1,
                    clause_ref="Điều 2.1",
                )
            )
            sync_session.commit()

            epoch_before_wd = embedder._cache_epoch
            redis_epoch_before = int(fake_redis.kv.get("ckpa:retrieval_cache:epoch", "0"))

            # Step 4: Withdraw PVER-M06-NEW -> purges ONNX cache, Redis tombstones/epoch, stale.
            wd_resp = await admin_svc.withdraw_policy_immediately(
                db,
                approver,
                "PVER-M06-NEW",
                "Thu hồi khẩn cấp phiên bản mới trong diễn tập M-06.",
            )
            assert wd_resp.status == PolicyLifecycleStatus.WITHDRAWN
            assert wd_resp.stale_answers_marked == 1
            assert wd_resp.cache_purge_source == "direct_redis_fallback"

            # Verify DB audit & impact artifacts.
            assert sync_session.get(AnswerPackageRecord, "ANS-M06-NEW").is_stale is True
            events = sync_session.scalars(
                select(PolicyLifecycleEvent).order_by(PolicyLifecycleEvent.id.asc())
            ).all()
            event_transitions = [
                (e.policy_version_id, e.from_status, e.to_status) for e in events
            ]
            assert ("PVER-M06-OLD", "effective", "superseded") in event_transitions
            assert ("PVER-M06-NEW", "scheduled", "effective") in event_transitions
            assert ("PVER-M06-NEW", "effective", "withdrawn") in event_transitions

            impacts = sync_session.scalars(select(ChangeImpactReport)).all()
            impact_types = {imp.event_type for imp in impacts}
            assert {"lifecycle_effective", "lifecycle_superseded", "immediate_withdrawal"}.issubset(
                impact_types
            )

            # Verify Redis tombstones + epoch increment.
            assert "ckpa:withdrawn:pv:PVER-M06-NEW" in fake_redis.kv
            assert "ckpa:withdrawn:dv:DVER-M06-NEW" in fake_redis.kv
            assert int(fake_redis.kv["ckpa:retrieval_cache:epoch"]) > redis_epoch_before

            # Verify ONNX RAM cache evicted PAS-M06-NEW and bumped epoch.
            assert "PAS-M06-NEW" not in {pid for pid, _ in embedder._passage_cache}
            assert embedder._cache_epoch > epoch_before_wd

            # Step 5: Re-query with ONNX enabled -> zero withdrawn retrieval hits.
            hits_after_wd = await retrieval_svc.search_hybrid(reader, query_spec, db=db)
            assert hits_after_wd == []
            assert "PAS-M06-NEW" not in {pid for pid, _ in embedder._passage_cache}
    finally:
        engine.dispose()
        # Reset shared retrieval cache cleanly in case anything touched it.
        get_shared_retrieval_cache().invalidate_all()
