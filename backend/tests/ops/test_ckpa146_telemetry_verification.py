"""CKPA-146 (G3-AC03, G3-AC05): Tests for 20-session ANS 04 & OPS 08 telemetry verifier."""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.verify_ckpa146_p19_telemetry import (  # noqa: E402
    _LOCAL_SQLITE_TABLES,
    audit_ans04_critical_fields,
    audit_ops08_telemetry,
    run_telemetry_verification,
)
from src.db import Base  # noqa: E402
from src.modules.answer.models import AnswerPackageRecord  # noqa: E402
from src.modules.answer.schemas import CriticalFieldItem  # noqa: E402
from src.modules.audit.models import AuditLog, UsageCostMeter  # noqa: E402
from src.modules.policy.models import CriticalField  # noqa: E402
from src.shared.enums import (  # noqa: E402
    AnswerStatus,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)


def _sample_critical_field(
    *,
    field_id: str = "CF-TEST-01",
    value: str = "12",
    unit: str = "%",
    currency: str | None = None,
) -> CriticalField:
    return CriticalField(
        id=field_id,
        policy_id="POL-TEST-01",
        policy_version_id="PV-TEST-01",
        document_version_id="DV-TEST-01",
        field_name="Mức chiết khấu tối đa B2B",
        field_type=CriticalFieldType.NUMBER.value,
        operator=ComparisonOperator.LE.value,
        value=value,
        unit=unit,
        currency=currency,
        approval_role="Giám đốc Kinh doanh",
        time_limit="48 giờ",
        exception_condition=None,
        required_documents=None,
        source_clause="Điều 4.1",
        scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )


def _sample_pkg(
    *,
    answer_id: str = "ANS-TEST-01",
    task_id: str = "TASK-TEST-01",
    status: str = AnswerStatus.ANSWERED_WITH_CONDITIONS.value,
    guidance_text: str = "Mức chiết khấu tối đa B2B <= 12 % theo Điều 4.1.",
    llm_calls_used: int = 1,
    cf_items: list[CriticalFieldItem] | None = None,
) -> AnswerPackageRecord:
    return AnswerPackageRecord(
        id=answer_id,
        task_id=task_id,
        user_id="p4-tra-my",
        original_question="Chiết khấu tối đa?",
        governing_date=date(2026, 12, 20),
        scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
        status=status,
        guidance_text=guidance_text,
        llm_calls_used=llm_calls_used,
        package_payload={
            "critical_fields": [item.model_dump(mode="json") for item in (cf_items or [])],
            "citations": [
                {
                    "passage_id": "PSG-TEST-01",
                    "document_id": "DOC-TEST-01",
                    "document_version_id": "DV-TEST-01",
                    "title": "Test Policy",
                    "page_number": 1,
                    "clause_ref": "Điều 4.1",
                    "quoted_text": "Mức chiết khấu tối đa B2B <= 12 %.",
                    "evidence_url": "/evidence?passage_id=PSG-TEST-01",
                    "effective_date": "2026-12-01",
                    "owner": "p2-huu-tai",
                }
            ],
        },
    )


