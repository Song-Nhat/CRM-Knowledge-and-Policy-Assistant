"""Canonical 5-tier x 3-family SongNhat authority matrix seed & idempotent upserter (DAT 03)."""

from __future__ import annotations

from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.policy.models import AuthorityEntry, Policy
from src.shared.enums import AuthorityTier, PolicyFamily


class AuthorityEntrySpec(TypedDict):
    id: str
    authority_tier: str
    policy_family: str
    owner_name: str
    owner_role: str
    backup_owner: str | None
    escalation_sla_hours: int


_FAMILY_PREFIXES: tuple[tuple[str, PolicyFamily, str, str], ...] = (
    (
        "POL001",
        PolicyFamily.COMMERCIAL_QUOTING_APPROVAL,
        "Commercial Policy Owner (Sales Director)",
        "Deputy Sales Director (Backup Owner 1)",
    ),
    (
        "POL002",
        PolicyFamily.CUSTOMER_INFO_HANDLING,
        "CRM Data Governance Owner (CRM Manager)",
        "Senior CRM Lead (Backup Owner 2)",
    ),
    (
        "POL003",
        PolicyFamily.SERVICE_WARRANTY_ROUTING,
        "Warranty Policy Owner (Service Director)",
        "Internal Tech Lead (Backup Owner 3)",
    ),
)

_APPROVER_BACKUP = "Sponsor / Legal & Compliance Director"


def get_baseline_authority_entries_seed() -> list[AuthorityEntrySpec]:
    """Return 15 canonical authority entries covering all 5 AuthorityTier x 3 PolicyFamily pairs.

    Grounded in Purchaser G0 sign-offs CKPA-8 (5-layer authority matrix) and CKPA-9
    (policy families, primary owners, backup owners, and approver roles).
    """
    specs: list[AuthorityEntrySpec] = []
    for prefix, family, owner_name, backup_owner in _FAMILY_PREFIXES:
        tier_rows: tuple[tuple[AuthorityTier, str, str, str | None, int], ...] = (
            (AuthorityTier.POLICY, owner_name, "policy_owner", backup_owner, 24),
            (AuthorityTier.SOP, owner_name, "steward", backup_owner, 8),
            (
                AuthorityTier.MANUFACTURER_TERMS,
                (
                    "Warranty Policy Owner + Vendor Chief Engineer"
                    if family == PolicyFamily.SERVICE_WARRANTY_ROUTING
                    else owner_name
                ),
                "policy_owner",
                (
                    "Vendor Chief Engineer"
                    if family == PolicyFamily.COMMERCIAL_QUOTING_APPROVAL
                    else backup_owner
                ),
                8,
            ),
            (AuthorityTier.CUSTOMER_CONTRACT, owner_name, "policy_owner", _APPROVER_BACKUP, 24),
            (
                AuthorityTier.STAFF_NOTE,
                (
                    "Sales Director"
                    if family == PolicyFamily.COMMERCIAL_QUOTING_APPROVAL
                    else (
                        "CRM Manager"
                        if family == PolicyFamily.CUSTOMER_INFO_HANDLING
                        else owner_name
                    )
                ),
                "steward",
                backup_owner,
                4,
            ),
        )
        for tier, tier_owner, owner_role, tier_backup, sla_hours in tier_rows:
            specs.append(
                AuthorityEntrySpec(
                    id=f"AUTH-{prefix}-{tier.value.upper()}",
                    authority_tier=tier.value,
                    policy_family=family.value,
                    owner_name=tier_owner,
                    owner_role=owner_role,
                    backup_owner=tier_backup,
                    escalation_sla_hours=sla_hours,
                )
            )
    return specs


async def seed_baseline_authority_matrix_async(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed all 15 authority entries and link unlinked Policy rows."""
    specs = get_baseline_authority_entries_seed()
    existing_ids = set((await db.execute(select(AuthorityEntry.id))).scalars().all())
    existing_count = len(existing_ids)

    entries_inserted = 0
    for spec in specs:
        if spec["id"] in existing_ids:
            continue
        db.add(
            AuthorityEntry(
                id=spec["id"],
                authority_tier=spec["authority_tier"],
                policy_family=spec["policy_family"],
                owner_name=spec["owner_name"],
                owner_role=spec["owner_role"],
                backup_owner=spec["backup_owner"],
                escalation_sla_hours=spec["escalation_sla_hours"],
            )
        )
        entries_inserted += 1

    if entries_inserted:
        await db.flush()

    policy_tier_entries = (
        await db.execute(
            select(AuthorityEntry)
            .where(AuthorityEntry.authority_tier == AuthorityTier.POLICY.value)
            .order_by(AuthorityEntry.id)
        )
    ).scalars().all()
    policy_entry_by_family: dict[str, str] = {}
    for entry in policy_tier_entries:
        policy_entry_by_family.setdefault(entry.policy_family, entry.id)

    unlinked_policies = (
        await db.execute(select(Policy).where(Policy.authority_entry_id.is_(None)))
    ).scalars().all()
    policies_linked = 0
    for policy in unlinked_policies:
        entry_id = policy_entry_by_family.get(policy.policy_family)
        if entry_id is not None:
            policy.authority_entry_id = entry_id
            policies_linked += 1

    if entries_inserted or policies_linked:
        await db.commit()

    return {
        "existing_entries": existing_count,
        "entries_inserted": entries_inserted,
        "policies_linked": policies_linked,
    }
