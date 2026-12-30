"""Regression & verification tests for CKPA-105 (G2-AC01, G2-AC03) [CKPA-105]."""

from __future__ import annotations

import asyncio
import json
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.answer.citation_ux import (
    assess_guidance_length,
    count_vietnamese_words,
    extract_citation_excerpt,
    normalize_vietnamese_nfc,
    trim_guidance_at_sentence_boundary,
)
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.audit.models import UsageCostMeter
from src.modules.audit.service import AuditService
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec, LLMGenerationRequest, LLMGenerationResult
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _user(user_id: str, role: UserRole, audience: str) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset({audience}),
    )


def _passage(
    pid: str,
    *,
    doc_ver: str = "DVER-001",
    audience: list[str] | None = None,
    status: PolicyLifecycleStatus = PolicyLifecycleStatus.EFFECTIVE,
    content: str = "Quy định chiết khấu tối đa 10% áp dụng tại Điều 2.1 cho khách hàng B2B.",
) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-001",
        document_version_id=doc_ver,
        title="Chính sách báo giá",
        content=content,
        source_ref="POL-001",
        page_number=1,
        clause_ref="Điều 2.1",
        language="vi",
        scope="company:SN;branch:all",
        audience=audience or ["reader"],
        status=status,
        has_essential_attachments=True,
        effective_from=datetime.now(VN_TZ) - timedelta(days=5),
        effective_to=None,
    )


class _StubAudit:
    async def check_monthly_quota(self, db: object | None = None, month_key: str | None = None):
        from src.shared.contracts import QuotaStatus

        _ = db, month_key
        return QuotaStatus(
            month_key="2026-12",
            packages_used=1,
            package_quota=1000,
            llm_calls_used=1,
            llm_call_quota=2000,
            allowed=True,
        )

    async def record_usage_meter(self, db: object | None = None, **kwargs: object) -> None:
        _ = db, kwargs

    async def record_audit_event(self, db: object | None = None, **kwargs: object) -> None:
        _ = db, kwargs


# ---------------------------------------------------------------------------
# 1. Vietnamese Unicode NFC & 100-250 word boundary tests (G2-AC01, VN 01)
# ---------------------------------------------------------------------------


def test_vietnamese_nfc_normalization_and_word_count_consistency() -> None:
    """NFD decomposed Vietnamese accents normalize to NFC and count identically."""
    nfc_text = "Chính sách chiết khấu tối đa 10% áp dụng cho khách hàng doanh nghiệp."
    nfd_text = unicodedata.normalize("NFD", nfc_text)
    with_zwsp = f"\ufeff{nfd_text}\u200b"

    assert nfc_text != nfd_text
    assert normalize_vietnamese_nfc(with_zwsp) == nfc_text
    assert count_vietnamese_words(with_zwsp) == count_vietnamese_words(nfc_text) == 14


def test_citation_excerpt_handles_short_in_range_and_long_multi_paragraph() -> None:
    """Verify <100, 100-250, and >250 word passages stay verbatim and sentence-bounded."""
    short = "Chiết khấu tối đa 5% do chuyên viên kinh doanh tự xác nhận."
    res_short = extract_citation_excerpt(short)
    assert res_short.status == "short_source"
    assert res_short.raw_excerpt == short
    assert res_short.raw_excerpt in short

    # 120 words in range
    s_10 = "Quy định chiết khấu tối đa 10.5% áp dụng tại Điều 2.1."
    in_range_src = " ".join([s_10] * 10)
    res_ok = extract_citation_excerpt(in_range_src)
    assert res_ok.status == "in_range"
    assert 100 <= res_ok.word_count <= 250
    assert res_ok.raw_excerpt in in_range_src

    # > 250 words multi-paragraph: must cut cleanly on sentence/paragraph boundary
    para_a = " ".join(
        ["Điều 2.1 quy định chiết khấu từ 5% đến 10.5% cần Quản lý bán hàng phê duyệt."] * 8
    )
    para_b = " ".join(
        ["Điều 2.2 quy định đơn hàng trên 1 tỷ đồng phải trình Giám đốc kinh doanh."] * 8
    )
    para_c = " ".join(
        ["Điều 2.3 nghiêm cấm tự ý cam kết giá khi thiếu Mã số thuế khách hàng."] * 8
    )
    long_src = f"{para_a}\n\n{para_b}\n\n{para_c}"
    res_long = extract_citation_excerpt(long_src)
    assert res_long.status == "truncated_at_boundary"
    assert 100 <= res_long.word_count <= 250
    assert res_long.raw_excerpt in long_src
    assert res_long.raw_excerpt.endswith(".")


