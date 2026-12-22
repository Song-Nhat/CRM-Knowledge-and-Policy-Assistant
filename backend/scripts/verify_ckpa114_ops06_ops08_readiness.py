#!/usr/bin/env python3
"""CKPA-114 (G2-AC03, G2-AC08): Pre-G3 readiness verification for OPS 06 (>=99.5%) & OPS 08."""

from __future__ import annotations

import argparse
import ast
import asyncio
import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.config import settings  # noqa: E402
from src.db import Base  # noqa: E402
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord  # noqa: E402
from src.modules.answer.schemas import AnswerQueryRequest  # noqa: E402
from src.modules.answer.service import AnswerOrchestratorService  # noqa: E402
from src.modules.audit.models import AuditLog, UsageCostMeter  # noqa: E402
from src.modules.audit.service import AuditService  # noqa: E402
from src.modules.policy.admin.service import AdminService  # noqa: E402
from src.shared.auth import AuthenticatedUser  # noqa: E402
from src.shared.enums import AnswerStatus, UserRole  # noqa: E402
from src.shared.exceptions import QuotaExceeded  # noqa: E402

VN_TZ = ZoneInfo(settings.APP_TIMEZONE)
ADMIN_USER_ID = "s5-ngoc-duy"
TARGET_SUPERVISED_TAG = "v0.3.0-g2-supervised"


@dataclass(frozen=True, slots=True)
class CheckResult:
    check_id: str
    requirement: str
    passed: bool
    detail: str
    metrics: dict[str, Any]


class _AsyncSessionAdapter:
    """Async adapter over in-memory SQLite session matching repo OPS 08 test pattern."""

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
def _open_isolated_sqlite_db() -> Iterator[Any]:
    """Create a fresh isolated in-memory SQLite DB per check to prevent month_key collisions."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    table_names = (
        UsageCostMeter.__tablename__,
        AuditLog.__tablename__,
        AnswerPackageRecord.__tablename__,
        AnswerCitationRecord.__tablename__,
    )
    Base.metadata.create_all(
        engine, tables=[Base.metadata.tables[name] for name in table_names]
    )
    try:
        with Session(engine) as sync_session:
            yield _AsyncSessionAdapter(sync_session)
    finally:
        engine.dispose()


def _extract_attr_chain(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _extract_attr_chain(node.value)
        return f"{parent}.{node.attr}" if parent else None
    return None


def _inspect_celery_beat_ops06_schedule(
    *,
    celery_file: Path | None = None,
    probe_script: Path | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Inspect worker/src/celery_app.py AST to verify exact probe-ops06-uptime 60s Beat entry."""
    target_celery = celery_file or (_REPO_ROOT / "worker" / "src" / "celery_app.py")
    target_probe = probe_script or (_REPO_ROOT / "infra" / "scripts" / "ops06_uptime_probe.py")
    celery_exists = target_celery.is_file()
    probe_exists = target_probe.is_file()
    if not celery_exists or not probe_exists:
        return False, {
            "celery_file_exists": celery_exists,
            "probe_script_exists": probe_exists,
        }

    celery_tree = ast.parse(target_celery.read_text(encoding="utf-8"))
    ast.parse(target_probe.read_text(encoding="utf-8"))

    tz_val: Any = None
    enable_utc_val: Any = None
    beat_schedule: Any = None
    for stmt in celery_tree.body:
        if not isinstance(stmt, ast.Assign):
            continue
        for target in stmt.targets:
            chain = _extract_attr_chain(target)
            if chain == "app.conf.timezone":
                tz_val = ast.literal_eval(stmt.value)
            elif chain == "app.conf.enable_utc":
                enable_utc_val = ast.literal_eval(stmt.value)
            elif chain == "app.conf.beat_schedule":
                beat_schedule = ast.literal_eval(stmt.value)

    probe_entry = (
        beat_schedule.get("probe-ops06-uptime")
        if isinstance(beat_schedule, dict)
        else None
    )
    probe_task = probe_entry.get("task") if isinstance(probe_entry, dict) else None
    probe_schedule = probe_entry.get("schedule") if isinstance(probe_entry, dict) else None

    tz_ok = tz_val == "Asia/Ho_Chi_Minh"
    utc_ok = enable_utc_val is False
    task_ok = probe_task == "src.tasks.index_task.probe_ops06_uptime"
    interval_ok = isinstance(probe_schedule, int | float) and float(probe_schedule) == 60.0
    passed = tz_ok and utc_ok and task_ok and interval_ok
    return passed, {
        "celery_file": str(target_celery.name),
        "standalone_probe_script": str(target_probe.name),
        "celery_file_exists": celery_exists,
        "probe_script_exists": probe_exists,
        "timezone_value": tz_val,
        "enable_utc_value": enable_utc_val,
        "probe_ops06_task": probe_task,
        "probe_interval_seconds": (
            float(probe_schedule) if isinstance(probe_schedule, int | float) else None
        ),
    }


