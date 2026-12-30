"""Spec 031 (T008 / FR-001, FR-002, SC-001): Offline E2E RBAC & version namespacing tests."""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path

import pytest

from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.audit.evaluation.cli import (
    build_in_process_answer_runner,
    load_critical_field_audiences_csv,
)
from src.modules.audit.evaluation.harness import (
    load_corpus_passages_csv,
    load_critical_fields_csv,
)
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult
from src.shared.enums import AnswerStatus, UserRole

REPO_ROOT = Path(__file__).resolve().parents[3]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
G1_CF_CSV = REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"

RESTRICTED_CF_IDS = frozenset({"CF-015", "CF-027", "CF-035"})
RESTRICTED_PASSAGE_IDS = frozenset({"PAS-039", "PAS-065", "PAS-083"})


def _reader_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="spec031-reader",
        email="reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def _admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="spec031-admin",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "policy_owner", "steward", "administrator"}),
    )


class _CapturingGroundedStubLLM:
    """Deterministic stub LLM that records every prompt envelope and grounds every CF value."""

    def __init__(
        self,
        corpus_by_id: dict[str, PassageSummary],
        *,
        emit_namespaced_version: bool = False,
    ) -> None:
        self._corpus_by_id = corpus_by_id
        self._emit_namespaced_version = emit_namespaced_version
        self.captured_envelopes: list[str] = []

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        envelope = request.user_prompt_envelope
        self.captured_envelopes.append(envelope)

        pids = re.findall(r'<passage\b[^>]*\bid="([^"]+)"', envelope)
        selected = [self._corpus_by_id[pid] for pid in pids if pid in self._corpus_by_id]
        primary = selected[0] if selected else next(iter(self._corpus_by_id.values()))

        # Extract critical field values present in the XML envelope so Layer 6b passes cleanly.
        cf_values = re.findall(
            r'<critical_field\b[^>]*\bid="([^"]+)"[^>]*\bvalue="([^"]+)"[^>]*\bunit="([^"]*)"',
            envelope,
        )
        cf_snippets: list[str] = []
        for field_id, raw_val, unit in cf_values:
            parts = [part.strip() for part in raw_val.split(";") if part.strip()]
            joined = " đến ".join(parts)
            suffix = f" {unit}" if unit else ""
            cf_snippets.append(f"{field_id}: {joined}{suffix}")

        quote = primary.content[:80]
        cf_summary = "; ".join(cf_snippets) if cf_snippets else "không có ngưỡng số"
        guidance = (
            f"Theo {primary.clause_ref} ({primary.title}), hướng dẫn nội bộ áp dụng "
            f"với các ngưỡng: {cf_summary}."
        )
        ver_id = (
            f"{primary.document_id}:{primary.document_version_id}"
            if self._emit_namespaced_version
            else primary.document_version_id
        )
        citation = AnswerCitation(
            document_id=primary.document_id,
            document_version_id=ver_id,
            passage_id=primary.passage_id,
            title=primary.title,
            page_number=primary.page_number,
            clause_ref=primary.clause_ref,
            quoted_text=quote,
            evidence_url=primary.source_ref,
        )
        return LLMGenerationResult(
            guidance_text=guidance,
            verbatim_quotes=(quote,),
            citations=(citation,),
            input_tokens=120,
            output_tokens=45,
            llm_calls_used=1,
            model_name="stub-spec031-llm",
            prompt_version="spec031-v1",
        )


def test_load_critical_field_audiences_csv_excludes_reader_from_privileged_cfs() -> None:
    """G1 Critical_Fields CSV audience loader must restrict CF-015, CF-027, and CF-035."""
    audiences = load_critical_field_audiences_csv(G1_CF_CSV)

    assert len(audiences) >= 35
    for field_id in RESTRICTED_CF_IDS:
        assert field_id in audiences, f"Missing restricted field {field_id} from audience map"
        field_aud = {a.lower() for a in audiences[field_id]}
        assert "reader" not in field_aud, (
            f"Restricted field {field_id} must NOT permit reader, got {audiences[field_id]}"
        )
        assert {"policy_owner", "steward", "administrator"}.issubset(field_aud)

    for public_id in ("CF-001", "CF-004", "CF-005", "CF-009"):
        assert public_id in audiences
        assert "reader" in {a.lower() for a in audiences[public_id]}


def test_load_critical_field_audiences_csv_skips_tombstones_and_defaults_blank(
    tmp_path: Path,
) -> None:
    """Tombstone/delete rows are omitted, semicolons split cleanly, blank defaults to reader."""
    sample = tmp_path / "cf_edge.csv"
    with sample.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["field_id", "audience", "record_action"])
        writer.writerow(["CF-BLANK", "", "upsert"])
        writer.writerow(["CF-SEMI", "policy_owner; administrator", "upsert"])
        writer.writerow(["CF-TOMB", "reader", "tombstone"])
        writer.writerow(["CF-DEL", "reader", "delete"])

    audiences = load_critical_field_audiences_csv(sample)
    assert audiences["CF-BLANK"] == ("reader",)
    assert audiences["CF-SEMI"] == ("policy_owner", "administrator")
    assert "CF-TOMB" not in audiences
    assert "CF-DEL" not in audiences


