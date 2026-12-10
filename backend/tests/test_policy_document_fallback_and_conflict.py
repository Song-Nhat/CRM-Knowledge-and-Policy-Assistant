"""Regression tests for HOLD-01, HOLD-02, DRIFT-02, and DRIFT-03."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Table, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.db import Base
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.policy.models import AuthorityEntry, CriticalField, Policy, PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate
from src.modules.policy.selection.schemas import ScopeDimensions
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.enums import AuthorityTier, PolicyFamily, PolicyLifecycleStatus, UserRole
from src.shared.scope import scopes_overlap_6dim

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class _AsyncSessionAdapter:
    """Minimal AsyncSession adapter over an isolated in-memory SQLite Session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)

    def add_all(self, instances):
        self.session.add_all(instances)

    async def commit(self):
        self.session.commit()


@pytest.fixture
def db_session() -> _AsyncSessionAdapter:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, Document.__table__),
            cast(Table, DocumentVersion.__table__),
            cast(Table, Passage.__table__),
            cast(Table, Policy.__table__),
            cast(Table, PolicyVersion.__table__),
            cast(Table, CriticalField.__table__),
            cast(Table, AuthorityEntry.__table__),
        ],
    )
    return _AsyncSessionAdapter(Session(engine))


def _reader() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="p1-test",
        email="p1@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader", "sales", "cskh"}),
    )


def _cand(
    *,
    version_id: str,
    policy_id: str | None,
    authority_tier: AuthorityTier,
    scope: str,
    status: PolicyLifecycleStatus = PolicyLifecycleStatus.EFFECTIVE,
) -> ApplicabilityCandidate:
    return ApplicabilityCandidate(
        version_id=version_id,
        policy_id=policy_id,
        authority_tier=authority_tier,
        status=status,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
        effective_to=None,
        scope=scope,
    )


def test_scopes_overlap_6dim_detects_disjoint_and_overlapping_scopes() -> None:
    """Disjoint product/customer_group/transaction_scope must NOT be treated as overlapping."""
    doc_001 = (
        "company:SN;branch:all;role:sales;customer_group:b2b;"
        "product:motor_3phase;transaction_scope:volume_quotation"
    )
    doc_006 = (
        "company:SN;branch:all;role:sales;customer_group:b2b_key_account;"
        "product:mv_inverter;transaction_scope:contract_conflict"
    )
    doc_001_overlap = (
        "company:SN;branch:all;role:sales;customer_group:b2b;"
        "product:mv_inverter;transaction_scope:all"
    )
    assert scopes_overlap_6dim(doc_001, doc_006) is False
    assert scopes_overlap_6dim(doc_001_overlap, doc_006) is True


def test_selection_request_wildcard_matches_specific_policy_dim() -> None:
    """SelectionService must treat request 'all'/'*' symmetrically with scope_matches_filter."""
    svc = SelectionService()
    cand = _cand(
        version_id="DOC-004:DOC004-VER-001",
        policy_id="commercial_quoting_approval::DOC-004",
        authority_tier=AuthorityTier.SOP,
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b;"
            "product:industrial;transaction_scope:standard_discount"
        ),
    )
    res = svc.match_scope_6dim(
        cand,
        ScopeDimensions(
            company="SN",
            branch="all",
            role="all",
            customer_category="all",
            product="*",
            transaction_scope="tất cả",
        ),
    )
    assert res.matched is True
    assert res.unmatched_dimensions == []


def test_evaluate_candidates_ignores_false_dat05_for_disjoint_contract_vs_policy() -> None:
    """Non-overlapping contract & policy retrieved together must NOT trigger DAT 05 Hold."""
    svc = PolicyService()
    c_policy = _cand(
        version_id="DOC-001:VER-001",
        policy_id="commercial_quoting_approval::DOC-001",
        authority_tier=AuthorityTier.POLICY,
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b;"
            "product:motor_3phase;transaction_scope:volume_quotation"
        ),
    )
    c_contract = _cand(
        version_id="DOC-006:DOC006-VER-001",
        policy_id="commercial_quoting_approval::DOC-006",
        authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b_key_account;"
            "product:mv_inverter;transaction_scope:contract_conflict"
        ),
    )
    result = svc.evaluate_candidates(
        [c_policy, c_contract],
        requested_date=datetime(2026, 6, 1, tzinfo=VN_TZ).date(),
    )
    assert result.has_conflict is False


