#!/usr/bin/env python3
"""CKPA-146 (G3-AC03, G3-AC05): 20-Session ANS 04 & OPS 08 Telemetry Closure Verifier."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.config import settings  # noqa: E402
from src.db import Base  # noqa: E402
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord  # noqa: E402
from src.modules.answer.schemas import AnswerCitation, CriticalFieldItem  # noqa: E402
from src.modules.answer.validation.service import (  # noqa: E402
    ValidationService,
    _normalize_numeric_token,
)
from src.modules.audit.models import AuditLog, UsageCostMeter  # noqa: E402
from src.modules.knowledge.models import Document, DocumentVersion, Passage  # noqa: E402
from src.modules.policy.models import CriticalField, Policy, PolicyVersion  # noqa: E402
from src.shared.enums import (  # noqa: E402
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
)
from src.shared.token_budget_guard import evaluate_token_budget  # noqa: E402

VN_TZ = ZoneInfo(settings.APP_TIMEZONE)
_ANSWERED_STATUSES: frozenset[str] = frozenset(
    {AnswerStatus.ANSWERED.value, AnswerStatus.ANSWERED_WITH_CONDITIONS.value}
)
_NUMERIC_FIELD_TYPES: frozenset[str] = frozenset(
    {
        CriticalFieldType.NUMBER.value,
        CriticalFieldType.CURRENCY.value,
        CriticalFieldType.DURATION.value,
    }
)
_LOCAL_SQLITE_TABLES: tuple[Any, ...] = (
    Document.__table__,
    DocumentVersion.__table__,
    Policy.__table__,
    PolicyVersion.__table__,
    Passage.__table__,
    CriticalField.__table__,
    AnswerPackageRecord.__table__,
    AnswerCitationRecord.__table__,
    UsageCostMeter.__table__,
    AuditLog.__table__,
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    check_id: str
    requirement: str
    passed: bool
    detail: str
    metrics: dict[str, Any]


def _to_sync_db_url(database_url: str) -> str:
    """Normalize asyncpg/postgres DSNs to sync SQLAlchemy driver URLs for read-only CLI use."""
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql+asyncpg://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if database_url.startswith("sqlite+aiosqlite://"):
        return "sqlite+pysqlite://" + database_url.removeprefix("sqlite+aiosqlite://")
    return database_url


def _to_vn_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(VN_TZ)


def _in_vn_window(
    dt: datetime | None,
    *,
    window_start: datetime | None,
    window_end: datetime | None,
) -> bool:
    if window_start is None and window_end is None:
        return True
    dt_vn = _to_vn_dt(dt)
    if dt_vn is None:
        return False
    if window_start is not None and dt_vn < window_start:
        return False
    if window_end is not None and dt_vn > window_end:
        return False
    return True


def _parse_optional_vn_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=VN_TZ)
    return parsed.astimezone(VN_TZ)


def _normalize_optional_str(value: str | None) -> str:
    return (value or "").strip().lower()


def _parse_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace(" ", "").replace(",", "")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _values_arithmetically_equal(
    expected_raw: str,
    observed_raw: str,
    *,
    field_type: str,
    operator: str,
) -> bool:
    """Compare authoritative vs delivered critical-field values with 0% numeric tolerance."""
    exp_clean = expected_raw.strip()
    obs_clean = observed_raw.strip()
    if field_type not in _NUMERIC_FIELD_TYPES:
        return exp_clean == obs_clean

    if operator == ComparisonOperator.BETWEEN.value or ";" in exp_clean or ";" in obs_clean:
        exp_parts = [p.strip() for p in exp_clean.split(";") if p.strip()]
        obs_parts = [p.strip() for p in obs_clean.split(";") if p.strip()]
        if len(exp_parts) != len(obs_parts) or not exp_parts:
            return False
        return all(
            _values_arithmetically_equal(
                ep, op, field_type=field_type, operator=ComparisonOperator.EQ.value
            )
            for ep, op in zip(exp_parts, obs_parts, strict=True)
        )

    exp_dec = _parse_decimal(exp_clean)
    obs_dec = _parse_decimal(obs_clean)
    if exp_dec is not None and obs_dec is not None:
        return exp_dec == obs_dec
    return _normalize_numeric_token(exp_clean) == _normalize_numeric_token(obs_clean)


def audit_ans04_critical_fields(
    *,
    package_rows: list[AnswerPackageRecord],
    authoritative_fields_by_id: dict[str, CriticalField],
    require_non_empty: bool = False,
) -> CheckResult:
    """Verify 0% arithmetic/metadata drift on ANS 04 critical fields across AnswerPackages."""
    validator = ValidationService()
    packages_with_cfs = 0
    delivered_fields_checked = 0
    guidance_checks_run = 0
    arithmetic_mismatches: list[dict[str, Any]] = []
    metadata_mismatches: list[dict[str, Any]] = []
    guidance_integrity_errors: list[dict[str, Any]] = []

    for pkg in package_rows:
        payload = pkg.package_payload if isinstance(pkg.package_payload, dict) else {}
        raw_cfs = payload.get("critical_fields") or []
        raw_citations = payload.get("citations") or []

        if not isinstance(raw_cfs, list):
            metadata_mismatches.append(
                {
                    "answer_id": pkg.id,
                    "task_id": pkg.task_id,
                    "reason": "package_payload.critical_fields is not a list",
                }
            )
            continue

        parsed_cfs: list[CriticalFieldItem] = []
        if raw_cfs:
            packages_with_cfs += 1

        for item_raw in raw_cfs:
            delivered_fields_checked += 1
            try:
                cf_item = CriticalFieldItem.model_validate(item_raw)
            except Exception as exc:
                metadata_mismatches.append(
                    {
                        "answer_id": pkg.id,
                        "task_id": pkg.task_id,
                        "reason": f"Invalid CriticalFieldItem schema: {type(exc).__name__}",
                    }
                )
                continue
            parsed_cfs.append(cf_item)

            auth = authoritative_fields_by_id.get(cf_item.field_id)
            if auth is None:
                metadata_mismatches.append(
                    {
                        "answer_id": pkg.id,
                        "task_id": pkg.task_id,
                        "field_id": cf_item.field_id,
                        "reason": "Authoritative CriticalField missing in DB",
                    }
                )
                continue

            if not _values_arithmetically_equal(
                auth.value,
                cf_item.value,
                field_type=auth.field_type,
                operator=auth.operator,
            ):
                arithmetic_mismatches.append(
                    {
                        "answer_id": pkg.id,
                        "task_id": pkg.task_id,
                        "field_id": cf_item.field_id,
                        "field_name": auth.field_name,
                        "expected_value": auth.value,
                        "delivered_value": cf_item.value,
                    }
                )

            field_diffs: list[str] = []
            if auth.policy_id != cf_item.policy_id:
                field_diffs.append("policy_id")
            if auth.policy_version_id != cf_item.policy_version_id:
                field_diffs.append("policy_version_id")
            if auth.document_version_id != cf_item.document_version_id:
                field_diffs.append("document_version_id")
            if auth.field_type != cf_item.field_type.value:
                field_diffs.append("field_type")
            if auth.operator != cf_item.operator.value:
                field_diffs.append("operator")
            if _normalize_optional_str(auth.unit) != _normalize_optional_str(cf_item.unit):
                field_diffs.append("unit")
            if _normalize_optional_str(auth.currency) != _normalize_optional_str(cf_item.currency):
                field_diffs.append("currency")
            if _normalize_optional_str(auth.approval_role) != _normalize_optional_str(
                cf_item.approval_role
            ):
                field_diffs.append("approval_role")
            if _normalize_optional_str(auth.time_limit) != _normalize_optional_str(
                cf_item.time_limit
            ):
                field_diffs.append("time_limit")
            if _normalize_optional_str(auth.exception_condition) != _normalize_optional_str(
                cf_item.exception_condition
            ):
                field_diffs.append("exception_condition")
            if field_diffs:
                metadata_mismatches.append(
                    {
                        "answer_id": pkg.id,
                        "task_id": pkg.task_id,
                        "field_id": cf_item.field_id,
                        "mismatched_attributes": field_diffs,
                    }
                )

        if pkg.status in _ANSWERED_STATUSES and parsed_cfs:
            guidance_checks_run += 1
            cited_clauses: set[str] = set()
            cited_dvs: set[str] = set()
            if isinstance(raw_citations, list):
                for cit_raw in raw_citations:
                    try:
                        cit = AnswerCitation.model_validate(cit_raw)
                        if cit.clause_ref.strip():
                            cited_clauses.add(cit.clause_ref.strip())
                        if cit.document_version_id.strip():
                            cited_dvs.add(cit.document_version_id.strip())
                    except Exception:
                        continue
            errs = validator.verify_critical_fields_integrity(
                pkg.guidance_text,
                parsed_cfs,
                cited_clause_refs=cited_clauses or None,
                cited_document_version_ids=cited_dvs or None,
            )
            if errs:
                guidance_integrity_errors.append(
                    {
                        "answer_id": pkg.id,
                        "task_id": pkg.task_id,
                        "errors": list(errs),
                    }
                )

    total_violations = (
        len(arithmetic_mismatches) + len(metadata_mismatches) + len(guidance_integrity_errors)
    )
    mismatch_rate_pct = (
        round((total_violations / delivered_fields_checked) * 100.0, 4)
        if delivered_fields_checked > 0
        else 0.0
    )
    non_empty_ok = (len(package_rows) > 0) if require_non_empty else True
    passed = non_empty_ok and total_violations == 0

    return CheckResult(
        check_id="ans04_deterministic_critical_fields",
        requirement="ANS 04 (0% arithmetic/metadata drift on deterministic critical fields)",
        passed=passed,
        detail=(
            f"audited_packages={len(package_rows)}, fields_checked={delivered_fields_checked}, "
            f"arithmetic_mismatches={len(arithmetic_mismatches)}, "
            f"metadata_mismatches={len(metadata_mismatches)}, "
            f"guidance_errors={len(guidance_integrity_errors)}, "
            f"mismatch_rate_percent={mismatch_rate_pct}"
        ),
        metrics={
            "packages_audited": len(package_rows),
            "packages_with_critical_fields": packages_with_cfs,
            "delivered_fields_checked": delivered_fields_checked,
            "guidance_integrity_checks_run": guidance_checks_run,
            "arithmetic_mismatch_count": len(arithmetic_mismatches),
            "metadata_mismatch_count": len(metadata_mismatches),
            "guidance_integrity_error_count": len(guidance_integrity_errors),
            "total_violations": total_violations,
            "mismatch_rate_percent": mismatch_rate_pct,
            "sample_arithmetic_mismatches": arithmetic_mismatches[:10],
            "sample_metadata_mismatches": metadata_mismatches[:10],
            "sample_guidance_errors": guidance_integrity_errors[:10],
        },
    )


def audit_ops08_telemetry(
    *,
    month_key: str,
    cost_rows: list[UsageCostMeter],
    package_rows: list[AnswerPackageRecord],
    audit_rows: list[AuditLog],
    max_packages: int | None = None,
    max_calls: int | None = None,
    max_calls_per_package: int | None = None,
    max_input_tokens: int | None = None,
    max_output_tokens: int | None = None,
    require_non_empty: bool = False,
) -> CheckResult:
    """Verify OPS 08 caps and full all-attempt (holds/failures/retries/tokens) accounting."""
    pkg_cap = settings.ANSWER_MAX_PACKAGES_PER_MONTH if max_packages is None else max_packages
    call_cap = settings.LLM_MAX_CALLS_PER_MONTH if max_calls is None else max_calls
    per_pkg_call_cap = (
        settings.LLM_MAX_CALLS_PER_PACKAGE
        if max_calls_per_package is None
        else max_calls_per_package
    )
    in_tok_cap = settings.LLM_MAX_INPUT_TOKENS if max_input_tokens is None else max_input_tokens
    out_tok_cap = settings.LLM_MAX_OUTPUT_TOKENS if max_output_tokens is None else max_output_tokens

    pkg_by_id: dict[str, AnswerPackageRecord] = {pkg.id: pkg for pkg in package_rows}
    status_counts: Counter[str] = Counter(pkg.status for pkg in package_rows)

    total_packages = len(cost_rows)
    total_llm_calls = sum(int(r.llm_calls) for r in cost_rows)
    total_input_tokens = sum(int(r.input_tokens) for r in cost_rows)
    total_output_tokens = sum(int(r.output_tokens) for r in cost_rows)
    meter_hold_count = sum(1 for r in cost_rows if r.is_hold)
    meter_error_count = sum(1 for r in cost_rows if r.is_error)
    total_cost_vnd = round(sum(float(r.estimated_cost_vnd or 0.0) for r in cost_rows), 4)

    max_calls_meter = max((int(r.llm_calls) for r in cost_rows), default=0)
    max_calls_pkg = max((int(p.llm_calls_used) for p in package_rows), default=0)
    max_calls_observed = max(max_calls_meter, max_calls_pkg)
    avg_calls_per_package = round(total_llm_calls / total_packages, 4) if total_packages else 0.0

    max_in_observed = max((int(r.input_tokens) for r in cost_rows), default=0)
    max_out_observed = max((int(r.output_tokens) for r in cost_rows), default=0)

    over_cap_token_rows: list[dict[str, Any]] = []
    silent_truncation_rows: list[dict[str, Any]] = []
    over_calls_per_pkg_rows: list[dict[str, Any]] = []

    for r in cost_rows:
        if int(r.llm_calls) > per_pkg_call_cap:
            over_calls_per_pkg_rows.append(
                {
                    "meter_id": r.id,
                    "task_id": r.task_id,
                    "answer_package_id": r.answer_package_id,
                    "llm_calls": int(r.llm_calls),
                }
            )
        verdict = evaluate_token_budget(
            input_tokens=int(r.input_tokens),
            output_tokens=int(r.output_tokens),
            instruction_tokens=0,
            max_input_tokens=in_tok_cap,
            max_output_tokens=out_tok_cap,
            raise_on_exceed=False,
        )
        if verdict.silent_truncation_permitted or not verdict.allowed:
            linked_pkg = pkg_by_id.get(r.answer_package_id or "")
            linked_status = linked_pkg.status if linked_pkg is not None else None
            entry = {
                "meter_id": r.id,
                "task_id": r.task_id,
                "answer_package_id": r.answer_package_id,
                "input_tokens": int(r.input_tokens),
                "output_tokens": int(r.output_tokens),
                "package_status": linked_status,
                "reason": verdict.reason,
            }
            if not verdict.allowed:
                over_cap_token_rows.append(entry)
            if verdict.silent_truncation_permitted or linked_status in _ANSWERED_STATUSES:
                silent_truncation_rows.append(entry)

    # All attempts, holds, failures, and retries / repairs (RFP Muc 12)
    task_counter: Counter[str] = Counter(
        p.task_id for p in package_rows if (p.task_id or "").strip()
    )
    if not task_counter:
        task_counter = Counter(r.task_id for r in cost_rows if (r.task_id or "").strip())
    distinct_task_ids = len(task_counter)
    tasks_with_retries = sum(1 for cnt in task_counter.values() if cnt > 1)
    retry_attempts_count = sum(cnt - 1 for cnt in task_counter.values() if cnt > 1)

    pipeline_audit_rows = [a for a in audit_rows if a.action == "answer_execute_pipeline"]
    repair_attempted_count = sum(
        1 for a in pipeline_audit_rows if bool((a.metadata_json or {}).get("repair_attempted"))
    )
    repair_succeeded_count = sum(
        1 for a in pipeline_audit_rows if bool((a.metadata_json or {}).get("repair_succeeded"))
    )
    guidance_length_counts: Counter[str] = Counter(
        str((a.metadata_json or {}).get("guidance_length_status") or "na")
        for a in pipeline_audit_rows
    )

    non_empty_ok = (total_packages > 0) if require_non_empty else True
    within_pkg_cap = total_packages <= pkg_cap
    within_call_cap = total_llm_calls <= call_cap
    within_per_pkg_calls = max_calls_observed <= per_pkg_call_cap and not over_calls_per_pkg_rows
    within_in_tokens = max_in_observed <= in_tok_cap
    within_out_tokens = max_out_observed <= out_tok_cap
    zero_silent_truncation = len(silent_truncation_rows) == 0

    passed = (
        non_empty_ok
        and within_pkg_cap
        and within_call_cap
        and within_per_pkg_calls
        and within_in_tokens
        and within_out_tokens
        and zero_silent_truncation
    )

    return CheckResult(
        check_id="ops08_20_session_cost_meter_and_caps",
        requirement=(
            "OPS 08 / Mục 2 & Mục 12 (<=1,000 pkgs incl. holds/failures, <=2,000 calls, "
            "<=2 calls/pkg, <=6,000 in / <=900 out incl. instructions, 0% silent truncation)"
        ),
        passed=passed,
        detail=(
            f"month={month_key}, packages={total_packages}/{pkg_cap} "
            f"(holds={meter_hold_count}, errors={meter_error_count}, "
            f"distinct_tasks={distinct_task_ids}, retries={retry_attempts_count}, "
            f"repairs={repair_attempted_count}), calls={total_llm_calls}/{call_cap} "
            f"(max_per_pkg={max_calls_observed}/{per_pkg_call_cap}), "
            f"max_tokens={max_in_observed}/{in_tok_cap} in, "
            f"{max_out_observed}/{out_tok_cap} out, "
            f"silent_truncation={len(silent_truncation_rows)}"
        ),
        metrics={
            "month_key": month_key,
            "total_packages": total_packages,
            "package_quota": pkg_cap,
            "packages_within_quota": within_pkg_cap,
            "total_llm_calls": total_llm_calls,
            "llm_call_quota": call_cap,
            "calls_within_quota": within_call_cap,
            "avg_calls_per_package": avg_calls_per_package,
            "max_calls_per_package_observed": max_calls_observed,
            "max_calls_per_package_cap": per_pkg_call_cap,
            "calls_per_package_within_cap": within_per_pkg_calls,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "max_input_tokens_observed": max_in_observed,
            "max_input_tokens_cap": in_tok_cap,
            "input_tokens_within_cap": within_in_tokens,
            "max_output_tokens_observed": max_out_observed,
            "max_output_tokens_cap": out_tok_cap,
            "output_tokens_within_cap": within_out_tokens,
            "silent_truncation_count": len(silent_truncation_rows),
            "over_cap_token_rows_count": len(over_cap_token_rows),
            "hold_count": meter_hold_count,
            "error_count": meter_error_count,
            "distinct_task_ids": distinct_task_ids,
            "tasks_with_retries": tasks_with_retries,
            "retry_attempts_count": retry_attempts_count,
            "repair_attempted_count": repair_attempted_count,
            "repair_succeeded_count": repair_succeeded_count,
            "guidance_length_status_counts": dict(sorted(guidance_length_counts.items())),
            "package_status_breakdown": dict(sorted(status_counts.items())),
            "total_estimated_cost_vnd": total_cost_vnd,
            "sample_over_cap_token_rows": over_cap_token_rows[:10],
            "sample_silent_truncation_rows": silent_truncation_rows[:10],
            "sample_over_calls_per_pkg_rows": over_calls_per_pkg_rows[:10],
        },
    )


def _fetch_db_telemetry(
    *,
    db_url: str,
    month_key: str,
    window_start_vn: datetime | None,
    window_end_vn: datetime | None,
) -> tuple[
    list[UsageCostMeter],
    list[AnswerPackageRecord],
    list[AuditLog],
    dict[str, CriticalField],
    dict[str, Any],
]:
    """Execute read-only SELECT queries against CKPA database."""
    sync_url = _to_sync_db_url(db_url)
    engine = create_engine(sync_url)
    try:
        with Session(engine) as session:
            all_month_cost = list(
                session.execute(
                    select(UsageCostMeter)
                    .where(UsageCostMeter.month_key == month_key)
                    .order_by(UsageCostMeter.id.asc())
                )
                .scalars()
                .all()
            )
            cost_rows = [
                r
                for r in all_month_cost
                if _in_vn_window(
                    r.created_at, window_start=window_start_vn, window_end=window_end_vn
                )
            ]

            all_packages = list(
                session.execute(
                    select(AnswerPackageRecord).order_by(AnswerPackageRecord.created_at.asc())
                )
                .scalars()
                .all()
            )
            cost_pkg_ids = {
                r.answer_package_id for r in cost_rows if r.answer_package_id is not None
            }
            if window_start_vn is not None or window_end_vn is not None:
                package_rows = [
                    p
                    for p in all_packages
                    if p.id in cost_pkg_ids
                    or _in_vn_window(
                        p.created_at, window_start=window_start_vn, window_end=window_end_vn
                    )
                ]
            else:
                package_rows = [
                    p
                    for p in all_packages
                    if p.id in cost_pkg_ids
                    or (
                        (_to_vn_dt(p.created_at) is not None)
                        and (_to_vn_dt(p.created_at).strftime("%Y-%m") == month_key)  # type: ignore[union-attr]
                    )
                ]

            all_audits = list(
                session.execute(select(AuditLog).order_by(AuditLog.id.asc())).scalars().all()
            )
            audit_rows = [
                a
                for a in all_audits
                if _in_vn_window(
                    a.created_at, window_start=window_start_vn, window_end=window_end_vn
                )
                and (
                    window_start_vn is not None
                    or window_end_vn is not None
                    or (
                        (_to_vn_dt(a.created_at) is not None)
                        and (_to_vn_dt(a.created_at).strftime("%Y-%m") == month_key)  # type: ignore[union-attr]
                    )
                )
            ]

            cf_rows = list(session.execute(select(CriticalField)).scalars().all())
            authoritative_fields_by_id = {cf.id: cf for cf in cf_rows}

            full_month_summary = {
                "month_key": month_key,
                "total_packages_all_month": len(all_month_cost),
                "total_llm_calls_all_month": sum(int(r.llm_calls) for r in all_month_cost),
                "total_input_tokens_all_month": sum(int(r.input_tokens) for r in all_month_cost),
                "total_output_tokens_all_month": sum(int(r.output_tokens) for r in all_month_cost),
                "hold_count_all_month": sum(1 for r in all_month_cost if r.is_hold),
                "error_count_all_month": sum(1 for r in all_month_cost if r.is_error),
                "total_estimated_cost_vnd_all_month": round(
                    sum(float(r.estimated_cost_vnd or 0.0) for r in all_month_cost), 4
                ),
            }
            return (
                cost_rows,
                package_rows,
                audit_rows,
                authoritative_fields_by_id,
                full_month_summary,
            )
    finally:
        engine.dispose()


def _resolve_auth_token(
    client: httpx.Client,
    *,
    root_url: str,
    bearer_token: str | None,
    user_id: str | None,
) -> str:
    if bearer_token:
        return bearer_token.strip()
    if user_id:
        resp = client.post(
            f"{root_url}/api/v1/identity/dev-login",
            json={"user_id": user_id},
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return str(data["access_token"])
    raise ValueError("Provide --token / CKPA_API_TOKEN or --user-id for HTTP mode.")


def _run_http_checks(
    *,
    base_url: str,
    month_key: str,
    bearer_token: str | None,
    user_id: str | None,
    redact_host: bool,
    db_url: str | None,
    window_start_vn: datetime | None,
    window_end_vn: datetime | None,
    require_non_empty: bool,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[CheckResult], dict[str, Any]]:
    """Fetch GET /api/v1/audit/cost-meter (+ optional DB cross-check) in read-only mode."""
    root_url = base_url.rstrip("/")
    if root_url.endswith("/api/v1"):
        root_url = root_url.removesuffix("/api/v1")
    display_url = "<LIVE_PILOT_VM_URL>" if redact_host else root_url

    client_kwargs: dict[str, Any] = {"timeout": 20.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        token = _resolve_auth_token(
            client, root_url=root_url, bearer_token=bearer_token, user_id=user_id
        )
        headers = {"Authorization": f"Bearer {token}"}

        meter_resp = client.get(
            f"{root_url}/api/v1/audit/cost-meter",
            params={"month_key": month_key},
            headers=headers,
        )
        meter_resp.raise_for_status()
        meter = meter_resp.json()

        health_data: dict[str, Any] | None = None
        ops_summary: dict[str, Any] | None = None
        try:
            health_resp = client.get(f"{root_url}/api/v1/health")
            if health_resp.status_code == 200:
                health_data = health_resp.json()
        except Exception:
            health_data = None
        try:
            ops_resp = client.get(f"{root_url}/api/v1/admin/ops-summary", headers=headers)
            if ops_resp.status_code == 200:
                ops_summary = ops_resp.json()
        except Exception:
            ops_summary = None

    total_pkg = int(meter.get("total_packages", 0))
    pkg_quota = int(meter.get("package_quota", settings.ANSWER_MAX_PACKAGES_PER_MONTH))
    total_calls = int(meter.get("total_llm_calls", 0))
    call_quota = int(meter.get("llm_call_quota", settings.LLM_MAX_CALLS_PER_MONTH))
    total_in = int(meter.get("total_input_tokens", 0))
    total_out = int(meter.get("total_output_tokens", 0))
    hold_cnt = int(meter.get("hold_count", 0))
    err_cnt = int(meter.get("error_count", 0))
    cost_vnd = float(meter.get("total_estimated_cost_vnd", 0.0))
    avg_calls = round(total_calls / total_pkg, 4) if total_pkg > 0 else 0.0

    http_ok = (
        total_pkg <= pkg_quota
        and total_calls <= call_quota
        and avg_calls <= float(settings.LLM_MAX_CALLS_PER_PACKAGE)
    )
    checks: list[CheckResult] = [
        CheckResult(
            check_id="http_ops08_cost_meter_api",
            requirement="OPS 08 HTTP GET /api/v1/audit/cost-meter monthly quotas",
            passed=http_ok,
            detail=(
                f"{display_url} month={month_key}: packages={total_pkg}/{pkg_quota} "
                f"(holds={hold_cnt}, errors={err_cnt}), calls={total_calls}/{call_quota} "
                f"(avg={avg_calls}/pkg), tokens={total_in} in / {total_out} out, "
                f"cost={cost_vnd} VND"
            ),
            metrics={
                "target_url": display_url,
                "month_key": month_key,
                "cost_meter": meter,
                "avg_calls_per_package": avg_calls,
                "health": health_data,
                "ops_summary": ops_summary,
            },
        )
    ]
    extra: dict[str, Any] = {
        "target_url": display_url,
        "http_cost_meter": meter,
        "health": health_data,
        "ops_summary": ops_summary,
    }

    if db_url:
        cost_rows, pkg_rows, audit_rows, cf_by_id, full_month = _fetch_db_telemetry(
            db_url=db_url,
            month_key=month_key,
            window_start_vn=window_start_vn,
            window_end_vn=window_end_vn,
        )
        ans04 = audit_ans04_critical_fields(
            package_rows=pkg_rows,
            authoritative_fields_by_id=cf_by_id,
            require_non_empty=require_non_empty,
        )
        ops08 = audit_ops08_telemetry(
            month_key=month_key,
            cost_rows=cost_rows,
            package_rows=pkg_rows,
            audit_rows=audit_rows,
            require_non_empty=require_non_empty,
        )
        reconciled = (
            full_month["total_packages_all_month"] == total_pkg
            and full_month["total_llm_calls_all_month"] == total_calls
            and full_month["total_input_tokens_all_month"] == total_in
            and full_month["total_output_tokens_all_month"] == total_out
            and full_month["hold_count_all_month"] == hold_cnt
            and full_month["error_count_all_month"] == err_cnt
        )
        reconcile_check = CheckResult(
            check_id="http_db_cost_meter_reconciliation",
            requirement="OPS 08 1-to-1 reconciliation between HTTP /audit/cost-meter and DB",
            passed=reconciled,
            detail=(
                f"reconciled={reconciled} (api_pkgs={total_pkg}, "
                f"db_month_pkgs={full_month['total_packages_all_month']})"
            ),
            metrics={"http_cost_meter": meter, "db_full_month": full_month},
        )
        checks.extend([ans04, ops08, reconcile_check])
        extra["db_full_month"] = full_month

    return checks, extra


@contextmanager
def _seed_local_verification_db() -> Iterator[Session]:
    """Create isolated deterministic in-memory SQLite dataset exercising ANS 04 & OPS 08."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=list(_LOCAL_SQLITE_TABLES))
    now_utc = datetime.now(UTC)
    month_key = datetime.now(VN_TZ).strftime("%Y-%m")
    gov_date = date(2026, 12, 20)

    session = Session(engine)
    try:
        session.add(
            Document(
                id="DOC-146-01",
                title="Chính sách Chiết khấu B2B (CKPA-146 Local Check)",
                policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                authority_tier=AuthorityTier.POLICY.value,
                owner="p2-huu-tai",
                source_ref="POL-001/v1.0",
            )
        )
        session.add(
            DocumentVersion(
                id="DV-146-01",
                document_id="DOC-146-01",
                approver="p1-my-van",
                recorded_at=now_utc,
                effective_from=now_utc,
                status=PolicyLifecycleStatus.EFFECTIVE.value,
            )
        )
        session.add(
            Policy(
                id="POL-146-01",
                title="Chính sách Chiết khấu B2B",
                policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
            )
        )
        session.add(
            PolicyVersion(
                id="PV-146-01",
                policy_id="POL-146-01",
                document_version_id="DV-146-01",
                scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
                audience="sales",
                status=PolicyLifecycleStatus.EFFECTIVE.value,
                effective_from=now_utc,
                recorded_at=now_utc,
                owner="p2-huu-tai",
                approver="p1-my-van",
            )
        )
        cf_discount = CriticalField(
            id="CF-146-01",
            policy_id="POL-146-01",
            policy_version_id="PV-146-01",
            document_version_id="DV-146-01",
            field_name="Mức chiết khấu tối đa B2B",
            field_type=CriticalFieldType.NUMBER.value,
            operator=ComparisonOperator.LE.value,
            value="12",
            unit="%",
            currency=None,
            approval_role="Giám đốc Kinh doanh",
            time_limit="48 giờ",
            exception_condition="Đơn hàng >= 500 triệu VND",
            required_documents="Phiếu đề xuất chiết khấu",
            source_clause="Điều 4.1",
            scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
            audience="sales",
            status=PolicyLifecycleStatus.EFFECTIVE.value,
        )
        cf_threshold = CriticalField(
            id="CF-146-02",
            policy_id="POL-146-01",
            policy_version_id="PV-146-01",
            document_version_id="DV-146-01",
            field_name="Ngưỡng đơn hàng tối thiểu",
            field_type=CriticalFieldType.CURRENCY.value,
            operator=ComparisonOperator.GE.value,
            value="500000000",
            unit="VND",
            currency="VND",
            approval_role="Trưởng phòng Kinh doanh",
            time_limit=None,
            exception_condition=None,
            required_documents=None,
            source_clause="Điều 4.2",
            scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
            audience="sales",
            status=PolicyLifecycleStatus.EFFECTIVE.value,
        )
        session.add_all([cf_discount, cf_threshold])
        session.flush()

        cf1_item = CriticalFieldItem(
            field_id=cf_discount.id,
            policy_id=cf_discount.policy_id,
            policy_version_id=cf_discount.policy_version_id,
            document_version_id=cf_discount.document_version_id,
            field_name=cf_discount.field_name,
            field_type=CriticalFieldType.NUMBER,
            operator=ComparisonOperator.LE,
            value=cf_discount.value,
            unit=cf_discount.unit,
            currency=cf_discount.currency,
            approval_role=cf_discount.approval_role,
            time_limit=cf_discount.time_limit,
            exception_condition=cf_discount.exception_condition,
            source_clause=cf_discount.source_clause,
            status=PolicyLifecycleStatus.EFFECTIVE,
        )
        cf2_item = CriticalFieldItem(
            field_id=cf_threshold.id,
            policy_id=cf_threshold.policy_id,
            policy_version_id=cf_threshold.policy_version_id,
            document_version_id=cf_threshold.document_version_id,
            field_name=cf_threshold.field_name,
            field_type=CriticalFieldType.CURRENCY,
            operator=ComparisonOperator.GE,
            value=cf_threshold.value,
            unit=cf_threshold.unit,
            currency=cf_threshold.currency,
            approval_role=cf_threshold.approval_role,
            time_limit=cf_threshold.time_limit,
            exception_condition=cf_threshold.exception_condition,
            source_clause=cf_threshold.source_clause,
            status=PolicyLifecycleStatus.EFFECTIVE,
        )
        cit1 = AnswerCitation(
            passage_id="PSG-146-01",
            document_id="DOC-146-01",
            document_version_id="DV-146-01",
            title="Chính sách Chiết khấu B2B",
            page_number=2,
            clause_ref="Điều 4.1",
            quoted_text="Mức chiết khấu tối đa B2B <= 12 % áp dụng với Giám đốc Kinh doanh.",
            evidence_url="/evidence?passage_id=PSG-146-01",
            effective_date=date(2026, 12, 1),
            owner="p2-huu-tai",
        )
        cit2 = AnswerCitation(
            passage_id="PSG-146-02",
            document_id="DOC-146-01",
            document_version_id="DV-146-01",
            title="Chính sách Chiết khấu B2B",
            page_number=2,
            clause_ref="Điều 4.2",
            quoted_text="Ngưỡng đơn hàng tối thiểu >= 500,000,000 VND.",
            evidence_url="/evidence?passage_id=PSG-146-02",
            effective_date=date(2026, 12, 1),
            owner="p2-huu-tai",
        )

        # 1) Initial attempt on TASK-1 -> HOLD (missing context)
        pkg_hold = AnswerPackageRecord(
            id="ANS-146-01",
            task_id="TASK-146-01",
            user_id="p4-tra-my",
            original_question="Chiết khấu tối đa cho khách B2B là bao nhiêu?",
            governing_date=gov_date,
            scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
            status=AnswerStatus.HOLD.value,
            guidance_text="Cần bổ sung giá trị đơn hàng dự kiến trước khi áp dụng ngoại lệ.",
            hold_reason="Missing order value context",
            llm_calls_used=1,
            package_payload={
                "critical_fields": [cf1_item.model_dump(mode="json")],
                "citations": [],
            },
        )
        # 2) Follow-up / retry on TASK-1 -> ANSWERED_WITH_CONDITIONS (repair attempted & succeeded)
        guidance_ok = (
            "Theo Điều 4.1 và Điều 4.2, mức chiết khấu tối đa B2B <= 12 % áp dụng cho "
            "ngưỡng đơn hàng tối thiểu >= 500,000,000 VND do Giám đốc Kinh doanh phê duyệt."
        )
        pkg_answered = AnswerPackageRecord(
            id="ANS-146-02",
            task_id="TASK-146-01",
            user_id="p4-tra-my",
            original_question="Đơn hàng 600 triệu VND thì chiết khấu tối đa bao nhiêu?",
            governing_date=gov_date,
            scope="company:SN;branch:all;role:sales;customer_category:b2b;product:all;transaction_scope:all",
            status=AnswerStatus.ANSWERED_WITH_CONDITIONS.value,
            guidance_text=guidance_ok,
            llm_calls_used=2,
            package_payload={
                "critical_fields": [
                    cf1_item.model_dump(mode="json"),
                    cf2_item.model_dump(mode="json"),
                ],
                "citations": [cit1.model_dump(mode="json"), cit2.model_dump(mode="json")],
            },
        )
        # 3) Failed attempt on TASK-2 (error recorded fail-closed as HOLD)
        pkg_error = AnswerPackageRecord(
            id="ANS-146-03",
            task_id="TASK-146-02",
            user_id="p1-my-van",
            original_question="Yêu cầu kiểm tra giới hạn token",
            governing_date=gov_date,
            scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
            status=AnswerStatus.HOLD.value,
            guidance_text="Hệ thống HOLD an toàn do vượt ngưỡng gọi mô hình.",
            hold_reason="Upstream timeout / provider error",
            llm_calls_used=1,
            package_payload={"critical_fields": [], "citations": []},
        )
        session.add_all([pkg_hold, pkg_answered, pkg_error])
        session.add_all(
            [
                UsageCostMeter(
                    month_key=month_key,
                    task_id="TASK-146-01",
                    answer_package_id="ANS-146-01",
                    llm_calls=1,
                    input_tokens=3200,
                    output_tokens=210,
                    is_hold=True,
                    is_error=False,
                    estimated_cost_vnd=15.4,
                ),
                UsageCostMeter(
                    month_key=month_key,
                    task_id="TASK-146-01",
                    answer_package_id="ANS-146-02",
                    llm_calls=2,
                    input_tokens=5850,
                    output_tokens=840,
                    is_hold=False,
                    is_error=False,
                    estimated_cost_vnd=36.2,
                ),
                UsageCostMeter(
                    month_key=month_key,
                    task_id="TASK-146-02",
                    answer_package_id="ANS-146-03",
                    llm_calls=1,
                    input_tokens=2900,
                    output_tokens=0,
                    is_hold=True,
                    is_error=True,
                    estimated_cost_vnd=11.0,
                ),
            ]
        )
        session.add_all(
            [
                AuditLog(
                    actor_id="p4-tra-my",
                    actor_role="reader",
                    action="answer_execute_pipeline",
                    resource_type="answer_package",
                    resource_id="ANS-146-01",
                    outcome=AnswerStatus.HOLD.value,
                    detail="Missing order value context",
                    metadata_json={
                        "repair_attempted": False,
                        "repair_succeeded": False,
                        "guidance_length_status": "na",
                    },
                ),
                AuditLog(
                    actor_id="p4-tra-my",
                    actor_role="reader",
                    action="answer_execute_pipeline",
                    resource_type="answer_package",
                    resource_id="ANS-146-02",
                    outcome=AnswerStatus.ANSWERED_WITH_CONDITIONS.value,
                    detail=None,
                    metadata_json={
                        "repair_attempted": True,
                        "repair_succeeded": True,
                        "guidance_length_status": "ok",
                    },
                ),
                AuditLog(
                    actor_id="p1-my-van",
                    actor_role="policy_owner,reader",
                    action="answer_execute_pipeline",
                    resource_type="answer_package",
                    resource_id="ANS-146-03",
                    outcome=AnswerStatus.HOLD.value,
                    detail="Upstream timeout / provider error",
                    metadata_json={
                        "repair_attempted": False,
                        "repair_succeeded": False,
                        "guidance_length_status": "na",
                    },
                ),
            ]
        )
        session.commit()
        yield session
    finally:
        session.close()
        engine.dispose()


