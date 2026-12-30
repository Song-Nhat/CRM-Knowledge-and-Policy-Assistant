"""CKPA-185 regression contracts for G1 ingestion, PolicyVersion integrity, and authority matrix."""

import csv
import hashlib
import io
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import src.ai_gateway.local_onnx as local_onnx_module
from src.ai_gateway.local_onnx import LocalOnnxEmbedder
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
    CRITICAL_FIELDS_CSV_COLUMNS,
    MANIFEST_CSV_COLUMNS,
    PASSAGES_CSV_COLUMNS,
    IngestionService,
    _merge_passage_scopes_bounded,
)
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.policy.admin.models import KNW03_LIFECYCLE_STATUSES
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
    AnswerStatus,
    AuthorityTier,
    BatchType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.scope import parse_scope_6dim, scopes_overlap_6dim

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


def _cf_manifest_for(rows: list[dict[str, str]]) -> bytes:
    checksum_fields = (
        "field_id",
        "policy_id",
        "policy_version_id",
        "field_type",
        "operator",
        "value",
        "unit",
        "currency",
        "approval_role",
        "status",
    )
    manifest_rows = []
    for row in rows:
        canonical = "|".join(row.get(key, "") for key in checksum_fields)
        manifest_rows.append(
            {
                "record_type": "critical_field",
                "record_id": row["field_id"],
                "sha256_checksum": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                **{
                    column: ""
                    for column in MANIFEST_CSV_COLUMNS
                    if column not in {"record_type", "record_id", "sha256_checksum"}
                },
            }
        )
    return _serialize_csv_rows(MANIFEST_CSV_COLUMNS, manifest_rows)


def _assert_m07_1to1_and_7_states(session: Session) -> dict[str, tuple[str, str, str]]:
    """Verify exact 1:1 DocumentVersion <-> PolicyVersion coverage and all 7/7 KNW 03 states."""
    dvs = {dv.id: dv for dv in session.scalars(select(DocumentVersion)).all()}
    pvs = session.scalars(select(PolicyVersion)).all()
    pvs_by_dv: dict[str, list[PolicyVersion]] = {}
    for pv in pvs:
        pvs_by_dv.setdefault(pv.document_version_id, []).append(pv)
        assert len(pv.scope) <= 500, f"PolicyVersion {pv.id} scope exceeded 500 chars"

    assert set(pvs_by_dv.keys()) == set(dvs.keys()), (
        f"Uncovered DVs: {sorted(set(dvs) - set(pvs_by_dv))}"
    )
    duplicates = {
        dv_id: [p.id for p in items]
        for dv_id, items in pvs_by_dv.items()
        if len(items) != 1
    }
    assert duplicates == {}, f"Duplicate PolicyVersions per DocumentVersion: {duplicates}"
    assert len(pvs) == len(dvs)

    expected_states = {st.value for st in KNW03_LIFECYCLE_STATUSES}
    represented_states = {pv.status for pv in pvs}
    assert expected_states.issubset(represented_states), (
        f"Missing KNW 03 states: {sorted(expected_states - represented_states)}"
    )

    expected_passage_states = {
        "PAS-046": PolicyLifecycleStatus.DRAFT.value,
        "PAS-047": PolicyLifecycleStatus.OWNER_REVIEWED.value,
        "PAS-048": PolicyLifecycleStatus.APPROVED.value,
        "PAS-070": PolicyLifecycleStatus.DRAFT.value,
        "PAS-078": PolicyLifecycleStatus.APPROVED.value,
        "PAS-087": PolicyLifecycleStatus.WITHDRAWN.value,
        "PAS-088": PolicyLifecycleStatus.OWNER_REVIEWED.value,
    }
    for pas_id, expected_status in expected_passage_states.items():
        passage = session.get(Passage, pas_id)
        assert passage is not None, f"Missing expected passage {pas_id}"
        linked_pv = pvs_by_dv[passage.document_version_id][0]
        assert linked_pv.status == expected_status, (
            f"{pas_id} -> {linked_pv.id} expected {expected_status}, got {linked_pv.status}"
        )

    # CF-backed authoritative PV IDs must remain intact without PV-DOC:* duplicates.
    pv_ids = {pv.id for pv in pvs}
    for authoritative_id in ("PV-001", "PV-003", "POL-002:PV-002", "POL-001:PV-002"):
        assert authoritative_id in pv_ids

    return {
        dv_id: (items[0].id, items[0].policy_id, items[0].status)
        for dv_id, items in pvs_by_dv.items()
    }


