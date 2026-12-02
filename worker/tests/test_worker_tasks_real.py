"""Unit tests for real Celery worker tasks: index_passages, run_batch_import, check_staleness."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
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
        if "FROM passages" in sql:
            assert "is_tombstoned = FALSE" in sql
            assert "status <> 'withdrawn'" in sql
            return _FakeResult(self.passages)
        if "INSERT INTO passage_embeddings" in sql:
            assert "CAST(:vec AS vector)" in sql
            assert "ON CONFLICT (passage_id) DO UPDATE" in sql
            self.upserts.append(dict(params))
            return _FakeResult()
        return _FakeResult()


class _FakeImportConnection:
    def __init__(
        self,
        *,
        batch: dict[str, object] | None,
        manifest: dict[str, object] | None = None,
        records: list[dict[str, object]] | None = None,
    ) -> None:
        self.batch = batch
        self.manifest = manifest
        self.records = records or []
        self.updated_statuses: list[str] = []

    async def execute(
        self,
        statement: object,
        parameters: dict[str, object] | None = None,
    ) -> _FakeResult:
        sql = str(statement)
        _ = parameters
        if "FROM import_batches" in sql:
            return _FakeResult([self.batch] if self.batch is not None else [])
        if "FROM import_manifests" in sql:
            return _FakeResult([self.manifest] if self.manifest is not None else [])
        if "FROM import_records" in sql:
            return _FakeResult(self.records)
        if "UPDATE import_batches" in sql:
            if "SET status = 'completed'" in sql:
                self.updated_statuses.append("completed")
            elif "SET status = 'rejected'" in sql:
                self.updated_statuses.append("rejected")
            return _FakeResult()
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


def test_local_deterministic_embedding_is_unit_normalized_1536_dim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
async def test_run_batch_import_processes_staged_records_and_marks_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeImportConnection(
        batch={
            "id": "BATCH-001",
            "source_type": "policy_passage",
            "batch_type": "daily_delta",
            "status": "validated",
        },
        manifest={
            "expected_rows": 3,
            "received_rows": 3,
            "accepted_rows": 2,
            "rejected_rows": 0,
            "quarantined_rows": 1,
        },
        records=[
            {"id": 1, "record_id": "REC-1", "row_number": 1},
            {"id": 2, "record_id": "REC-2", "row_number": 2},
        ],
    )
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._run_batch_import_async(
        "BATCH-001", "policy_passage", "daily_delta", "postgresql+asyncpg://unit-test"
    )

    assert engine.disposed is True
    assert result["batch_id"] == "BATCH-001"
    assert result["status"] == "completed"
    assert result["processed_rows"] == 2
    assert result["quarantined_rows"] == 1
    assert connection.updated_statuses == ["completed"]


@pytest.mark.asyncio
async def test_run_batch_import_is_idempotent_when_already_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeImportConnection(
        batch={
            "id": "BATCH-DONE",
            "source_type": "policy_passage",
            "batch_type": "full_snapshot",
            "status": "completed",
        },
        manifest={
            "expected_rows": 10,
            "received_rows": 10,
            "accepted_rows": 9,
            "rejected_rows": 0,
            "quarantined_rows": 1,
        },
    )
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._run_batch_import_async(
        "BATCH-DONE", "policy_passage", "full_snapshot", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "already_completed"
    assert result["processed_rows"] == 9
    assert result["quarantined_rows"] == 1
    assert connection.updated_statuses == []


@pytest.mark.asyncio
async def test_run_batch_import_does_not_flip_already_rejected_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeImportConnection(
        batch={
            "id": "BATCH-REJ",
            "source_type": "policy_passage",
            "batch_type": "daily_delta",
            "status": "rejected",
        },
        manifest={
            "expected_rows": 5,
            "received_rows": 5,
            "accepted_rows": 0,
            "rejected_rows": 5,
            "quarantined_rows": 0,
        },
    )
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._run_batch_import_async(
        "BATCH-REJ", "policy_passage", "daily_delta", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "already_rejected"
    assert result["processed_rows"] == 0
    assert connection.updated_statuses == []


@pytest.mark.asyncio
async def test_run_batch_import_rejects_when_500_row_cap_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IMPORT_MAX_ROWS_PER_BATCH", "500")
    records = [{"id": i, "record_id": f"REC-{i}", "row_number": i} for i in range(1, 502)]
    connection = _FakeImportConnection(
        batch={
            "id": "BATCH-BIG",
            "source_type": "policy_passage",
            "batch_type": "full_snapshot",
            "status": "validated",
        },
        manifest={
            "expected_rows": 501,
            "received_rows": 501,
            "accepted_rows": 501,
            "rejected_rows": 0,
            "quarantined_rows": 0,
        },
        records=records,
    )
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._run_batch_import_async(
        "BATCH-BIG", "policy_passage", "full_snapshot", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "rejected_cap_exceeded"
    assert result["processed_rows"] == 0
    assert connection.updated_statuses == ["rejected"]


@pytest.mark.asyncio
async def test_run_batch_import_handles_missing_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeImportConnection(batch=None)
    engine = _FakeEngine(connection)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _: engine)

    result = await import_task._run_batch_import_async(
        "BATCH-MISSING", "policy_passage", "daily_delta", "postgresql+asyncpg://unit-test"
    )

    assert result["status"] == "not_found"
    assert result["processed_rows"] == 0
    assert result["quarantined_rows"] == 0
    assert connection.updated_statuses == []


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
