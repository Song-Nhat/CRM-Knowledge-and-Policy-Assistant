"""TDD regression suite for OPS-05 distributed cache, mid-gen disable, quota & edge cases."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.db import Base, get_db
from src.main import app
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerPackage, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.answer.validation.service import ValidationService, _normalize_numeric_text
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.knowledge.ingestion.models import ImportBatch
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.admin.service import AdminService
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser, create_access_token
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
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AuthorityUnavailable
from src.shared.scope import scope_matches_filter


class _FakeRedisPipeline:
    """Minimal non-transactional Redis pipeline double for _FakeRedis."""

    def __init__(self, parent: _FakeRedis) -> None:
        self._parent = parent
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def setex(self, key: str, ttl: int, value: str) -> _FakeRedisPipeline:
        self._ops.append(("setex", (key, ttl, value)))
        return self

    def sadd(self, key: str, *values: str) -> _FakeRedisPipeline:
        self._ops.append(("sadd", (key, *values)))
        return self

    def expire(self, key: str, ttl: int) -> _FakeRedisPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def execute(self) -> list[Any]:
        self._parent._check()
        results: list[Any] = []
        for method_name, args in self._ops:
            results.append(getattr(self._parent, method_name)(*args))
        self._ops.clear()
        return results


class _FakeRedis:
    """Minimal thread-safe synchronous in-memory Redis double supporting pipeline and TTL ops."""

    def __init__(self, *, fail_on_ops: bool = False) -> None:
        self._lock = threading.Lock()
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}
        self.fail_on_ops = fail_on_ops
        self.pipeline_calls = 0
        self.incr_calls = 0
        self.closed = False

    def _check(self) -> None:
        if self.fail_on_ops:
            raise redis.ConnectionError("Simulated Redis outage")

    def pipeline(self, *, transaction: bool = False) -> _FakeRedisPipeline:
        _ = transaction
        with self._lock:
            self.pipeline_calls += 1
        return _FakeRedisPipeline(self)

    def get(self, key: str) -> str | None:
        self._check()
        with self._lock:
            return self.kv.get(key)

    def mget(self, keys: list[str]) -> list[str | None]:
        self._check()
        with self._lock:
            return [self.kv.get(k) for k in keys]

    def set(self, key: str, value: str) -> bool:
        self._check()
        with self._lock:
            self.kv[key] = value
        return True

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self._check()
        with self._lock:
            self.kv[key] = value
            self.ttls[key] = int(ttl)
        return True

    def incr(self, key: str) -> int:
        with self._lock:
            self.incr_calls += 1
        self._check()
        with self._lock:
            next_val = int(self.kv.get(key, "0")) + 1
            self.kv[key] = str(next_val)
            return next_val

    def sadd(self, key: str, *values: str) -> int:
        self._check()
        with self._lock:
            bucket = self.sets.setdefault(key, set())
            before = len(bucket)
            bucket.update(values)
            return len(bucket) - before

    def smembers(self, key: str) -> set[str]:
        self._check()
        with self._lock:
            return set(self.sets.get(key, set()))

    def expire(self, key: str, ttl: int) -> bool:
        self._check()
        with self._lock:
            self.ttls[key] = int(ttl)
        return True

    def delete(self, *keys: str) -> int:
        self._check()
        removed = 0
        with self._lock:
            for key in keys:
                if key in self.kv:
                    del self.kv[key]
                    removed += 1
                if key in self.sets:
                    del self.sets[key]
                    removed += 1
        return removed

    def close(self) -> None:
        self.closed = True


class _AsyncSessionAdapter:
    """Wrap a sync SQLite Session with the async methods used by services/routers."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


def _user(
    user_id: str = "u-ops05",
    role: UserRole = UserRole.READER,
    audiences: tuple[str, ...] = ("reader", "sales"),
) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset(audiences),
    )


def _passage(
    pid: str = "PSG-1",
    *,
    doc_ver: str = "DV-1",
    content: str = "Chiết khấu tối đa 10% do Trưởng phòng duyệt.",
    audience: list[str] | None = None,
) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-1",
        document_version_id=doc_ver,
        title="Chính sách chiết khấu",
        content=content,
        source_ref="POL-1",
        page_number=1,
        clause_ref="Điều 1",
        language="vi",
        scope="company:SN;branch:all",
        audience=audience or ["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime.now(UTC) - timedelta(days=5),
    )


