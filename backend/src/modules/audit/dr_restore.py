"""OPS 07 DR backup, restore & fail-closed post-restore withdrawal/tombstone replay gate."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import time
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.identity.models import User
from src.modules.knowledge.models import DocumentVersion, Passage, PassageEmbedding
from src.modules.policy.models import CriticalField, PolicyVersion
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus

VN_TZ = ZoneInfo(settings.APP_TIMEZONE)
_REDIS_EPOCH_KEY = "ckpa:retrieval_cache:epoch"


class ProtectionLedger(BaseModel):
    """Authoritative pre-restore protection state sealed with canonical SHA-256."""

    schema_version: str = "1.0"
    captured_at_vn: datetime
    rpo_max_hours: float = Field(default=24.0, gt=0.0)
    rto_max_covered_hours: float = Field(default=4.0, gt=0.0)
    withdrawn_policy_version_ids: list[str] = Field(default_factory=list)
    withdrawn_document_version_ids: list[str] = Field(default_factory=list)
    tombstoned_passage_ids: list[str] = Field(default_factory=list)
    tombstoned_critical_field_ids: list[str] = Field(default_factory=list)
    revoked_user_ids: list[str] = Field(default_factory=list)
    sha256: str = ""


class RestoreReplayReport(BaseModel):
    """Fail-closed verification result gating system access unlock after DR restore."""

    executed_at_vn: datetime
    rto_elapsed_seconds: float = Field(ge=0.0)
    rto_met: bool
    rpo_hours: float = Field(ge=0.0)
    rpo_met: bool
    reapplied_policy_versions: int = Field(ge=0)
    reapplied_document_versions: int = Field(ge=0)
    reapplied_passages: int = Field(ge=0)
    reapplied_critical_fields: int = Field(ge=0)
    reapplied_revoked_users: int = Field(ge=0)
    marked_stale_answers: int = Field(ge=0)
    cache_epoch_bumped: bool
    resurrected_withdrawn_count: int = Field(ge=0)
    resurrected_tombstone_count: int = Field(ge=0)
    resurrected_revoked_users_count: int = Field(ge=0)
    unmarked_stale_answers_count: int = Field(ge=0)
    gate_passed: bool
    access_unlocked: bool


def _normalize_vn_dt(dt: datetime) -> datetime:
    aware = dt.replace(tzinfo=VN_TZ) if dt.tzinfo is None else dt
    return aware.astimezone(VN_TZ)


def _compute_ledger_sha256(ledger: ProtectionLedger) -> str:
    payload = {
        "schema_version": ledger.schema_version,
        "captured_at_vn": _normalize_vn_dt(ledger.captured_at_vn).isoformat(),
        "rpo_max_hours": float(ledger.rpo_max_hours),
        "rto_max_covered_hours": float(ledger.rto_max_covered_hours),
        "withdrawn_policy_version_ids": list(ledger.withdrawn_policy_version_ids),
        "withdrawn_document_version_ids": list(ledger.withdrawn_document_version_ids),
        "tombstoned_passage_ids": list(ledger.tombstoned_passage_ids),
        "tombstoned_critical_field_ids": list(ledger.tombstoned_critical_field_ids),
        "revoked_user_ids": list(ledger.revoked_user_ids),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_ledger_integrity(ledger: ProtectionLedger) -> bool:
    """Verify ProtectionLedger SHA-256 digest using constant-time comparison."""
    if not ledger.sha256:
        return False
    expected = _compute_ledger_sha256(ledger)
    return hmac.compare_digest(ledger.sha256, expected)


async def _scalar_list(db: AsyncSession, statement: Any) -> list[str]:
    rows = (await db.execute(statement)).scalars().all()
    return sorted({str(row) for row in rows})


async def _count_rows(db: AsyncSession, statement: Any) -> int:
    return int((await db.execute(statement)).scalar_one() or 0)


async def capture_protection_ledger(
    db: AsyncSession,
    *,
    rpo_max_hours: float = 24.0,
    rto_max_covered_hours: float = 4.0,
) -> ProtectionLedger:
    """Capture authoritative withdrawals, tombstones, and revoked users into a sealed ledger."""
    withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
    withdrawn_pv = await _scalar_list(
        db, select(PolicyVersion.id).where(PolicyVersion.status == withdrawn)
    )
    withdrawn_dv = await _scalar_list(
        db, select(DocumentVersion.id).where(DocumentVersion.status == withdrawn)
    )
    tombstoned_p = await _scalar_list(
        db,
        select(Passage.id).where(or_(Passage.is_tombstoned.is_(True), Passage.status == withdrawn)),
    )
    tombstoned_cf = await _scalar_list(
        db,
        select(CriticalField.id).where(
            or_(CriticalField.is_tombstoned.is_(True), CriticalField.status == withdrawn)
        ),
    )
    revoked_users = await _scalar_list(db, select(User.id).where(User.is_active.is_(False)))

    ledger = ProtectionLedger(
        schema_version="1.0",
        captured_at_vn=datetime.now(VN_TZ),
        rpo_max_hours=rpo_max_hours,
        rto_max_covered_hours=rto_max_covered_hours,
        withdrawn_policy_version_ids=withdrawn_pv,
        withdrawn_document_version_ids=withdrawn_dv,
        tombstoned_passage_ids=tombstoned_p,
        tombstoned_critical_field_ids=tombstoned_cf,
        revoked_user_ids=revoked_users,
        sha256="",
    )
    return ledger.model_copy(update={"sha256": _compute_ledger_sha256(ledger)})


async def _purge_embeddings_for_passages(
    db: AsyncSession, passage_ids: list[str], withdrawn_dv_ids: list[str]
) -> None:
    filters = []
    if passage_ids:
        filters.append(PassageEmbedding.passage_id.in_(passage_ids))
    if withdrawn_dv_ids:
        dv_passage_subq = select(Passage.id).where(
            Passage.document_version_id.in_(withdrawn_dv_ids)
        )
        filters.append(PassageEmbedding.passage_id.in_(dv_passage_subq))
    if not filters:
        return
    try:
        await db.execute(delete(PassageEmbedding).where(or_(*filters)))
    except OperationalError as exc:
        if "no such table: passage_embeddings" not in str(exc).lower():
            raise


async def _bump_cache_epoch(redis_client: Any | None) -> bool:
    if redis_client is None:
        return True
    try:
        result = redis_client.incr(_REDIS_EPOCH_KEY)
        if inspect.isawaitable(result):
            await result
        return True
    except Exception:
        return False


async def replay_protection_ledger(
    db: AsyncSession,
    ledger: ProtectionLedger,
    *,
    redis_client: Any | None = None,
    rpo_hours: float = 0.0,
    rto_elapsed_seconds: float | None = None,
    rto_started_monotonic: float | None = None,
) -> RestoreReplayReport:
    """Replay withdrawals, tombstones, revocations, and stale answers (fail-closed)."""
    started = rto_started_monotonic if rto_started_monotonic is not None else time.monotonic()
    if not verify_ledger_integrity(ledger):
        raise ValueError(
            "ProtectionLedger SHA-256 verification failed; post-restore access remains locked."
        )
    if rpo_hours < 0.0:
        raise ValueError("rpo_hours must be >= 0.0.")
    if rto_elapsed_seconds is not None and rto_elapsed_seconds < 0.0:
        raise ValueError("rto_elapsed_seconds must be >= 0.0.")

    withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
    stale = AnswerStatus.STALE.value
    now_utc = datetime.now(UTC)

    pv_ids = ledger.withdrawn_policy_version_ids
    dv_ids = ledger.withdrawn_document_version_ids
    p_ids = ledger.tombstoned_passage_ids
    cf_ids = ledger.tombstoned_critical_field_ids
    user_ids = ledger.revoked_user_ids

    reapplied_pv = 0
    if pv_ids:
        resurrected_pv = await _scalar_list(
            db,
            select(PolicyVersion.id).where(
                PolicyVersion.id.in_(pv_ids), PolicyVersion.status != withdrawn
            ),
        )
        if resurrected_pv:
            await db.execute(
                update(PolicyVersion)
                .where(PolicyVersion.id.in_(resurrected_pv))
                .values(status=withdrawn)
            )
            reapplied_pv = len(resurrected_pv)

    reapplied_dv = 0
    if dv_ids:
        resurrected_dv = await _scalar_list(
            db,
            select(DocumentVersion.id).where(
                DocumentVersion.id.in_(dv_ids), DocumentVersion.status != withdrawn
            ),
        )
        if resurrected_dv:
            await db.execute(
                update(DocumentVersion)
                .where(DocumentVersion.id.in_(resurrected_dv))
                .values(status=withdrawn)
            )
            reapplied_dv = len(resurrected_dv)

    cascade_passage_ids = (
        await _scalar_list(
            db,
            select(Passage.id).where(
                Passage.document_version_id.in_(dv_ids), Passage.status != withdrawn
            ),
        )
        if dv_ids
        else []
    )
    if cascade_passage_ids:
        await db.execute(
            update(Passage)
            .where(Passage.id.in_(cascade_passage_ids))
            .values(status=withdrawn, withdrawn_at=now_utc)
        )

    tombstone_passage_ids = (
        await _scalar_list(
            db,
            select(Passage.id).where(Passage.id.in_(p_ids), Passage.is_tombstoned.is_(False)),
        )
        if p_ids
        else []
    )
    if tombstone_passage_ids:
        await db.execute(
            update(Passage)
            .where(Passage.id.in_(tombstone_passage_ids))
            .values(is_tombstoned=True, tombstoned_at=now_utc)
        )
    reapplied_passages = len(set(cascade_passage_ids) | set(tombstone_passage_ids))

    cf_cascade_filters = []
    if pv_ids:
        cf_cascade_filters.append(CriticalField.policy_version_id.in_(pv_ids))
    if dv_ids:
        cf_cascade_filters.append(CriticalField.document_version_id.in_(dv_ids))
    cascade_cf_ids = (
        await _scalar_list(
            db,
            select(CriticalField.id).where(
                or_(*cf_cascade_filters), CriticalField.status != withdrawn
            ),
        )
        if cf_cascade_filters
        else []
    )
    if cascade_cf_ids:
        await db.execute(
            update(CriticalField)
            .where(CriticalField.id.in_(cascade_cf_ids))
            .values(status=withdrawn, withdrawn_at=now_utc)
        )

    tombstone_cf_ids = (
        await _scalar_list(
            db,
            select(CriticalField.id).where(
                CriticalField.id.in_(cf_ids), CriticalField.is_tombstoned.is_(False)
            ),
        )
        if cf_ids
        else []
    )
    if tombstone_cf_ids:
        await db.execute(
            update(CriticalField)
            .where(CriticalField.id.in_(tombstone_cf_ids))
            .values(is_tombstoned=True, tombstoned_at=now_utc)
        )
    reapplied_cfs = len(set(cascade_cf_ids) | set(tombstone_cf_ids))

    await _purge_embeddings_for_passages(db, p_ids, dv_ids)

    reapplied_users = 0
    if user_ids:
        resurrected_users = await _scalar_list(
            db,
            select(User.id).where(User.id.in_(user_ids), User.is_active.is_(True)),
        )
        if resurrected_users:
            await db.execute(
                update(User).where(User.id.in_(resurrected_users)).values(is_active=False)
            )
            reapplied_users = len(resurrected_users)

    all_invalid_passage_ids = set(p_ids)
    if dv_ids:
        all_invalid_passage_ids.update(
            await _scalar_list(
                db, select(Passage.id).where(Passage.document_version_id.in_(dv_ids))
            )
        )

    citation_filters = []
    if pv_ids:
        citation_filters.append(AnswerCitationRecord.policy_version_id.in_(pv_ids))
    if dv_ids:
        citation_filters.append(AnswerCitationRecord.document_version_id.in_(dv_ids))
    if all_invalid_passage_ids:
        citation_filters.append(
            AnswerCitationRecord.passage_id.in_(sorted(all_invalid_passage_ids))
        )

    cited_answer_ids = (
        await _scalar_list(
            db, select(AnswerCitationRecord.answer_package_id).where(or_(*citation_filters))
        )
        if citation_filters
        else []
    )

    marked_stale = 0
    if cited_answer_ids:
        stale_targets = await _scalar_list(
            db,
            select(AnswerPackageRecord.id).where(
                AnswerPackageRecord.id.in_(cited_answer_ids),
                or_(
                    AnswerPackageRecord.is_stale.is_(False),
                    AnswerPackageRecord.status != stale,
                ),
            ),
        )
        if stale_targets:
            await db.execute(
                update(AnswerPackageRecord)
                .where(AnswerPackageRecord.id.in_(stale_targets))
                .values(is_stale=True, status=stale)
            )
            marked_stale = len(stale_targets)

    await db.commit()

    cache_epoch_bumped = await _bump_cache_epoch(redis_client)

    resurrected_withdrawn_count = 0
    if pv_ids:
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(PolicyVersion.id)).where(
                PolicyVersion.id.in_(pv_ids), PolicyVersion.status != withdrawn
            ),
        )
    if dv_ids:
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(DocumentVersion.id)).where(
                DocumentVersion.id.in_(dv_ids), DocumentVersion.status != withdrawn
            ),
        )
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(Passage.id)).where(
                Passage.document_version_id.in_(dv_ids), Passage.status != withdrawn
            ),
        )
    if cf_cascade_filters:
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(CriticalField.id)).where(
                or_(*cf_cascade_filters), CriticalField.status != withdrawn
            ),
        )

    resurrected_tombstone_count = 0
    if p_ids:
        resurrected_tombstone_count += await _count_rows(
            db,
            select(func.count(Passage.id)).where(
                Passage.id.in_(p_ids), Passage.is_tombstoned.is_(False)
            ),
        )
    if cf_ids:
        resurrected_tombstone_count += await _count_rows(
            db,
            select(func.count(CriticalField.id)).where(
                CriticalField.id.in_(cf_ids), CriticalField.is_tombstoned.is_(False)
            ),
        )

    resurrected_revoked_users_count = (
        await _count_rows(
            db,
            select(func.count(User.id)).where(User.id.in_(user_ids), User.is_active.is_(True)),
        )
        if user_ids
        else 0
    )

    unmarked_stale_answers_count = (
        await _count_rows(
            db,
            select(func.count(AnswerPackageRecord.id)).where(
                AnswerPackageRecord.id.in_(cited_answer_ids),
                or_(
                    AnswerPackageRecord.is_stale.is_(False),
                    AnswerPackageRecord.status != stale,
                ),
            ),
        )
        if cited_answer_ids
        else 0
    )

    elapsed = (
        float(rto_elapsed_seconds)
        if rto_elapsed_seconds is not None
        else max(0.0, time.monotonic() - started)
    )
    rto_met = elapsed <= (ledger.rto_max_covered_hours * 3600.0)
    rpo_met = float(rpo_hours) <= ledger.rpo_max_hours

    gate_passed = (
        resurrected_withdrawn_count == 0
        and resurrected_tombstone_count == 0
        and resurrected_revoked_users_count == 0
        and unmarked_stale_answers_count == 0
        and rto_met
        and rpo_met
        and cache_epoch_bumped
    )

    return RestoreReplayReport(
        executed_at_vn=datetime.now(VN_TZ),
        rto_elapsed_seconds=round(elapsed, 6),
        rto_met=rto_met,
        rpo_hours=float(rpo_hours),
        rpo_met=rpo_met,
        reapplied_policy_versions=reapplied_pv,
        reapplied_document_versions=reapplied_dv,
        reapplied_passages=reapplied_passages,
        reapplied_critical_fields=reapplied_cfs,
        reapplied_revoked_users=reapplied_users,
        marked_stale_answers=marked_stale,
        cache_epoch_bumped=cache_epoch_bumped,
        resurrected_withdrawn_count=resurrected_withdrawn_count,
        resurrected_tombstone_count=resurrected_tombstone_count,
        resurrected_revoked_users_count=resurrected_revoked_users_count,
        unmarked_stale_answers_count=unmarked_stale_answers_count,
        gate_passed=gate_passed,
        access_unlocked=gate_passed,
    )
