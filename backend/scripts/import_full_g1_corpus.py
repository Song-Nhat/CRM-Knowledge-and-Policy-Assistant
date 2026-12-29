"""Idempotent CLI importer for the full G1 corpus + baseline authority matrix (CKPA-185)."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import AsyncSessionLocal
from src.modules.knowledge.ingestion.models import QuarantineRow
from src.modules.knowledge.ingestion.service import IngestionService
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.policy.admin.models import KNW03_LIFECYCLE_STATUSES
from src.modules.policy.baseline_authority import seed_baseline_authority_matrix_async
from src.modules.policy.models import AuthorityEntry, CriticalField, Policy, PolicyVersion
from src.shared.enums import AuthorityTier, BatchType, PolicyFamily, PolicyLifecycleStatus

ROOT = Path(__file__).resolve().parents[2]
FULL_DIR = ROOT / "data" / "g1" / "full"
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

_TEST_DOC_PREFIX = "DOC-CC8531206E-"
_TEST_POLICY_PREFIX = "POL-CC8531206E-"

_EXPECTED_DOC_POLICY_FAMILIES: dict[str, str] = {
    "DOC-001": PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    "DOC-004": PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    "DOC-006": PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    "DOC-007": PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    "DOC-002": PolicyFamily.CUSTOMER_INFO_HANDLING.value,
    "DOC-005": PolicyFamily.CUSTOMER_INFO_HANDLING.value,
    "DOC-008": PolicyFamily.CUSTOMER_INFO_HANDLING.value,
    "DOC-003": PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
    "DOC-009": PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
    "DOC-010": PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
    "DOC-011": PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
}

_EXPECTED_POLICY_FAMILIES: dict[str, str] = {
    "POL-001": PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    "POL-002": PolicyFamily.CUSTOMER_INFO_HANDLING.value,
    "POL-003": PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
}

_EXPECTED_DV_LINEAGE: dict[str, str] = {
    "DOC-001:VER-001": "DOC-001:DOC001-VER-000",
    "DOC-002:VER-001": "DOC-002:DOC002-VER-000",
    "DOC-003:VER-001": "DOC-003:DOC003-VER-000",
}

_EXPECTED_WITHDRAWN_PASSAGES: frozenset[str] = frozenset({"PAS-049", "PAS-069", "PAS-087"})
_EXPECTED_WITHDRAWN_FIELDS: frozenset[str] = frozenset({"CF-022", "CF-030"})
_EXPECTED_UNRESOLVED_QUARANTINE: frozenset[str] = frozenset({"PAS-040", "PAS-066", "PAS-082"})


async def _clean_known_test_residue(db: AsyncSession) -> dict[str, int]:
    """Delete only known synthetic test residue (DOC-CC8531206E-* / POL-CC8531206E-*)."""
    doc_like = f"{_TEST_DOC_PREFIX}%"
    pol_like = f"{_TEST_POLICY_PREFIX}%"
    synth_pol_like = f"POL-DOC:{_TEST_DOC_PREFIX}%"
    counts: dict[str, int] = {}
    for label, stmt in (
        (
            "critical_fields",
            delete(CriticalField).where(
                or_(
                    CriticalField.policy_id.like(pol_like),
                    CriticalField.policy_id.like(synth_pol_like),
                    CriticalField.document_version_id.like(doc_like),
                )
            ),
        ),
        (
            "policy_versions",
            delete(PolicyVersion).where(
                or_(
                    PolicyVersion.policy_id.like(pol_like),
                    PolicyVersion.policy_id.like(synth_pol_like),
                    PolicyVersion.document_version_id.like(doc_like),
                )
            ),
        ),
        (
            "policies",
            delete(Policy).where(
                or_(
                    Policy.id.like(pol_like),
                    Policy.id.like(synth_pol_like),
                )
            ),
        ),
        ("passages", delete(Passage).where(Passage.document_id.like(doc_like))),
        (
            "document_versions",
            delete(DocumentVersion).where(DocumentVersion.document_id.like(doc_like)),
        ),
        ("documents", delete(Document).where(Document.id.like(doc_like))),
    ):
        res = await db.execute(stmt)
        counts[label] = int(getattr(res, "rowcount", 0) or 0)
    await db.commit()
    return counts


async def _verify_db_integrity(db: AsyncSession) -> dict[str, object]:
    """Verify full CKPA-185 invariants across critical fields, lineage, withdrawn, and authority."""
    critical_fields = (
        await db.execute(select(CriticalField).where(CriticalField.is_tombstoned.is_(False)))
    ).scalars().all()
    if len(critical_fields) != 40:
        raise RuntimeError(
            f"Expected 40 active non-tombstoned critical_fields, found {len(critical_fields)}."
        )
    policy_versions = {
        pv.id: pv for pv in (await db.execute(select(PolicyVersion))).scalars().all()
    }
    mismatches = []
    for cf in critical_fields:
        pv = policy_versions.get(cf.policy_version_id)
        cf_tuple = (cf.policy_id, cf.document_version_id, cf.status)
        pv_tuple = (pv.policy_id, pv.document_version_id, pv.status) if pv is not None else None
        if pv_tuple != cf_tuple:
            mismatches.append({"field_id": cf.id, "cf": cf_tuple, "pv": pv_tuple})
    if mismatches:
        raise RuntimeError(f"CriticalField/PolicyVersion mismatches detected: {mismatches}")

    docs = {doc.id: doc for doc in (await db.execute(select(Document))).scalars().all()}
    doc_family_errors = {
        doc_id: {
            "expected": expected,
            "actual": docs[doc_id].policy_family if doc_id in docs else None,
        }
        for doc_id, expected in _EXPECTED_DOC_POLICY_FAMILIES.items()
        if doc_id not in docs or docs[doc_id].policy_family != expected
    }
    if doc_family_errors:
        raise RuntimeError(f"Document policy_family verification failed: {doc_family_errors}")

    auth_entries = {
        entry.id: entry for entry in (await db.execute(select(AuthorityEntry))).scalars().all()
    }
    policies = {pol.id: pol for pol in (await db.execute(select(Policy))).scalars().all()}
    policy_link_errors = []
    for policy_id, expected_family in _EXPECTED_POLICY_FAMILIES.items():
        policy = policies.get(policy_id)
        entry = (
            auth_entries.get(policy.authority_entry_id)
            if policy and policy.authority_entry_id
            else None
        )
        if (
            policy is None
            or entry is None
            or entry.authority_tier != AuthorityTier.POLICY.value
            or entry.policy_family != expected_family
        ):
            policy_link_errors.append(
                {
                    "policy_id": policy_id,
                    "authority_entry_id": policy.authority_entry_id if policy else None,
                    "expected_family": expected_family,
                }
            )
    if policy_link_errors:
        raise RuntimeError(f"Policy authority_matrix linkage failed: {policy_link_errors}")

    doc_versions = {
        dv.id: dv for dv in (await db.execute(select(DocumentVersion))).scalars().all()
    }
    dv_lineage_errors = {
        dv_id: {
            "expected": expected_prev,
            "actual": doc_versions[dv_id].supersedes_version_id if dv_id in doc_versions else None,
        }
        for dv_id, expected_prev in _EXPECTED_DV_LINEAGE.items()
        if dv_id not in doc_versions or doc_versions[dv_id].supersedes_version_id != expected_prev
    }
    if dv_lineage_errors:
        raise RuntimeError(f"DocumentVersion supersedes lineage failed: {dv_lineage_errors}")

    all_pvs = list(policy_versions.values())
    pvs_by_dv_id: dict[str, list[str]] = {}
    for pv in all_pvs:
        pvs_by_dv_id.setdefault(pv.document_version_id, []).append(pv.id)
    uncovered_dvs = sorted(dv_id for dv_id in doc_versions if dv_id not in pvs_by_dv_id)
    duplicate_pv_dvs = sorted(
        (dv_id, sorted(pv_ids))
        for dv_id, pv_ids in pvs_by_dv_id.items()
        if len(pv_ids) != 1
    )
    if uncovered_dvs or duplicate_pv_dvs:
        raise RuntimeError(
            "DocumentVersion/PolicyVersion 1:1 coverage check failed: "
            f"uncovered_dvs={uncovered_dvs}, duplicate_pv_dvs={duplicate_pv_dvs}"
        )

    represented_statuses = {pv.status for pv in all_pvs}
    expected_knw03_statuses = {st.value for st in KNW03_LIFECYCLE_STATUSES}
    missing_knw03_statuses = sorted(expected_knw03_statuses - represented_statuses)
    if missing_knw03_statuses:
        raise RuntimeError(
            "PolicyVersion 7-state KNW 03 coverage check failed: "
            f"missing_statuses={missing_knw03_statuses}"
        )

    pv_lineage_errors = []
    for policy_id, doc_id in (
        ("POL-001", "DOC-001"),
        ("POL-002", "DOC-002"),
        ("POL-003", "DOC-003"),
    ):
        compact = doc_id.replace("-", "")
        sup_pvs = [
            pv
            for pv in all_pvs
            if pv.policy_id == policy_id
            and pv.status == PolicyLifecycleStatus.SUPERSEDED.value
            and pv.document_version_id == f"{doc_id}:{compact}-VER-000"
        ]
        eff_pvs = [
            pv
            for pv in all_pvs
            if pv.policy_id == policy_id
            and pv.status == PolicyLifecycleStatus.EFFECTIVE.value
            and pv.document_version_id == f"{doc_id}:VER-001"
        ]
        sched_pvs = [
            pv
            for pv in all_pvs
            if pv.policy_id == policy_id
            and pv.status == PolicyLifecycleStatus.SCHEDULED.value
            and pv.document_version_id == f"{doc_id}:{compact}-VER-002"
        ]
        if (
            len(sup_pvs) != 1
            or len(eff_pvs) != 1
            or len(sched_pvs) != 1
            or eff_pvs[0].supersedes_version_id != sup_pvs[0].id
            or sched_pvs[0].supersedes_version_id != eff_pvs[0].id
        ):
            pv_lineage_errors.append(
                {
                    "policy_id": policy_id,
                    "sup_ids": [pv.id for pv in sup_pvs],
                    "eff_supersedes": [pv.supersedes_version_id for pv in eff_pvs],
                    "sched_supersedes": [pv.supersedes_version_id for pv in sched_pvs],
                }
            )
    if pv_lineage_errors:
        raise RuntimeError(f"PolicyVersion supersedes lineage failed: {pv_lineage_errors}")

    withdrawn_passages = (
        await db.execute(
            select(Passage).where(
                Passage.status == PolicyLifecycleStatus.WITHDRAWN.value,
                Passage.is_tombstoned.is_(False),
            )
        )
    ).scalars().all()
    if {p.id for p in withdrawn_passages} != _EXPECTED_WITHDRAWN_PASSAGES or any(
        p.withdrawn_at is None or not (p.withdrawn_by or "").strip() for p in withdrawn_passages
    ):
        raise RuntimeError(
            f"Withdrawn Passage metadata verification failed: {[p.id for p in withdrawn_passages]}"
        )

    withdrawn_fields = [
        cf for cf in critical_fields if cf.status == PolicyLifecycleStatus.WITHDRAWN.value
    ]
    if {cf.id for cf in withdrawn_fields} != _EXPECTED_WITHDRAWN_FIELDS or any(
        cf.withdrawn_at is None or not (cf.withdrawn_by or "").strip() for cf in withdrawn_fields
    ):
        raise RuntimeError(
            f"Withdrawn CriticalField metadata verification failed: "
            f"{[cf.id for cf in withdrawn_fields]}"
        )

    unresolved_qrows = (
        await db.execute(select(QuarantineRow).where(QuarantineRow.resolved.is_(False)))
    ).scalars().all()
    unresolved_ids = {row.record_id for row in unresolved_qrows}
    if len(unresolved_qrows) != 3 or unresolved_ids != _EXPECTED_UNRESOLVED_QUARANTINE:
        raise RuntimeError(
            f"Unresolved QuarantineRow verification failed: count={len(unresolved_qrows)}, "
            f"record_ids={sorted(str(rid) for rid in unresolved_ids)}"
        )

    return {
        "critical_fields_checked": len(critical_fields),
        "policy_version_mismatches": 0,
        "policy_versions_total": len(all_pvs),
        "document_versions_covered": len(doc_versions),
        "knw03_statuses_represented": sorted(represented_statuses & expected_knw03_statuses),
        "documents_verified": len(_EXPECTED_DOC_POLICY_FAMILIES),
        "policies_linked": len(_EXPECTED_POLICY_FAMILIES),
        "authority_entries_total": len(auth_entries),
        "dv_lineage_verified": len(_EXPECTED_DV_LINEAGE),
        "pv_lineage_verified": len(_EXPECTED_POLICY_FAMILIES),
        "withdrawn_passages_verified": len(withdrawn_passages),
        "withdrawn_fields_verified": len(withdrawn_fields),
        "unresolved_quarantine_rows": len(unresolved_qrows),
    }


def _parse_args() -> argparse.Namespace:
    default_prefix = f"ckpa185-g1-full-{datetime.now(VN_TZ).strftime('%Y%m%dT%H%M%S')}"
    parser = argparse.ArgumentParser(
        description="Seed authority_matrix and import the full G1 policy corpus."
    )
    parser.add_argument(
        "--clean-residue",
        action="store_true",
        help="Remove known synthetic test residue (DOC-CC8531206E-* / POL-CC8531206E-*) first.",
    )
    parser.add_argument(
        "--idempotency-prefix",
        default=default_prefix,
        help="Idempotency key prefix for the passages and critical_fields batches.",
    )
    parser.add_argument(
        "--submitted-by",
        default="s1-hoang-tien",
        help="Actor identifier recorded as submitted_by on the import batches.",
    )
    return parser.parse_args()


async def main() -> None:
    args = _parse_args()
    manifest_bytes = (FULL_DIR / "Source_URI_And_Checksum_Manifest_G1_Full.csv").read_bytes()
    service = IngestionService()

    summary: dict[str, object] = {
        "idempotency_prefix": args.idempotency_prefix,
        "submitted_by": args.submitted_by,
    }
    async with AsyncSessionLocal() as db:
        if args.clean_residue:
            summary["residue_cleaned"] = await _clean_known_test_residue(db)

        summary["authority_seed"] = await seed_baseline_authority_matrix_async(db)

        artifacts = (
            ("passages", "Policy_Corpus_G1_Full.csv", 96, 93, 3),
            ("critical_fields", "Critical_Fields_G1_Full.csv", 40, 40, 0),
        )
        batches: dict[str, object] = {}
        for source_type, filename, expected, expected_accepted, expected_quarantined in artifacts:
            report = await service.import_csv_bytes(
                db,
                (FULL_DIR / filename).read_bytes(),
                source_type=source_type,
                batch_type=BatchType.FULL_SNAPSHOT,
                expected_rows=expected,
                manifest_bytes=manifest_bytes,
                idempotency_key=f"{args.idempotency_prefix}-{source_type.replace('_', '-')}",
                submitted_by=args.submitted_by,
            )
            if report.rejected_rows:
                raise RuntimeError(
                    f"{source_type} import rejected {report.rejected_rows} row(s): "
                    f"{[issue.reason_code for issue in report.quarantine_issues]}"
                )
            if (
                report.expected_rows != expected
                or report.accepted_rows != expected_accepted
                or report.quarantined_rows != expected_quarantined
                or report.imported_rows < report.accepted_rows
            ):
                raise RuntimeError(
                    f"{source_type} failed reconciliation: expected={expected}, "
                    f"accepted={report.accepted_rows}, quarantined={report.quarantined_rows}, "
                    f"imported={report.imported_rows}."
                )
            batches[source_type] = {
                "batch_id": report.batch_id,
                "expected_rows": report.expected_rows,
                "accepted_rows": report.accepted_rows,
                "quarantined_rows": report.quarantined_rows,
                "imported_rows": report.imported_rows,
            }
        summary["batches"] = batches
        summary["integrity"] = await _verify_db_integrity(db)

    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
