"""US2 & US1 worker tests: SHA-256 delta indexing skip, individual fallback, and eval_task."""

from __future__ import annotations

import pytest

from src.tasks import eval_task, index_task


class _FakeResult:
    def __init__(self, rows: list[dict[str, object]] | None = None, rowcount: int = 1) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> _FakeResult:
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _FakeEngine:
    def __init__(self, conn: object) -> None:
        self.conn = conn

    async def __aenter__(self) -> object:
        return self.conn

    async def __aexit__(self, *args: object) -> None:
        _ = args

    def begin(self) -> _FakeEngine:
        return self

    async def dispose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_delta_indexing_skips_unchanged_passages_by_content_sha256(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passages with matching (embedding_model, content_sha256) are skipped without API calls."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("EMBEDDING_DIM", "8")

    target_model = "local-deterministic-sha256-8"
    ctx_p1 = index_task._build_contextual_passage_text(
        document_title="Chính sách Báo giá",
        clause_ref="Điều 1.1",
        title="Tiêu đề 1",
        content="Nội dung không đổi.",
    )
    sha_p1 = index_task._compute_content_sha256(ctx_p1, model_name=target_model, dim=8)

    upserts: list[dict[str, object]] = []

    class _DeltaConn:
        async def execute(self, statement: object, parameters: dict[str, object] | None = None):
            sql = str(statement)
            params = parameters or {}
            if "DELETE FROM passage_embeddings" in sql:
                return _FakeResult(rowcount=0)
            if "SELECT id, title, content" in sql:
                return _FakeResult(
                    [
                        {
                            "id": "PAS-1",
                            "title": "Tiêu đề 1",
                            "content": "Nội dung không đổi.",
                            "clause_ref": "Điều 1.1",
                            "document_id": "DOC-1",
                        },
                        {
                            "id": "PAS-2",
                            "title": "Tiêu đề 2",
                            "content": "Nội dung mới cập nhật.",
                            "clause_ref": "Điều 1.2",
                            "document_id": "DOC-1",
                        },
                    ]
                )
            if "FROM documents AS d" in sql:
                return _FakeResult([{"id": "DOC-1", "title": "Chính sách Báo giá"}])
            if "SELECT pe.passage_id, pe.embedding_model, pe.content_sha256" in sql:
                return _FakeResult(
                    [
                        {
                            "passage_id": "PAS-1",
                            "embedding_model": target_model,
                            "content_sha256": sha_p1,
                        }
                    ]
                )
            if "INSERT INTO passage_embeddings" in sql:
                upserts.append(dict(params))
                return _FakeResult(rowcount=1)
            return _FakeResult()

    monkeypatch.setattr(index_task, "create_async_engine", lambda _url: _FakeEngine(_DeltaConn()))

    res = await index_task._index_passages_async("VER-001", "postgresql+asyncpg://fake")
    assert res["indexed_count"] == 1
    assert res["skipped_unchanged_count"] == 1
    assert res["failed_count"] == 0
    assert len(upserts) == 1
    assert upserts[0]["pid"] == "PAS-2"
    assert len(str(upserts[0]["sha"])) == 64


def test_embed_passages_batch_falls_back_to_individual_on_partial_failure() -> None:
    """When a batch call fails, individual fallback preserves healthy items and counts failures."""

    def _flaky_batch(texts: list[str]) -> tuple[list[list[float]], str]:
        if len(texts) > 1:
            raise RuntimeError("transient batch error")
        if "BAD" in texts[0]:
            raise RuntimeError("corrupt item")
        return ([[1.0, 0.0, 0.0, 0.0]], "test-embed-model")

    vecs, model, failed = index_task._embed_passages_with_fallback(
        ["GOOD item 1", "BAD item 2", "GOOD item 3"],
        dim=4,
        embed_batch_fn=_flaky_batch,
    )
    assert model == "test-embed-model"
    assert failed == 1
    assert vecs[0] == [1.0, 0.0, 0.0, 0.0]
    assert vecs[1] is None
    assert vecs[2] == [1.0, 0.0, 0.0, 0.0]


@pytest.mark.asyncio
async def test_eval_task_executes_retrieval_eval_and_blocks_unauthorized_sealed() -> None:
    """Worker eval_task runs retrieval eval on dev_60 and blocks sealed_100 by default."""
    with pytest.raises(PermissionError, match="CHINESE_WALL_BLOCKED"):
        await eval_task._run_evaluation_async("RUN-SEALED", "sealed_100", allow_sealed=False)

    result = await eval_task._run_evaluation_async(
        "RUN-SYN-01",
        "dev_60",
        dataset_path="backend/tests/eval/fixtures/synthetic_edge_cases.json",
        corpus_path="data/g1/full/Policy_Corpus_G1_Full.csv",
    )
    assert result["status"] == "completed"
    assert result["critical_control_errors"] == 0
    assert float(result["recall_at_5"]) >= 0.92
