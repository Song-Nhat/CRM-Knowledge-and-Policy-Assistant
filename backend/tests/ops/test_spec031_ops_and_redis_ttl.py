"""Spec 031 (T016/T026): Ops quarantined counts, Redis 40d TTL, Celery, probe & ablation."""

from __future__ import annotations

import asyncio
import http.client
import importlib.util
import inspect
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.ai_gateway import local_onnx
from src.config import settings
from src.db import Base
from src.modules.audit.models import AuditLog
from src.modules.knowledge.ingestion.router import _CeleryIndexingDispatcher
from src.modules.knowledge.models import Document, DocumentVersion, Passage, PassageEmbedding
from src.modules.knowledge.retrieval import service as retrieval_service_mod
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.admin import service as admin_service_mod
from src.modules.policy.admin.service import AdminService
from src.shared.auth import AuthenticatedUser
from src.shared.enums import PolicyLifecycleStatus, UserRole

REPO_ROOT = Path(__file__).resolve().parents[3]
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
EXPECTED_TTL_SECONDS = 40 * 86400  # 3_456_000 seconds


class _AsyncSessionAdapter:
    """Minimal async DB adapter backed by an in-memory SQLite Session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, statement: Any) -> Any:
        return self._session.execute(statement)

    def add(self, entity: Any) -> None:
        self._session.add(entity)

    async def commit(self) -> None:
        self._session.commit()


def _admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="spec031-ops-admin",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "administrator"}),
    )


def _create_ops_sqlite_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, Document.__table__),
            cast(Table, DocumentVersion.__table__),
            cast(Table, Passage.__table__),
            cast(Table, PassageEmbedding.__table__),
            cast(Table, AuditLog.__table__),
        ],
    )
    return Session(engine)


def _seed_doc_and_versions(session: Session) -> None:
    now = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
    session.add(
        Document(
            id="DOC-OPS",
            title="Chinh sach Ops",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="P2",
            source_ref="POL-001",
        )
    )
    for dv_id, status in (
        ("DOC-OPS:V-EFF", PolicyLifecycleStatus.EFFECTIVE.value),
        ("DOC-OPS:V-QUAR", PolicyLifecycleStatus.QUARANTINED.value),
        ("DOC-OPS:V-WD", PolicyLifecycleStatus.WITHDRAWN.value),
    ):
        session.add(
            DocumentVersion(
                id=dv_id,
                document_id="DOC-OPS",
                recorded_at=now,
                effective_from=now,
                status=status,
            )
        )


def _make_passage(
    *,
    passage_id: str,
    dv_id: str,
    status: PolicyLifecycleStatus,
    is_tombstoned: bool = False,
) -> Passage:
    return Passage(
        id=passage_id,
        document_id="DOC-OPS",
        document_version_id=dv_id,
        title=f"Title {passage_id}",
        content="Noi dung chinh sach kiem thu.",
        source_ref="POL-001",
        page_number=1,
        clause_ref="Dieu 1.1",
        language="vi",
        scope="company:SN",
        audience="reader",
        status=status.value,
        has_essential_attachments=(status != PolicyLifecycleStatus.QUARANTINED),
        is_tombstoned=is_tombstoned,
    )


# ---------------------------------------------------------------------------
# FR-005 / SC-004: Quarantined passages excluded from active & reindex counts
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ops_summary_and_reindex_exclude_quarantined_withdrawn_and_tombstoned_passages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quarantined unindexed passages must not inflate active or unindexed reindex totals."""
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-emb-key")

    with _create_ops_sqlite_session() as session:
        _seed_doc_and_versions(session)
        session.add_all(
            [
                _make_passage(
                    passage_id="PAS-EFF-INDEXED",
                    dv_id="DOC-OPS:V-EFF",
                    status=PolicyLifecycleStatus.EFFECTIVE,
                ),
                _make_passage(
                    passage_id="PAS-QUAR-UNINDEXED",
                    dv_id="DOC-OPS:V-QUAR",
                    status=PolicyLifecycleStatus.QUARANTINED,
                ),
                _make_passage(
                    passage_id="PAS-WD-UNINDEXED",
                    dv_id="DOC-OPS:V-WD",
                    status=PolicyLifecycleStatus.WITHDRAWN,
                ),
                _make_passage(
                    passage_id="PAS-TOMB-UNINDEXED",
                    dv_id="DOC-OPS:V-EFF",
                    status=PolicyLifecycleStatus.EFFECTIVE,
                    is_tombstoned=True,
                ),
            ]
        )
        session.add(
            PassageEmbedding(
                passage_id="PAS-EFF-INDEXED",
                embedding_model="test-model",
                content_sha256="a" * 64,
                embedding=[0.0] * settings.EMBEDDING_DIM,
            )
        )
        session.commit()

        db = _AsyncSessionAdapter(session)
        svc = AdminService()

        summary = await svc.get_ops_summary_async(db)  # type: ignore[arg-type]
        assert summary.active_passages_count == 1
        assert summary.indexed_passages_count == 1

        dispatched_calls: list[list[str]] = []

        def _spy_dispatch(dv_ids: list[str]) -> int:
            dispatched_calls.append(list(dv_ids))
            return len(dv_ids)

        res_no_force = await svc.reindex_embeddings_async(
            db,  # type: ignore[arg-type]
            _admin_user(),
            force=False,
            dispatcher=_spy_dispatch,
        )
        assert res_no_force.unindexed_passages_before == 0
        assert res_no_force.dispatched_versions == 0
        assert dispatched_calls == []

        # With force=True, only the effective version is dispatched (never quarantined/withdrawn).
        res_force = await svc.reindex_embeddings_async(
            db,  # type: ignore[arg-type]
            _admin_user(),
            force=True,
            dispatcher=_spy_dispatch,
        )
        assert res_force.unindexed_passages_before == 0
        assert res_force.dispatched_versions == 1
        assert dispatched_calls == [["DOC-OPS:V-EFF"]]