def test_citation_excerpt_preserves_markdown_tables_and_lists() -> None:
    """Structured tables/lists exceeding max_words are never sliced mid-row."""
    table_rows = "\n".join(
        ["| Mức chiết khấu | Thẩm quyền | SLA |", "|---|---|---|"]
        + [f"| Mức {i}% | Quản lý vùng {i} | {i} giờ làm việc |" for i in range(1, 35)]
    )
    res_table = extract_citation_excerpt(table_rows)
    assert res_table.status == "single_block_over_limit"
    assert res_table.raw_excerpt == table_rows.strip()
    assert res_table.raw_excerpt in table_rows


def test_guidance_assessment_and_protected_token_trimming() -> None:
    """Guidance trimming respects sentence boundaries and never drops critical numbers."""
    assessment_ok = assess_guidance_length(" ".join(["Quy định nội bộ hợp lệ."] * 30))
    assert assessment_ok.status == "in_range"
    assert 100 <= assessment_ok.word_count <= 250

    long_guidance = (
        " ".join(["Quy định chiết khấu cơ bản 10% do Quản lý bán hàng duyệt trong 4 giờ."] * 10)
        + " "
        + " ".join(["Lưu ý bổ sung hồ sơ khách hàng doanh nghiệp đầy đủ trước khi gửi."] * 15)
    )
    trimmed, did_trim = trim_guidance_at_sentence_boundary(
        long_guidance, protected_tokens=("10", "4")
    )
    assert did_trim is True
    assert 100 <= count_vietnamese_words(trimmed) <= 250
    assert "10%" in trimmed
    assert "4 giờ" in trimmed

    # If protected token appears only at the tail beyond 250 words, refuse to trim silently
    tail_critical = (
        " ".join(["Hướng dẫn chung về quy trình bán hàng doanh nghiệp tại Song Nhật."] * 25)
        + " Ngưỡng đặc biệt 999999999 VND cần Tổng giám đốc duyệt."
    )
    kept, did_trim_tail = trim_guidance_at_sentence_boundary(
        tail_critical, protected_tokens=("999999999",)
    )
    assert did_trim_tail is False
    assert "999999999" in kept

    # Regression for PR #68 Major #1: numeric boundary (?<!\d)5(?!\d) must not match "15" or "250"
    boundary_text = (
        " ".join(["Quy trình xử lý hồ sơ trong 15 giờ tối đa 250 từ tiêu chuẩn."] * 24)
        + " Mức chiết khấu đặc biệt 5% chỉ áp dụng khi có xác nhận từ Giám đốc."
    )
    assert count_vietnamese_words(boundary_text) > 250
    assert "5%" not in " ".join(boundary_text.split()[:250])
    kept_boundary, did_trim_boundary = trim_guidance_at_sentence_boundary(
        boundary_text, protected_tokens=("5",)
    )
    assert did_trim_boundary is False
    assert "5%" in kept_boundary


# ---------------------------------------------------------------------------
# 2. Cache security isolation & KNW 04 withdrawal purge tests (G2-AC03)
# ---------------------------------------------------------------------------