@pytest.mark.asyncio
async def test_m07_full_g1_dual_order_and_idempotent_rerun_ensure_1to1_and_7_knw03_states() -> (
    None
):
    """M-07: Order A, Order B, and re-run yield identical 1:1 coverage and 7/7 KNW 03 states."""
    manifest_bytes = (FULL_DIR / "Source_URI_And_Checksum_Manifest_G1_Full.csv").read_bytes()
    passages_bytes = (FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes()
    cf_bytes = (FULL_DIR / "Critical_Fields_G1_Full.csv").read_bytes()
    t1 = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)

    # Order A: passages then critical_fields, followed by idempotent re-run.
    with _isolated_sqlite_db() as (session_a, db_a):
        await seed_baseline_authority_matrix_async(db_a)
        await _import_full(db_a, batch_timestamp=t1, key_prefix="m07-order-a")
        snapshot_a = _assert_m07_1to1_and_7_states(session_a)
        _assert_critical_fields_aligned_with_policy_versions(session_a, expected_count=40)

        # Idempotent re-run at t2 must keep exact 1:1 mapping with zero duplicates.
        await _import_full(db_a, batch_timestamp=t2, key_prefix="m07-order-a-rerun")
        snapshot_rerun = _assert_m07_1to1_and_7_states(session_a)
        assert snapshot_rerun == snapshot_a

    # Order B: critical_fields first, then passages.
    with _isolated_sqlite_db() as (session_b, db_b):
        await seed_baseline_authority_matrix_async(db_b)
        cf_report = await INGESTION_SERVICE.import_csv_bytes(
            db_b,
            cf_bytes,
            source_type="critical_fields",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=40,
            manifest_bytes=manifest_bytes,
            idempotency_key="m07-order-b-cf",
            submitted_by="steward-m07",
            batch_timestamp=t1,
        )
        assert (cf_report.accepted_rows, cf_report.quarantined_rows) == (40, 0)

        passage_report = await INGESTION_SERVICE.import_csv_bytes(
            db_b,
            passages_bytes,
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=96,
            manifest_bytes=manifest_bytes,
            idempotency_key="m07-order-b-passages",
            submitted_by="steward-m07",
            batch_timestamp=t1,
        )
        assert (passage_report.accepted_rows, passage_report.quarantined_rows) == (93, 3)

        snapshot_b = _assert_m07_1to1_and_7_states(session_b)
        _assert_critical_fields_aligned_with_policy_versions(session_b, expected_count=40)
        assert snapshot_b == snapshot_a


def test_m07_merge_passage_scopes_bounded_collapses_overflow_under_500_chars() -> None:
    """M-07: scope merging collapses dimensions deterministically to stay <= 500 chars."""
    # Empty input defaults to "all".
    assert _merge_passage_scopes_bounded([]) == "all"
    assert _merge_passage_scopes_bounded(["   "]) == "all"

    # Long transaction_scope union overflows 500 chars -> transaction_scope collapses to "all",
    # keeping company, branch, role, customer_group, and product intact.
    many_tx_scopes = [
        (
            f"company:SN;branch:HCM;role:sales;customer_group:b2b;"
            f"product:industrial;transaction_scope:tx_variant_{idx:03d}_extended_label"
        )
        for idx in range(25)
    ]
    merged_tx = _merge_passage_scopes_bounded(many_tx_scopes, max_length=500)
    assert len(merged_tx) <= 500
    assert "company:sn" in merged_tx
    assert "branch:hcm" in merged_tx
    assert "role:sales" in merged_tx
    assert "customer_group:b2b" in merged_tx
    assert "product:industrial" in merged_tx
    assert "transaction_scope:all" in merged_tx

    # Extreme overflow across multiple dimensions collapses progressively down to <= 500 chars.
    extreme_scopes = [
        (
            f"company:SN;branch:BR{idx:03d}_LONGBRANCH;role:ROLE_{idx:03d}_DEPARTMENT;"
            f"customer_group:CG_{idx:03d}_SEGMENT;product:PROD_{idx:03d}_EQUIPMENT;"
            f"transaction_scope:TX_{idx:03d}_SCENARIO"
        )
        for idx in range(30)
    ]
    merged_extreme = _merge_passage_scopes_bounded(extreme_scopes, max_length=500)
    assert len(merged_extreme) <= 500
    assert merged_extreme.endswith("transaction_scope:all")


