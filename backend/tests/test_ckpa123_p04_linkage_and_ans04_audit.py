"""CKPA-123 (G3-AC02, G3-AC05): Verification tests for P04 audit tool & product contracts.

DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ — không dùng dữ liệu Đợt 1 thật, không gọi LLM thật,
không ghi vào database thật và không dùng tài khoản 5 Rep Users (P4).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from scripts.audit_p04_linkage_and_ans04 import (
    load_dataset_from_export_dir,
    load_dataset_from_sqlite_ro,
    render_markdown_report,
    run_audit,
)
from scripts.audit_p04_linkage_and_ans04 import (
    main as audit_cli_main,
)
from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.answer.validation.schemas import CitationCheckInput, FinalValidationRequest
from src.modules.answer.validation.service import ValidationService
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import (
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    PassageSummary,
)
from src.shared.dto import AnswerCitation
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)

# Synthetic non-Rep test user ("DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ")
_MOCK_TEST_USER = AuthenticatedUser(
    user_id="mock-audit-tester-01",
    email="mock.audit@test.local",
    roles=frozenset({UserRole.READER}),
    allowed_audiences=frozenset({"reader"}),
)


def _make_sample_cf_row(
    *,
    field_id: str = "CF-MOCK-001",
    value: str = "15",
    unit: str | None = "%",
    currency: str | None = None,
    operator: str = "<=",
    status: str = "effective",
    is_tombstoned: bool = False,
) -> dict[str, Any]:
    return {
        "id": field_id,
        "policy_id": "POL-MOCK-01",
        "policy_version_id": "PV-MOCK-01",
        "document_version_id": "DV-MOCK-01",
        "field_name": "Chiết khấu tối đa không cần trình duyệt bổ sung",
        "field_type": "number",
        "operator": operator,
        "value": value,
        "unit": unit,
        "currency": currency,
        "approval_role": "Sales Manager",
        "time_limit": "4h",
        "exception_condition": "Áp dụng cho đơn tiêu chuẩn",
        "required_documents": "Phiếu đề nghị báo giá",
        "source_clause": "Điều 2.1",
        "scope": "company:SN;branch:all;role:sales;customer_category:b2b_enterprise;"
        "product:industrial;transaction_scope:quotation_standard",
        "audience": "reader",
        "status": status,
        "is_tombstoned": is_tombstoned,
    }


def _make_pkg_cf_payload(cf_row: dict[str, Any]) -> dict[str, Any]:
    return {
        "field_id": cf_row["id"],
        "policy_id": cf_row["policy_id"],
        "policy_version_id": cf_row["policy_version_id"],
        "document_version_id": cf_row["document_version_id"],
        "field_name": cf_row["field_name"],
        "field_type": cf_row["field_type"],
        "operator": cf_row["operator"],
        "value": cf_row["value"],
        "unit": cf_row["unit"],
        "currency": cf_row["currency"],
        "approval_role": cf_row["approval_role"],
        "time_limit": cf_row["time_limit"],
        "exception_condition": cf_row["exception_condition"],
        "required_documents": [cf_row["required_documents"]],
        "source_clause": cf_row["source_clause"],
        "status": cf_row["status"],
    }


def _build_good_mock_dataset() -> dict[str, list[dict[str, Any]]]:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Good Batch 1 mock dataset (ask -> follow-up -> regen)."""
    cf_row = _make_sample_cf_row()
    pkg_cf = _make_pkg_cf_payload(cf_row)
    passage_content = (
        "Mức chiết khấu tối đa không cần trình duyệt bổ sung là <= 15% "
        "do Sales Manager phê duyệt trong vòng 4h."
    )
    cit_obj = {
        "document_id": "DOC-MOCK-01",
        "document_version_id": "DV-MOCK-01",
        "passage_id": "PAS-MOCK-01",
        "title": "Chính sách Chiết khấu Giả lập",
        "page_number": 2,
        "clause_ref": "Điều 2.1",
        "quoted_text": passage_content,
        "evidence_url": "/api/v1/knowledge/passages/PAS-MOCK-01",
        "effective_date": "2026-12-01",
    }
    guidance = (
        "Theo chính sách hiện hành tại Điều 2.1, mức chiết khấu tối đa là <= 15% "
        "và do Sales Manager xử lý trong 4h."
    )

    def _make_pkg(
        pkg_id: str,
        task_id: str,
        created_at: str,
        *,
        calls: int = 1,
        is_stale: bool = False,
        question: str = "Chiết khấu tối đa là bao nhiêu?",
    ) -> dict[str, Any]:
        return {
            "id": pkg_id,
            "task_id": task_id,
            "user_id": "mock-user-01",
            "original_question": question,
            "governing_date": "2026-12-19",
            "scope": cf_row["scope"],
            "status": "answered",
            "guidance_text": guidance,
            "hold_reason": None,
            "referral_target": None,
            "is_stale": is_stale,
            "llm_calls_used": calls,
            "created_at": created_at,
            "package_payload": {
                "answer_id": pkg_id,
                "task_id": task_id,
                "status": "answered",
                "original_question": question,
                "governing_date": "2026-12-19",
                "is_historical": False,
                "is_future_preview": False,
                "guidance_text": guidance,
                "verbatim_quotes": [passage_content],
                "citations": [cit_obj],
                "critical_fields": [pkg_cf],
                "llm_calls_used": calls,
            },
        }

    return {
        "answer_packages": [
            _make_pkg("ANS-M001", "TASK-MOCK01", "2026-12-19T12:10:00+07:00", calls=1),
            _make_pkg(
                "ANS-M002",
                "TASK-MOCK01",
                "2026-12-19T12:12:00+07:00",
                calls=1,
                question="Vậy thời hạn duyệt là bao lâu?",
            ),
            _make_pkg(
                "ANS-M003",
                "TASK-MOCK01",
                "2026-12-19T12:15:00+07:00",
                calls=2,
                is_stale=True,
                question="Tạo lại câu trả lời sau cập nhật.",
            ),
        ],
        "answer_citations": [
            {
                "id": 1,
                "answer_package_id": "ANS-M001",
                "passage_id": "PAS-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "policy_version_id": "PV-MOCK-01",
                "page_number": 2,
                "clause_ref": "Điều 2.1",
            },
            {
                "id": 2,
                "answer_package_id": "ANS-M002",
                "passage_id": "PAS-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "policy_version_id": "PV-MOCK-01",
                "page_number": 2,
                "clause_ref": "Điều 2.1",
            },
            {
                "id": 3,
                "answer_package_id": "ANS-M003",
                "passage_id": "PAS-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "policy_version_id": "PV-MOCK-01",
                "page_number": 2,
                "clause_ref": "Điều 2.1",
            },
        ],
        "usage_cost_meters": [
            {
                "id": 1,
                "month_key": "2026-12",
                "task_id": "TASK-MOCK01",
                "answer_package_id": "ANS-M001",
                "llm_calls": 1,
                "input_tokens": 1200,
                "output_tokens": 220,
                "is_hold": False,
                "is_error": False,
                "estimated_cost_vnd": 132.12,
                "created_at": "2026-12-19T12:10:01+07:00",
            },
            {
                "id": 2,
                "month_key": "2026-12",
                "task_id": "TASK-MOCK01",
                "answer_package_id": "ANS-M002",
                "llm_calls": 1,
                "input_tokens": 1350,
                "output_tokens": 240,
                "is_hold": False,
                "is_error": False,
                "estimated_cost_vnd": 146.69,
                "created_at": "2026-12-19T12:12:01+07:00",
            },
            {
                "id": 3,
                "month_key": "2026-12",
                "task_id": "TASK-MOCK01",
                "answer_package_id": "ANS-M003",
                "llm_calls": 2,
                "input_tokens": 2600,
                "output_tokens": 410,
                "is_hold": False,
                "is_error": False,
                "estimated_cost_vnd": 269.24,
                "created_at": "2026-12-19T12:15:01+07:00",
            },
        ],
        "critical_fields": [cf_row],
        "policy_versions": [
            {
                "id": "PV-MOCK-01",
                "policy_id": "POL-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "status": "effective",
            }
        ],
        "change_impact_reports": [
            {
                "id": "IMP-MOCK-01",
                "event_type": "policy_withdrawn",
                "source_type": "policy_version",
                "source_id": "PV-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "policy_version_id": "PV-MOCK-01",
                "active_view_refresh_interval_seconds": 60,
                "created_at": "2026-12-19T12:16:00+07:00",
            }
        ],
        "audit_logs": [
            {
                "id": 1,
                "actor_id": "mock-user-01",
                "actor_role": "reader",
                "action": "answer_execute_pipeline",
                "resource_type": "answer_package",
                "resource_id": "ANS-M001",
                "outcome": "answered",
                "metadata_json": {"parent_task_id": "TASK-MOCK01"},
            }
        ],
        "passages": [
            {
                "id": "PAS-MOCK-01",
                "document_version_id": "DV-MOCK-01",
                "content": passage_content,
            }
        ],
    }