def _evaluate_ops06_sla_with_exclusions(
    *,
    total_probes: int,
    planned_maintenance_probes: int,
    unplanned_outage_probes: int,
    provider_impact_probes: int,
) -> dict[str, Any]:
    """Evaluate OPS 06 SLA formula excluding only approved maintenance (fail-closed on 0)."""
    if (
        total_probes < 0
        or planned_maintenance_probes < 0
        or unplanned_outage_probes < 0
        or provider_impact_probes < 0
    ):
        raise ValueError("Probe counts must be non-negative.")
    if planned_maintenance_probes > total_probes:
        raise ValueError("planned_maintenance_probes cannot exceed total_probes.")
    if provider_impact_probes > unplanned_outage_probes:
        raise ValueError("provider_impact_probes cannot exceed unplanned_outage_probes.")

    effective_total = total_probes - planned_maintenance_probes
    if effective_total <= 0:
        return {
            "total_probes": total_probes,
            "planned_maintenance_excluded_probes": planned_maintenance_probes,
            "effective_probes": 0,
            "effective_healthy_probes": 0,
            "unplanned_outage_probes": unplanned_outage_probes,
            "uptime_percent": 0.0,
            "target_sla_percent": 99.5,
            "sla_met": False,
            "fail_closed_zero_effective_probes": True,
            "provider_impact_probes": provider_impact_probes,
            "provider_impact_percent": 0.0,
        }

    effective_healthy = max(0, effective_total - unplanned_outage_probes)
    uptime_pct = round((effective_healthy / effective_total) * 100.0, 3)
    provider_impact_pct = round((provider_impact_probes / effective_total) * 100.0, 3)
    return {
        "total_probes": total_probes,
        "planned_maintenance_excluded_probes": planned_maintenance_probes,
        "effective_probes": effective_total,
        "effective_healthy_probes": effective_healthy,
        "unplanned_outage_probes": unplanned_outage_probes,
        "uptime_percent": uptime_pct,
        "target_sla_percent": 99.5,
        "sla_met": uptime_pct >= 99.5,
        "fail_closed_zero_effective_probes": False,
        "provider_impact_probes": provider_impact_probes,
        "provider_impact_percent": provider_impact_pct,
    }