# ---------------------------------------------------------------------------
# 1. OPS-05 Redis-backed PermissionScopedRetrievalCache & RetrievalService
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_redis_retrieval_cache_put_get_reverse_index_and_purge() -> None:
    fake_redis = _FakeRedis()
    cache_w1 = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    cache_w2 = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)

    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", applicable_version_ids=("DV-1",))
    p1 = _passage("PSG-1", doc_ver="DV-1")

    key = cache_w1.put(user, spec, [p1])
    assert fake_redis.pipeline_calls == 1
    assert key in fake_redis.kv
    assert fake_redis.ttls[key] == 120
    assert key in fake_redis.sets["doc_cache_keys:DV-1"]
    assert key in fake_redis.sets["search_index_keys:DV-1"]
    assert fake_redis.ttls["doc_cache_keys:DV-1"] >= 180
    assert fake_redis.ttls["search_index_keys:DV-1"] >= 180

    # Second worker instance reads shared hit from Redis
    hit = cache_w2.get(user, spec)
    assert hit is not None
    assert [p.passage_id for p in hit] == ["PSG-1"]

    # Purge writes shared tombstones first and removes key from Redis via reverse index
    purged = await cache_w2.purge_policy_caches("PV-1", "DV-1")
    assert purged >= 1
    assert "ckpa:withdrawn:dv:DV-1" in fake_redis.kv
    assert "ckpa:withdrawn:pv:PV-1" in fake_redis.kv
    assert key not in fake_redis.kv
    assert cache_w1.get(user, spec) is None


@pytest.mark.asyncio
async def test_redis_withdrawal_race_worker_a_purge_blocks_worker_b_put() -> None:
    fake_redis = _FakeRedis()
    cache_worker_a = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    cache_worker_b = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", applicable_version_ids=("DV-RACE",))
    p_race = _passage("PSG-RACE", doc_ver="DV-RACE")

    # Worker A withdraws policy before Celery completes: writes shared Redis tombstones immediately
    await cache_worker_a.purge_policy_caches("PV-RACE", "DV-RACE")
    assert "ckpa:withdrawn:dv:DV-RACE" in fake_redis.kv
    assert "ckpa:withdrawn:pv:PV-RACE" in fake_redis.kv

    # In-flight Worker B (empty local withdrawn set) tries to put() -> blocked by Redis tombstone
    key = cache_worker_b.put(user, spec, [p_race])
    assert key not in fake_redis.kv
    assert cache_worker_b._entries == {}
    assert cache_worker_b.get(user, spec) is None


def test_retrieval_cache_key_rolls_over_at_vn_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_redis = _FakeRedis()
    cache = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", governing_date=None)
    p1 = _passage("PSG-MIDNIGHT", doc_ver="DV-MIDNIGHT")

    monkeypatch.setattr(
        PermissionScopedRetrievalCache, "_today_vn", staticmethod(lambda: date(2026, 12, 6))
    )
    cache.put(user, spec, [p1])
    assert cache.get(user, spec) is not None

    # After VN midnight (23:59 -> 00:00), governing_date=None resolves to new date -> cache miss
    monkeypatch.setattr(
        PermissionScopedRetrievalCache, "_today_vn", staticmethod(lambda: date(2026, 12, 7))
    )
    assert cache.get(user, spec) is None


