"""CKPA-185 regression contracts for G1 ingestion, PolicyVersion integrity, and authority matrix."""

import csv
import hashlib
import io
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.knowledge.ingestion.models import (
    ImportBatch,
    ImportManifest,
    ImportRecord,
    QuarantineRow,
)
from src.modules.knowledge.ingestion.schemas import CsvValidationReport
from src.modules.knowledge.ingestion.service import (
    MANIFEST_CSV_COLUMNS,
    PASSAGES_CSV_COLUMNS,
    IngestionService,
)
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.policy.admin.service import AdminService
from src.modules.policy.baseline_authority import (
    get_baseline_authority_entries_seed,
    seed_baseline_authority_matrix_async,
)
from src.modules.policy.models import (
    AuthorityEntry,
    CriticalField,
    Policy,
    PolicyLifecycleEvent,
    PolicyVersion,
)
from src.modules.policy.schemas import AuthorityEntryResponse
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.enums import (
    AuthorityTier,
    BatchType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FAMILY1_DIR = REPO_ROOT / "data" / "g1" / "family1"
FULL_DIR = REPO_ROOT / "data" / "g1" / "full"

INGESTION_SERVICE = IngestionService()
POLICY_SERVICE = PolicyService()

_INTEGRITY_TABLES = [
    ImportBatch.__table__,
    ImportManifest.__table__,
    ImportRecord.__table__,
    QuarantineRow.__table__,
    AuthorityEntry.__table__,
    Policy.__table__,
    PolicyVersion.__table__,
    CriticalField.__table__,
    PolicyLifecycleEvent.__table__,
    Document.__table__,
    DocumentVersion.__table__,
    Passage.__table__,
    AnswerPackageRecord.__table__,
    AnswerCitationRecord.__table__,
    ChangeImpactReport.__table__,
]

_EXPECTED_POL002_READER_FIELD_IDS = frozenset(
    {
        "CF-005",
        "CF-006",
        "CF-007",
        "CF-008",
        "CF-023",
        "CF-024",
        "CF-025",
        "CF-026",
        "CF-031",
    }
)
_EXPECTED_POL002_OWNER_FIELD_IDS = _EXPECTED_POL002_READER_FIELD_IDS | {"CF-027"}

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


class _AsyncSessionAdapter:
    """Expose the async DB session contract over an isolated SQLite Session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)

    async def scalar(self, statement):
        return self.session.scalar(statement)

    async def scalars(self, statement):
        return self.session.scalars(statement)

    async def get(self, entity, identity):
        return self.session.get(entity, identity)

    def add(self, entity) -> None:
        self.session.add(entity)

    def add_all(self, entities) -> None:
        self.session.add_all(entities)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


@contextmanager
def _isolated_sqlite_db() -> Iterator[tuple[Session, _AsyncSessionAdapter]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=_INTEGRITY_TABLES)
    try:
        with Session(engine) as session:
            yield session, _AsyncSessionAdapter(session)
    finally:
        engine.dispose()


def _reader_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="r1",
        email="r1@songnhat.vn",
        roles=frozenset({UserRole.READER}),
    )


def _policy_owner_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="o1",
        email="o1@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
    )


async def _import_family1(
    db: _AsyncSessionAdapter,
    *,
    batch_timestamp: datetime,
    key_prefix: str,
) -> tuple[CsvValidationReport, CsvValidationReport]:
    manifest_bytes = (FAMILY1_DIR / "Source_URI_And_Checksum_Manifest_Family1.csv").read_bytes()
    passage_report = await INGESTION_SERVICE.import_csv_bytes(
        db,
        (FAMILY1_DIR / "Policy_Corpus_Family1.csv").read_bytes(),
        source_type="passages",
        batch_type=BatchType.FULL_SNAPSHOT,
        expected_rows=40,
        manifest_bytes=manifest_bytes,
        idempotency_key=f"{key_prefix}-family1-passages",
        submitted_by="steward-ckpa185",
        batch_timestamp=batch_timestamp,
    )
    cf_report = await INGESTION_SERVICE.import_csv_bytes(
        db,
        (FAMILY1_DIR / "Critical_Fields_Family1.csv").read_bytes(),
        source_type="critical_fields",
        batch_type=BatchType.FULL_SNAPSHOT,
        expected_rows=16,
        manifest_bytes=manifest_bytes,
        idempotency_key=f"{key_prefix}-family1-critical-fields",
        submitted_by="steward-ckpa185",
        batch_timestamp=batch_timestamp,
    )
    assert (passage_report.expected_rows, passage_report.accepted_rows) == (40, 39)
    assert passage_report.quarantined_rows == 1
    assert (cf_report.expected_rows, cf_report.accepted_rows, cf_report.quarantined_rows) == (
        16,
        16,
        0,
    )
    return passage_report, cf_report


async def _import_full(
    db: _AsyncSessionAdapter,
    *,
    batch_timestamp: datetime,
    key_prefix: str,
) -> tuple[CsvValidationReport, CsvValidationReport]:
    manifest_bytes = (FULL_DIR / "Source_URI_And_Checksum_Manifest_G1_Full.csv").read_bytes()
    passage_report = await INGESTION_SERVICE.import_csv_bytes(
        db,
        (FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes(),
        source_type="passages",
        batch_type=BatchType.FULL_SNAPSHOT,
        expected_rows=96,
        manifest_bytes=manifest_bytes,
        idempotency_key=f"{key_prefix}-full-passages",
        submitted_by="steward-ckpa185",
        batch_timestamp=batch_timestamp,
    )
    cf_report = await INGESTION_SERVICE.import_csv_bytes(
        db,
        (FULL_DIR / "Critical_Fields_G1_Full.csv").read_bytes(),
        source_type="critical_fields",
        batch_type=BatchType.FULL_SNAPSHOT,
        expected_rows=40,
        manifest_bytes=manifest_bytes,
        idempotency_key=f"{key_prefix}-full-critical-fields",
        submitted_by="steward-ckpa185",
        batch_timestamp=batch_timestamp,
    )
    assert (passage_report.expected_rows, passage_report.accepted_rows) == (96, 93)
    assert passage_report.quarantined_rows == 3
    assert (cf_report.expected_rows, cf_report.accepted_rows, cf_report.quarantined_rows) == (
        40,
        40,
        0,
    )
    return passage_report, cf_report


def _assert_critical_fields_aligned_with_policy_versions(
    session: Session,
    *,
    expected_count: int = 40,
) -> dict[str, PolicyVersion]:
    critical_fields = session.scalars(select(CriticalField)).all()
    policy_versions = {pv.id: pv for pv in session.scalars(select(PolicyVersion)).all()}
    assert len(critical_fields) == expected_count

    mismatches: list[tuple[str, str, tuple[str, str, str], tuple[str, str, str] | None]] = []
    for cf in critical_fields:
        pv = policy_versions.get(cf.policy_version_id)
        cf_tuple = (cf.policy_id, cf.document_version_id, cf.status)
        pv_tuple = (pv.policy_id, pv.document_version_id, pv.status) if pv is not None else None
        if pv_tuple != cf_tuple:
            mismatches.append((cf.id, cf.policy_version_id, cf_tuple, pv_tuple))

    assert mismatches == [], f"CriticalField/PolicyVersion mismatches detected: {mismatches}"
    return policy_versions


def _assert_policies_linked_to_policy_tier_authority(session: Session) -> None:
    for policy_id, expected_family in _EXPECTED_POLICY_FAMILIES.items():
        policy = session.get(Policy, policy_id)
        assert policy is not None, f"Expected Policy {policy_id} to exist"
        assert policy.authority_entry_id is not None, (
            f"Expected Policy {policy_id} to have non-null authority_entry_id"
        )
        entry = session.get(AuthorityEntry, policy.authority_entry_id)
        assert entry is not None, (
            f"AuthorityEntry {policy.authority_entry_id!r} for {policy_id} not found"
        )
        assert entry.authority_tier == AuthorityTier.POLICY.value
        assert entry.policy_family == expected_family


@pytest.mark.asyncio
async def test_full_g1_import_prevents_policy_version_id_collision_and_restores_pol002_fields() -> (
    None
):
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-full-only",
        )

        pv_by_id = _assert_critical_fields_aligned_with_policy_versions(session, expected_count=40)

        pol002_effective_pvs = [
            pv
            for pv in pv_by_id.values()
            if pv.policy_id == "POL-002"
            and pv.status == PolicyLifecycleStatus.EFFECTIVE.value
            and pv.document_version_id == "DOC-002:VER-001"
        ]
        assert len(pol002_effective_pvs) == 1
        pol002_eff_pv = pol002_effective_pvs[0]

        pv1 = session.get(PolicyVersion, "PV-001")
        pv3 = session.get(PolicyVersion, "PV-003")
        assert pv1 is not None
        assert (pv1.policy_id, pv1.status) == ("POL-001", PolicyLifecycleStatus.EFFECTIVE.value)
        assert pv3 is not None
        assert (pv3.policy_id, pv3.status) == ("POL-003", PolicyLifecycleStatus.EFFECTIVE.value)

        reader = _reader_user()
        owner = _policy_owner_user()

        reader_candidates, reader_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db,
            reader,
            ["DOC-002:VER-001"],
        )
        assert any(
            c.policy_id == "POL-002"
            and c.version_id == "DOC-002:VER-001"
            and c.status == PolicyLifecycleStatus.EFFECTIVE
            for c in reader_candidates
        )
        assert len(reader_fields) == 9
        assert {cf.field_id for cf in reader_fields} == _EXPECTED_POL002_READER_FIELD_IDS
        assert all(
            cf.policy_id == "POL-002" and cf.status == PolicyLifecycleStatus.EFFECTIVE
            for cf in reader_fields
        )

        _, owner_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db,
            owner,
            ["DOC-002:VER-001"],
        )
        assert len(owner_fields) == 10
        assert {cf.field_id for cf in owner_fields} == _EXPECTED_POL002_OWNER_FIELD_IDS
        assert "CF-027" in {cf.field_id for cf in owner_fields}

        listed_reader_fields = await POLICY_SERVICE.list_critical_fields(
            db,
            reader,
            pol002_eff_pv.id,
        )
        assert len(listed_reader_fields) == 9
        assert {cf.field_id for cf in listed_reader_fields} == _EXPECTED_POL002_READER_FIELD_IDS

        sched_candidates, sched_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db,
            owner,
            ["DOC-001:DOC001-VER-002"],
        )
        assert {cf.field_id for cf in sched_fields} == {"CF-019", "CF-020"}
        assert all(
            cf.policy_id == "POL-001" and cf.status == PolicyLifecycleStatus.SCHEDULED
            for cf in sched_fields
        )
        assert all(c.policy_id != "POL-002" for c in sched_candidates)


@pytest.mark.asyncio
async def test_sequential_family1_then_full_import_preserves_pol002_and_dedupes_quarantine() -> (
    None
):
    t1 = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)

    with _isolated_sqlite_db() as (session, db):
        f1_passages, _ = await _import_family1(
            db,
            batch_timestamp=t1,
            key_prefix="ckpa185-seq",
        )
        full_passages, _ = await _import_full(
            db,
            batch_timestamp=t2,
            key_prefix="ckpa185-seq",
        )

        pv_by_id = _assert_critical_fields_aligned_with_policy_versions(session, expected_count=40)

        pol002_effective_pvs = [
            pv
            for pv in pv_by_id.values()
            if pv.policy_id == "POL-002"
            and pv.status == PolicyLifecycleStatus.EFFECTIVE.value
            and pv.document_version_id == "DOC-002:VER-001"
        ]
        assert len(pol002_effective_pvs) == 1

        reader = _reader_user()
        reader_candidates, reader_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db,
            reader,
            ["DOC-002:VER-001"],
        )
        assert any(c.policy_id == "POL-002" for c in reader_candidates)
        assert len(reader_fields) == 9
        assert {cf.field_id for cf in reader_fields} == _EXPECTED_POL002_READER_FIELD_IDS

        unresolved_rows = session.scalars(
            select(QuarantineRow).where(QuarantineRow.resolved.is_(False))
        ).all()
        assert len(unresolved_rows) == 3
        assert {row.record_id for row in unresolved_rows} == {"PAS-040", "PAS-066", "PAS-082"}
        assert all(row.batch_id == full_passages.batch_id for row in unresolved_rows)

        unresolved_items = await INGESTION_SERVICE.list_quarantine(db, unresolved_only=True)
        assert len(unresolved_items) == 3
        assert {item.record_id for item in unresolved_items} == {"PAS-040", "PAS-066", "PAS-082"}

        family1_pas040 = session.scalars(
            select(QuarantineRow).where(
                QuarantineRow.batch_id == f1_passages.batch_id,
                QuarantineRow.record_id == "PAS-040",
            )
        ).one()
        assert family1_pas040.resolved is True


@pytest.mark.asyncio
async def test_full_g1_import_infers_correct_policy_family_for_all_11_docs_and_repairs_stale() -> (
    None
):
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-family-infer",
        )

        docs = {doc.id: doc for doc in session.scalars(select(Document)).all()}
        assert set(_EXPECTED_DOC_POLICY_FAMILIES).issubset(docs.keys())
        actual_families = {
            doc_id: docs[doc_id].policy_family for doc_id in _EXPECTED_DOC_POLICY_FAMILIES
        }
        assert actual_families == _EXPECTED_DOC_POLICY_FAMILIES

    # Repair path: pre-insert stale wrong policy_family for DOC-005 and DOC-008, then re-import.
    with _isolated_sqlite_db() as (session, db):
        session.add_all(
            [
                Document(
                    id="DOC-005",
                    title="SOP Xác minh & Cập nhật Hồ sơ KH CRM",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    owner="CRM Data Governance Owner (CRM Manager)",
                    source_ref="POL-002 / SOP-CRM-KH-01_v1.0.docx (SOP-KH-01)",
                ),
                Document(
                    id="DOC-008",
                    title="[Phụ lục DPA Hợp đồng B2B] Điều khoản xóa dữ liệu",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    owner="CRM Data Governance Owner (CRM Manager)",
                    source_ref="POL-002 / DPA-B2B-SYN-2026_v1.0.docx (DPA-03-02)",
                ),
            ]
        )
        session.commit()

        manifest_bytes = (FULL_DIR / "Source_URI_And_Checksum_Manifest_G1_Full.csv").read_bytes()
        await INGESTION_SERVICE.import_csv_bytes(
            db,
            (FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes(),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=96,
            manifest_bytes=manifest_bytes,
            idempotency_key="ckpa185-family-repair-passages",
            submitted_by="steward-ckpa185",
            batch_timestamp=datetime(2026, 11, 24, 11, 0, tzinfo=UTC),
        )

        doc5 = session.get(Document, "DOC-005")
        doc8 = session.get(Document, "DOC-008")
        assert doc5 is not None
        assert doc8 is not None
        assert doc5.policy_family == PolicyFamily.CUSTOMER_INFO_HANDLING.value
        assert doc8.policy_family == PolicyFamily.CUSTOMER_INFO_HANDLING.value


@pytest.mark.asyncio
async def test_full_g1_import_populates_supersedes_lineage_and_withdrawn_metadata() -> None:
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-lineage-wd",
        )

        expected_dv_lineage = {
            "DOC-001:VER-001": "DOC-001:DOC001-VER-000",
            "DOC-002:VER-001": "DOC-002:DOC002-VER-000",
            "DOC-003:VER-001": "DOC-003:DOC003-VER-000",
        }
        for dv_id, expected_supersedes in expected_dv_lineage.items():
            dv = session.get(DocumentVersion, dv_id)
            assert dv is not None, f"DocumentVersion {dv_id} not found"
            assert dv.supersedes_version_id == expected_supersedes

        all_pvs = session.scalars(select(PolicyVersion)).all()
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
            assert len(sup_pvs) == 1, f"Expected 1 superseded PolicyVersion for {policy_id}"
            assert len(eff_pvs) == 1, f"Expected 1 effective PolicyVersion for {policy_id}"
            assert len(sched_pvs) == 1, f"Expected 1 scheduled PolicyVersion for {policy_id}"

            assert eff_pvs[0].supersedes_version_id == sup_pvs[0].id
            assert sched_pvs[0].supersedes_version_id == eff_pvs[0].id

        withdrawn_passages = session.scalars(
            select(Passage).where(Passage.status == PolicyLifecycleStatus.WITHDRAWN.value)
        ).all()
        assert len(withdrawn_passages) == 3
        assert {p.id for p in withdrawn_passages} == {"PAS-049", "PAS-069", "PAS-087"}
        for passage in withdrawn_passages:
            assert passage.withdrawn_at is not None, f"{passage.id} missing withdrawn_at"
            assert isinstance(passage.withdrawn_by, str) and passage.withdrawn_by.strip(), (
                f"{passage.id} missing withdrawn_by"
            )

        withdrawn_fields = session.scalars(
            select(CriticalField).where(
                CriticalField.status == PolicyLifecycleStatus.WITHDRAWN.value
            )
        ).all()
        assert len(withdrawn_fields) == 2
        assert {cf.id for cf in withdrawn_fields} == {"CF-022", "CF-030"}
        for cf in withdrawn_fields:
            assert cf.withdrawn_at is not None, f"{cf.id} missing withdrawn_at"
            assert isinstance(cf.withdrawn_by, str) and cf.withdrawn_by.strip(), (
                f"{cf.id} missing withdrawn_by"
            )


@pytest.mark.asyncio
async def test_baseline_authority_matrix_seed_is_idempotent_and_links_policies() -> None:
    seed_specs = get_baseline_authority_entries_seed()
    assert len(seed_specs) == 15

    expected_pairs = {(tier, family) for tier in AuthorityTier for family in PolicyFamily}

    # Path 1: Seed authority matrix first, re-run idempotently, then import Full G1 corpus.
    with _isolated_sqlite_db() as (session, db):
        first_result = await seed_baseline_authority_matrix_async(db)
        assert first_result["entries_inserted"] == 15
        assert session.scalar(select(func.count()).select_from(AuthorityEntry)) == 15

        listed = await POLICY_SERVICE.list_authority_entries(db)
        assert len(listed) == 15
        assert all(isinstance(item, AuthorityEntryResponse) for item in listed)
        assert {(item.authority_tier, item.policy_family) for item in listed} == expected_pairs

        second_result = await seed_baseline_authority_matrix_async(db)
        assert second_result["entries_inserted"] == 0
        assert session.scalar(select(func.count()).select_from(AuthorityEntry)) == 15

        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-auth-seed-first",
        )
        _assert_policies_linked_to_policy_tier_authority(session)

    # Path 2: Reverse order — import Full G1 corpus first, then run baseline authority seed.
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 11, 0, tzinfo=UTC),
            key_prefix="ckpa185-auth-import-first",
        )
        seed_after_import = await seed_baseline_authority_matrix_async(db)
        assert seed_after_import["entries_inserted"] == 15
        assert session.scalar(select(func.count()).select_from(AuthorityEntry)) == 15

        _assert_policies_linked_to_policy_tier_authority(session)

        idempotent_rerun = await seed_baseline_authority_matrix_async(db)
        assert idempotent_rerun["entries_inserted"] == 0
        _assert_policies_linked_to_policy_tier_authority(session)


def _read_csv_rows(raw_bytes: bytes) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(raw_bytes.decode("utf-8-sig")))
    return list(reader)


def _serialize_csv_rows(headers: tuple[str, ...], rows: list[dict[str, str]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def _passage_manifest_for(rows: list[dict[str, str]]) -> bytes:
    checksum_fields = (
        "passage_id",
        "document_id",
        "document_version_id",
        "clause_ref",
        "content",
        "scope",
        "status",
    )
    manifest_rows = []
    for row in rows:
        canonical = "|".join(row.get(key, "") for key in checksum_fields)
        manifest_rows.append(
            {
                "record_type": "passage",
                "record_id": row["passage_id"],
                "sha256_checksum": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                **{
                    column: ""
                    for column in MANIFEST_CSV_COLUMNS
                    if column not in {"record_type", "record_id", "sha256_checksum"}
                },
            }
        )
    return _serialize_csv_rows(MANIFEST_CSV_COLUMNS, manifest_rows)


class _NoOpCachePurger:
    """In-memory CachePurgePort stub avoiding Redis dependency in unit tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def purge_policy_caches(
        self, policy_version_id: str, document_version_id: str
    ) -> int:
        self.calls.append((policy_version_id, document_version_id))
        return 0


@pytest.mark.asyncio
async def test_corrupted_live_db_state_self_heals_on_full_reimport() -> None:
    t1 = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=2)
    eff_ts = datetime(2026, 11, 6, 2, 0, tzinfo=UTC)
    old_ts = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
    sched_ts = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    wd_from = datetime(2026, 9, 1, 2, 0, tzinfo=UTC)
    wd_to = datetime(2026, 10, 15, 7, 0, tzinfo=UTC)
    prior_batch_id = "BATCH-PRE-CKPA185-CORRUPTED"

    with _isolated_sqlite_db() as (session, db):
        # Pre-populate exact pre-CKPA-185 live DB corruption state.
        session.add_all(
            [
                Document(
                    id="DOC-001",
                    title="Chính sách Báo giá",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    owner="Commercial Policy Owner (Sales Director)",
                    source_ref="POL-001 / POL-CRM-01_v1.0.docx",
                ),
                Document(
                    id="DOC-002",
                    title="Chính sách Xử lý Thông tin Khách hàng CRM",
                    policy_family=PolicyFamily.CUSTOMER_INFO_HANDLING.value,
                    owner="CRM Data Governance Owner (CRM Manager)",
                    source_ref="POL-002 / POL-CRM-03_v1.0.docx",
                ),
                Document(
                    id="DOC-003",
                    title="Chính sách Tiếp nhận & Định tuyến Bảo hành",
                    policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                    owner="Warranty Policy Owner (Service Director)",
                    source_ref="POL-003 / POL-CRM-02_v1.0.docx",
                ),
                Document(
                    id="DOC-005",
                    title="SOP Xác minh & Cập nhật Hồ sơ KH CRM",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    owner="CRM Data Governance Owner (CRM Manager)",
                    source_ref="POL-002 / SOP-CRM-KH-01_v1.0.docx (SOP-KH-01)",
                ),
                Document(
                    id="DOC-008",
                    title="[Phụ lục DPA Hợp đồng B2B]",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    owner="CRM Data Governance Owner (CRM Manager)",
                    source_ref="POL-002 / DPA-B2B-SYN-2026_v1.0.docx (DPA-03-02)",
                ),
            ]
        )
        session.add_all(
            [
                DocumentVersion(
                    id="DOC-001:DOC001-VER-000",
                    document_id="DOC-001",
                    recorded_at=old_ts,
                    effective_from=old_ts,
                    effective_to=eff_ts,
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    supersedes_version_id=None,
                ),
                DocumentVersion(
                    id="DOC-001:VER-001",
                    document_id="DOC-001",
                    recorded_at=eff_ts,
                    effective_from=eff_ts,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    supersedes_version_id="DOC-001:DOC001-VER-000",
                ),
                DocumentVersion(
                    id="DOC-001:DOC001-VER-002",
                    document_id="DOC-001",
                    recorded_at=eff_ts,
                    effective_from=sched_ts,
                    status=PolicyLifecycleStatus.SCHEDULED.value,
                    supersedes_version_id="DOC-001:VER-001",
                ),
                DocumentVersion(
                    id="DOC-001:DOC001-VER-001-WD",
                    document_id="DOC-001",
                    recorded_at=wd_from,
                    effective_from=wd_from,
                    effective_to=wd_to,
                    status=PolicyLifecycleStatus.WITHDRAWN.value,
                    supersedes_version_id=None,
                ),
                DocumentVersion(
                    id="DOC-002:DOC002-VER-000",
                    document_id="DOC-002",
                    recorded_at=old_ts,
                    effective_from=old_ts,
                    effective_to=eff_ts,
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    supersedes_version_id=None,
                ),
                DocumentVersion(
                    id="DOC-002:VER-001",
                    document_id="DOC-002",
                    recorded_at=eff_ts,
                    effective_from=eff_ts,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    supersedes_version_id=None,
                ),
                DocumentVersion(
                    id="DOC-003:DOC003-VER-000",
                    document_id="DOC-003",
                    recorded_at=old_ts,
                    effective_from=old_ts,
                    effective_to=eff_ts,
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    supersedes_version_id=None,
                ),
                DocumentVersion(
                    id="DOC-003:VER-001",
                    document_id="DOC-003",
                    recorded_at=eff_ts,
                    effective_from=eff_ts,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    supersedes_version_id=None,
                ),
            ]
        )
        session.add_all(
            [
                Policy(
                    id="POL-001",
                    title="POL-001",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    authority_entry_id=None,
                ),
                Policy(
                    id="POL-002",
                    title="POL-002",
                    policy_family=PolicyFamily.CUSTOMER_INFO_HANDLING.value,
                    authority_entry_id=None,
                ),
                Policy(
                    id="POL-003",
                    title="POL-003",
                    policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                    authority_entry_id=None,
                ),
            ]
        )
        session.add_all(
            [
                PolicyVersion(
                    id="PV-002",
                    policy_id="POL-001",
                    document_version_id="DOC-001:DOC001-VER-002",
                    scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:large_order_or_high_discount",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.SCHEDULED.value,
                    effective_from=sched_ts,
                    recorded_at=eff_ts,
                    supersedes_version_id=None,
                    owner="Commercial Policy Owner (Sales Director)",
                ),
                PolicyVersion(
                    id="PV-000",
                    policy_id="POL-001",
                    document_version_id="DOC-001:DOC001-VER-000",
                    scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    effective_from=old_ts,
                    effective_to=eff_ts,
                    recorded_at=old_ts,
                    supersedes_version_id=None,
                    owner="Commercial Policy Owner (Sales Director)",
                ),
                PolicyVersion(
                    id="PV-001-WD",
                    policy_id="POL-001",
                    document_version_id="DOC-001:DOC001-VER-001-WD",
                    scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:promo_discount",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.WITHDRAWN.value,
                    effective_from=wd_from,
                    effective_to=wd_to,
                    recorded_at=wd_from,
                    supersedes_version_id=None,
                    owner="Commercial Policy Owner (Sales Director)",
                ),
            ]
        )
        session.add_all(
            [
                CriticalField(
                    id="CF-005",
                    policy_id="POL-002",
                    policy_version_id="PV-002",
                    document_version_id="DOC-002:VER-001",
                    field_name="Corrupted CF-005 on POL-001 PV-002",
                    field_type="duration",
                    operator="<=",
                    value="2",
                    unit="giờ làm việc",
                    approval_role="CRM Staff (reader)",
                    source_clause="Điều 1.4–1.5",
                    scope="company:SN;branch:all;role:crm;customer_group:b2b;product:all;transaction_scope:contact_update",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    last_batch_timestamp=t1,
                ),
                CriticalField(
                    id="CF-028",
                    policy_id="POL-002",
                    policy_version_id="PV-000",
                    document_version_id="DOC-002:DOC002-VER-000",
                    field_name="Corrupted CF-028 on POL-001 PV-000",
                    field_type="currency",
                    operator="<",
                    value="300000000",
                    unit="VND",
                    currency="VND",
                    approval_role="CRM Staff (reader)",
                    source_clause="Điều 2.1 v0.9",
                    scope="company:SN;branch:all;role:crm;customer_group:b2b;product:all;transaction_scope:legal_update_under_500m",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    last_batch_timestamp=t1,
                ),
                CriticalField(
                    id="CF-036",
                    policy_id="POL-003",
                    policy_version_id="PV-000",
                    document_version_id="DOC-003:DOC003-VER-000",
                    field_name="Corrupted CF-036 on POL-001 PV-000",
                    field_type="number",
                    operator="<=",
                    value="22",
                    unit="kW",
                    approval_role="Internal Tech Lead",
                    source_clause="Điều 2.1 v0.9",
                    scope="company:SN;branch:all;role:cskh;customer_group:b2b;product:industrial;transaction_scope:tier1_internal_routing",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.SUPERSEDED.value,
                    last_batch_timestamp=t1,
                ),
                CriticalField(
                    id="CF-022",
                    policy_id="POL-001",
                    policy_version_id="PV-001-WD",
                    document_version_id="DOC-001:DOC001-VER-001-WD",
                    field_name="Withdrawn without metadata",
                    field_type="number",
                    operator="<=",
                    value="8",
                    unit="%",
                    approval_role="Sales Staff (reader)",
                    source_clause="PAS-049",
                    scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:promo_discount",
                    audience="reader,policy_owner,steward,administrator",
                    status=PolicyLifecycleStatus.WITHDRAWN.value,
                    withdrawn_at=None,
                    withdrawn_by=None,
                    last_batch_timestamp=t1,
                ),
            ]
        )
        session.add(
            Passage(
                id="PAS-049",
                document_id="DOC-001",
                document_version_id="DOC-001:DOC001-VER-001-WD",
                title="[Đã thu hồi - Withdrawn] Chương trình khuyến mãi",
                content="Withdrawn passage lacking metadata",
                source_ref="POL-001 / POL-CRM-01_promo_withdrawn.docx",
                page_number=1,
                clause_ref="Thông báo khuyến mãi (Đã thu hồi)",
                language="vi",
                scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:promo_discount",
                audience="reader,policy_owner,steward,administrator",
                status=PolicyLifecycleStatus.WITHDRAWN.value,
                has_essential_attachments=True,
                is_tombstoned=False,
                withdrawn_at=None,
                withdrawn_by=None,
                last_batch_timestamp=t1,
            )
        )
        session.add(
            ImportBatch(
                id=prior_batch_id,
                source_type="passages",
                batch_type=BatchType.FULL_SNAPSHOT.value,
                batch_timestamp=t1,
                idempotency_key="pre-ckpa185-corrupted-passages",
                submitted_by="legacy-import",
                status="completed",
            )
        )
        session.add(
            QuarantineRow(
                batch_id=prior_batch_id,
                row_number=41,
                record_id="PAS-040",
                reason_code="MISSING_ESSENTIAL_ATTACHMENTS",
                reason_detail="Pre-CKPA-185 unresolved quarantine row.",
                raw_payload={"passage_id": "PAS-040"},
                resolved=False,
            )
        )
        session.commit()

        # Heal: seed baseline authority matrix + re-import full G1 corpus at t2 > t1.
        await seed_baseline_authority_matrix_async(db)
        full_passages, _ = await _import_full(
            db,
            batch_timestamp=t2,
            key_prefix="ckpa185-self-heal",
        )

        pv_by_id = _assert_critical_fields_aligned_with_policy_versions(session, expected_count=40)

        pol002_eff_pv = session.get(PolicyVersion, "POL-002:PV-002")
        assert pol002_eff_pv is not None
        assert (
            pol002_eff_pv.policy_id,
            pol002_eff_pv.document_version_id,
            pol002_eff_pv.status,
        ) == ("POL-002", "DOC-002:VER-001", PolicyLifecycleStatus.EFFECTIVE.value)

        reader = _reader_user()
        owner = _policy_owner_user()
        _, reader_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db, reader, ["DOC-002:VER-001"]
        )
        _, owner_fields = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db, owner, ["DOC-002:VER-001"]
        )
        assert len(reader_fields) == 9
        assert {cf.field_id for cf in reader_fields} == _EXPECTED_POL002_READER_FIELD_IDS
        assert len(owner_fields) == 10
        assert {cf.field_id for cf in owner_fields} == _EXPECTED_POL002_OWNER_FIELD_IDS

        docs = {doc.id: doc for doc in session.scalars(select(Document)).all()}
        assert docs["DOC-005"].policy_family == PolicyFamily.CUSTOMER_INFO_HANDLING.value
        assert docs["DOC-008"].policy_family == PolicyFamily.CUSTOMER_INFO_HANDLING.value
        assert {
            doc_id: docs[doc_id].policy_family for doc_id in _EXPECTED_DOC_POLICY_FAMILIES
        } == _EXPECTED_DOC_POLICY_FAMILIES

        for dv_id, expected_prev in (
            ("DOC-001:VER-001", "DOC-001:DOC001-VER-000"),
            ("DOC-002:VER-001", "DOC-002:DOC002-VER-000"),
            ("DOC-003:VER-001", "DOC-003:DOC003-VER-000"),
        ):
            dv = session.get(DocumentVersion, dv_id)
            assert dv is not None
            assert dv.supersedes_version_id == expected_prev

        all_pvs = list(pv_by_id.values())
        for policy_id, doc_id in (
            ("POL-001", "DOC-001"),
            ("POL-002", "DOC-002"),
            ("POL-003", "DOC-003"),
        ):
            compact = doc_id.replace("-", "")
            sup_pv = next(
                pv
                for pv in all_pvs
                if pv.policy_id == policy_id
                and pv.document_version_id == f"{doc_id}:{compact}-VER-000"
            )
            eff_pv = next(
                pv
                for pv in all_pvs
                if pv.policy_id == policy_id and pv.document_version_id == f"{doc_id}:VER-001"
            )
            sched_pv = next(
                pv
                for pv in all_pvs
                if pv.policy_id == policy_id
                and pv.document_version_id == f"{doc_id}:{compact}-VER-002"
            )
            assert eff_pv.supersedes_version_id == sup_pv.id
            assert sched_pv.supersedes_version_id == eff_pv.id

        withdrawn_passages = session.scalars(
            select(Passage).where(Passage.status == PolicyLifecycleStatus.WITHDRAWN.value)
        ).all()
        assert {p.id for p in withdrawn_passages} == {"PAS-049", "PAS-069", "PAS-087"}
        assert all(
            p.withdrawn_at is not None and (p.withdrawn_by or "").strip()
            for p in withdrawn_passages
        )

        withdrawn_fields = session.scalars(
            select(CriticalField).where(
                CriticalField.status == PolicyLifecycleStatus.WITHDRAWN.value
            )
        ).all()
        assert {cf.id for cf in withdrawn_fields} == {"CF-022", "CF-030"}
        assert all(
            cf.withdrawn_at is not None and (cf.withdrawn_by or "").strip()
            for cf in withdrawn_fields
        )

        _assert_policies_linked_to_policy_tier_authority(session)

        unresolved_rows = session.scalars(
            select(QuarantineRow).where(QuarantineRow.resolved.is_(False))
        ).all()
        assert len(unresolved_rows) == 3
        assert {row.record_id for row in unresolved_rows} == {"PAS-040", "PAS-066", "PAS-082"}
        assert all(row.batch_id == full_passages.batch_id for row in unresolved_rows)
        prior_qrow = session.scalars(
            select(QuarantineRow).where(QuarantineRow.batch_id == prior_batch_id)
        ).one()
        assert prior_qrow.resolved is True


