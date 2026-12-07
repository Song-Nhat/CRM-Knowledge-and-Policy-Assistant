"""Retrieval HTTP router (/api/v1/retrieval/*)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway.embeddings import embed_query_safe
from src.db import get_db
from src.modules.knowledge.retrieval.schemas import RetrievalSearchRequest, RetrievalSearchResponse
from src.modules.knowledge.retrieval.service import RetrievalService
from src.shared.auth import AuthenticatedUser, get_current_user
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import UserRole

router = APIRouter()
service = RetrievalService()

_FUTURE_PREVIEW_ALLOWED_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)


@router.post("/search", response_model=RetrievalSearchResponse)
async def search_curated_knowledge(
    payload: RetrievalSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> RetrievalSearchResponse:
    """Run pre-filtered Vietnamese hybrid retrieval bounded to <= 8 passages."""
    if payload.allow_future_preview and not (current_user.roles & _FUTURE_PREVIEW_ALLOWED_ROLES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "FUTURE_PREVIEW_FORBIDDEN: Chỉ policy_owner, steward hoặc "
                "administrator mới được xem trước phiên bản SCHEDULED."
            ),
        )

    spec = HybridQuerySpec(
        query=payload.query,
        governing_date=payload.governing_date,
        scope_filter=payload.scope_filter,
        allow_historical=payload.allow_historical,
        allow_future_preview=payload.allow_future_preview,
        top_k=payload.top_k,
    )
    status_filter = set(payload.statuses) if payload.statuses else None
    normalized, expanded = service.normalize_query_vi(payload.query)
    query_embedding = await embed_query_safe(normalized)
    passages = await service.search_hybrid(
        current_user,
        spec,
        db=db,
        query_embedding=query_embedding,
        status_filter=status_filter,
    )
    negations = service.detect_preserved_negations(payload.query)
    return RetrievalSearchResponse(
        normalized_query=normalized,
        expanded_terms=expanded,
        preserved_negations=negations,
        passages=passages,
        total_candidates_filtered=len(passages),
    )