@pytest.mark.asyncio
async def test_m07_synthetic_pv_dedup_repoints_fks_supersedes_and_prunes_orphan_policy() -> None:
    """M-07: importing real CF for a PV-DOC:* repoints FKs/supersedes and prunes orphan policy."""
    template_passage = _read_csv_rows((FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes())[0]
    template_cf = _read_csv_rows((FULL_DIR / "Critical_Fields_G1_Full.csv").read_bytes())[0]
    t1 = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)

    p1 = {
        **template_passage,
        "passage_id": "PAS-DEDUP-01",
        "document_id": "DOC-099",
        "document_version_id": "VER-001",
        "title": "Quy trình đặc thù 099",
        "content": "Phiên bản 1 quy trình 099.",
        "clause_ref": "Điều 1.1",
        "status": "superseded",
        "supersedes": "",
        "effective_from": "2026-01-01T00:00:00+07:00",
        "effective_to": "2026-06-30T23:59:59+07:00",
        "has_essential_attachments": "true",
        "record_action": "upsert",
    }
    p2 = {
        **template_passage,
        "passage_id": "PAS-DEDUP-02",
        "document_id": "DOC-099",
        "document_version_id": "VER-002",
        "title": "Quy trình đặc thù 099",
        "content": "Phiên bản 2 quy trình 099 thay thế bản 1.",
        "clause_ref": "Điều 1.1",
        "status": "effective",
        "supersedes": "VER-001",
        "effective_from": "2026-07-01T00:00:00+07:00",
        "effective_to": "",
        "has_essential_attachments": "true",
        "record_action": "upsert",
    }

    with _isolated_sqlite_db() as (session, db):
        await seed_baseline_authority_matrix_async(db)
        p_report = await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, [p1, p2]),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=2,
            manifest_bytes=_passage_manifest_for([p1, p2]),
            idempotency_key="m07-dedup-passages",
            submitted_by="steward-m07",
            batch_timestamp=t1,
        )
        assert p_report.accepted_rows == 2

        synth_v1_id = "PV-DOC:DOC-099:VER-001"
        synth_v2_id = "PV-DOC:DOC-099:VER-002"
        synth_pol_id = "POL-DOC:DOC-099"
        assert session.get(Policy, synth_pol_id) is not None
        assert session.get(PolicyVersion, synth_v1_id) is not None
        synth_v2 = session.get(PolicyVersion, synth_v2_id)
        assert synth_v2 is not None
        assert synth_v2.supersedes_version_id == synth_v1_id

        # Attach foreign references pointing to the synthetic PV before real CF import arrives.
        session.add_all(
            [
                PolicyLifecycleEvent(
                    policy_version_id=synth_v1_id,
                    from_status="effective",
                    to_status="superseded",
                    actor_id="owner-01",
                    actor_role="policy_owner",
                    reason="Historical transition on synth PV",
                ),
                ChangeImpactReport(
                    id="CIR-DEDUP-01",
                    event_type="lifecycle_superseded",
                    source_type="policy_lifecycle",
                    source_id=synth_v1_id,
                    document_version_id="DOC-099:VER-001",
                    policy_version_id=synth_v1_id,
                    actor_id="owner-01",
                    reason="Impact on synth PV",
                    stale_answers_marked=1,
                ),
                AnswerPackageRecord(
                    id="ANS-DEDUP-01",
                    task_id="TASK-DEDUP-01",
                    user_id="reader-01",
                    original_question="Hỏi quy trình 099?",
                    governing_date=date(2026, 5, 1),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="Theo bản 1.",
                    is_stale=False,
                ),
            ]
        )
        session.flush()
        session.add(
            AnswerCitationRecord(
                answer_package_id="ANS-DEDUP-01",
                passage_id="PAS-DEDUP-01",
                document_version_id="DOC-099:VER-001",
                policy_version_id=synth_v1_id,
                page_number=1,
                clause_ref="Điều 1.1",
            )
        )
        session.commit()

        # Now import authoritative CF rows for DOC-099:VER-001 and DOC-099:VER-002.
        cf1 = {
            **template_cf,
            "field_id": "CF-DEDUP-01",
            "policy_id": "POL-099",
            "policy_version_id": "PV-099-V1",
            "document_version_id": "DOC-099:VER-001",
            "field_name": "limit_v1",
            "value": "5",
            "status": "superseded",
            "effective_from": "2026-01-01T00:00:00+07:00",
            "effective_to": "2026-06-30T23:59:59+07:00",
            "record_action": "upsert",
        }
        cf2 = {
            **template_cf,
            "field_id": "CF-DEDUP-02",
            "policy_id": "POL-099",
            "policy_version_id": "PV-099-V2",
            "document_version_id": "DOC-099:VER-002",
            "field_name": "limit_v2",
            "value": "8",
            "status": "effective",
            "effective_from": "2026-07-01T00:00:00+07:00",
            "effective_to": "",
            "record_action": "upsert",
        }
        cf_report = await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(CRITICAL_FIELDS_CSV_COLUMNS, [cf1, cf2]),
            source_type="critical_fields",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=2,
            manifest_bytes=_cf_manifest_for([cf1, cf2]),
            idempotency_key="m07-dedup-cfs",
            submitted_by="steward-m07",
            batch_timestamp=t2,
        )
        assert cf_report.accepted_rows == 2

        session.expire_all()
        assert session.get(PolicyVersion, synth_v1_id) is None
        assert session.get(PolicyVersion, synth_v2_id) is None
        assert session.get(Policy, synth_pol_id) is None

        real_v1 = session.get(PolicyVersion, "PV-099-V1")
        real_v2 = session.get(PolicyVersion, "PV-099-V2")
        assert real_v1 is not None and real_v2 is not None
        assert real_v2.supersedes_version_id == "PV-099-V1"

        # Verify all foreign references were cleanly repointed from synth_v1_id -> PV-099-V1.
        ev = session.scalars(select(PolicyLifecycleEvent)).one()
        assert ev.policy_version_id == "PV-099-V1"
        cir = session.get(ChangeImpactReport, "CIR-DEDUP-01")
        assert cir is not None and cir.policy_version_id == "PV-099-V1"
        cit = session.scalars(select(AnswerCitationRecord)).one()
        assert cit.policy_version_id == "PV-099-V1"
        cf_row = session.get(CriticalField, "CF-DEDUP-01")
        assert cf_row is not None and cf_row.policy_version_id == "PV-099-V1"


