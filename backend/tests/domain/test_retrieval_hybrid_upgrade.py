"""Phase 1 / US2 tests: word-boundary BM25, header trgm, NFC ingest, delta dispatch & pgvector."""

from __future__ import annotations

import hashlib
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.modules.audit.evaluation.harness import (
    load_corpus_passages_csv,
    load_eval_cases_from_json,
)
from src.modules.knowledge.ingestion.service import IngestionService
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser
from src.shared.callbacks import CallbackManager, MetricsCollectorCallback
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import PolicyLifecycleStatus, UserRole
from src.shared.scope import scope_matches_filter
from src.shared.text_utils import (
    build_contextual_passage_text,
    compute_embedding_content_sha256,
    normalize_text_nfc,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
SYNTHETIC_FIXTURE = (
    REPO_ROOT / "backend" / "tests" / "eval" / "fixtures" / "synthetic_edge_cases.json"
)


def _reader() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="u-us2",
        email="sales@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def _passage(
    pid: str,
    title: str,
    content: str,
    *,
    clause_ref: str = "Điều 1.1",
    scope: str = "company:SN;branch:all",
) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-TEST",
        document_version_id="VER-TEST",
        title=title,
        content=content,
        source_ref="docs/test.md",
        page_number=1,
        clause_ref=clause_ref,
        language="vi",
        scope=scope,
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_word_boundary_prevents_short_abbreviation_substring_false_positives() -> None:
    """Short token 'ck' must NOT match inside 'checklist'; exact 'ck'/'chiết khấu' wins."""
    svc = RetrievalService()
    noise = _passage(
        "PAS-NOISE",
        "Quy trình kiểm tra nội bộ",
        "Thực hiện checklist và unblock hồ sơ trước khi lưu kho.",
    )
    target = _passage(
        "PAS-TARGET",
        "Chính sách chiết khấu thương mại",
        "Tỷ lệ chiết khấu tối đa cho khách hàng đại lý là 10%.",
        clause_ref="Điều 2.3",
    )
    # Query using 'ck' must return empty against 'checklist' alone (no substring match)
    assert (
        svc.search_prefiltered_candidates(
            _reader(),
            HybridQuerySpec(query="ck", top_k=5),
            [noise],
        )
        == []
    )
    # With both present, exact 'ck'/'chiết khấu' ranks first while noise has 0 BM25 score
    res = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="ck", top_k=5),
        [noise, target],
    )
    assert res
    assert res[0].passage_id == "PAS-TARGET"


def test_technical_terms_expanded_and_negations_preserved() -> None:
    """normalize_query_vi expands bilingual technical terms while keeping Vietnamese negations."""
    svc = RetrievalService()
    normalized, expanded = svc.normalize_query_vi(
        "motor 3 pha khong ap dung chiet khau voi inverter"
    )
    assert "không áp dụng" in normalized
    assert "chiết khấu" in normalized
    assert "Động cơ công nghiệp 3 pha" in expanded
    assert "Biến tần trung thế" in expanded
    assert "không áp dụng" in svc.detect_preserved_negations(normalized)


def test_hierarchical_b2b_scope_matching_remains_strict_across_segments() -> None:
    """General 'b2b' policy covers 'b2b_enterprise' without leaking 'b2c' or 'b2b_key_account'."""
    assert scope_matches_filter(
        "company:SN;branch:all;role:sales;customer_group:b2b;transaction_scope:standard_quotation",
        "company:SN;branch:all;role:sales;customer_category:b2b_enterprise;transaction_scope:quotation_standard",
    )
    assert not scope_matches_filter(
        "company:SN;branch:all;role:sales;customer_group:b2b",
        "company:SN;branch:all;role:sales;customer_category:b2c",
    )
    assert not scope_matches_filter(
        "company:SN;branch:all;role:sales;customer_group:b2b_key_account",
        "company:SN;branch:all;role:sales;customer_category:b2b",
    )


def test_contextual_text_and_nfc_normalization_on_ingest_rows() -> None:
    """IngestionService normalizes NFD Vietnamese text to NFC and strips zero-width chars."""
    nfd_title = unicodedata.normalize("NFD", "Chính sách báo giá\u200b")
    normalized = IngestionService._normalize_row(
        {
            "title": nfd_title,
            "content": unicodedata.normalize("NFD", "Hiệu lực 15 ngày"),
            "clause_ref": "Điều 1.2",
        }
    )
    assert normalized["title"] == "Chính sách báo giá"
    assert normalized["content"] == unicodedata.normalize("NFC", "Hiệu lực 15 ngày")
    assert normalize_text_nfc(nfd_title) == "Chính sách báo giá"

    ctx = build_contextual_passage_text(
        document_title="Chính sách Báo giá",
        clause_ref="Điều 1.2",
        title="Hiệu lực báo giá",
        content="Tối đa 15 ngày làm việc.",
    )
    assert ctx.startswith("Chính sách Báo giá | Điều 1.2 | Hiệu lực báo giá\n")
    fp1 = compute_embedding_content_sha256(
        ctx, embedding_model="text-embedding-3-small", embedding_dim=1536
    )
    fp2 = compute_embedding_content_sha256(
        ctx, embedding_model="text-embedding-3-large", embedding_dim=1536
    )
    assert len(fp1) == 64
    assert fp1 != fp2


