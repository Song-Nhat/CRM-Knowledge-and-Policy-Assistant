"""Admin lifecycle approval, instant withdrawal, and Base Scope ops service."""

import asyncio
import csv
import inspect
import io
import json
import logging
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from datetime import time as dt_time
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import redis
from celery import Celery
from celery.exceptions import CeleryError
from kombu.exceptions import KombuError
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway.local_onnx import evict_loaded_embedder_passages
from src.config import settings
from src.modules.audit.models import AuditLog
from src.modules.knowledge.change_impact import ChangeImpactService
from src.modules.knowledge.change_impact_schemas import ChangeImpactReportResponse
from src.modules.knowledge.models import (
    ChangeImpactReport,
    Document,
    DocumentVersion,
    Passage,
    PassageEmbedding,
)
from src.modules.knowledge.retrieval.cache import get_shared_retrieval_cache
from src.modules.policy.admin.models import ALLOWED_LIFECYCLE_TRANSITIONS, KNW03_LIFECYCLE_STATUSES
from src.modules.policy.admin.schemas import (
    AdminOpsSummaryResponse,
    AdminPolicyVersionItem,
    InstantWithdrawalResponse,
    LifecycleTransitionResponse,
    UptimeProbeResponse,
    VectorReindexResponse,
)
from src.modules.policy.models import CriticalField, Policy, PolicyLifecycleEvent, PolicyVersion
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import CachePurgePort
from src.shared.embedding_config import resolve_embedding_config
from src.shared.enums import AuthorityTier, PolicyFamily, PolicyLifecycleStatus, UserRole
from src.shared.exceptions import (
    AccessDenied,
    AuthorityUnavailable,
    PolicyNotFound,
    SourceConflict,
)
from src.shared.text_utils import normalize_text_nfc

_ORIGINAL_REDIS_FROM_URL = redis.from_url
_NON_INDEXABLE_PASSAGE_STATUSES: tuple[str, ...] = (
    PolicyLifecycleStatus.WITHDRAWN.value,
    PolicyLifecycleStatus.QUARANTINED.value,
)
_REDIS_RETENTION_TTL_SECONDS = 40 * 86400
_KNW03_STATUS_ORDER: dict[PolicyLifecycleStatus, int] = {
    PolicyLifecycleStatus.DRAFT: 0,
    PolicyLifecycleStatus.OWNER_REVIEWED: 1,
    PolicyLifecycleStatus.APPROVED: 2,
    PolicyLifecycleStatus.SCHEDULED: 3,
    PolicyLifecycleStatus.EFFECTIVE: 4,
    PolicyLifecycleStatus.SUPERSEDED: 5,
    PolicyLifecycleStatus.WITHDRAWN: 6,
}


def _set_redis_with_ttl(client: Any, key: str, value: str, ttl_seconds: int) -> None:
    """Write a Redis key with TTL while staying compatible with minimal test fakes."""
    try:
        client.set(key, value, ex=ttl_seconds)
    except TypeError:
        client.set(key, value)
        expire_fn = getattr(client, "expire", None)
        if callable(expire_fn):
            expire_fn(key, ttl_seconds)

_TRANSITION_ROLES_BY_TARGET: dict[PolicyLifecycleStatus, frozenset[UserRole]] = {
    PolicyLifecycleStatus.DRAFT: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.OWNER_REVIEWED: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.APPROVED: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.SCHEDULED: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.EFFECTIVE: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.SUPERSEDED: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
    PolicyLifecycleStatus.WITHDRAWN: frozenset(
        {UserRole.POLICY_OWNER, UserRole.ADMINISTRATOR}
    ),
}


