"""Regression tests for hard enterprise benchmark, fail-closed guards, and 5-CCU safety."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from src.ai_gateway import local_onnx
from src.config import settings
from src.modules.audit.evaluation.harness import (
    RagEvaluationHarness,
    load_corpus_passages_csv,
    load_eval_cases_from_json,
)
from src.modules.knowledge.retrieval.service import RetrievalService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import EvalPartition, UserRole

REPO_ROOT = Path(__file__).resolve().parents[2]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
HARD_BENCHMARK_JSON = (
    REPO_ROOT / "backend" / "tests" / "fixtures" / "hard_enterprise_benchmark.json"
)


def _reader_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="hard-bench-reader",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def _admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="hard-bench-admin",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "administrator"}),
    )


@pytest.mark.asyncio
async def test_hard_enterprise_benchmark_recall_and_zero_cc_errors() -> None:
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    dataset = load_eval_cases_from_json(HARD_BENCHMARK_JSON)
    svc = RetrievalService()

    async def _ret(
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        trace_sink: dict[str, object] | None = None,
    ):
        return svc.search_prefiltered_candidates(user, spec, corpus, trace_sink=trace_sink)

    report = await RagEvaluationHarness().run_retrieval_only(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_ret,
        corpus_by_id=corpus_by_id,
    )
    assert report.usable_cases == 60
    assert report.critical_control_errors == 0
    assert report.recall_at_5 >= 0.95, f"Hard benchmark R@5={report.recall_at_5:.4f} < 0.95"


def test_hard_benchmark_rbac_withdrawn_and_oos_fail_closed() -> None:
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader_user()

    # HEB-059: RBAC-restricted PAS-065 must NEVER leak to reader
    rbac_hits = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query=(
                "Khi phát hiện nhân viên tải xuất hàng loạt dữ liệu khách hàng bất thường "
                "thì khóa tài khoản và báo cáo trong mấy giờ?"
            ),
            governing_date=date(2026, 11, 15),
            scope_filter="company:SN;branch:all;role:crm_admin",
            top_k=8,
        ),
        corpus,
    )
    assert "PAS-065" not in {p.passage_id for p in rbac_hits}

    # HEB-060: Withdrawn PAS-087 must NEVER be returned
    withdrawn_hits = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query=(
                "Thông báo tạm thời cho phép CSKH tự tiếp nhận bảo hành bằng miệng "
                "không cần đủ chứng từ hiện còn áp dụng không?"
            ),
            governing_date=date(2026, 11, 15),
            scope_filter="company:SN;branch:all;role:all",
            top_k=8,
        ),
        corpus,
    )
    assert "PAS-087" not in {p.passage_id for p in withdrawn_hits}

    # Zero-lexical out-of-scope query must fail closed to empty list
    oos_hits = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query="zxqvk_unmatched_oos_888777",
            governing_date=date(2026, 11, 15),
            scope_filter="company:SN;branch:all;role:all",
            top_k=8,
        ),
        corpus,
    )
    assert oos_hits == []


def test_local_onnx_missing_model_dir_fails_closed_and_architecture_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = ast.parse(Path(local_onnx.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("src.modules")

    monkeypatch.setattr(settings, "LOCAL_EMBEDDING_MODEL_DIR", "models/__missing_e5__")
    monkeypatch.setattr(settings, "LOCAL_RERANKER_MODEL_DIR", "models/__missing_reranker__")
    local_onnx.reset_local_onnx_engines()
    try:
        assert local_onnx.get_local_onnx_embedder() is None
        assert local_onnx.get_local_onnx_reranker() is None

        corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
        svc = RetrievalService()
        res = svc.search_prefiltered_candidates(
            _reader_user(),
            HybridQuerySpec(
                query="zxqvk_xyzzy_nonsense_888777",
                governing_date=date(2026, 11, 15),
                scope_filter="company:SN;branch:all;role:all",
                top_k=8,
            ),
            corpus,
        )
        assert res == []
    finally:
        local_onnx.reset_local_onnx_engines()


def test_concurrent_5_users_retrieval_thread_safe() -> None:
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader_user()
    spec = HybridQuerySpec(
        query=(
            "Thư chào giá chính thức sau khi phát hành thì giữ nguyên đơn giá "
            "cho đối tác tối đa bao lâu?"
        ),
        governing_date=date(2026, 11, 15),
        scope_filter="company:SN;branch:all;role:all",
        top_k=8,
    )

    def _query_once(_: int) -> tuple[str, ...]:
        hits = svc.search_prefiltered_candidates(reader, spec, corpus)
        return tuple(p.passage_id for p in hits[:5])

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_query_once, range(5)))

    assert len(results) == 5
    assert all("PAS-002" in r for r in results)
    assert len(set(results)) == 1
