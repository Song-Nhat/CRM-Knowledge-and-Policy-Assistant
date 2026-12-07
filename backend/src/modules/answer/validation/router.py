"""Validation HTTP router (/api/v1/validation/*) — never trusts unverified LLM outputs."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.validation.schemas import (
    CitationCheckInput,
    FinalValidationRequest,
    FinalValidationResponse,
)
from src.modules.answer.validation.service import ValidationService
from src.modules.knowledge.change_impact import ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
from src.modules.knowledge.service import KnowledgeService
from src.modules.policy.models import CriticalField, PolicyVersion
from src.shared.auth import AuthenticatedUser, get_current_user
from src.shared.enums import PolicyLifecycleStatus
from src.shared.exceptions import (
    AccessDenied,
    CitationValidationFailed,
    PolicyWithdrawn,
)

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
    stored_package = await db.get(AnswerPackageRecord, payload.answer_id)
    if stored_package is None:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            verified_citations_count=0,
            errors=["Stored answer package not found; answer blocked."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    if stored_package.user_id != current_user.user_id:
        raise AccessDenied("Answer package is not available to the current user.")
    if stored_package.is_stale:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            verified_citations_count=0,
            errors=["Answer package was marked stale by a KNW 04 source change."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )

    package_payload = stored_package.package_payload
    if not isinstance(package_payload, dict):
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            errors=["Stored answer package data is invalid; answer blocked."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    stored_citations = package_payload.get("citations", [])
    if not isinstance(stored_citations, list):
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            errors=["Stored answer citation data is invalid; answer blocked."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    if not stored_citations:
        return FinalValidationResponse(
            is_valid=False,
            stale=False,
            verified_citations_count=0,
            errors=["Citation missing: cannot verify answer without evidence."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )

    try:
        authoritative_citations = [
            CitationCheckInput.model_validate(citation)
            for citation in stored_citations
        ]
    except (TypeError, ValueError):
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            errors=["Stored answer citation data is invalid; answer blocked."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    if authoritative_citations != payload.citations:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            errors=["Submitted citations do not match the stored answer package."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    citations = authoritative_citations

    stored_links = (
        await db.execute(
            select(AnswerCitationRecord).where(
                AnswerCitationRecord.answer_package_id == payload.answer_id
            )
        )
    ).scalars().all()
    policy_version_ids = {
        link.policy_version_id for link in stored_links if link.policy_version_id
    }
    missing_dv_ids = {
        link.document_version_id
        for link in stored_links
        if link.policy_version_id is None and link.document_version_id
    }

    if policy_version_ids or missing_dv_ids:
        filters = []
        if policy_version_ids:
            filters.append(PolicyVersion.id.in_(policy_version_ids))
        if missing_dv_ids:
            filters.append(PolicyVersion.document_version_id.in_(missing_dv_ids))
        pv_where = filters[0] if len(filters) == 1 else (filters[0] | filters[1])
        policy_versions = (await db.execute(select(PolicyVersion).where(pv_where))).scalars().all()
        policy_version_ids.update(pv.id for pv in policy_versions)
        for policy_version in policy_versions:
            status = PolicyLifecycleStatus(policy_version.status)
            if status in {
                PolicyLifecycleStatus.WITHDRAWN,
                PolicyLifecycleStatus.QUARANTINED,
            } or (
                status == PolicyLifecycleStatus.SUPERSEDED
                and not payload.allow_historical
            ):
                return FinalValidationResponse(
                    is_valid=False,
                    stale=True,
                    verified_citations_count=0,
                    errors=[
                        f"Authoritative policy version {policy_version.id} is {status.value}."
                    ],
                    active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                )
            if status in {
                PolicyLifecycleStatus.DRAFT,
                PolicyLifecycleStatus.OWNER_REVIEWED,
                PolicyLifecycleStatus.APPROVED,
                PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
            } or (
                status == PolicyLifecycleStatus.SCHEDULED
                and not payload.allow_future_preview
            ):
                return FinalValidationResponse(
                    is_valid=False,
                    verified_citations_count=0,
                    errors=[
                        f"Authoritative policy version {policy_version.id} is not effective "
                        f"({status.value})."
                    ],
                    active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                )

        if policy_version_ids:
            invalid_fields = (
                await db.execute(
                    select(CriticalField).where(
                        CriticalField.policy_version_id.in_(policy_version_ids),
                        (
                            CriticalField.is_tombstoned.is_(True)
                            | CriticalField.status.in_(
                                {
                                    PolicyLifecycleStatus.WITHDRAWN.value,
                                    PolicyLifecycleStatus.QUARANTINED.value,
                                }
                            )
                        ),
                    )
                )
            ).scalars().all()
            if invalid_fields:
                return FinalValidationResponse(
                    is_valid=False,
                    stale=True,
                    verified_citations_count=0,
                    errors=[
                        "One or more authoritative critical fields are withdrawn or quarantined."
                    ],
                    active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                )

    passage_ids = [citation.passage_id for citation in citations]
    try:
        authoritative_passages = await knowledge_service.get_passages_batch(
            db,
            current_user,
            passage_ids,
            allow_historical=payload.allow_historical,
        )
    except PolicyWithdrawn as exc:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            verified_citations_count=0,
            errors=[str(exc)],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    except AccessDenied:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            verified_citations_count=0,
            errors=["Citation is no longer available to the current user."],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )

    errors = [
        f"Authoritative source not found: {citation.passage_id}"
        for citation in citations
        if citation.passage_id not in authoritative_passages
    ]
    if errors:
        return FinalValidationResponse(
            is_valid=False,
            verified_citations_count=0,
            errors=errors,
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )

    try:
        outcome = validation_service.verify_citations_and_state(
            current_user,
            citations,
            authoritative_passages,
            allow_historical=payload.allow_historical,
            allow_future_preview=payload.allow_future_preview,
        )
    except PolicyWithdrawn as exc:
        return FinalValidationResponse(
            is_valid=False,
            stale=True,
            verified_citations_count=0,
            errors=[str(exc)],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
    except CitationValidationFailed as exc:
        return FinalValidationResponse(
            is_valid=False,
            verified_citations_count=0,
            errors=[str(exc)],
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )

    return FinalValidationResponse(
        is_valid=outcome.is_valid,
        stale=outcome.is_stale,
        verified_citations_count=len(citations),
        errors=list(outcome.failure_reasons),
        active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
    )