class AdminService:
    """Enforces 7-state policy governance and instant withdrawal semantics (KNW 03, KNW 04)."""

    def __init__(self) -> None:
        self._emergency_disabled: bool = False
        self._emergency_disable_reason: str | None = None
        self._emergency_disable_actor_id: str | None = None
        self._emergency_disable_updated_at_vn: str | None = None
        self._change_impact = ChangeImpactService()
        self._redis_lock = threading.Lock()
        self._redis_client: Any = None
        self._redis_url: str | None = None

    def _get_emergency_redis_client(self) -> tuple[Any, bool]:
        """Return (client, should_close); reuse pooled client unless redis.from_url is patched."""
        if redis.from_url is not _ORIGINAL_REDIS_FROM_URL:
            return (
                redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1),
                True,
            )
        target_url = settings.REDIS_URL
        with self._redis_lock:
            if self._redis_client is None or self._redis_url != target_url:
                if self._redis_client is not None:
                    try:
                        self._redis_client.close()
                    except Exception:
                        pass
                self._redis_client = redis.from_url(
                    target_url, socket_connect_timeout=1, socket_timeout=1
                )
                self._redis_url = target_url
            return self._redis_client, False

    def _reset_emergency_redis_client(self) -> None:
        with self._redis_lock:
            self._redis_client = None
            self._redis_url = None

    @staticmethod
    def _parse_hhmm(raw: str) -> dt_time:
        hour_str, minute_str = raw.strip().split(":", maxsplit=1)
        return dt_time(int(hour_str), int(minute_str))

    @classmethod
    def is_within_support_hours(cls, now_vn: datetime | None = None) -> bool:
        """Return True if timestamp falls within 08:00-17:00 Asia/Ho_Chi_Minh (OPS 06)."""
        tz = ZoneInfo(settings.APP_TIMEZONE)
        current = now_vn.astimezone(tz) if now_vn is not None else datetime.now(tz)
        start = cls._parse_hhmm(settings.SUPPORT_HOURS_START)
        end = cls._parse_hhmm(settings.SUPPORT_HOURS_END)
        return start <= current.time().replace(tzinfo=None) <= end

    @staticmethod
    async def _lock_policy_version(
        db: AsyncSession,
        policy_version_id: str,
    ) -> PolicyVersion | None:
        if isinstance(db, AsyncSession):
            result = await db.execute(
                select(PolicyVersion)
                .where(PolicyVersion.id == policy_version_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            return result.scalar_one_or_none()
        return await db.get(PolicyVersion, policy_version_id)

    async def transition_policy_status(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        policy_version_id: str,
        target_status: PolicyLifecycleStatus,
        reason: str,
        cache_purger: CachePurgePort | None = None,
    ) -> LifecycleTransitionResponse:
        """Advance a policy version strictly along allowed KNW 03 transitions."""
        version = await self._lock_policy_version(db, policy_version_id)
        if version is None:
            raise PolicyNotFound(f"Policy version {policy_version_id} was not found.")

        current_status = PolicyLifecycleStatus(version.status)
        if (
            current_status == PolicyLifecycleStatus.QUARANTINED
            or target_status == PolicyLifecycleStatus.QUARANTINED
        ):
            raise SourceConflict(
                "QUARANTINED is a DAT 02 ingestion state and cannot be entered or exited "
                "through the KNW 03 lifecycle transition API."
            )
        if current_status not in KNW03_LIFECYCLE_STATUSES or target_status not in (
            KNW03_LIFECYCLE_STATUSES
        ):
            raise SourceConflict(
                "Only the seven KNW 03 lifecycle states may use the lifecycle transition API."
            )
        if target_status not in ALLOWED_LIFECYCLE_TRANSITIONS.get(current_status, frozenset()):
            raise SourceConflict(
                f"Illegal transition from {current_status.value} to {target_status.value}."
            )

        permitted_roles = _TRANSITION_ROLES_BY_TARGET[target_status]
        if not (user.roles & permitted_roles):
            permitted = ", ".join(sorted(role.value for role in permitted_roles))
            raise AccessDenied(
                f"Transition to {target_status.value} requires one of these roles: {permitted}."
            )

        if target_status in {
            PolicyLifecycleStatus.APPROVED,
            PolicyLifecycleStatus.SCHEDULED,
            PolicyLifecycleStatus.EFFECTIVE,
        }:
            actor_identities = {
                normalize_text_nfc(user.user_id).strip().casefold(),
                normalize_text_nfc(user.email).strip().casefold(),
            }
            owner_raw = getattr(version, "owner", None)
            owner_norm = (
                normalize_text_nfc(owner_raw).strip().casefold()
                if isinstance(owner_raw, str)
                else ""
            )
            if owner_norm and owner_norm in actor_identities:
                raise AccessDenied(
                    "KNW 03 SoD violation: policy owner cannot self-approve, "
                    "self-schedule, or self-activate their own PolicyVersion."
                )
            if isinstance(db, AsyncSession) and hasattr(db, "execute"):
                reviewer_result = await db.execute(
                    select(PolicyLifecycleEvent.actor_id)
                    .where(
                        PolicyLifecycleEvent.policy_version_id == policy_version_id,
                        PolicyLifecycleEvent.to_status
                        == PolicyLifecycleStatus.OWNER_REVIEWED.value,
                    )
                    .order_by(PolicyLifecycleEvent.id.desc())
                    .limit(1)
                )
                last_reviewer = reviewer_result.scalar_one_or_none()
                if isinstance(last_reviewer, str):
                    reviewer_norm = normalize_text_nfc(last_reviewer).strip().casefold()
                    if reviewer_norm and reviewer_norm in actor_identities:
                        raise AccessDenied(
                            "KNW 03 SoD violation: actor who performed owner_reviewed "
                            "cannot approve, schedule, or activate the same PolicyVersion."
                        )

        if target_status == PolicyLifecycleStatus.EFFECTIVE:
            tz = ZoneInfo(settings.APP_TIMEZONE)
            now_vn = datetime.now(tz)
            eff_from = (
                version.effective_from.astimezone(tz)
                if version.effective_from.tzinfo is not None
                else version.effective_from.replace(tzinfo=tz)
            )
            if eff_from > now_vn:
                raise SourceConflict(
                    "Scheduled policy cannot become effective prior to VN effective_from timestamp."
                )

        version.status = target_status.value
        withdrawn_passage_ids = await self._sync_authoritative_status(
            db,
            policy_version_id=policy_version_id,
            document_version_id=version.document_version_id,
            target_status=target_status,
            actor_id=user.user_id,
            reason=reason,
        )
        impact_report = None
        if target_status in {
            PolicyLifecycleStatus.EFFECTIVE,
            PolicyLifecycleStatus.SUPERSEDED,
            PolicyLifecycleStatus.WITHDRAWN,
        }:
            impact_report = await self._change_impact.record_impact(
                db,
                event_type=f"lifecycle_{target_status.value}",
                source_type="policy_lifecycle",
                source_id=policy_version_id,
                document_version_id=version.document_version_id,
                policy_version_id=policy_version_id,
                actor_id=user.user_id,
                reason=reason,
            )

        if target_status == PolicyLifecycleStatus.EFFECTIVE:
            await self._supersede_previous_policy_version(
                db,
                version=version,
                actor_id=user.user_id,
                reason=reason,
            )

        db.add(
            PolicyLifecycleEvent(
                policy_version_id=policy_version_id,
                from_status=current_status.value,
                to_status=target_status.value,
                actor_id=user.user_id,
                actor_role=",".join(sorted(r.value for r in user.roles)),
                reason=reason,
            )
        )
        await db.commit()
        if target_status == PolicyLifecycleStatus.WITHDRAWN:
            await self._trigger_cache_purge(
                policy_version_id,
                version.document_version_id,
                cache_purger,
                withdrawn_passage_ids=withdrawn_passage_ids,
            )
        elif target_status in {
            PolicyLifecycleStatus.EFFECTIVE,
            PolicyLifecycleStatus.SUPERSEDED,
            PolicyLifecycleStatus.SCHEDULED,
        }:
            await asyncio.to_thread(get_shared_retrieval_cache().invalidate_all)
        return LifecycleTransitionResponse(
            policy_version_id=policy_version_id,
            previous_status=current_status,
            current_status=target_status,
            actor_id=user.user_id,
            change_impact_report_id=impact_report.id if impact_report else None,
        )

    async def withdraw_policy_immediately(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        policy_version_id: str,
        reason: str,
        cache_purger: CachePurgePort | None = None,
    ) -> InstantWithdrawalResponse:
        """Update authoritative DB to withdrawn first, invalidate answers, and trigger purge."""
        e2e_start = time.perf_counter()
        version = await self._lock_policy_version(db, policy_version_id)
        if version is None:
            raise PolicyNotFound(f"Policy version {policy_version_id} was not found.")

        prev_status = version.status
        version.status = PolicyLifecycleStatus.WITHDRAWN.value
        withdrawn_passage_ids = await self._sync_authoritative_status(
            db,
            policy_version_id=policy_version_id,
            document_version_id=version.document_version_id,
            target_status=PolicyLifecycleStatus.WITHDRAWN,
            actor_id=user.user_id,
            reason=reason,
        )
        impact_report = await self._change_impact.record_impact(
            db,
            event_type="immediate_withdrawal",
            source_type="policy_lifecycle",
            source_id=policy_version_id,
            document_version_id=version.document_version_id,
            policy_version_id=policy_version_id,
            actor_id=user.user_id,
            reason=reason,
        )

        db.add(
            PolicyLifecycleEvent(
                policy_version_id=policy_version_id,
                from_status=prev_status,
                to_status=PolicyLifecycleStatus.WITHDRAWN.value,
                actor_id=user.user_id,
                actor_role=",".join(sorted(r.value for r in user.roles)),
                reason=reason,
            )
        )
        await db.commit()
        purge_telemetry = await self._trigger_cache_purge(
            policy_version_id,
            version.document_version_id,
            cache_purger,
            withdrawn_passage_ids=withdrawn_passage_ids,
        )
        e2e_duration = round(time.perf_counter() - e2e_start, 6)
        raw_worker_dur = purge_telemetry.get("worker_duration_seconds")
        worker_dur = float(raw_worker_dur) if isinstance(raw_worker_dur, int | float) else None
        raw_completed = purge_telemetry.get("completed_at")
        completed_at = str(raw_completed) if raw_completed is not None else None
        raw_source = purge_telemetry.get("source")
        source = str(raw_source) if raw_source is not None else None
        purge_dur = worker_dur if worker_dur is not None else (
            e2e_duration if completed_at is not None else None
        )

        return InstantWithdrawalResponse(
            policy_version_id=policy_version_id,
            status=PolicyLifecycleStatus.WITHDRAWN,
            stale_answers_marked=impact_report.stale_answers_marked,
            cache_purge_deadline_seconds=settings.CACHE_WITHDRAWAL_MAX_SECONDS,
            change_impact_report_id=impact_report.id,
            cache_purge_duration_seconds=purge_dur,
            cache_purge_completed_at=completed_at,
            worker_duration_seconds=worker_dur,
            end_to_end_duration_seconds=e2e_duration,
            cache_purge_source=source,
        )

    @staticmethod
    async def _execute_optional_query(db: AsyncSession, stmt: Any) -> Any | None:
        """Execute an optional table query safely inside a PG SAVEPOINT when supported."""
        if not hasattr(db, "execute"):
            return None
        begin_nested = getattr(db, "begin_nested", None)
        try:
            if callable(begin_nested) and not inspect.iscoroutinefunction(begin_nested):
                async with begin_nested():
                    return await db.execute(stmt)
            return await db.execute(stmt)
        except (OperationalError, ProgrammingError) as exc:
            message = str(exc).lower()
            if "no such table" in message or "does not exist" in message:
                return None
            raise

    @staticmethod
    async def _collect_document_version_passage_ids(
        db: AsyncSession, document_version_id: str
    ) -> list[str] | None:
        """Collect Passage IDs for a DocumentVersion; return None if table/session unavailable."""
        if not hasattr(db, "execute"):
            return None
        res = await AdminService._execute_optional_query(
            db,
            select(Passage.id).where(Passage.document_version_id == document_version_id),
        )
        if res is None or not hasattr(res, "scalars"):
            return None
        return [str(pid) for pid in res.scalars().all() if pid is not None]

    async def list_policy_versions(
        self,
        db: AsyncSession,
        *,
        status: PolicyLifecycleStatus | None = None,
        policy_family: PolicyFamily | None = None,
        include_withdrawn: bool = True,
        limit: int = 100,
    ) -> list[AdminPolicyVersionItem]:
        """List lifecycle-governed PolicyVersions with KNW 03 transitions and artifact counts."""
        stmt = (
            select(PolicyVersion, Policy, DocumentVersion, Document)
            .outerjoin(Policy, PolicyVersion.policy_id == Policy.id)
            .outerjoin(DocumentVersion, PolicyVersion.document_version_id == DocumentVersion.id)
            .outerjoin(Document, DocumentVersion.document_id == Document.id)
        )
        if status is not None:
            stmt = stmt.where(PolicyVersion.status == status.value)
        if not include_withdrawn:
            stmt = stmt.where(PolicyVersion.status != PolicyLifecycleStatus.WITHDRAWN.value)
        if policy_family is not None:
            stmt = stmt.where(
                func.coalesce(Policy.policy_family, Document.policy_family) == policy_family.value
            )
        stmt = stmt.order_by(
            PolicyVersion.policy_id.asc(),
            PolicyVersion.effective_from.desc(),
            PolicyVersion.id.asc(),
        ).limit(limit)
        rows = (await db.execute(stmt)).all()
        if not rows:
            return []

        dv_ids = sorted({row[0].document_version_id for row in rows if row[0].document_version_id})
        pv_ids = sorted({row[0].id for row in rows})

        passage_counts: dict[str, int] = {}
        if dv_ids:
            passage_res = await self._execute_optional_query(
                db,
                select(Passage.document_version_id, func.count(Passage.id))
                .where(
                    Passage.document_version_id.in_(dv_ids),
                    Passage.is_tombstoned.is_(False),
                )
                .group_by(Passage.document_version_id),
            )
            if passage_res is not None:
                for dv_id, count in passage_res.all():
                    passage_counts[str(dv_id)] = int(count)

        cf_counts: dict[str, int] = {}
        if pv_ids:
            cf_res = await self._execute_optional_query(
                db,
                select(CriticalField.policy_version_id, func.count(CriticalField.id))
                .where(
                    CriticalField.policy_version_id.in_(pv_ids),
                    CriticalField.is_tombstoned.is_(False),
                )
                .group_by(CriticalField.policy_version_id),
            )
            if cf_res is not None:
                for pv_id, count in cf_res.all():
                    cf_counts[str(pv_id)] = int(count)

        items: list[AdminPolicyVersionItem] = []
        for pv, policy, doc_ver, doc in rows:
            status_enum = PolicyLifecycleStatus(pv.status)
            allowed_next = sorted(
                ALLOWED_LIFECYCLE_TRANSITIONS.get(status_enum, frozenset()),
                key=lambda st: _KNW03_STATUS_ORDER.get(st, 99),
            )
            document_id = (
                doc.id
                if doc is not None
                else (doc_ver.document_id if doc_ver is not None else None)
            )
            title = (
                (doc.title if doc is not None and doc.title else None)
                or (policy.title if policy is not None and policy.title else None)
                or pv.policy_id
            )
            family_val = (
                (policy.policy_family if policy is not None and policy.policy_family else None)
                or (doc.policy_family if doc is not None and doc.policy_family else None)
                or PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value
            )
            tier_val = (
                (doc.authority_tier if doc is not None and doc.authority_tier else None)
                or AuthorityTier.POLICY.value
            )
            audiences = [a.strip() for a in (pv.audience or "").split(",") if a.strip()]
            items.append(
                AdminPolicyVersionItem(
                    policy_version_id=pv.id,
                    policy_id=pv.policy_id,
                    document_id=document_id,
                    document_version_id=pv.document_version_id,
                    title=title,
                    policy_family=family_val,
                    authority_tier=tier_val,
                    status=status_enum,
                    effective_from=pv.effective_from,
                    effective_to=pv.effective_to,
                    owner=pv.owner,
                    approver=pv.approver,
                    scope=pv.scope,
                    audience=audiences,
                    allowed_next_statuses=allowed_next,
                    passage_count=passage_counts.get(pv.document_version_id, 0),
                    critical_field_count=cf_counts.get(pv.id, 0),
                )
            )
        return items

    async def list_change_impacts(
        self,
        db: AsyncSession,
        *,
        policy_version_id: str | None = None,
        limit: int = 50,
    ) -> list[ChangeImpactReportResponse]:
        statement = select(ChangeImpactReport).order_by(ChangeImpactReport.created_at.desc())
        if policy_version_id is not None:
            statement = statement.where(ChangeImpactReport.policy_version_id == policy_version_id)
        rows = (await db.execute(statement.limit(limit))).scalars().all()
        return [
            ChangeImpactReportResponse(
                id=row.id,
                event_type=row.event_type,
                source_type=row.source_type,
                source_id=row.source_id,
                document_version_id=row.document_version_id,
                policy_version_id=row.policy_version_id,
                actor_id=row.actor_id,
                reason=row.reason,
                stale_answers_marked=row.stale_answers_marked,
                active_view_refresh_interval_seconds=row.active_view_refresh_interval_seconds,
                created_at=row.created_at,
            )
            for row in rows
        ]

    async def _sync_authoritative_status(
        self,
        db: AsyncSession,
        *,
        policy_version_id: str,
        document_version_id: str,
        target_status: PolicyLifecycleStatus,
        actor_id: str,
        reason: str,
    ) -> list[str] | None:
        """Synchronize DocumentVersion, Passage, and CriticalField rows on lifecycle transitions."""
        await db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == document_version_id)
            .values(status=target_status.value)
        )
        passage_values: dict[str, object] = {"status": target_status.value}
        field_values: dict[str, object] = {"status": target_status.value}
        if target_status == PolicyLifecycleStatus.WITHDRAWN:
            withdrawn_at = datetime.now(UTC)
            withdrawal_meta = {
                "withdrawn_at": withdrawn_at,
                "withdrawn_by": actor_id,
                "withdrawal_reason": reason,
            }
            passage_values.update(withdrawal_meta)
            field_values.update(withdrawal_meta)
        await db.execute(
            update(Passage)
            .where(Passage.document_version_id == document_version_id)
            .values(**passage_values)
        )
        await db.execute(
            update(CriticalField)
            .where(CriticalField.policy_version_id == policy_version_id)
            .values(**field_values)
        )
        if target_status == PolicyLifecycleStatus.WITHDRAWN:
            await self._purge_search_index_embeddings(db, document_version_id)
            return await self._collect_document_version_passage_ids(db, document_version_id)
        return None

    @staticmethod
    async def _purge_search_index_embeddings(
        db: AsyncSession, document_version_id: str
    ) -> int:
        """Physically delete pgvector PassageEmbedding rows on withdrawal (OPS 05)."""
        passage_ids_subq = select(Passage.id).where(
            Passage.document_version_id == document_version_id
        )
        try:
            res = await db.execute(
                delete(PassageEmbedding).where(PassageEmbedding.passage_id.in_(passage_ids_subq))
            )
            return int(cast(CursorResult[Any], res).rowcount or 0)
        except OperationalError as exc:
            if "no such table: passage_embeddings" in str(exc).lower():
                return 0
            raise

    async def _supersede_previous_policy_version(
        self,
        db: AsyncSession,
        *,
        version: PolicyVersion,
        actor_id: str,
        reason: str,
    ) -> None:
        """Supersede the prior active policy version named by the source version lineage."""
        document_version = await db.get(DocumentVersion, version.document_version_id)
        previous_document_version_id = (
            version.supersedes_version_id
            or (
                document_version.supersedes_version_id
                if document_version is not None
                else None
            )
        )
        if not previous_document_version_id:
            return

        previous_query = select(PolicyVersion).where(
            PolicyVersion.policy_id == version.policy_id,
            or_(
                PolicyVersion.document_version_id == previous_document_version_id,
                PolicyVersion.id == previous_document_version_id,
            ),
            PolicyVersion.status == PolicyLifecycleStatus.EFFECTIVE.value,
        )
        if isinstance(db, AsyncSession):
            previous_query = previous_query.with_for_update()
        previous_versions = (await db.execute(previous_query)).scalars().all()
        for previous in previous_versions:
            previous.status = PolicyLifecycleStatus.SUPERSEDED.value
            await self._sync_authoritative_status(
                db,
                policy_version_id=previous.id,
                document_version_id=previous.document_version_id,
                target_status=PolicyLifecycleStatus.SUPERSEDED,
                actor_id=actor_id,
                reason=reason,
            )
            await self._change_impact.record_impact(
                db,
                event_type="lifecycle_superseded",
                source_type="policy_lifecycle",
                source_id=previous.id,
                document_version_id=previous.document_version_id,
                policy_version_id=previous.id,
                actor_id=actor_id,
                reason=reason,
            )
            db.add(
                PolicyLifecycleEvent(
                    policy_version_id=previous.id,
                    from_status=PolicyLifecycleStatus.EFFECTIVE.value,
                    to_status=PolicyLifecycleStatus.SUPERSEDED.value,
                    actor_id=actor_id,
                    actor_role="system:lifecycle-supersession",
                    reason=reason,
                )
            )

    @staticmethod
    def _direct_redis_purge_fallback(
        policy_version_id: str, document_version_id: str
    ) -> dict[str, object]:
        """Fail-closed synchronous Redis reverse-index purge when Celery broker is down."""
        started = time.perf_counter()
        index_sets = [
            f"policy_cache_keys:{policy_version_id}",
            f"search_index_keys:{policy_version_id}",
            f"doc_cache_keys:{document_version_id}",
            f"search_index_keys:{document_version_id}",
        ]
        client = redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
        try:
            now_vn = datetime.now(ZoneInfo(settings.APP_TIMEZONE)).isoformat()
            _set_redis_with_ttl(
                client,
                f"ckpa:withdrawn:pv:{policy_version_id}",
                now_vn,
                _REDIS_RETENTION_TTL_SECONDS,
            )
            _set_redis_with_ttl(
                client,
                f"ckpa:withdrawn:dv:{document_version_id}",
                now_vn,
                _REDIS_RETENTION_TTL_SECONDS,
            )
            keys_to_delete: set[str | bytes] = set()
            for set_key in index_sets:
                members = client.smembers(set_key)
                if members:
                    keys_to_delete.update(members)
            purged = int(client.delete(*keys_to_delete)) if keys_to_delete else 0
            client.delete(*index_sets)
            cache_epoch = int(client.incr("ckpa:retrieval_cache:epoch"))
            return {
                "purged_keys": purged,
                "cache_epoch": cache_epoch,
                "worker_duration_seconds": round(time.perf_counter() - started, 6),
                "completed_at": now_vn,
                "source": "direct_redis_fallback",
            }
        finally:
            client.close()

    async def _trigger_cache_purge(
        self,
        policy_version_id: str,
        document_version_id: str,
        cache_purger: CachePurgePort | None,
        *,
        withdrawn_passage_ids: Sequence[str] | None = None,
    ) -> dict[str, object]:
        # Always purge the process-local shared retrieval cache immediately (KNW 04).
        await get_shared_retrieval_cache().purge_policy_caches(
            policy_version_id, document_version_id
        )
        onnx_evicted = evict_loaded_embedder_passages(withdrawn_passage_ids)
        if cache_purger is not None:
            started = time.perf_counter()
            purged = await cache_purger.purge_policy_caches(
                policy_version_id, document_version_id
            )
            return {
                "purged_keys": purged,
                "onnx_embeddings_evicted": onnx_evicted,
                "worker_duration_seconds": round(time.perf_counter() - started, 6),
                "completed_at": datetime.now(ZoneInfo(settings.APP_TIMEZONE)).isoformat(),
                "source": "custom_purger",
            }
        try:
            purge_app = Celery(
                "ckpa-withdrawal-purge",
                broker=settings.CELERY_BROKER_URL,
                backend=settings.CELERY_RESULT_BACKEND,
            )
            try:
                purge_app.conf.broker_connection_retry = False
                purge_app.conf.broker_connection_max_retries = 0
                purge_app.conf.broker_transport_options = {
                    "socket_connect_timeout": 0.5,
                    "socket_timeout": 0.5,
                    "max_retries": 0,
                }
                async_result = await asyncio.wait_for(
                    asyncio.to_thread(
                        purge_app.send_task,
                        "src.tasks.index_task.withdraw_and_purge_cache",
                        args=(policy_version_id, document_version_id),
                        retry=False,
                    ),
                    timeout=1.5,
                )
                task_payload = await asyncio.wait_for(
                    asyncio.to_thread(async_result.get, timeout=3.0),
                    timeout=3.5,
                )
                if isinstance(task_payload, dict):
                    raw_elapsed = task_payload.get("elapsed_seconds")
                    return {
                        "purged_keys": task_payload.get("purged_keys", 0),
                        "onnx_embeddings_evicted": onnx_evicted,
                        "worker_duration_seconds": (
                            float(raw_elapsed)
                            if isinstance(raw_elapsed, int | float)
                            else None
                        ),
                        "completed_at": task_payload.get("completed_at_vn"),
                        "source": "celery_worker",
                    }
                return {
                    "source": "celery_queued_no_worker_reply",
                    "onnx_embeddings_evicted": onnx_evicted,
                }
            finally:
                close_fn = getattr(purge_app, "close", None)
                if callable(close_fn):
                    close_fn()
        except (KombuError, CeleryError, TimeoutError, OSError) as exc:
            logging.getLogger(__name__).warning(
                "withdrawal_cache_purge_celery_failed_attempting_direct_redis "
                "policy_version_id=%s error_type=%s",
                policy_version_id,
                type(exc).__name__,
            )
            try:
                fallback = await asyncio.to_thread(
                    self._direct_redis_purge_fallback,
                    policy_version_id,
                    document_version_id,
                )
                fallback["onnx_embeddings_evicted"] = onnx_evicted
                return fallback
            except (redis.RedisError, OSError, TimeoutError) as redis_exc:
                self._emergency_disabled = True
                self._emergency_disable_reason = (
                    "OPS 05 fail-closed: both Celery broker and direct Redis purge failed."
                )
                raise AuthorityUnavailable(
                    "OPS 05 fail-closed: unable to purge withdrawn policy caches."
                ) from redis_exc

    @staticmethod
    def _filter_manual_csv_for_user(
        raw_bytes: bytes, user: AuthenticatedUser | None
    ) -> bytes:
        """Filter CSV rows by allowed_audiences and enforce status=effective for READER."""
        if user is None:
            return raw_bytes
        text_content = raw_bytes.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text_content))
        if not reader.fieldnames:
            return raw_bytes

        allowed_audiences = {a.strip().lower() for a in user.allowed_audiences if a.strip()}
        allowed_audiences |= {r.value.lower() for r in user.roles}
        is_privileged = bool(
            user.roles & {UserRole.POLICY_OWNER, UserRole.STEWARD, UserRole.ADMINISTRATOR}
        )

        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=reader.fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            raw_aud = (row.get("audience") or "").strip()
            if not raw_aud:
                continue
            row_audiences = {a.strip().lower() for a in raw_aud.split(",") if a.strip()}
            if not (row_audiences & allowed_audiences):
                continue
            if not is_privileged:
                row_status = (row.get("status") or "").strip().lower()
                if row_status != PolicyLifecycleStatus.EFFECTIVE.value:
                    continue
            writer.writerow(row)
        return out.getvalue().encode("utf-8")

    @staticmethod
    def load_approved_manual_csv(
        dataset: str, *, user: AuthenticatedUser | None = None
    ) -> tuple[str, bytes]:
        """Load an approved non-Sealed, RBAC-filtered manual fallback CSV for isolated-test."""
        allowed_envs = {"test", "local", "development", "isolated-test"}
        if settings.APP_ENV.strip().lower() not in allowed_envs:
            raise AccessDenied("Isolated-test manual CSV fixture endpoint is disabled in prod.")
        resolved_file = Path(__file__).resolve()
        search_roots = (resolved_file.parents[4], resolved_file.parents[5])
        rel_candidates: dict[str, tuple[Path, ...]] = {
            "passages": (
                Path("data/g1/full/Policy_Corpus_G1_Full.csv"),
                Path("data/templates/passages_template.csv"),
            ),
            "critical_fields": (
                Path("data/g1/full/Critical_Fields_G1_Full.csv"),
                Path("data/templates/critical_fields_template.csv"),
            ),
            "passages_template": (Path("data/templates/passages_template.csv"),),
            "critical_fields_template": (
                Path("data/templates/critical_fields_template.csv"),
            ),
        }
        for root in search_roots:
            for rel_path in rel_candidates.get(dataset, ()):
                path = root / rel_path
                if "sealed" in str(path).lower():
                    raise AccessDenied("Chinese Wall violation: sealed fixtures are forbidden.")
                if path.is_file():
                    filtered = AdminService._filter_manual_csv_for_user(
                        path.read_bytes(), user
                    )
                    return path.name, filtered
        raise PolicyNotFound(f"Approved manual CSV fixture for {dataset!r} not found.")

    async def set_emergency_disable(
        self,
        user: AuthenticatedUser,
        disabled: bool,
        reason: str,
        db: AsyncSession | None = None,
    ) -> dict[str, object]:
        """Toggle OPS 05 emergency disable in Redis + SEC 08 audit (<5s fallback switch)."""
        started = time.perf_counter()
        now_vn_iso = datetime.now(ZoneInfo(settings.APP_TIMEZONE)).isoformat()
        payload = {
            "disabled": disabled,
            "reason": reason,
            "actor_id": user.user_id,
            "updated_at_vn": now_vn_iso,
            "fallback_mode": "manual_search_and_referral" if disabled else "normal",
        }

        redis_persisted = False
        payload_json = json.dumps(payload)

        def _write_emergency_disable_redis() -> None:
            client, should_close = self._get_emergency_redis_client()
            try:
                client.set(settings.EMERGENCY_DISABLE_CACHE_KEY, payload_json)
            except (redis.RedisError, OSError, TimeoutError):
                if not should_close:
                    self._reset_emergency_redis_client()
                raise
            finally:
                if should_close:
                    client.close()

        redis_error: Exception | None = None
        try:
            await asyncio.to_thread(_write_emergency_disable_redis)
            redis_persisted = True
        except (redis.RedisError, OSError, TimeoutError) as exc:
            if not disabled:
                raise AuthorityUnavailable(
                    "OPS 05 fail-closed: cannot clear emergency disable while Redis is unavailable."
                ) from exc
            redis_error = exc

        self._emergency_disabled = disabled
        self._emergency_disable_reason = reason
        self._emergency_disable_actor_id = user.user_id
        self._emergency_disable_updated_at_vn = now_vn_iso

        if db is not None:
            db.add(
                AuditLog(
                    actor_id=user.user_id,
                    actor_role=",".join(sorted(r.value for r in user.roles)),
                    action="ops05.emergency_disable",
                    resource_type="assistant_runtime",
                    resource_id=settings.EMERGENCY_DISABLE_CACHE_KEY,
                    outcome="enabled" if disabled else "disabled",
                    detail=reason,
                    metadata_json={
                        "redis_persisted": redis_persisted,
                        "fallback_mode": payload["fallback_mode"],
                    },
                )
            )
            await db.commit()

        if (
            redis_error is not None
            and disabled
            and settings.APP_ENV.strip().lower() in {"production", "staging"}
        ):
            raise AuthorityUnavailable(
                "OPS 05 fail-closed: unable to persist emergency disable to Redis."
            ) from redis_error

        elapsed_seconds = round(time.perf_counter() - started, 6)
        return {
            "disabled": self._emergency_disabled,
            "reason": reason,
            "actor_id": user.user_id,
            "cache_key": settings.EMERGENCY_DISABLE_CACHE_KEY,
            "redis_persisted": redis_persisted,
            "fallback_mode": payload["fallback_mode"],
            "manual_search_endpoint": "/api/v1/retrieval/search",
            "referral_endpoint": "/api/v1/referral",
            "elapsed_seconds": elapsed_seconds,
            "within_5s_sla": elapsed_seconds < 5.0,
            "updated_at_vn": now_vn_iso,
        }

    async def get_emergency_disable_state(self) -> dict[str, object]:
        """Inspect current OPS 05 emergency disable state from Redis with local fallback."""

        def _read_emergency_disable_redis() -> object:
            client, should_close = self._get_emergency_redis_client()
            try:
                return client.get(settings.EMERGENCY_DISABLE_CACHE_KEY)
            except (redis.RedisError, OSError, TimeoutError):
                if not should_close:
                    self._reset_emergency_redis_client()
                raise
            finally:
                if should_close:
                    client.close()

        try:
            raw_val = await asyncio.to_thread(_read_emergency_disable_redis)
            if raw_val is not None:
                text_val = raw_val.decode("utf-8") if isinstance(raw_val, bytes) else str(raw_val)
                try:
                    parsed = json.loads(text_val)
                    disabled = bool(parsed.get("disabled", False))
                    return {
                        "disabled": disabled,
                        "reason": parsed.get("reason"),
                        "actor_id": parsed.get("actor_id"),
                        "updated_at_vn": parsed.get("updated_at_vn"),
                        "fallback_mode": (
                            "manual_search_and_referral" if disabled else "normal"
                        ),
                        "manual_search_endpoint": "/api/v1/retrieval/search",
                        "referral_endpoint": "/api/v1/referral",
                        "source": "redis",
                    }
                except json.JSONDecodeError:
                    disabled = text_val.strip().lower() in {"1", "true", "yes", "on"}
                    return {
                        "disabled": disabled,
                        "reason": self._emergency_disable_reason,
                        "actor_id": self._emergency_disable_actor_id,
                        "updated_at_vn": self._emergency_disable_updated_at_vn,
                        "fallback_mode": (
                            "manual_search_and_referral" if disabled else "normal"
                        ),
                        "manual_search_endpoint": "/api/v1/retrieval/search",
                        "referral_endpoint": "/api/v1/referral",
                        "source": "redis_raw",
                    }
        except (redis.RedisError, OSError, TimeoutError):
            if settings.APP_ENV.strip().lower() in {"production", "staging"}:
                return {
                    "disabled": True,
                    "reason": "OPS 05 fail-closed: Redis unavailable in production/staging.",
                    "actor_id": None,
                    "updated_at_vn": None,
                    "fallback_mode": "manual_search_and_referral",
                    "manual_search_endpoint": "/api/v1/retrieval/search",
                    "referral_endpoint": "/api/v1/referral",
                    "source": "redis_unavailable_fail_closed",
                }

        return {
            "disabled": self._emergency_disabled,
            "reason": self._emergency_disable_reason,
            "actor_id": self._emergency_disable_actor_id,
            "updated_at_vn": self._emergency_disable_updated_at_vn,
            "fallback_mode": (
                "manual_search_and_referral" if self._emergency_disabled else "normal"
            ),
            "manual_search_endpoint": "/api/v1/retrieval/search",
            "referral_endpoint": "/api/v1/referral",
            "source": "memory_fallback",
        }

    async def is_emergency_disabled(self) -> bool:
        """Check whether OPS 05 emergency assistant disable mode is currently active."""
        state = await self.get_emergency_disable_state()
        return bool(state["disabled"])

    @staticmethod
    def is_embedding_provider_configured() -> bool:
        """Return True when embedding credentials or non-prod local provider are configured."""
        return resolve_embedding_config(settings).is_configured

    def get_ops_summary(self) -> AdminOpsSummaryResponse:
        """Expose active RFP/SRS boundaries and Base Scope pilot telemetry limits."""
        return AdminOpsSummaryResponse(
            timezone=settings.APP_TIMEZONE,
            answer_streaming_enabled=settings.ENABLE_ANSWER_STREAMING,
            snapshot_staleness_threshold_hours=settings.IMPORT_SNAPSHOT_STALENESS_HOURS,
            cache_withdrawal_max_seconds=settings.CACHE_WITHDRAWAL_MAX_SECONDS,
            pilot_max_named_users=settings.PILOT_MAX_NAMED_USERS,
            pilot_max_concurrent_sessions=settings.PILOT_MAX_CONCURRENT_SESSIONS,
            corpus_max_documents=settings.CORPUS_MAX_DOCUMENTS,
            corpus_max_passages=settings.CORPUS_MAX_PASSAGES,
            corpus_max_critical_fields=settings.CORPUS_MAX_CRITICAL_FIELDS,
            embedding_provider_configured=self.is_embedding_provider_configured(),
        )

    async def get_ops_summary_async(
        self, db: AsyncSession | None = None
    ) -> AdminOpsSummaryResponse:
        """Expose Base Scope telemetry plus live active vs indexed passage counts."""
        base = self.get_ops_summary()
        if db is None:
            return base
        try:
            active_count = int(
                (
                    await db.execute(
                        select(func.count(Passage.id)).where(
                            Passage.is_tombstoned.is_(False),
                            Passage.status.notin_(_NON_INDEXABLE_PASSAGE_STATUSES),
                        )
                    )
                ).scalar_one()
                or 0
            )
            indexed_count = int(
                (
                    await db.execute(
                        select(func.count(func.distinct(PassageEmbedding.passage_id)))
                        .join(Passage, Passage.id == PassageEmbedding.passage_id)
                        .where(
                            Passage.is_tombstoned.is_(False),
                            Passage.status.notin_(_NON_INDEXABLE_PASSAGE_STATUSES),
                        )
                    )
                ).scalar_one()
                or 0
            )
            return base.model_copy(
                update={
                    "active_passages_count": active_count,
                    "indexed_passages_count": indexed_count,
                }
            )
        except (SQLAlchemyError, OSError, TimeoutError, ValueError):
            return base

    async def reindex_embeddings_async(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        *,
        force: bool = False,
        dispatcher: Any = None,
    ) -> VectorReindexResponse:
        """Enqueue worker index_passages for active unindexed (or all) DocumentVersions."""
        configured = self.is_embedding_provider_configured()
        if not configured:
            raise AuthorityUnavailable(
                "EMBEDDING_PROVIDER_UNCONFIGURED: Chưa cấu hình EMBEDDING_API_KEY / LLM_API_KEY "
                "hoặc provider cho worker lập chỉ mục pgvector.",
                error_code="EMBEDDING_PROVIDER_UNCONFIGURED",
            )

        active_base = (
            select(Passage.id, Passage.document_version_id)
            .where(
                Passage.is_tombstoned.is_(False),
                Passage.status.notin_(_NON_INDEXABLE_PASSAGE_STATUSES),
            )
        )
        indexed_ids_subq = select(PassageEmbedding.passage_id)
        unindexed_rows = (
            await db.execute(active_base.where(~Passage.id.in_(indexed_ids_subq)))
        ).all()
        unindexed_before = len(unindexed_rows)

        if force:
            target_rows = (await db.execute(active_base)).all()
        else:
            target_rows = unindexed_rows

        dv_ids = list(dict.fromkeys(str(row[1]) for row in target_rows if row[1]))
        dispatched = 0
        if dv_ids:
            if dispatcher is not None:
                dispatched = int(dispatcher(dv_ids))
            else:
                def _dispatch_reindex_sync(version_ids: list[str]) -> int:
                    sent = 0
                    client = Celery(
                        "ckpa_backend_dispatch",
                        broker=settings.CELERY_BROKER_URL,
                        backend=settings.CELERY_RESULT_BACKEND,
                    )
                    try:
                        conf = getattr(client, "conf", None)
                        if conf is not None:
                            conf.broker_connection_retry = False
                            conf.broker_transport_options = {
                                "socket_connect_timeout": 1.0,
                                "socket_timeout": 1.0,
                                "max_retries": 0,
                            }
                        for dv_id in version_ids:
                            try:
                                try:
                                    client.send_task(
                                        "src.tasks.index_task.index_passages",
                                        args=[dv_id],
                                        retry=False,
                                    )
                                except TypeError:
                                    client.send_task(
                                        "src.tasks.index_task.index_passages",
                                        args=[dv_id],
                                    )
                                sent += 1
                            except (CeleryError, KombuError, OSError) as exc:
                                logging.getLogger(__name__).warning(
                                    "admin_reindex_dispatch_failed dv_id=%s error_type=%s",
                                    dv_id,
                                    type(exc).__name__,
                                )
                    finally:
                        close_fn = getattr(client, "close", None)
                        if callable(close_fn):
                            close_fn()
                    return sent

                dispatched = await asyncio.to_thread(_dispatch_reindex_sync, dv_ids)

        db.add(
            AuditLog(
                actor_id=user.user_id,
                actor_role=",".join(sorted(r.value for r in user.roles)),
                action="knowledge.reindex_embeddings_dispatched",
                resource_type="passage_embeddings",
                resource_id="corpus_reindex",
                outcome="dispatched",
                detail=(
                    f"Dispatched {dispatched} document versions (force={force}, "
                    f"unindexed_before={unindexed_before})."
                ),
                metadata_json={
                    "dispatched_versions": dispatched,
                    "unindexed_passages_before": unindexed_before,
                    "force": force,
                },
            )
        )
        await db.commit()

        return VectorReindexResponse(
            dispatched_versions=dispatched,
            unindexed_passages_before=unindexed_before,
            embedding_provider_configured=True,
            message=f"Đã gửi {dispatched} phiên bản tài liệu vào hàng đợi lập chỉ mục pgvector.",
        )

    async def run_ops06_uptime_probe(
        self,
        db: AsyncSession | None = None,
        *,
        now_vn: datetime | None = None,
        record_sample: bool = True,
    ) -> UptimeProbeResponse:
        """Probe DB & Redis health and compute >=99.5% SLA for 08:00-17:00 VN (OPS 06)."""
        tz = ZoneInfo(settings.APP_TIMEZONE)
        current_vn = now_vn.astimezone(tz) if now_vn is not None else datetime.now(tz)
        in_window = self.is_within_support_hours(current_vn)

        db_ok = False
        if db is not None:
            try:
                await db.execute(text("SELECT 1"))
                db_ok = True
            except (SQLAlchemyError, OSError, TimeoutError):
                db_ok = False

        day_key = f"ckpa:ops06:uptime:{current_vn.strftime('%Y-%m-%d')}"

        def _probe_redis_uptime_sync() -> tuple[bool, bool, int, int, bool]:
            r_ok = False
            h_ok = False
            t_probes = 0
            h_probes = 0
            counts_ok = False
            redis_client: Any = None
            try:
                redis_client = redis.from_url(
                    settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5
                )
                r_ok = bool(redis_client.ping())
                h_ok = db_ok and r_ok
                if r_ok:
                    try:
                        if record_sample and in_window:
                            t_probes = int(redis_client.hincrby(day_key, "total", 1))
                            expire_fn = getattr(redis_client, "expire", None)
                            if callable(expire_fn):
                                expire_fn(day_key, _REDIS_RETENTION_TTL_SECONDS)
                            if h_ok:
                                h_probes = int(redis_client.hincrby(day_key, "healthy", 1))
                            else:
                                h_probes = int(redis_client.hget(day_key, "healthy") or 0)
                        else:
                            raw_total = redis_client.hget(day_key, "total")
                            raw_healthy = redis_client.hget(day_key, "healthy")
                            t_probes = int(raw_total or 0)
                            h_probes = int(raw_healthy or 0)
                        counts_ok = True
                    except (redis.RedisError, OSError, TimeoutError) as exc:
                        r_ok = False
                        h_ok = False
                        logging.getLogger(__name__).warning(
                            "ops06_uptime_redis_counter_unavailable_using_database error_type=%s",
                            type(exc).__name__,
                        )
            except (redis.RedisError, OSError, TimeoutError):
                r_ok = False
                h_ok = False
            finally:
                if redis_client is not None:
                    redis_client.close()
            return r_ok, h_ok, t_probes, h_probes, counts_ok

        (
            redis_ok,
            healthy,
            total_probes,
            healthy_probes,
            redis_counts_available,
        ) = await asyncio.to_thread(_probe_redis_uptime_sync)

        if not redis_counts_available:
            if not db_ok:
                raise AuthorityUnavailable(
                    "OPS 06 fail-closed: neither Redis counters nor a database "
                    "session is available."
                )
            total_probes, healthy_probes = await self._read_database_uptime_counts(
                db,
                day_key,
                record_sample=record_sample and in_window,
                healthy=healthy,
            )

        uptime_pct = (
            round((healthy_probes / total_probes) * 100.0, 3)
            if total_probes > 0
            else (100.0 if healthy else 0.0)
        )
        sla_met = (total_probes > 0 or healthy) and uptime_pct >= 99.5

        return UptimeProbeResponse(
            timezone=settings.APP_TIMEZONE,
            support_hours_start=settings.SUPPORT_HOURS_START,
            support_hours_end=settings.SUPPORT_HOURS_END,
            within_support_window=in_window,
            target_sla_percent=99.5,
            healthy=healthy,
            components={"database": db_ok, "redis": redis_ok},
            total_probes=total_probes,
            healthy_probes=healthy_probes,
            uptime_percent=uptime_pct,
            sla_met=sla_met,
            checked_at_vn=current_vn.isoformat(),
        )

    @staticmethod
    async def _read_database_uptime_counts(
        db: AsyncSession | None,
        day_key: str,
        *,
        record_sample: bool,
        healthy: bool,
    ) -> tuple[int, int]:
        """Persist uptime samples to audit storage when Redis counters are unavailable."""
        if db is None:
            raise AuthorityUnavailable(
                "OPS 06 fail-closed: neither Redis counters nor a database session is available."
            )

        try:
            if record_sample:
                db.add(
                    AuditLog(
                        actor_id="system:ops06",
                        actor_role="system",
                        action="ops06.uptime_probe",
                        resource_type="runtime_health",
                        resource_id=day_key,
                        outcome="healthy" if healthy else "unhealthy",
                        metadata_json={"source": "database_fallback"},
                    )
                )
                await db.flush()

            total_result = await db.execute(
                select(func.count(AuditLog.id)).where(
                    AuditLog.action == "ops06.uptime_probe",
                    AuditLog.resource_id == day_key,
                )
            )
            healthy_result = await db.execute(
                select(func.count(AuditLog.id)).where(
                    AuditLog.action == "ops06.uptime_probe",
                    AuditLog.resource_id == day_key,
                    AuditLog.outcome == "healthy",
                )
            )
            total_probes = int(total_result.scalar_one())
            healthy_probes = int(healthy_result.scalar_one())
            if record_sample:
                await db.commit()
            return total_probes, healthy_probes
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AuthorityUnavailable(
                "OPS 06 fail-closed: unable to read or persist uptime counters "
                "in Redis or database."
            ) from exc
