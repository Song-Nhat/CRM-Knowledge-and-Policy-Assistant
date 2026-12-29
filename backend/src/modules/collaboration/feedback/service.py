"""Governed feedback queue service (KNW 06 no-auto-train guard + KNW 07 reasons)."""

import re
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.collaboration.feedback.models import FeedbackCandidate
from src.modules.collaboration.feedback.schemas import (
    CurationExportResponse,
    FeedbackCandidateResponse,
    FeedbackCreateRequest,
    UnansweredTopicCount,
)
from src.shared.auth import AuthenticatedUser
from src.shared.enums import FeedbackReason, PolicyLifecycleStatus, UserRole
from src.shared.pii_guard import scan_query_for_pii
from src.shared.text_utils import normalize_text_nfc

_ANONYMOUS_TOPIC_MIN_COUNT = 5
_PRIVILEGED_REPORTER_VIEW_ROLES = frozenset(
    {UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER}
)
_REDACTED_IDENTIFIER = "[REDACTED]"


class FeedbackService:
    """Queues feedback candidates for steward triage without mutating active knowledge."""

    async def submit_feedback(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        payload: FeedbackCreateRequest,
    ) -> FeedbackCandidateResponse:
        """Persist staff feedback strictly as a review candidate (auto_applied=False)."""
        safe_topic = (
            scan_query_for_pii(normalize_text_nfc(payload.unanswered_topic)).redacted_preview
            if payload.unanswered_topic is not None
            else None
        )
        safe_comment = (
            scan_query_for_pii(normalize_text_nfc(payload.comment)).redacted_preview
            if payload.comment is not None
            else None
        )
        item = FeedbackCandidate(
            id=f"FBK-{uuid.uuid4().hex[:10].upper()}",
            task_id=payload.task_id,
            answer_package_id=payload.answer_package_id,
            reporter_id=user.user_id,
            reason=payload.reason.value,
            unanswered_topic=safe_topic,
            comment=safe_comment,
            candidate_status=PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
            auto_applied=False,
        )
        db.add(item)
        await db.commit()
        await db.refresh(item)
        return self._to_schema(item)

    @staticmethod
    def _can_view_reporter_identity(viewer: AuthenticatedUser | None) -> bool:
        return viewer is not None and bool(viewer.roles & _PRIVILEGED_REPORTER_VIEW_ROLES)

    async def list_candidates(
        self,
        db: AsyncSession,
        reason_filter: FeedbackReason | None = None,
        viewer: AuthenticatedUser | None = None,
    ) -> list[FeedbackCandidateResponse]:
        """List governed feedback candidates; redact reporter/task IDs for non-privileged roles."""
        stmt = select(FeedbackCandidate)
        if reason_filter is not None:
            stmt = stmt.where(FeedbackCandidate.reason == reason_filter.value)
        stmt = stmt.order_by(FeedbackCandidate.created_at.desc())
        rows = (await db.execute(stmt)).scalars().all()
        redact_identity = not self._can_view_reporter_identity(viewer)
        return [self._to_schema(r, redact_identity=redact_identity) for r in rows]

    async def unanswered_topic_counts(
        self, db: AsyncSession
    ) -> list[UnansweredTopicCount]:
        """Return topic-only aggregates with reporter/task IDs excluded and k>=5 distinct users."""
        rows = (
            await db.execute(
                select(FeedbackCandidate.unanswered_topic, FeedbackCandidate.reporter_id)
                .where(FeedbackCandidate.unanswered_topic.is_not(None))
                .distinct()
            )
        ).all()
        topic_reporters: dict[str, set[str]] = {}
        for topic, reporter_id in rows:
            if not topic or not topic.strip():
                continue
            safe_topic = scan_query_for_pii(normalize_text_nfc(topic)).redacted_preview
            normalized_topic = re.sub(r"\s+", " ", safe_topic.strip()).casefold()
            if not normalized_topic:
                continue
            normalized_reporter = normalize_text_nfc(str(reporter_id or "")).strip().casefold()
            if not normalized_reporter:
                continue
            topic_reporters.setdefault(normalized_topic, set()).add(normalized_reporter)
        return [
            UnansweredTopicCount(topic=topic, count=len(reporters))
            for topic, reporters in sorted(
                topic_reporters.items(), key=lambda item: (-len(item[1]), item[0])
            )
            if len(reporters) >= _ANONYMOUS_TOPIC_MIN_COUNT
        ]

    async def build_curation_export(
        self,
        db: AsyncSession,
        reason_filter: FeedbackReason | None = None,
        viewer: AuthenticatedUser | None = None,
    ) -> CurationExportResponse:
        """Build a PII-redacted manual Steward curation export (KNW 06: auto_applied=False)."""
        candidates = await self.list_candidates(
            db, reason_filter=reason_filter, viewer=viewer
        )
        sanitized_candidates = [
            item.model_copy(
                update={
                    "unanswered_topic": (
                        scan_query_for_pii(
                            normalize_text_nfc(item.unanswered_topic)
                        ).redacted_preview
                        if item.unanswered_topic is not None
                        else None
                    ),
                    "comment": scan_query_for_pii(
                        normalize_text_nfc(item.comment)
                    ).redacted_preview,
                    "auto_applied": False,
                }
            )
            for item in candidates
        ]
        topics = await self.unanswered_topic_counts(db)
        return CurationExportResponse(
            exported_at_vn=datetime.now(ZoneInfo(settings.APP_TIMEZONE)),
            auto_applied=False,
            total_candidates=len(sanitized_candidates),
            k_anonymity_threshold=_ANONYMOUS_TOPIC_MIN_COUNT,
            candidates=sanitized_candidates,
            unanswered_topics=topics,
        )

    def _to_schema(
        self, row: FeedbackCandidate, *, redact_identity: bool = False
    ) -> FeedbackCandidateResponse:
        return FeedbackCandidateResponse(
            id=row.id,
            task_id=_REDACTED_IDENTIFIER if redact_identity else row.task_id,
            answer_package_id=(
                _REDACTED_IDENTIFIER
                if redact_identity and row.answer_package_id is not None
                else row.answer_package_id
            ),
            reporter_id=_REDACTED_IDENTIFIER if redact_identity else row.reporter_id,
            reason=FeedbackReason(row.reason),
            unanswered_topic=row.unanswered_topic,
            comment=row.comment,
            candidate_status=row.candidate_status,
            auto_applied=row.auto_applied,
            created_at=row.created_at,
        )
