"""Knowledge repository services enforcing corpus bounds and audience isolation."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.knowledge.ingestion.models import ImportBatch
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.knowledge.schemas import (
    DocumentLineageResponse,
    PassageSummary,
    SnapshotAgeResponse,
)
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.enums import AuthorityTier, PolicyFamily, PolicyLifecycleStatus, UserRole
from src.shared.exceptions import AccessDenied, PolicyNotFound, PolicyWithdrawn

_PRIVILEGED_KNOWLEDGE_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)

_UNPUBLISHED_LINEAGE_STATUSES: frozenset[str] = frozenset(
    {
        PolicyLifecycleStatus.DRAFT.value,
        PolicyLifecycleStatus.OWNER_REVIEWED.value,
        PolicyLifecycleStatus.APPROVED.value,
        PolicyLifecycleStatus.SCHEDULED.value,
        PolicyLifecycleStatus.WITHDRAWN.value,
        PolicyLifecycleStatus.QUARANTINED.value,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
    }
)

_READER_BLOCKED_PASSAGE_STATUSES: frozenset[str] = frozenset(
    {
        PolicyLifecycleStatus.DRAFT.value,
        PolicyLifecycleStatus.OWNER_REVIEWED.value,
        PolicyLifecycleStatus.APPROVED.value,
        PolicyLifecycleStatus.SCHEDULED.value,
        PolicyLifecycleStatus.QUARANTINED.value,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE.value,
    }
)

_NON_EFFECTIVE_VERSION_STATUSES: frozenset[str] = frozenset(
    status.value
    for status in PolicyLifecycleStatus
    if status != PolicyLifecycleStatus.EFFECTIVE
)


def _today_vn() -> date:
    return datetime.now(ZoneInfo(settings.APP_TIMEZONE)).date()


def _to_vn_date(dt: datetime) -> date:
    tz = ZoneInfo(settings.APP_TIMEZONE)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).astimezone(tz).date()
    return dt.astimezone(tz).date()


class KnowledgeService:
    """Provides audience-filtered access to approved documents, versions, and passages."""

    def _validate_and_build_passage_summary(
        self,
        user: AuthenticatedUser,
        passage: Passage,
        version: DocumentVersion,
        *,
        allow_historical: bool = False,
    ) -> PassageSummary:
        """Verify audience permission and lifecycle state for a passage and build summary."""
        audiences = [a.strip() for a in passage.audience.split(",") if a.strip()]
        if not check_policy_audience(user, audiences):
            raise AccessDenied("User lacks audience access to this passage.")
        version_status = getattr(version, "status", None)
        if (
            passage.is_tombstoned
            or passage.status == PolicyLifecycleStatus.WITHDRAWN.value
            or version_status == PolicyLifecycleStatus.WITHDRAWN.value
        ):
            raise PolicyWithdrawn(f"Passage {passage.id} is withdrawn and cannot be viewed.")

        is_reader_only = not bool(user.roles & _PRIVILEGED_KNOWLEDGE_ROLES)
        effective_status = (
            PolicyLifecycleStatus(version_status)
            if isinstance(version_status, str)
            and version_status in _NON_EFFECTIVE_VERSION_STATUSES
            else PolicyLifecycleStatus(passage.status)
        )
        if is_reader_only and (
            passage.status in _READER_BLOCKED_PASSAGE_STATUSES
            or version_status in _READER_BLOCKED_PASSAGE_STATUSES
        ):
            blocked_state = (
                version_status
                if version_status in _READER_BLOCKED_PASSAGE_STATUSES
                else passage.status
            )
            raise AccessDenied(
                f"Reader cannot access passage in '{blocked_state}' lifecycle state."
            )
        if is_reader_only and _to_vn_date(version.effective_from) > _today_vn():
            raise AccessDenied(
                "Reader cannot access passage before its effective_from date (Asia/Ho_Chi_Minh)."
            )
        if is_reader_only and not passage.has_essential_attachments:
            raise AccessDenied("Passage is missing essential attachments required by DAT 08.")
        if is_reader_only and len(passage.content or "") > settings.PASSAGE_MAX_CHARS:
            raise AccessDenied("Passage exceeds maximum 6,000-character excerpt bound.")
        if not allow_historical and (
            passage.status == PolicyLifecycleStatus.SUPERSEDED.value
            or version_status == PolicyLifecycleStatus.SUPERSEDED.value
        ):
            raise AccessDenied("Superseded passage requires explicit historical mode.")
        return PassageSummary(
            passage_id=passage.id,
            document_id=passage.document_id,
            document_version_id=passage.document_version_id,
            title=passage.title,
            content=passage.content,
            source_ref=passage.source_ref,
            page_number=passage.page_number,
            clause_ref=passage.clause_ref,
            language=passage.language,
            scope=passage.scope,
            audience=audiences,
            status=effective_status,
            has_essential_attachments=passage.has_essential_attachments,
            effective_from=version.effective_from,
            effective_to=version.effective_to,
            supersedes=version.supersedes_version_id,
            is_tombstoned=passage.is_tombstoned,
        )

    async def get_passage(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        passage_id: str,
        *,
        allow_historical: bool = False,
    ) -> PassageSummary:
        """Fetch a passage by ID after verifying audience permission and lifecycle state."""
        stmt = (
            select(Passage, DocumentVersion)
            .join(DocumentVersion, Passage.document_version_id == DocumentVersion.id)
            .where(Passage.id == passage_id)
        )
        row = (await db.execute(stmt)).first()
        if row is None:
            raise PolicyNotFound(f"Passage {passage_id} was not found.")
        passage, version = row
        return self._validate_and_build_passage_summary(
            user, passage, version, allow_historical=allow_historical
        )

    async def get_passages_batch(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        passage_ids: list[str],
        *,
        allow_historical: bool = False,
    ) -> dict[str, PassageSummary]:
        """Batch-fetch passages by IDs after verifying audience permission and lifecycle state."""
        unique_ids = list(dict.fromkeys(passage_ids))
        if not unique_ids:
            return {}
        stmt = (
            select(Passage, DocumentVersion)
            .join(DocumentVersion, Passage.document_version_id == DocumentVersion.id)
            .where(Passage.id.in_(unique_ids))
        )
        rows = (await db.execute(stmt)).all()
        return {
            passage.id: self._validate_and_build_passage_summary(
                user, passage, version, allow_historical=allow_historical
            )
            for passage, version in rows
        }

    async def get_document_lineage(
        self, db: AsyncSession, user: AuthenticatedUser, document_id: str
    ) -> DocumentLineageResponse:
        """Return version chain including supersedes links, guarded by audience & lifecycle RBAC."""
        doc = await db.get(Document, document_id)
        if doc is None:
            raise PolicyNotFound(f"Document {document_id} was not found.")

        is_reader_only = not bool(user.roles & _PRIVILEGED_KNOWLEDGE_ROLES)
        today_vn = _today_vn()

        versions = (
            (
                await db.execute(
                    select(DocumentVersion)
                    .where(DocumentVersion.document_id == document_id)
                    .order_by(DocumentVersion.effective_from.desc())
                )
            )
            .scalars()
            .all()
        )

        if is_reader_only:
            versions = [
                v
                for v in versions
                if getattr(v, "status", None) not in _UNPUBLISHED_LINEAGE_STATUSES
                and getattr(v, "effective_from", None) is not None
                and _to_vn_date(v.effective_from) <= today_vn
            ]
            if not versions:
                raise AccessDenied("User lacks access to any published version of this document.")

            visible_version_ids = {v.id for v in versions}
            doc_passages = (
                (
                    await db.execute(
                        select(Passage).where(
                            Passage.document_id == document_id,
                            Passage.is_tombstoned.is_(False),
                            Passage.status.notin_(_UNPUBLISHED_LINEAGE_STATUSES),
                        )
                    )
                )
                .scalars()
                .all()
            )
            has_permitted_passage = any(
                getattr(p, "document_version_id", None) in visible_version_ids
                and check_policy_audience(
                    user, [a.strip() for a in p.audience.split(",") if a.strip()]
                )
                for p in doc_passages
            )
            if not has_permitted_passage:
                raise AccessDenied("User lacks audience access to this document lineage.")

        return DocumentLineageResponse(
            document_id=doc.id,
            title=doc.title,
            policy_family=PolicyFamily(doc.policy_family),
            authority_tier=AuthorityTier(doc.authority_tier),
            owner=doc.owner,
            versions=[
                {
                    "document_version_id": v.id,
                    "status": v.status,
                    "recorded_at": v.recorded_at.isoformat(),
                    "effective_from": v.effective_from.isoformat(),
                    "effective_to": v.effective_to.isoformat() if v.effective_to else None,
                    "supersedes": v.supersedes_version_id,
                }
                for v in versions
            ],
        )

    def compute_snapshot_age(self, last_import_at: datetime | None) -> SnapshotAgeResponse:
        """Compute snapshot staleness against IMPORT_SNAPSHOT_STALENESS_HOURS in VN time."""
        if last_import_at is None:
            return SnapshotAgeResponse(
                last_successful_import_at=None,
                snapshot_age_hours=None,
                staleness_threshold_hours=settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
                is_stale=True,
            )
        tz = ZoneInfo(settings.APP_TIMEZONE)
        now_vn = datetime.now(tz)
        last_vn = (
            last_import_at.astimezone(tz)
            if last_import_at.tzinfo is not None
            else last_import_at.replace(tzinfo=UTC).astimezone(tz)
        )
        age_hours = round((now_vn - last_vn).total_seconds() / 3600.0, 2)
        return SnapshotAgeResponse(
            last_successful_import_at=last_vn,
            snapshot_age_hours=max(age_hours, 0.0),
            snapshot_age_seconds=max(0, int((now_vn - last_vn).total_seconds())),
            staleness_threshold_hours=settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
            is_stale=age_hours > settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
        )

    async def get_latest_snapshot_age(self, db: AsyncSession) -> SnapshotAgeResponse:
        """Query latest completed import timestamp and return VN snapshot freshness."""
        if not hasattr(db, "execute"):
            return self.compute_snapshot_age(None)
        latest_timestamp = (
            await db.execute(
                select(func.max(ImportBatch.batch_timestamp)).where(
                    ImportBatch.status != "rejected"
                )
            )
        ).scalar_one_or_none()
        if latest_timestamp is None:
            return SnapshotAgeResponse(
                last_successful_import_at=None,
                snapshot_age_hours=None,
                snapshot_age_seconds=None,
                staleness_threshold_hours=settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
                is_stale=True,
            )
        tz = ZoneInfo(settings.APP_TIMEZONE)
        last_vn = (
            latest_timestamp.astimezone(tz)
            if latest_timestamp.tzinfo is not None
            else latest_timestamp.replace(tzinfo=UTC).astimezone(tz)
        )
        age_seconds = max(
            0,
            int((datetime.now(tz) - last_vn).total_seconds()),
        )
        age_hours = round(age_seconds / 3600.0, 2)
        return SnapshotAgeResponse(
            last_successful_import_at=last_vn,
            snapshot_age_hours=age_hours,
            snapshot_age_seconds=age_seconds,
            staleness_threshold_hours=settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
            is_stale=age_hours > settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
        )
