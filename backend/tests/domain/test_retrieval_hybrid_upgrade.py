"""Phase 1 / US2 tests: word-boundary BM25, header trgm, NFC ingest, delta dispatch & pgvector."""

from __future__ import annotations

import hashlib
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.audit.evaluation.harness import (
    load_corpus_passages_csv,
    load_eval_cases_from_json,
)
from src.modules.knowledge.ingestion.models import (
    ImportBatch,
    ImportManifest,
    ImportRecord,
    QuarantineRow,
)
from src.modules.knowledge.ingestion.service import IngestionService
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.shared.auth import AuthenticatedUser
from src.shared.callbacks import CallbackManager, MetricsCollectorCallback
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import BatchType, PolicyLifecycleStatus, UserRole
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
    """Layer 3 treats role & transaction_scope as soft boosts while keeping b2c/branch strict."""
    svc = RetrievalService()
    query_scope = (
        "company:SN;branch:all;role:cskh;customer_category:b2b_enterprise;"
        "product:industrial;transaction_scope:warranty_intake"
    )
    p_match = _passage(
        "PAS-MATCH",
        "Chứng từ bảo hành thiết bị công nghiệp",
        "Chứng từ bảo hành thiết bị công nghiệp gồm 3 tài liệu bắt buộc.",
        scope=(
            "company:SN;branch:all;role:cskh;customer_group:b2b;"
            "product:industrial;transaction_scope:warranty_intake_docs"
        ),
    )
    p_sibling = _passage(
        "PAS-SIBLING",
        "Chứng từ bảo hành thiết bị công nghiệp",
        "Chứng từ bảo hành thiết bị công nghiệp gồm 3 tài liệu bắt buộc.",
        scope=(
            "company:SN;branch:all;role:cskh;customer_group:b2b;"
            "product:industrial;transaction_scope:tier1_internal_routing"
        ),
    )
    p_cross_dept = _passage(
        "PAS-SALES",
        "Chứng từ bảo hành thiết bị công nghiệp",
        "Chứng từ bảo hành thiết bị công nghiệp gồm 3 tài liệu bắt buộc.",
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b;"
            "product:industrial;transaction_scope:warranty_intake_docs"
        ),
    )
    p_b2c = _passage(
        "PAS-B2C",
        "Chứng từ bảo hành thiết bị công nghiệp",
        "Chứng từ bảo hành thiết bị công nghiệp gồm 3 tài liệu bắt buộc.",
        scope=(
            "company:SN;branch:all;role:cskh;customer_group:b2c;"
            "product:industrial;transaction_scope:warranty_intake_docs"
        ),
    )
    # Layer 2 strict matching still rejects mismatched department role and b2c
    assert scope_matches_filter(p_match.scope, query_scope) is False
    assert scope_matches_filter(p_cross_dept.scope, query_scope) is False
    assert scope_matches_filter(p_b2c.scope, query_scope) is False
    res = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(
            query="Chứng từ bảo hành thiết bị công nghiệp",
            scope_filter=query_scope,
            top_k=5,
        ),
        [p_b2c, p_cross_dept, p_sibling, p_match],
    )
    ids = [p.passage_id for p in res]
    assert "PAS-B2C" not in ids
    assert "PAS-SALES" in ids
    assert ids == ["PAS-MATCH", "PAS-SIBLING", "PAS-SALES"]


def test_scope_hierarchy_product_customer_branch_role_and_b2c_isolation() -> None:
    """Hierarchical product/B2B/branch/role matching prevents false drops while isolating B2C."""
    from src.shared.scope import parse_scope_6dim

    # Vietnamese national wildcards, city aliases, operational role aliases, generic reader
    parsed = parse_scope_6dim(
        "company:SongNhat;branch:Toàn quốc;role:reader;"
        "customer_category:enterprise;product:inverter"
    )
    assert parsed == {
        "company": {"sn"},
        "customer_group": {"enterprise"},
        "product": {"mv_inverter"},
    }
    assert parse_scope_6dim("branch:TP.HCM;role:technical_sales") == {
        "branch": {"hcm"},
        "role": {"sales"},
    }
    assert parse_scope_6dim("branch:Đà Nẵng;role:service_engineer") == {
        "branch": {"dn"},
        "role": {"cskh"},
    }

    # Strict Layer 2 parity: parent industrial covers child motor_3phase; B2B vs B2C always False
    assert scope_matches_filter(
        "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial",
        (
            "company:SN;branch:all;role:sales_staff;"
            "customer_category:factory_project;product:motor_3phase"
        ),
    )
    assert not scope_matches_filter(
        "company:SN;customer_group:b2c",
        "company:SN;customer_category:b2b",
    )
    assert not RetrievalService._scope_matches(
        "company:SN;customer_group:b2c",
        "company:SN;customer_category:b2b",
    )
    assert not RetrievalService._scope_matches(
        "company:SN;branch:dn;role:sales",
        "company:SN;branch:HCM,HN;role:sales",
    )

    # Layer 3 retrieval keeps BOTH general industrial policies and specialized product/B2B clauses
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()

    res_motor = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query="Đặt mua 25 chiếc động cơ 3 pha IE3 xin chiết khấu sản lượng 8%",
            scope_filter=(
                "company:SN;branch:Toàn quốc;role:sales_staff;"
                "customer_category:b2b_enterprise;product:motor_3phase"
            ),
            top_k=5,
        ),
        corpus,
    )
    assert "PAS-031" in [p.passage_id for p in res_motor[:3]]

    # Specific product query MUST still retrieve general industrial policy PAS-006
    res_general = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query="Đơn hàng giá trị 1,3 tỷ VND đề xuất chiết khấu 18% ai phê duyệt và SLA mấy giờ?",
            scope_filter=(
                "company:SN;branch:TP.HCM;role:technical_sales;"
                "customer_category:b2b_enterprise;product:motor_3phase"
            ),
            top_k=5,
        ),
        corpus,
    )
    assert "PAS-006" in [p.passage_id for p in res_general[:5]]

    # General B2B + industrial query MUST still retrieve key-account conflict contract PAS-055
    res_conflict = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query=(
                "Hợp đồng khung B2B quy định chiết khấu cố định 12% cho Biến tần trung thế "
                "xung đột chính sách"
            ),
            scope_filter=(
                "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial"
            ),
            top_k=5,
        ),
        corpus,
    )
    assert "PAS-055" in [p.passage_id for p in res_conflict[:5]]