def test_audit_passes_on_valid_mock_dataset_and_accumulates_usage() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Valid ask->follow-up->regenerate passes all gates."""
    dataset = _build_good_mock_dataset()
    # Mark all 3 packages stale after IMP-MOCK-01 fired at 12:16
    for pkg in dataset["answer_packages"]:
        pkg["is_stale"] = True

    summary = run_audit(
        dataset,
        data_source="mock://good-dataset",
        is_mock_or_temp=True,
    )
    assert summary.passed is True
    assert summary.findings == []
    assert summary.critical_gate_findings_count == 0
    assert summary.inspected_answer_packages == 3
    assert summary.total_distinct_tasks == 1
    assert summary.total_usage_meter_rows == 3
    rollup = summary.task_usage_rollup[0]
    assert rollup["task_id"] == "TASK-MOCK01"
    assert rollup["answer_package_count"] == 3
    assert rollup["total_llm_calls"] == 4
    assert rollup["total_input_tokens"] == 5150
    assert rollup["total_output_tokens"] == 870

    md = render_markdown_report(summary)
    assert "DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ" in md
    assert "mock-user-01" not in md  # raw user_id must not leak


def test_audit_catches_lost_null_and_split_task_id_defects() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Detect NULL task_id, parent mismatch & multi-user."""
    dataset = _build_good_mock_dataset()
    for pkg in dataset["answer_packages"]:
        pkg["is_stale"] = True
    # 1) NULL task_id on package 1
    dataset["answer_packages"][0]["task_id"] = ""
    # 2) Regenerate creates a new task_id while audit metadata points to parent_task_id
    dataset["audit_logs"].append(
        {
            "id": 2,
            "actor_id": "mock-user-01",
            "actor_role": "reader",
            "action": "answer_execute_pipeline",
            "resource_type": "answer_package",
            "resource_id": "ANS-M003",
            "outcome": "answered",
            "metadata_json": {"parent_task_id": "TASK-MOCK01"},
        }
    )
    dataset["answer_packages"][2]["task_id"] = "TASK-NEW-REGEN"
    dataset["answer_packages"][2]["package_payload"]["task_id"] = "TASK-NEW-REGEN"
    # 3) Different user collides onto TASK-MOCK01 on package 2
    dataset["answer_packages"][1]["user_id"] = "mock-user-02"
    # Add a 2nd package with same task_id by original user to trigger multi-user collision
    extra_pkg = json.loads(json.dumps(dataset["answer_packages"][1]))
    extra_pkg["id"] = "ANS-M004"
    extra_pkg["user_id"] = "mock-user-01"
    extra_pkg["package_payload"]["answer_id"] = "ANS-M004"
    dataset["answer_packages"].append(extra_pkg)

    summary = run_audit(dataset, data_source="mock://bad-linkage", is_mock_or_temp=True)
    codes = {f.code for f in summary.findings}
    assert summary.passed is False
    assert "TASK_ID_NULL_OR_EMPTY" in codes
    assert "FOLLOWUP_OR_REGEN_TASK_ID_MISMATCH" in codes
    assert "TASK_ID_MULTI_USER_COLLISION" in codes