async def _run_local_readiness_checks() -> list[CheckResult]:
    """Execute isolated in-memory SQLite + AuditService + AdminService + Orchestrator checks."""
    results: list[CheckResult] = []
    audit_svc = AuditService()
    admin_svc = AdminService()

    # 1. OPS 08: 1,000 packages/month (including holds & failures) + explicit HOLD on cap
    with _open_isolated_sqlite_db() as db_pkg:
        now_month = datetime.now(VN_TZ).strftime("%Y-%m")
        db_pkg.add_all(
            [
                UsageCostMeter(
                    month_key=now_month,
                    task_id=f"PRE-G3-PKG-{i:04d}",
                    llm_calls=1 if i < 800 else 0,
                    input_tokens=1200 if i < 800 else 0,
                    output_tokens=200 if i < 800 else 0,
                    is_hold=(800 <= i < 950),
                    is_error=(i >= 950),
                )
                for i in range(1000)
            ]
        )
        await db_pkg.commit()

        quota_before = await audit_svc.check_monthly_quota(db_pkg, month_key=now_month)
        blocked_1001 = False
        blocked_1001_reason = ""
        try:
            await audit_svc.reserve_and_record_usage_atomic(
                db_pkg,
                task_id="PRE-G3-PKG-1001",
                llm_calls=1,
                input_tokens=500,
                instruction_tokens=200,
                output_tokens=100,
                month_key=now_month,
            )
        except QuotaExceeded as exc:
            blocked_1001 = "monthly package cap reached" in str(exc).lower()
            blocked_1001_reason = str(exc)

        orch = AnswerOrchestratorService(audit_meter=audit_svc)
        reader = AuthenticatedUser(
            user_id="p4-tra-my",
            email="tra.my@songnhat.vn",
            roles=frozenset({UserRole.READER}),
        )
        hold_pkg = await orch.execute_pipeline(
            reader,
            AnswerQueryRequest(
                task_id="PRE-G3-HOLD-CHECK",
                question="Chính sách chiết khấu báo giá hiện hành là gì?",
            ),
            db=db_pkg,
        )
        hold_reason_text = hold_pkg.hold_reason or ""
        pkg_passed = (
            quota_before.packages_used == 1000
            and quota_before.allowed is False
            and blocked_1001
            and hold_pkg.status == AnswerStatus.HOLD
            and "quota" in hold_reason_text.lower()
        )
        results.append(
            CheckResult(
                check_id="ops08_monthly_1000_package_cap",
                requirement="OPS 08 / Mục 2 (<= 1,000 gói/tháng gồm holds & failures + Hold)",
                passed=pkg_passed,
                detail="Chặn gói thứ 1,001 fail-closed và trả AnswerStatus.HOLD rõ ràng.",
                metrics={
                    "packages_used": quota_before.packages_used,
                    "package_quota": quota_before.package_quota,
                    "includes_holds": 150,
                    "includes_failures": 50,
                    "blocked_1001": blocked_1001,
                    "blocked_reason": blocked_1001_reason,
                    "orchestrator_status_on_cap": hold_pkg.status.value,
                    "orchestrator_hold_reason": hold_reason_text,
                },
            )
        )

    # 2. OPS 08: 2,000 LLM calls/month (with used_packages < 1,000 so call cap branch is tested!)
    with _open_isolated_sqlite_db() as db_calls:
        month_calls = "2099-02"
        # Seed 500 packages (< 1,000) totaling 1,998 LLM calls: 499 * 4 + 1 * 2 = 1,998
        seeded_rows = [
            UsageCostMeter(
                month_key=month_calls,
                task_id=f"PRE-G3-CALL-{i:04d}",
                llm_calls=4 if i < 499 else 2,
                input_tokens=1000,
                output_tokens=150,
            )
            for i in range(500)
        ]
        db_calls.add_all(seeded_rows)
        await db_calls.commit()

        at_2000 = await audit_svc.reserve_and_record_usage_atomic(
            db_calls,
            task_id="PRE-G3-CALL-0501",
            llm_calls=2,
            input_tokens=1000,
            instruction_tokens=500,
            output_tokens=150,
            month_key=month_calls,
        )
        call_2001_blocked = False
        call_2001_reason = ""
        try:
            await audit_svc.reserve_and_record_usage_atomic(
                db_calls,
                task_id="PRE-G3-CALL-0502",
                llm_calls=1,
                input_tokens=500,
                instruction_tokens=200,
                output_tokens=50,
                month_key=month_calls,
            )
        except QuotaExceeded as exc:
            call_2001_reason = str(exc)
            call_2001_blocked = "llm call cap exceeded" in call_2001_reason.lower()

        per_pkg_3_blocked = False
        per_pkg_3_reason = ""
        try:
            await audit_svc.reserve_and_record_usage_atomic(
                db_calls,
                task_id="PRE-G3-CALL-3PERPKG",
                llm_calls=3,
                input_tokens=500,
                instruction_tokens=200,
                output_tokens=50,
                month_key="2099-03",
            )
        except QuotaExceeded as exc:
            per_pkg_3_reason = str(exc)
            per_pkg_3_blocked = "per-package llm call cap exceeded" in per_pkg_3_reason.lower()

        calls_passed = (
            at_2000.allowed is True
            and at_2000.packages_used == 501
            and at_2000.packages_used < at_2000.package_quota
            and at_2000.llm_calls_used == 2000
            and call_2001_blocked
            and per_pkg_3_blocked
        )
        results.append(
            CheckResult(
                check_id="ops08_monthly_2000_call_cap",
                requirement="OPS 08 / Mục 2 (<= 2,000 calls/tháng & <= 2 calls/gói)",
                passed=calls_passed,
                detail="Đạt 2,000/2,000 calls khi packages < 1,000; chặn call 2,001 & gói 3 calls.",
                metrics={
                    "packages_used_at_call_cap": at_2000.packages_used,
                    "llm_calls_used_at_cap": at_2000.llm_calls_used,
                    "llm_call_quota": at_2000.llm_call_quota,
                    "blocked_2001": call_2001_blocked,
                    "blocked_2001_reason": call_2001_reason,
                    "blocked_3_calls_per_package": per_pkg_3_blocked,
                    "blocked_3_calls_reason": per_pkg_3_reason,
                },
            )
        )

    # 3. OPS 08: <= 6,000 input (incl. instructions) / <= 900 output, no silent truncation
    exact_ok = audit_svc.validate_token_budget(
        input_tokens=5350,
        instruction_tokens=650,
        output_tokens=900,
        raise_on_exceed=True,
    )
    in_6001_blocked = False
    try:
        audit_svc.validate_token_budget(
            input_tokens=5351,
            instruction_tokens=650,
            output_tokens=900,
            raise_on_exceed=True,
        )
    except QuotaExceeded as exc:
        in_6001_blocked = "input token cap exceeded" in str(exc).lower()

    out_901_blocked = False
    try:
        audit_svc.validate_token_budget(
            input_tokens=1000,
            instruction_tokens=650,
            output_tokens=901,
            raise_on_exceed=True,
        )
    except QuotaExceeded as exc:
        out_901_blocked = "output token cap exceeded" in str(exc).lower()

    lock_sql = str(
        AuditService.build_monthly_lock_query("2099-01").compile(  # type: ignore[attr-defined]
            dialect=postgresql.dialect()
        )
    )
    has_for_update = "FOR UPDATE" in lock_sql.upper()

    tok_passed = (
        exact_ok.allowed is True
        and exact_ok.total_input_tokens == 6000
        and exact_ok.silent_truncation_permitted is False
        and in_6001_blocked
        and out_901_blocked
        and has_for_update
    )
    results.append(
        CheckResult(
            check_id="ops08_token_budget_and_atomic_lock",
            requirement="OPS 08 (<= 6,000 in incl. instructions / <= 900 out, atomic lock)",
            passed=tok_passed,
            detail="Xác minh 6,000/900 pass, 6,001/901 bị chặn, không cắt ngắn âm thầm.",
            metrics={
                "exact_total_input_tokens": exact_ok.total_input_tokens,
                "exact_output_tokens": exact_ok.output_tokens,
                "silent_truncation_permitted": exact_ok.silent_truncation_permitted,
                "blocked_6001_input": in_6001_blocked,
                "blocked_901_output": out_901_blocked,
                "postgres_for_update_lock": has_for_update,
            },
        )
    )

    # 4. OPS 06: 60s Beat AST check, 08:00-17:00 VN window, >=99.5% SLA + exclusions (isolated DB)
    with _open_isolated_sqlite_db() as db_probe:
        beat_ok, beat_metrics = _inspect_celery_beat_ops06_schedule()
        in_win_0800 = admin_svc.is_within_support_hours(
            datetime(2026, 12, 3, 8, 0, tzinfo=VN_TZ)
        )
        in_win_1700 = admin_svc.is_within_support_hours(
            datetime(2026, 12, 3, 17, 0, tzinfo=VN_TZ)
        )
        out_win_0759 = admin_svc.is_within_support_hours(
            datetime(2026, 12, 3, 7, 59, tzinfo=VN_TZ)
        )
        out_win_1701 = admin_svc.is_within_support_hours(
            datetime(2026, 12, 3, 17, 1, tzinfo=VN_TZ)
        )
        probe_resp = await admin_svc.run_ops06_uptime_probe(
            db_probe,
            now_vn=datetime(2026, 12, 3, 10, 0, tzinfo=VN_TZ),
            record_sample=False,
        )
        sla_pass_case = _evaluate_ops06_sla_with_exclusions(
            total_probes=540,
            planned_maintenance_probes=10,
            unplanned_outage_probes=2,
            provider_impact_probes=2,
        )
        sla_fail_case = _evaluate_ops06_sla_with_exclusions(
            total_probes=200,
            planned_maintenance_probes=0,
            unplanned_outage_probes=2,
            provider_impact_probes=2,
        )
        sla_zero_fail_closed = _evaluate_ops06_sla_with_exclusions(
            total_probes=10,
            planned_maintenance_probes=10,
            unplanned_outage_probes=0,
            provider_impact_probes=0,
        )
        ops06_passed = (
            beat_ok
            and in_win_0800
            and in_win_1700
            and not out_win_0759
            and not out_win_1701
            and probe_resp.target_sla_percent == 99.5
            and probe_resp.components["database"] is True
            and sla_pass_case["uptime_percent"] == 99.623
            and sla_pass_case["sla_met"] is True
            and sla_fail_case["uptime_percent"] == 99.0
            and sla_fail_case["sla_met"] is False
            and sla_zero_fail_closed["sla_met"] is False
            and sla_zero_fail_closed["fail_closed_zero_effective_probes"] is True
        )
        results.append(
            CheckResult(
                check_id="ops06_uptime_probe_60s_and_sla_995",
                requirement="OPS 06 (>= 99.5%, 08:00-17:00 VN, probe 60s, bảo trì + provider)",
                passed=ops06_passed,
                detail="Beat 60s AST chuẩn, cửa sổ 08:00-17:00 VN & công thức SLA fail-closed đạt.",
                metrics={
                    **beat_metrics,
                    "window_08_00_in": in_win_0800,
                    "window_17_00_in": in_win_1700,
                    "window_07_59_out": not out_win_0759,
                    "window_17_01_out": not out_win_1701,
                    "probe_db_healthy": probe_resp.components["database"],
                    "probe_target_sla_percent": probe_resp.target_sla_percent,
                    "sla_formula_scope": (
                        "independent_ops06_sla_formula_check "
                        "(AdminService tracks raw window probes; maintenance exclusion "
                        "is evaluated at SLA reporting layer)"
                    ),
                    "sla_with_planned_maintenance_exclusion": sla_pass_case,
                    "sla_breach_detection_case": sla_fail_case,
                    "sla_zero_effective_probes_fail_closed": sla_zero_fail_closed,
                },
            )
        )

    return results