@pytest.mark.asyncio
async def test_m07_passage_reimport_never_revives_withdrawn_synthetic_policy_version() -> None:
    """M-07: re-importing effective passage rows must NEVER revive a withdrawn PV-DOC:* version."""
    template_passage = _read_csv_rows((FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes())[0]
    t1 = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=2)
    row = {
        **template_passage,
        "passage_id": "PAS-NOREVIVE-01",
        "document_id": "DOC-098",
        "document_version_id": "VER-001",
        "title": "Quy trình không hồi sinh",
        "content": "Nội dung sẽ bị thu hồi.",
        "status": "effective",
        "supersedes": "",
        "effective_from": "2026-01-01T00:00:00+07:00",
        "effective_to": "",
        "has_essential_attachments": "true",
        "record_action": "upsert",
    }

    with _isolated_sqlite_db() as (session, db):
        await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, [row]),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=1,
            manifest_bytes=_passage_manifest_for([row]),
            idempotency_key="m07-norevive-1",
            submitted_by="steward-m07",
            batch_timestamp=t1,
        )
        synth_pv_id = "PV-DOC:DOC-098:VER-001"
        pv = session.get(PolicyVersion, synth_pv_id)
        assert pv is not None and pv.status == PolicyLifecycleStatus.EFFECTIVE.value

        await AdminService().withdraw_policy_immediately(
            db,
            _policy_owner_user(),
            synth_pv_id,
            reason="Emergency withdrawal before reimport",
            cache_purger=_NoOpCachePurger(),
        )
        session.expire_all()
        assert session.get(PolicyVersion, synth_pv_id).status == (
            PolicyLifecycleStatus.WITHDRAWN.value
        )

        # Re-import same passage CSV marked "effective" at t2 -> withdrawn PV must NOT revive.
        await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, [row]),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=1,
            manifest_bytes=_passage_manifest_for([row]),
            idempotency_key="m07-norevive-2",
            submitted_by="steward-m07",
            batch_timestamp=t2,
        )
        session.expire_all()
        pv_after = session.get(PolicyVersion, synth_pv_id)
        assert pv_after is not None
        assert pv_after.status == PolicyLifecycleStatus.WITHDRAWN.value