def test_ckpa146_local_mode_passes_and_writes_lf_sha256_bundle(tmp_path: Path) -> None:
    """Local harness passes ANS 04 (0% drift) & OPS 08 and emits LF SHA-256 bundle."""
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"
    csv_out = tmp_path / "breakdown.csv"
    sha_out = tmp_path / "SHA256SUMS.txt"

    summary = run_telemetry_verification(
        mode="local",
        json_out=json_out,
        md_out=md_out,
        csv_out=csv_out,
        sha_out=sha_out,
    )

    assert summary["ticket"] == "CKPA-146"
    assert summary["all_passed"] is True
    assert summary["passed_checks"] == summary["total_checks"] == 2

    checks = {c["check_id"]: c for c in summary["checks"]}
    ans04 = checks["ans04_deterministic_critical_fields"]["metrics"]
    assert ans04["packages_audited"] == 3
    assert ans04["delivered_fields_checked"] == 3
    assert ans04["arithmetic_mismatch_count"] == 0
    assert ans04["metadata_mismatch_count"] == 0
    assert ans04["guidance_integrity_error_count"] == 0
    assert ans04["mismatch_rate_percent"] == 0.0

    ops08 = checks["ops08_20_session_cost_meter_and_caps"]["metrics"]
    assert ops08["total_packages"] == 3
    assert ops08["total_llm_calls"] == 4
    assert ops08["hold_count"] == 2
    assert ops08["error_count"] == 1
    assert ops08["distinct_task_ids"] == 2
    assert ops08["tasks_with_retries"] == 1
    assert ops08["retry_attempts_count"] == 1
    assert ops08["repair_attempted_count"] == 1
    assert ops08["repair_succeeded_count"] == 1
    assert ops08["silent_truncation_count"] == 0

    for artifact in (json_out, md_out, csv_out, sha_out):
        raw = artifact.read_bytes()
        assert b"\r\n" not in raw
        assert not raw.startswith(b"\xef\xbb\xbf")

    sha_lines = sha_out.read_text(encoding="utf-8").strip().splitlines()
    assert len(sha_lines) == 3
    for line in sha_lines:
        digest, fname = line.split("  ", maxsplit=1)
        assert hashlib.sha256((tmp_path / fname).read_bytes()).hexdigest() == digest