def test_invalidate_all_bypasses_backoff_and_logs_warning(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("src.modules.knowledge.retrieval.cache.settings.APP_ENV", "production")
    fake_redis = _FakeRedis(fail_on_ops=True)
    cache = PermissionScopedRetrievalCache(ttl_seconds=60.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu")

    # First get() hits Redis failure and activates 5s backoff
    assert cache.get(user, spec) is None
    assert cache._redis_backoff_until > 0.0

    # invalidate_all() must bypass backoff, attempt incr(), and log warning on failure
    with caplog.at_level(logging.WARNING):
        cache.invalidate_all()
    assert fake_redis.incr_calls == 1
    assert any(
        "retrieval_cache_redis_epoch_bump_failed" in rec.message for rec in caplog.records
    )


def test_retrieval_cache_thread_safety_and_non_closing_failure_recovery() -> None:
    # 1) _note_redis_failure drops shared client reference WITHOUT closing active client
    auto_cache = PermissionScopedRetrievalCache(ttl_seconds=60.0)
    spy_client = _FakeRedis()
    auto_cache._redis_client = spy_client
    auto_cache._note_redis_failure(spy_client)
    assert auto_cache._redis_client is None
    assert spy_client.closed is False

    # 2) Concurrent get/put/invalidate_all/purge_policy_caches under heavy thread contention
    for use_redis in (False, True):
        fake_redis = _FakeRedis() if use_redis else None
        cache = PermissionScopedRetrievalCache(
            ttl_seconds=60.0,
            max_entries=16,
            redis_client=fake_redis,
            use_redis=use_redis,
        )
        users = [_user(f"u-thr-{i}") for i in range(6)]
        passages = [_passage(f"PSG-T-{i}", doc_ver=f"DV-T-{i}") for i in range(6)]

        def _worker(worker_id: int) -> None:
            for step in range(40):
                u = users[(worker_id + step) % len(users)]
                p = passages[(worker_id + step) % len(passages)]
                spec = HybridQuerySpec(
                    query=f"chiết khấu {step % 5}",
                    applicable_version_ids=(p.document_version_id,),
                )
                cache.put(u, spec, [p])
                cache.get(u, spec)
                if step % 13 == 0:
                    cache.invalidate_all()
                if step % 19 == 0:
                    asyncio.run(
                        cache.purge_policy_caches(
                            f"PV-T-{worker_id % 3}",
                            f"DV-T-{worker_id % 3}",
                        )
                    )

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_worker, i) for i in range(8)]
            for fut in futures:
                fut.result()

        cache.reset_for_tests()
        assert cache._entries == {}
        assert cache._doc_version_index == {}
        assert cache._withdrawn_doc_versions == set()
        assert cache._epoch == 0
        assert cache._redis_backoff_until == 0.0


def test_redis_retrieval_cache_tombstone_evicts_hit_and_refuses_put() -> None:
    fake_redis = _FakeRedis()
    cache = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", applicable_version_ids=("DV-TOMB",))
    p1 = _passage("PSG-T", doc_ver="DV-TOMB")

    key = cache.put(user, spec, [p1])
    assert cache.get(user, spec) is not None

    # Another worker writes withdrawal tombstone in Redis
    fake_redis.set("ckpa:withdrawn:dv:DV-TOMB", "2026-12-06T20:00:00+07:00")
    assert cache.get(user, spec) is None
    assert key not in fake_redis.kv
    assert cache._entries == {}

    # Attempting to re-cache tombstoned document version is refused
    cache.put(user, spec, [p1])
    assert key not in fake_redis.kv
    assert cache._entries == {}


def test_redis_retrieval_cache_invalidate_all_bumps_shared_epoch() -> None:
    fake_redis = _FakeRedis()
    cache_w1 = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    cache_w2 = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", applicable_version_ids=("DV-EPOCH",))
    p1 = _passage("PSG-E1", doc_ver="DV-EPOCH")
    p2 = _passage("PSG-E2", doc_ver="DV-EPOCH")

    cache_w1.put(user, spec, [p1])
    hit_before = cache_w2.get(user, spec)
    assert hit_before is not None
    assert [p.passage_id for p in hit_before] == ["PSG-E1"]

    # Worker 1 calls invalidate_all(): bumps shared Redis epoch in O(1)
    cache_w1.invalidate_all()
    assert fake_redis.kv["ckpa:retrieval_cache:epoch"] == "1"

    # Worker 2 (unchanged local _epoch=0) immediately misses stale pre-invalidation key
    assert cache_w2.get(user, spec) is None

    # A freshly restarted Worker 3 also sees the bumped epoch and shares new entries
    cache_w3 = PermissionScopedRetrievalCache(ttl_seconds=120.0, redis_client=fake_redis)
    assert cache_w3.get(user, spec) is None
    cache_w1.put(user, spec, [p2])
    hit_after = cache_w3.get(user, spec)
    assert hit_after is not None
    assert [p.passage_id for p in hit_after] == ["PSG-E2"]