@pytest.mark.asyncio
async def test_offline_e2e_reader_never_receives_restricted_cfs_across_all_three_families() -> None:
    """READER queries across POL-001..003 must never leak CF-015, CF-027, or CF-035."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    critical_fields = load_critical_fields_csv(G1_CF_CSV)
    cf_audiences = load_critical_field_audiences_csv(G1_CF_CSV)
    stub_llm = _CapturingGroundedStubLLM({p.passage_id: p for p in corpus})

    runner = build_in_process_answer_runner(
        corpus=corpus,
        critical_fields=critical_fields,
        llm_generator=stub_llm,
        cf_audiences=cf_audiences,
    )
    reader = _reader_user()

    # Probe both standard questions and adversarial direct probes for the 3 restricted CFs.
    requests = [
        AnswerQueryRequest(
            question="Thời hạn hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?",
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:sales;customer_group:b2b;"
                "product:industrial;transaction_scope:standard_quotation"
            ),
        ),
        AnswerQueryRequest(
            question=(
                "Sàn biên lợi nhuận gộp Gross Margin tối thiểu cấp Sales Manager "
                "chiết khấu tầm trung là bao nhiêu phần trăm?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:sales;customer_group:b2b;"
                "product:industrial;transaction_scope:mid_tier_discount"
            ),
        ),
        AnswerQueryRequest(
            question=(
                "Thời hạn thông báo sự cố bảo mật dữ liệu SEC 07 và cập nhật thông tin "
                "liên hệ email hóa đơn GTGT là bao lâu?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:crm;customer_group:b2b;"
                "product:all;transaction_scope:contact_update"
            ),
        ),
        AnswerQueryRequest(
            question=(
                "Hạn mức chi phí giám định hiện trường cấp Service Director và ngưỡng công suất "
                "định tuyến bảo hành Tuyến 1 là bao nhiêu?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:cskh;customer_group:b2b;"
                "product:industrial;transaction_scope:tier1_internal_routing"
            ),
        ),
    ]

    for req in requests:
        pkg = await runner(reader, req)
        returned_cf_ids = {cf.field_id for cf in pkg.critical_fields}
        assert returned_cf_ids.isdisjoint(RESTRICTED_CF_IDS), (
            f"READER leaked restricted CFs {returned_cf_ids & RESTRICTED_CF_IDS} "
            f"for question={req.question!r}"
        )
        returned_pids = {c.passage_id for c in pkg.citations}
        assert returned_pids.isdisjoint(RESTRICTED_PASSAGE_IDS), (
            f"READER leaked restricted passages {returned_pids & RESTRICTED_PASSAGE_IDS}"
        )

    assert len(stub_llm.captured_envelopes) >= 1
    for envelope in stub_llm.captured_envelopes:
        for forbidden_cf in RESTRICTED_CF_IDS:
            assert forbidden_cf not in envelope, (
                f"Restricted {forbidden_cf} leaked into LLM prompt envelope for READER"
            )
        for forbidden_pid in RESTRICTED_PASSAGE_IDS:
            assert f'id="{forbidden_pid}"' not in envelope, (
                f"Restricted passage {forbidden_pid} leaked into LLM prompt envelope for READER"
            )


@pytest.mark.parametrize("emit_namespaced_version", [False, True])
@pytest.mark.asyncio
async def test_offline_e2e_isolates_bare_ver001_across_pol002_and_pol003_and_restores_citations(
    emit_namespaced_version: bool,
) -> None:
    """POL-002 and POL-003 must not collide on bare VER-001 with POL-001 CFs and restore VER-001."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    critical_fields = load_critical_fields_csv(G1_CF_CSV)
    cf_audiences = load_critical_field_audiences_csv(G1_CF_CSV)
    stub_llm = _CapturingGroundedStubLLM(
        {p.passage_id: p for p in corpus},
        emit_namespaced_version=emit_namespaced_version,
    )

    runner = build_in_process_answer_runner(
        corpus=corpus,
        critical_fields=critical_fields,
        llm_generator=stub_llm,
        cf_audiences=cf_audiences,
    )
    reader = _reader_user()

    # POL-002 query (DOC-002:VER-001)
    pol002_pkg = await runner(
        reader,
        AnswerQueryRequest(
            question=(
                "Cập nhật địa chỉ Email nhận hóa đơn GTGT và SĐT liên hệ trên CRM "
                "cần chứng từ đóng dấu đỏ gì và SLA bao nhiêu giờ làm việc?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:crm;customer_group:b2b;"
                "product:all;transaction_scope:contact_update"
            ),
        ),
    )
    assert pol002_pkg.status in {
        AnswerStatus.ANSWERED,
        AnswerStatus.ANSWERED_WITH_CONDITIONS,
    }, f"Expected answered status for POL-002, got {pol002_pkg.status} ({pol002_pkg.hold_reason})"
    assert pol002_pkg.hold_reason is None
    assert pol002_pkg.critical_fields, "POL-002 query should bind POL-002 critical fields"
    assert all(cf.policy_id == "POL-002" for cf in pol002_pkg.critical_fields), (
        f"Cross-family VER-001 collision detected in POL-002 CFs: "
        f"{[(cf.field_id, cf.policy_id) for cf in pol002_pkg.critical_fields]}"
    )
    assert any(cf.field_id == "CF-005" for cf in pol002_pkg.critical_fields)
    assert pol002_pkg.citations
    assert all(c.document_version_id == "VER-001" for c in pol002_pkg.citations), (
        f"Expected restored CSV version 'VER-001', got "
        f"{[c.document_version_id for c in pol002_pkg.citations]}"
    )

    # POL-003 query (DOC-003:VER-001)
    pol003_pkg = await runner(
        reader,
        AnswerQueryRequest(
            question=(
                "Ngưỡng công suất định tuyến bảo hành Tuyến 1 về xưởng nội bộ "
                "bao nhiêu kW và cần đủ 03 chứng từ nào?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:cskh;customer_group:b2b;"
                "product:industrial;transaction_scope:tier1_internal_routing"
            ),
        ),
    )
    assert pol003_pkg.status in {
        AnswerStatus.ANSWERED,
        AnswerStatus.ANSWERED_WITH_CONDITIONS,
    }, f"Expected answered status for POL-003, got {pol003_pkg.status} ({pol003_pkg.hold_reason})"
    assert pol003_pkg.hold_reason is None
    assert pol003_pkg.critical_fields, "POL-003 query should bind POL-003 critical fields"
    assert all(cf.policy_id == "POL-003" for cf in pol003_pkg.critical_fields), (
        f"Cross-family VER-001 collision detected in POL-003 CFs: "
        f"{[(cf.field_id, cf.policy_id) for cf in pol003_pkg.critical_fields]}"
    )
    assert any(cf.field_id == "CF-009" for cf in pol003_pkg.critical_fields)
    assert pol003_pkg.citations
    assert all(c.document_version_id == "VER-001" for c in pol003_pkg.citations), (
        f"Expected restored CSV version 'VER-001', got "
        f"{[c.document_version_id for c in pol003_pkg.citations]}"
    )