def test_audit_catches_usage_meter_missing_mismatch_and_rfp_cap_breach() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Detect missing meter, task mismatch & Sec 2 caps."""
    dataset = _build_good_mock_dataset()
    for pkg in dataset["answer_packages"]:
        pkg["is_stale"] = True

    # Remove meter for ANS-M002 (simulates overwrite/drop)
    dataset["usage_cost_meters"] = [
        m for m in dataset["usage_cost_meters"] if m["answer_package_id"] != "ANS-M002"
    ]
    # Exceed Section 2 limits on ANS-M003 (>2 calls, >6000 in, >900 out)
    dataset["usage_cost_meters"][1]["llm_calls"] = 3
    dataset["usage_cost_meters"][1]["input_tokens"] = 6001
    dataset["usage_cost_meters"][1]["output_tokens"] = 901
    dataset["usage_cost_meters"][1]["task_id"] = "TASK-WRONG"

    summary = run_audit(dataset, data_source="mock://bad-meter", is_mock_or_temp=True)
    codes = {f.code for f in summary.findings}
    assert summary.passed is False
    assert "USAGE_METER_MISSING" in codes
    assert "USAGE_METER_TASK_MISMATCH" in codes
    assert "RFP_SEC2_CALLS_EXCEEDED" in codes
    assert "RFP_SEC2_INPUT_TOKENS_EXCEEDED" in codes
    assert "RFP_SEC2_OUTPUT_TOKENS_EXCEEDED" in codes


def test_audit_catches_ans04_fabricated_altered_and_llm_arithmetic() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Catch fabricated CF, altered value & LLM arithmetic."""
    dataset = _build_good_mock_dataset()
    for pkg in dataset["answer_packages"]:
        pkg["is_stale"] = True

    # Package 1: fabricated critical field not in DB critical_fields table
    fab_cf = dict(dataset["answer_packages"][0]["package_payload"]["critical_fields"][0])
    fab_cf["field_id"] = "CF-FABRICATED-999"
    dataset["answer_packages"][0]["package_payload"]["critical_fields"].append(fab_cf)

    # Package 2: altered critical field value vs DB table (DB=15, package=20)
    dataset["answer_packages"][1]["package_payload"]["critical_fields"][0]["value"] = "20"

    # Package 3: LLM arithmetic in guidance_text (10% + 5% = 15% and fabricated 500 triệu)
    dataset["answer_packages"][2]["guidance_text"] = (
        "Theo Điều 2.1, mức chiết khấu tối đa là <= 15% (10% + 5% = 15%) cho đơn 500 triệu VND "
        "xử lý trong 4h."
    )
    dataset["answer_packages"][2]["package_payload"]["guidance_text"] = dataset[
        "answer_packages"
    ][2]["guidance_text"]

    summary = run_audit(dataset, data_source="mock://bad-ans04", is_mock_or_temp=True)
    codes = {f.code for f in summary.findings}
    assert summary.passed is False
    assert "FABRICATED_CRITICAL_FIELD" in codes
    assert "CRITICAL_FIELD_MISMATCH" in codes
    assert "CRITICAL_FIELD_GUIDANCE_ALTERED" in codes
    assert "SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED" in codes
    assert summary.critical_gate_findings_count >= 4