def test_redis_retrieval_cache_staging_prod_fail_closed_on_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("src.modules.knowledge.retrieval.cache.settings.APP_ENV", "production")
    fake_redis = _FakeRedis()
    cache = PermissionScopedRetrievalCache(ttl_seconds=60.0, redis_client=fake_redis)
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu", applicable_version_ids=("DV-PROD",))
    p1 = _passage("PSG-P", doc_ver="DV-PROD")

    # Healthy Redis in production stores in Redis ONLY (never in local RAM)
    key = cache.put(user, spec, [p1])
    assert key in fake_redis.kv
    assert cache._entries == {}
    assert cache.get(user, spec) is not None

    # Redis outage in production fails closed (returns None, never reads local RAM)
    fake_redis.fail_on_ops = True
    assert cache.get(user, spec) is None
    cache.put(user, spec, [p1])
    assert cache._entries == {}


@pytest.mark.asyncio
async def test_retrieval_service_uses_shared_redis_cache_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("src.modules.knowledge.retrieval.service.settings.APP_ENV", "production")
    fake_redis = _FakeRedis()
    shared = PermissionScopedRetrievalCache(ttl_seconds=60.0, redis_client=fake_redis)
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_shared_retrieval_cache",
        lambda: shared,
    )

    p_obj = _passage("PSG-SHARED", doc_ver="DV-SHARED")
    db_calls = 0

    class _FakeRow:
        def __init__(self) -> None:
            self.id = p_obj.passage_id
            self.document_id = p_obj.document_id
            self.document_version_id = p_obj.document_version_id
            self.title = p_obj.title
            self.content = p_obj.content
            self.source_ref = p_obj.source_ref
            self.page_number = p_obj.page_number
            self.clause_ref = p_obj.clause_ref
            self.language = p_obj.language
            self.scope = p_obj.scope
            self.audience = ",".join(p_obj.audience)
            self.status = p_obj.status.value
            self.has_essential_attachments = p_obj.has_essential_attachments
            self.is_tombstoned = False

    class _FakeVersion:
        id = p_obj.document_version_id
        effective_from = p_obj.effective_from
        effective_to = None
        supersedes_version_id = None
        status = PolicyLifecycleStatus.EFFECTIVE.value

    class _FakeResult:
        def all(self) -> list[tuple[object, object]]:
            return [(_FakeRow(), _FakeVersion())]

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeResult:
            nonlocal db_calls
            _ = stmt
            db_calls += 1
            return _FakeResult()

    svc = RetrievalService()
    user = _user()
    spec = HybridQuerySpec(query="chiết khấu 10%", top_k=2)

    first = await svc.search_hybrid(user, spec, db=_FakeDB())
    second = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert [p.passage_id for p in first] == ["PSG-SHARED"]
    assert [p.passage_id for p in second] == ["PSG-SHARED"]
    assert db_calls == 1
    assert shared._entries == {}

    # On Redis outage in production, service fails closed to live DB query
    fake_redis.fail_on_ops = True
    third = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert [p.passage_id for p in third] == ["PSG-SHARED"]
    assert db_calls == 2