def test_ans04_audit_fails_closed_on_arithmetic_and_unit_drift() -> None:
    """ANS 04 check catches even small arithmetic or unit/currency drift."""
    auth_cf = _sample_critical_field(value="12", unit="%")
    drifted_item = CriticalFieldItem(
        field_id=auth_cf.id,
        policy_id=auth_cf.policy_id,
        policy_version_id=auth_cf.policy_version_id,
        document_version_id=auth_cf.document_version_id,
        field_name=auth_cf.field_name,
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="12.5",
        unit="VND",
        currency="VND",
        approval_role=auth_cf.approval_role,
        time_limit=auth_cf.time_limit,
        exception_condition=auth_cf.exception_condition,
        source_clause=auth_cf.source_clause,
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    pkg = _sample_pkg(
        guidance_text="Mức chiết khấu tối đa B2B <= 12.5 VND theo Điều 4.1.",
        cf_items=[drifted_item],
    )

    res = audit_ans04_critical_fields(
        package_rows=[pkg],
        authoritative_fields_by_id={auth_cf.id: auth_cf},
        require_non_empty=True,
    )

    assert res.passed is False
    assert res.metrics["arithmetic_mismatch_count"] == 1
    assert res.metrics["metadata_mismatch_count"] == 1
    assert res.metrics["mismatch_rate_percent"] > 0.0


def test_ops08_audit_fails_closed_on_cap_breach_and_silent_truncation() -> None:
    """OPS 08 check detects >2 calls/pkg, >6000 in, >900 out, and silent truncation."""
    pkg = _sample_pkg(status=AnswerStatus.ANSWERED.value, llm_calls_used=3)
    bad_meter = UsageCostMeter(
        id=1,
        month_key="2026-12",
        task_id=pkg.task_id,
        answer_package_id=pkg.id,
        llm_calls=3,
        input_tokens=6050,
        output_tokens=920,
        is_hold=False,
        is_error=False,
        estimated_cost_vnd=120.0,
    )

    res = audit_ops08_telemetry(
        month_key="2026-12",
        cost_rows=[bad_meter],
        package_rows=[pkg],
        audit_rows=[],
        require_non_empty=True,
    )

    assert res.passed is False
    assert res.metrics["calls_per_package_within_cap"] is False
    assert res.metrics["input_tokens_within_cap"] is False
    assert res.metrics["output_tokens_within_cap"] is False
    assert res.metrics["silent_truncation_count"] == 1


def test_db_and_http_modes_reconcile_and_respect_vn_window(tmp_path: Path) -> None:
    """DB window filtering excludes pre-pilot rows and HTTP mode reconciles 1-to-1 with DB."""
    db_path = tmp_path / "pilot.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(db_url)
    Base.metadata.create_all(engine, tables=list(_LOCAL_SQLITE_TABLES))

    auth_cf = _sample_critical_field()
    cf_item = CriticalFieldItem(
        field_id=auth_cf.id,
        policy_id=auth_cf.policy_id,
        policy_version_id=auth_cf.policy_version_id,
        document_version_id=auth_cf.document_version_id,
        field_name=auth_cf.field_name,
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value=auth_cf.value,
        unit=auth_cf.unit,
        currency=auth_cf.currency,
        approval_role=auth_cf.approval_role,
        time_limit=auth_cf.time_limit,
        exception_condition=auth_cf.exception_condition,
        source_clause=auth_cf.source_clause,
        status=PolicyLifecycleStatus.EFFECTIVE,
    )

    with Session(engine) as session:
        session.add(auth_cf)
        # Pre-pilot benchmark row (2026-12-18 23:00 UTC = 2026-12-19 06:00 VN)
        pre_pkg = _sample_pkg(
            answer_id="ANS-PRE-01",
            task_id="TASK-PRE-01",
            cf_items=[cf_item],
        )
        pre_pkg.created_at = datetime(2026, 12, 18, 23, 0, 0, tzinfo=UTC)
        pre_meter = UsageCostMeter(
            month_key="2026-12",
            task_id="TASK-PRE-01",
            answer_package_id="ANS-PRE-01",
            llm_calls=1,
            input_tokens=4000,
            output_tokens=400,
            is_hold=False,
            is_error=False,
            estimated_cost_vnd=20.0,
        )
        pre_meter.created_at = datetime(2026, 12, 18, 23, 0, 0, tzinfo=UTC)

        # In-window pilot row (2026-12-27 02:00 UTC = 2026-12-27 09:00 VN)
        live_pkg = _sample_pkg(
            answer_id="ANS-LIVE-01",
            task_id="TASK-LIVE-01",
            cf_items=[cf_item],
        )
        live_pkg.created_at = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)
        live_meter = UsageCostMeter(
            month_key="2026-12",
            task_id="TASK-LIVE-01",
            answer_package_id="ANS-LIVE-01",
            llm_calls=1,
            input_tokens=3100,
            output_tokens=320,
            is_hold=False,
            is_error=False,
            estimated_cost_vnd=15.0,
        )
        live_meter.created_at = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)

        session.add_all([pre_pkg, live_pkg, pre_meter, live_meter])
        session.add(
            AuditLog(
                actor_id="p4-tra-my",
                actor_role="reader",
                action="answer_execute_pipeline",
                resource_type="answer_package",
                resource_id="ANS-LIVE-01",
                outcome="answered_with_conditions",
                metadata_json={"repair_attempted": False, "guidance_length_status": "ok"},
                created_at=datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC),
            )
        )
        session.commit()
    engine.dispose()

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/audit/cost-meter":
            return httpx.Response(
                200,
                json={
                    "month_key": "2026-12",
                    "total_packages": 2,
                    "package_quota": 1000,
                    "total_llm_calls": 2,
                    "llm_call_quota": 2000,
                    "total_input_tokens": 7100,
                    "total_output_tokens": 720,
                    "hold_count": 0,
                    "error_count": 0,
                    "total_estimated_cost_vnd": 35.0,
                },
            )
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/admin/ops-summary":
            return httpx.Response(200, json={"active_passages_count": 90})
        return httpx.Response(404, json={"detail": "not found"})

    summary = run_telemetry_verification(
        mode="http",
        month_key="2026-12",
        base_url="https://20.46.119.178.sslip.io",
        bearer_token="test-token",
        db_url=db_url,
        window_start_vn="2026-12-19T06:30:00+07:00",
        window_end_vn="2026-12-27T12:00:00+07:00",
        redact_host=True,
        require_non_empty=True,
        http_transport=httpx.MockTransport(_handler),
    )

    assert summary["all_passed"] is True
    assert summary["target_url"] == "<LIVE_PILOT_VM_URL>"
    checks = {c["check_id"]: c for c in summary["checks"]}
    assert checks["ops08_20_session_cost_meter_and_caps"]["metrics"]["total_packages"] == 1
    assert checks["http_db_cost_meter_reconciliation"]["passed"] is True
    assert summary["db_full_month"]["total_packages_all_month"] == 2