@pytest.mark.asyncio
async def test_process_staged_batch_and_delta_deduplicate_quarantine_rows() -> None:
    full_rows = _read_csv_rows((FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes())
    rows_by_id = {row["passage_id"]: row for row in full_rows}
    t1 = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)

    # Part 1: DELTA import resolves prior QuarantineRows for re-submitted accepted &
    # re-quarantined record_ids without resolving untouched records.
    with _isolated_sqlite_db() as (session, db):
        initial_rows = [
            dict(rows_by_id["PAS-001"]),
            dict(rows_by_id["PAS-040"]),  # has_essential_attachments=false
            dict(rows_by_id["PAS-066"]),  # has_essential_attachments=false
            dict(rows_by_id["PAS-082"]),  # has_essential_attachments=false
        ]
        batch1 = await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, initial_rows),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=4,
            manifest_bytes=_passage_manifest_for(initial_rows),
            idempotency_key="ckpa185-delta-q-init",
            submitted_by="steward-ckpa185",
            batch_timestamp=t1,
        )
        assert batch1.quarantined_rows == 3

        fixed_pas040 = dict(rows_by_id["PAS-040"])
        fixed_pas040["has_essential_attachments"] = "true"
        still_broken_pas066 = dict(rows_by_id["PAS-066"])
        delta_rows = [fixed_pas040, still_broken_pas066]

        batch2 = await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, delta_rows),
            source_type="passages",
            batch_type=BatchType.DELTA,
            expected_rows=2,
            manifest_bytes=_passage_manifest_for(delta_rows),
            idempotency_key="ckpa185-delta-q-update",
            submitted_by="steward-ckpa185",
            batch_timestamp=t2,
        )
        assert (batch2.accepted_rows, batch2.quarantined_rows) == (1, 1)
        assert session.get(Passage, "PAS-040") is not None

        b1_qrows = {
            row.record_id: row
            for row in session.scalars(
                select(QuarantineRow).where(QuarantineRow.batch_id == batch1.batch_id)
            ).all()
        }
        assert b1_qrows["PAS-040"].resolved is True
        assert b1_qrows["PAS-066"].resolved is True
        assert b1_qrows["PAS-082"].resolved is False

        unresolved = session.scalars(
            select(QuarantineRow).where(QuarantineRow.resolved.is_(False))
        ).all()
        assert {(row.batch_id, row.record_id) for row in unresolved} == {
            (batch2.batch_id, "PAS-066"),
            (batch1.batch_id, "PAS-082"),
        }

    # Part 2: process_staged_batch resolves prior unresolved QuarantineRows for the same
    # source_type while preserving the current batch's own quarantine rows and other source_types.
    with _isolated_sqlite_db() as (session, db):
        prior_passage_batch = "BATCH-STAGED-PRIOR-PASSAGES"
        prior_cf_batch = "BATCH-STAGED-PRIOR-CF"
        staged_batch_id = "BATCH-STAGED-CURRENT-PASSAGES"

        session.add_all(
            [
                ImportBatch(
                    id=prior_passage_batch,
                    source_type="passages",
                    batch_type=BatchType.FULL_SNAPSHOT.value,
                    batch_timestamp=t1,
                    idempotency_key="ckpa185-staged-prior-passages",
                    submitted_by="steward-ckpa185",
                    status="completed",
                ),
                ImportBatch(
                    id=prior_cf_batch,
                    source_type="critical_fields",
                    batch_type=BatchType.FULL_SNAPSHOT.value,
                    batch_timestamp=t1,
                    idempotency_key="ckpa185-staged-prior-cf",
                    submitted_by="steward-ckpa185",
                    status="completed",
                ),
                ImportBatch(
                    id=staged_batch_id,
                    source_type="passages",
                    batch_type=BatchType.FULL_SNAPSHOT.value,
                    batch_timestamp=t2,
                    idempotency_key="ckpa185-staged-current-passages",
                    submitted_by="steward-ckpa185",
                    status="validated",
                ),
            ]
        )
        session.add(
            ImportManifest(
                batch_id=staged_batch_id,
                expected_rows=2,
                received_rows=2,
                accepted_rows=1,
                rejected_rows=0,
                quarantined_rows=1,
                summary_json={},
            )
        )
        session.add(
            ImportRecord(
                batch_id=staged_batch_id,
                source_type="passages",
                record_id="PAS-001",
                row_number=2,
                raw_payload=dict(rows_by_id["PAS-001"]),
            )
        )
        session.add_all(
            [
                QuarantineRow(
                    batch_id=prior_passage_batch,
                    row_number=41,
                    record_id="PAS-040",
                    reason_code="MISSING_ESSENTIAL_ATTACHMENTS",
                    reason_detail="Prior passage quarantine 1",
                    raw_payload={"passage_id": "PAS-040"},
                    resolved=False,
                ),
                QuarantineRow(
                    batch_id=prior_passage_batch,
                    row_number=67,
                    record_id="PAS-066",
                    reason_code="MISSING_ESSENTIAL_ATTACHMENTS",
                    reason_detail="Prior passage quarantine 2",
                    raw_payload={"passage_id": "PAS-066"},
                    resolved=False,
                ),
                QuarantineRow(
                    batch_id=prior_cf_batch,
                    row_number=2,
                    record_id="CF-999",
                    reason_code="INVALID_NUMERIC_VALUE",
                    reason_detail="Unrelated source_type quarantine row",
                    raw_payload={"field_id": "CF-999"},
                    resolved=False,
                ),
                QuarantineRow(
                    batch_id=staged_batch_id,
                    row_number=3,
                    record_id="PAS-082",
                    reason_code="MISSING_ESSENTIAL_ATTACHMENTS",
                    reason_detail="Current staged batch quarantine row",
                    raw_payload={"passage_id": "PAS-082"},
                    resolved=False,
                ),
            ]
        )
        session.commit()

        result = await INGESTION_SERVICE.process_staged_batch(
            db,
            staged_batch_id,
            max_rows=500,
            expected_source_type="passages",
            expected_batch_type=BatchType.FULL_SNAPSHOT.value,
        )
        await db.commit()

        assert result["status"] == "completed"
        assert result["processed_rows"] == 1
        assert result["quarantined_rows"] == 1

        prior_passage_qrows = session.scalars(
            select(QuarantineRow).where(QuarantineRow.batch_id == prior_passage_batch)
        ).all()
        assert len(prior_passage_qrows) == 2
        assert all(row.resolved is True for row in prior_passage_qrows)

        current_qrow = session.scalars(
            select(QuarantineRow).where(QuarantineRow.batch_id == staged_batch_id)
        ).one()
        assert current_qrow.record_id == "PAS-082"
        assert current_qrow.resolved is False

        cf_qrow = session.scalars(
            select(QuarantineRow).where(QuarantineRow.batch_id == prior_cf_batch)
        ).one()
        assert cf_qrow.record_id == "CF-999"
        assert cf_qrow.resolved is False