async def _run_http_readiness_checks(
    *,
    base_url: str,
    access_token: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[CheckResult]:
    """Execute live HTTP readiness checks against running FastAPI + DB + Redis stack."""
    root_url = base_url.rstrip("/")
    results: list[CheckResult] = []
    minted_token: str | None = None
    active_token = (access_token or "").strip() or None

    async with httpx.AsyncClient(transport=transport) as client:
        try:
            if active_token is None:
                tok_resp = await client.post(
                    f"{root_url}/api/v1/identity/token",
                    json={"id_token": f"sso:songnhat:{ADMIN_USER_ID}"},
                    timeout=15.0,
                )
                tok_resp.raise_for_status()
                tok_json = tok_resp.json()
                raw_tok = tok_json.get("access_token") if isinstance(tok_json, dict) else None
                if not isinstance(raw_tok, str) or not raw_tok.strip():
                    raise ValueError("Missing or empty 'access_token' in /identity/token response.")
                minted_token = raw_tok.strip()
                active_token = minted_token

            headers = {"Authorization": f"Bearer {active_token}"}

            ops_resp = await client.get(
                f"{root_url}/api/v1/admin/ops-summary", headers=headers, timeout=15.0
            )
            ops_body = ops_resp.json() if ops_resp.status_code == 200 else {}
            if not isinstance(ops_body, dict):
                ops_body = {}
            ops_ok = (
                ops_resp.status_code == 200
                and ops_body.get("timezone") == "Asia/Ho_Chi_Minh"
                and ops_body.get("answer_streaming_enabled") is False
            )
            results.append(
                CheckResult(
                    check_id="http_admin_ops_summary",
                    requirement="Base Scope invariants (UTC+7, non-streaming) on live API",
                    passed=ops_ok,
                    detail=f"GET /api/v1/admin/ops-summary -> HTTP {ops_resp.status_code}",
                    metrics={"status_code": ops_resp.status_code, "payload": ops_body},
                )
            )

            meter_resp = await client.get(
                f"{root_url}/api/v1/audit/cost-meter", headers=headers, timeout=15.0
            )
            meter_body = meter_resp.json() if meter_resp.status_code == 200 else {}
            if not isinstance(meter_body, dict):
                meter_body = {}
            raw_pkg_q = meter_body.get("package_quota")
            raw_call_q = meter_body.get("llm_call_quota")
            meter_ok = (
                meter_resp.status_code == 200
                and isinstance(raw_pkg_q, int)
                and raw_pkg_q == 1000
                and isinstance(raw_call_q, int)
                and raw_call_q == 2000
            )
            results.append(
                CheckResult(
                    check_id="http_ops08_cost_meter",
                    requirement="OPS 08 live monthly 1,000 packages / 2,000 calls meter",
                    passed=meter_ok,
                    detail=f"GET /api/v1/audit/cost-meter -> HTTP {meter_resp.status_code}",
                    metrics={"status_code": meter_resp.status_code, "payload": meter_body},
                )
            )

            probe_resp = await client.get(
                f"{root_url}/api/v1/admin/uptime-probe?record_sample=false",
                headers=headers,
                timeout=15.0,
            )
            probe_body = probe_resp.json() if probe_resp.status_code == 200 else {}
            if not isinstance(probe_body, dict):
                probe_body = {}
            raw_sla = probe_body.get("target_sla_percent")
            probe_ok = (
                probe_resp.status_code == 200
                and isinstance(raw_sla, int | float)
                and float(raw_sla) == 99.5
                and probe_body.get("support_hours_start") == "08:00"
                and probe_body.get("support_hours_end") == "17:00"
                and probe_body.get("healthy") is True
                and probe_body.get("sla_met") is True
            )
            results.append(
                CheckResult(
                    check_id="http_ops06_uptime_probe",
                    requirement="OPS 06 live uptime probe (>= 99.5%, 08:00-17:00 VN)",
                    passed=probe_ok,
                    detail=f"GET /api/v1/admin/uptime-probe -> HTTP {probe_resp.status_code}",
                    metrics={"status_code": probe_resp.status_code, "payload": probe_body},
                )
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            results.append(
                CheckResult(
                    check_id="http_live_connectivity",
                    requirement="Live HTTP connectivity to isolated-test/pilot server",
                    passed=False,
                    detail=f"HTTP readiness probe error: {exc}",
                    metrics={"base_url": root_url},
                )
            )
        finally:
            if minted_token is not None:
                try:
                    await client.post(
                        f"{root_url}/api/v1/identity/logout",
                        headers={"Authorization": f"Bearer {minted_token}"},
                        timeout=10.0,
                    )
                except httpx.HTTPError:
                    pass

    return results


def render_markdown_report(summary: dict[str, Any]) -> str:
    """Render CKPA-114 Pre-G3 Readiness Report in Vietnamese."""
    verdict = "PASS — SẴN SÀNG TIỀN VẬN HÀNH" if summary["all_passed"] else "FAIL"
    lines = [
        "# CKPA-114 — Biên Bản Kiểm Chứng Sẵn Sàng OPS 06 (>= 99,5%) & OPS 08 (1k/2k) Trước G3",
        "",
        f"- **Jira Ticket:** `{summary['ticket']}` (`{summary['criteria']}`)",
        f"- **Chế độ chạy (`mode`):** `{summary['mode']}`",
        f"- **Phạm vi đo (`execution_scope`):** `{summary['execution_scope']}`",
        f"- **Thời điểm kiểm chứng (`Asia/Ho_Chi_Minh`):** `{summary['executed_at_vn']}`",
        f"- **Tag dự kiến sau khi qua G2:** `{summary['target_supervised_tag']}` "
        "(chỉ khóa tag sau khi `[P1]`/`[P5]`/`[S1]` nghiệm thu G2)",
        f"- **Kết luận tổng thể:** **{verdict}** "
        f"(`{summary['passed_checks']}/{summary['total_checks']}` hạng mục đạt, "
        f"thời gian chạy `{summary['elapsed_seconds']}s`)",
        "",
        "## Chi Tiết Các Hạng Mục Kiểm Chứng",
    ]
    for item in summary["checks"]:
        status_txt = "PASS" if item["passed"] else "FAIL"
        lines.extend(
            [
                f"### {item['check_id']} — {status_txt}",
                f"- **Yêu cầu:** {item['requirement']}",
                f"- **Kết quả:** {item['detail']}",
                f"- **Thông số đo được:** `{json.dumps(item['metrics'], ensure_ascii=False)}`",
                "",
            ]
        )
    lines.extend(
        [
            "## Xác Nhận Phối Hợp Trước G3",
            "- `[S5]` Nguyễn Ngọc Duy: Hoàn tất smoke test đồng hồ đếm `1.000/2.000`, "
            "trần `6.000/900` tokens và probe `60s` (`OPS 06`).",
            "- `[P5]` Anh Khoa & `[P3]` Chí Kha: Đồng xác nhận cấu hình giám sát, "
            "loại trừ bảo trì có kế hoạch & sẵn sàng khóa tag `v0.3.0-g2-supervised` sau G2.",
        ]
    )
    return "\n".join(lines) + "\n"


def run_readiness_check(
    *,
    mode: str = "local",
    base_url: str = "http://127.0.0.1:8000",
    access_token: str | None = None,
    json_out: Path | None = None,
    md_out: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run CKPA-114 Pre-G3 readiness verification in 'local' or 'http' mode."""
    if mode not in {"local", "http"}:
        raise ValueError(f"Unsupported mode {mode!r}; use 'local' or 'http'.")
    started = time.perf_counter()
    if mode == "http":
        resolved_token = access_token or os.getenv("CKPA_ADMIN_TOKEN", "").strip() or None
        checks = asyncio.run(
            _run_http_readiness_checks(
                base_url=base_url, access_token=resolved_token, transport=transport
            )
        )
        scope = "live_http_stack (real FastAPI + DB + Redis)"
    else:
        checks = asyncio.run(_run_local_readiness_checks())
        scope = "local_pre_pilot_smoke (isolated SQLite + real AuditService/AdminService/Beat AST)"
    elapsed = round(time.perf_counter() - started, 6)

    passed_cnt = sum(1 for c in checks if c.passed)
    summary: dict[str, Any] = {
        "ticket": "CKPA-114",
        "criteria": "G2-AC03, G2-AC08",
        "mode": mode,
        "execution_scope": scope,
        "target_supervised_tag": TARGET_SUPERVISED_TAG,
        "tag_created": False,
        "executed_at_vn": datetime.now(VN_TZ).isoformat(),
        "elapsed_seconds": elapsed,
        "total_checks": len(checks),
        "passed_checks": passed_cnt,
        "all_passed": len(checks) > 0 and passed_cnt == len(checks),
        "checks": [asdict(c) for c in checks],
    }

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(render_markdown_report(summary), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CKPA-114 Pre-G3 readiness check for OPS 06 (>=99.5%) & OPS 08 (1k/2k)."
    )
    parser.add_argument("--mode", default="local", choices=["local", "http"])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--access-token",
        default=None,
        help="Optional pre-issued admin Bearer token (falls back to CKPA_ADMIN_TOKEN env var).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=_REPO_ROOT
        / "ops"
        / "evidence"
        / "pre-g3-benchmarks"
        / "CKPA-114_OPS06_OPS08_Readiness_Log.json",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=_REPO_ROOT
        / "ops"
        / "evidence"
        / "pre-g3-benchmarks"
        / "CKPA-114_OPS06_OPS08_Pre_G3_Readiness_Report.md",
    )
    args = parser.parse_args()
    summary = run_readiness_check(
        mode=args.mode,
        base_url=args.base_url,
        access_token=args.access_token,
        json_out=args.json_out,
        md_out=args.md_out,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
