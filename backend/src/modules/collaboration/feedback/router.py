"""Feedback & knowledge candidate HTTP router (/api/v1/feedback/*)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.collaboration.feedback.schemas import (
    CurationExportResponse,
    FeedbackCandidateResponse,
    FeedbackCreateRequest,
    UnansweredTopicCount,
)
from src.modules.collaboration.feedback.service import FeedbackService
from src.shared.auth import AuthenticatedUser, get_current_user, require_roles
from src.shared.enums import FeedbackReason, UserRole

router = APIRouter()
service = FeedbackService()


@router.post("", response_model=FeedbackCandidateResponse, status_code=201)
async def submit_feedback(
    payload: FeedbackCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> FeedbackCandidateResponse:
    """Record 5-reason staff feedback (queued as candidate; never auto-trained)."""
    return await service.submit_feedback(db, current_user, payload)


@router.get("/candidates", response_model=list[FeedbackCandidateResponse])
async def list_feedback_candidates(
    reason: FeedbackReason | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(
            UserRole.STEWARD,
            UserRole.POLICY_OWNER,
            UserRole.ADMINISTRATOR,
            UserRole.PRIVACY_SECURITY_OWNER,
        )
    ),
) -> list[FeedbackCandidateResponse]:
    """List feedback candidates awaiting steward curation."""
    return await service.list_candidates(db, reason_filter=reason, viewer=current_user)


@router.get("/unanswered-topics", response_model=list[UnansweredTopicCount])
async def list_anonymous_unanswered_topics(
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.STEWARD, UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR)
    ),
) -> list[UnansweredTopicCount]:
    """Return repeated unanswered topics without reporter or task identifiers (KNW 07)."""
    _ = current_user
    return await service.unanswered_topic_counts(db)


@router.get("/curation-export", response_model=CurationExportResponse)
async def export_curation_review_queue(
    reason: FeedbackReason | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(
        require_roles(
            UserRole.STEWARD,
            UserRole.POLICY_OWNER,
            UserRole.ADMINISTRATOR,
            UserRole.PRIVACY_SECURITY_OWNER,
        )
    ),
) -> CurationExportResponse:
    """Export PII-redacted feedback candidates & k>=5 unanswered topics for manual curation."""
    return await service.build_curation_export(db, reason_filter=reason, viewer=current_user)
