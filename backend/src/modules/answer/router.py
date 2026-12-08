"""Verified synchronous Q&A router (/api/v1/answer/*) — never streams pre-validation."""

import json

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway import OpenAICompatibleGateway
from src.db import get_db
from src.modules.answer.schemas import AnswerPackage, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService, PipelineStageTimings
from src.modules.knowledge.router import service as knowledge_service
from src.modules.policy.admin.router import service as admin_service
from src.shared.auth import AuthenticatedUser, get_current_user
from src.shared.enums import UserRole
from src.shared.exceptions import AccessDenied

router = APIRouter()
service = AnswerOrchestratorService(llm_generator=OpenAICompatibleGateway())

_FUTURE_PREVIEW_ROLES: frozenset[UserRole] = frozenset(
    {UserRole.POLICY_OWNER, UserRole.STEWARD, UserRole.ADMINISTRATOR}
)


def _enforce_future_preview_rbac(
    user: AuthenticatedUser, payload: AnswerQueryRequest
) -> None:
    """Deny future-preview requests from non-privileged roles (SEC 01)."""
    if payload.allow_future_preview and not (user.roles & _FUTURE_PREVIEW_ROLES):
        raise AccessDenied(
            "FUTURE_PREVIEW_FORBIDDEN: Chỉ Policy Owner, Steward hoặc Administrator "
            "mới được xem trước chính sách chưa hiệu lực (SEC 01)."
        )


async def _resolve_snapshot_age_hours(db: AsyncSession) -> float | None:
    """Fetch latest corpus snapshot age best-effort for AnswerPackage freshness badge."""
    try:
        snapshot = await knowledge_service.get_latest_snapshot_age(db)
        return snapshot.snapshot_age_hours
    except Exception:
        return None


def _set_telemetry_headers(response: Response, timings: PipelineStageTimings) -> None:
    """Attach non-sensitive OPS 02/06/08 telemetry headers without altering AnswerPackage JSON."""
    response.headers["X-CKPA-Input-Tokens"] = str(timings.input_tokens)
    response.headers["X-CKPA-Output-Tokens"] = str(timings.output_tokens)
    response.headers["X-CKPA-Stage-Timings-Ms"] = json.dumps(timings.as_dict())
    response.headers["X-CKPA-Silent-Truncation"] = "false"
    response.headers["X-CKPA-Prompt-Version"] = timings.prompt_version
    response.headers["X-CKPA-Dropped-Passages"] = ",".join(timings.dropped_passage_ids)
    response.headers["X-CKPA-Guidance-Length-Status"] = timings.guidance_length_status or "na"
    response.headers["X-CKPA-Repair-Attempted"] = "true" if timings.repair_attempted else "false"
    response.headers["X-CKPA-Estimated-Cost-Vnd"] = f"{timings.estimated_cost_vnd:.2f}"


@router.post("", response_model=AnswerPackage)
async def ask_policy_question(
    payload: AnswerQueryRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AnswerPackage:
    """Return a validated 7-part AnswerPackage (synchronous only; no unverified stream)."""
    _enforce_future_preview_rbac(current_user, payload)
    emergency_disabled = await admin_service.is_emergency_disabled()
    snapshot_age_hours = await _resolve_snapshot_age_hours(db)
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=False,
        is_follow_up=False,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
        snapshot_age_hours=snapshot_age_hours,
    )
    await db.commit()
    _set_telemetry_headers(response, timings)
    return package


@router.post("/follow-up", response_model=AnswerPackage)
async def ask_follow_up_question(
    payload: AnswerQueryRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AnswerPackage:
    """Process a clarified follow-up question while preserving the original task_id."""
    _enforce_future_preview_rbac(current_user, payload)
    emergency_disabled = await admin_service.is_emergency_disabled()
    snapshot_age_hours = await _resolve_snapshot_age_hours(db)
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=False,
        is_follow_up=True,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
        snapshot_age_hours=snapshot_age_hours,
    )
    await db.commit()
    _set_telemetry_headers(response, timings)
    return package


@router.post("/regenerate", response_model=AnswerPackage)
async def regenerate_answer_package(
    payload: AnswerQueryRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AnswerPackage:
    """Regenerate an AnswerPackage preserving task_id after source updates/clarification."""
    _enforce_future_preview_rbac(current_user, payload)
    emergency_disabled = await admin_service.is_emergency_disabled()
    snapshot_age_hours = await _resolve_snapshot_age_hours(db)
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=True,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
        snapshot_age_hours=snapshot_age_hours,
    )
    await db.commit()
    _set_telemetry_headers(response, timings)
    return package
