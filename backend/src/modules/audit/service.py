"""Restricted audit logging, OPS 06/08 atomic usage metering, and open exit export service."""

import csv
import hashlib
import inspect
import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime
from typing import Any, Literal, cast
from zlib import crc32
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.audit.models import AuditLog, PilotEffortLog, UsageCostMeter
from src.modules.audit.schemas import (
    AuditLogResponse,
    CostMeterSummaryResponse,
    OpenExportBundleManifest,
    OpenExportFileEntry,
    OpenExportResponse,
    PilotArm,
    PilotEffortCreateRequest,
    PilotEffortListResponse,
    PilotEffortLogItem,
    PilotEffortOutcome,
    PilotEffortSummary,
    TokenBudgetCheckResponse,
)
from src.modules.collaboration.feedback.models import FeedbackCandidate
from src.modules.collaboration.referral.models import LocalReferral
from src.modules.knowledge.models import Passage
from src.modules.policy.models import CriticalField, PolicyLifecycleEvent, PolicyVersion
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import QuotaStatus, register_default_audit_meter_port
from src.shared.enums import UserRole
from src.shared.exceptions import QuotaExceeded
from src.shared.pii_guard import scan_query_for_pii
from src.shared.token_budget_guard import evaluate_token_budget

EFFORT_LOG_PRIVILEGED_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.ADMINISTRATOR,
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.PRIVACY_SECURITY_OWNER,
        UserRole.INDEPENDENT_EVALUATOR,
    }
)
_PILOT_EFFORT_OUTCOMES: tuple[PilotEffortOutcome, ...] = (
    "resolved",
    "needs_referral",
    "manual_lookup_needed",
    "unused_or_abandoned",
)
_CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
_EFFORT_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "task_id",
    "answer_package_id",
    "actor_id",
    "pilot_arm",
    "outcome",
    "lookup_seconds",
    "verify_seconds",
    "manual_rework_seconds",
    "total_seconds",
    "is_lost_effort",
    "note",
    "created_at_vn",
)


_PASSAGE_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "document_id",
    "document_version_id",
    "title",
    "content",
    "source_ref",
    "page_number",
    "clause_ref",
    "language",
    "scope",
    "audience",
    "status",
    "is_tombstoned",
)
_CRITICAL_FIELD_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "policy_id",
    "policy_version_id",
    "document_version_id",
    "field_name",
    "field_type",
    "operator",
    "value",
    "unit",
    "currency",
    "approval_role",
    "time_limit",
    "exception_condition",
    "required_documents",
    "source_clause",
    "scope",
    "audience",
    "status",
    "is_tombstoned",
)
_OPEN_EXIT_FULL_ROLES: frozenset[UserRole] = frozenset(
    {UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER}
)
_DETERMINISTIC_ZIP_DT: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)


def _to_app_tz(dt: datetime) -> datetime:
    """Convert naive (assumed UTC) or aware DB timestamps to configured VN timezone."""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(ZoneInfo(settings.APP_TIMEZONE))


def _dt_iso(dt: datetime | None) -> str | None:
    """Format optional datetime into Asia/Ho_Chi_Minh ISO-8601 string."""
    return _to_app_tz(dt).isoformat() if dt is not None else None


