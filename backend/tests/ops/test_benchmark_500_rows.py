"""BDD & Contract Tests for CKPA-60 / CKPA-75 (OPS 01): 500-row benchmark, LKG & PostgreSQL."""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql


def _load_benchmark_module() -> Any:
    backend_root = str(Path(__file__).resolve().parents[2])
    if backend_root not in sys.path:
        sys.path.insert(0, backend_root)

    from scripts import benchmark_ops01_500

    return benchmark_ops01_500


@pytest.mark.asyncio
async def test_ckpa60_ops01_500_rows_under_30_minutes_and_lkg_preserved(tmp_path: Path) -> None:
    """Verify 500-row add/update/tombstone/error batch <= 30m and LKG stays 100% intact."""
    mod = _load_benchmark_module()
    result = await mod.run_ops01_benchmark()

    assert result.total_batch_rows == 500
    assert result.added_rows == 380
    assert result.updated_rows == 60
    assert result.tombstone_rows == 30
    assert result.quarantined_rows == 30
    assert result.accepted_rows == 470
    assert result.rejected_rows == 0
    assert result.accepted_rows + result.quarantined_rows == result.total_batch_rows
    assert result.indexing_mode == "sqlite_hash_fallback"
    assert result.indexed_passages > 0
    assert result.to_dict()["indexing_mode"] == "sqlite_hash_fallback"
    assert result.total_minutes <= mod.OPS01_MAX_MINUTES
    assert result.passed_sla_30m is True
    assert result.lkg_quarantine_preserved is True
    assert result.lkg_failed_batch_preserved is True
    assert result.lkg_checksum_mismatch_preserved is True
    assert result.idempotent_zero_duplicates is True

    report_path = mod.write_markdown_report(result, output_path=tmp_path / "ops01.md")
    md_text = report_path.read_text(encoding="utf-8")
    assert "sqlite_hash_fallback" in md_text
    assert "pgvector_upsert" not in md_text


@pytest.mark.asyncio
async def test_ckpa75_ops01_pgvector_upsert_batches_and_verifies_count() -> None:
    """Verify PostgreSQL Stage 2 generates 1536-dim unit vectors and upserts in batches."""
    mod = _load_benchmark_module()
    passages = [
        SimpleNamespace(id=f"PAS-{i:03d}", title=f"Title {i}", content=f"Noi dung {i}")
        for i in range(5)
    ]
    executed_sql: list[str] = []
    upserted_rows: dict[str, dict[str, Any]] = {}
    committed = False

    class _FakeScalarResult:
        def __init__(self, val: int) -> None:
            self._val = val

        def scalar_one(self) -> int:
            return self._val

    class _FakePgSession:
        async def execute(self, statement: Any) -> Any:
            compiled = statement.compile(dialect=postgresql.dialect())
            sql = str(compiled)
            executed_sql.append(sql)
            if sql.startswith("INSERT INTO passage_embeddings"):
                params = compiled.params
                idx = 0
                while f"passage_id_m{idx}" in params:
                    pid = params[f"passage_id_m{idx}"]
                    vec = params[f"embedding_m{idx}"]
                    upserted_rows[pid] = {"vec": vec}
                    idx += 1
                return _FakeScalarResult(idx)
            if "count(*)" in sql.lower():
                return _FakeScalarResult(len(upserted_rows))
            return _FakeScalarResult(0)

        async def commit(self) -> None:
            nonlocal committed
            committed = True

    mode, count = await mod._index_active_passages(
        _FakePgSession(), passages, is_postgres=True, batch_size=2
    )

    assert mode == "pgvector_upsert"
    assert count == 5
    assert committed is True
    insert_stmts = [s for s in executed_sql if s.startswith("INSERT INTO passage_embeddings")]
    assert len(insert_stmts) == 3  # 5 rows / batch_size 2 -> 3 batches
    assert all("ON CONFLICT (passage_id) DO UPDATE" in s for s in insert_stmts)
    vec0 = mod._local_embedding("Title 0\nNoi dung 0", dim=1536)
    assert len(vec0) == 1536
    assert math.isclose(math.sqrt(sum(v * v for v in vec0)), 1.0, rel_tol=1e-6)


@pytest.mark.asyncio
async def test_ckpa75_ops01_500_rows_and_checksum_fault_on_postgresql() -> None:
    """Run OPS 01 500-row benchmark + checksum fault injection on real PostgreSQL when available."""
    db_url = os.getenv("DATABASE_URL", "")
    if not db_url.startswith("postgresql"):
        pytest.skip("PostgreSQL DATABASE_URL not configured in this environment.")

    mod = _load_benchmark_module()
    result = await mod.run_ops01_benchmark(database_url=db_url)

    assert result.backend_engine == "PostgreSQL 16 + pgvector"
    assert result.indexing_mode == "pgvector_upsert"
    assert result.indexed_passages > 0
    assert result.total_batch_rows == 500
    assert result.accepted_rows == 470
    assert result.quarantined_rows == 30
    assert result.total_minutes <= mod.OPS01_MAX_MINUTES
    assert result.passed_sla_30m is True
    assert result.lkg_quarantine_preserved is True
    assert result.lkg_failed_batch_preserved is True
    assert result.lkg_checksum_mismatch_preserved is True
    assert result.idempotent_zero_duplicates is True
