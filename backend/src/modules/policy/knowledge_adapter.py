"""Policy BC adapter implementing Knowledge -> Policy read and ingestion ports."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.policy.models import AuthorityEntry, CriticalField, Policy, PolicyVersion
from src.shared.contracts import (
    CriticalFieldRowSnapshot,
    register_default_critical_field_read_port,
    register_default_policy_ingestion_port,
)
from src.shared.enums import AuthorityTier, PolicyLifecycleStatus


class PolicyKnowledgeAdapter:
    """Implements CriticalFieldReadPort and PolicyIngestionPort over Policy ORM models."""

    async def fetch_for_document_versions(
        self,
        db: object,
        document_version_ids: Sequence[str],
        *,
        include_withdrawn: bool = False,
    ) -> list[CriticalFieldRowSnapshot]:
        if not document_version_ids:
            return []
        stmt = select(CriticalField).where(
            CriticalField.document_version_id.in_(document_version_ids),
            CriticalField.is_tombstoned.is_(False),
        )
        if not include_withdrawn:
            stmt = stmt.where(CriticalField.status != PolicyLifecycleStatus.WITHDRAWN.value)
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():  # type: ignore[attr-defined]
                rows = (await db.execute(stmt)).scalars().all()  # type: ignore[attr-defined]
        else:
            rows = (await db.execute(stmt)).scalars().all()  # type: ignore[attr-defined]
        return [
            CriticalFieldRowSnapshot(
                id=row.id,
                policy_id=row.policy_id,
                policy_version_id=row.policy_version_id,
                document_version_id=row.document_version_id,
                field_name=row.field_name,
                field_type=row.field_type,
                operator=row.operator,
                value=row.value,
                unit=row.unit,
                currency=row.currency,
                approval_role=row.approval_role,
                time_limit=row.time_limit,
                exception_condition=row.exception_condition,
                required_documents=row.required_documents,
                source_clause=row.source_clause,
                scope=row.scope,
                audience=row.audience,
                status=row.status,
            )
            for row in rows
            if isinstance(row, CriticalField)
        ]

    async def list_active_critical_field_ids(self, db: AsyncSession) -> set[str]:
        return set(
            (
                await db.execute(
                    select(CriticalField.id).where(CriticalField.is_tombstoned.is_(False))
                )
            )
            .scalars()
            .all()
        )

    async def fetch_critical_fields_by_ids(
        self,
        db: AsyncSession,
        record_ids: Sequence[str],
    ) -> dict[str, Any]:
        if not record_ids:
            return {}
        rows = (
            (await db.execute(select(CriticalField).where(CriticalField.id.in_(record_ids))))
            .scalars()
            .all()
        )
        return {obj.id: obj for obj in rows}

    async def fetch_all_critical_fields(self, db: AsyncSession) -> list[Any]:
        return list((await db.execute(select(CriticalField))).scalars().all())

    async def fetch_existing_policies(
        self,
        db: AsyncSession,
        policy_ids: Sequence[str],
    ) -> dict[str, Any]:
        if not policy_ids:
            return {}
        rows = (
            (await db.execute(select(Policy).where(Policy.id.in_(policy_ids))))
            .scalars()
            .all()
        )
        out: dict[str, Any] = {}
        for item in rows:
            if isinstance(item, Policy):
                out[item.id] = item
            elif isinstance(item, str):
                out[item] = item
        return out

    async def fetch_all_policy_versions(
        self,
        db: AsyncSession,
    ) -> dict[str, Any]:
        rows = (await db.execute(select(PolicyVersion))).scalars().all()
        out: dict[str, Any] = {}
        for item in rows:
            if isinstance(item, PolicyVersion):
                out[item.id] = item
            elif isinstance(item, str):
                out[item] = item
        return out

    async def fetch_policy_authority_by_family(
        self,
        db: AsyncSession,
    ) -> dict[str, str]:
        stmt = (
            select(AuthorityEntry)
            .where(AuthorityEntry.authority_tier == AuthorityTier.POLICY.value)
            .order_by(AuthorityEntry.id)
        )
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                rows = (await db.execute(stmt)).scalars().all()
        else:
            rows = (await db.execute(stmt)).scalars().all()
        out: dict[str, str] = {}
        for entry in rows:
            if isinstance(entry, AuthorityEntry):
                out.setdefault(entry.policy_family, entry.id)
        return out

    async def fetch_existing_policy_ids(
        self,
        db: AsyncSession,
        policy_ids: Sequence[str],
    ) -> set[str]:
        if not policy_ids:
            return set()
        return set(
            (await db.execute(select(Policy.id).where(Policy.id.in_(policy_ids)))).scalars().all()
        )

    async def fetch_existing_policy_version_ids(
        self,
        db: AsyncSession,
        policy_version_ids: Sequence[str],
    ) -> set[str]:
        if not policy_version_ids:
            return set()
        return set(
            (
                await db.execute(
                    select(PolicyVersion.id).where(PolicyVersion.id.in_(policy_version_ids))
                )
            )
            .scalars()
            .all()
        )

    async def ensure_policy_and_version(
        self,
        db: AsyncSession,
        *,
        policy_id: str,
        policy_version_id: str,
        document_version_id: str,
        title: str,
        policy_family: str,
        scope: str,
        audience: str,
        status: str,
        effective_from: datetime,
        effective_to: datetime | None,
        recorded_at: datetime,
        owner: str,
        approver: str | None,
        seen_policies: set[str],
        seen_policy_versions: set[str],
        existing_policies: dict[str, Any] | None = None,
        existing_policy_versions: dict[str, Any] | None = None,
        policy_authority_by_family: dict[str, str] | None = None,
    ) -> None:
        if policy_id not in seen_policies:
            authority_entry_id = (
                policy_authority_by_family.get(policy_family)
                if policy_authority_by_family
                else None
            )
            policy = Policy(
                id=policy_id,
                title=(title or policy_id)[:500],
                policy_family=policy_family,
                authority_entry_id=authority_entry_id,
            )
            db.add(policy)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_policies is not None:
                existing_policies[policy_id] = policy
            seen_policies.add(policy_id)
        elif existing_policies is not None and policy_id in existing_policies:
            existing_policy = existing_policies[policy_id]
            if (
                isinstance(existing_policy, Policy)
                and existing_policy.authority_entry_id is None
                and policy_authority_by_family
            ):
                linked_entry_id = policy_authority_by_family.get(existing_policy.policy_family)
                if linked_entry_id is not None:
                    existing_policy.authority_entry_id = linked_entry_id

        if policy_version_id not in seen_policy_versions:
            policy_version = PolicyVersion(
                id=policy_version_id,
                policy_id=policy_id,
                document_version_id=document_version_id,
                scope=scope,
                audience=audience,
                status=status,
                effective_from=effective_from,
                effective_to=effective_to,
                recorded_at=recorded_at,
                owner=owner,
                approver=approver,
            )
            db.add(policy_version)
            if hasattr(db, "flush"):
                await db.flush()
            if existing_policy_versions is not None:
                existing_policy_versions[policy_version_id] = policy_version
            seen_policy_versions.add(policy_version_id)
        elif (
            existing_policy_versions is not None
            and policy_version_id in existing_policy_versions
        ):
            existing_pv = existing_policy_versions[policy_version_id]
            if isinstance(existing_pv, PolicyVersion):
                existing_pv.status = status
                existing_pv.effective_from = effective_from
                existing_pv.effective_to = effective_to
                existing_pv.owner = owner
                existing_pv.approver = approver

    def upsert_critical_field(
        self,
        db: AsyncSession,
        *,
        record_id: str,
        current: Any | None,
        payload: dict[str, Any],
    ) -> Any:
        if current is None:
            field = CriticalField(id=record_id, **payload)
            db.add(field)
            return field
        for key, value in payload.items():
            setattr(current, key, value)
        return current


_DEFAULT_POLICY_KNOWLEDGE_ADAPTER = PolicyKnowledgeAdapter()


def get_default_policy_knowledge_adapter() -> PolicyKnowledgeAdapter:
    """Return the process-wide PolicyKnowledgeAdapter instance."""
    return _DEFAULT_POLICY_KNOWLEDGE_ADAPTER


register_default_critical_field_read_port(_DEFAULT_POLICY_KNOWLEDGE_ADAPTER)
register_default_policy_ingestion_port(_DEFAULT_POLICY_KNOWLEDGE_ADAPTER)