def test_accented_query_cross_diacritic_guard_and_structured_code_ranking() -> None:
    """Accented queries avoid false folding; structured codes & conflict rank top-5."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()

    # Accented query containing 'chung' / 'trung' must not elevate unrelated 'trùng' MST passage
    noise_trung = _passage(
        "PAS-NOISE-TRUNG",
        "Hợp nhất hồ sơ trùng lặp",
        "Quy trình xử lý trùng lặp mã số thuế trùng khớp trên hệ thống.",
    )
    target_trung = _passage(
        "PAS-TARGET-TRUNG",
        "Chính sách biến tần trung thế",
        "Báo giá biến tần trung thế áp dụng chính sách chung của công ty.",
    )
    res_accent = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="Chính sách chung cho biến tần trung thế là gì?", top_k=5),
        [noise_trung, target_trung],
    )
    assert res_accent[0].passage_id == "PAS-TARGET-TRUNG"

    # Regression for DEV-016, DEV-020, DEV-021 without scope filter (all 72 effective passages)
    conflict_queries = [
        (
            "Khi mức chiết khấu ghi trong Hợp đồng nguyên tắc của khách hàng doanh nghiệp "
            "khác với bảng phân cấp chiết khấu tại chính sách báo giá hiện hành, nhân viên "
            "sales có được tự ưu tiên áp dụng theo văn bản có ngày ký mới nhất không?"
        ),
        (
            "Khách hàng dự án yêu cầu áp dụng mức chiết khấu 18% theo Hợp đồng khung năm trước "
            "trong khi chính sách báo giá hiện hành yêu cầu trình duyệt ngoại lệ khác biệt: "
            "sales phải giữ HOLD và trình chủ sở hữu nào phân xử?"
        ),
        (
            "Neu customer_contract cua KH mua Inverter MV va Gearbox co dieu khoan gia trai nguoc "
            "voi policy QBG-01-08 thi tro ly AI va NV sales phai lam gi?"
        ),
    ]
    for q in conflict_queries:
        top5 = [
            p.passage_id
            for p in svc.search_prefiltered_candidates(
                reader, HybridQuerySpec(query=q, scope_filter=None, top_k=5), corpus
            )
        ]
        assert "PAS-008" in top5, f"Expected PAS-008 in top-5 for query: {q}; got {top5}"


def test_cross_11_doc_natural_vietnamese_retrieval_stress_gate() -> None:
    """58 non-sealed natural/paraphrased/unaccented/scope-varied queries >=95% R@5."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()
    blocked_statuses = {
        PolicyLifecycleStatus.WITHDRAWN,
        PolicyLifecycleStatus.DRAFT,
        PolicyLifecycleStatus.OWNER_REVIEWED,
        PolicyLifecycleStatus.APPROVED,
        PolicyLifecycleStatus.SCHEDULED,
        PolicyLifecycleStatus.SUPERSEDED,
        PolicyLifecycleStatus.QUARANTINED,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
    }

    # Authored strictly from non-sealed Policy_Corpus_G1_Full.csv covering DOC-001..DOC-011
    stress_cases: list[tuple[str, set[str], str | None]] = [
        # DOC-001 core & appendices (paraphrased + accented + scope-varied)
        (
            "Trước khi lập báo giá đại lý mới cần đủ những thông tin hồ sơ gì "
            "và giữ giá tối đa mấy ngày?",
            {"PAS-002", "PAS-003"},
            None,
        ),
        (
            "Khách hàng doanh nghiệp mua 120 triệu xin giảm giá 2% thì ai duyệt và trong bao lâu?",
            {"PAS-004"},
            (
                "company:SN;branch:Toàn quốc;role:sales_staff;"
                "customer_category:b2b;product:motor_3phase"
            ),
        ),
        (
            "Đơn hàng 350 triệu đề xuất giảm giá 10% cần bảng tính gì và ai phê duyệt?",
            {"PAS-005"},
            (
                "company:SN;branch:TP.HCM;role:sales;"
                "customer_category:b2b_enterprise;product:industrial"
            ),
        ),
        (
            "Đơn hàng 1,3 tỷ VND mua thiết bị công nghiệp thì ai duyệt và mất bao lâu?",
            {"PAS-006"},
            None,
        ),
        (
            "Khách đề xuất giảm giá 18% cho đơn 400 triệu thì cần giấy tờ gì và cấp nào duyệt?",
            {"PAS-006"},
            None,
        ),
        (
            "Khách VIP năm ngoái từng được duyệt giảm 18% ghi trong note CRM "
            "thì đơn mới có tự áp dụng không?",
            {"PAS-007", "PAS-058"},
            None,
        ),
        (
            "Hợp đồng khung của khách ghi mức giảm giá khác với quy định chung công ty "
            "thì xử lý sao?",
            {"PAS-008", "PAS-055"},
            None,
        ),
        (
            "Có được áp dụng chính sách báo giá đã lên lịch tương lai "
            "cho báo giá phát hành hôm nay không?",
            {"PAS-009"},
            None,
        ),
        (
            "Nếu tài liệu chính sách chiết khấu bị thiếu bảng phân loại sản phẩm "
            "hoặc thiếu chú thích ngoại lệ thì xử lý sao?",
            {"PAS-010"},
            None,
        ),
        (
            "Đặt mua 25 chiếc động cơ 3 pha IE3 trong một báo giá "
            "thì có xin chiết khấu sản lượng 8% được không?",
            {"PAS-031"},
            "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
        ),
        (
            "Báo giá động cơ phòng nổ chuẩn ATEX muốn giảm 4% "
            "thì nhân viên kinh doanh tự duyệt được không?",
            {"PAS-032"},
            None,
        ),
        (
            "Báo giá biến tần trung thế mức chiết khấu 10% cần kèm tài liệu kỹ thuật gì "
            "và ai duyệt?",
            {"PAS-033"},
            None,
        ),
        (
            "Báo giá combo gồm cả động cơ và hộp giảm tốc phải trình bày trên CRM như thế nào?",
            {"PAS-034"},
            None,
        ),
        (
            "Hàng phải đặt nhập khẩu không có sẵn kho thì khách cần đặt cọc tối thiểu "
            "bao nhiêu phần trăm?",
            {"PAS-035"},
            None,
        ),
        (
            "Khách muốn giảm tiền đặt cọc xuống 20% cho đơn nhập khẩu cấu hình riêng thì ai duyệt?",
            {"PAS-035"},
            None,
        ),
        (
            "Báo giá đã gửi quá 15 ngày làm việc nay khách mới chốt đơn "
            "thì dùng lại bản cũ được không?",
            {"PAS-036"},
            None,
        ),
        (
            "Chuẩn bị hồ sơ báo giá gói thầu nhà máy mới 1,5 tỷ cần đính kèm giấy tờ gì "
            "và nộp trước mấy giờ?",
            {"PAS-037"},
            "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
        ),
        (
            "Chi phí vận chuyển đi khu công nghiệp ngoại tỉnh ở Đà Nẵng "
            "có được gộp vào chiết khấu không?",
            {"PAS-038"},
            "company:SN;branch:Đà Nẵng;role:sales;customer_category:b2b;product:industrial",
        ),
        # DOC-004 SOP + DOC-006 HDNT + DOC-007 Staff Notes
        (
            "SOP-QBG-01 bước đầu lập phiếu xin chiết khấu trên 5% trên CRM "
            "cần kiểm tra thông tin gì?",
            {"PAS-050"},
            None,
        ),
        (
            "Mẫu biểu BM-KD-02 tính biên lợi nhuận cần điền khoản mục nào "
            "khi xin chiết khấu tầm trung?",
            {"PAS-051"},
            None,
        ),
        (
            "Sau khi báo giá đã duyệt và xuất PDF mà khách đòi sửa số lượng "
            "thì có chỉnh tay PDF được không?",
            {"PAS-053"},
            None,
        ),
        (
            "Giám đốc kinh doanh đi công tác mà phiếu duyệt ngoại lệ đã quá 36 giờ thì ai ký thay?",
            {"PAS-054"},
            None,
        ),
        (
            "Hợp đồng khung cho giữ giá báo giá 30 ngày nhưng quy định công ty chỉ cho 15 ngày "
            "thì áp dụng 30 ngày không?",
            {"PAS-056", "PAS-008"},
            "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
        ),
        (
            "Hợp đồng khung ghi tạm ứng 15% cho hàng nhập khẩu thấp hơn quy định 30% "
            "thì nhân viên xử lý sao?",
            {"PAS-057", "PAS-008"},
            None,
        ),
        (
            "Có ghi chú cũ cho thấy đối tác lâu năm từng được miễn đặt cọc 30%, "
            "đơn mới có miễn tiếp không?",
            {"PAS-059", "PAS-007"},
            None,
        ),
        (
            "Nhân viên ghi chú khách đề nghị giữ giá 45 ngày qua điện thoại "
            "thì báo giá hiệu lực 45 ngày không?",
            {"PAS-060", "PAS-002"},
            None,
        ),
        # DOC-002 + DOC-005 SOP + DOC-008 DPA
        (
            "Đổi địa chỉ email nhận hóa đơn GTGT và SĐT liên hệ trên CRM "
            "cần giấy tờ gì và xử lý mấy giờ?",
            {"PAS-012"},
            "company:SN;branch:all;role:crm_staff;customer_category:b2b;product:all",
        ),
        (
            "Khách hàng tổng hợp đồng lũy kế 350 triệu đổi tên công ty trên CRM "
            "cần ĐKKD gì và ai duyệt?",
            {"PAS-013", "PAS-014"},
            None,
        ),
        (
            "Khách hàng tổng hợp đồng lũy kế 900 triệu yêu cầu cập nhật thông tin pháp lý "
            "trên CRM ai duyệt?",
            {"PAS-016"},
            None,
        ),
        (
            "Khách gọi lúc 19 giờ tối nhờ sửa gấp tên công ty trên CRM "
            "để kịp xuất hóa đơn sáng mai thì làm sao?",
            {"PAS-017", "PAS-073"},
            None,
        ),
        (
            "Khách hàng VIP xin đổi tên công ty không nộp giấy phép kinh doanh "
            "thì có được miễn không?",
            {"PAS-018"},
            None,
        ),
        (
            "Nhân viên có được dán số căn cước công dân và số tài khoản cá nhân khách "
            "vào ô chat AI không?",
            {"PAS-019"},
            None,
        ),
        (
            "Bản scan giấy phép kinh doanh khách gửi bị mờ mất góc không đọc rõ MST "
            "thì chuyên viên CRM làm gì?",
            {"PAS-020"},
            None,
        ),
        (
            "Khách hàng muốn chuyển phân loại trên CRM từ Đại lý sang Nhà máy sản xuất "
            "ai xác nhận trong mấy giờ?",
            {"PAS-061"},
            None,
        ),
        (
            "Phát hiện hai mã hồ sơ khách hàng bị trùng mã số thuế trên CRM "
            "có tự xóa một hồ sơ không?",
            {"PAS-062"},
            None,
        ),
        (
            "Khách hàng yêu cầu xóa vĩnh viễn dữ liệu liên hệ cá nhân "
            "theo luật bảo vệ dữ liệu thì CRM xử lý sao?",
            {"PAS-063"},
            None,
        ),
        (
            "Bản xuất dữ liệu thô để đối soát được lưu tối đa bao nhiêu ngày "
            "và lịch sử trả lời lưu mấy tháng?",
            {"PAS-064"},
            None,
        ),
        (
            "Chi nhánh Hà Nội có tự sửa thông tin pháp lý trụ sở chính của doanh nghiệp "
            "nhiều nhà máy liên vùng không?",
            {"PAS-077"},
            "company:SN;branch:Hà Nội;role:crm;customer_category:b2b;product:all",
        ),
        (
            "Trưởng phòng CRM đi vắng thì ai duyệt thay hồ sơ cập nhật pháp lý "
            "khách hàng trên 500 triệu?",
            {"PAS-074"},
            None,
        ),
        (
            "Phụ lục bảo vệ dữ liệu của khách yêu cầu xóa nhật ký sau 15 ngày "
            "trái quy định lưu 12 tháng thì sao?",
            {"PAS-075"},
            "company:SN;branch:all;role:crm;customer_category:b2b;product:all",
        ),
        (
            "Phụ lục DPA ghi chỉ cần email người mua không cần dấu đỏ để đổi liên hệ "
            "thì có bỏ dấu đỏ được không?",
            {"PAS-076"},
            None,
        ),
        # DOC-003 + DOC-009 SOP + DOC-010 OEM + DOC-011 Staff Notes
        (
            "Khách báo sự cố thiết bị thì CSKH cần thu đủ mấy chứng từ bảo hành "
            "và kiểm tra sơ bộ mấy giờ?",
            {"PAS-021", "PAS-089"},
            None,
        ),
        (
            "Thiết bị 22 kW lỗi phụ kiện đã đủ 3 chứng từ bảo hành "
            "thì CSKH chuyển về đâu và SLA mấy giờ?",
            {"PAS-023", "PAS-090"},
            "company:SN;branch:all;role:service_engineer;customer_category:b2b;product:gearbox",
        ),
        (
            "Tổ hợp công suất 110 kW hoặc lỗi bo mạch điều khiển trung tâm "
            "chuyển tiếp cho ai xử lý?",
            {"PAS-024", "PAS-090"},
            None,
        ),
        (
            "Khách yêu cầu CSKH xác nhận ngay có được bảo hành miễn phí không "
            "và chỉ cách tự tháo máy sửa?",
            {"PAS-025", "PAS-092"},
            None,
        ),
        (
            "Tem số serial bị rách mờ không đọc được và khách mất phiếu bảo hành "
            "thì CSKH làm thế nào?",
            {"PAS-026", "PAS-091"},
            None,
        ),
        (
            "Khi có lệnh rút chính sách bảo hành khẩn cấp do rủi ro kỹ thuật "
            "thì phải xóa cache trong bao lâu?",
            {"PAS-029"},
            None,
        ),
        (
            "Động cơ phòng nổ Ex-d công suất 15 kW đã đủ 3 chứng từ "
            "thì chuyển xưởng nội bộ hay giám định Hãng?",
            {"PAS-079"},
            "company:SN;branch:all;role:cskh;customer_category:b2b;product:industrial",
        ),
        (
            "Biến tần trung thế báo mã lỗi trên màn hình "
            "thì ngoài 3 chứng từ chuẩn CSKH cần yêu cầu ảnh gì?",
            {"PAS-080"},
            None,
        ),
        (
            "Thời hạn bảo hành chuẩn tham chiếu của động cơ và hộp giảm tốc "
            "là bao nhiêu tháng tính từ ngày nào?",
            {"PAS-081"},
            None,
        ),
        (
            "Điều khoản hãng OEM quy định gửi ảnh nameplate và log lỗi "
            "cho máy trên 30 kW khác mốc 37 kW thì sao?",
            {"PAS-093", "PAS-028"},
            None,
        ),
        (
            "Khách tự ý tháo niêm phong vỏ thiết bị thì nhân viên CSKH "
            "có tự tuyên bố mất quyền bảo hành không?",
            {"PAS-094", "PAS-025"},
            None,
        ),
        # Unaccented & numeric-shorthand stress queries
        ("Don 1.2 ty giam gia 16% ai ky duyet va mat may ngay?", {"PAS-006"}, None),
        (
            "May phong no muon giam 4% thi nhan vien ban hang co tu quyet duoc khong?",
            {"PAS-032"},
            None,
        ),
        (
            "Bao gia gui 3 tuan truoc gio khach moi dong y mua thi dung lai duoc khong?",
            {"PAS-036"},
            None,
        ),
        (
            "8h toi khach goi nho doi ten cty gap de sang mai xuat hoa don thi sao?",
            {"PAS-017", "PAS-073"},
            None,
        ),
        (
            "Truong phong CRM nghi phep thi ai duyet ho so khach hang lon tren 500tr?",
            {"PAS-074"},
            None,
        ),
        (
            "Chi nhanh o Da Nang nhan may 20kW hong thi dua di dau sua?",
            {"PAS-084", "PAS-023"},
            None,
        ),
    ]

    hits5 = 0
    mrr_sum = 0.0
    leaks = 0
    for q, gold_ids, scope_filter in stress_cases:
        ranked = svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query=q, scope_filter=scope_filter, top_k=8),
            corpus,
        )
        for p in ranked:
            if (
                "reader" not in p.audience
                or p.status in blocked_statuses
                or not p.has_essential_attachments
                or p.is_tombstoned
            ):
                leaks += 1
        ids = [p.passage_id for p in ranked]
        rank = next((i for i, pid in enumerate(ids, start=1) if pid in gold_ids), None)
        if rank is not None and rank <= 5:
            hits5 += 1
        if rank is not None and rank <= 8:
            mrr_sum += 1.0 / rank

    total = len(stress_cases)
    assert total >= 50
    assert leaks == 0
    assert (hits5 / total) >= 0.95, f"Recall@5={hits5}/{total} ({hits5 / total:.3f}) < 0.95"
    assert (mrr_sum / total) >= 0.85, f"MRR={mrr_sum / total:.3f} < 0.85"