# ---------------------------------------------------------------------------
# FR-013 / SC-006: Redis 40-day TTL (3_456_000s) + minimal 2-arg fake safety
# ---------------------------------------------------------------------------


class _TtlAwareRedisFake:
    """Fake Redis recording ex= kwargs on set() and expire() calls."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.set_ex: dict[str, int | None] = {}
        self.expired: dict[str, int] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, int]] = {}
        self.closed = False

    def ping(self) -> bool:
        return True

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = value
        self.set_ex[key] = ex
        return True

    def expire(self, key: str, seconds: int) -> bool:
        self.expired[key] = seconds
        return True

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        deleted = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                deleted += 1
            if k in self.sets:
                del self.sets[k]
                deleted += 1
        return deleted

    def incr(self, key: str, amount: int = 1) -> int:
        val = int(self.kv.get(key, "0")) + amount
        self.kv[key] = str(val)
        return val

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hget(self, key: str, field: str) -> str | None:
        bucket = self.hashes.get(key)
        if not bucket or field not in bucket:
            return None
        return str(bucket[field])

    def close(self) -> None:
        self.closed = True


class _MinimalTwoArgRedisFake:
    """Minimal Redis fake with 2-arg set(key, value) and NO expire() method."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, int]] = {}
        self.closed = False

    def ping(self) -> bool:
        return True

    def set(self, key: str, value: str) -> bool:
        self.kv[key] = value
        return True

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        deleted = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                deleted += 1
            if k in self.sets:
                del self.sets[k]
                deleted += 1
        return deleted

    def incr(self, key: str, amount: int = 1) -> int:
        val = int(self.kv.get(key, "0")) + amount
        self.kv[key] = str(val)
        return val

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hget(self, key: str, field: str) -> str | None:
        bucket = self.hashes.get(key)
        if not bucket or field not in bucket:
            return None
        return str(bucket[field])

    def close(self) -> None:
        self.closed = True


class _TwoArgWithExpireRedisFake(_MinimalTwoArgRedisFake):
    """2-arg set() fake that exposes expire() to exercise TypeError fallback TTL assignment."""

    def __init__(self) -> None:
        super().__init__()
        self.expired: dict[str, int] = {}

    def expire(self, key: str, seconds: int) -> bool:
        self.expired[key] = seconds
        return True