async def test_retrieval_cache_enforces_rbac_isolation_and_knw04_withdrawal_purge() -> None:
    """Cache never crosses user/audience boundaries and purges withdrawn versions at once."""
    cache = PermissionScopedRetrievalCache(ttl_seconds=60.0)
    svc = RetrievalService(cache=cache)

    reader = _user("u-reader", UserRole.READER, "reader")
    owner = _user("u-owner", UserRole.POLICY_OWNER, "policy_owner")

    p_reader = _passage("PSG-R", doc_ver="DVER-001", audience=["reader", "policy_owner"])
    p_owner_only = _passage("PSG-O", doc_ver="DVER-002", audience=["policy_owner"])
    pool = [p_reader, p_owner_only]

    spec = HybridQuerySpec(
        query="chiết khấu 10%",
        applicable_version_ids=("DVER-001", "DVER-002"),
    )

    reader_res = svc.search_prefiltered_candidates(reader, spec, pool)
    assert [p.passage_id for p in reader_res] == ["PSG-R"]

    # Policy owner must NEVER receive reader's cached entry
    owner_res = svc.search_prefiltered_candidates(owner, spec, pool)
    assert {p.passage_id for p in owner_res} == {"PSG-R", "PSG-O"}

    # Another reader with same role still has isolated user_id key
    reader2 = _user("u-reader-2", UserRole.READER, "reader")
    assert cache.get(reader2, spec) is None

    # KNW 04 immediate withdrawal purge removes DVER-001 entry immediately
    purged = await cache.purge_policy_caches("PV-001", "DVER-001")
    assert purged >= 1
    assert cache.get(reader, spec) is None

    # Attempting to cache a purged/withdrawn document_version_id is blocked fail-closed
    _ = svc.search_prefiltered_candidates(reader, spec, [p_reader])
    assert cache.get(reader, spec) is None
    # Re-verify withdrawn passage object is rejected on prefilter & cache
    p_reader_withdrawn = _passage(
        "PSG-R",
        doc_ver="DVER-001",
        audience=["reader"],
        status=PolicyLifecycleStatus.WITHDRAWN,
    )
    assert svc.search_prefiltered_candidates(reader, spec, [p_reader_withdrawn]) == []