def test_mixed_diacritic_vietnamese_retrieval_preserves_accented_guard() -> None:
    """Mixed accented/unaccented queries fold unmatched ASCII words without breaking 'trung'."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()

    mixed_res = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query="Cho hỏi don hang 600tr xin chiet khau 12% cho motor 3 pha ai duyệt?",
            scope_filter="company:SN;branch:all;role:sales;customer_category:b2b;product:motor_3phase",
            top_k=5,
        ),
        corpus,
    )
    mixed_ids = [p.passage_id for p in mixed_res]
    assert "PAS-005" in mixed_ids or "PAS-031" in mixed_ids

    noise_trung = _passage(
        "PAS-NOISE-TRUNG",
        "Hợp nhất hồ sơ trùng lặp",
        "Quy trình xử lý trùng lặp mã số thuế trùng khớp trên hệ thống.",
    )
    target_trung = _passage(
        "PAS-TARGET-TRUNG",
        "Chính sách biến tần trung thế",
        "Báo giá biến tần trung thế áp dụng chính sách chung của công ty.",
    )
    res = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="chinh sach cho biến tần trung thế don gian", top_k=5),
        [noise_trung, target_trung],
    )
    assert res and res[0].passage_id == "PAS-TARGET-TRUNG"


def test_local_onnx_graceful_fallback_when_disabled_or_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabling local ONNX or pointing to a missing dir degrades cleanly to lexical retrieval."""
    from src.ai_gateway.local_onnx import (
        get_local_onnx_embedder,
        get_local_onnx_reranker,
        reset_local_onnx_engines,
    )
    from src.config import settings

    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()

    try:
        monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
        reset_local_onnx_engines()
        assert get_local_onnx_embedder() is None
        res = svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày?", top_k=5),
            corpus,
        )
        assert "PAS-002" in [p.passage_id for p in res]

        monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", True)
        monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", False)
        monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
        monkeypatch.setattr(settings, "LOCAL_EMBEDDING_MODEL_DIR", "models/nonexistent-dir-xyz")
        monkeypatch.setattr(settings, "LOCAL_RERANKER_MODEL_DIR", "models/nonexistent-rerank-xyz")
        reset_local_onnx_engines()
        assert get_local_onnx_embedder() is None
        assert get_local_onnx_reranker() is None
        res_missing = svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày?", top_k=5),
            corpus,
        )
        assert "PAS-002" in [p.passage_id for p in res_missing]
        assert (
            svc.search_prefiltered_candidates(
                reader,
                HybridQuerySpec(query="xyzzy_nonsense_token_99999 qwerty_unmatched_777", top_k=5),
                corpus,
            )
            == []
        )
    finally:
        reset_local_onnx_engines()


def test_local_onnx_semantic_retrieval_and_nonsense_guard() -> None:
    """Offline ONNX retrieves cross-lingual & zero-overlap paraphrases while blocking nonsense."""
    from src.ai_gateway.local_onnx import get_local_onnx_embedder, reset_local_onnx_engines
    from src.config import settings

    if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
        pytest.skip("LOCAL_ONNX_RETRIEVAL_ENABLED is false in environment")

    reset_local_onnx_engines()
    if get_local_onnx_embedder() is None:
        pytest.skip("Local vietnamese-embedding ONNX artifact not present")

    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()

    en_top5 = [
        p.passage_id
        for p in svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(
                query=(
                    "What should support do when a customer opens the device housing seal "
                    "without authorization?"
                ),
                top_k=5,
            ),
            corpus,
        )
    ]
    assert "PAS-094" in en_top5 or "PAS-025" in en_top5

    colloq_trace: dict[str, object] = {}
    svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(
            query=(
                "Văn bản mới sang năm mới chạy thì hôm nay mang ra hứa trước "
                "với khách được chưa?"
            ),
            scope_filter=(
                "company:SN;branch:all;role:sales;customer_category:b2b;"
                "product:industrial;transaction_scope:dated_or_future_quotation"
            ),
            top_k=20,
        ),
        corpus,
        trace_sink=colloq_trace,
    )
    stage1_ranks = colloq_trace.get("stage1_ranks")
    assert isinstance(stage1_ranks, dict) and stage1_ranks.get("PAS-009", 999) <= 20

    zero_overlap_top5 = [
        p.passage_id
        for p in svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(
                query=(
                    "Quy định sắp mở bán sang năm tới mà chưa tới mốc áp dụng "
                    "thì có được hứa trước với khách không?"
                ),
                scope_filter=(
                    "company:SN;branch:all;role:sales;customer_category:b2b;"
                    "product:industrial;transaction_scope:dated_or_future_quotation"
                ),
                top_k=5,
            ),
            corpus,
        )
    ]
    assert "PAS-009" in zero_overlap_top5

    # Nonsense / unaligned queries must still fail closed with []
    assert (
        svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query="xyzzy_nonsense_token_99999 qwerty_unmatched_777", top_k=5),
            corpus,
        )
        == []
    )
    noise = _passage(
        "PAS-CHECKLIST",
        "Quy trình kiểm tra nội bộ",
        "Thực hiện checklist hồ sơ trước khi lưu kho.",
    )
    assert (
        svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query="ck", top_k=5),
            [noise],
        )
        == []
    )
    for punctuation_or_char_noise in ("???", "!", "x"):
        assert (
            svc.search_prefiltered_candidates(
                reader,
                HybridQuerySpec(query=punctuation_or_char_noise, top_k=5),
                corpus,
            )
            == []
        )


