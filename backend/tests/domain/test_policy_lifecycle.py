"""KNW 03 lifecycle transition and VN scheduled-activation boundary tests."""

import csv
import hashlib
import io
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import src.ai_gateway.local_onnx as local_onnx_module
import src.modules.policy.admin.service as admin_service_module
from src.ai_gateway.local_onnx import LocalOnnxEmbedder
from src.db import Base, get_db
from src.main import app
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.knowledge.ingestion.models import (
    ImportBatch,
    ImportManifest,
    ImportRecord,
    QuarantineRow,
)
from src.modules.knowledge.ingestion.service import (
    CRITICAL_FIELDS_CSV_COLUMNS,
    MANIFEST_CSV_COLUMNS,
    PASSAGES_CSV_COLUMNS,
    IngestionService,
)
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.policy.admin.models import ALLOWED_LIFECYCLE_TRANSITIONS, KNW03_LIFECYCLE_STATUSES
from src.modules.policy.admin.service import AdminService
from src.modules.policy.models import CriticalField, Policy, PolicyLifecycleEvent, PolicyVersion
from src.shared.auth import DEV_ROLE_USERS_DIRECTORY, AuthenticatedUser, create_access_token
from src.shared.enums import (
    AuthorityTier,
    BatchType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied, SourceConflict

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
VN_NOW = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)
KNW03_STATES = tuple(
    status
    for status in PolicyLifecycleStatus
    if status in KNW03_LIFECYCLE_STATUSES
)


class _FakeAdminSession:
    def __init__(self, version: SimpleNamespace) -> None:
        self.version = version
        self.added: list[object] = []
        self.commit_count = 0

    async def get(self, entity: type, identity: str) -> SimpleNamespace:
        _ = entity, identity
        return self.version

    def add(self, entity: object) -> None:
        self.added.append(entity)

    async def commit(self) -> None:
        self.commit_count += 1


class _FakeCachePurger:
    async def purge_policy_caches(self, policy_version_id: str, document_version_id: str) -> None:
        _ = policy_version_id, document_version_id


def _policy_version(status: PolicyLifecycleStatus, effective_from: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        id="PVER-CKPA94",
        policy_id="POL-CKPA94",
        document_version_id="DVER-CKPA94",
        supersedes_version_id=None,
        status=status.value,
        effective_from=effective_from,
    )


def _policy_owner() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="OWNER-CKPA94",
        email="owner@example.test",
        roles=frozenset({UserRole.POLICY_OWNER}),
    )


def _steward() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="STEWARD-CKPA94",
        email="steward@example.test",
        roles=frozenset({UserRole.STEWARD}),
    )


class _SQLiteAdminSession:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: type, identity: str):
        return self.session.get(entity, identity)

    async def execute(self, statement):
        return self.session.execute(statement)

    def add(self, entity: object) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()


def _stub_impact_recording(service: AdminService) -> None:
    async def record_impact(*args: object, **kwargs: object) -> SimpleNamespace:
        _ = args, kwargs
        return SimpleNamespace(id="IMP-CKPA94")

    async def sync_status(*args: object, **kwargs: object) -> None:
        _ = args, kwargs

    service._change_impact.record_impact = record_impact
    service._sync_authoritative_status = sync_status


def _stub_impact_only(service: AdminService) -> None:
    async def record_impact(*args: object, **kwargs: object) -> SimpleNamespace:
        _ = args, kwargs
        return SimpleNamespace(id="IMP-CKPA94")

    service._change_impact.record_impact = record_impact


def _freeze_admin_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            assert tz is not None
            return VN_NOW.astimezone(tz)

    monkeypatch.setattr(admin_service_module, "datetime", FrozenDateTime)


@pytest.mark.parametrize(
    ("current_status", "target_status"),
    [(current, target) for current in KNW03_STATES for target in KNW03_STATES],
)
@pytest.mark.asyncio
async def test_transition_policy_status_enforces_the_complete_seven_state_matrix(
    monkeypatch: pytest.MonkeyPatch,
    current_status: PolicyLifecycleStatus,
    target_status: PolicyLifecycleStatus,
) -> None:
    _freeze_admin_clock(monkeypatch)
    service = AdminService()
    _stub_impact_recording(service)
    version = _policy_version(current_status, VN_NOW - timedelta(days=1))
    session = _FakeAdminSession(version)
    should_transition = target_status in ALLOWED_LIFECYCLE_TRANSITIONS[current_status]

    if should_transition:
        response = await service.transition_policy_status(
            session,  # type: ignore[arg-type]
            _policy_owner(),
            version.id,
            target_status,
            "Unit test transition.",
            cache_purger=_FakeCachePurger(),
        )
        assert version.status == target_status.value
        assert session.commit_count == 1
        assert response.previous_status == current_status
        assert response.current_status == target_status
    else:
        with pytest.raises(SourceConflict, match="Illegal transition"):
            await service.transition_policy_status(
                session,  # type: ignore[arg-type]
                _policy_owner(),
                version.id,
                target_status,
                "Unit test invalid transition.",
                cache_purger=_FakeCachePurger(),
            )
        assert version.status == current_status.value
        assert session.commit_count == 0


@pytest.mark.parametrize("target_status", KNW03_STATES)
@pytest.mark.asyncio
async def test_transition_policy_status_rejects_quarantined_target_with_clear_error(
    target_status: PolicyLifecycleStatus,
) -> None:
    service = AdminService()
    version = _policy_version(target_status, VN_NOW - timedelta(days=1))
    session = _FakeAdminSession(version)

    with pytest.raises(SourceConflict, match="QUARANTINED.*DAT 02"):
        await service.transition_policy_status(
            session,  # type: ignore[arg-type]
            _policy_owner(),
            version.id,
            PolicyLifecycleStatus.QUARANTINED,
            "Must not enter quarantine through lifecycle.",
        )

    assert version.status == target_status.value
    assert session.commit_count == 0