def test_evaluate_candidates_still_holds_overlapping_contract_vs_policy() -> None:
    """True overlapping customer_contract vs policy MUST still trigger DAT 05 Hold."""
    svc = PolicyService()
    c_policy = _cand(
        version_id="DOC-001:VER-001",
        policy_id="commercial_quoting_approval::DOC-001",
        authority_tier=AuthorityTier.POLICY,
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b;"
            "product:mv_inverter;transaction_scope:all"
        ),
    )
    c_contract = _cand(
        version_id="DOC-006:DOC006-VER-001",
        policy_id="commercial_quoting_approval::DOC-006",
        authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
        scope=(
            "company:SN;branch:all;role:sales;customer_group:b2b_key_account;"
            "product:mv_inverter;transaction_scope:contract_conflict"
        ),
    )
    result = svc.evaluate_candidates(
        [c_policy, c_contract],
        requested_date=datetime(2026, 6, 1, tzinfo=VN_TZ).date(),
    )
    assert result.has_conflict is True
    assert result.hold_reason and "DAT 05" in result.hold_reason


@pytest.mark.asyncio
async def test_load_gate_inputs_synthesizes_document_version_fallback(
    db_session: _AsyncSessionAdapter,
) -> None:
    """Effective DocumentVersion without PolicyVersion (e.g. DOC-004 SOP) must load cleanly."""
    doc = Document(
        id="DOC-004-FALLBACK",
        title="SOP Chiết khấu",
        policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
        authority_tier=AuthorityTier.SOP.value,
        owner="P3",
        source_ref="data/g1/sources/DOC-004.md",
    )
    dv = DocumentVersion(
        id="DOC-004-FALLBACK:VER-1",
        document_id="DOC-004-FALLBACK",
        recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )
    pas = Passage(
        id="PAS-004-FB-1",
        document_id="DOC-004-FALLBACK",
        document_version_id="DOC-004-FALLBACK:VER-1",
        title="SOP Chiết khấu",
        content="Nội dung SOP chiết khấu tiêu chuẩn.",
        source_ref="data/g1/sources/DOC-004.md",
        page_number=1,
        clause_ref="Mục 1",
        language="vi",
        scope="company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
        audience="reader,sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        has_essential_attachments=True,
        is_tombstoned=False,
    )
    db_session.add_all([doc, dv, pas])
    await db_session.commit()

    svc = PolicyService()
    candidates, critical_fields = await svc.load_gate_inputs_for_versions(
        db_session,
        _reader(),
        ["DOC-004-FALLBACK:VER-1"],
    )
    assert critical_fields == []
    assert len(candidates) == 1
    assert candidates[0].version_id == "DOC-004-FALLBACK:VER-1"
    assert candidates[0].authority_tier == AuthorityTier.SOP
    assert candidates[0].status == PolicyLifecycleStatus.EFFECTIVE
    assert "b2b" in candidates[0].scope


@pytest.mark.asyncio
async def test_load_gate_inputs_policy_version_withdrawn_wins_over_document_version(
    db_session: _AsyncSessionAdapter,
) -> None:
    """If PolicyVersion exists and is WITHDRAWN, DocumentVersion fallback MUST NOT revive it."""
    doc = Document(
        id="DOC-WD-TEST",
        title="Withdrawn Policy",
        policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
        authority_tier=AuthorityTier.POLICY.value,
        owner="P3",
        source_ref="POL-WD",
    )
    dv = DocumentVersion(
        id="DOC-WD-TEST:V1",
        document_id="DOC-WD-TEST",
        recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )
    pas = Passage(
        id="PAS-WD-TEST-1",
        document_id="DOC-WD-TEST",
        document_version_id="DOC-WD-TEST:V1",
        title="Withdrawn passage",
        content="Nội dung đã thu hồi.",
        source_ref="POL-WD",
        page_number=1,
        clause_ref="Điều 1",
        language="vi",
        scope="company:SN;branch:all",
        audience="reader,sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        has_essential_attachments=True,
        is_tombstoned=False,
    )
    pol = Policy(
        id="POL-WD-TEST",
        title="Withdrawn Policy",
        policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
    )
    pv = PolicyVersion(
        id="PV-WD-TEST",
        policy_id="POL-WD-TEST",
        document_version_id="DOC-WD-TEST:V1",
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
        recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
        owner="P3",
        scope="company:SN;branch:all",
        audience="reader,sales",
        status=PolicyLifecycleStatus.WITHDRAWN.value,
    )
    db_session.add_all([doc, dv, pas, pol, pv])
    await db_session.commit()

    # Sanity verify PV exists in session
    assert (await db_session.execute(select(PolicyVersion))).scalars().first() is not None

    svc = PolicyService()
    candidates, _ = await svc.load_gate_inputs_for_versions(
        db_session,
        _reader(),
        ["DOC-WD-TEST:V1"],
    )
    assert candidates == []