def _render_markdown_report(summary: dict[str, Any]) -> str:
    checks_by_id = {c["check_id"]: c for c in summary["checks"]}
    ans04 = checks_by_id.get("ans04_deterministic_critical_fields")
    ops08 = checks_by_id.get("ops08_20_session_cost_meter_and_caps")
    http_chk = checks_by_id.get("http_ops08_cost_meter_api")

    lines = [
        "# CKPA-146 — Báo Cáo Khóa Sổ Telemetry 20 Phiên (`ANS 04` & `OPS 08`)",
        "",
        f"- **Mã Jira:** `{summary['ticket']}` | "
        "**Gate:** `G3-AC03`, `G3-AC05` (Mandatory `M`)",
        f"- **Phạm vi thực thi:** `{summary['execution_scope']}` | "
        f"**Tháng đối soát:** `{summary['month_key']}`",
        f"- **Thời điểm thu thập (`Asia/Ho_Chi_Minh`):** `{summary['collected_at_vn']}`",
        f"- **Kết luận tổng thể:** **`{'PASS' if summary['all_passed'] else 'FAIL'}`** "
        f"({summary['passed_checks']}/{summary['total_checks']} checks đạt)",
        "",
        "## 1. Bảng Tổng Hợp Kiểm Chứng (`ANS 04` & `OPS 08`)",
        "",
        "| Check ID | Tiêu chí RFP / DoD | Kết quả | Chi tiết đo được |",
        "| :--- | :--- | :---: | :--- |",
    ]
    for chk in summary["checks"]:
        badge = "PASS" if chk["passed"] else "FAIL"
        lines.append(
            f"| `{chk['check_id']}` | {chk['requirement']} | **{badge}** | {chk['detail']} |"
        )

    if ans04 is not None:
        m = ans04["metrics"]
        lines.extend(
            [
                "",
                "## 2. Kiểm Chứng Deterministic Critical Fields (`ANS 04`)",
                "",
                f"- Tổng số gói `AnswerPackage` đã kiểm toán: **`{m['packages_audited']}`** "
                f"(có critical fields: `{m['packages_with_critical_fields']}`)",
                "- Tổng số `CriticalFieldItem` đã đối chiếu 1-1 với bảng `critical_fields`: "
                f"**`{m['delivered_fields_checked']}`**",
                "- Sai lệch số học (`arithmetic_mismatch_count`): "
                f"**`{m['arithmetic_mismatch_count']}`**",
                "- Sai lệch thuộc tính/metadata (`metadata_mismatch_count`): "
                f"**`{m['metadata_mismatch_count']}`**",
                "- Lỗi toàn vẹn trên `guidance_text` (`guidance_integrity_error_count`): "
                f"**`{m['guidance_integrity_error_count']}`**",
                f"- **Tỷ lệ sai lệch số học (`ANS 04`):** **`{m['mismatch_rate_percent']}%`**",
            ]
        )

    if ops08 is not None:
        m = ops08["metrics"]
        pkg_status_json = json.dumps(
            m["package_status_breakdown"], ensure_ascii=False, sort_keys=True
        )
        lines.extend(
            [
                "",
                "## 3. Thống Kê Toàn Bộ Nỗ Lực & Chi Phí `OPS 08` "
                "(Bao Gồm Hold, Failure, Retry)",
                "",
                "| Chỉ số `OPS 08` / RFP Mục 2 & Mục 12 | Giá trị | Ngưỡng trần | Trạng thái |",
                "| :--- | :---: | :---: | :---: |",
                f"| Tổng Packages (gồm Hold & Failure) | `{m['total_packages']}` | "
                f"`<= {m['package_quota']}` | "
                f"{'PASS' if m['packages_within_quota'] else 'FAIL'} |",
                f"| Tổng LLM Calls | `{m['total_llm_calls']}` | `<= {m['llm_call_quota']}` | "
                f"{'PASS' if m['calls_within_quota'] else 'FAIL'} |",
                f"| Max Calls / Pkg (TB `{m['avg_calls_per_package']}`) | "
                f"`{m['max_calls_per_package_observed']}` | "
                f"`<= {m['max_calls_per_package_cap']}` | "
                f"{'PASS' if m['calls_per_package_within_cap'] else 'FAIL'} |",
                f"| Max Input Tokens (gồm instructions) | `{m['max_input_tokens_observed']}` | "
                f"`<= {m['max_input_tokens_cap']}` | "
                f"{'PASS' if m['input_tokens_within_cap'] else 'FAIL'} |",
                f"| Max Output Tokens | `{m['max_output_tokens_observed']}` | "
                f"`<= {m['max_output_tokens_cap']}` | "
                f"{'PASS' if m['output_tokens_within_cap'] else 'FAIL'} |",
                f"| Cắt ngắn âm thầm (`silent_truncation`) | `{m['silent_truncation_count']}` | "
                f"`0` | {'PASS' if m['silent_truncation_count'] == 0 else 'FAIL'} |",
                "",
                f"- **Hold (`is_hold`):** `{m['hold_count']}` | "
                f"**Failure (`is_error`):** `{m['error_count']}`",
                f"- **Distinct `task_id`:** `{m['distinct_task_ids']}` | "
                f"**Tasks có Retry/Follow-up:** `{m['tasks_with_retries']}` "
                f"(tổng lượt phát sinh thêm: `{m['retry_attempts_count']}`)",
                f"- **Auto-repair (`AuditLog`):** attempted `{m['repair_attempted_count']}`, "
                f"succeeded `{m['repair_succeeded_count']}`",
                f"- **Tổng Tokens:** `{m['total_input_tokens']}` in / "
                f"`{m['total_output_tokens']}` out | "
                f"**Chi phí ước tính:** `{m['total_estimated_cost_vnd']} VND`",
                f"- **Phân bổ trạng thái gói:** `{pkg_status_json}`",
            ]
        )
    elif http_chk is not None:
        cm = http_chk["metrics"]["cost_meter"]
        lines.extend(
            [
                "",
                "## 2. Số Liệu `GET /api/v1/audit/cost-meter`",
                "",
                f"- `total_packages`: `{cm['total_packages']}` / `{cm['package_quota']}` "
                f"(gồm `hold_count={cm['hold_count']}`, `error_count={cm['error_count']}`)",
                f"- `total_llm_calls`: `{cm['total_llm_calls']}` / `{cm['llm_call_quota']}`",
                f"- `total_input_tokens`: `{cm['total_input_tokens']}` | "
                f"`total_output_tokens`: `{cm['total_output_tokens']}`",
                f"- `total_estimated_cost_vnd`: `{cm['total_estimated_cost_vnd']} VND`",
            ]
        )

    lines.append("")
    return "\n".join(lines)