def test_audit_catches_active_refresh_unstaled_and_bad_interval() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Catch Active Refresh 60s mismatch & un-staled answer."""
    dataset = _build_good_mock_dataset()
    # Package 1 remains is_stale=False despite ChangeImpactReport IMP-MOCK-01 after it
    dataset["answer_packages"][0]["is_stale"] = False
    dataset["change_impact_reports"][0]["active_view_refresh_interval_seconds"] = 300

    summary = run_audit(dataset, data_source="mock://bad-refresh", is_mock_or_temp=True)
    codes = {f.code for f in summary.findings}
    assert summary.passed is False
    assert "ACTIVE_REFRESH_UNSTALED_ANSWER" in codes
    assert "ACTIVE_REFRESH_REPORT_INTERVAL_MISMATCH" in codes


def test_sqlite_readonly_mode_and_export_dir_loaders(tmp_path: Path) -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Audit reads SQLite mode=ro & JSON export without writes."""
    dataset = _build_good_mock_dataset()
    for pkg in dataset["answer_packages"]:
        pkg["is_stale"] = True

    # 1) Build temporary SQLite DB and verify SHA-256 unchanged after read-only audit
    db_file = tmp_path / "mock_p04.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute(
            "CREATE TABLE answer_packages ("
            "id TEXT PRIMARY KEY, task_id TEXT, user_id TEXT, original_question TEXT, "
            "governing_date TEXT, scope TEXT, status TEXT, guidance_text TEXT, "
            "hold_reason TEXT, referral_target TEXT, is_stale INTEGER, "
            "llm_calls_used INTEGER, package_payload TEXT, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE answer_citations ("
            "id INTEGER PRIMARY KEY, answer_package_id TEXT, passage_id TEXT, "
            "document_version_id TEXT, policy_version_id TEXT, "
            "page_number INTEGER, clause_ref TEXT)"
        )
        conn.execute(
            "CREATE TABLE usage_cost_meters ("
            "id INTEGER PRIMARY KEY, month_key TEXT, task_id TEXT, answer_package_id TEXT, "
            "llm_calls INTEGER, input_tokens INTEGER, output_tokens INTEGER, "
            "is_hold INTEGER, is_error INTEGER, estimated_cost_vnd REAL, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE critical_fields ("
            "id TEXT PRIMARY KEY, policy_id TEXT, policy_version_id TEXT, "
            "document_version_id TEXT, field_name TEXT, field_type TEXT, operator TEXT, "
            "value TEXT, unit TEXT, currency TEXT, approval_role TEXT, time_limit TEXT, "
            "exception_condition TEXT, required_documents TEXT, source_clause TEXT, "
            "scope TEXT, audience TEXT, status TEXT, is_tombstoned INTEGER)"
        )
        conn.execute(
            "CREATE TABLE policy_versions ("
            "id TEXT PRIMARY KEY, policy_id TEXT, document_version_id TEXT, status TEXT)"
        )
        conn.execute(
            "CREATE TABLE change_impact_reports ("
            "id TEXT PRIMARY KEY, event_type TEXT, source_type TEXT, source_id TEXT, "
            "document_version_id TEXT, policy_version_id TEXT, "
            "active_view_refresh_interval_seconds INTEGER, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE audit_logs ("
            "id INTEGER PRIMARY KEY, actor_id TEXT, actor_role TEXT, action TEXT, "
            "resource_type TEXT, resource_id TEXT, outcome TEXT, metadata_json TEXT)"
        )
        conn.execute(
            "CREATE TABLE passages (id TEXT PRIMARY KEY, document_version_id TEXT, content TEXT)"
        )

        for p in dataset["answer_packages"]:
            conn.execute(
                "INSERT INTO answer_packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    p["id"],
                    p["task_id"],
                    p["user_id"],
                    p["original_question"],
                    p["governing_date"],
                    p["scope"],
                    p["status"],
                    p["guidance_text"],
                    p["hold_reason"],
                    p["referral_target"],
                    int(p["is_stale"]),
                    p["llm_calls_used"],
                    json.dumps(p["package_payload"], ensure_ascii=False),
                    p["created_at"],
                ),
            )
        for c in dataset["answer_citations"]:
            conn.execute(
                "INSERT INTO answer_citations VALUES (?,?,?,?,?,?,?)",
                (
                    c["id"],
                    c["answer_package_id"],
                    c["passage_id"],
                    c["document_version_id"],
                    c["policy_version_id"],
                    c["page_number"],
                    c["clause_ref"],
                ),
            )
        for m in dataset["usage_cost_meters"]:
            conn.execute(
                "INSERT INTO usage_cost_meters VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    m["id"],
                    m["month_key"],
                    m["task_id"],
                    m["answer_package_id"],
                    m["llm_calls"],
                    m["input_tokens"],
                    m["output_tokens"],
                    int(m["is_hold"]),
                    int(m["is_error"]),
                    m["estimated_cost_vnd"],
                    m["created_at"],
                ),
            )
        for cf in dataset["critical_fields"]:
            conn.execute(
                "INSERT INTO critical_fields VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cf["id"],
                    cf["policy_id"],
                    cf["policy_version_id"],
                    cf["document_version_id"],
                    cf["field_name"],
                    cf["field_type"],
                    cf["operator"],
                    cf["value"],
                    cf["unit"],
                    cf["currency"],
                    cf["approval_role"],
                    cf["time_limit"],
                    cf["exception_condition"],
                    cf["required_documents"],
                    cf["source_clause"],
                    cf["scope"],
                    cf["audience"],
                    cf["status"],
                    int(cf["is_tombstoned"]),
                ),
            )
        for pv in dataset["policy_versions"]:
            conn.execute(
                "INSERT INTO policy_versions VALUES (?,?,?,?)",
                (pv["id"], pv["policy_id"], pv["document_version_id"], pv["status"]),
            )
        for imp in dataset["change_impact_reports"]:
            conn.execute(
                "INSERT INTO change_impact_reports VALUES (?,?,?,?,?,?,?,?)",
                (
                    imp["id"],
                    imp["event_type"],
                    imp["source_type"],
                    imp["source_id"],
                    imp["document_version_id"],
                    imp["policy_version_id"],
                    imp["active_view_refresh_interval_seconds"],
                    imp["created_at"],
                ),
            )
        for aud in dataset["audit_logs"]:
            conn.execute(
                "INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?,?)",
                (
                    aud["id"],
                    aud["actor_id"],
                    aud["actor_role"],
                    aud["action"],
                    aud["resource_type"],
                    aud["resource_id"],
                    aud["outcome"],
                    json.dumps(aud["metadata_json"], ensure_ascii=False),
                ),
            )
        for ps in dataset["passages"]:
            conn.execute(
                "INSERT INTO passages VALUES (?,?,?)",
                (ps["id"], ps["document_version_id"], ps["content"]),
            )
        conn.commit()
    finally:
        conn.close()

    sha_before = hashlib.sha256(db_file.read_bytes()).hexdigest()
    loaded_sqlite = load_dataset_from_sqlite_ro(db_file)
    summary_sqlite = run_audit(loaded_sqlite, data_source="sqlite-ro", is_mock_or_temp=True)
    sha_after = hashlib.sha256(db_file.read_bytes()).hexdigest()
    assert sha_before == sha_after
    assert summary_sqlite.passed is True

    # 2) Export dir + CLI check
    export_dir = tmp_path / "export"
    export_dir.mkdir()
    for name, rows in dataset.items():
        (export_dir / f"{name}.json").write_text(
            json.dumps(rows, ensure_ascii=False), encoding="utf-8"
        )
    loaded_exp = load_dataset_from_export_dir(export_dir)
    assert len(loaded_exp["answer_packages"]) == 3

    out_json = tmp_path / "out" / "report.json"
    out_md = tmp_path / "out" / "report.md"
    exit_code = audit_cli_main(
        [
            "--export-dir",
            str(export_dir),
            "--since-vn",
            "2026-12-19T12:00:00+07:00",
            "--until-vn",
            "2026-12-19T23:59:59+07:00",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
            "--mock-label",
        ]
    )
    assert exit_code == 0
    assert out_json.is_file() and out_md.is_file()