@pytest.mark.asyncio
async def test_redis_40_day_ttl_enforced_across_admin_and_retrieval_cache() -> None:
    """TTL-aware Redis receives 3_456_000s TTL on tombstones and daily uptime hashes."""
    # 1. AdminService._direct_redis_purge_fallback
    ttl_redis_purge = _TtlAwareRedisFake()
    with patch("src.modules.policy.admin.service.redis.from_url", return_value=ttl_redis_purge):
        purge_res = AdminService._direct_redis_purge_fallback("PV-TTL-1", "DV-TTL-1")
    assert purge_res["source"] == "direct_redis_fallback"
    assert ttl_redis_purge.set_ex["ckpa:withdrawn:pv:PV-TTL-1"] == EXPECTED_TTL_SECONDS
    assert ttl_redis_purge.set_ex["ckpa:withdrawn:dv:DV-TTL-1"] == EXPECTED_TTL_SECONDS
    assert ttl_redis_purge.closed is True

    # 2. AdminService.run_ops06_uptime_probe
    ttl_redis_uptime = _TtlAwareRedisFake()
    probe_ts = datetime(2026, 12, 28, 10, 0, tzinfo=VN_TZ)
    with _create_ops_sqlite_session() as session:
        db = _AsyncSessionAdapter(session)
        with patch(
            "src.modules.policy.admin.service.redis.from_url",
            return_value=ttl_redis_uptime,
        ):
            probe_res = await AdminService().run_ops06_uptime_probe(
                db,  # type: ignore[arg-type]
                now_vn=probe_ts,
            )
    assert probe_res.healthy is True
    assert ttl_redis_uptime.expired["ckpa:ops06:uptime:2026-12-28"] == EXPECTED_TTL_SECONDS
    assert ttl_redis_uptime.closed is True

    # 3. PermissionScopedRetrievalCache.purge_policy_caches (invokes _purge_redis_sync)
    ttl_redis_cache = _TtlAwareRedisFake()
    cache = PermissionScopedRetrievalCache(redis_client=ttl_redis_cache)
    await cache.purge_policy_caches("PV-TTL-2", "DV-TTL-2")
    assert ttl_redis_cache.set_ex["ckpa:withdrawn:dv:DV-TTL-2"] == EXPECTED_TTL_SECONDS
    assert ttl_redis_cache.set_ex["ckpa:withdrawn:pv:PV-TTL-2"] == EXPECTED_TTL_SECONDS

    # 4. 2-arg set() + expire() fallback sets expire(key, 3_456_000)
    fallback_expire = _TwoArgWithExpireRedisFake()
    with patch("src.modules.policy.admin.service.redis.from_url", return_value=fallback_expire):
        AdminService._direct_redis_purge_fallback("PV-FALLBACK", "DV-FALLBACK")
    assert fallback_expire.expired["ckpa:withdrawn:pv:PV-FALLBACK"] == EXPECTED_TTL_SECONDS
    assert fallback_expire.expired["ckpa:withdrawn:dv:DV-FALLBACK"] == EXPECTED_TTL_SECONDS

    fallback_cache = _TwoArgWithExpireRedisFake()
    cache_fb = PermissionScopedRetrievalCache(redis_client=fallback_cache)
    await cache_fb.purge_policy_caches("PV-FB-C", "DV-FB-C")
    assert fallback_cache.expired["ckpa:withdrawn:dv:DV-FB-C"] == EXPECTED_TTL_SECONDS
    assert fallback_cache.expired["ckpa:withdrawn:pv:PV-FB-C"] == EXPECTED_TTL_SECONDS


@pytest.mark.asyncio
async def test_minimal_two_arg_redis_fake_causes_zero_type_errors() -> None:
    """Minimal 2-arg Redis test fakes (no ex= kwarg, no expire()) must not raise TypeError."""
    minimal_purge = _MinimalTwoArgRedisFake()
    with patch("src.modules.policy.admin.service.redis.from_url", return_value=minimal_purge):
        res = AdminService._direct_redis_purge_fallback("PV-MIN", "DV-MIN")
    assert res["source"] == "direct_redis_fallback"
    assert "ckpa:withdrawn:pv:PV-MIN" in minimal_purge.kv
    assert "ckpa:withdrawn:dv:DV-MIN" in minimal_purge.kv

    minimal_uptime = _MinimalTwoArgRedisFake()
    probe_ts = datetime(2026, 12, 28, 10, 0, tzinfo=VN_TZ)
    with _create_ops_sqlite_session() as session:
        db = _AsyncSessionAdapter(session)
        with patch("src.modules.policy.admin.service.redis.from_url", return_value=minimal_uptime):
            probe = await AdminService().run_ops06_uptime_probe(
                db,  # type: ignore[arg-type]
                now_vn=probe_ts,
            )
    assert probe.healthy is True
    assert minimal_uptime.hashes["ckpa:ops06:uptime:2026-12-28"]["total"] == 1

    minimal_cache = _MinimalTwoArgRedisFake()
    cache = PermissionScopedRetrievalCache(redis_client=minimal_cache)
    await cache.purge_policy_caches("PV-MIN-C", "DV-MIN-C")
    assert "ckpa:withdrawn:dv:DV-MIN-C" in minimal_cache.kv
    assert "ckpa:withdrawn:pv:PV-MIN-C" in minimal_cache.kv