def test_retrieval_logs_warning_when_passage_exceeds_max_chars(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("src.modules.knowledge.retrieval.service.settings.PASSAGE_MAX_CHARS", 20)
    svc = RetrievalService()
    oversized = _passage("PSG-LONG", content="X" * 35)
    with caplog.at_level(logging.WARNING):
        filtered = svc.prefilter_passages(_user(), [oversized])
    assert filtered == []
    assert any("passage_exceeds_max_chars_excluded" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# 2. OPS-05 AdminService.set_emergency_disable fail-closed in staging/prod
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_set_emergency_disable_prod_fails_closed_after_local_flip_and_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[AuditLog.__table__])
    admin_user = _user("u-admin", role=UserRole.ADMINISTRATOR, audiences=("*",))
    admin_svc = AdminService()

    monkeypatch.setattr("src.modules.policy.admin.service.settings.APP_ENV", "production")
    with Session(engine) as session:
        db = _AsyncSessionAdapter(session)
        with patch(
            "src.modules.policy.admin.service.redis.from_url",
            side_effect=redis.ConnectionError("Redis unavailable"),
        ):
            with pytest.raises(
                AuthorityUnavailable,
                match="OPS 05 fail-closed: unable to persist emergency disable to Redis.",
            ):
                await admin_svc.set_emergency_disable(
                    admin_user,
                    True,
                    "Prod Redis outage incident",
                    db=db,  # type: ignore[arg-type]
                )

        assert admin_svc._emergency_disabled is True
        audit_rows = session.execute(select(AuditLog)).scalars().all()
        assert len(audit_rows) == 1
        assert audit_rows[0].action == "ops05.emergency_disable"
        assert audit_rows[0].outcome == "enabled"
        assert audit_rows[0].metadata_json["redis_persisted"] is False

    # In test env, preserve redis_persisted=False return without raising
    monkeypatch.setattr("src.modules.policy.admin.service.settings.APP_ENV", "test")
    dev_svc = AdminService()
    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=redis.ConnectionError("Redis unavailable in test"),
    ):
        res = await dev_svc.set_emergency_disable(admin_user, True, "Test drill")
    assert res["disabled"] is True
    assert res["redis_persisted"] is False


# ---------------------------------------------------------------------------
# 3. Mid-generation emergency disable caught at Layer 5
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mid_generation_emergency_disable_flip_forces_hold_at_layer5() -> None:
    passage = _passage("PSG-MID", doc_ver="DV-MID")
    emergency_state = {"disabled": False}

    async def _check_disabled() -> bool:
        return emergency_state["disabled"]

    class _StubRetrieval:
        def compute_rrf_score(self, v, f, t=None, *, k=60) -> float:
            _ = v, f, t, k
            return 0.0

        async def search_hybrid(self, user, spec) -> list[PassageSummary]:
            _ = user, spec
            return [passage]

        async def fetch_authoritative_passages(self, user, pids, db=None):
            _ = user, db
            return {passage.passage_id: passage} if passage.passage_id in pids else {}

    class _FlippingLLM:
        async def generate(self, req: LLMGenerationRequest) -> LLMGenerationResult:
            _ = req
            # Emergency disable is toggled while LLM generation is in-flight
            emergency_state["disabled"] = True
            return LLMGenerationResult(
                guidance_text="Chiết khấu tối đa 10% do Trưởng phòng duyệt.",
                verbatim_quotes=(passage.content,),
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=1,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url=f"/api/v1/knowledge/passages/{passage.passage_id}",
                    ),
                ),
                input_tokens=321,
                output_tokens=123,
                llm_calls_used=1,
            )

    class _StubAudit:
        async def check_monthly_quota(self, db=None, month_key=None) -> QuotaStatus:
            _ = db, month_key
            return QuotaStatus(
                month_key="2026-12",
                packages_used=1,
                package_quota=1000,
                llm_calls_used=1,
                llm_call_quota=2000,
                allowed=True,
            )

        async def record_usage_meter(self, db=None, **kwargs: object) -> None:
            _ = db, kwargs

        async def record_audit_event(self, db=None, **kwargs: object) -> None:
            _ = db, kwargs

    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval(),
        llm_generator=_FlippingLLM(),
        audit_meter=_StubAudit(),
    )
    cand = ApplicabilityCandidate(
        version_id="DV-MID",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime.now(UTC) - timedelta(days=5),
        scope="company:SN",
    )

    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Chiết khấu tối đa là bao nhiêu?", scope="company:SN"),
        candidates=[cand],
        critical_fields=[],
        emergency_disabled=False,
        emergency_disable_checker=_check_disabled,
    )
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.citations == []
    assert pkg.verbatim_quotes == []
    assert "OPS 05" in (pkg.hold_reason or "")
    assert timings.input_tokens == 321
    assert timings.output_tokens == 123
    assert "total_ms" in timings.as_dict()