class _AsyncSessionAdapter:
    """In-memory SQLite async adapter for mock contract tests only."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.bind = session.get_bind()

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self.session.execute(statement, params)
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    def add_all(self, entities: Any) -> None:
        self.session.add_all(entities)

    async def get(self, entity: Any, ident: Any) -> Any:
        return self.session.get(entity, ident)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


@contextmanager
def _open_mock_sqlite_session() -> Iterator[_AsyncSessionAdapter]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [
        Base.metadata.tables[name]
        for name in (
            Policy.__tablename__,
            PolicyVersion.__tablename__,
            CriticalField.__tablename__,
            AnswerPackageRecord.__tablename__,
            AnswerCitationRecord.__tablename__,
            UsageCostMeter.__tablename__,
            AuditLog.__tablename__,
        )
    ]
    Base.metadata.create_all(engine, tables=tables)
    try:
        with Session(engine) as session:
            yield _AsyncSessionAdapter(session)
    finally:
        engine.dispose()


class _MockRetrievalPort:
    def __init__(self, passage: PassageSummary) -> None:
        self._passage = passage

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        db: Any = None,
        *,
        query_embedding: Any = None,
    ) -> list[PassageSummary]:
        _ = (user, spec, db, query_embedding)
        return [self._passage]

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: Any = None,
    ) -> dict[str, PassageSummary]:
        _ = (user, db)
        if self._passage.passage_id in passage_ids:
            return {self._passage.passage_id: self._passage}
        return {}


class _MockLLMGenerator:
    def __init__(self, guidance_text: str) -> None:
        self._guidance_text = guidance_text

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        p = request.passages[0]
        return LLMGenerationResult(
            guidance_text=self._guidance_text,
            verbatim_quotes=(p.content,),
            citations=(
                AnswerCitation(
                    document_id=p.document_id,
                    document_version_id=p.document_version_id,
                    passage_id=p.passage_id,
                    title=p.title,
                    page_number=p.page_number,
                    clause_ref=p.clause_ref,
                    quoted_text=p.content,
                    evidence_url=f"/api/v1/knowledge/passages/{p.passage_id}",
                    effective_date=date(2026, 12, 1),
                ),
            ),
            missing_facts=(),
            hold_reason=None,
            uncertainty_note=None,
            input_tokens=500,
            output_tokens=120,
            llm_calls_used=1,
        )


@pytest.mark.asyncio
async def test_pipeline_preserves_task_id_accumulates_usage_and_validates_ans04() -> None:
    """DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ: Verify backend pipeline & Active Refresh 60s."""
    passage = PassageSummary(
        passage_id="PAS-PIPE-01",
        document_id="DOC-PIPE-01",
        document_version_id="DV-PIPE-01",
        title="Chính sách Giả lập",
        content="Mức chiết khấu tối đa không cần trình duyệt là 15%.",
        source_ref="DOC-PIPE-01 tr.1",
        page_number=1,
        clause_ref="Điều 1.1",
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        effective_to=None,
    )
    cf = CriticalFieldItem(
        field_id="CF-PIPE-01",
        policy_id="POL-PIPE-01",
        policy_version_id="PV-PIPE-01",
        document_version_id="DV-PIPE-01",
        field_name="Chiết khấu tối đa",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="15",
        unit="%",
        currency=None,
        approval_role="Sales Manager",
        time_limit="4h",
        exception_condition=None,
        required_documents=[],
        source_clause="Điều 1.1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    cand = ApplicabilityCandidate(
        version_id="PV-PIPE-01",
        policy_id="POL-PIPE-01",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        effective_to=None,
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
    )

    orchestrator = AnswerOrchestratorService(
        retrieval_port=_MockRetrievalPort(passage),
        llm_generator=_MockLLMGenerator(
            "Theo Điều 1.1, mức chiết khấu tối đa được phép áp dụng là 15%."
        ),
    )

    with _open_mock_sqlite_session() as db:
        req1 = AnswerQueryRequest(
            question="Chiết khấu tối đa bao nhiêu?",
            governing_date=None,
        )
        pkg1 = await orchestrator.execute_pipeline(
            _MOCK_TEST_USER,
            req1,
            db=db,
            candidates=[cand],
            critical_fields=[cf],
        )
        assert pkg1.status == AnswerStatus.ANSWERED
        assert pkg1.critical_fields[0].value == "15"

        req2 = AnswerQueryRequest(
            question="Làm rõ thêm điều kiện",
            task_id=pkg1.task_id,
            governing_date=None,
        )
        pkg2 = await orchestrator.execute_pipeline(
            _MOCK_TEST_USER,
            req2,
            db=db,
            candidates=[cand],
            critical_fields=[cf],
            is_follow_up=True,
        )
        assert pkg2.task_id == pkg1.task_id
        assert pkg2.answer_id != pkg1.answer_id

        req3 = AnswerQueryRequest(
            question="Tạo lại câu trả lời",
            task_id=pkg1.task_id,
            governing_date=None,
        )
        pkg3 = await orchestrator.execute_pipeline(
            _MOCK_TEST_USER,
            req3,
            db=db,
            candidates=[cand],
            critical_fields=[cf],
            is_regenerate=True,
        )
        assert pkg3.task_id == pkg1.task_id
        assert pkg3.answer_id not in {pkg1.answer_id, pkg2.answer_id}

        meters = (
            await db.execute(
                select(UsageCostMeter).where(UsageCostMeter.task_id == pkg1.task_id)
            )
        ).scalars().all()
        assert len(meters) == 3
        assert {m.answer_package_id for m in meters} == {
            pkg1.answer_id,
            pkg2.answer_id,
            pkg3.answer_id,
        }
        assert sum(m.llm_calls for m in meters) == 3

        # Verify Active View Refresh 60s blocking when stored package becomes stale
        stored = await db.get(AnswerPackageRecord, pkg1.answer_id)
        assert stored is not None
        stored.is_stale = True
        await db.commit()

        validator = ValidationService()
        verify_res = await validator.verify_stored_answer_state(
            db,
            _MOCK_TEST_USER,
            FinalValidationRequest(
                answer_id=pkg1.answer_id,
                citations=[
                    CitationCheckInput(
                        passage_id=passage.passage_id,
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        quoted_text=passage.content,
                    )
                ],
            ),
        )
        assert verify_res.is_valid is False
        assert verify_res.stale is True
        assert verify_res.active_view_refresh_interval_seconds == 60

    # Verify ANS 04 guard rejects LLM prose that alters critical field numeric value (15 -> 25)
    altered_orchestrator = AnswerOrchestratorService(
        retrieval_port=_MockRetrievalPort(passage),
        llm_generator=_MockLLMGenerator(
            "Theo Điều 1.1, mức chiết khấu tối đa được phép áp dụng là 25%."
        ),
    )
    with _open_mock_sqlite_session() as db2:
        pkg_bad = await altered_orchestrator.execute_pipeline(
            _MOCK_TEST_USER,
            AnswerQueryRequest(
                question="Chiết khấu tối đa bao nhiêu?",
                governing_date=None,
            ),
            db=db2,
            candidates=[cand],
            critical_fields=[cf],
        )
        assert pkg_bad.status == AnswerStatus.HOLD
        assert pkg_bad.critical_fields == []
        assert "missing or altered" in (pkg_bad.hold_reason or "")
