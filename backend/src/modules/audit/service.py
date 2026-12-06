"""Restricted audit logging, OPS 06/08 atomic usage metering, and open exit export service."""

from datetime import datetime
from zlib import crc32
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.audit.schemas import (
    AuditLogResponse,
    CostMeterSummaryResponse,
    OpenExportResponse,
    TokenBudgetCheckResponse,
)
from src.modules.collaboration.referral.models import LocalReferral
from src.modules.knowledge.models import Passage
from src.modules.policy.models import CriticalField
from src.shared.contracts import QuotaStatus
from src.shared.exceptions import QuotaExceeded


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
                created_at=r.created_at,
            )
            for r in rows
        ]

    async def summarize_month_usage(
        self, db: AsyncSession, month_key: str | None = None
    ) -> CostMeterSummaryResponse:
        """Aggregate monthly packages, LLM calls, tokens, holds, and errors (OPS 06)."""
        target_month = month_key or datetime.now(ZoneInfo(settings.APP_TIMEZONE)).strftime("%Y-%m")
        stmt = select(
            func.count(UsageCostMeter.id),
            func.coalesce(func.sum(UsageCostMeter.llm_calls), 0),
            func.coalesce(func.sum(UsageCostMeter.input_tokens), 0),
            func.coalesce(func.sum(UsageCostMeter.output_tokens), 0),
            func.coalesce(func.sum(case((UsageCostMeter.is_hold.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((UsageCostMeter.is_error.is_(True), 1), else_=0)), 0),
        ).where(UsageCostMeter.month_key == target_month)
        total_pkg, total_calls, total_in, total_out, holds, errors = (
            await db.execute(stmt)
        ).one()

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
        """Persist a UsageCostMeter row and commit."""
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
        lock_stmt = (
            select(UsageCostMeter)
            .where(UsageCostMeter.month_key == target_month)
            .with_for_update()
        )
        locked_rows = (await db.execute(lock_stmt)).scalars().all()
        used_packages = len(locked_rows)
        used_calls = sum(int(row.llm_calls) for row in locked_rows)

        pkg_quota = settings.ANSWER_MAX_PACKAGES_PER_MONTH
        call_quota = settings.LLM_MAX_CALLS_PER_MONTH
        if used_packages + 1 > pkg_quota:
            reason = (
                f"OPS 08 monthly package cap reached ({used_packages}/{pkg_quota}, "
                "including holds and failures)."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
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
                packages_used=used_packages + (1 if llm_calls > 0 else 0),
                package_quota=pkg_quota,
                llm_calls_used=used_calls + llm_calls,
                llm_call_quota=call_quota,
                allowed=False,
                reason=reason,
            )

        if used_calls + llm_calls > call_quota:
            reason = (
                f"OPS 08 monthly LLM call cap exceeded "
                f"({used_calls + llm_calls}/{call_quota})."
            )
            if fail_closed:
                raise QuotaExceeded(reason)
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
                packages_used=used_packages + (1 if llm_calls > 0 else 0),
                package_quota=pkg_quota,
                llm_calls_used=used_calls + llm_calls,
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
            packages_used=used_packages + 1,
            package_quota=pkg_quota,
            llm_calls_used=used_calls + llm_calls,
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