@pytest.mark.asyncio
async def test_composed_policy_version_id_withdrawal_is_isolated_between_policies() -> None:
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-withdraw-isolation",
        )

        pol002_eff_pv = session.get(PolicyVersion, "POL-002:PV-002")
        pol001_sched_pv = session.get(PolicyVersion, "POL-001:PV-002")
        assert pol002_eff_pv is not None
        assert pol001_sched_pv is not None
        assert pol002_eff_pv.status == PolicyLifecycleStatus.EFFECTIVE.value
        assert pol001_sched_pv.status == PolicyLifecycleStatus.SCHEDULED.value

        owner = _policy_owner_user()
        purger = _NoOpCachePurger()
        withdrawal = await AdminService().withdraw_policy_immediately(
            db,
            owner,
            pol002_eff_pv.id,
            reason="CKPA-185 isolation drill",
            cache_purger=purger,
        )

        assert withdrawal.policy_version_id == "POL-002:PV-002"
        assert withdrawal.status == PolicyLifecycleStatus.WITHDRAWN
        assert purger.calls == [("POL-002:PV-002", "DOC-002:VER-001")]

        session.expire_all()
        reloaded_pol002_pv = session.get(PolicyVersion, "POL-002:PV-002")
        reloaded_pol001_pv = session.get(PolicyVersion, "POL-001:PV-002")
        assert reloaded_pol002_pv is not None
        assert reloaded_pol002_pv.status == PolicyLifecycleStatus.WITHDRAWN.value
        assert reloaded_pol001_pv is not None
        assert reloaded_pol001_pv.status == PolicyLifecycleStatus.SCHEDULED.value

        pol002_cfs = session.scalars(
            select(CriticalField).where(CriticalField.policy_version_id == "POL-002:PV-002")
        ).all()
        assert {cf.id for cf in pol002_cfs} == _EXPECTED_POL002_OWNER_FIELD_IDS
        assert all(
            cf.status == PolicyLifecycleStatus.WITHDRAWN.value
            and cf.withdrawn_at is not None
            and cf.withdrawn_by == owner.user_id
            for cf in pol002_cfs
        )

        pol001_sched_cfs = session.scalars(
            select(CriticalField).where(CriticalField.policy_version_id == "POL-001:PV-002")
        ).all()
        assert {cf.id for cf in pol001_sched_cfs} == {"CF-019", "CF-020"}
        assert all(
            cf.status == PolicyLifecycleStatus.SCHEDULED.value
            and cf.withdrawn_at is None
            and cf.withdrawn_by is None
            for cf in pol001_sched_cfs
        )

        pol002_cands, pol002_gate_cfs = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db, owner, ["DOC-002:VER-001"]
        )
        assert pol002_cands == []
        assert pol002_gate_cfs == []

        _, pol001_gate_cfs = await POLICY_SERVICE.load_gate_inputs_for_versions(
            db, owner, ["DOC-001:DOC001-VER-002"]
        )
        assert {cf.field_id for cf in pol001_gate_cfs} == {"CF-019", "CF-020"}
        assert all(cf.status == PolicyLifecycleStatus.SCHEDULED for cf in pol001_gate_cfs)