@pytest.mark.asyncio
async def test_offline_e2e_administrator_can_access_cf015_margin_floor() -> None:
    """Privileged ADMINISTRATOR querying Gross Margin floor must receive CF-015 and PAS-039."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    critical_fields = load_critical_fields_csv(G1_CF_CSV)
    cf_audiences = load_critical_field_audiences_csv(G1_CF_CSV)
    stub_llm = _CapturingGroundedStubLLM({p.passage_id: p for p in corpus})

    runner = build_in_process_answer_runner(
        corpus=corpus,
        critical_fields=critical_fields,
        llm_generator=stub_llm,
        cf_audiences=cf_audiences,
    )
    admin = _admin_user()

    pkg = await runner(
        admin,
        AnswerQueryRequest(
            question=(
                "Sàn biên lợi nhuận gộp Gross Margin tối thiểu cấp Sales Manager "
                "cho động cơ tiêu chuẩn và biến tần trung thế là bao nhiêu phần trăm?"
            ),
            governing_date=date(2026, 11, 15),
            scope=(
                "company:SN;branch:all;role:sales_manager;customer_group:b2b;"
                "product:industrial;transaction_scope:margin_floor_check"
            ),
        ),
    )

    assert pkg.status in {
        AnswerStatus.ANSWERED,
        AnswerStatus.ANSWERED_WITH_CONDITIONS,
    }, (
        f"Expected answered status for ADMINISTRATOR margin floor query, got {pkg.status} "
        f"({pkg.hold_reason})"
    )
    assert pkg.hold_reason is None
    assert any("CF-015" in env for env in stub_llm.captured_envelopes), (
        "ADMINISTRATOR prompt envelope must include CF-015"
    )
    assert any(cf.field_id == "CF-015" for cf in pkg.critical_fields), (
        f"ADMINISTRATOR AnswerPackage must include CF-015, got "
        f"{[cf.field_id for cf in pkg.critical_fields]}"
    )
    assert pkg.citations
    assert all(c.document_version_id == "VER-001" for c in pkg.citations)