@pytest.mark.parametrize("target_status", KNW03_STATES)
@pytest.mark.asyncio
async def test_transition_policy_status_rejects_quarantined_source_with_clear_error(
    target_status: PolicyLifecycleStatus,
) -> None:
    service = AdminService()
    version = _policy_version(PolicyLifecycleStatus.QUARANTINED, VN_NOW - timedelta(days=1))
    session = _FakeAdminSession(version)

    with pytest.raises(SourceConflict, match="QUARANTINED.*DAT 02"):
        await service.transition_policy_status(
            session,  # type: ignore[arg-type]
            _policy_owner(),
            version.id,
            target_status,
            "Must not exit quarantine through lifecycle.",
        )

    assert version.status == PolicyLifecycleStatus.QUARANTINED.value
    assert session.commit_count == 0


@pytest.mark.parametrize(
    ("current_status", "target_status"),
    [
        (PolicyLifecycleStatus.DRAFT, PolicyLifecycleStatus.OWNER_REVIEWED),
        (PolicyLifecycleStatus.DRAFT, PolicyLifecycleStatus.WITHDRAWN),
        (PolicyLifecycleStatus.EFFECTIVE, PolicyLifecycleStatus.SUPERSEDED),
        (PolicyLifecycleStatus.OWNER_REVIEWED, PolicyLifecycleStatus.DRAFT),
    ],
)
@pytest.mark.asyncio
async def test_steward_cannot_withdraw_supersede_or_revert_lifecycle(
    current_status: PolicyLifecycleStatus,
    target_status: PolicyLifecycleStatus,
) -> None:
    service = AdminService()
    version = _policy_version(current_status, VN_NOW - timedelta(days=1))
    session = _FakeAdminSession(version)

    with pytest.raises(AccessDenied, match=f"Transition to {target_status.value}"):
        await service.transition_policy_status(
            session,  # type: ignore[arg-type]
            _steward(),
            version.id,
            target_status,
            "Steward must not execute owner lifecycle action.",
            cache_purger=_FakeCachePurger(),
        )

    assert version.status == current_status.value
    assert session.commit_count == 0


