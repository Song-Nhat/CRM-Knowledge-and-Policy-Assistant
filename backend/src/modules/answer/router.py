"""Verified synchronous Q&A router (/api/v1/answer/*) — never streams pre-validation."""

import json

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway import OpenAICompatibleGateway
from src.db import get_db
from src.modules.answer.schemas import AnswerPackage, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService, PipelineStageTimings
from src.modules.policy.admin.router import service as admin_service
from src.shared.auth import AuthenticatedUser, get_current_user

router = APIRouter()
service = AnswerOrchestratorService(llm_generator=OpenAICompatibleGateway())


def _set_telemetry_headers(response: Response, timings: PipelineStageTimings) -> None:
    """Attach non-sensitive OPS 02/06/08 telemetry headers without altering AnswerPackage JSON."""
    response.headers["X-CKPA-Input-Tokens"] = str(timings.input_tokens)
    response.headers["X-CKPA-Output-Tokens"] = str(timings.output_tokens)
    response.headers["X-CKPA-Stage-Timings-Ms"] = json.dumps(timings.as_dict())
    response.headers["X-CKPA-Silent-Truncation"] = "false"


@router.post("", response_model=AnswerPackage)
async def ask_policy_question(
    payload: AnswerQueryRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AnswerPackage:
    """Return a validated 7-part AnswerPackage (synchronous only; no unverified stream)."""
    emergency_disabled = await admin_service.is_emergency_disabled()
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=False,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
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
    emergency_disabled = await admin_service.is_emergency_disabled()
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=False,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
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
    emergency_disabled = await admin_service.is_emergency_disabled()
    package, timings = await service.execute_pipeline_with_timings(
        current_user,
        payload,
        db=db,
        is_regenerate=True,
        emergency_disabled=emergency_disabled,
        emergency_disable_checker=admin_service.is_emergency_disabled,
    )
    await db.commit()
    _set_telemetry_headers(response, timings)
    return package