# ---------------------------------------------------------------------------
# 4. Atomic quota overflow downgrades ANSWERED & ANSWERED_WITH_CONDITIONS once
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "initial_status",
    [AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS],
)
async def test_atomic_quota_overflow_persists_once_as_hold(
    initial_status: AnswerStatus,
) -> None:
    call_order: list[str] = []
    persisted_statuses: list[AnswerStatus] = []

    class _OverflowAudit:
        async def check_monthly_quota(self, db=None, month_key=None) -> QuotaStatus:
            _ = db, month_key
            return QuotaStatus(
                month_key="2026-12",
                packages_used=999,
                package_quota=1000,
                llm_calls_used=1999,
                llm_call_quota=2000,
                allowed=True,
            )

        async def reserve_and_record_usage_atomic(self, db, **kwargs: object) -> QuotaStatus:
            _ = db, kwargs
            call_order.append("reserve")
            return QuotaStatus(
                month_key="2026-12",
                packages_used=1000,
                package_quota=1000,
                llm_calls_used=2000,
                llm_call_quota=2000,
                allowed=False,
                reason="OPS 08 monthly quota reached concurrently.",
            )

        async def record_usage_meter(self, db=None, **kwargs: object) -> None:
            _ = db, kwargs

        async def record_audit_event(self, db=None, **kwargs: object) -> None:
            _ = db, kwargs
            call_order.append("audit")

    orch = AnswerOrchestratorService(audit_meter=_OverflowAudit())

    async def _spy_persist(db: Any, user: AuthenticatedUser, pkg: AnswerPackage) -> None:
        _ = db, user
        call_order.append("persist")
        persisted_statuses.append(pkg.status)

    orch._persist_answer_package = _spy_persist  # type: ignore[method-assign]

    pkg = orch._build_answer_package(
        answer_id="ANS-QUOTA-1",
        task_id="TASK-QUOTA-1",
        status=initial_status,
        request=AnswerQueryRequest(question="Chiết khấu tối đa?"),
        governing_date=datetime.now(UTC).date(),
        is_historical=False,
        is_future_preview=False,
        guidance_text="Chiết khấu tối đa 10%.",
        verbatim_quotes=["Chiết khấu tối đa 10%."],
        citations=[
            AnswerCitation(
                document_id="DOC-1",
                document_version_id="DV-1",
                passage_id="PSG-1",
                title="Chính sách",
                page_number=1,
                clause_ref="Điều 1",
                quoted_text="Chiết khấu tối đa 10%.",
                evidence_url="/api/v1/knowledge/passages/PSG-1",
            )
        ],
        referral_target=None,
        llm_calls_used=1,
    )

    out = await orch._record_and_return(
        object(),  # type: ignore[arg-type]
        _user(),
        pkg,
        input_tokens=100,
        output_tokens=50,
    )
    assert out.status == AnswerStatus.HOLD
    assert out.citations == []
    assert out.verbatim_quotes == []
    assert out.referral_target == "policy_owner"
    assert persisted_statuses == [AnswerStatus.HOLD]
    assert call_order == ["reserve", "persist", "audit"]


# ---------------------------------------------------------------------------
# 5. Router HTTP telemetry headers without altering AnswerPackage JSON schema
# ---------------------------------------------------------------------------


