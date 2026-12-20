"""Change Impact report creation and query helpers (KNW 04)."""

import logging
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.knowledge.models import ChangeImpactReport
from src.shared.constants import ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
from src.shared.contracts import AnswerStalePort, get_default_answer_stale_port

logger = logging.getLogger(__name__)

__all__ = ["ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS", "ChangeImpactService"]


class ChangeImpactService:
    """Persist change events and synchronously mark cited answer packages stale via port."""

    def __init__(self, answer_stale_port: AnswerStalePort | None = None) -> None:
        self._answer_stale_port = answer_stale_port

    async def record_impact(
        self,
        db: AsyncSession,
        *,
        event_type: str,
        source_type: str,
        source_id: str | None,
        document_version_id: str | None,
        policy_version_id: str | None,
        actor_id: str | None,
        reason: str,
    ) -> ChangeImpactReport:
        stale_answers_marked = 0
        if document_version_id or policy_version_id:
            stale_port = self._answer_stale_port or get_default_answer_stale_port()
            if stale_port is not None:
                stale_answers_marked = await stale_port.mark_answers_stale(
                    db,
                    document_version_id=document_version_id,
                    policy_version_id=policy_version_id,
                )
            else:
                logger.warning(
                    "answer_stale_port_unregistered document_version_id=%s policy_version_id=%s",
                    document_version_id,
                    policy_version_id,
                )

        report = ChangeImpactReport(
            id=f"IMP-{uuid4().hex[:16].upper()}",
            event_type=event_type,
            source_type=source_type,
            source_id=source_id,
            document_version_id=document_version_id,
            policy_version_id=policy_version_id,
            actor_id=actor_id,
            reason=reason,
            stale_answers_marked=stale_answers_marked,
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
        db.add(report)
        return report