def _write_breakdown_csv(path: Path, summary: dict[str, Any]) -> None:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["check_id", "passed", "metric_key", "metric_value"])
    for chk in summary["checks"]:
        for key, value in sorted(chk["metrics"].items()):
            serialized = (
                json.dumps(value, ensure_ascii=False, sort_keys=True)
                if isinstance(value, (dict, list))
                else str(value)
            )
            writer.writerow([chk["check_id"], str(chk["passed"]).lower(), key, serialized])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")


def _write_sha256sums(manifest_path: Path, files: list[Path]) -> None:
    lines: list[str] = []
    for file_path in sorted(files, key=lambda p: p.name):
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {file_path.name}")
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def run_telemetry_verification(
    *,
    mode: str,
    month_key: str | None = None,
    base_url: str | None = None,
    bearer_token: str | None = None,
    user_id: str | None = None,
    db_url: str | None = None,
    window_start_vn: str | None = None,
    window_end_vn: str | None = None,
    redact_host: bool = True,
    require_non_empty: bool = False,
    json_out: Path | None = None,
    md_out: Path | None = None,
    csv_out: Path | None = None,
    sha_out: Path | None = None,
    http_transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Run CKPA-146 ANS 04 & OPS 08 verification in local, db, or http mode."""
    target_month = month_key or datetime.now(VN_TZ).strftime("%Y-%m")
    start_dt = _parse_optional_vn_dt(window_start_vn)
    end_dt = _parse_optional_vn_dt(window_end_vn)

    checks: list[CheckResult] = []
    extra: dict[str, Any] = {}

    if mode == "local":
        execution_scope = "local_inmemory_sqlite_verification"
        with _seed_local_verification_db() as session:
            cost_rows = list(
                session.execute(
                    select(UsageCostMeter)
                    .where(UsageCostMeter.month_key == target_month)
                    .order_by(UsageCostMeter.id.asc())
                )
                .scalars()
                .all()
            )
            pkg_rows = list(
                session.execute(
                    select(AnswerPackageRecord).order_by(AnswerPackageRecord.created_at.asc())
                )
                .scalars()
                .all()
            )
            audit_rows = list(
                session.execute(select(AuditLog).order_by(AuditLog.id.asc())).scalars().all()
            )
            cf_rows = list(session.execute(select(CriticalField)).scalars().all())
            cf_by_id = {cf.id: cf for cf in cf_rows}
        checks.append(
            audit_ans04_critical_fields(
                package_rows=pkg_rows,
                authoritative_fields_by_id=cf_by_id,
                require_non_empty=True,
            )
        )
        checks.append(
            audit_ops08_telemetry(
                month_key=target_month,
                cost_rows=cost_rows,
                package_rows=pkg_rows,
                audit_rows=audit_rows,
                require_non_empty=True,
            )
        )
    elif mode == "db":
        if not db_url:
            raise ValueError("--db-url (or DATABASE_URL) is required in db mode.")
        execution_scope = "live_db_readonly_telemetry_lock"
        cost_rows, pkg_rows, audit_rows, cf_by_id, full_month = _fetch_db_telemetry(
            db_url=db_url,
            month_key=target_month,
            window_start_vn=start_dt,
            window_end_vn=end_dt,
        )
        checks.append(
            audit_ans04_critical_fields(
                package_rows=pkg_rows,
                authoritative_fields_by_id=cf_by_id,
                require_non_empty=require_non_empty,
            )
        )
        checks.append(
            audit_ops08_telemetry(
                month_key=target_month,
                cost_rows=cost_rows,
                package_rows=pkg_rows,
                audit_rows=audit_rows,
                require_non_empty=require_non_empty,
            )
        )
        extra["db_full_month"] = full_month
    elif mode == "http":
        if not base_url:
            raise ValueError("--base-url is required in http mode.")
        execution_scope = (
            "live_http_and_db_telemetry_lock" if db_url else "live_http_cost_meter_check"
        )
        checks, extra = _run_http_checks(
            base_url=base_url,
            month_key=target_month,
            bearer_token=bearer_token,
            user_id=user_id,
            redact_host=redact_host,
            db_url=db_url,
            window_start_vn=start_dt,
            window_end_vn=end_dt,
            require_non_empty=require_non_empty,
            transport=http_transport,
        )
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    passed_checks = sum(1 for c in checks if c.passed)
    summary: dict[str, Any] = {
        "ticket": "CKPA-146",
        "gate": "G3-AC03,G3-AC05",
        "scope": "Base Scope M (OPTION_O1_ENABLED=false)",
        "run_id": f"CKPA146-{uuid.uuid4().hex[:8].upper()}",
        "mode": mode,
        "execution_scope": execution_scope,
        "month_key": target_month,
        "window_start_vn": start_dt.isoformat() if start_dt else None,
        "window_end_vn": end_dt.isoformat() if end_dt else None,
        "collected_at_vn": datetime.now(VN_TZ).isoformat(),
        "total_checks": len(checks),
        "passed_checks": passed_checks,
        "all_passed": passed_checks == len(checks),
        "checks": [asdict(c) for c in checks],
        **extra,
    }

    written_files: list[Path] = []
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written_files.append(json_out)
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(_render_markdown_report(summary), encoding="utf-8", newline="\n")
        written_files.append(md_out)
    if csv_out is not None:
        _write_breakdown_csv(csv_out, summary)
        written_files.append(csv_out)
    if sha_out is not None and written_files:
        sha_out.parent.mkdir(parents=True, exist_ok=True)
        _write_sha256sums(sha_out, written_files)

    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CKPA-146: Verify ANS 04 critical fields & OPS 08 20-session telemetry caps."
    )
    parser.add_argument("--mode", choices=("local", "db", "http"), default="local")
    parser.add_argument("--month-key", default=None, help="YYYY-MM (default: current VN month).")
    parser.add_argument("--base-url", default=os.getenv("CKPA_BASE_URL"))
    parser.add_argument("--token", default=os.getenv("CKPA_API_TOKEN"))
    parser.add_argument("--user-id", default=os.getenv("CKPA_DEV_LOGIN_USER"))
    parser.add_argument("--db-url", default=os.getenv("CKPA_READONLY_DB_URL"))
    parser.add_argument(
        "--window-start-vn",
        default=None,
        help="Optional ISO-8601 start timestamp in UTC+7 (e.g. 2026-12-19T06:30:00+07:00).",
    )
    parser.add_argument(
        "--window-end-vn",
        default=None,
        help="Optional ISO-8601 end timestamp in UTC+7 (e.g. 2026-12-27T12:00:00+07:00).",
    )
    parser.add_argument("--no-redact-host", action="store_true")
    parser.add_argument("--require-non-empty", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    parser.add_argument("--csv-out", type=Path, default=None)
    parser.add_argument("--sha-out", type=Path, default=None)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    summary = run_telemetry_verification(
        mode=args.mode,
        month_key=args.month_key,
        base_url=args.base_url,
        bearer_token=args.token,
        user_id=args.user_id,
        db_url=args.db_url,
        window_start_vn=args.window_start_vn,
        window_end_vn=args.window_end_vn,
        redact_host=not args.no_redact_host,
        require_non_empty=args.require_non_empty,
        json_out=args.json_out,
        md_out=args.md_out,
        csv_out=args.csv_out,
        sha_out=args.sha_out,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