@pytest.mark.asyncio
async def test_m06_ingestion_withdrawn_and_tombstone_passages_evict_loaded_onnx_embedder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-06: ingesting withdrawn or tombstoned passages evicts them from loaded ONNX RAM cache."""
    template_passage = _read_csv_rows((FULL_DIR / "Policy_Corpus_G1_Full.csv").read_bytes())[0]
    t1 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)

    p_wd = {
        **template_passage,
        "passage_id": "PAS-ONNX-WD",
        "document_id": "DOC-097",
        "document_version_id": "VER-001",
        "status": "effective",
        "supersedes": "",
        "record_action": "upsert",
    }
    p_tomb = {
        **template_passage,
        "passage_id": "PAS-ONNX-TOMB",
        "document_id": "DOC-097",
        "document_version_id": "VER-001",
        "status": "effective",
        "supersedes": "",
        "record_action": "upsert",
    }

    embedder = LocalOnnxEmbedder.__new__(LocalOnnxEmbedder)
    embedder._passage_cache = OrderedDict(
        [
            (("PAS-ONNX-WD", "d1"), "v1"),
            (("PAS-ONNX-TOMB", "d2"), "v2"),
            (("PAS-ONNX-KEEP", "d3"), "v3"),
        ]
    )
    embedder._cache_epoch = 0
    embedder._lock = threading.Lock()
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", embedder)

    with _isolated_sqlite_db() as (_session, db):
        await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, [p_wd, p_tomb]),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=2,
            manifest_bytes=_passage_manifest_for([p_wd, p_tomb]),
            idempotency_key="m06-ingest-init",
            submitted_by="steward-m06",
            batch_timestamp=t1,
        )
        assert len(embedder._passage_cache) == 3

        delta_rows = [
            {**p_wd, "status": "withdrawn", "record_action": "upsert"},
            {**p_tomb, "record_action": "tombstone"},
        ]
        await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(PASSAGES_CSV_COLUMNS, delta_rows),
            source_type="passages",
            batch_type=BatchType.DELTA,
            expected_rows=2,
            manifest_bytes=_passage_manifest_for(delta_rows),
            idempotency_key="m06-ingest-evict",
            submitted_by="steward-m06",
            batch_timestamp=t2,
        )
        assert {pid for pid, _ in embedder._passage_cache} == {"PAS-ONNX-KEEP"}
        assert embedder._cache_epoch >= 1


@pytest.mark.asyncio
async def test_m03_cf_ingestion_merges_policy_version_scope_across_multiple_cf_rows() -> None:
    """m-03: _upsert_critical_field merges 6D scopes across CF rows (no row-#1 freeze)."""
    # Part 1: Full G1 import merges PV-001 scope across all DOC-001:VER-001 CF rows.
    with _isolated_sqlite_db() as (session, db):
        await _import_full(
            db,
            batch_timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=UTC),
            key_prefix="m03-cf-scope-merge-g1",
        )
        pv1 = session.get(PolicyVersion, "PV-001")
        assert pv1 is not None
        assert len(pv1.scope) <= 500
        parsed_pv1 = parse_scope_6dim(pv1.scope)
        # Must NOT be frozen to row #1's single product/role/transaction_scope.
        assert {"industrial", "motor_3phase", "mv_inverter", "explosion_proof_motor"}.issubset(
            parsed_pv1.get("product", set())
        )
        assert {"sales", "sales_manager"}.issubset(parsed_pv1.get("role", set()))
        doc_006_scope = (
            "company:SN;branch:all;role:sales;customer_group:b2b_key_account;"
            "product:mv_inverter;transaction_scope:contract_conflict"
        )
        assert scopes_overlap_6dim(pv1.scope, doc_006_scope) is True

    # Part 2: Controlled 3-CF synthetic batch verifies multi-row scope & audience union.
    template_cf = _read_csv_rows((FULL_DIR / "Critical_Fields_G1_Full.csv").read_bytes())[0]
    t1 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
    cf_rows = [
        {
            **template_cf,
            "field_id": "CF-MERGE-1",
            "policy_id": "POL-MERGE",
            "policy_version_id": "PV-MERGE-1",
            "document_version_id": "DOC-MERGE:VER-1",
            "field_name": "f1",
            "scope": (
                "company:SN;branch:all;role:sales;customer_group:b2b;"
                "product:motor_3phase;transaction_scope:volume_quotation"
            ),
            "audience": "reader",
            "record_action": "upsert",
        },
        {
            **template_cf,
            "field_id": "CF-MERGE-2",
            "policy_id": "POL-MERGE",
            "policy_version_id": "PV-MERGE-1",
            "document_version_id": "DOC-MERGE:VER-1",
            "field_name": "f2",
            "scope": (
                "company:SN;branch:all;role:sales_manager;customer_group:b2b;"
                "product:mv_inverter;transaction_scope:technical_quotation"
            ),
            "audience": "steward",
            "record_action": "upsert",
        },
        {
            **template_cf,
            "field_id": "CF-MERGE-3",
            "policy_id": "POL-MERGE",
            "policy_version_id": "PV-MERGE-1",
            "document_version_id": "DOC-MERGE:VER-1",
            "field_name": "f3",
            "scope": (
                "company:SN;branch:all;role:sales;customer_group:b2b;"
                "product:industrial;transaction_scope:standard_discount"
            ),
            "audience": "reader,policy_owner",
            "record_action": "upsert",
        },
    ]
    with _isolated_sqlite_db() as (session, db):
        report = await INGESTION_SERVICE.import_csv_bytes(
            db,
            _serialize_csv_rows(CRITICAL_FIELDS_CSV_COLUMNS, cf_rows),
            source_type="critical_fields",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=3,
            manifest_bytes=_cf_manifest_for(cf_rows),
            idempotency_key="m03-cf-scope-merge-synth",
            submitted_by="steward-m03",
            batch_timestamp=t1,
        )
        assert report.accepted_rows == 3
        pv = session.get(PolicyVersion, "PV-MERGE-1")
        assert pv is not None
        assert len(pv.scope) <= 500
        parsed = parse_scope_6dim(pv.scope)
        assert parsed["product"] == {"industrial", "motor_3phase", "mv_inverter"}
        assert parsed["role"] == {"sales", "sales_manager"}
        assert parsed["transaction_scope"] == {
            "standard_discount",
            "technical_quotation",
            "volume_quotation",
        }
        assert set(pv.audience.split(",")) == {"reader", "steward", "policy_owner"}
