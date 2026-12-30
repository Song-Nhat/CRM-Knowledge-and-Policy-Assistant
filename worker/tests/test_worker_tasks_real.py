"""Unit tests for real Celery worker tasks: index_passages, run_batch_import, check_staleness."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Self
from urllib.request import Request
from zoneinfo import ZoneInfo

import pytest

from src.tasks import import_task, index_task

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
VN_NOW = datetime(2026, 12, 28, 10, 0, tzinfo=VN_TZ)


class _FakeResult:
    def __init__(self, rows: list[dict[str, object]] | None = None, rowcount: int = 1) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> _FakeResult:
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows

    def first(self) -> dict[str, object] | None:
        return self._rows[0] if self._rows else None


class _FakeEngine:
    def __init__(self, connection: object) -> None:
        self.connection = connection
        self.disposed = False

    async def __aenter__(self) -> object:
        return self.connection

    async def __aexit__(self, *args: object) -> None:
        _ = args

    def begin(self) -> _FakeEngine:
        return self

    async def dispose(self) -> None:
        self.disposed = True


class _FakeIndexConnection:
    def __init__(self, passages: list[dict[str, object]]) -> None:
        self.passages = passages
        self.upserts: list[dict[str, object]] = []

    async def execute(
        self,
        statement: object,
        parameters: dict[str, object] | None = None,
    ) -> _FakeResult:
        sql = str(statement)
        params = parameters or {}
        if "DELETE FROM passage_embeddings" in sql:
            return _FakeResult(rowcount=0)
        if "INSERT INTO passage_embeddings" in sql:
            assert "CAST(:vec AS vector)" in sql
            assert "ON CONFLICT (passage_id) DO UPDATE" in sql
            assert params["dv_id"] == "DVER-001"
            self.upserts.append(dict(params))
            return _FakeResult()
        if "SELECT id, title, content" in sql:
            assert "is_tombstoned = FALSE" in sql
            assert "status NOT IN ('withdrawn', 'quarantined')" in sql
            return _FakeResult(self.passages)
        return _FakeResult()


class _FakeStalenessConnection:
    def __init__(self, latest_ts: datetime | None) -> None:
        self.latest_ts = latest_ts

    async def execute(
        self,
        statement: object,
        parameters: dict[str, object] | None = None,
    ) -> _FakeResult:
        sql = str(statement)
        _ = parameters
        assert "MAX(batch_timestamp)" in sql
        assert "status <> 'rejected'" in sql
        return _FakeResult([{"latest_ts": self.latest_ts}])


class _FakeSession:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        _ = args

    def begin(self) -> _FakeSession:
        return self


class _FakeSessionFactory:
    def __init__(self) -> None:
        self.session = _FakeSession()

    def __call__(self) -> _FakeSession:
        return self.session


def _mock_import_task(
    monkeypatch: pytest.MonkeyPatch,
    result: dict[str, object],
) -> tuple[_FakeEngine, list[dict[str, object]]]:
    calls: list[dict[str, object]] = []

    class _FakeIngestionService:
        async def process_staged_batch(
            self,
            session: object,
            batch_id: str,
            *,
            max_rows: int,
            expected_source_type: str,
            expected_batch_type: str,
        ) -> dict[str, object]:
            _ = session
            calls.append(
                {
                    "batch_id": batch_id,
                    "max_rows": max_rows,
                    "expected_source_type": expected_source_type,
                    "expected_batch_type": expected_batch_type,
                }
            )
            return result

    engine = _FakeEngine(None)
    monkeypatch.setattr(import_task, "_load_ingestion_service", lambda: _FakeIngestionService)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)
    monkeypatch.setattr(import_task, "_session_factory", lambda _: _FakeSessionFactory())
    return engine, calls


@pytest.mark.parametrize("app_env", ["test", "local", "development", "isolated-test"])
def test_local_deterministic_embedding_is_unit_normalized_1536_dim(
    monkeypatch: pytest.MonkeyPatch,
    app_env: str,
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")

    vec_a, model_a = index_task._generate_embedding("  Chính sách bảo hành 12 tháng  ")
    vec_b, model_b = index_task._generate_embedding("chính sách   bảo hành 12 tháng")
    vec_c, _ = index_task._generate_embedding("Quy trình hoàn tiền trong 7 ngày")

    assert model_a == "local-deterministic-sha256-1536"
    assert model_b == model_a
    assert len(vec_a) == 1536
    assert vec_a == vec_b
    assert vec_a != vec_c
    norm = math.sqrt(sum(v * v for v in vec_a))
    assert math.isclose(norm, 1.0, rel_tol=1e-6, abs_tol=1e-6)


@pytest.mark.parametrize("app_env", ["production", "staging", "ci"])
def test_local_embedding_provider_is_restricted_to_explicit_nonproduction_envs(
    monkeypatch: pytest.MonkeyPatch,
    app_env: str,
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    with pytest.raises(RuntimeError, match="allowed only in"):
        index_task._generate_embeddings(["A synthetic non-sealed policy."], dim=8)


def test_index_requires_a_configured_provider_outside_explicit_local_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="requires EMBEDDING_API_KEY"):
        index_task._generate_embeddings(["A synthetic non-sealed policy."], dim=8)


def test_remote_embedding_requests_are_batched_and_restored_to_input_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    class _FakeResponse:
        def __init__(self, content: bytes) -> None:
            self.content = content

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            _ = args

        def read(self) -> bytes:
            return self.content

    request_sizes: list[int] = []

    def fake_urlopen(request: Request, timeout: int) -> _FakeResponse:
        _ = timeout
        body = json.loads(request.data.decode("utf-8"))
        request_sizes.append(len(body["input"]))
        data = [
            {"index": index, "embedding": [float(index), 0.0, 1.0]}
            for index in reversed(range(len(body["input"])))
        ]
        return _FakeResponse(json.dumps({"data": data}).encode("utf-8"))

    monkeypatch.setenv("EMBEDDING_API_KEY", "unit-test-key")
    monkeypatch.setenv("EMBEDDING_BATCH_SIZE", "2")
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setattr(index_task.urllib.request, "urlopen", fake_urlopen)

    vectors, model = index_task._generate_embeddings(
        ["input one", "input two", "input three", "input four", "input five"],
        dim=3,
    )

    assert model == "text-embedding-3-small"
    assert request_sizes == [2, 2, 1]
    assert vectors == [
        [0.0, 0.0, 1.0],
        [1.0, 0.0, 1.0],
        [0.0, 0.0, 1.0],
        [1.0, 0.0, 1.0],
        [0.0, 0.0, 1.0],
    ]


def test_remote_embedding_response_rejects_boolean_indices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    class _FakeResponse:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            _ = args

        def read(self) -> bytes:
            return json.dumps(
                {
                    "data": [
                        {"index": False, "embedding": [1.0, 0.0]},
                        {"index": True, "embedding": [0.0, 1.0]},
                    ]
                }
            ).encode("utf-8")

    monkeypatch.setenv("EMBEDDING_API_KEY", "unit-test-key")
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setattr(
        index_task.urllib.request,
        "urlopen",
        lambda request, timeout: _FakeResponse(),
    )

    with pytest.raises(ValueError, match="response shape was invalid"):
        index_task._generate_embeddings(["input one", "input two"], dim=2)


@pytest.mark.asyncio
async def test_index_passages_upserts_1536_dim_pgvector_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")

    connection = _FakeIndexConnection(
        [
            {"id": "PSG-001", "title": "Điều kiện hoàn tiền", "content": "Hoàn tiền trong 7 ngày."},
            {"id": "PSG-002", "title": "Chính sách vận chuyển", "content": "Miễn phí nội thành."},
        ]
    )
    engine = _FakeEngine(connection)
    monkeypatch.setattr(index_task, "create_async_engine", lambda _: engine)

    result = await index_task._index_passages_async("DVER-001", "postgresql+asyncpg://unit-test")

    assert engine.disposed is True
    assert result["document_version_id"] == "DVER-001"
    assert result["status"] == "indexed"
    assert result["indexed_count"] == 2
    assert result["embedding_model"] == "local-deterministic-sha256-1536"
    assert result["embedding_dim"] == 1536
    assert len(connection.upserts) == 2
    for upsert in connection.upserts:
        vec_literal = str(upsert["vec"])
        assert vec_literal.startswith("[") and vec_literal.endswith("]")
        values = [float(x) for x in vec_literal[1:-1].split(",")]
        assert len(values) == 1536
        assert math.isclose(math.sqrt(sum(v * v for v in values)), 1.0, rel_tol=1e-5)


@pytest.mark.asyncio
async def test_index_empty_version_does_not_require_embedding_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for variable in (
        "EMBEDDING_PROVIDER",
        "EMBEDDING_API_KEY",
        "OPENAI_API_KEY",
        "LLM_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)

    connection = _FakeIndexConnection([])
    engine = _FakeEngine(connection)
    monkeypatch.setattr(index_task, "create_async_engine", lambda _: engine)

    result = await index_task._index_passages_async(
        "DVER-EMPTY",
        "postgresql+asyncpg://unit-test",
    )

    assert engine.disposed is True
    assert result["status"] == "indexed"
    assert result["indexed_count"] == 0
    assert result["embedding_model"] is None


@pytest.mark.asyncio
async def test_run_batch_import_processes_staged_records_and_marks_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, calls = _mock_import_task(
        monkeypatch,
        {
            "batch_id": "BATCH-001",
            "source_type": "passages",
            "batch_type": "delta",
            "status": "completed",
            "processed_rows": 2,
            "quarantined_rows": 1,
        },
    )

    result = await import_task._run_batch_import_async(
        "BATCH-001", "passages", "delta", "postgresql+asyncpg://unit-test"
    )

    assert engine.disposed is True
    assert result["batch_id"] == "BATCH-001"
    assert result["status"] == "completed"
    assert result["processed_rows"] == 2
    assert result["quarantined_rows"] == 1
    assert calls == [
        {
            "batch_id": "BATCH-001",
            "max_rows": 500,
            "expected_source_type": "passages",
            "expected_batch_type": "delta",
        }
    ]


@pytest.mark.asyncio
async def test_run_batch_import_is_idempotent_when_already_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, calls = _mock_import_task(
        monkeypatch,
        {
            "batch_id": "BATCH-DONE",
            "source_type": "passages",
            "batch_type": "full_snapshot",
            "status": "already_completed",
            "processed_rows": 9,
            "quarantined_rows": 1,
        },
    )

    result = await import_task._run_batch_import_async(
        "BATCH-DONE", "passages", "full_snapshot", "postgresql+asyncpg://unit-test"
    )

    assert engine.disposed is True
    assert result["status"] == "already_completed"
    assert result["processed_rows"] == 9
    assert result["quarantined_rows"] == 1
    assert calls[0]["batch_id"] == "BATCH-DONE"


@pytest.mark.asyncio
async def test_run_batch_import_does_not_flip_already_rejected_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _ = _mock_import_task(
        monkeypatch,
        {
            "batch_id": "BATCH-REJ",
            "source_type": "passages",
            "batch_type": "delta",
            "status": "already_rejected",
            "processed_rows": 0,
            "quarantined_rows": 0,
        },
    )

    result = await import_task._run_batch_import_async(
        "BATCH-REJ", "passages", "delta", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "already_rejected"
    assert result["processed_rows"] == 0
    assert engine.disposed is True


@pytest.mark.asyncio
async def test_run_batch_import_rejects_when_500_row_cap_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IMPORT_MAX_ROWS_PER_BATCH", "500")
    engine, calls = _mock_import_task(
        monkeypatch,
        {
            "batch_id": "BATCH-BIG",
            "source_type": "passages",
            "batch_type": "full_snapshot",
            "status": "rejected_cap_exceeded",
            "processed_rows": 0,
            "quarantined_rows": 0,
        },
    )

    result = await import_task._run_batch_import_async(
        "BATCH-BIG", "passages", "full_snapshot", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "rejected_cap_exceeded"
    assert result["processed_rows"] == 0
    assert calls[0]["max_rows"] == 500
    assert engine.disposed is True


@pytest.mark.asyncio
async def test_run_batch_import_handles_missing_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _ = _mock_import_task(
        monkeypatch,
        {
            "batch_id": "BATCH-MISSING",
            "status": "not_found",
            "processed_rows": 0,
            "quarantined_rows": 0,
        },
    )

    result = await import_task._run_batch_import_async(
        "BATCH-MISSING", "passages", "delta", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "not_found"
    assert result["processed_rows"] == 0
    assert result["quarantined_rows"] == 0
    assert engine.disposed is True


@pytest.mark.parametrize(
    ("latest_ts", "expected_status", "expected_stale"),
    [
        (VN_NOW - timedelta(hours=12), "fresh", False),
        (VN_NOW - timedelta(hours=26), "stale", True),
        (None, "stale", True),
    ],
    ids=("fresh-under-25h", "stale-over-25h", "stale-no-import"),
)
@pytest.mark.asyncio
async def test_check_staleness_evaluates_snapshot_age(
    monkeypatch: pytest.MonkeyPatch,
    latest_ts: datetime | None,
    expected_status: str,
    expected_stale: bool,
) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            assert tz == VN_TZ
            return VN_NOW

    connection = _FakeStalenessConnection(latest_ts)
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "datetime", FrozenDateTime)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._check_staleness_async("postgresql+asyncpg://unit-test", 25)

    assert engine.disposed is True
    assert result["status"] == expected_status
    assert result["is_stale"] is expected_stale
    assert result["staleness_threshold_hours"] == 25
    assert result["checked_at"] == VN_NOW.isoformat()
    if latest_ts is None:
        assert result["last_successful_import_at"] is None
        assert result["snapshot_age_hours"] is None
    else:
        assert result["last_successful_import_at"] == latest_ts.isoformat()
        assert isinstance(result["snapshot_age_hours"], float)


@pytest.mark.asyncio
async def test_run_batch_import_invalidates_cache_and_evicts_embedder_strictly_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    events: list[str] = []
    evicted_received: list[list[str]] = []

    class _TrackingTx:
        async def __aenter__(self) -> Self:
            events.append("tx_enter")
            return self

        async def __aexit__(self, *args: object) -> None:
            _ = args
            events.append("tx_commit")

    class _TrackingSession:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            _ = args

        def begin(self) -> _TrackingTx:
            return _TrackingTx()

    class _TrackingSessionFactory:
        def __call__(self) -> _TrackingSession:
            return _TrackingSession()

    class _FakeIngestionService:
        async def process_staged_batch(
            self,
            session: object,
            batch_id: str,
            *,
            max_rows: int,
            expected_source_type: str,
            expected_batch_type: str,
        ) -> dict[str, object]:
            _ = (session, max_rows, expected_source_type, expected_batch_type)
            events.append("process_staged_batch")
            return {
                "batch_id": batch_id,
                "source_type": "passages",
                "batch_type": "delta",
                "status": "completed",
                "processed_rows": 2,
                "quarantined_rows": 0,
                "evicted_passage_ids": ["PAS-1", "PAS-2"],
            }

    class _FakeCache:
        async def invalidate_all(self) -> None:
            events.append("invalidate_all")

    fake_cache_mod = types.ModuleType("src.modules.knowledge.retrieval.cache")
    fake_cache_mod.get_shared_retrieval_cache = lambda: _FakeCache()  # type: ignore[attr-defined]

    fake_onnx_mod = types.ModuleType("src.ai_gateway.local_onnx")

    def _fake_evict(passage_ids: list[str]) -> None:
        events.append("evict_embedder")
        evicted_received.append(list(passage_ids))

    fake_onnx_mod.evict_loaded_embedder_passages = _fake_evict  # type: ignore[attr-defined]

    for pkg_name in (
        "src.modules",
        "src.modules.knowledge",
        "src.modules.knowledge.retrieval",
        "src.ai_gateway",
    ):
        if pkg_name not in sys.modules:
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = []  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, pkg_name, pkg)
    monkeypatch.setitem(sys.modules, "src.modules.knowledge.retrieval.cache", fake_cache_mod)
    monkeypatch.setitem(sys.modules, "src.ai_gateway.local_onnx", fake_onnx_mod)

    engine = _FakeEngine(None)
    monkeypatch.setattr(import_task, "_load_ingestion_service", lambda: _FakeIngestionService)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)
    monkeypatch.setattr(import_task, "_session_factory", lambda _: _TrackingSessionFactory())

    result = await import_task._run_batch_import_async(
        "BATCH-POST-COMMIT", "passages", "delta", "postgresql+asyncpg://unit-test"
    )

    assert engine.disposed is True
    assert result["status"] == "completed"
    assert evicted_received == [["PAS-1", "PAS-2"]]
    assert events == [
        "tx_enter",
        "process_staged_batch",
        "tx_commit",
        "invalidate_all",
        "evict_embedder",
    ]
    commit_idx = events.index("tx_commit")
    assert commit_idx < events.index("invalidate_all")
    assert commit_idx < events.index("evict_embedder")