async def test_warm_cache_still_blocks_mid_flight_withdrawal_in_layer5() -> None:
    """Even with a warm Layer 3 cache hit, Layer 5 live DB check forces STALE (Worked Case 9)."""
    cache = PermissionScopedRetrievalCache(ttl_seconds=60.0)
    svc = RetrievalService(cache=cache)
    reader = _user("u-wc9", UserRole.READER, "reader")
    eff_passage = _passage("PSG-WC9", doc_ver="DVER-WC9", audience=["reader"])
    withdrawn_passage = _passage(
        "PSG-WC9",
        doc_ver="DVER-WC9",
        audience=["reader"],
        status=PolicyLifecycleStatus.WITHDRAWN,
    )

    class _CacheBackedPort:
        def __init__(self) -> None:
            self.live_withdrawn = False

        def compute_rrf_score(self, v, f, t=None, *, k=60) -> float:
            return svc.compute_rrf_score(v, f, t, k=k)

        async def search_hybrid(self, u, spec) -> list[PassageSummary]:
            return svc.search_prefiltered_candidates(u, spec, [eff_passage])

        async def fetch_authoritative_passages(self, u, pids, db=None) -> dict[str, PassageSummary]:
            _ = u, db
            target = withdrawn_passage if self.live_withdrawn else eff_passage
            return {target.passage_id: target} if target.passage_id in pids else {}

    class _LLM:
        async def generate(self, req: LLMGenerationRequest) -> LLMGenerationResult:
            _ = req
            guidance = " ".join(["Chiết khấu tối đa 10% do Quản lý bán hàng phê duyệt."] * 12)
            cit = AnswerCitation(
                document_id=eff_passage.document_id,
                document_version_id=eff_passage.document_version_id,
                passage_id=eff_passage.passage_id,
                title=eff_passage.title,
                page_number=1,
                clause_ref=eff_passage.clause_ref,
                quoted_text=eff_passage.content,
                evidence_url=f"/api/v1/knowledge/passages/{eff_passage.passage_id}",
            )
            return LLMGenerationResult(
                guidance_text=guidance,
                verbatim_quotes=(eff_passage.content,),
                citations=(cit,),
                input_tokens=100,
                output_tokens=150,
                llm_calls_used=1,
            )

    port = _CacheBackedPort()
    orch = AnswerOrchestratorService(
        retrieval_port=port,
        llm_generator=_LLM(),
        audit_meter=_StubAudit(),
    )
    cand = ApplicabilityCandidate(
        version_id="DVER-WC9",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime.now(VN_TZ) - timedelta(days=5),
        scope="company:SN",
    )
    cf = CriticalFieldItem(
        field_id="CF-WC9",
        policy_id="POL-001",
        policy_version_id="PV-WC9",
        document_version_id="DVER-WC9",
        field_name="max_discount_pct",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="10",
        unit="%",
        approval_role="QLBH",
        source_clause="Điều 2.1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )

    # First call warms Layer 3 cache
    ok_pkg, timings = await orch.execute_pipeline_with_timings(
        reader,
        AnswerQueryRequest(question="Chiết khấu 10%?", scope="company:SN;branch:all"),
        candidates=[cand],
        critical_fields=[cf],
    )
    assert ok_pkg.status == AnswerStatus.ANSWERED
    assert timings.total_ms >= 0.0
    assert orch.last_stage_timings == timings

    # Mid-flight withdrawal: cache hit still cannot bypass Layer 5 live DB verification
    port.live_withdrawn = True
    stale_pkg = await orch.execute_pipeline(
        reader,
        AnswerQueryRequest(question="Chiết khấu 10%?", scope="company:SN;branch:all"),
        candidates=[cand],
        critical_fields=[cf],
    )
    assert stale_pkg.status == AnswerStatus.STALE
    assert stale_pkg.citations == []
    assert stale_pkg.verbatim_quotes == []
    assert stale_pkg.critical_fields == []


# ---------------------------------------------------------------------------
# 3. AuditService single-query summarize_month_usage parity (OPS 06/02)
# ---------------------------------------------------------------------------


async def test_audit_summarize_month_usage_single_query_parity() -> None:
    """Consolidated single-SQL summarize_month_usage returns exact hold/error/token totals."""

    class _Adapter:
        def __init__(self, sess: Session) -> None:
            self.sess = sess

        async def execute(self, stmt: Any, params: Any = None) -> Any:
            if params is not None:
                return self.sess.execute(stmt, params)
            return self.sess.execute(stmt)

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[UsageCostMeter.__table__])
    with Session(engine) as sess:
        sess.add_all(
            [
                UsageCostMeter(
                    month_key="2026-12",
                    task_id="T-1",
                    llm_calls=1,
                    input_tokens=300,
                    output_tokens=120,
                    is_hold=False,
                    is_error=False,
                ),
                UsageCostMeter(
                    month_key="2026-12",
                    task_id="T-2",
                    llm_calls=0,
                    input_tokens=0,
                    output_tokens=0,
                    is_hold=True,
                    is_error=False,
                ),
                UsageCostMeter(
                    month_key="2026-12",
                    task_id="T-3",
                    llm_calls=2,
                    input_tokens=500,
                    output_tokens=200,
                    is_hold=True,
                    is_error=True,
                ),
            ]
        )
        sess.commit()

        summary = await AuditService().summarize_month_usage(
            _Adapter(sess),  # type: ignore[arg-type]
            month_key="2026-12",
        )
        assert summary.total_packages == 3
        assert summary.total_llm_calls == 3
        assert summary.total_input_tokens == 800
        assert summary.total_output_tokens == 320
        assert summary.hold_count == 2
        assert summary.error_count == 1


# ---------------------------------------------------------------------------
# 4. Frontend Workspace UX regression checks (static contract verification)
# ---------------------------------------------------------------------------