# ---------------------------------------------------------------------------
# FR-014 / SC-006: Celery client close() in finally & fail-fast broker timeouts
# ---------------------------------------------------------------------------


class _FakeCeleryClient:
    def __init__(
        self,
        name: str,
        *,
        broker: str = "",
        backend: str = "",
        fail_send: bool = False,
        reply_payload: dict[str, object] | None = None,
    ) -> None:
        self.name = name
        self.broker = broker
        self.backend = backend
        self.conf = SimpleNamespace(
            broker_connection_retry=True,
            broker_connection_max_retries=100,
            broker_transport_options={},
        )
        self.fail_send = fail_send
        self.reply_payload = reply_payload
        self.sent_calls: list[tuple[str, Any, bool]] = []
        self.closed = False

    def send_task(
        self,
        task_name: str,
        *,
        args: Any = None,
        retry: bool = True,
    ) -> Any:
        self.sent_calls.append((task_name, args, retry))
        if self.fail_send:
            raise OSError("broker unreachable")
        payload = self.reply_payload

        class _AsyncRes:
            def get(self, timeout: float = 3.0) -> Any:
                _ = timeout
                return payload

        return _AsyncRes()

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("fail_send", [False, True])
@pytest.mark.asyncio
async def test_admin_trigger_cache_purge_closes_celery_client_and_sets_fail_fast_timeouts(
    monkeypatch: pytest.MonkeyPatch,
    fail_send: bool,
) -> None:
    """AdminService._trigger_cache_purge sets fail-fast timeouts and always closes Celery client."""
    created: list[_FakeCeleryClient] = []

    def _factory(name: str, broker: str = "", backend: str = "") -> _FakeCeleryClient:
        cli = _FakeCeleryClient(
            name,
            broker=broker,
            backend=backend,
            fail_send=fail_send,
            reply_payload={"purged_keys": 3, "elapsed_seconds": 0.12, "completed_at_vn": "now"},
        )
        created.append(cli)
        return cli

    monkeypatch.setattr(admin_service_mod, "Celery", _factory)
    fallback_redis = _TtlAwareRedisFake()
    monkeypatch.setattr(
        admin_service_mod.redis,
        "from_url",
        lambda *_a, **_kw: fallback_redis,
    )

    result = await AdminService()._trigger_cache_purge("PV-C1", "DV-C1", cache_purger=None)

    assert len(created) == 1
    cli = created[0]
    assert cli.closed is True, "Celery client must be closed in finally: on both success and error"
    assert cli.conf.broker_connection_retry is False
    assert cli.conf.broker_transport_options["socket_connect_timeout"] == 0.5
    assert cli.conf.broker_transport_options["socket_timeout"] == 0.5
    assert cli.conf.broker_transport_options["max_retries"] == 0
    assert cli.sent_calls == [
        ("src.tasks.index_task.withdraw_and_purge_cache", ("PV-C1", "DV-C1"), False)
    ]
    expected_source = "direct_redis_fallback" if fail_send else "celery_worker"
    assert result["source"] == expected_source


