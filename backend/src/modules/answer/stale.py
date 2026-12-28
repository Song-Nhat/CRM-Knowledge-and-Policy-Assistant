"""Answer BC implementation of AnswerStalePort (KNW 04 / INV-06)."""

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.shared.contracts import register_default_answer_stale_port
from src.shared.enums import AnswerStatus


class AnswerStaleService:
    """Atomically mark stored answer packages stale inside the caller's DB transaction."""

    async def mark_answers_stale(
        self,
        db: AsyncSession,
        *,
        document_version_id: str | None = None,
        policy_version_id: str | None = None,
    ) -> int:
        if not document_version_id and not policy_version_id:
            return 0

        citation_filters = []
        if document_version_id:
            citation_filters.append(
                AnswerCitationRecord.document_version_id == document_version_id
            )
        if policy_version_id:
            citation_filters.append(
                AnswerCitationRecord.policy_version_id == policy_version_id
            )

        answer_ids = list(
            (
                await db.execute(
                    select(AnswerCitationRecord.answer_package_id)
                    .where(or_(*citation_filters))
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        if not answer_ids:
            return 0

        await db.execute(
            update(AnswerPackageRecord)
            .where(AnswerPackageRecord.id.in_(answer_ids))
            .values(is_stale=True, status=AnswerStatus.STALE.value)
        )
        return len(answer_ids)


register_default_answer_stale_port(AnswerStaleService())