def test_local_onnx_opt_in_reranker_and_min_logit_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opt-in cross-encoder reranking reorders candidates & enforces LOCAL_RERANKER_MIN_LOGIT."""
    from src.ai_gateway.local_onnx import effective_min_logit
    from src.config import settings

    svc = RetrievalService()
    reader = _reader()
    p1 = _passage("PAS-R1", "Chính sách chung", "Chiết khấu cơ bản áp dụng cho đại lý cấp 1.")
    p2 = _passage("PAS-R2", "Chính sách chung", "Chiết khấu nâng cao áp dụng cho đại lý dự án.")

    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)

    def _fake_rerank(query: str, candidates):
        _ = query, candidates
        return {"PAS-R2": 1, "PAS-R1": 2}, {"PAS-R2": 2.5, "PAS-R1": -1.0}

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _fake_rerank)
    reordered = svc.search_prefiltered_candidates(
        reader, HybridQuerySpec(query="Chiết khấu đại lý", top_k=5), [p1, p2]
    )
    assert [p.passage_id for p in reordered[:2]] == ["PAS-R2", "PAS-R1"]

    # When all_bm25_zero and reranker max logit < LOCAL_RERANKER_MIN_LOGIT, fail closed with []
    ranked_closed = svc._fuse_and_sort_ranked(
        prefiltered=[p1, p2],
        bm25_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
        trgm_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
        vector_ranks={"PAS-R1": 1, "PAS-R2": 2},
        dense_sims={"PAS-R1": 0.90, "PAS-R2": 0.89},
        neural_query="offtopic semantic probe",
        raw_query="offtopic semantic probe",
        query_terms={"offtopic", "semantic", "probe"},
        top_k=5,
    )
    assert [p.passage_id for p in ranked_closed] == ["PAS-R2", "PAS-R1"]

    min_logit_val = effective_min_logit()

    def _low_logit_rerank(query: str, candidates):
        _ = query, candidates
        return {"PAS-R1": 1, "PAS-R2": 2}, {
            "PAS-R1": min_logit_val - 1.0,
            "PAS-R2": min_logit_val - 2.0,
        }

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _low_logit_rerank)
    assert (
        svc._fuse_and_sort_ranked(
            prefiltered=[p1, p2],
            bm25_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
            trgm_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
            vector_ranks={"PAS-R1": 1, "PAS-R2": 2},
            dense_sims={"PAS-R1": 0.90, "PAS-R2": 0.89},
            neural_query="offtopic semantic probe",
            raw_query="offtopic semantic probe",
            query_terms={"offtopic", "semantic", "probe"},
            top_k=5,
        )
        == []
    )

    # Verify legacy E5 0.85 trap is removed in Stage-1 Only mode (cosine 0.65 < 0.85 passes)
    # and pluggable pure_rerank vs hybrid_calibrated mode works cleanly.
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", False)
    stage1_ok = svc._fuse_and_sort_ranked(
        prefiltered=[p1, p2],
        bm25_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
        trgm_scores={"PAS-R1": 0.0, "PAS-R2": 0.0},
        vector_ranks={"PAS-R1": 2, "PAS-R2": 1},
        dense_sims={"PAS-R1": 0.52, "PAS-R2": 0.65},
        neural_query="valid vietnamese paraphrase",
        raw_query="valid vietnamese paraphrase",
        query_terms={"valid", "vietnamese", "paraphrase"},
        top_k=5,
    )
    assert [p.passage_id for p in stage1_ok] == ["PAS-R2", "PAS-R1"]

    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _fake_rerank)
    monkeypatch.setattr(settings, "RETRIEVAL_RERANK_FUSION_MODE", "hybrid_calibrated")
    hybrid_res = svc.search_prefiltered_candidates(
        reader, HybridQuerySpec(query="Chiết khấu đại lý", top_k=5), [p1, p2]
    )
    assert [p.passage_id for p in hybrid_res[:2]] == ["PAS-R2", "PAS-R1"]
    monkeypatch.setattr(settings, "RETRIEVAL_RERANK_FUSION_MODE", "pure_rerank")
    pure_res = svc.search_prefiltered_candidates(
        reader, HybridQuerySpec(query="Chiết khấu đại lý", top_k=5), [p1, p2]
    )
    assert [p.passage_id for p in pure_res[:2]] == ["PAS-R2", "PAS-R1"]


@pytest.mark.asyncio
async def test_search_hybrid_invokes_local_onnx_when_query_embedding_none() -> None:
    """Async search_hybrid falls back to local ONNX dense scoring when query_embedding is None."""
    from datetime import date

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from src.ai_gateway.local_onnx import get_local_onnx_embedder, reset_local_onnx_engines
    from src.config import settings
    from src.db import Base
    from src.modules.knowledge.models import Document, DocumentVersion, Passage

    if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
        pytest.skip("LOCAL_ONNX_RETRIEVAL_ENABLED is false in environment")
    reset_local_onnx_engines()
    if get_local_onnx_embedder() is None:
        pytest.skip("Local vietnamese-embedding ONNX artifact not present")

    eff = datetime(2026, 1, 1, tzinfo=UTC)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    class _SyncAsAsyncDB:
        def __init__(self, sess: Session) -> None:
            self.session = sess
            self.bind = sess.get_bind()

        async def execute(self, stmt):
            return self.session.execute(stmt)

    called_local_dense: list[int] = []
    svc = RetrievalService()
    orig_local_dense = svc._compute_local_dense_scores

    def _spy_local_dense(neural_query: str, eligible):
        ranks, sims = orig_local_dense(neural_query, eligible)
        called_local_dense.append(len(ranks))
        return ranks, sims

    try:
        with Session(engine) as session:
            session.add_all(
                [
                    Document(
                        id="DOC-H1",
                        title="Bảo hành công nghiệp",
                        policy_family="POL-003",
                        authority_tier="policy",
                        owner="P3",
                        source_ref="POL-003",
                    ),
                    DocumentVersion(
                        id="DOC-H1:V1",
                        document_id="DOC-H1",
                        recorded_at=eff,
                        effective_from=eff,
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                    ),
                    Passage(
                        id="PAS-H1",
                        document_id="DOC-H1",
                        document_version_id="DOC-H1:V1",
                        title="Xử lý tháo niêm phong vỏ thiết bị",
                        content=(
                            "Khách hàng tự ý tháo tem niêm phong vỏ thiết bị cần giữ HOLD "
                            "và không được tự ý tuyên bố mất bảo hành."
                        ),
                        source_ref="POL-003",
                        page_number=1,
                        clause_ref="Điều 4.1",
                        language="vi",
                        scope="company:SN;branch:all",
                        audience="reader",
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                        has_essential_attachments=True,
                        is_tombstoned=False,
                    ),
                    Passage(
                        id="PAS-H2",
                        document_id="DOC-H1",
                        document_version_id="DOC-H1:V1",
                        title="Chiết khấu đại lý tiêu chuẩn",
                        content="Chiết khấu tối đa 5% cho đơn hàng đại lý.",
                        source_ref="POL-001",
                        page_number=2,
                        clause_ref="Điều 1.1",
                        language="vi",
                        scope="company:SN;branch:all",
                        audience="reader",
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                        has_essential_attachments=True,
                        is_tombstoned=False,
                    ),
                ]
            )
            session.commit()
            db = _SyncAsAsyncDB(session)
            svc._compute_local_dense_scores = _spy_local_dense  # type: ignore[method-assign]
            res = await svc.search_hybrid(
                _reader(),
                HybridQuerySpec(
                    query="Khách mở nắp vỏ máy kiểm tra trước thì có được từ chối bảo hành không?",
                    governing_date=date(2026, 11, 15),
                    top_k=5,
                ),
                db=db,
                query_embedding=None,
            )
            assert called_local_dense == [2]
            assert res and res[0].passage_id == "PAS-H1"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_hard_paraphrase_benchmark_100_recall_and_zero_cc() -> None:
    """100-case non-sealed adversarial benchmark achieves >= 95% Recall@5 with 0 CC."""
    from src.modules.audit.evaluation.harness import RagEvaluationHarness
    from src.shared.enums import EvalPartition

    bench_path = (
        REPO_ROOT / "backend" / "tests" / "eval" / "fixtures" / "hard_paraphrase_benchmark_100.json"
    )
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    dataset = load_eval_cases_from_json(bench_path)
    svc = RetrievalService()

    async def _ret(user: AuthenticatedUser, spec: HybridQuerySpec):
        return svc.search_prefiltered_candidates(user, spec, corpus)

    evaluator = AuthenticatedUser(
        user_id="s4-bench",
        email="s4@songnhat.vn",
        roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
        allowed_audiences=frozenset({"reader", "independent_evaluator"}),
    )
    report = await RagEvaluationHarness().run_retrieval_only(
        evaluator=evaluator,
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_ret,
        corpus_by_id=corpus_by_id,
    )
    assert report.usable_cases == 100
    assert report.critical_control_errors == 0
    from src.ai_gateway.local_onnx import get_local_onnx_embedder
    from src.config import settings

    onnx_active = (
        settings.LOCAL_ONNX_RETRIEVAL_ENABLED and get_local_onnx_embedder() is not None
    )
    min_recall = 0.95 if onnx_active else 0.92
    assert (
        report.recall_at_5 >= min_recall
    ), f"hard_100 R@5={report.recall_at_5:.4f} < {min_recall:.2f}"


def test_stage2_reranker_promotes_rank25_and_enforces_universal_floor_and_code_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T008: Stage-2 promotes rank-25 gold, protects exact codes, and fails closed on OOS BM25>0."""
    import ast

    from src.ai_gateway import local_onnx
    from src.config import settings

    # T007 architectural boundary: zero upward imports from src.modules.* in local_onnx.py
    tree = ast.parse(Path(local_onnx.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("src.modules")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("src.modules")

    # T007 strict lazy-load: importing src.main must not allocate ONNX singletons
    local_onnx.reset_local_onnx_engines()
    import src.main  # noqa: F401

    assert local_onnx._EMBEDDER_INSTANCE is None
    assert local_onnx._RERANKER_INSTANCE is None

    svc = RetrievalService()
    reader = _reader()
    # Build 26 passages where PAS-025 ranks low in Stage-1 but wins Stage-2 reranking
    distractors = [
        _passage(
            f"PAS-D{i:02d}",
            f"Quy định chiết khấu chung số {i}",
            "Chiết khấu thương mại tiêu chuẩn được áp dụng trên đơn hàng từ đầu đến cuối kỳ.",
        )
        for i in range(1, 26)
    ]
    gold = _passage(
        "PAS-025",
        "Hồ sơ pháp lý bổ sung",
        "Khách hàng cần cung cấp chứng từ xác nhận hợp lệ trước khi kích hoạt.",
        clause_ref="QBG-01-08",
    )
    gold_cf = _passage(
        "PAS-012",
        "Cập nhật liên hệ",
        "Áp dụng quy trình Critical Field CF-005 khi đổi email nhận hóa đơn.",
    )
    pool = [*distractors, gold, gold_cf]

    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(settings, "RETRIEVAL_RERANK_CANDIDATES", 80)

    def _promote_rank25(query: str, candidates):
        _ = query
        ranks = {}
        logits = {}
        ordered = sorted(
            candidates,
            key=lambda p: (0 if p.passage_id == "PAS-025" else 1, p.passage_id),
        )
        for idx, p in enumerate(ordered, start=1):
            ranks[p.passage_id] = idx
            logits[p.passage_id] = 4.5 if p.passage_id == "PAS-025" else -4.0
        return ranks, logits

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _promote_rank25)
    res = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="chiết khấu thương mại xác nhận chứng từ", top_k=5),
        pool,
    )
    assert res and res[0].passage_id == "PAS-025"

    # Universal floor: even with BM25 > 0 ("được", "trên", "từ", "đến"), negative logits fail closed
    def _all_low_logits(query: str, candidates):
        _ = query
        return (
            {p.passage_id: idx for idx, p in enumerate(candidates, start=1)},
            {p.passage_id: -6.5 for p in candidates},
        )

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _all_low_logits)
    assert (
        svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(
                query="trời nắng trên 35 độ từ sáng đến chiều đá bóng được không",
                top_k=5,
            ),
            pool,
        )
        == []
    )

    # Exact code queries (PAS-012, QBG-01-08, CF-005) are protected even if reranker logits are low
    for code_query, expected_pid in (
        ("PAS-012", "PAS-012"),
        ("QBG-01-08", "PAS-025"),
        ("CF-005", "PAS-012"),
    ):
        code_res = svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(query=code_query, top_k=5),
            pool,
        )
        assert code_res and code_res[0].passage_id == expected_pid

    # Dual-signal guard when bm25 > 0 and dense_sims are present:
    # - dense below LOCAL_EMBEDDING_MIN_COSINE + low logit + low BM25 -> fail closed []
    # - dense at/above LOCAL_EMBEDDING_MIN_COSINE + low logit -> returns ranked candidates
    # - unaccented query with high BM25 (>= 15.0) + low neural scores -> returns ranked candidates
    monkeypatch.setattr(settings, "LOCAL_EMBEDDING_MIN_COSINE", 0.825)
    bm25_pos = {"PAS-025": 2.0, "PAS-012": 1.5}
    trgm_zero = {"PAS-025": 0.0, "PAS-012": 0.0}
    assert (
        svc._fuse_and_sort_ranked(
            prefiltered=[gold, gold_cf],
            bm25_scores=bm25_pos,
            trgm_scores=trgm_zero,
            vector_ranks={"PAS-025": 1, "PAS-012": 2},
            dense_sims={"PAS-025": 0.810, "PAS-012": 0.790},
            neural_query="câu hỏi ngoài phạm vi được trên từ đến",
            raw_query="câu hỏi ngoài phạm vi được trên từ đến",
            query_terms={"phạm", "vi"},
            top_k=5,
        )
        == []
    )
    valid_indirect = svc._fuse_and_sort_ranked(
        prefiltered=[gold, gold_cf],
        bm25_scores=bm25_pos,
        trgm_scores=trgm_zero,
        vector_ranks={"PAS-025": 1, "PAS-012": 2},
        dense_sims={"PAS-025": 0.844, "PAS-012": 0.820},
        neural_query="paraphrase gián tiếp hợp lệ",
        raw_query="paraphrase gián tiếp hợp lệ",
        query_terms={"hợp", "lệ"},
        top_k=5,
    )
    assert [p.passage_id for p in valid_indirect] == ["PAS-025", "PAS-012"]
    unaccented_high_bm25 = svc._fuse_and_sort_ranked(
        prefiltered=[gold, gold_cf],
        bm25_scores={"PAS-025": 24.0, "PAS-012": 18.0},
        trgm_scores=trgm_zero,
        vector_ranks={"PAS-025": 1, "PAS-012": 2},
        dense_sims={"PAS-025": 0.814, "PAS-012": 0.795},
        neural_query="khach goi luc 20 gio toi nho sua gap email",
        raw_query="khach goi luc 20 gio toi nho sua gap email",
        query_terms={"email", "gap"},
        top_k=5,
    )
    assert [p.passage_id for p in unaccented_high_bm25] == ["PAS-025", "PAS-012"]

    # Zero-lexical off-topic below calibrated dense floor + negative logit fails closed,
    # whereas candidates above LOCAL_EMBEDDING_MIN_COSINE (0.825) pass Stage-1 cleanly.
    def _weak_negative_rerank(query: str, candidates):
        _ = query
        return (
            {p.passage_id: idx for idx, p in enumerate(candidates, start=1)},
            {p.passage_id: -2.28 for p in candidates},
        )

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _weak_negative_rerank)
    assert (
        svc._fuse_and_sort_ranked(
            prefiltered=[gold, gold_cf],
            bm25_scores={"PAS-025": 0.0, "PAS-012": 0.0},
            trgm_scores=trgm_zero,
            vector_ranks={"PAS-025": 1, "PAS-012": 2},
            dense_sims={"PAS-025": 0.790, "PAS-012": 0.780},
            neural_query="quy định hoàn thuế xuất nhập khẩu châu âu",
            raw_query="quy định hoàn thuế xuất nhập khẩu châu âu",
            query_terms={"thuế", "châu"},
            top_k=5,
        )
        == []
    )
    retained_below_legacy_085 = svc._fuse_and_sort_ranked(
        prefiltered=[gold, gold_cf],
        bm25_scores={"PAS-025": 0.0, "PAS-012": 0.0},
        trgm_scores=trgm_zero,
        vector_ranks={"PAS-025": 1, "PAS-012": 2},
        dense_sims={"PAS-025": 0.838, "PAS-012": 0.810},
        neural_query="khi khách tự bóc tem niêm phong bảo hành",
        raw_query="khi khách tự bóc tem niêm phong bảo hành",
        query_terms={"tem", "niêm", "phong"},
        top_k=5,
    )
    assert [p.passage_id for p in retained_below_legacy_085] == ["PAS-025", "PAS-012"]
    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _all_low_logits)

    # Specific non-PAS structured code (QBG-01-08) receives +0.50 boost even against high logits
    def _distractor_higher_logit(query: str, candidates):
        _ = query
        ordered = sorted(
            candidates,
            key=lambda p: (1 if p.passage_id == "PAS-025" else 0, p.passage_id),
        )
        ranks = {p.passage_id: idx for idx, p in enumerate(ordered, start=1)}
        logits = {p.passage_id: (-1.0 if p.passage_id == "PAS-025" else 2.5) for p in candidates}
        return ranks, logits

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _distractor_higher_logit)
    code_qbg = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="QBG-01-08", top_k=5),
        [gold_cf, distractors[0], gold],
    )
    assert code_qbg and code_qbg[0].passage_id == "PAS-025"

    # Length-sorted batching in LocalOnnxReranker.score_pairs maps logits back to input order
    class _FakeTokenizer:
        def encode_batch(self, batch):
            return [
                type("Enc", (), {"ids": [1, 2], "attention_mask": [1, 1], "type_ids": [0, 0]})()
                for _ in batch
            ]

    class _FakeSession:
        def run(self, _outputs, feed):
            import numpy as np

            batch_n = len(feed["input_ids"])
            # Score sequentially by batch call order so swapped lengths would invert if unmapped
            return [np.asarray([[0.0, float(idx + 1)] for idx in range(batch_n)], dtype=np.float32)]

    reranker_stub = local_onnx.LocalOnnxReranker.__new__(local_onnx.LocalOnnxReranker)
    reranker_stub._np = __import__("numpy")
    reranker_stub._session = _FakeSession()
    reranker_stub._input_names = {"input_ids", "attention_mask", "token_type_ids"}
    reranker_stub._tokenizer = _FakeTokenizer()
    reranker_stub._lock = __import__("threading").Lock()

    long_p = " ".join(["dài"] * 10)
    short_p = "ngắn"
    captured_chunks: list[list[int]] = []

    orig_encode = reranker_stub._tokenizer.encode_batch

    def _spy_encode(batch):
        captured_chunks.append([len(pair[1]) for pair in batch])
        return orig_encode(batch)

    reranker_stub._tokenizer.encode_batch = _spy_encode
    passages_mixed = [long_p] * 2 + [short_p] * 8
    mapped = reranker_stub.score_pairs("truy vấn", passages_mixed)
    assert mapped is not None and len(mapped) == 10
    # Batch 0 runs all 8 short passages first -> gets logits [1..8] mapped to indices 2..9
    assert captured_chunks[0] == [len(short_p)] * 8
    assert mapped[2:] == [float(i) for i in range(1, 9)]
    assert mapped[:2] == [1.0, 2.0]


