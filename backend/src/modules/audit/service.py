"""Restricted audit logging, OPS 06/08 atomic usage metering, and open exit export service."""

import csv
import io
import uuid
from datetime import UTC, date, datetime
from typing import cast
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
    OpenExportResponse,
    PilotArm,
    PilotEffortCreateRequest,
    PilotEffortListResponse,
    PilotEffortLogItem,
    PilotEffortOutcome,
    PilotEffortSummary,
    TokenBudgetCheckResponse,
)
from src.modules.collaboration.referral.models import LocalReferral
from src.modules.knowledge.models import Passage
from src.modules.policy.models import CriticalField
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import QuotaStatus
from src.shared.enums import UserRole
from src.shared.exceptions import QuotaExceeded
from src.shared.pii_guard import scan_query_for_pii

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


def _to_app_tz(dt: datetime) -> datetime:
    """Convert naive (assumed UTC) or aware DB timestamps to configured VN timezone."""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(ZoneInfo(settings.APP_TIMEZONE))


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
        self, db: AsyncSession | None = None
    ) -> OpenExportResponse:
        """Describe open non-proprietary export bundle with live DB record counts (OPS 08 / G4)."""
        if db is None:
            return self.build_open_export_manifest()
        passage_count = int((await db.execute(select(func.count(Passage.id)))).scalar_one() or 0)
        cf_count = int((await db.execute(select(func.count(CriticalField.id)))).scalar_one() or 0)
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
        if input_tokens < 0 or output_tokens < 0 or instruction_tokens < 0:
            raise ValueError("Token counts must be non-negative.")

        total_input = input_tokens + instruction_tokens
        max_in = settings.LLM_MAX_INPUT_TOKENS
        max_out = settings.LLM_MAX_OUTPUT_TOKENS
        reason: str | None = None
        allowed = True

        if total_input > max_in:
            allowed = False
            reason = (
                f"OPS 08 input token cap exceeded ({total_input}/{max_in}, "
                "including instructions); silent truncation is forbidden."
            )
        elif output_tokens > max_out:
            allowed = False
            reason = (
                f"OPS 08 output token cap exceeded ({output_tokens}/{max_out}); "
                "silent truncation is forbidden."
            )

        result = TokenBudgetCheckResponse(
            allowed=allowed,
            input_tokens=input_tokens,
            instruction_tokens=instruction_tokens,
            total_input_tokens=total_input,
            max_input_tokens=max_in,
            output_tokens=output_tokens,
            max_output_tokens=max_out,
            silent_truncation_permitted=False,
            reason=reason,
        )
        if not allowed and raise_on_exceed:
            raise QuotaExceeded(reason or "OPS 08 token budget exceeded.")
        return result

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
        await db.commit()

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