@pytest.mark.asyncio
async def test_import_full_script_integrity_ignores_tombstoned_cf_and_optional_query_reraises_real_errors() -> (  # noqa: E501
    None
):
    from scripts.import_full_g1_corpus import _verify_db_integrity

    # Part 1: _verify_db_integrity ignores extra tombstoned CriticalField rows.
    with _isolated_sqlite_db() as (session, db):
        await seed_baseline_authority_matrix_async(db)
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="ckpa185-verify-tombstone",
        )
        session.add(
            CriticalField(
                id="CF-TOMB-EXTRA",
                policy_id="POL-001",
                policy_version_id="PV-001",
                document_version_id="DOC-001:VER-001",
                field_name="Tombstoned legacy field",
                field_type="number",
                operator="<=",
                value="1",
                unit="%",
                approval_role="Sales Staff (reader)",
                source_clause="Tombstoned clause",
                scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:legacy",
                audience="reader",
                status=PolicyLifecycleStatus.WITHDRAWN.value,
                is_tombstoned=True,
                tombstoned_at=datetime(2026, 11, 24, 11, 0, tzinfo=UTC),
                tombstone_batch_id="BATCH-TOMB",
            )
        )
        session.commit()

        summary = await _verify_db_integrity(db)
        assert summary["critical_fields_checked"] == 40
        assert summary["policy_version_mismatches"] == 0
        assert summary["withdrawn_fields_verified"] == 2
        assert summary["unresolved_quarantine_rows"] == 3

    # Part 2: _execute_optional_query returns None only for missing-table errors and
    # re-raises real operational database errors such as deadlocks.
    class _FailingDb:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def execute(self, stmt):
            _ = stmt
            raise self._exc

    missing_sqlite_db = _FailingDb(
        OperationalError("SELECT 1", {}, Exception("no such table: passages"))
    )
    missing_pg_db = _FailingDb(
        OperationalError("SELECT 1", {}, Exception('relation "passages" does not exist'))
    )
    deadlock_db = _FailingDb(
        OperationalError("SELECT 1", {}, Exception("deadlock detected"))
    )

    assert await IngestionService._execute_optional_query(missing_sqlite_db, select(1)) is None
    assert await IngestionService._execute_optional_query(missing_pg_db, select(1)) is None
    with pytest.raises(OperationalError, match="deadlock detected"):
        await IngestionService._execute_optional_query(deadlock_db, select(1))