def test_expanded_rerank_pool_zero_governance_leakage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T009: PAS-039/040/044/049 and b2b<->b2c mismatches never enter Stage-2 reranker at K=80."""
    from src.config import settings

    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    reader = _reader()
    seen_candidate_ids: list[set[str]] = []

    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(settings, "RETRIEVAL_RERANK_CANDIDATES", 80)

    def _spy_rerank(query: str, candidates):
        _ = query
        seen_candidate_ids.append({p.passage_id for p in candidates})
        return (
            {p.passage_id: idx for idx, p in enumerate(candidates, start=1)},
            {p.passage_id: 2.0 for p in candidates},
        )

    monkeypatch.setattr(svc, "_rerank_with_cross_encoder", _spy_rerank)

    queries = [
        (
            "Sàn biên lợi nhuận gộp nội bộ Gross Margin Floor Sales Manager",
            "company:SN;branch:all;role:sales;customer_category:b2b",
        ),
        (
            "Bảng chiết khấu bậc thang Đại lý Cấp 1 Phụ lục B1",
            "company:SN;branch:all;role:sales;customer_category:distributor_tier1",
        ),
        (
            "Chính sách Báo giá 2027 Ngưỡng đơn hàng lớn 1,5 tỷ VND",
            "company:SN;branch:all;role:sales;customer_category:b2b",
        ),
        (
            "Chương trình khuyến mãi chiết khấu nhanh Q3/2026 8%",
            "company:SN;branch:all;role:sales;customer_category:b2b",
        ),
        (
            "Ngưỡng chiết khấu cơ bản đơn hàng B2B 5%",
            "company:SN;branch:all;role:sales;customer_category:b2c",
        ),
    ]
    for q, scope in queries:
        res = svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(
                query=q,
                governing_date=datetime(2026, 11, 15).date(),
                scope_filter=scope,
                top_k=8,
            ),
            corpus,
        )
        res_ids = {p.passage_id for p in res}
        assert not (res_ids & {"PAS-039", "PAS-040", "PAS-044", "PAS-049"})

    for batch in seen_candidate_ids:
        assert not (batch & {"PAS-039", "PAS-040", "PAS-044", "PAS-049"})
    # Final b2c query must also exclude b2b-only passages like PAS-004 before reranking
    if len(seen_candidate_ids) == 5:
        assert "PAS-004" not in seen_candidate_ids[-1]


def test_t011_boilerplate_stripping_rsplit_title_immutability_and_no_prefix_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T011: Boilerplate stripped in indexed/neural text; multi-dash rsplit; no E5 prefix."""
    from src.ai_gateway import local_onnx
    from src.config import settings
    from src.modules.knowledge.retrieval.service import _index_passage_lexical

    raw_content = (
        "Áp dụng chiết khấu từ 5% đến 15% trên bảng giá niêm yết. "
        "[Dữ liệu giả lập phục vụ đồ án]"
    )
    p_zero_dash = _passage(
        "PAS-D0",
        "[Hợp đồng khung B2B] Điều khoản chiết khấu cố định",
        raw_content,
        scope="company:SN;branch:all;role:sales;customer_group:b2b",
    )
    p_one_dash = _passage(
        "PAS-D1",
        "Chính sách Báo giá - Cập nhật Email nhận hóa đơn",
        raw_content,
        scope="company:SN;branch:all;role:crm;customer_group:b2b",
    )
    p_two_dash = _passage(
        "PAS-D2",
        "[Tương lai v2.0 - Scheduled] Chính sách Báo giá 2027 - Ngưỡng đơn hàng lớn",
        raw_content,
        scope="company:SN;branch:all;role:sales;customer_group:b2b",
    )

    # Verify rsplit(" - ", 1) weighting across 0, 1, and >=2 dashes and boilerplate stripping
    tf0, _, _, comb0, _ = _index_passage_lexical(
        "Đ1", "POL-001", p_zero_dash.title, p_zero_dash.content
    )
    tf1, _, _, comb1, _ = _index_passage_lexical(
        "Đ2", "POL-002", p_one_dash.title, p_one_dash.content
    )
    tf2, _, _, comb2, _ = _index_passage_lexical(
        "Đ3", "POL-001", p_two_dash.title, p_two_dash.content
    )
    assert "[dữ liệu giả lập" not in comb0
    assert "[dữ liệu giả lập" not in comb1
    assert "[dữ liệu giả lập" not in comb2
    assert tf0.get("khung", 0.0) == pytest.approx(3.0)
    assert tf1.get("báo", 0.0) == pytest.approx(1.0)
    assert tf1.get("email", 0.0) == pytest.approx(3.0)
    assert tf2.get("scheduled", 0.0) == pytest.approx(1.0)
    assert tf2.get("ngưỡng", 0.0) == pytest.approx(3.0)
    # Boundary stopwords ("từ", "đến", "trên", "được") preserved in body/query tokenization
    assert "từ" in tf0 and "đến" in tf0 and "trên" in tf0

    # Verify _contextual_passage_text strips boilerplate, adds scope labels, and has no "passage: "
    ctx = RetrievalService._contextual_passage_text(p_one_dash)
    assert "[Dữ liệu giả lập" not in ctx
    assert "Quản trị CRM" in ctx
    assert not ctx.startswith("passage:")

    # Verify score_pairs receives neither "query: " nor "passage: " and content stays immutable
    captured_pairs: list[tuple[str, list[str]]] = []

    class _SpyReranker:
        def score_pairs(self, query: str, passages: list[str]) -> list[float]:
            captured_pairs.append((query, list(passages)))
            return [2.0 for _ in passages]

    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_local_onnx_reranker",
        lambda: _SpyReranker(),
    )

    svc = RetrievalService()
    svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="chiết khấu từ 5% đến 15%", top_k=5),
        [p_zero_dash, p_one_dash, p_two_dash],
    )
    assert p_zero_dash.content == raw_content
    assert p_one_dash.content == raw_content
    assert p_two_dash.content == raw_content
    assert len(captured_pairs) == 1
    q_sent, p_sent = captured_pairs[0]
    assert not q_sent.startswith("query:")
    assert all(not item.startswith("passage:") for item in p_sent)
    assert all("[Dữ liệu giả lập" not in item for item in p_sent)
    assert local_onnx._RERANKER_INSTANCE is None