@pytest.mark.parametrize(
    ("current_status", "target_status"),
    [
        (PolicyLifecycleStatus.DRAFT, PolicyLifecycleStatus.OWNER_REVIEWED),
        (PolicyLifecycleStatus.OWNER_REVIEWED, PolicyLifecycleStatus.APPROVED),
        (PolicyLifecycleStatus.APPROVED, PolicyLifecycleStatus.SCHEDULED),
        (PolicyLifecycleStatus.SCHEDULED, PolicyLifecycleStatus.EFFECTIVE),
        (PolicyLifecycleStatus.EFFECTIVE, PolicyLifecycleStatus.SUPERSEDED),
        (PolicyLifecycleStatus.DRAFT, PolicyLifecycleStatus.WITHDRAWN),
    ],
)
@pytest.mark.asyncio
async def test_lifecycle_transition_synchronizes_policy_passage_and_field_rows(
    monkeypatch: pytest.MonkeyPatch,
    current_status: PolicyLifecycleStatus,
    target_status: PolicyLifecycleStatus,
) -> None:
    _freeze_admin_clock(monkeypatch)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as session:
        session.add_all(
            [
                Document(
                    id="DOC-CKPA94",
                    title="Policy",
                    policy_family="commercial_quoting_approval",
                    owner="Owner",
                    source_ref="source",
                ),
                DocumentVersion(
                    id="DVER-CKPA94",
                    document_id="DOC-CKPA94",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(days=1),
                    status=current_status.value,
                ),
                Policy(
                    id="POL-CKPA94",
                    title="Policy",
                    policy_family="commercial_quoting_approval",
                ),
                PolicyVersion(
                    id="PVER-CKPA94",
                    policy_id="POL-CKPA94",
                    document_version_id="DVER-CKPA94",
                    scope="company:SN",
                    audience="reader",
                    status=current_status.value,
                    effective_from=VN_NOW - timedelta(days=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="Owner",
                ),
                Passage(
                    id="PAS-CKPA94",
                    document_id="DOC-CKPA94",
                    document_version_id="DVER-CKPA94",
                    title="Policy",
                    content="Policy text",
                    source_ref="source",
                    page_number=1,
                    clause_ref="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=current_status.value,
                ),
                CriticalField(
                    id="CF-CKPA94",
                    policy_id="POL-CKPA94",
                    policy_version_id="PVER-CKPA94",
                    document_version_id="DVER-CKPA94",
                    field_name="limit",
                    field_type="number",
                    operator="<=",
                    value="10",
                    approval_role="Owner",
                    source_clause="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=current_status.value,
                ),
            ]
        )
        session.commit()
        service = AdminService()
        _stub_impact_only(service)
        database = _SQLiteAdminSession(session)

        await service.transition_policy_status(
            database,  # type: ignore[arg-type]
            _policy_owner(),
            "PVER-CKPA94",
            target_status,
            "SQLite lifecycle synchronization test.",
            cache_purger=_FakeCachePurger(),
        )

        assert session.get(PolicyVersion, "PVER-CKPA94").status == target_status.value
        assert session.get(DocumentVersion, "DVER-CKPA94").status == target_status.value
        assert session.get(Passage, "PAS-CKPA94").status == target_status.value
        assert session.get(CriticalField, "CF-CKPA94").status == target_status.value
    engine.dispose()


@pytest.mark.asyncio
async def test_effective_transition_supersedes_the_prior_linked_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _freeze_admin_clock(monkeypatch)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as session:
        session.add_all(
            [
                Document(
                    id="DOC-CKPA94",
                    title="Policy",
                    policy_family="commercial_quoting_approval",
                    owner="Owner",
                    source_ref="source",
                ),
                DocumentVersion(
                    id="DVER-OLD",
                    document_id="DOC-CKPA94",
                    recorded_at=VN_NOW - timedelta(days=10),
                    effective_from=VN_NOW - timedelta(days=9),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                DocumentVersion(
                    id="DVER-NEW",
                    document_id="DOC-CKPA94",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(days=1),
                    status=PolicyLifecycleStatus.SCHEDULED.value,
                    supersedes_version_id="DVER-OLD",
                ),
                Policy(
                    id="POL-CKPA94",
                    title="Policy",
                    policy_family="commercial_quoting_approval",
                ),
                PolicyVersion(
                    id="PVER-OLD",
                    policy_id="POL-CKPA94",
                    document_version_id="DVER-OLD",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=VN_NOW - timedelta(days=9),
                    recorded_at=VN_NOW - timedelta(days=10),
                    owner="Owner",
                ),
                PolicyVersion(
                    id="PVER-NEW",
                    policy_id="POL-CKPA94",
                    document_version_id="DVER-NEW",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.SCHEDULED.value,
                    effective_from=VN_NOW - timedelta(days=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="Owner",
                ),
            ]
        )
        for suffix, version_id, status in (
            ("OLD", "DVER-OLD", PolicyLifecycleStatus.EFFECTIVE.value),
            ("NEW", "DVER-NEW", PolicyLifecycleStatus.SCHEDULED.value),
        ):
            session.add_all(
                [
                    Passage(
                        id=f"PAS-{suffix}",
                        document_id="DOC-CKPA94",
                        document_version_id=version_id,
                        title=f"Policy {suffix}",
                        content="Policy text",
                        source_ref="source",
                        page_number=1,
                        clause_ref="1.1",
                        scope="company:SN",
                        audience="reader",
                        status=status,
                    ),
                    CriticalField(
                        id=f"CF-{suffix}",
                        policy_id="POL-CKPA94",
                        policy_version_id=f"PVER-{suffix}",
                        document_version_id=version_id,
                        field_name="limit",
                        field_type="number",
                        operator="<=",
                        value="10",
                        approval_role="Owner",
                        source_clause="1.1",
                        scope="company:SN",
                        audience="reader",
                        status=status,
                    ),
                ]
            )
        session.commit()
        service = AdminService()
        _stub_impact_only(service)

        await service.transition_policy_status(
            _SQLiteAdminSession(session),  # type: ignore[arg-type]
            _policy_owner(),
            "PVER-NEW",
            PolicyLifecycleStatus.EFFECTIVE,
            "New version takes effect.",
            cache_purger=_FakeCachePurger(),
        )

        assert session.get(PolicyVersion, "PVER-NEW").status == "effective"
        assert session.get(DocumentVersion, "DVER-NEW").status == "effective"
        assert session.get(Passage, "PAS-NEW").status == "effective"
        assert session.get(CriticalField, "CF-NEW").status == "effective"
        assert session.get(PolicyVersion, "PVER-OLD").status == "superseded"
        assert session.get(DocumentVersion, "DVER-OLD").status == "superseded"
        assert session.get(Passage, "PAS-OLD").status == "superseded"
        assert session.get(CriticalField, "CF-OLD").status == "superseded"
    engine.dispose()


@pytest.mark.parametrize(
    ("effective_offset", "expected_activated"),
    [
        (timedelta(microseconds=1), False),
        (timedelta(0), True),
        (timedelta(microseconds=-1), True),
    ],
    ids=("before-effective-time", "at-effective-time", "after-effective-time"),
)
@pytest.mark.asyncio
async def test_scheduled_transition_uses_exact_vietnam_effective_time(
    monkeypatch: pytest.MonkeyPatch,
    effective_offset: timedelta,
    expected_activated: bool,
) -> None:
    _freeze_admin_clock(monkeypatch)
    service = AdminService()
    _stub_impact_recording(service)
    version = _policy_version(
        PolicyLifecycleStatus.SCHEDULED,
        VN_NOW + effective_offset,
    )
    session = _FakeAdminSession(version)

    if expected_activated:
        await service.transition_policy_status(
            session,  # type: ignore[arg-type]
            _policy_owner(),
            version.id,
            PolicyLifecycleStatus.EFFECTIVE,
            "Effective time boundary test.",
            cache_purger=_FakeCachePurger(),
        )
        assert version.status == PolicyLifecycleStatus.EFFECTIVE.value
        assert session.commit_count == 1
    else:
        with pytest.raises(SourceConflict, match="prior to VN effective_from"):
            await service.transition_policy_status(
                session,  # type: ignore[arg-type]
                _policy_owner(),
                version.id,
                PolicyLifecycleStatus.EFFECTIVE,
                "Effective time boundary test.",
                cache_purger=_FakeCachePurger(),
            )
        assert version.status == PolicyLifecycleStatus.SCHEDULED.value
        assert session.commit_count == 0

def test_knw03_transition_table_contains_exactly_seven_states() -> None:
    assert set(ALLOWED_LIFECYCLE_TRANSITIONS) == KNW03_LIFECYCLE_STATUSES
    assert all(
        target in KNW03_LIFECYCLE_STATUSES
        for targets in ALLOWED_LIFECYCLE_TRANSITIONS.values()
        for target in targets
    )
    assert PolicyLifecycleStatus.QUARANTINED not in ALLOWED_LIFECYCLE_TRANSITIONS


class _SQLiteLifecycleAsyncSession(AsyncSession):
    """Real AsyncSession backed by isolated SQLite for HTTP API & SoD lifecycle tests."""

    def __init__(self, sync_session: Session) -> None:
        super().__init__()
        self._sync_session = sync_session

    @asynccontextmanager
    async def begin_nested(self):  # type: ignore[override]
        with self._sync_session.begin_nested():
            yield self

    async def execute(  # type: ignore[override]
        self, statement: Any, *args: Any, **kwargs: Any
    ) -> Any:
        _ = args, kwargs
        return self._sync_session.execute(statement)

    async def get(  # type: ignore[override]
        self, entity: Any, ident: Any, *args: Any, **kwargs: Any
    ) -> Any:
        _ = args, kwargs
        return self._sync_session.get(entity, ident)

    def add(self, instance: object, _warn: bool = True) -> None:  # type: ignore[override]
        _ = _warn
        self._sync_session.add(instance)

    def add_all(self, instances: Any) -> None:  # type: ignore[override]
        self._sync_session.add_all(instances)

    async def flush(self, objects: Any | None = None) -> None:  # type: ignore[override]
        _ = objects
        self._sync_session.flush()

    async def commit(self) -> None:
        self._sync_session.commit()


def _bearer_headers(role: UserRole) -> dict[str, str]:
    token = create_access_token(DEV_ROLE_USERS_DIRECTORY[role.value])
    return {"Authorization": f"Bearer {token}"}


def _seed_seven_state_inventory_session() -> tuple[Any, Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
        ChangeImpactReport.__table__,
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = Session(engine)

    # 7 PolicyVersions spanning all 7 KNW 03 states across 2 policy families.
    fam_a = PolicyFamily.COMMERCIAL_QUOTING_APPROVAL
    fam_b = PolicyFamily.CUSTOMER_INFO_HANDLING
    specs = [
        ("PV-01-DRAFT", "POL-A", "DOC-A", "DV-01-DRAFT", fam_a, PolicyLifecycleStatus.DRAFT, 2, 1),
        (
            "PV-02-REV",
            "POL-A",
            "DOC-A",
            "DV-02-REV",
            fam_a,
            PolicyLifecycleStatus.OWNER_REVIEWED,
            1,
            0,
        ),
        ("PV-03-APP", "POL-A", "DOC-A", "DV-03-APP", fam_a, PolicyLifecycleStatus.APPROVED, 1, 1),
        (
            "PV-04-SCHED",
            "POL-B",
            "DOC-B",
            "DV-04-SCHED",
            fam_b,
            PolicyLifecycleStatus.SCHEDULED,
            3,
            2,
        ),
        ("PV-05-EFF", "POL-B", "DOC-B", "DV-05-EFF", fam_b, PolicyLifecycleStatus.EFFECTIVE, 2, 1),
        (
            "PV-06-SUP",
            "POL-B",
            "DOC-B",
            "DV-06-SUP",
            fam_b,
            PolicyLifecycleStatus.SUPERSEDED,
            1,
            0,
        ),
        ("PV-07-WD", "POL-A", "DOC-A", "DV-07-WD", fam_a, PolicyLifecycleStatus.WITHDRAWN, 1, 1),
    ]
    session.add_all(
        [
            Document(
                id="DOC-A",
                title="Chính sách Báo giá A",
                policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                authority_tier=AuthorityTier.POLICY.value,
                owner="owner-a",
                source_ref="DOC-A.pdf",
            ),
            Document(
                id="DOC-B",
                title="Chính sách Dữ liệu KH B",
                policy_family=PolicyFamily.CUSTOMER_INFO_HANDLING.value,
                authority_tier=AuthorityTier.SOP.value,
                owner="owner-b",
                source_ref="DOC-B.pdf",
            ),
            Policy(
                id="POL-A",
                title="Chính sách Báo giá A",
                policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
            ),
            Policy(
                id="POL-B",
                title="Chính sách Dữ liệu KH B",
                policy_family=PolicyFamily.CUSTOMER_INFO_HANDLING.value,
            ),
        ]
    )
    for idx, (pv_id, pol_id, doc_id, dv_id, _fam, st, p_cnt, cf_cnt) in enumerate(specs):
        session.add(
            DocumentVersion(
                id=dv_id,
                document_id=doc_id,
                recorded_at=VN_NOW - timedelta(days=20 - idx),
                effective_from=VN_NOW - timedelta(days=10 - idx),
                status=st.value,
            )
        )
        session.add(
            PolicyVersion(
                id=pv_id,
                policy_id=pol_id,
                document_version_id=dv_id,
                scope="company:SN;branch:all",
                audience="reader,sales",
                status=st.value,
                effective_from=VN_NOW - timedelta(days=10 - idx),
                recorded_at=VN_NOW - timedelta(days=20 - idx),
                owner="owner-a" if pol_id == "POL-A" else "owner-b",
            )
        )
        for p_idx in range(p_cnt):
            session.add(
                Passage(
                    id=f"PAS-{pv_id}-{p_idx}",
                    document_id=doc_id,
                    document_version_id=dv_id,
                    title=f"Passage {p_idx}",
                    content="Active passage content.",
                    source_ref=f"{doc_id}#p{p_idx}",
                    page_number=1,
                    clause_ref=f"Điều {p_idx + 1}",
                    scope="company:SN",
                    audience="reader,sales",
                    status=st.value,
                    is_tombstoned=False,
                )
            )
        # Add 1 tombstoned passage per DV to assert counts exclude tombstoned rows.
        session.add(
            Passage(
                id=f"PAS-{pv_id}-TOMB",
                document_id=doc_id,
                document_version_id=dv_id,
                title="Tombstoned passage",
                content="Should not be counted.",
                source_ref=f"{doc_id}#tomb",
                page_number=9,
                clause_ref="Điều 9",
                scope="company:SN",
                audience="reader,sales",
                status=st.value,
                is_tombstoned=True,
            )
        )
        for c_idx in range(cf_cnt):
            session.add(
                CriticalField(
                    id=f"CF-{pv_id}-{c_idx}",
                    policy_id=pol_id,
                    policy_version_id=pv_id,
                    document_version_id=dv_id,
                    field_name=f"field_{c_idx}",
                    field_type="number",
                    operator="<=",
                    value="10",
                    approval_role="sales",
                    source_clause=f"Điều {c_idx + 1}",
                    scope="company:SN",
                    audience="reader,sales",
                    status=st.value,
                    is_tombstoned=False,
                )
            )
        # Add 1 tombstoned CF per PV to assert counts exclude tombstoned rows.
        session.add(
            CriticalField(
                id=f"CF-{pv_id}-TOMB",
                policy_id=pol_id,
                policy_version_id=pv_id,
                document_version_id=dv_id,
                field_name="tombstoned_field",
                field_type="number",
                operator="<=",
                value="1",
                approval_role="sales",
                source_clause="Điều 9",
                scope="company:SN",
                audience="reader,sales",
                status=st.value,
                is_tombstoned=True,
            )
        )
    session.commit()
    return engine, session


@pytest.mark.asyncio
async def test_m07_list_admin_policies_rbac_401_403_200() -> None:
    """M-07: GET /api/v1/admin/policies enforces 401 unauth, 403 unauthorized, 200 authorized."""
    engine, session = _seed_seven_state_inventory_session()

    async def _override_get_db() -> AsyncIterator[_SQLiteLifecycleAsyncSession]:
        yield _SQLiteLifecycleAsyncSession(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 401 without token
            r_unauth = await client.get("/api/v1/admin/policies")
            assert r_unauth.status_code == 401

            # 403 for non-governance roles (including privacy_security_owner)
            for denied_role in (
                UserRole.READER,
                UserRole.REFERRAL_HANDLER,
                UserRole.INDEPENDENT_EVALUATOR,
                UserRole.PRIVACY_SECURITY_OWNER,
            ):
                r_denied = await client.get(
                    "/api/v1/admin/policies", headers=_bearer_headers(denied_role)
                )
                assert r_denied.status_code == 403, denied_role

            # 200 for steward, policy_owner, administrator
            for allowed_role in (
                UserRole.STEWARD,
                UserRole.POLICY_OWNER,
                UserRole.ADMINISTRATOR,
            ):
                r_ok = await client.get(
                    "/api/v1/admin/policies", headers=_bearer_headers(allowed_role)
                )
                assert r_ok.status_code == 200, allowed_role
                assert len(r_ok.json()) == 7
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_m07_list_admin_policies_filters_counts_and_canonical_allowed_next_statuses() -> None:
    """M-07: GET /api/v1/admin/policies returns counts, filters, and canonical transitions."""
    engine, session = _seed_seven_state_inventory_session()

    async def _override_get_db() -> AsyncIterator[_SQLiteLifecycleAsyncSession]:
        yield _SQLiteLifecycleAsyncSession(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = _bearer_headers(UserRole.ADMINISTRATOR)

            all_resp = await client.get("/api/v1/admin/policies", headers=headers)
            assert all_resp.status_code == 200
            items = {item["policy_version_id"]: item for item in all_resp.json()}
            assert len(items) == 7

            # Verify canonical allowed_next_statuses order for all 7 KNW 03 states.
            expected_allowed = {
                "PV-01-DRAFT": ["owner_reviewed", "withdrawn"],
                "PV-02-REV": ["draft", "approved", "withdrawn"],
                "PV-03-APP": ["scheduled", "effective", "withdrawn"],
                "PV-04-SCHED": ["effective", "withdrawn"],
                "PV-05-EFF": ["superseded", "withdrawn"],
                "PV-06-SUP": [],
                "PV-07-WD": [],
            }
            for pv_id, expected_next in expected_allowed.items():
                assert items[pv_id]["allowed_next_statuses"] == expected_next, pv_id

            # Verify non-tombstoned passage_count and critical_field_count + metadata.
            assert items["PV-01-DRAFT"]["passage_count"] == 2
            assert items["PV-01-DRAFT"]["critical_field_count"] == 1
            assert items["PV-04-SCHED"]["passage_count"] == 3
            assert items["PV-04-SCHED"]["critical_field_count"] == 2
            assert items["PV-04-SCHED"]["authority_tier"] == "sop"
            assert items["PV-04-SCHED"]["audience"] == ["reader", "sales"]

            # Filter: status=scheduled
            r_sched = await client.get(
                "/api/v1/admin/policies", params={"status": "scheduled"}, headers=headers
            )
            assert r_sched.status_code == 200
            assert [it["policy_version_id"] for it in r_sched.json()] == ["PV-04-SCHED"]

            # Filter: policy_family=customer_info_handling
            r_fam = await client.get(
                "/api/v1/admin/policies",
                params={"policy_family": "customer_info_handling"},
                headers=headers,
            )
            assert r_fam.status_code == 200
            assert {it["policy_version_id"] for it in r_fam.json()} == {
                "PV-04-SCHED",
                "PV-05-EFF",
                "PV-06-SUP",
            }

            # Filter: include_withdrawn=false
            r_no_wd = await client.get(
                "/api/v1/admin/policies",
                params={"include_withdrawn": "false"},
                headers=headers,
            )
            assert r_no_wd.status_code == 200
            assert len(r_no_wd.json()) == 6
            assert all(it["status"] != "withdrawn" for it in r_no_wd.json())

            # Filter: limit=2 and out-of-range boundaries (0, 201 -> 422)
            r_lim = await client.get(
                "/api/v1/admin/policies", params={"limit": 2}, headers=headers
            )
            assert r_lim.status_code == 200
            assert len(r_lim.json()) == 2
            assert (
                await client.get("/api/v1/admin/policies", params={"limit": 0}, headers=headers)
            ).status_code == 422
            assert (
                await client.get("/api/v1/admin/policies", params={"limit": 201}, headers=headers)
            ).status_code == 422
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_m07_full_seven_state_walkthrough_with_two_actor_sod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-07: complete 7-state KNW 03 walkthrough enforcing 2-actor SoD and auto-supersession."""
    _freeze_admin_clock(monkeypatch)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
        ChangeImpactReport.__table__,
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)

    actor_reviewer = AuthenticatedUser(
        user_id="owner-reviewer-01",
        email="reviewer01@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
    )
    actor_approver = AuthenticatedUser(
        user_id="owner-approver-02",
        email="approver02@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
    )

    with Session(engine) as session:
        session.add_all(
            [
                Document(
                    id="DOC-WALK",
                    title="Policy Walkthrough",
                    policy_family="commercial_quoting_approval",
                    owner="owner-reviewer-01",
                    source_ref="POL-WALK",
                ),
                DocumentVersion(
                    id="DV-WALK-1",
                    document_id="DOC-WALK",
                    recorded_at=VN_NOW - timedelta(days=10),
                    effective_from=VN_NOW - timedelta(days=9),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                DocumentVersion(
                    id="DV-WALK-2",
                    document_id="DOC-WALK",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(hours=1),
                    supersedes_version_id="DV-WALK-1",
                    status=PolicyLifecycleStatus.DRAFT.value,
                ),
                Policy(
                    id="POL-WALK",
                    title="Policy Walkthrough",
                    policy_family="commercial_quoting_approval",
                ),
                PolicyVersion(
                    id="PV-WALK-1",
                    policy_id="POL-WALK",
                    document_version_id="DV-WALK-1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=VN_NOW - timedelta(days=9),
                    recorded_at=VN_NOW - timedelta(days=10),
                    owner="owner-reviewer-01",
                ),
                PolicyVersion(
                    id="PV-WALK-2",
                    policy_id="POL-WALK",
                    document_version_id="DV-WALK-2",
                    supersedes_version_id="PV-WALK-1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.DRAFT.value,
                    effective_from=VN_NOW - timedelta(hours=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="owner-reviewer-01",
                ),
            ]
        )
        session.commit()

        db = _SQLiteLifecycleAsyncSession(session)
        service = AdminService()
        _stub_impact_only(service)
        purger = _FakeCachePurger()

        # 1. draft -> owner_reviewed by owner/reviewer actor.
        r1 = await service.transition_policy_status(
            db,
            actor_reviewer,
            "PV-WALK-2",
            PolicyLifecycleStatus.OWNER_REVIEWED,
            "Reviewed",
            purger,
        )
        assert (r1.previous_status, r1.current_status) == (
            PolicyLifecycleStatus.DRAFT,
            PolicyLifecycleStatus.OWNER_REVIEWED,
        )

        # 2. Same actor CANNOT approve (SoD); 2nd actor approves cleanly.
        with pytest.raises(AccessDenied, match="KNW 03 SoD"):
            await service.transition_policy_status(
                db,
                actor_reviewer,
                "PV-WALK-2",
                PolicyLifecycleStatus.APPROVED,
                "Self-approve",
                purger,
            )
        r2 = await service.transition_policy_status(
            db, actor_approver, "PV-WALK-2", PolicyLifecycleStatus.APPROVED, "Approved", purger
        )
        assert r2.current_status == PolicyLifecycleStatus.APPROVED

        # 3. Same reviewer CANNOT schedule (SoD); 2nd actor schedules cleanly.
        with pytest.raises(AccessDenied, match="KNW 03 SoD"):
            await service.transition_policy_status(
                db,
                actor_reviewer,
                "PV-WALK-2",
                PolicyLifecycleStatus.SCHEDULED,
                "Self-schedule",
                purger,
            )
        r3 = await service.transition_policy_status(
            db, actor_approver, "PV-WALK-2", PolicyLifecycleStatus.SCHEDULED, "Scheduled", purger
        )
        assert r3.current_status == PolicyLifecycleStatus.SCHEDULED

        # 4. Same reviewer CANNOT activate (SoD); 2nd actor activates & auto-supersedes PV-WALK-1.
        with pytest.raises(AccessDenied, match="KNW 03 SoD"):
            await service.transition_policy_status(
                db,
                actor_reviewer,
                "PV-WALK-2",
                PolicyLifecycleStatus.EFFECTIVE,
                "Self-activate",
                purger,
            )
        r4 = await service.transition_policy_status(
            db, actor_approver, "PV-WALK-2", PolicyLifecycleStatus.EFFECTIVE, "Activated", purger
        )
        assert r4.current_status == PolicyLifecycleStatus.EFFECTIVE
        assert (
            session.get(PolicyVersion, "PV-WALK-1").status
            == PolicyLifecycleStatus.SUPERSEDED.value
        )

        # 5. superseded is terminal in /transition; effective -> withdrawn succeeds on PV-WALK-2.
        with pytest.raises(SourceConflict, match="Illegal transition"):
            await service.transition_policy_status(
                db,
                actor_approver,
                "PV-WALK-1",
                PolicyLifecycleStatus.WITHDRAWN,
                "Superseded terminal check",
                purger,
            )
        r6 = await service.transition_policy_status(
            db, actor_approver, "PV-WALK-2", PolicyLifecycleStatus.WITHDRAWN, "Withdraw new", purger
        )
        assert r6.current_status == PolicyLifecycleStatus.WITHDRAWN

        # 6. Terminal withdrawn rejects any further transitions.
        with pytest.raises(SourceConflict, match="Illegal transition"):
            await service.transition_policy_status(
                db,
                actor_approver,
                "PV-WALK-2",
                PolicyLifecycleStatus.DRAFT,
                "Illegal revive",
                purger,
            )

        # Verify all 7 KNW 03 states were exercised across persisted PolicyLifecycleEvents.
        events = session.scalars(
            select(PolicyLifecycleEvent).order_by(PolicyLifecycleEvent.id.asc())
        ).all()
        states_seen = {e.from_status for e in events} | {e.to_status for e in events}
        assert {st.value for st in KNW03_LIFECYCLE_STATUSES}.issubset(states_seen)
    engine.dispose()


@pytest.mark.asyncio
async def test_m06_admin_withdraw_and_transition_withdrawn_evict_onnx_and_report_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-06: both /withdraw and /transition(..., WITHDRAWN) evict ONNX cache and emit telemetry."""
    _freeze_admin_clock(monkeypatch)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
        ChangeImpactReport.__table__,
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)

    embedder = LocalOnnxEmbedder.__new__(LocalOnnxEmbedder)
    embedder._passage_cache = OrderedDict(
        [
            (("PAS-WD-1", "d1"), "v1"),
            (("PAS-WD-2", "d2"), "v2"),
            (("PAS-TRANS-1", "d3"), "v3"),
            (("PAS-KEEP-1", "d4"), "v4"),
        ]
    )
    embedder._cache_epoch = 0
    embedder._lock = threading.Lock()
    monkeypatch.setattr(local_onnx_module, "_EMBEDDER_INSTANCE", embedder)

    with Session(engine) as session:
        session.add_all(
            [
                Document(
                    id="DOC-ONNX",
                    title="Policy ONNX",
                    policy_family="commercial_quoting_approval",
                    owner="owner-01",
                    source_ref="POL-ONNX",
                ),
                Policy(
                    id="POL-ONNX",
                    title="Policy ONNX",
                    policy_family="commercial_quoting_approval",
                ),
                DocumentVersion(
                    id="DV-WD",
                    document_id="DOC-ONNX",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(days=1),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                DocumentVersion(
                    id="DV-TRANS",
                    document_id="DOC-ONNX",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(days=1),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                DocumentVersion(
                    id="DV-KEEP",
                    document_id="DOC-ONNX",
                    recorded_at=VN_NOW - timedelta(days=2),
                    effective_from=VN_NOW - timedelta(days=1),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                PolicyVersion(
                    id="PV-WD",
                    policy_id="POL-ONNX",
                    document_version_id="DV-WD",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=VN_NOW - timedelta(days=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="owner-01",
                ),
                PolicyVersion(
                    id="PV-TRANS",
                    policy_id="POL-ONNX",
                    document_version_id="DV-TRANS",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=VN_NOW - timedelta(days=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="owner-01",
                ),
                PolicyVersion(
                    id="PV-KEEP",
                    policy_id="POL-ONNX",
                    document_version_id="DV-KEEP",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    effective_from=VN_NOW - timedelta(days=1),
                    recorded_at=VN_NOW - timedelta(days=2),
                    owner="owner-01",
                ),
                Passage(
                    id="PAS-WD-1",
                    document_id="DOC-ONNX",
                    document_version_id="DV-WD",
                    title="WD 1",
                    content="Withdraw me 1",
                    source_ref="POL-ONNX#1",
                    page_number=1,
                    clause_ref="1.1",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-WD-2",
                    document_id="DOC-ONNX",
                    document_version_id="DV-WD",
                    title="WD 2",
                    content="Withdraw me 2",
                    source_ref="POL-ONNX#2",
                    page_number=1,
                    clause_ref="1.2",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-TRANS-1",
                    document_id="DOC-ONNX",
                    document_version_id="DV-TRANS",
                    title="Trans 1",
                    content="Transition withdraw me",
                    source_ref="POL-ONNX#3",
                    page_number=1,
                    clause_ref="1.3",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-KEEP-1",
                    document_id="DOC-ONNX",
                    document_version_id="DV-KEEP",
                    title="Keep 1",
                    content="Stay cached",
                    source_ref="POL-ONNX#4",
                    page_number=1,
                    clause_ref="1.4",
                    scope="company:SN",
                    audience="reader",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
            ]
        )
        session.commit()

        service = AdminService()
        telemetry_log: list[dict[str, object]] = []
        real_trigger = service._trigger_cache_purge

        async def _spy_trigger(*args: Any, **kwargs: Any) -> dict[str, object]:
            res = await real_trigger(*args, **kwargs)
            telemetry_log.append(res)
            return res

        service._trigger_cache_purge = _spy_trigger  # type: ignore[method-assign]
        db = _SQLiteLifecycleAsyncSession(session)

        # 1. Immediate withdrawal path (/withdraw) evicts PAS-WD-1 & PAS-WD-2 (count == 2).
        await service.withdraw_policy_immediately(
            db,
            _policy_owner(),
            "PV-WD",
            "Immediate withdraw ONNX test",
            cache_purger=_FakeCachePurger(),
        )
        assert len(telemetry_log) == 1
        assert telemetry_log[0]["onnx_embeddings_evicted"] == 2
        assert {pid for pid, _ in embedder._passage_cache} == {"PAS-TRANS-1", "PAS-KEEP-1"}

        # 2. Lifecycle transition -> WITHDRAWN (/transition) evicts PAS-TRANS-1 (count == 1).
        await service.transition_policy_status(
            db,
            _policy_owner(),
            "PV-TRANS",
            PolicyLifecycleStatus.WITHDRAWN,
            "Transition withdraw ONNX test",
            cache_purger=_FakeCachePurger(),
        )
        assert len(telemetry_log) == 2
        assert telemetry_log[1]["onnx_embeddings_evicted"] == 1
        assert {pid for pid, _ in embedder._passage_cache} == {"PAS-KEEP-1"}

        # 3. Non-withdrawal transition (SUPERSEDED) leaves PAS-KEEP-1 cached without eviction.
        await service.transition_policy_status(
            db,
            _policy_owner(),
            "PV-KEEP",
            PolicyLifecycleStatus.SUPERSEDED,
            "Supersede without ONNX eviction",
            cache_purger=_FakeCachePurger(),
        )
        assert len(telemetry_log) == 2
        assert {pid for pid, _ in embedder._passage_cache} == {"PAS-KEEP-1"}
    engine.dispose()


def _serialize_csv_bytes(headers: tuple[str, ...], rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=headers, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _build_manifest_bytes(rows: list[dict[str, str]], source_type: str) -> bytes:
    record_type = "passage" if source_type == "passages" else "critical_field"
    fields = (
        (
            "passage_id",
            "document_id",
            "document_version_id",
            "clause_ref",
            "content",
            "scope",
            "status",
        )
        if source_type == "passages"
        else (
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
    )
    manifest_rows = []
    for row in rows:
        canonical = "|".join(row.get(k, "") for k in fields)
        manifest_rows.append(
            {
                "record_type": record_type,
                "record_id": row[fields[0]],
                "sha256_checksum": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                **{
                    col: ""
                    for col in MANIFEST_CSV_COLUMNS
                    if col not in {"record_type", "record_id", "sha256_checksum"}
                },
            }
        )
    return _serialize_csv_bytes(MANIFEST_CSV_COLUMNS, manifest_rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("reimport_mode", [BatchType.FULL_SNAPSHOT, BatchType.DELTA])
async def test_m03_csv_reimport_does_not_resurrect_live_withdrawn_policy(
    reimport_mode: BatchType,
) -> None:
    """M-03: CSV re-import with status=effective must not resurrect live-WITHDRAWN records."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        ImportBatch.__table__,
        ImportManifest.__table__,
        ImportRecord.__table__,
        QuarantineRow.__table__,
        Document.__table__,
        DocumentVersion.__table__,
        Policy.__table__,
        PolicyVersion.__table__,
        Passage.__table__,
        CriticalField.__table__,
        PolicyLifecycleEvent.__table__,
        ChangeImpactReport.__table__,
        AnswerPackageRecord.__table__,
        AnswerCitationRecord.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)

    passage_row = {
        "passage_id": "PAS-M03-01",
        "document_id": "DOC-M03",
        "document_version_id": "VER-001",
        "title": "Chính sách chiết khấu M03",
        "content": "Mức chiết khấu tối đa 5% cho đơn hàng tiêu chuẩn.",
        "source_ref": "docs/pol_m03.md",
        "page_number": "1",
        "clause_ref": "Điều 1",
        "language": "vi",
        "owner": "owner-01",
        "approver": "approver-01",
        "recorded_at": "2026-11-01T00:00:00+07:00",
        "published_at": "2026-11-01T00:00:00+07:00",
        "effective_from": "2026-11-01T00:00:00+07:00",
        "effective_to": "",
        "scope": (
            "company:SN;branch:all;role:sales;"
            "customer_group:b2b;product:all;transaction_scope:standard"
        ),
        "audience": "reader,steward",
        "status": "effective",
        "supersedes": "",
        "has_essential_attachments": "true",
        "record_action": "upsert",
    }
    cf_row = {
        "field_id": "CF-M03-01",
        "policy_id": "POL-M03",
        "policy_version_id": "PV-M03-01",
        "document_version_id": "DOC-M03:VER-001",
        "field_name": "Chiết khấu tối đa",
        "field_type": "number",
        "operator": "<=",
        "value": "5",
        "unit": "%",
        "currency": "",
        "approval_role": "policy_owner",
        "time_limit": "",
        "exception_condition": "",
        "required_documents": "",
        "effective_from": "2026-11-01T00:00:00+07:00",
        "effective_to": "",
        "scope": (
            "company:SN;branch:all;role:sales;"
            "customer_group:b2b;product:all;transaction_scope:standard"
        ),
        "audience": "reader,steward",
        "source_clause": "Điều 1",
        "owner": "owner-01",
        "approver": "approver-01",
        "status": "effective",
        "record_action": "upsert",
    }

    ingestion = IngestionService()
    admin_svc = AdminService()
    t0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
    t1 = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)

    with Session(engine) as session:
        db = _SQLiteLifecycleAsyncSession(session)

        init_pass_res = await ingestion.import_csv_bytes(
            db,
            _serialize_csv_bytes(PASSAGES_CSV_COLUMNS, [passage_row]),
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=1,
            manifest_bytes=_build_manifest_bytes([passage_row], "passages"),
            idempotency_key=f"m03-init-pass-{reimport_mode.value}",
            submitted_by="steward-01",
            batch_timestamp=t0,
        )
        assert init_pass_res.accepted_rows == 1 and init_pass_res.quarantined_rows == 0
        init_cf_res = await ingestion.import_csv_bytes(
            db,
            _serialize_csv_bytes(CRITICAL_FIELDS_CSV_COLUMNS, [cf_row]),
            source_type="critical_fields",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=1,
            manifest_bytes=_build_manifest_bytes([cf_row], "critical_fields"),
            idempotency_key=f"m03-init-cf-{reimport_mode.value}",
            submitted_by="steward-01",
            batch_timestamp=t0,
        )
        assert init_cf_res.accepted_rows == 1 and init_cf_res.quarantined_rows == 0

        # Live emergency withdrawal sets WITHDRAWN + withdrawal metadata on all 4 entities.
        withdraw_reason = "Emergency live withdrawal M-03"
        await admin_svc.withdraw_policy_immediately(
            db,
            _policy_owner(),
            "PV-M03-01",
            withdraw_reason,
            cache_purger=_FakeCachePurger(),
        )

        session.expire_all()
        pv_before = session.get(PolicyVersion, "PV-M03-01")
        pas_before = session.get(Passage, "PAS-M03-01")
        cf_before = session.get(CriticalField, "CF-M03-01")
        assert pv_before is not None and pas_before is not None and cf_before is not None
        orig_pv_eff_from = pv_before.effective_from
        orig_pv_eff_to = pv_before.effective_to
        orig_pas_withdrawn_at = pas_before.withdrawn_at
        orig_cf_withdrawn_at = cf_before.withdrawn_at
        assert orig_pas_withdrawn_at is not None and orig_cf_withdrawn_at is not None

        # Re-import CSV claiming status=effective with newer batch_timestamp & mutated fields.
        resurrect_passage = {
            **passage_row,
            "title": "Tampered title",
            "content": "Tampered content 99%",
            "audience": "reader,steward,administrator",
            "effective_from": "2026-11-24T00:00:00+07:00",
            "status": "effective",
        }
        resurrect_cf = {
            **cf_row,
            "value": "99",
            "owner": "tampered-owner",
            "audience": "reader,steward,administrator",
            "effective_from": "2026-11-24T00:00:00+07:00",
            "effective_to": "2027-12-31T23:59:59+07:00",
            "status": "effective",
        }
        reimport_pass_res = await ingestion.import_csv_bytes(
            db,
            _serialize_csv_bytes(PASSAGES_CSV_COLUMNS, [resurrect_passage]),
            source_type="passages",
            batch_type=reimport_mode,
            expected_rows=1,
            manifest_bytes=_build_manifest_bytes([resurrect_passage], "passages"),
            idempotency_key=f"m03-reimport-pass-{reimport_mode.value}",
            submitted_by="steward-02",
            batch_timestamp=t1,
        )
        assert reimport_pass_res.accepted_rows == 1 and reimport_pass_res.quarantined_rows == 0
        reimport_cf_res = await ingestion.import_csv_bytes(
            db,
            _serialize_csv_bytes(CRITICAL_FIELDS_CSV_COLUMNS, [resurrect_cf]),
            source_type="critical_fields",
            batch_type=reimport_mode,
            expected_rows=1,
            manifest_bytes=_build_manifest_bytes([resurrect_cf], "critical_fields"),
            idempotency_key=f"m03-reimport-cf-{reimport_mode.value}",
            submitted_by="steward-02",
            batch_timestamp=t1,
        )
        assert reimport_cf_res.accepted_rows == 1 and reimport_cf_res.quarantined_rows == 0

        session.expire_all()
        dv_after = session.get(DocumentVersion, "DOC-M03:VER-001")
        pv_after = session.get(PolicyVersion, "PV-M03-01")
        pas_after = session.get(Passage, "PAS-M03-01")
        cf_after = session.get(CriticalField, "CF-M03-01")
        assert dv_after is not None and dv_after.status == PolicyLifecycleStatus.WITHDRAWN.value
        assert pv_after is not None and pv_after.status == PolicyLifecycleStatus.WITHDRAWN.value
        assert pv_after.effective_from == orig_pv_eff_from
        assert pv_after.effective_to == orig_pv_eff_to
        assert pv_after.owner == "owner-01"
        assert pv_after.audience == "reader,steward"

        assert pas_after is not None
        assert pas_after.status == PolicyLifecycleStatus.WITHDRAWN.value
        assert pas_after.title == passage_row["title"]
        assert pas_after.content == passage_row["content"]
        assert pas_after.audience == passage_row["audience"]
        assert pas_after.withdrawn_at == orig_pas_withdrawn_at
        assert pas_after.withdrawn_by == _policy_owner().user_id
        assert pas_after.withdrawal_reason == withdraw_reason

        assert cf_after is not None
        assert cf_after.status == PolicyLifecycleStatus.WITHDRAWN.value
        assert cf_after.value == cf_row["value"]
        assert cf_after.audience == cf_row["audience"]
        assert cf_after.withdrawn_at == orig_cf_withdrawn_at
        assert cf_after.withdrawn_by == _policy_owner().user_id
        assert cf_after.withdrawal_reason == withdraw_reason
    engine.dispose()