def test_frontend_workspace_ux_citation_refinements() -> None:
    """Verify Workspace TSX fixes for HOLD uncertainty, historical link, and latency."""
    renderer = (
        REPO_ROOT / "frontend" / "src" / "components" / "AnswerPackageRenderer.tsx"
    ).read_text(encoding="utf-8")
    chat_page = (REPO_ROOT / "frontend" / "src" / "app" / "chat" / "page.tsx").read_text(
        encoding="utf-8"
    )
    evidence_page = (REPO_ROOT / "frontend" / "src" / "app" / "evidence" / "page.tsx").read_text(
        encoding="utf-8"
    )
    format_lib = (REPO_ROOT / "frontend" / "src" / "lib" / "format.ts").read_text(
        encoding="utf-8"
    )

    assert "resolveDefaultConfidenceNote" in renderer
    assert "getEmptyCitationMessage" in renderer
    assert 'allow_historical=true' in renderer
    assert "normalizeVi" in renderer
    assert "memo(" in renderer
    assert 'data-testid="workspace-latency-badge"' in chat_page
    assert "onOpenEvidence={handleOpenEvidence}" in chat_page
    assert "onOpenEvidence={(id)" not in chat_page
    assert "normalizeVi" in evidence_page
    assert '.normalize("NFC")' in format_lib


# ---------------------------------------------------------------------------
# 5. Concurrency & OPS 02 live-http fail-closed regression tests (PR #68)
# ---------------------------------------------------------------------------


async def test_orchestrator_last_stage_timings_isolated_across_concurrent_tasks() -> None:
    """Singleton AnswerOrchestratorService uses ContextVar so parallel runs never clobber."""
    reader = _user("u-ctx", UserRole.READER, "reader")
    passage = _passage("PSG-CTX", doc_ver="DVER-CTX", audience=["reader"])

    class _FastPort:
        def compute_rrf_score(self, v, f, t=None, *, k=60) -> float:
            _ = v, f, t, k
            return 1.0

        async def search_hybrid(self, u, spec) -> list[PassageSummary]:
            _ = u, spec
            return [passage]

        async def fetch_authoritative_passages(self, u, pids, db=None) -> dict[str, PassageSummary]:
            _ = u, db
            return {passage.passage_id: passage} if passage.passage_id in pids else {}

    class _DelayLLM:
        async def generate(self, req: LLMGenerationRequest) -> LLMGenerationResult:
            if "SLOW" in req.question:
                await asyncio.sleep(0.08)
            else:
                await asyncio.sleep(0.005)
            cit = AnswerCitation(
                document_id=passage.document_id,
                document_version_id=passage.document_version_id,
                passage_id=passage.passage_id,
                title=passage.title,
                page_number=1,
                clause_ref=passage.clause_ref,
                quoted_text=passage.content,
                evidence_url=f"/api/v1/knowledge/passages/{passage.passage_id}",
            )
            return LLMGenerationResult(
                guidance_text=" ".join(["Chiết khấu tối đa 10% hợp lệ."] * 12),
                verbatim_quotes=(passage.content,),
                citations=(cit,),
                input_tokens=50,
                output_tokens=60,
                llm_calls_used=1,
            )

    orch = AnswerOrchestratorService(
        retrieval_port=_FastPort(),
        llm_generator=_DelayLLM(),
        audit_meter=_StubAudit(),
    )
    cand = ApplicabilityCandidate(
        version_id="DVER-CTX",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime.now(VN_TZ) - timedelta(days=5),
        scope="company:SN",
    )

    async def _run_one(label: str) -> tuple[float, float | None]:
        _, returned_timings = await orch.execute_pipeline_with_timings(
            reader,
            AnswerQueryRequest(question=f"Chiết khấu {label}?", scope="company:SN;branch:all"),
            candidates=[cand],
            critical_fields=[],
        )
        scoped_timings = orch.last_stage_timings
        return returned_timings.layer4_llm_ms, (
            scoped_timings.layer4_llm_ms if scoped_timings is not None else None
        )

    (slow_ret, slow_ctx), (fast_ret, fast_ctx) = await asyncio.gather(
        _run_one("SLOW"),
        _run_one("FAST"),
    )
    assert slow_ret == slow_ctx and slow_ret >= 30.0
    assert fast_ret == fast_ctx and fast_ret < slow_ret