def test_ingestion_dispatches_delta_indexing_and_stage_callbacks() -> None:
    """Accepted passage ingestion triggers IndexingDispatchPort and emits on_ingest_complete."""
    dispatched: list[list[str]] = []

    class _FakeDispatcher:
        def enqueue_document_versions(self, document_version_ids):
            dispatched.append(list(document_version_ids))
            return len(document_version_ids)

    callbacks = CallbackManager()
    collector = MetricsCollectorCallback()
    callbacks.register(collector)

    svc = IngestionService(
        indexing_dispatcher=_FakeDispatcher(),
        callback_manager=callbacks,
    )
    count = svc._dispatch_delta_indexing(
        source_type="passages",
        changed_sources=[("VER-001", None), ("VER-001", None), ("VER-002", None)],
        batch_id="BATCH-01",
        applied_rows=3,
        quarantined_rows=0,
    )
    assert count == 2
    assert dispatched == [["VER-001", "VER-002"]]
    assert len(collector.events) == 1
    assert collector.events[0].event_type == "on_ingest_complete"
    assert collector.events[0].metadata["indexed_versions_dispatched"] == 2


def test_synthetic_all_11_docs_recall_at_5_meets_phase1_exit_gate() -> None:
    """Upgraded Vietnamese hybrid retrieval hits >= 92% Recall@5 with 0 security/status leaks."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    dataset = load_eval_cases_from_json(SYNTHETIC_FIXTURE)
    svc = RetrievalService()

    hits = 0
    total_gold = 0
    leaks = 0
    for case in dataset.cases:
        user = AuthenticatedUser(
            user_id=f"u-{case.role.value}",
            email="eval@songnhat.vn",
            roles=frozenset({case.role}),
            allowed_audiences=frozenset({"reader"}),
        )
        ranked = svc.search_prefiltered_candidates(
            user,
            HybridQuerySpec(
                query=case.question,
                governing_date=case.governing_date,
                scope_filter=case.scope,
                top_k=8,
            ),
            corpus,
        )
        ids = [p.passage_id for p in ranked]
        if set(ids) & set(case.forbidden_passage_ids):
            leaks += 1
        if case.gold_passage_ids:
            total_gold += 1
            if set(case.gold_passage_ids) & set(ids[:5]):
                hits += 1

    assert leaks == 0
    assert total_gold == 12
    assert (hits / total_gold) >= 0.92


@pytest.mark.asyncio
async def test_search_hybrid_vector_ranking_and_graceful_fallback() -> None:
    """search_hybrid fuses vector cosine ranks and degrades cleanly on provider/DB error."""
    svc = RetrievalService()
    p1 = _passage("PAS-A", "Chính sách chung", "Nội dung chiết khấu cơ bản cho khách hàng.")
    p2 = _passage("PAS-B", "Chính sách chung", "Nội dung chiết khấu cơ bản cho đại lý.")

    class _FakeRows:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _FakeDB:
        def __init__(self, emb_rows):
            self._emb_rows = emb_rows

        async def execute(self, stmt):
            _ = stmt
            return _FakeRows(self._emb_rows)

    db = _FakeDB([("PAS-A", [1.0, 0.0]), ("PAS-B", [0.0, 1.0])])
    vec_ranks = await svc._compute_vector_ranks(db, [p1, p2], [0.0, 1.0])
    assert vec_ranks == {"PAS-B": 1}

    # Broken DB / provider degrades gracefully to empty vector_ranks (lexical fallback)
    class _BrokenDB:
        async def execute(self, stmt):
            _ = stmt
            raise RuntimeError("pgvector unavailable")

    fallback_ranks = await svc._compute_vector_ranks(_BrokenDB(), [p1, p2], [0.0, 1.0])
    assert fallback_ranks == {}
    _ = hashlib.sha256(b"ok").hexdigest()


def test_retrieval_soft_transaction_scope_and_ranking_boost() -> None:
    """Layer 3 treats transaction_scope as soft + ranking boost, while hard 5D dims stay strict."""
    svc = RetrievalService()
    query_scope = (
        "company:SN;branch:all;role:cskh;customer_category:b2b_enterprise;"
        "product:industrial;transaction_scope:warranty_intake"
    )
    p_match = _passage(
        "PAS-MATCH",
        "Hồ sơ tiếp nhận bảo hành",
        "Chứng từ bảo hành thiết bị công nghiệp gồm 3 tài liệu bắt buộc.",
        scope=(
            "company:SN;branch:all;role:cskh;customer_group:b2b;"
            "product:industrial;transaction_scope:warranty_intake_docs"
        ),
    )
    p_sibling = _passage(
        "PAS-SIBLING",
        "Định tuyến bảo hành thiết bị",
        "Chứng từ bảo hành thiết bị công nghiệp chuyển về kỹ thuật.",
        scope=(
            "company:SN;branch:all;role:cskh;customer_group:b2b;"
            "product:industrial;transaction_scope:tier1_internal_routing"
        ),
    )
    p_wrong_role = _passage(
        "PAS-SALES",
        "Báo giá thiết bị bảo hành",
        "Chứng từ bảo hành thiết bị công nghiệp cho bộ phận kinh doanh.",
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b;"
            "product:industrial;transaction_scope:warranty_intake_docs"
        ),
    )
    assert scope_matches_filter(p_match.scope, query_scope) is False
    res = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(
            query="Chứng từ bảo hành thiết bị công nghiệp",
            scope_filter=query_scope,
            top_k=5,
        ),
        [p_sibling, p_match, p_wrong_role],
    )
    ids = [p.passage_id for p in res]
    assert "PAS-SALES" not in ids
    assert ids[:2] == ["PAS-MATCH", "PAS-SIBLING"]