def _encode_csv_rows(headers: tuple[str, ...], rows: list[list[Any]]) -> bytes:
    """Serialize rows to UTF-8 RFC 4180 CSV bytes."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _encode_jsonl_rows(records: list[dict[str, Any]]) -> bytes:
    """Serialize records to deterministic UTF-8 JSONL bytes."""
    if not records:
        return b""
    lines = [json.dumps(rec, ensure_ascii=False, sort_keys=True) for rec in records]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _primary_role_value(user: AuthenticatedUser) -> str:
    """Return a deterministic primary role string for audit/manifest attribution."""
    priority = (
        UserRole.ADMINISTRATOR,
        UserRole.PRIVACY_SECURITY_OWNER,
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.REFERRAL_HANDLER,
        UserRole.INDEPENDENT_EVALUATOR,
        UserRole.READER,
    )
    for role in priority:
        if role in user.roles:
            return role.value
    return sorted(r.value for r in user.roles)[0] if user.roles else "unknown"


def _sanitize_csv_cell(value: str | None) -> str:
    """Neutralize spreadsheet formula prefixes (=, +, -, @, tab, CR) for safe Excel opening."""
    if value is None:
        return ""
    stripped = value.lstrip(" \t\r\n")
    if value.startswith(_CSV_FORMULA_PREFIXES) or (
        stripped and stripped[0] in ("=", "+", "-", "@")
    ):
        return f"'{value}"
    return value


def _redact_pii_text(value: str | None) -> str | None:
    """Defensively redact suspected PII from free-text OPS 08 export fields (SEC 02)."""
    if not value:
        return value
    scan = scan_query_for_pii(value)
    return scan.redacted_preview if scan.has_suspected_pii else value


def _redact_pii_value(value: Any) -> Any:
    """Recursively redact suspected PII from nested JSON structures in OPS 08 export."""
    if isinstance(value, str):
        return _redact_pii_text(value)
    if isinstance(value, list):
        return [_redact_pii_value(item) for item in value]
    if isinstance(value, dict):
        return {str(_redact_pii_text(str(k)) or k): _redact_pii_value(v) for k, v in value.items()}
    return value


class AuditService:
    """Provides access-controlled audit logs and full-lifecycle cost telemetry."""

    async def list_audit_logs(
        self, db: AsyncSession, *, limit: int = 100
    ) -> list[AuditLogResponse]:
        """Return recent audit entries strictly for authorized security/admin reviewers."""
        rows = (
            await db.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))
        ).scalars().all()
        return [
            AuditLogResponse(
                id=r.id,
                actor_id=r.actor_id,
                actor_role=r.actor_role,
                action=r.action,
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                outcome=r.outcome,
                detail=r.detail,
                metadata=dict(r.metadata_json or {}),
                created_at=r.created_at,
            )
            for r in rows
        ]

    async def summarize_month_usage(
        self, db: AsyncSession, month_key: str | None = None
    ) -> CostMeterSummaryResponse:
        """Aggregate monthly packages, LLM calls, tokens, holds, errors, and VND cost (OPS 06)."""
        target_month = month_key or datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        stmt = select(
            func.count(UsageCostMeter.id),
            func.coalesce(func.sum(UsageCostMeter.llm_calls), 0),
            func.coalesce(func.sum(UsageCostMeter.input_tokens), 0),
            func.coalesce(func.sum(UsageCostMeter.output_tokens), 0),
            func.coalesce(func.sum(case((UsageCostMeter.is_hold.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((UsageCostMeter.is_error.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(UsageCostMeter.estimated_cost_vnd), 0.0),
        ).where(UsageCostMeter.month_key == target_month)
        row = (await db.execute(stmt)).one()
        total_pkg, total_calls, total_in, total_out, holds, errors = row[:6]
        total_cost_vnd = round(float(row[6]), 4) if len(row) > 6 and row[6] is not None else 0.0

        return CostMeterSummaryResponse(
            month_key=target_month,
            total_packages=int(total_pkg),
            package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
            total_llm_calls=int(total_calls),
            llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
            total_input_tokens=int(total_in),
            total_output_tokens=int(total_out),
            hold_count=int(holds),
            error_count=int(errors),
            total_estimated_cost_vnd=max(0.0, total_cost_vnd),
        )

    def build_open_export_manifest(self) -> OpenExportResponse:
        """Describe open non-proprietary export bundle for OPS 08 / Gate G4 exit readiness."""
        return OpenExportResponse(
            timezone=settings.APP_TIMEZONE,
            record_counts={"passages": 0, "critical_fields": 0, "referrals": 0},
        )

    async def build_open_export_manifest_async(
        self,
        db: AsyncSession | None = None,
        current_user: AuthenticatedUser | None = None,
    ) -> OpenExportResponse:
        """Describe open non-proprietary export bundle with live DB record counts (OPS 08 / G4)."""
        if db is None:
            return self.build_open_export_manifest()
        is_full_exit_role = (
            current_user is None or bool(current_user.roles & _OPEN_EXIT_FULL_ROLES)
        )
        if is_full_exit_role:
            passage_count = int(
                (await db.execute(select(func.count(Passage.id)))).scalar_one() or 0
            )
            cf_count = int(
                (await db.execute(select(func.count(CriticalField.id)))).scalar_one() or 0
            )
        else:
            assert current_user is not None
            passage_audiences = (await db.execute(select(Passage.audience))).scalars().all()
            passage_count = sum(
                1 for aud in passage_audiences if check_policy_audience(current_user, [aud])
            )
            cf_audiences = (await db.execute(select(CriticalField.audience))).scalars().all()
            cf_count = sum(
                1 for aud in cf_audiences if check_policy_audience(current_user, [aud])
            )
        referral_count = int(
            (await db.execute(select(func.count(LocalReferral.id)))).scalar_one() or 0
        )
        return OpenExportResponse(
            timezone=settings.APP_TIMEZONE,
            record_counts={
                "passages": passage_count,
                "critical_fields": cf_count,
                "referrals": referral_count,
            },
        )

    async def check_monthly_quota(
        self,
        db: AsyncSession | None = None,
        month_key: str | None = None,
    ) -> QuotaStatus:
        """Check Common Bid Basis monthly package and LLM call quotas (OPS 06)."""
        target_month = month_key or datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        if db is None:
            return QuotaStatus(
                month_key=target_month,
                packages_used=0,
                package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
                llm_calls_used=0,
                llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
                allowed=False,
                reason="Authoritative database session required for OPS 06 quota check.",
            )

        summary = await self.summarize_month_usage(db, month_key=target_month)
        pkg_ok = summary.total_packages < summary.package_quota
        llm_ok = summary.total_llm_calls < summary.llm_call_quota
        allowed = pkg_ok and llm_ok
        reason: str | None = None
        if not pkg_ok:
            reason = (
                f"Monthly AnswerPackage quota reached "
                f"({summary.total_packages}/{summary.package_quota})."
            )
        elif not llm_ok:
            reason = (
                f"Monthly LLM call quota reached "
                f"({summary.total_llm_calls}/{summary.llm_call_quota})."
            )
        return QuotaStatus(
            month_key=target_month,
            packages_used=summary.total_packages,
            package_quota=summary.package_quota,
            llm_calls_used=summary.total_llm_calls,
            llm_call_quota=summary.llm_call_quota,
            allowed=allowed,
            reason=reason,
        )

    async def record_usage_meter(
        self,
        db: AsyncSession | None = None,
        *,
        task_id: str,
        answer_package_id: str | None = None,
        llm_calls: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        is_hold: bool = False,
        is_error: bool = False,
        estimated_cost_vnd: float = 0.0,
    ) -> None:
        """Record per-task token and call usage into UsageCostMeter (OPS 06)."""
        if db is None:
            return
        month_key = datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        db.add(
            UsageCostMeter(
                month_key=month_key,
                task_id=task_id,
                answer_package_id=answer_package_id,
                llm_calls=llm_calls,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                is_hold=is_hold,
                is_error=is_error,
                estimated_cost_vnd=estimated_cost_vnd,
            )
        )
        await db.commit()

    def validate_token_budget(
        self,
        *,
        input_tokens: int,
        output_tokens: int = 0,
        instruction_tokens: int = 0,
        raise_on_exceed: bool = True,
    ) -> TokenBudgetCheckResponse:
        """Enforce <=6000 in (incl. instructions) / <=900 out tokens; never truncate."""
        verdict = evaluate_token_budget(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            instruction_tokens=instruction_tokens,
            raise_on_exceed=raise_on_exceed,
        )
        return TokenBudgetCheckResponse(
            allowed=verdict.allowed,
            input_tokens=verdict.input_tokens,
            instruction_tokens=verdict.instruction_tokens,
            total_input_tokens=verdict.total_input_tokens,
            max_input_tokens=verdict.max_input_tokens,
            output_tokens=verdict.output_tokens,
            max_output_tokens=verdict.max_output_tokens,
            silent_truncation_permitted=verdict.silent_truncation_permitted,
            reason=verdict.reason,
        )

    @staticmethod
    def build_monthly_lock_query(target_month: str) -> object:
        """Build SELECT ... FOR UPDATE query locking monthly UsageCostMeter rows."""
        return (
            select(UsageCostMeter)
            .where(UsageCostMeter.month_key == target_month)
            .with_for_update()
        )

    async def _acquire_postgres_month_lock(self, db: AsyncSession, target_month: str) -> None:
        """Acquire transaction-scoped advisory lock on PostgreSQL to serialize empty-month races."""
        bind = getattr(db, "bind", None)
        dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
        if dialect_name == "postgresql":
            lock_id = crc32(f"ckpa:ops08:quota:{target_month}".encode()) & 0x7FFFFFFF
            await db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})

    async def _persist_usage_row(
        self,
        db: AsyncSession,
        *,
        month_key: str,
        task_id: str,
        answer_package_id: str | None,
        llm_calls: int,
        input_tokens: int,
        output_tokens: int,
        is_hold: bool,
        is_error: bool,
        estimated_cost_vnd: float,
    ) -> None:
        """Persist or update-in-place a UsageCostMeter row and commit."""
        existing: UsageCostMeter | None = None
        if answer_package_id:
            existing = (
                await db.execute(
                    select(UsageCostMeter)
                    .where(
                        UsageCostMeter.month_key == month_key,
                        UsageCostMeter.answer_package_id == answer_package_id,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        if existing is not None:
            existing.task_id = task_id
            existing.llm_calls = llm_calls
            existing.input_tokens = input_tokens
            existing.output_tokens = output_tokens
            existing.is_hold = is_hold
            existing.is_error = is_error
            existing.estimated_cost_vnd = estimated_cost_vnd
        else:
            db.add(
                UsageCostMeter(
                    month_key=month_key,
                    task_id=task_id,
                    answer_package_id=answer_package_id,
                    llm_calls=llm_calls,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    is_hold=is_hold,
                    is_error=is_error,
                    estimated_cost_vnd=estimated_cost_vnd,
                )
            )
        await db.commit()

    async def reserve_pre_llm_quota_atomic(
        self,
        db: AsyncSession | None,
        *,
        task_id: str,
        answer_package_id: str,
        month_key: str | None = None,
        fail_closed: bool = False,
    ) -> QuotaStatus:
        """Atomically reserve 1 package + 1 LLM call slot before invoking Layer 4 LLM."""
        target_month = month_key or datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        pkg_quota = settings.ANSWER_MAX_PACKAGES_PER_MONTH
        call_quota = settings.LLM_MAX_CALLS_PER_MONTH
        if db is None:
            status = QuotaStatus(
                month_key=target_month,
                packages_used=0,
                package_quota=pkg_quota,
                llm_calls_used=0,
                llm_call_quota=call_quota,
                allowed=False,
                reason="Authoritative database session required for atomic OPS 08 quota check.",
            )
            if fail_closed:
                raise QuotaExceeded(status.reason or "Authoritative DB required.")
            return status

        await self._acquire_postgres_month_lock(db, target_month)
        agg_row = (
            await db.execute(
                select(
                    func.count(UsageCostMeter.id),
                    func.coalesce(func.sum(UsageCostMeter.llm_calls), 0),
                ).where(UsageCostMeter.month_key == target_month)
            )
        ).one()
        used_packages = int(agg_row[0] or 0)
        used_calls = int(agg_row[1] or 0)

        if used_packages + 1 > pkg_quota:
            reason = (
                f"OPS 08 monthly package cap reached ({used_packages}/{pkg_quota}, "
                "including holds and failures)."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
            return QuotaStatus(
                month_key=target_month,
                packages_used=used_packages,
                package_quota=pkg_quota,
                llm_calls_used=used_calls,
                llm_call_quota=call_quota,
                allowed=False,
                reason=reason,
            )

        if used_calls + 1 > call_quota:
            reason = (
                f"OPS 08 monthly LLM call cap exceeded "
                f"({used_calls + 1}/{call_quota})."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
            return QuotaStatus(
                month_key=target_month,
                packages_used=used_packages,
                package_quota=pkg_quota,
                llm_calls_used=used_calls,
                llm_call_quota=call_quota,
                allowed=False,
                reason=reason,
            )

        await self._persist_usage_row(
            db,
            month_key=target_month,
            task_id=task_id,
            answer_package_id=answer_package_id,
            llm_calls=1,
            input_tokens=0,
            output_tokens=0,
            is_hold=False,
            is_error=False,
            estimated_cost_vnd=0.0,
        )
        return QuotaStatus(
            month_key=target_month,
            packages_used=used_packages + 1,
            package_quota=pkg_quota,
            llm_calls_used=used_calls + 1,
            llm_call_quota=call_quota,
            allowed=True,
            reason=None,
        )

    async def reserve_and_record_usage_atomic(
        self,
        db: AsyncSession | None,
        *,
        task_id: str,
        answer_package_id: str | None = None,
        llm_calls: int = 0,
        input_tokens: int = 0,
        instruction_tokens: int = 0,
        output_tokens: int = 0,
        is_hold: bool = False,
        is_error: bool = False,
        estimated_cost_vnd: float = 0.0,
        month_key: str | None = None,
        fail_closed: bool = True,
    ) -> QuotaStatus:
        """Atomically enforce 1k packages (incl. holds/failures), 2k calls, and 6k/900 tokens."""
        target_month = month_key or datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        if db is None:
            status = QuotaStatus(
                month_key=target_month,
                packages_used=0,
                package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
                llm_calls_used=0,
                llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
                allowed=False,
                reason="Authoritative database session required for atomic OPS 08 quota check.",
            )
            if fail_closed:
                raise QuotaExceeded(status.reason or "Authoritative DB required.")
            return status

        if llm_calls < 0:
            raise ValueError("llm_calls must be non-negative.")
        if llm_calls > settings.LLM_MAX_CALLS_PER_PACKAGE:
            msg = (
                f"OPS 08 per-package LLM call cap exceeded "
                f"({llm_calls}/{settings.LLM_MAX_CALLS_PER_PACKAGE})."
            )
            if fail_closed:
                raise QuotaExceeded(msg)
            await self._persist_usage_row(
                db,
                month_key=target_month,
                task_id=task_id,
                answer_package_id=answer_package_id,
                llm_calls=llm_calls,
                input_tokens=max(0, input_tokens) + max(0, instruction_tokens),
                output_tokens=max(0, output_tokens),
                is_hold=True,
                is_error=is_error,
                estimated_cost_vnd=estimated_cost_vnd,
            )
            return QuotaStatus(
                month_key=target_month,
                packages_used=0,
                package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
                llm_calls_used=llm_calls,
                llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
                allowed=False,
                reason=msg,
            )

        token_check = self.validate_token_budget(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            instruction_tokens=instruction_tokens,
            raise_on_exceed=fail_closed,
        )
        if not token_check.allowed:
            if llm_calls > 0:
                await self._persist_usage_row(
                    db,
                    month_key=target_month,
                    task_id=task_id,
                    answer_package_id=answer_package_id,
                    llm_calls=llm_calls,
                    input_tokens=token_check.total_input_tokens,
                    output_tokens=output_tokens,
                    is_hold=True,
                    is_error=is_error,
                    estimated_cost_vnd=estimated_cost_vnd,
                )
            return QuotaStatus(
                month_key=target_month,
                packages_used=0,
                package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
                llm_calls_used=llm_calls,
                llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
                allowed=False,
                reason=token_check.reason,
            )

        await self._acquire_postgres_month_lock(db, target_month)
        agg_row = (
            await db.execute(
                select(
                    func.count(UsageCostMeter.id),
                    func.coalesce(func.sum(UsageCostMeter.llm_calls), 0),
                ).where(UsageCostMeter.month_key == target_month)
            )
        ).one()
        used_packages = int(agg_row[0] or 0)
        used_calls = int(agg_row[1] or 0)

        existing_calls = 0
        has_existing = False
        if answer_package_id:
            existing_calls_val = (
                await db.execute(
                    select(UsageCostMeter.llm_calls)
                    .where(
                        UsageCostMeter.month_key == target_month,
                        UsageCostMeter.answer_package_id == answer_package_id,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing_calls_val is not None:
                has_existing = True
                existing_calls = int(existing_calls_val)

        pkg_delta = 0 if has_existing else 1
        calls_delta = llm_calls - existing_calls

        pkg_quota = settings.ANSWER_MAX_PACKAGES_PER_MONTH
        call_quota = settings.LLM_MAX_CALLS_PER_MONTH
        if used_packages + pkg_delta > pkg_quota:
            reason = (
                f"OPS 08 monthly package cap reached ({used_packages}/{pkg_quota}, "
                "including holds and failures)."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
            if llm_calls > 0 or has_existing:
                await self._persist_usage_row(
                    db,
                    month_key=target_month,
                    task_id=task_id,
                    answer_package_id=answer_package_id,
                    llm_calls=llm_calls,
                    input_tokens=token_check.total_input_tokens,
                    output_tokens=output_tokens,
                    is_hold=True,
                    is_error=is_error,
                    estimated_cost_vnd=estimated_cost_vnd,
                )
            return QuotaStatus(
                month_key=target_month,
                packages_used=used_packages + (pkg_delta if llm_calls > 0 else 0),
                package_quota=pkg_quota,
                llm_calls_used=used_calls + calls_delta,
                llm_call_quota=call_quota,
                allowed=False,
                reason=reason,
            )

        if used_calls + calls_delta > call_quota:
            reason = (
                f"OPS 08 monthly LLM call cap exceeded "
                f"({used_calls + calls_delta}/{call_quota})."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
            if llm_calls > 0 or has_existing:
                await self._persist_usage_row(
                    db,
                    month_key=target_month,
                    task_id=task_id,
                    answer_package_id=answer_package_id,
                    llm_calls=llm_calls,
                    input_tokens=token_check.total_input_tokens,
                    output_tokens=output_tokens,
                    is_hold=True,
                    is_error=is_error,
                    estimated_cost_vnd=estimated_cost_vnd,
                )
            return QuotaStatus(
                month_key=target_month,
                packages_used=used_packages + (pkg_delta if llm_calls > 0 else 0),
                package_quota=pkg_quota,
                llm_calls_used=used_calls + calls_delta,
                llm_call_quota=call_quota,
                allowed=False,
                reason=reason,
            )

        await self._persist_usage_row(
            db,
            month_key=target_month,
            task_id=task_id,
            answer_package_id=answer_package_id,
            llm_calls=llm_calls,
            input_tokens=token_check.total_input_tokens,
            output_tokens=output_tokens,
            is_hold=is_hold,
            is_error=is_error,
            estimated_cost_vnd=estimated_cost_vnd,
        )
        return QuotaStatus(
            month_key=target_month,
            packages_used=used_packages + pkg_delta,
            package_quota=pkg_quota,
            llm_calls_used=used_calls + calls_delta,
            llm_call_quota=call_quota,
            allowed=True,
            reason=None,
        )

    async def record_audit_event(
        self,
        db: AsyncSession | None = None,
        *,
        actor_id: str,
        actor_role: str,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        detail: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Append an access-restricted audit trail record."""
        if db is None:
            return
        db.add(
            AuditLog(
                actor_id=actor_id,
                actor_role=actor_role,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
                detail=detail,
                metadata_json=metadata or {},
            )
        )
        commit_result = db.commit()
        if inspect.isawaitable(commit_result):
            await commit_result

    async def record_and_count_uptime_probes(
        self,
        db: AsyncSession,
        *,
        day_key: str,
        record_sample: bool,
        healthy: bool,
    ) -> tuple[int, int]:
        """Atomically persist (if requested) and count OPS 06 DB uptime samples for day_key."""
        if record_sample:
            db.add(
                AuditLog(
                    actor_id="system:ops06",
                    actor_role="system",
                    action="ops06.uptime_probe",
                    resource_type="runtime_health",
                    resource_id=day_key,
                    outcome="healthy" if healthy else "unhealthy",
                    metadata_json={"source": "database_fallback"},
                )
            )
            flush_result = db.flush()
            if inspect.isawaitable(flush_result):
                await flush_result

        total_result = await db.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "ops06.uptime_probe",
                AuditLog.resource_id == day_key,
            )
        )
        healthy_result = await db.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "ops06.uptime_probe",
                AuditLog.resource_id == day_key,
                AuditLog.outcome == "healthy",
            )
        )
        total_probes = int(total_result.scalar_one())
        healthy_probes = int(healthy_result.scalar_one())
        if record_sample:
            commit_result = db.commit()
            if inspect.isawaitable(commit_result):
                await commit_result
        return total_probes, healthy_probes

    @staticmethod
    def _effort_row_to_item(row: PilotEffortLog) -> PilotEffortLogItem:
        return PilotEffortLogItem(
            id=row.id,
            task_id=row.task_id,
            answer_package_id=row.answer_package_id,
            actor_id=row.actor_id,
            pilot_arm=cast(PilotArm, row.pilot_arm),
            outcome=cast(PilotEffortOutcome, row.outcome),
            lookup_seconds=row.lookup_seconds,
            verify_seconds=row.verify_seconds,
            manual_rework_seconds=row.manual_rework_seconds,
            total_seconds=row.total_seconds,
            is_lost_effort=row.is_lost_effort,
            note=row.note,
            created_at=_to_app_tz(row.created_at),
        )

    async def create_pilot_effort_log(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        payload: PilotEffortCreateRequest,
    ) -> PilotEffortLogItem:
        """Persist a Gate G3 pilot effort record after SoD and SEC 02 PII validation."""
        if UserRole.INDEPENDENT_EVALUATOR in user.roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Independent evaluator cannot submit pilot effort logs (SoD RULE-11-05).",
            )
        task_id = payload.task_id.strip()
        if not task_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="task_id không được để trống.",
            )
        if payload.note and scan_query_for_pii(payload.note).has_suspected_pii:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Không được nhập thông tin cá nhân khách hàng "
                    "(SĐT, email, CCCD/MST) vào ghi chú đo nỗ lực (SEC 02)."
                ),
            )

        total_seconds = (
            payload.lookup_seconds + payload.verify_seconds + payload.manual_rework_seconds
        )
        is_lost_effort = (payload.outcome != "resolved") or (payload.manual_rework_seconds > 0)
        row = PilotEffortLog(
            id=f"EFF-{uuid.uuid4().hex[:10].upper()}",
            task_id=task_id,
            answer_package_id=payload.answer_package_id,
            actor_id=user.user_id,
            pilot_arm=payload.pilot_arm,
            outcome=payload.outcome,
            lookup_seconds=payload.lookup_seconds,
            verify_seconds=payload.verify_seconds,
            manual_rework_seconds=payload.manual_rework_seconds,
            total_seconds=total_seconds,
            is_lost_effort=is_lost_effort,
            note=payload.note,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return self._effort_row_to_item(row)

    async def _query_pilot_effort_rows(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        outcome: PilotEffortOutcome | None = None,
        pilot_arm: PilotArm | None = None,
    ) -> list[PilotEffortLog]:
        if date_from is not None and date_to is not None and date_from > date_to:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="date_from must be less than or equal to date_to.",
            )
        stmt = select(PilotEffortLog)
        if not (user.roles & EFFORT_LOG_PRIVILEGED_ROLES):
            stmt = stmt.where(PilotEffortLog.actor_id == user.user_id)
        if outcome is not None:
            stmt = stmt.where(PilotEffortLog.outcome == outcome)
        if pilot_arm is not None:
            stmt = stmt.where(PilotEffortLog.pilot_arm == pilot_arm)
        stmt = stmt.order_by(PilotEffortLog.created_at.desc(), PilotEffortLog.id.desc())
        rows = list((await db.execute(stmt)).scalars().all())
        if date_from is None and date_to is None:
            return rows
        matched: list[PilotEffortLog] = []
        for row in rows:
            vn_day = _to_app_tz(row.created_at).date()
            if date_from is not None and vn_day < date_from:
                continue
            if date_to is not None and vn_day > date_to:
                continue
            matched.append(row)
        return matched

    async def list_pilot_effort_logs(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        outcome: PilotEffortOutcome | None = None,
        pilot_arm: PilotArm | None = None,
        limit: int = 200,
    ) -> PilotEffortListResponse:
        """Return Gate G3 effort summary over all matched rows plus newest-first items[:limit]."""
        rows = await self._query_pilot_effort_rows(
            db,
            user,
            date_from=date_from,
            date_to=date_to,
            outcome=outcome,
            pilot_arm=pilot_arm,
        )
        total_logs = len(rows)
        distinct_tasks = len({r.task_id for r in rows})
        resolved_count = sum(1 for r in rows if r.outcome == "resolved")
        lost_effort_count = sum(1 for r in rows if r.is_lost_effort)
        total_lost_seconds = sum(
            r.total_seconds if r.outcome != "resolved" else r.manual_rework_seconds
            for r in rows
        )
        by_outcome: dict[str, int] = {key: 0 for key in _PILOT_EFFORT_OUTCOMES}
        for row in rows:
            by_outcome[row.outcome] = by_outcome.get(row.outcome, 0) + 1

        summary = PilotEffortSummary(
            distinct_tasks=distinct_tasks,
            total_logs=total_logs,
            avg_total_seconds=(
                round(sum(r.total_seconds for r in rows) / total_logs, 2) if total_logs else 0.0
            ),
            resolved_count=resolved_count,
            resolved_rate=round(resolved_count / total_logs, 4) if total_logs else 0.0,
            lost_effort_count=lost_effort_count,
            total_lost_seconds=total_lost_seconds,
            by_outcome=by_outcome,
        )
        return PilotEffortListResponse(
            timezone=settings.APP_TIMEZONE,
            summary=summary,
            items=[self._effort_row_to_item(r) for r in rows[:limit]],
        )

    async def export_pilot_effort_csv(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        outcome: PilotEffortOutcome | None = None,
        pilot_arm: PilotArm | None = None,
    ) -> bytes:
        """Serialize matched pilot effort logs to UTF-8 RFC 4180 CSV with formula neutralization."""
        rows = await self._query_pilot_effort_rows(
            db,
            user,
            date_from=date_from,
            date_to=date_to,
            outcome=outcome,
            pilot_arm=pilot_arm,
        )
        buf = io.StringIO(newline="")
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(_EFFORT_CSV_HEADERS)
        for r in rows:
            writer.writerow(
                [
                    r.id,
                    _sanitize_csv_cell(r.task_id),
                    _sanitize_csv_cell(r.answer_package_id),
                    _sanitize_csv_cell(r.actor_id),
                    r.pilot_arm,
                    r.outcome,
                    r.lookup_seconds,
                    r.verify_seconds,
                    r.manual_rework_seconds,
                    r.total_seconds,
                    str(r.is_lost_effort).lower(),
                    _sanitize_csv_cell(r.note),
                    _to_app_tz(r.created_at).isoformat(),
                ]
            )
        return buf.getvalue().encode("utf-8")

    async def export_open_handover_bundle_async(
        self,
        db: AsyncSession,
        current_user: AuthenticatedUser,
    ) -> tuple[bytes, OpenExportBundleManifest]:
        """Export deterministic UTF-8 CSV/JSONL ZIP exit bundle with SHA-256 manifest (OPS 08)."""
        is_full_exit_role = bool(current_user.roles & _OPEN_EXIT_FULL_ROLES)

        passages = list(
            (await db.execute(select(Passage).order_by(Passage.id.asc()))).scalars().all()
        )
        critical_fields = list(
            (await db.execute(select(CriticalField).order_by(CriticalField.id.asc())))
            .scalars()
            .all()
        )
        if not is_full_exit_role:
            passages = [
                p for p in passages if check_policy_audience(current_user, [p.audience])
            ]
            critical_fields = [
                cf for cf in critical_fields if check_policy_audience(current_user, [cf.audience])
            ]

        policy_versions = list(
            (await db.execute(select(PolicyVersion).order_by(PolicyVersion.id.asc())))
            .scalars()
            .all()
        )
        lifecycle_events = list(
            (
                await db.execute(
                    select(PolicyLifecycleEvent).order_by(PolicyLifecycleEvent.id.asc())
                )
            )
            .scalars()
            .all()
        )
        if not is_full_exit_role:
            policy_versions = [
                pv for pv in policy_versions if check_policy_audience(current_user, [pv.audience])
            ]
            visible_pv_ids = {pv.id for pv in policy_versions}
            lifecycle_events = [
                ev for ev in lifecycle_events if ev.policy_version_id in visible_pv_ids
            ]
        referrals = list(
            (await db.execute(select(LocalReferral).order_by(LocalReferral.id.asc())))
            .scalars()
            .all()
        )
        feedbacks = list(
            (await db.execute(select(FeedbackCandidate).order_by(FeedbackCandidate.id.asc())))
            .scalars()
            .all()
        )

        passage_rows = [
            [
                _sanitize_csv_cell(p.id),
                _sanitize_csv_cell(p.document_id),
                _sanitize_csv_cell(p.document_version_id),
                _sanitize_csv_cell(p.title),
                _sanitize_csv_cell(p.content),
                _sanitize_csv_cell(p.source_ref),
                p.page_number,
                _sanitize_csv_cell(p.clause_ref),
                _sanitize_csv_cell(p.language),
                _sanitize_csv_cell(p.scope),
                _sanitize_csv_cell(p.audience),
                _sanitize_csv_cell(p.status),
                str(bool(p.is_tombstoned)).lower(),
            ]
            for p in passages
        ]
        cf_rows = [
            [
                _sanitize_csv_cell(cf.id),
                _sanitize_csv_cell(cf.policy_id),
                _sanitize_csv_cell(cf.policy_version_id),
                _sanitize_csv_cell(cf.document_version_id),
                _sanitize_csv_cell(cf.field_name),
                _sanitize_csv_cell(cf.field_type),
                _sanitize_csv_cell(cf.operator),
                _sanitize_csv_cell(cf.value),
                _sanitize_csv_cell(cf.unit),
                _sanitize_csv_cell(cf.currency),
                _sanitize_csv_cell(cf.approval_role),
                _sanitize_csv_cell(cf.time_limit),
                _sanitize_csv_cell(cf.exception_condition),
                _sanitize_csv_cell(cf.required_documents),
                _sanitize_csv_cell(cf.source_clause),
                _sanitize_csv_cell(cf.scope),
                _sanitize_csv_cell(cf.audience),
                _sanitize_csv_cell(cf.status),
                str(bool(cf.is_tombstoned)).lower(),
            ]
            for cf in critical_fields
        ]
        pv_records = [
            {
                "id": pv.id,
                "policy_id": pv.policy_id,
                "document_version_id": pv.document_version_id,
                "scope": pv.scope,
                "audience": pv.audience,
                "status": pv.status,
                "effective_from": _dt_iso(pv.effective_from),
                "effective_to": _dt_iso(pv.effective_to),
                "recorded_at": _dt_iso(pv.recorded_at),
                "supersedes_version_id": pv.supersedes_version_id,
                "owner": pv.owner,
                "approver": pv.approver,
            }
            for pv in policy_versions
        ]
        ple_records = [
            {
                "id": ev.id,
                "policy_version_id": ev.policy_version_id,
                "from_status": ev.from_status,
                "to_status": ev.to_status,
                "actor_id": ev.actor_id,
                "actor_role": ev.actor_role,
                "reason": ev.reason,
                "created_at": _dt_iso(ev.created_at),
            }
            for ev in lifecycle_events
        ]
        referral_records = [
            {
                "id": r.id,
                "task_id": r.task_id,
                "answer_package_id": r.answer_package_id,
                "requester_id": r.requester_id,
                "owner_role": r.owner_role,
                "target_owner": r.target_owner,
                "policy_family": r.policy_family,
                "question_summary": _redact_pii_text(r.question_summary),
                "minimal_context": _redact_pii_value(dict(r.minimal_context or {})),
                "hold_reason": _redact_pii_text(r.hold_reason),
                "status": r.status,
                "owner_response": _redact_pii_text(r.owner_response),
                "owner_responded_at": _dt_iso(r.owner_responded_at),
                "responded_by": r.responded_by,
                "resolution_note": _redact_pii_text(r.resolution_note),
                "closed_at": _dt_iso(r.closed_at),
                "closed_by": r.closed_by,
                "created_at": _dt_iso(r.created_at),
            }
            for r in referrals
        ]
        feedback_records = [
            {
                "id": fb.id,
                "task_id": fb.task_id,
                "answer_package_id": fb.answer_package_id,
                "reporter_id": fb.reporter_id,
                "reason": _redact_pii_text(fb.reason),
                "unanswered_topic": _redact_pii_text(fb.unanswered_topic),
                "comment": _redact_pii_text(fb.comment),
                "candidate_status": fb.candidate_status,
                "auto_applied": bool(fb.auto_applied),
                "created_at": _dt_iso(fb.created_at),
            }
            for fb in feedbacks
        ]

        datasets: list[tuple[str, Literal["csv", "jsonl"], int, bytes]] = [
            (
                "passages.csv",
                "csv",
                len(passage_rows),
                _encode_csv_rows(_PASSAGE_CSV_HEADERS, passage_rows),
            ),
            (
                "critical_fields.csv",
                "csv",
                len(cf_rows),
                _encode_csv_rows(_CRITICAL_FIELD_CSV_HEADERS, cf_rows),
            ),
            (
                "policy_versions.jsonl",
                "jsonl",
                len(pv_records),
                _encode_jsonl_rows(pv_records),
            ),
            (
                "policy_lifecycle_events.jsonl",
                "jsonl",
                len(ple_records),
                _encode_jsonl_rows(ple_records),
            ),
            (
                "referrals.jsonl",
                "jsonl",
                len(referral_records),
                _encode_jsonl_rows(referral_records),
            ),
            (
                "feedback_candidates.jsonl",
                "jsonl",
                len(feedback_records),
                _encode_jsonl_rows(feedback_records),
            ),
        ]

        if is_full_exit_role:
            audit_rows = list(
                (await db.execute(select(AuditLog).order_by(AuditLog.id.asc()))).scalars().all()
            )
            audit_records = [
                {
                    "id": a.id,
                    "actor_id": a.actor_id,
                    "actor_role": a.actor_role,
                    "action": a.action,
                    "resource_type": a.resource_type,
                    "resource_id": a.resource_id,
                    "outcome": a.outcome,
                    "detail": a.detail,
                    "metadata": dict(a.metadata_json or {}),
                    "created_at": _dt_iso(a.created_at),
                }
                for a in audit_rows
            ]
            datasets.append(
                (
                    "audit_logs.jsonl",
                    "jsonl",
                    len(audit_records),
                    _encode_jsonl_rows(audit_records),
                )
            )

        entries = [
            OpenExportFileEntry(
                path=path,
                format=fmt,
                rows=row_count,
                bytes=len(payload_bytes),
                sha256=hashlib.sha256(payload_bytes).hexdigest(),
            )
            for path, fmt, row_count, payload_bytes in datasets
        ]
        exported_by_role = _primary_role_value(current_user)
        manifest = OpenExportBundleManifest(
            timezone=settings.APP_TIMEZONE,
            exported_at_vn=datetime.now(ZoneInfo(settings.APP_TIMEZONE)),
            exported_by_role=exported_by_role,
            o1_customer_records_excluded=True,
            audit_logs_included=is_full_exit_role,
            files=entries,
        )
        manifest_bytes = (manifest.model_dump_json(indent=2) + "\n").encode("utf-8")

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path, _fmt, _row_count, payload_bytes in datasets:
                info = zipfile.ZipInfo(filename=path, date_time=_DETERMINISTIC_ZIP_DT)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, payload_bytes)
            manifest_info = zipfile.ZipInfo(
                filename="manifest.json", date_time=_DETERMINISTIC_ZIP_DT
            )
            manifest_info.compress_type = zipfile.ZIP_DEFLATED
            manifest_info.external_attr = 0o644 << 16
            zf.writestr(manifest_info, manifest_bytes)

        zip_bytes = zip_buf.getvalue()
        await self.record_audit_event(
            db,
            actor_id=current_user.user_id,
            actor_role=exported_by_role,
            action="export_open_bundle",
            resource_type="open_exit_bundle",
            resource_id="ckpa-open-exit-bundle.zip",
            outcome="success",
            detail=(
                f"Exported {len(entries)} open-format handover files "
                f"(audit_logs_included={is_full_exit_role})."
            ),
            metadata={
                "bundle_sha256": hashlib.sha256(zip_bytes).hexdigest(),
                "audit_logs_included": is_full_exit_role,
                "o1_customer_records_excluded": True,
                "file_counts": {entry.path: entry.rows for entry in entries},
            },
        )
        return zip_bytes, manifest


register_default_audit_meter_port(AuditService())