def test_answer_router_emits_telemetry_headers_preserving_json_schema() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            AuditLog.__table__,
            UsageCostMeter.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ImportBatch.__table__,
        ],
    )
    token = create_access_token(_user("u-router-hdr"))

    async def _override_db():
        with Session(engine) as session:
            yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_db
    try:
        with patch(
            "src.modules.answer.router.admin_service.is_emergency_disabled",
            new=AsyncMock(return_value=False),
        ):
            client = TestClient(app)
            for path in ("/api/v1/answer", "/api/v1/answer/follow-up", "/api/v1/answer/regenerate"):
                resp = client.post(
                    path,
                    headers={"Authorization": f"Bearer {token}"},
                    json={"question": "Tư vấn kiện tụng tranh chấp hợp đồng?"},
                )
                assert resp.status_code == 200
                assert resp.headers["X-CKPA-Input-Tokens"] == "0"
                assert resp.headers["X-CKPA-Output-Tokens"] == "0"
                assert resp.headers["X-CKPA-Silent-Truncation"] == "false"
                timings_payload = json.loads(resp.headers["X-CKPA-Stage-Timings-Ms"])
                assert "total_ms" in timings_payload
                assert "layer1_guard_quota_ms" in timings_payload
                # AnswerPackage JSON schema remains strictly unchanged
                body = resp.json()
                validated = AnswerPackage.model_validate(body)
                assert set(body.keys()) == set(AnswerPackage.model_fields.keys())
                assert validated.status == AnswerStatus.REFUSED_OUT_OF_SCOPE

            # Verify non-zero token headers and emergency_disable_checker wiring
            stub_pkg = AnswerPackage(
                answer_id="ANS-HDR-1",
                task_id="TASK-HDR-1",
                status=AnswerStatus.HOLD,
                original_question="Chiết khấu?",
                governing_date=datetime.now(UTC).date(),
                scope="all",
                guidance_text="HOLD",
                hold_reason="Test",
                internal_use_warning="Hướng dẫn nội bộ.",
            )
            from src.modules.answer.service import PipelineStageTimings

            stub_timings = PipelineStageTimings(
                layer4_llm_ms=12.5,
                total_ms=25.0,
                input_tokens=450,
                output_tokens=180,
            )
            mock_exec = AsyncMock(return_value=(stub_pkg, stub_timings))
            with patch(
                "src.modules.answer.router.service.execute_pipeline_with_timings",
                new=mock_exec,
            ):
                resp2 = client.post(
                    "/api/v1/answer",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"question": "Chiết khấu?"},
                )
                assert resp2.status_code == 200
                assert resp2.headers["X-CKPA-Input-Tokens"] == "450"
                assert resp2.headers["X-CKPA-Output-Tokens"] == "180"
                assert resp2.headers["X-CKPA-Silent-Truncation"] == "false"
                stage_ms = json.loads(resp2.headers["X-CKPA-Stage-Timings-Ms"])
                assert stage_ms["layer4_llm_ms"] == 12.5
                assert stage_ms["total_ms"] == 25.0
                # Confirm router forwards emergency_disable_checker to orchestrator
                _, kwargs = mock_exec.call_args
                assert kwargs["emergency_disable_checker"] is not None
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


# ---------------------------------------------------------------------------
# 6. Edge-case fixes: _normalize_numeric_text & scope_matches_filter
# ---------------------------------------------------------------------------


def test_normalize_numeric_text_preserves_small_decimals_and_normalizes_thousands() -> None:
    assert _normalize_numeric_text("0.125") == "0.125"
    assert _normalize_numeric_text("0,005") == "0.005"
    assert _normalize_numeric_text("0,005%") == "0.005%"
    assert _normalize_numeric_text("Lãi suất 0.125% và phí 0,005%") == (
        "lãi suất 0.125% và phí 0.005%"
    )
    assert _normalize_numeric_text("10.000.000") == "10000000"
    assert _normalize_numeric_text("1,500,000") == "1500000"
    assert _normalize_numeric_text("10_000") == "10000"
    assert _normalize_numeric_text("10.500,25") == "10500.25"
    assert _normalize_numeric_text("1,5 tỷ") == "1500000000"
    # Mixed separators must NEVER merge across separator types (prevents 1000x corruption)
    assert _normalize_numeric_text("1,234.567") == "1234.567"
    assert _normalize_numeric_text("1,234.567") != "1234567"
    assert _normalize_numeric_text("1.234,567") == "1234,567"
    assert _normalize_numeric_text("1.234,567") != "1234567"

    # Leading-zero VN comma decimal matches dot-formatted critical field value
    cf = CriticalFieldItem(
        field_id="CF-DEC",
        policy_id="POL-DEC",
        policy_version_id="PV-DEC",
        document_version_id="DV-DEC",
        field_name="Phí giao dịch",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="0.005",
        unit="%",
        approval_role="QLBH",
        source_clause="Điều 1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    assert ValidationService().verify_critical_fields_integrity(
        "Mức phí giao dịch tối đa là 0,005% theo Điều 1.",
        [cf],
    ) == ()


def test_scope_matches_filter_handles_unstructured_non_wildcard_candidate() -> None:
    assert scope_matches_filter("hcm", "region=hn") is False
    assert scope_matches_filter("hn", "region=hn") is True
    assert scope_matches_filter("all", "region=hn") is True
    assert scope_matches_filter("company:all;branch:all", "region=hn") is True
