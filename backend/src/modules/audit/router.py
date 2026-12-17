"""Audit, Cost Meter, and Open Export HTTP router (/api/v1/audit/*)."""

import hashlib
from datetime import date

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.audit.schemas import (
    AuditLogResponse,
    CostMeterSummaryResponse,
    OpenExportResponse,
    PilotArm,
    PilotEffortCreateRequest,
    PilotEffortListResponse,
    PilotEffortLogItem,
    PilotEffortOutcome,
)
from src.modules.audit.service import AuditService
from src.shared.auth import AuthenticatedUser, get_current_user, require_roles
from src.shared.enums import UserRole

router = APIRouter()
service = AuditService()


@router.get("/logs", response_model=list[AuditLogResponse])
async def get_restricted_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.PRIVACY_SECURITY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> list[AuditLogResponse]:
    """Read access-restricted audit trail (privacy_security_owner / administrator only)."""
    _ = current_user
    return await service.list_audit_logs(db, limit=limit)


@router.get("/cost-meter", response_model=CostMeterSummaryResponse)
async def get_monthly_cost_meter(
    month_key: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.ADMINISTRATOR, UserRole.POLICY_OWNER)
    ),
) -> CostMeterSummaryResponse:
    """Inspect monthly LLM calls, tokens, packages, holds, and errors (OPS 06)."""
    _ = current_user
    return await service.summarize_month_usage(db, month_key=month_key)


@router.get("/export-open", response_model=OpenExportResponse)
async def export_open_handover_manifest(
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(
            UserRole.ADMINISTRATOR,
            UserRole.POLICY_OWNER,
            UserRole.STEWARD,
            UserRole.PRIVACY_SECURITY_OWNER,
        )
    ),
) -> OpenExportResponse:
    """Export open non-proprietary dataset metadata supporting exit without lock-in (OPS 08)."""
    return await service.build_open_export_manifest_async(db, current_user=current_user)


@router.get("/export-open/bundle")
async def export_open_handover_bundle(
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(
            UserRole.ADMINISTRATOR,
            UserRole.POLICY_OWNER,
            UserRole.STEWARD,
            UserRole.PRIVACY_SECURITY_OWNER,
        )
    ),
) -> Response:
    """Export full deterministic UTF-8 CSV/JSONL ZIP exit bundle with SHA-256 manifest (OPS 08)."""
    zip_bytes, _manifest = await service.export_open_handover_bundle_async(db, current_user)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="ckpa-open-exit-bundle.zip"',
            "X-CKPA-Export-SHA256": hashlib.sha256(zip_bytes).hexdigest(),
        },
    )


@router.post(
    "/effort-logs",
    response_model=PilotEffortLogItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_pilot_effort_log(
    payload: PilotEffortCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> PilotEffortLogItem:
    """Record a Gate G3 pilot effort entry (denied to independent_evaluator per SoD)."""
    return await service.create_pilot_effort_log(db, current_user, payload)


@router.get("/effort-logs", response_model=PilotEffortListResponse)
async def list_pilot_effort_logs(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    outcome: PilotEffortOutcome | None = Query(default=None),
    pilot_arm: PilotArm | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> PilotEffortListResponse:
    """List Gate G3 pilot effort logs with summary (non-privileged users see own rows only)."""
    return await service.list_pilot_effort_logs(
        db,
        current_user,
        date_from=date_from,
        date_to=date_to,
        outcome=outcome,
        pilot_arm=pilot_arm,
        limit=limit,
    )


@router.get("/effort-logs/export.csv")
async def export_pilot_effort_logs_csv(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    outcome: PilotEffortOutcome | None = Query(default=None),
    pilot_arm: PilotArm | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(
            UserRole.ADMINISTRATOR,
            UserRole.POLICY_OWNER,
            UserRole.STEWARD,
            UserRole.PRIVACY_SECURITY_OWNER,
            UserRole.INDEPENDENT_EVALUATOR,
        )
    ),
) -> Response:
    """Export Gate G3 pilot effort logs as UTF-8 RFC 4180 CSV with VN timestamps."""
    csv_bytes = await service.export_pilot_effort_csv(
        db,
        current_user,
        date_from=date_from,
        date_to=date_to,
        outcome=outcome,
        pilot_arm=pilot_arm,
    )
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pilot_effort_logs.csv"'},
    )