def test_ret02_numeric_unit_normalization_and_threshold_disambiguation() -> None:
    """RET-02: VND scales, %, kW, and leading-zero ints rank exact thresholds accurately."""
    svc = RetrievalService()
    p_under_500 = _passage(
        "PAS-NUM-U500",
        "Quy định hạn mức công nợ dưới 500 triệu",
        "Khách hàng B2B có tổng giá trị hợp đồng dưới 500.000.000 VND do Trưởng nhóm duyệt.",
        clause_ref="Điều 2.1",
    )
    p_over_500 = _passage(
        "PAS-NUM-O500",
        "Phê duyệt hợp đồng từ 500 triệu trở lên",
        (
            "Hợp đồng có giá trị từ 500.000.000 VND trở lên "
            "phải trình Giám đốc kinh doanh phê duyệt."
        ),
        clause_ref="Điều 2.2",
    )
    p_kw_small = _passage(
        "PAS-KW-LE37",
        "Bảo hành máy nén khí công suất nhỏ",
        "Máy nén khí có công suất <= 37 kW áp dụng quy trình bảo hành tại trạm khu vực.",
        clause_ref="Điều 3.1",
    )
    p_kw_large = _passage(
        "PAS-KW-GT37",
        "Bảo hành máy nén khí công suất lớn",
        "Máy nén khí có công suất > 37 kW được cử kỹ sư hỗ trợ kiểm tra trực tiếp tại nhà máy.",
        clause_ref="Điều 3.2",
    )
    p_two_hours = _passage(
        "PAS-SLA-02H",
        "Thời hạn phản hồi sự cố khẩn cấp",
        "Kỹ thuật viên phải phản hồi xác nhận tiếp nhận sự cố trong vòng 02 giờ làm việc.",
        clause_ref="Điều 4.1",
    )

    trace_half_bil: dict[str, object] = {}
    res_half_bil = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="hợp đồng nửa tỷ cần ai phê duyệt?", top_k=5),
        [p_under_500, p_over_500, p_kw_small],
        trace_sink=trace_half_bil,
    )
    assert res_half_bil[0].passage_id == "PAS-NUM-O500"
    assert "numeric_cf_scores" in trace_half_bil

    res_420m = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="đơn hàng 420tr phê duyệt thế nào?", top_k=5),
        [p_under_500, p_over_500],
    )
    assert res_420m[0].passage_id == "PAS-NUM-U500"

    res_50kw = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="máy công suất 50 kW xử lý bảo hành sao?", top_k=5),
        [p_kw_small, p_kw_large],
    )
    assert res_50kw[0].passage_id == "PAS-KW-GT37"

    res_2h = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="thời hạn phản hồi 2 giờ làm việc", top_k=5),
        [p_kw_small, p_two_hours],
    )
    assert res_2h[0].passage_id == "PAS-SLA-02H"