@pytest.mark.parametrize("fail_send", [False, True])
@pytest.mark.asyncio
async def test_admin_reindex_closes_celery_client_and_sets_fail_fast_timeouts(
    monkeypatch: pytest.MonkeyPatch,
    fail_send: bool,
) -> None:
    """AdminService.reindex_embeddings_async sets fail-fast timeouts and closes Celery."""
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-emb-key")
    created: list[_FakeCeleryClient] = []

    def _factory(name: str, broker: str = "", backend: str = "") -> _FakeCeleryClient:
        cli = _FakeCeleryClient(name, broker=broker, backend=backend, fail_send=fail_send)
        created.append(cli)
        return cli

    monkeypatch.setattr(admin_service_mod, "Celery", _factory)

    with _create_ops_sqlite_session() as session:
        _seed_doc_and_versions(session)
        session.add(
            _make_passage(
                passage_id="PAS-UNINDEXED",
                dv_id="DOC-OPS:V-EFF",
                status=PolicyLifecycleStatus.EFFECTIVE,
            )
        )
        session.commit()
        db = _AsyncSessionAdapter(session)

        res = await AdminService().reindex_embeddings_async(
            db,  # type: ignore[arg-type]
            _admin_user(),
            force=False,
            dispatcher=None,
        )

    assert len(created) == 1
    cli = created[0]
    assert cli.closed is True
    assert cli.conf.broker_connection_retry is False
    assert cli.conf.broker_transport_options == {
        "socket_connect_timeout": 1.0,
        "socket_timeout": 1.0,
        "max_retries": 0,
    }
    assert cli.sent_calls == [("src.tasks.index_task.index_passages", ["DOC-OPS:V-EFF"], False)]
    assert res.unindexed_passages_before == 1
    assert res.dispatched_versions == (0 if fail_send else 1)


