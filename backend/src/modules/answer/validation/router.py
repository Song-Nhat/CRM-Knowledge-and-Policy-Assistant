"""Validation HTTP router (/api/v1/validation/*) — thin adapter delegating to ValidationService."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.answer.validation.schemas import (
    FinalValidationRequest,
    FinalValidationResponse,
)
from src.modules.answer.validation.service import ValidationService
from src.modules.knowledge.service import KnowledgeService
from src.shared.auth import AuthenticatedUser, get_current_user

router = APIRouter()
validation_service = ValidationService()
knowledge_service = KnowledgeService()


@router.post("/verify", response_model=FinalValidationResponse)
async def verify_authoritative_state(
    payload: FinalValidationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> FinalValidationResponse:
    """Revalidate stored stale state and each citation against authoritative DB rows."""
    return await validation_service.verify_stored_answer_state(
        db,
        current_user,
        payload,
        knowledge_service=knowledge_service,
    )