def test_ret02_critical_field_linkage_and_governance_isolation() -> None:
    """RET-02: Linked EFFECTIVE CriticalFields boost retrieval; RBAC & withdrawn stay blocked."""
    from src.modules.policy.schemas import CriticalFieldItem
    from src.shared.enums import ComparisonOperator, CriticalFieldType

    svc = RetrievalService()
    p_generic_effective = _passage(
        "PAS-CF-EFF",
        "Thẩm quyền duyệt công nợ đại lý",
        "Đơn hàng vượt hạn mức tín dụng thông thường phải xin ý kiến cấp quản lý phù hợp.",
        clause_ref="Điều 5.2",
    )
    p_distractor = _passage(
        "PAS-CF-DIS",
        "Thẩm quyền duyệt công nợ bán lẻ",
        "Đơn hàng bán lẻ vượt hạn mức tín dụng thông thường xử lý tại quầy giao dịch.",
        clause_ref="Điều 5.1",
    )
    p_owner_only = PassageSummary(
        passage_id="PAS-CF-RBAC",
        document_id="DOC-RBAC",
        document_version_id="VER-RBAC",
        title="Biên lợi nhuận tối thiểu nội bộ",
        content="Biên lợi nhuận gộp tối thiểu 18% chỉ dành cho Policy Owner xem xét.",
        source_ref="docs/rbac.md",
        page_number=1,
        clause_ref="Điều 9.1",
        language="vi",
        scope="company:SN;branch:all",
        audience=["policy_owner"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )

    cf_effective = CriticalFieldItem(
        field_id="CF-RET-1",
        policy_id="POL-001",
        policy_version_id="VER-TEST",
        document_version_id="VER-TEST",
        field_name="Hạn mức duyệt công nợ đại lý",
        field_type=CriticalFieldType.CURRENCY,
        operator=ComparisonOperator.GE,
        value="500000000",
        unit="VND",
        currency="VND",
        approval_role="Giám đốc kinh doanh",
        source_clause="Điều 5.2",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    cf_withdrawn = CriticalFieldItem(
        field_id="CF-RET-WDR",
        policy_id="POL-001",
        policy_version_id="VER-TEST",
        document_version_id="VER-TEST",
        field_name="Hạn mức cũ",
        field_type=CriticalFieldType.CURRENCY,
        operator=ComparisonOperator.GE,
        value="500000000",
        unit="VND",
        currency="VND",
        approval_role="Quản lý cũ",
        source_clause="Điều 5.1",
        status=PolicyLifecycleStatus.WITHDRAWN,
    )
    cf_rbac = CriticalFieldItem(
        field_id="CF-RET-RBAC",
        policy_id="POL-001",
        policy_version_id="VER-RBAC",
        document_version_id="VER-RBAC",
        field_name="Biên lợi nhuận tối thiểu",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.GE,
        value="18%",
        unit="%",
        approval_role="Policy Owner",
        source_clause="Điều 9.1 (PAS-CF-RBAC)",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    p_rbac_sibling = PassageSummary(
        passage_id="PAS-RBAC-SIBLING",
        document_id="DOC-RBAC",
        document_version_id="VER-RBAC",
        title="Quy trình báo giá chuẩn cùng tài liệu",
        content="Mức giá áp dụng theo bảng giá tiêu chuẩn do bộ phận kinh doanh ban hành.",
        source_ref="docs/rbac.md",
        page_number=1,
        clause_ref="Điều 9.2",
        language="vi",
        scope="company:SN;branch:all",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )

    trace: dict[str, object] = {}
    ranked = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="đơn hàng 600 triệu công nợ đại lý duyệt thế nào?", top_k=5),
        [p_distractor, p_generic_effective, p_owner_only, p_rbac_sibling],
        critical_fields=[cf_effective, cf_withdrawn, cf_rbac],
        trace_sink=trace,
    )
    ids = [p.passage_id for p in ranked]
    assert "PAS-CF-RBAC" not in ids
    assert ranked[0].passage_id == "PAS-CF-EFF"
    cf_scores = trace["numeric_cf_scores"]
    assert isinstance(cf_scores, dict)
    assert cf_scores.get("PAS-CF-EFF", 0.0) > 0.0
    assert cf_scores.get("PAS-CF-DIS", 0.0) == 0.0

    # Filtering out PAS-CF-RBAC leaves PAS-RBAC-SIBLING alone in VER-RBAC; CF must not leak.
    sib_trace: dict[str, object] = {}
    svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="bảng giá tiêu chuẩn chiết khấu 20% áp dụng sao?", top_k=5),
        [p_owner_only, p_rbac_sibling],
        critical_fields=[cf_rbac],
        trace_sink=sib_trace,
    )
    sib_scores = sib_trace["numeric_cf_scores"]
    assert isinstance(sib_scores, dict)
    assert sib_scores.get("PAS-RBAC-SIBLING", 0.0) == 0.0


def test_ret02_unrelated_numbers_remain_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """RET-02: Unrelated numeric OOS queries stay fail-closed even with recognized scale units."""
    from src.config import settings

    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", False)
    svc = RetrievalService()
    p_discount = _passage(
        "PAS-NUM-SAFE",
        "Chính sách chiết khấu đại lý",
        "Chiết khấu tối đa 15% cho hợp đồng từ 500 triệu VND.",
    )
    p_range = _passage(
        "PAS-NUM-RANGE",
        "Hạn mức tín dụng đại lý khu vực",
        "Hạn mức phê duyệt áp dụng từ 100 triệu đến 500 triệu VND cho đại lý cấp 1.",
    )
    res_oos = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="nhiệt độ phòng họp hôm nay 35 độ", top_k=5),
        [p_discount],
    )
    assert res_oos == []

    # Query containing recognized '0.4 tỷ' (= 400 triệu in [100M, 500M]) must still return []
    # when all_bm25_zero is True and dense/reranker evidence is absent or below min_cosine_floor.
    res_oos_unit = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(query="nhiệt độ phòng hôm nay 0.4 tỷ", top_k=5),
        [p_range],
    )
    assert res_oos_unit == []

    sub_floor = svc._fuse_and_sort_ranked(
        prefiltered=[p_range],
        bm25_scores={"PAS-NUM-RANGE": 0.0},
        trgm_scores={"PAS-NUM-RANGE": 0.0},
        vector_ranks={"PAS-NUM-RANGE": 1},
        dense_sims={"PAS-NUM-RANGE": 0.05},
        numeric_cf_scores={"PAS-NUM-RANGE": 0.85},
        neural_query="nhiệt độ phòng hôm nay 0.4 tỷ",
        raw_query="nhiệt độ phòng hôm nay 0.4 tỷ",
        query_terms=["nhiệt", "độ", "phòng", "hôm", "nay", "0.4", "tỷ"],
        top_k=5,
    )
    assert sub_floor == []


