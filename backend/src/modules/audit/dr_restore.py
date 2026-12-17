"""OPS 07 DR backup, restore & fail-closed post-restore withdrawal/tombstone replay gate."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import logging
import os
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
from src.shared.auth import USER_REVOKED_AFTER_KEY_PREFIX
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus

logger = logging.getLogger(__name__)

VN_TZ = ZoneInfo(settings.APP_TIMEZONE)
_REDIS_EPOCH_KEY = "ckpa:retrieval_cache:epoch"
_WITHDRAWN_PV_TOMBSTONE_PREFIX = "ckpa:withdrawn:pv:"
_WITHDRAWN_DV_TOMBSTONE_PREFIX = "ckpa:withdrawn:dv:"
_ACTIVE_SESSIONS_REDIS_KEY = "ckpa:iam:active_sessions"


class ProtectionLedger(BaseModel):
    """Authoritative pre-restore protection state sealed with canonical SHA-256 or HMAC-SHA256."""

    schema_version: str = "1.0"
    captured_at_vn: datetime
    rpo_max_hours: float = Field(default=24.0, gt=0.0)
    rto_max_covered_hours: float = Field(default=4.0, gt=0.0)
    withdrawn_policy_version_ids: list[str] = Field(default_factory=list)
    withdrawn_document_version_ids: list[str] = Field(default_factory=list)
    tombstoned_passage_ids: list[str] = Field(default_factory=list)
    tombstoned_critical_field_ids: list[str] = Field(default_factory=list)
    withdrawn_passage_ids: list[str] = Field(default_factory=list)
    withdrawn_critical_field_ids: list[str] = Field(default_factory=list)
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


def _resolve_ledger_hmac_key() -> str:
    """Return optional DR_LEDGER_HMAC_KEY from settings or process environment."""
    settings_val = getattr(settings, "DR_LEDGER_HMAC_KEY", None)
    if isinstance(settings_val, str) and settings_val.strip():
        return settings_val.strip()
    return os.getenv("DR_LEDGER_HMAC_KEY", "").strip()


def _compute_ledger_sha256(
    ledger: ProtectionLedger,
    *,
    hmac_key: str | None = None,
) -> str:
    payload: dict[str, Any] = {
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
    # Preserve canonical v1.0 SHA-256 input when optional fields are empty/absent.
    if ledger.withdrawn_passage_ids:
        payload["withdrawn_passage_ids"] = list(ledger.withdrawn_passage_ids)
    if ledger.withdrawn_critical_field_ids:
        payload["withdrawn_critical_field_ids"] = list(ledger.withdrawn_critical_field_ids)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    canonical_bytes = canonical.encode("utf-8")
    resolved_key = hmac_key.strip() if hmac_key is not None else _resolve_ledger_hmac_key()
    if resolved_key:
        return hmac.new(resolved_key.encode("utf-8"), canonical_bytes, hashlib.sha256).hexdigest()
    return hashlib.sha256(canonical_bytes).hexdigest()


def verify_ledger_integrity(
    ledger: ProtectionLedger,
    *,
    hmac_key: str | None = None,
) -> bool:
    """Verify ProtectionLedger SHA-256 or HMAC-SHA256 digest using constant-time comparison."""
    if not ledger.sha256:
        return False
    expected = _compute_ledger_sha256(ledger, hmac_key=hmac_key)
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
    withdrawn_p = await _scalar_list(db, select(Passage.id).where(Passage.status == withdrawn))
    withdrawn_cf = await _scalar_list(
        db, select(CriticalField.id).where(CriticalField.status == withdrawn)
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
        withdrawn_passage_ids=withdrawn_p,
        withdrawn_critical_field_ids=withdrawn_cf,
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


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _replay_withdrawal_tombstones_in_redis(
    redis_client: Any,
    pv_ids: list[str],
    dv_ids: list[str],
) -> bool:
    """Write persistent Redis withdrawal tombstones matching runtime retrieval/cache keys."""
    clean_pvs = sorted({pv.strip() for pv in pv_ids if pv and pv.strip()})
    clean_dvs = sorted({dv.strip() for dv in dv_ids if dv and dv.strip()})
    if not clean_pvs and not clean_dvs:
        return True
    now_vn_iso = datetime.now(VN_TZ).isoformat()
    try:
        for pv_id in clean_pvs:
            await _maybe_await(
                redis_client.set(f"{_WITHDRAWN_PV_TOMBSTONE_PREFIX}{pv_id}", now_vn_iso)
            )
        for dv_id in clean_dvs:
            await _maybe_await(
                redis_client.set(f"{_WITHDRAWN_DV_TOMBSTONE_PREFIX}{dv_id}", now_vn_iso)
            )
        return True
    except Exception as exc:
        logger.warning("dr_restore_redis_tombstones_failed error_type=%s", type(exc).__name__)
        return False


async def _replay_revoked_users_in_redis(
    redis_client: Any,
    user_ids: list[str],
) -> bool:
    """Invalidate active JWTs and remove active session ZSET entries for revoked users."""
    clean_uids = sorted({uid.strip() for uid in user_ids if uid and uid.strip()})
    if not clean_uids:
        return True
    ttl = max(60, int(settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES) * 60)
    revoked_us = time.time_ns() // 1_000
    try:
        for uid in clean_uids:
            await _maybe_await(
                redis_client.set(
                    f"{USER_REVOKED_AFTER_KEY_PREFIX}{uid}",
                    str(revoked_us),
                    ex=ttl,
                )
            )
        clean_uid_set = set(clean_uids)
        members_to_remove: set[str] = set(clean_uids)
        raw_members = await _maybe_await(redis_client.zrange(_ACTIVE_SESSIONS_REDIS_KEY, 0, -1))
        if raw_members:
            for raw_member in raw_members:
                member = (
                    raw_member.decode("utf-8")
                    if isinstance(raw_member, bytes)
                    else str(raw_member)
                )
                if member.split("::", 1)[0] in clean_uid_set:
                    members_to_remove.add(member)
        await _maybe_await(
            redis_client.zrem(_ACTIVE_SESSIONS_REDIS_KEY, *sorted(members_to_remove))
        )
        return True
    except Exception as exc:
        logger.warning("dr_restore_redis_user_revocation_failed error_type=%s", type(exc).__name__)
        return False


async def _bump_cache_epoch(redis_client: Any | None) -> bool:
    if redis_client is None:
        return False
    try:
        await _maybe_await(redis_client.incr(_REDIS_EPOCH_KEY))
        return True
    except Exception as exc:
        logger.warning("dr_restore_redis_epoch_bump_failed error_type=%s", type(exc).__name__)
        return False


async def replay_protection_ledger(
    db: AsyncSession,
    ledger: ProtectionLedger,
    *,
    redis_client: Any | None = None,
    allow_no_redis: bool = False,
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
    p_ids = sorted(set(ledger.tombstoned_passage_ids) | set(ledger.withdrawn_passage_ids))
    cf_ids = sorted(
        set(ledger.tombstoned_critical_field_ids) | set(ledger.withdrawn_critical_field_ids)
    )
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
            select(Passage.id).where(
                Passage.id.in_(p_ids),
                or_(Passage.is_tombstoned.is_(False), Passage.status != withdrawn),
            ),
        )
        if p_ids
        else []
    )
    if tombstone_passage_ids:
        await db.execute(
            update(Passage)
            .where(Passage.id.in_(tombstone_passage_ids))
            .values(
                is_tombstoned=True,
                tombstoned_at=now_utc,
                status=withdrawn,
                withdrawn_at=now_utc,
            )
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
                CriticalField.id.in_(cf_ids),
                or_(CriticalField.is_tombstoned.is_(False), CriticalField.status != withdrawn),
            ),
        )
        if cf_ids
        else []
    )
    if tombstone_cf_ids:
        await db.execute(
            update(CriticalField)
            .where(CriticalField.id.in_(tombstone_cf_ids))
            .values(
                is_tombstoned=True,
                tombstoned_at=now_utc,
                status=withdrawn,
                withdrawn_at=now_utc,
            )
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

    if redis_client is None:
        cache_epoch_bumped = False
        redis_gate_ok = allow_no_redis
    else:
        # Write withdrawal tombstones and user revocations before bumping the cache epoch.
        redis_tombstones_ok = await _replay_withdrawal_tombstones_in_redis(
            redis_client, pv_ids, dv_ids
        )
        redis_revocations_ok = await _replay_revoked_users_in_redis(redis_client, user_ids)
        cache_epoch_bumped = await _bump_cache_epoch(redis_client)
        redis_gate_ok = redis_tombstones_ok and redis_revocations_ok and cache_epoch_bumped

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
    passage_withdrawn_filters = []
    if dv_ids:
        passage_withdrawn_filters.append(Passage.document_version_id.in_(dv_ids))
    if p_ids:
        passage_withdrawn_filters.append(Passage.id.in_(p_ids))
    if passage_withdrawn_filters:
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(Passage.id)).where(
                or_(*passage_withdrawn_filters), Passage.status != withdrawn
            ),
        )
    cf_withdrawn_filters = list(cf_cascade_filters)
    if cf_ids:
        cf_withdrawn_filters.append(CriticalField.id.in_(cf_ids))
    if cf_withdrawn_filters:
        resurrected_withdrawn_count += await _count_rows(
            db,
            select(func.count(CriticalField.id)).where(
                or_(*cf_withdrawn_filters), CriticalField.status != withdrawn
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
        and redis_gate_ok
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
