"""Admin governance HTTP router (/api/v1/admin/*)."""

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.knowledge.change_impact_schemas import ChangeImpactReportResponse
from src.modules.policy.admin.schemas import (
    AdminOpsSummaryResponse,
    AdminPolicyVersionItem,
    EmergencyDisableRequest,
    InstantWithdrawalRequest,
    InstantWithdrawalResponse,
    LifecycleTransitionRequest,
    LifecycleTransitionResponse,
    UptimeProbeResponse,
    VectorReindexResponse,
)
from src.modules.policy.admin.service import AdminService
from src.shared.auth import AuthenticatedUser, get_current_user, require_roles
from src.shared.enums import PolicyFamily, PolicyLifecycleStatus, UserRole

router = APIRouter()
service = AdminService()


@router.get("/policies", response_model=list[AdminPolicyVersionItem])
async def list_admin_policy_versions(
    status: PolicyLifecycleStatus | None = Query(default=None),
    policy_family: PolicyFamily | None = Query(default=None),
    include_withdrawn: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> list[AdminPolicyVersionItem]:
    """List lifecycle-governed PolicyVersions with allowed KNW 03 transitions and counts."""
    _ = current_user
    return await service.list_policy_versions(
        db,
        status=status,
        policy_family=policy_family,
        include_withdrawn=include_withdrawn,
        limit=limit,
    )


@router.post("/policies/{policy_version_id}/transition", response_model=LifecycleTransitionResponse)
async def transition_policy_lifecycle(
    policy_version_id: str,
    payload: LifecycleTransitionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> LifecycleTransitionResponse:
    """Execute an auditable KNW 03 lifecycle state transition."""
    return await service.transition_policy_status(
        db, current_user, policy_version_id, payload.target_status, payload.reason
    )


@router.post("/policies/{policy_version_id}/withdraw", response_model=InstantWithdrawalResponse)
async def withdraw_policy_immediately(
    policy_version_id: str,
    payload: InstantWithdrawalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> InstantWithdrawalResponse:
    """Immediately withdraw a policy, block live retrieval, and purge caches within <= 5m."""
    return await service.withdraw_policy_immediately(
        db, current_user, policy_version_id, payload.reason
    )


@router.post("/emergency-disable")
async def toggle_emergency_disable(
    payload: EmergencyDisableRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> dict[str, object]:
    """Toggle emergency disable mode while preserving manual CSV lookup fallback (OPS 05)."""
    return await service.set_emergency_disable(
        current_user, payload.disabled, payload.reason, db=db
    )


@router.get("/emergency-disable")
async def get_emergency_disable_status(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, object]:
    """Inspect OPS 05 emergency disable & Manual Search / Referral fallback state."""
    _ = current_user
    return await service.get_emergency_disable_state()


@router.get("/ops-summary", response_model=AdminOpsSummaryResponse)
async def get_admin_ops_summary(
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> AdminOpsSummaryResponse:
    """Inspect active RFP/SRS Base Scope limits, runtime flags, and vector coverage."""
    _ = current_user
    return await service.get_ops_summary_async(db)


@router.post("/reindex-embeddings", response_model=VectorReindexResponse, status_code=202)
async def reindex_passage_embeddings(
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.ADMINISTRATOR)
    ),
) -> VectorReindexResponse:
    """Dispatch Celery pgvector embedding indexing for active unindexed (or all) passages."""
    return await service.reindex_embeddings_async(db, current_user, force=force)


@router.get("/uptime-probe", response_model=UptimeProbeResponse)
async def probe_ops06_uptime(
    record_sample: bool = True,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> UptimeProbeResponse:
    """Execute OPS 06 uptime SLA probe (>=99.5%, 08:00-17:00 Asia/Ho_Chi_Minh)."""
    _ = current_user
    return await service.run_ops06_uptime_probe(db, record_sample=record_sample)


@router.get("/change-impacts", response_model=list[ChangeImpactReportResponse])
async def list_change_impacts(
    policy_version_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> list[ChangeImpactReportResponse]:
    """List source/lifecycle change reports and stale-answer counts (KNW 04)."""
    _ = current_user
    return await service.list_change_impacts(
        db, policy_version_id=policy_version_id, limit=limit
    )


@router.get("/manual-csv-fallback")
async def download_approved_manual_csv_fallback(
    dataset: str = Query(
        default="passages",
        pattern="^(passages|critical_fields|passages_template|critical_fields_template)$",
    ),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    """Serve RBAC- and lifecycle-filtered manual CSV fallback fixture in isolated-test."""
    filename, raw_bytes = service.load_approved_manual_csv(dataset, user=current_user)
    return Response(
        content=raw_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