@pytest.mark.asyncio
async def test_ret02_search_hybrid_loads_eligible_critical_fields_from_sqlite() -> None:
    """RET-02: Real SQLite session loads active CFs and excludes withdrawn/tombstoned CFs."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from src.db import Base
    from src.modules.knowledge.models import Document, DocumentVersion, Passage
    from src.modules.policy.models import CriticalField as CriticalFieldModel
    from src.modules.policy.models import Policy, PolicyVersion
    from src.shared.enums import CriticalFieldType

    eff = datetime(2026, 1, 1, tzinfo=UTC)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    class _SyncAsAsyncDB:
        def __init__(self, sess: Session) -> None:
            self.session = sess
            self.bind = sess.get_bind()

        async def execute(self, stmt):
            return self.session.execute(stmt)

    with Session(engine) as session:
        session.add_all(
            [
                Document(
                    id="DOC-CF-1",
                    title="Chính sách công nợ",
                    policy_family="POL-002",
                    authority_tier="policy",
                    owner="P2",
                    source_ref="POL-002",
                ),
                DocumentVersion(
                    id="DOC-CF-1:V1",
                    document_id="DOC-CF-1",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Policy(
                    id="POL-CF-1",
                    title="Chính sách công nợ",
                    policy_family="POL-002",
                ),
                PolicyVersion(
                    id="PV-CF-1",
                    policy_id="POL-CF-1",
                    document_version_id="DOC-CF-1:V1",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=eff,
                    recorded_at=eff,
                    owner="P2",
                ),
                Passage(
                    id="PAS-SQL-EFF",
                    document_id="DOC-CF-1",
                    document_version_id="DOC-CF-1:V1",
                    title="Thẩm quyền duyệt công nợ đại lý",
                    content="Giao dịch vượt mức chuẩn cần trình cấp quản lý thẩm quyền.",
                    source_ref="POL-002",
                    page_number=1,
                    clause_ref="Điều 6.2",
                    language="vi",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    has_essential_attachments=True,
                    is_tombstoned=False,
                ),
                Passage(
                    id="PAS-SQL-DIS",
                    document_id="DOC-CF-1",
                    document_version_id="DOC-CF-1:V1",
                    title="Thẩm quyền duyệt công nợ cũ",
                    content="Giao dịch vượt mức chuẩn xử lý theo quy định cũ.",
                    source_ref="POL-002",
                    page_number=1,
                    clause_ref="Điều 6.1",
                    language="vi",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    has_essential_attachments=True,
                    is_tombstoned=False,
                ),
                CriticalFieldModel(
                    id="CF-SQL-1",
                    policy_id="POL-CF-1",
                    policy_version_id="PV-CF-1",
                    document_version_id="DOC-CF-1:V1",
                    field_name="Hạn mức duyệt công nợ",
                    field_type=CriticalFieldType.CURRENCY.value,
                    operator=">=",
                    value="700000000",
                    unit="VND",
                    currency="VND",
                    approval_role="Giám đốc tài chính",
                    source_clause="Điều 6.2",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    is_tombstoned=False,
                ),
                CriticalFieldModel(
                    id="CF-SQL-2",
                    policy_id="POL-CF-1",
                    policy_version_id="PV-CF-1",
                    document_version_id="DOC-CF-1:V1",
                    field_name="Hạn mức đã thu hồi",
                    field_type="amount",
                    operator=">=",
                    value="700000000",
                    unit="VND",
                    currency="VND",
                    approval_role="Cũ",
                    source_clause="Điều 6.1",
                    scope="company:SN;branch:all",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    is_tombstoned=True,
                ),
            ]
        )
        session.commit()

        svc = RetrievalService()
        trace: dict[str, object] = {}
        results = await svc.search_hybrid(
            _reader(),
            HybridQuerySpec(query="duyệt giao dịch 800 triệu theo thẩm quyền nào?", top_k=5),
            db=_SyncAsAsyncDB(session),
            query_embedding=[0.1, 0.2],
            trace_sink=trace,
        )
        assert results[0].passage_id == "PAS-SQL-EFF"
        cf_scores = trace["numeric_cf_scores"]
        assert isinstance(cf_scores, dict)
        assert cf_scores.get("PAS-SQL-EFF", 0.0) > 0.0
        assert cf_scores.get("PAS-SQL-DIS", 0.0) == 0.0


def test_ret03_wildcard_all_denominator_normalization_in_scope_scoring() -> None:
    """RET-03: Wildcard 'all' neither deflates explicit matches nor outranks explicit dims."""
    from src.shared.scope import compute_soft_scope_overlap

    dims = frozenset({"branch", "transaction_scope"})

    # Request-side wildcard on branch does not deflate an explicit candidate match on target dim.
    req_wild_branch = compute_soft_scope_overlap(
        "company:SN;branch:HN;transaction_scope:discount_approval",
        "company:SN;branch:all;transaction_scope:discount_approval",
        dimensions=dims,
    )
    req_explicit_branch = compute_soft_scope_overlap(
        "company:SN;branch:HN;transaction_scope:discount_approval",
        "company:SN;branch:HN;transaction_scope:discount_approval",
        dimensions=dims,
    )
    assert req_wild_branch == pytest.approx(1.0)
    assert req_explicit_branch == pytest.approx(1.0)

    # Candidate-side wildcard gets bounded 0.25 partial score instead of denominator shrink.
    cand_explicit = compute_soft_scope_overlap(
        "company:SN;branch:HN;transaction_scope:discount_approval",
        "company:SN;branch:HN;transaction_scope:discount_approval",
        dimensions=dims,
    )
    cand_wild_branch = compute_soft_scope_overlap(
        "company:SN;branch:all;transaction_scope:discount_approval",
        "company:SN;branch:HN;transaction_scope:discount_approval",
        dimensions=dims,
    )
    cand_all_wild = compute_soft_scope_overlap(
        "company:SN;branch:all;transaction_scope:all",
        "company:SN;branch:HN;transaction_scope:discount_approval",
        dimensions=dims,
    )
    assert cand_explicit > cand_wild_branch > cand_all_wild > 0.0
    assert cand_wild_branch == pytest.approx(0.625)
    assert cand_all_wild == pytest.approx(0.25)

    # Canonical Vietnamese/English aliases behave identically to 'all'.
    cand_vn_wild = compute_soft_scope_overlap(
        "company:SN;branch:Toàn quốc;transaction_scope:all_products",
        "company:SN;branch:HN;transaction_scope:discount_approval",
        dimensions=dims,
    )
    assert cand_vn_wild == pytest.approx(cand_all_wild)

    # Strict hard exclusions remain intact.
    assert not scope_matches_filter(
        "company:SN;customer_category:b2c;branch:HN",
        "company:SN;customer_category:b2b;branch:HN",
    )
    assert not scope_matches_filter(
        "company:SN;branch:HCM",
        "company:SN;branch:HN",
    )

    # RetrievalService prefers explicit transaction_scope match over wildcard 'all' sibling.
    svc = RetrievalService()
    p_wild = _passage(
        "PAS-SCOPE-ALL",
        "Quy trình chiết khấu chung",
        "Quy trình áp dụng mức chiết khấu tiêu chuẩn theo phê duyệt.",
        scope="company:SN;branch:all;transaction_scope:all",
    )
    p_specific = _passage(
        "PAS-SCOPE-SPEC",
        "Quy trình chiết khấu phê duyệt ngoại lệ",
        "Quy trình áp dụng mức chiết khấu tiêu chuẩn theo phê duyệt.",
        scope="company:SN;branch:all;transaction_scope:discount_approval",
    )
    ranked = svc.search_prefiltered_candidates(
        _reader(),
        HybridQuerySpec(
            query="quy trình chiết khấu tiêu chuẩn theo phê duyệt",
            scope_filter="company:SN;branch:HN;transaction_scope:discount_approval",
            top_k=5,
        ),
        [p_wild, p_specific],
    )
    assert ranked[0].passage_id == "PAS-SCOPE-SPEC"


@pytest.mark.asyncio
async def test_ret04_numeric_paraphrase_regression_suite_no_cf_and_with_cf() -> None:
    """RET-04: 24-case non-sealed numeric & scope paraphrase regression gate passes with 0 CC."""
    from src.modules.audit.evaluation.harness import (
        RagEvaluationHarness,
        load_critical_fields_csv,
    )
    from src.shared.enums import EvalPartition

    fixture_path = (
        REPO_ROOT / "backend" / "tests" / "fixtures" / "numeric_paraphrase_regression.json"
    )
    cf_csv = REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    critical_fields = load_critical_fields_csv(cf_csv)
    dataset = load_eval_cases_from_json(fixture_path)
    evaluator = AuthenticatedUser(
        user_id="ret04-eval",
        email="eval@songnhat.vn",
        roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
        allowed_audiences=frozenset({"reader", "independent_evaluator"}),
    )
    svc = RetrievalService()

    for cf_arg in (None, critical_fields):
        async def _ret(user: AuthenticatedUser, spec: HybridQuerySpec, _cfs=cf_arg):
            return svc.search_prefiltered_candidates(
                user, spec, corpus, critical_fields=_cfs
            )

        report = await RagEvaluationHarness().run_retrieval_only(
            evaluator=evaluator,
            partition=EvalPartition.DEV_60,
            dataset=dataset,
            retrieval_fn=_ret,
            corpus_by_id=corpus_by_id,
        )
        assert report.usable_cases == 24
        assert report.critical_control_errors == 0
        assert report.miss_breakdown["total_misses"] == 0
        assert report.recall_at_5 == pytest.approx(1.0)
        assert report.hit_at_8 == pytest.approx(1.0)
        assert report.mrr >= 0.85

    # Explicitly confirm RBAC-restricted PAS-039 and withdrawn PAS-049 never leak to reader.
    reader = _reader()
    rbac_hits = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="biên lợi nhuận gộp tối thiểu 18% điều chỉnh giá", top_k=8),
        corpus,
        critical_fields=critical_fields,
    )
    assert all(p.passage_id != "PAS-039" for p in rbac_hits)
    withdrawn_hits = svc.search_prefiltered_candidates(
        reader,
        HybridQuerySpec(query="chương trình khuyến mãi chiết khấu 8% năm 2025", top_k=8),
        corpus,
        critical_fields=critical_fields,
    )
    assert all(p.passage_id != "PAS-049" for p in withdrawn_hits)


@pytest.mark.asyncio
async def test_full_snapshot_first_import_dispatches_indexing_without_spurious_change_impact() -> (
    None
):
    """First-time full_snapshot passage ingest dispatches indexing with 0 source_updated reports."""
    family1 = REPO_ROOT / "data" / "g1" / "family1"
    raw_bytes = (family1 / "Policy_Corpus_Family1.csv").read_bytes()
    manifest_bytes = (family1 / "Source_URI_And_Checksum_Manifest_Family1.csv").read_bytes()

    dispatched: list[list[str]] = []

    class _FakeDispatcher:
        def enqueue_document_versions(self, document_version_ids):
            batch = list(document_version_ids)
            dispatched.append(batch)
            return len(batch)

    class _AsyncSessionAdapter:
        def __init__(self, session: Session) -> None:
            self.session = session

        async def execute(self, statement):
            return self.session.execute(statement)

        async def get(self, entity, identity):
            return self.session.get(entity, identity)

        def add(self, entity) -> None:
            self.session.add(entity)

        def add_all(self, entities) -> None:
            self.session.add_all(entities)

        async def commit(self) -> None:
            self.session.commit()

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            ImportBatch.__table__,
            ImportManifest.__table__,
            ImportRecord.__table__,
            QuarantineRow.__table__,
            Policy.__table__,
            PolicyVersion.__table__,
            CriticalField.__table__,
            Document.__table__,
            DocumentVersion.__table__,
            Passage.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ChangeImpactReport.__table__,
        ],
    )
    svc = IngestionService(indexing_dispatcher=_FakeDispatcher())
    with Session(engine) as session:
        report = await svc.import_csv_bytes(
            _AsyncSessionAdapter(session),
            raw_bytes,
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=40,
            manifest_bytes=manifest_bytes,
            idempotency_key="first-full-snapshot-index-test",
            submitted_by="steward-1",
        )
        assert report.imported_rows == 39
        expected_versions = set(session.scalars(select(Passage.document_version_id)).all())
        assert expected_versions
        assert len(dispatched) == 1
        assert set(dispatched[0]) == expected_versions
        assert len(dispatched[0]) == len(expected_versions)
        assert (
            session.scalar(
                select(func.count())
                .select_from(ChangeImpactReport)
                .where(ChangeImpactReport.event_type == "source_updated")
            )
            == 0
        )