async def test_benchmark_ops02_live_http_token_exchange_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the maintained OPS 02 HTTP runner exchanges/revokes tokens and records failures."""
    backend_dir = REPO_ROOT / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    from scripts.benchmark_ops02_p95_5users import (  # noqa: E402
        P4_CONCURRENT_USER_IDS,
        _run_http_benchmark,
        _summarize_results,
        build_100_representative_cases,
        main,
    )

    issued_logins: list[str] = []
    logged_out_tokens: list[str] = []
    answer_calls = 0

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal answer_calls
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            id_tok = str(body["id_token"])
            issued_logins.append(id_tok)
            return httpx.Response(200, json={"access_token": f"tok-{len(issued_logins)}"})
        if request.url.path == "/api/v1/identity/logout":
            auth = request.headers.get("Authorization", "")
            logged_out_tokens.append(auth.removeprefix("Bearer "))
            return httpx.Response(200, json={"revoked": True})
        if request.url.path == "/api/v1/answer":
            answer_calls += 1
            auth = request.headers.get("Authorization", "")
            assert auth.startswith("Bearer tok-")
            return httpx.Response(
                200,
                json={"status": "answered", "llm_calls_used": 1, "citations": []},
                headers={"X-CKPA-Input-Tokens": "10", "X-CKPA-Output-Tokens": "5"},
            )
        return httpx.Response(404)

    ok_records, _ = await _run_http_benchmark(
        build_100_representative_cases(),
        base_url="http://mock.local",
        transport=httpx.MockTransport(_ok_handler),
    )
    assert len(ok_records) == 100
    assert answer_calls == 100
    assert all(not record.failed for record in ok_records)
    assert issued_logins == [f"sso:songnhat:{uid}" for uid in P4_CONCURRENT_USER_IDS]
    assert set(logged_out_tokens) == {f"tok-{i}" for i in range(1, 6)}

    # Non-2xx answers remain explicitly marked as failed telemetry.
    err_logouts: list[str] = []
    error_answer_calls = 0

    def _fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal error_answer_calls
        if request.url.path == "/api/v1/identity/token":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={"access_token": f"err-{body['id_token'].rsplit(':', 1)[-1]}"},
            )
        if request.url.path == "/api/v1/identity/logout":
            err_logouts.append(request.headers.get("Authorization", ""))
            return httpx.Response(200, json={"revoked": True})
        if request.url.path == "/api/v1/answer":
            error_answer_calls += 1
            status = 401 if error_answer_calls % 2 == 1 else 500
            return httpx.Response(status, json={"detail": "error"})
        return httpx.Response(404)

    failed_records, _ = await _run_http_benchmark(
        build_100_representative_cases(),
        base_url="http://mock.local",
        transport=httpx.MockTransport(_fail_handler),
    )
    assert error_answer_calls == 100
    assert len(failed_records) == 100
    assert all(record.failed for record in failed_records)
    assert len(err_logouts) == 5
    failed_summary = _summarize_results(failed_records, 1.0, mode="http")
    assert failed_summary["latency_s"]["p95"] == 0.0
    assert failed_summary["stage_times_ms"]["http_end_to_end"]["p95_ms"] == 0.0
    assert failed_summary["ops02_passed"] is False

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark_ops02_p95_5users.py",
            "--json-out",
            "failed.json",
            "--md-out",
            "failed.md",
        ],
    )
    monkeypatch.setattr(
        "scripts.benchmark_ops02_p95_5users.run_benchmark",
        lambda **_kwargs: {"ops02_passed": False},
    )
    with pytest.raises(SystemExit) as exc_info:
        raise SystemExit(main())
    assert exc_info.value.code == 1