def test_ingestion_celery_dispatcher_configures_fail_fast_timeouts_and_retry_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_CeleryIndexingDispatcher must disable broker retries and set 1.0s socket timeouts."""
    from src.modules.knowledge.ingestion import router as ingestion_router_mod

    created: list[_FakeCeleryClient] = []

    def _factory(name: str, broker: str = "", backend: str = "") -> _FakeCeleryClient:
        cli = _FakeCeleryClient(name, broker=broker, backend=backend)
        created.append(cli)
        return cli

    monkeypatch.setattr(ingestion_router_mod, "Celery", _factory)

    dispatcher = _CeleryIndexingDispatcher()
    count = dispatcher.enqueue_document_versions(["DV-1", "DV-1", "DV-2"])

    assert count == 2
    assert len(created) == 1
    cli = created[0]
    assert cli.conf.broker_connection_retry is False
    assert cli.conf.broker_transport_options == {
        "socket_connect_timeout": 1.0,
        "socket_timeout": 1.0,
        "max_retries": 0,
    }
    assert cli.sent_calls == [
        ("src.tasks.index_task.index_passages", ["DV-1"], False),
        ("src.tasks.index_task.index_passages", ["DV-2"], False),
    ]


# ---------------------------------------------------------------------------
# FR-012: infra/scripts/ops06_uptime_probe.py resilient error handling
# ---------------------------------------------------------------------------


def _load_ops06_probe_module() -> Any:
    script_path = REPO_ROOT / "infra" / "scripts" / "ops06_uptime_probe.py"
    spec = importlib.util.spec_from_file_location("spec031_ops06_uptime_probe", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeHttpResponse:
    def __init__(self, status: int = 200, body: bytes = b"{}") -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


@pytest.mark.parametrize(
    "health_exc",
    [
        http.client.RemoteDisconnected("Remote end closed connection"),
        ConnectionResetError("Connection reset by peer"),
        ValueError("Invalid URL"),
    ],
    ids=["remote-disconnected", "connection-reset", "value-error"],
)
def test_ops06_probe_script_handles_health_errors_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    health_exc: Exception,
) -> None:
    """/health protocol, socket, and URL errors emit structured unhealthy JSON and exit 1."""
    probe_mod = _load_ops06_probe_module()
    monkeypatch.setenv("CKPA_BASE_URL", "   ")
    monkeypatch.delenv("CKPA_ADMIN_TOKEN", raising=False)

    def _raise_health(_url: Any, timeout: float = 5) -> Any:
        _ = timeout
        raise health_exc

    monkeypatch.setattr(probe_mod.urllib.request, "urlopen", _raise_health)
    rc = probe_mod.main()

    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["healthy"] is False
    assert payload["error"]
    assert payload["checked_at_vn"]


@pytest.mark.parametrize(
    "probe_outcome",
    [
        http.client.RemoteDisconnected("Closed mid-response"),
        ConnectionResetError("Socket reset on probe"),
        b"\xff\xfe\xfd",
        b"{malformed-json",
        b"[1, 2, 3]",
        b'"plain-string"',
    ],
    ids=[
        "remote-disconnected",
        "connection-reset",
        "invalid-utf8",
        "malformed-json",
        "non-dict-list",
        "non-dict-string",
    ],
)
def test_ops06_probe_script_handles_admin_probe_failures_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    probe_outcome: Exception | bytes,
) -> None:
    """Admin probe HTTP/OS/UTF-8/JSON/non-dict errors emit structured unhealthy JSON and exit 1."""
    probe_mod = _load_ops06_probe_module()
    monkeypatch.setenv("CKPA_BASE_URL", "http://localhost:8000/")
    monkeypatch.setenv("CKPA_ADMIN_TOKEN", "fake-admin-jwt")

    call_idx = 0

    def _fake_urlopen(req_or_url: Any, timeout: float = 5) -> _FakeHttpResponse:
        nonlocal call_idx
        _ = req_or_url, timeout
        call_idx += 1
        if call_idx == 1:
            return _FakeHttpResponse(status=200, body=b'{"status":"ok"}')
        if isinstance(probe_outcome, Exception):
            raise probe_outcome
        return _FakeHttpResponse(status=200, body=probe_outcome)

    monkeypatch.setattr(probe_mod.urllib.request, "urlopen", _fake_urlopen)
    rc = probe_mod.main()

    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["healthy"] is False
    assert payload["error"]
    assert payload["checked_at_vn"]


def test_ops06_probe_redacts_admin_token_and_rejects_non_http_schemes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed admin Bearer token never leaks into JSON stdout; non-HTTP(S) schemes fail early."""
    probe_mod = _load_ops06_probe_module()

    # 1. Non-HTTP(S) schemes must fail closed before urlopen is ever called.
    for bad_url in ("file:///etc/passwd", "ftp://example.com/health"):
        called = False

        def _forbid_urlopen(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal called
            called = True
            raise AssertionError("urlopen must not be called for non-HTTP(S) schemes")

        monkeypatch.setenv("CKPA_BASE_URL", bad_url)
        monkeypatch.delenv("CKPA_ADMIN_TOKEN", raising=False)
        monkeypatch.setattr(probe_mod.urllib.request, "urlopen", _forbid_urlopen)

        rc = probe_mod.main()
        out = capsys.readouterr().out
        assert rc == 1
        assert called is False
        payload = json.loads(out)
        assert payload["healthy"] is False
        assert payload["error"] == "InvalidBaseUrlScheme"

    # 2. Malformed Bearer header ValueError containing secret token must emit only type name.
    secret_token = "secret-admin-jwt-xyz"
    monkeypatch.setenv("CKPA_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("CKPA_ADMIN_TOKEN", f"{secret_token}\ninjected")
    call_idx = 0

    def _urlopen_header_error(_req_or_url: Any, timeout: float = 5) -> _FakeHttpResponse:
        nonlocal call_idx
        _ = timeout
        call_idx += 1
        if call_idx == 1:
            return _FakeHttpResponse(status=200, body=b'{"status":"ok"}')
        raise ValueError(f"Invalid header value b'Bearer {secret_token}\\ninjected'")

    monkeypatch.setattr(probe_mod.urllib.request, "urlopen", _urlopen_header_error)
    rc = probe_mod.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert secret_token not in out
    payload = json.loads(out)
    assert payload["healthy"] is False
    assert payload["error"] == "ValueError"


@pytest.mark.asyncio
async def test_celery_dispatch_warning_logs_never_leak_broker_credentials(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Broker dispatch failures log only error_type, never raw authenticated broker URIs."""
    from src.modules.knowledge.ingestion import router as ingestion_router_mod

    secret = "supersecretbrokerpass"

    class _SecretErrorCelery(_FakeCeleryClient):
        def send_task(self, task_name: str, *, args: Any = None, retry: bool = True) -> Any:
            _ = task_name, args, retry
            raise OSError(f"Connection refused for redis://:{secret}@redis:6379/0")

    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-emb-key")
    monkeypatch.setattr(
        admin_service_mod,
        "Celery",
        lambda name, broker="", backend="": _SecretErrorCelery(
            name, broker=broker, backend=backend
        ),
    )
    monkeypatch.setattr(
        ingestion_router_mod,
        "Celery",
        lambda name, broker="", backend="": _SecretErrorCelery(
            name, broker=broker, backend=backend
        ),
    )

    caplog.set_level(logging.WARNING)
    with _create_ops_sqlite_session() as session:
        _seed_doc_and_versions(session)
        session.add(
            _make_passage(
                passage_id="PAS-LOG-1",
                dv_id="DOC-OPS:V-EFF",
                status=PolicyLifecycleStatus.EFFECTIVE,
            )
        )
        session.commit()
        db = _AsyncSessionAdapter(session)
        await AdminService().reindex_embeddings_async(
            db,  # type: ignore[arg-type]
            _admin_user(),
            force=False,
            dispatcher=None,
        )

    dispatcher = _CeleryIndexingDispatcher()
    dispatcher.enqueue_document_versions(["DOC-OPS:V-EFF"])

    log_text = caplog.text
    assert secret not in log_text
    assert "error_type=OSError" in log_text


@pytest.mark.asyncio
async def test_retrieval_search_hybrid_offloads_stage1_lexical_to_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RetrievalService.search_hybrid offloads Stage-1 lexical scoring via asyncio.to_thread."""
    from src.shared.contracts import HybridQuerySpec

    svc = retrieval_service_mod.RetrievalService()
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", False)
    monkeypatch.setattr(svc, "_compute_local_dense_scores", lambda _q, _p: ({}, {}))

    to_thread_names: list[str] = []
    real_to_thread = asyncio.to_thread

    async def _spy_to_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
        to_thread_names.append(getattr(fn, "__name__", repr(fn)))
        return await real_to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(retrieval_service_mod.asyncio, "to_thread", _spy_to_thread)

    with _create_ops_sqlite_session() as session:
        _seed_doc_and_versions(session)
        p = _make_passage(
            passage_id="PAS-TH1",
            dv_id="DOC-OPS:V-EFF",
            status=PolicyLifecycleStatus.EFFECTIVE,
        )
        p.title = "Chính sách chiết khấu"
        p.content = "Chiết khấu tối đa 5% cho đơn hàng dưới 500 triệu VND."
        session.add(p)
        session.commit()

        user = AuthenticatedUser(
            user_id="reader-thread-test",
            email="reader@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        spec = HybridQuerySpec(
            query="chiết khấu 5%",
            governing_date=datetime(2026, 11, 15, tzinfo=VN_TZ).date(),
            top_k=5,
        )
        res = await svc.search_hybrid(
            user,
            spec,
            db=_AsyncSessionAdapter(session),
            critical_fields=(),
        )

    assert [item.passage_id for item in res] == ["PAS-TH1"]
    assert "_compute_stage1_lexical" in to_thread_names, (
        f"Expected Stage-1 lexical function to run via asyncio.to_thread; saw {to_thread_names}"
    )


# ---------------------------------------------------------------------------
# FR-011 / SC-003: backend/scripts/run_retrieval_ablation.py signature parity
# ---------------------------------------------------------------------------


def test_run_retrieval_ablation_patched_ort_and_fuse_match_runtime_contracts(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Patched _make_ort_session (5-arg, 2-tuple) & _simplified_fuse match runtime contracts."""
    ablation_path = REPO_ROOT / "backend" / "scripts" / "run_retrieval_ablation.py"
    spec = importlib.util.spec_from_file_location("spec031_run_retrieval_ablation", ablation_path)
    assert spec is not None and spec.loader is not None
    ablation_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ablation_mod)

    orig_make_ort = local_onnx._make_ort_session
    orig_fuse = retrieval_service_mod.RetrievalService._fuse_and_sort_ranked
    captured_ort_fn: Any = None
    captured_fuse_fn: Any = None

    async def _fake_run_benchmark(_svc: Any, _dataset: Path, _corpus: Path) -> tuple[dict, list]:
        nonlocal captured_ort_fn, captured_fuse_fn
        captured_ort_fn = local_onnx._make_ort_session
        captured_fuse_fn = retrieval_service_mod.RetrievalService._fuse_and_sort_ranked
        return {"recall_at_5": 1.0}, []

    monkeypatch.setattr(ablation_mod, "_run_benchmark", _fake_run_benchmark)
    monkeypatch.setattr(local_onnx, "reset_local_onnx_engines", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_retrieval_ablation.py",
            "--variant",
            "spec031-contract",
            "--mem-arena",
            "false",
            "--simplify-fusion",
            "--skip-dev60",
            "--skip-5ccu",
        ],
    )

    try:
        ablation_mod.main()
        _ = capsys.readouterr()

        assert captured_ort_fn is not None and captured_ort_fn is not orig_make_ort
        assert captured_fuse_fn is not None and captured_fuse_fn is not orig_fuse

        # 1. Verify _patched_make_ort_session 5-arg signature parity & 2-tuple return
        orig_ort_params = list(inspect.signature(orig_make_ort).parameters.keys())
        patched_ort_params = list(inspect.signature(captured_ort_fn).parameters.keys())
        assert patched_ort_params == orig_ort_params == [
            "onnx_path",
            "ort_module",
            "np_module",
            "execution_provider",
            "gpu_mem_limit_mb",
        ]

        recorded_opts: list[Any] = []

        class _FakeSession:
            def get_providers(self) -> list[str]:
                return ["CPUExecutionProvider"]

        class _FakeOrt:
            class GraphOptimizationLevel:
                ORT_ENABLE_ALL = 99

            class SessionOptions:
                def __init__(self) -> None:
                    self.intra_op_num_threads = 1
                    self.inter_op_num_threads = 1
                    self.enable_cpu_mem_arena = True
                    self.enable_mem_pattern = True
                    self.graph_optimization_level = 0
                    self.log_severity_level = 0

            def InferenceSession(
                self,
                model_path: str,
                *,
                sess_options: Any,
                providers: list[str],
            ) -> _FakeSession:
                _ = model_path, providers
                recorded_opts.append(sess_options)
                return _FakeSession()

        sess, provider_name = captured_ort_fn(
            Path("model.onnx"),
            _FakeOrt(),
            object(),
            execution_provider="cpu",
            gpu_mem_limit_mb=1024,
        )
        assert isinstance(sess, _FakeSession)
        assert provider_name == "CPUExecutionProvider"
        assert recorded_opts[0].enable_cpu_mem_arena is False
        assert recorded_opts[0].enable_mem_pattern is False

        # 2. Verify _simplified_fuse accepts numeric_cf_scores & numeric_contradictions
        orig_fuse_params = list(inspect.signature(orig_fuse).parameters.keys())
        patched_fuse_params = list(inspect.signature(captured_fuse_fn).parameters.keys())
        assert patched_fuse_params == orig_fuse_params
        assert "numeric_cf_scores" in patched_fuse_params
        assert "numeric_contradictions" in patched_fuse_params

        # Invoke _simplified_fuse with those kwargs against a tiny passage list
        p1 = PassageSummary(
            passage_id="PAS-AB1",
            document_id="DOC-001",
            document_version_id="VER-001",
            title="Test",
            content="Chiết khấu tối đa 5%.",
            source_ref="POL-001",
            page_number=1,
            clause_ref="Điều 2.1",
            language="vi",
            scope="company:SN",
            audience=["reader"],
            status=PolicyLifecycleStatus.EFFECTIVE,
            has_essential_attachments=True,
            effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
            effective_to=None,
        )
        sink: dict[str, Any] = {}
        svc = retrieval_service_mod.RetrievalService()
        out = captured_fuse_fn(
            svc,
            prefiltered=[p1],
            bm25_scores={"PAS-AB1": 1.5},
            trgm_scores={"PAS-AB1": 0.4},
            vector_ranks={"PAS-AB1": 1},
            dense_sims={"PAS-AB1": 0.8},
            soft_scope_scores={"PAS-AB1": 0.5},
            numeric_cf_scores={"PAS-AB1": 0.3},
            numeric_contradictions={"PAS-AB1": 0.0},
            raw_query="chiết khấu 5%",
            query_terms={"chiết", "khấu"},
            allow_rerank=False,
            trace_sink=sink,
        )
        assert [p.passage_id for p in out] == ["PAS-AB1"]
    finally:
        local_onnx._make_ort_session = orig_make_ort
        retrieval_service_mod.RetrievalService._fuse_and_sort_ranked = orig_fuse  # type: ignore[method-assign]
