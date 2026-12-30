"""Regression tests for HOLD-01, HOLD-02, DRIFT-02, and DRIFT-03."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Table, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.db import Base
from src.modules.answer.schemas import AnswerCitation, AnswerPackage
from src.modules.answer.validation.service import ValidationService
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.models import AuthorityEntry, CriticalField, Policy, PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.schemas import ScopeDimensions
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService, has_authoritative_scope_conflict
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import PolicyGateDecision
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)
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


def _scope_str(
    *,
    company: str = "SN",
    branch: str = "all",
    role: str = "sales",
    customer_group: str = "b2b",
    product: str = "industrial",
    transaction_scope: str = "standard_discount",
) -> str:
    return (
        f"company:{company};branch:{branch};role:{role};"
        f"customer_group:{customer_group};product:{product};"
        f"transaction_scope:{transaction_scope}"
    )


@pytest.mark.parametrize(
    ("scope_a", "scope_b", "expected"),
    [
        # customer_group hierarchy and strict disjointness
        (
            _scope_str(customer_group="b2b"),
            _scope_str(customer_group="b2b_key_account"),
            True,
        ),
        (
            _scope_str(customer_group="b2b"),
            _scope_str(customer_group="factory_project"),
            True,
        ),
        (
            _scope_str(customer_group="b2b"),
            _scope_str(customer_group="oem"),
            False,
        ),
        (
            _scope_str(customer_group="b2b"),
            _scope_str(customer_group="b2c"),
            False,
        ),
        # product hierarchy and strict sibling disjointness
        (
            _scope_str(product="industrial"),
            _scope_str(product="mv_inverter"),
            True,
        ),
        (
            _scope_str(product="motor_3phase"),
            _scope_str(product="mv_inverter"),
            False,
        ),
        # role department family hierarchy and strict cross-dept disjointness
        (
            _scope_str(role="sales"),
            _scope_str(role="sales_manager"),
            True,
        ),
        (
            _scope_str(role="sales"),
            _scope_str(role="cskh"),
            False,
        ),
        # transaction_scope explicit conflict tags & parent-child coverage
        (
            _scope_str(transaction_scope="contract_conflict"),
            _scope_str(transaction_scope="standard_discount"),
            True,
        ),
        (
            _scope_str(transaction_scope="contract_conflict"),
            _scope_str(transaction_scope="contact_update"),
            True,
        ),
        (
            _scope_str(transaction_scope="oem_contract_conflict"),
            _scope_str(transaction_scope="warranty_intake"),
            True,
        ),
        (
            _scope_str(transaction_scope="vip_no_waiver_and_conflict"),
            _scope_str(transaction_scope="standard_discount"),
            True,
        ),
        (
            _scope_str(transaction_scope="tier1_internal_routing"),
            _scope_str(transaction_scope="warranty_intake"),
            True,
        ),
        (
            _scope_str(transaction_scope="standard_discount"),
            _scope_str(transaction_scope="contact_update"),
            False,
        ),
        # Strict company & branch isolation even when conflict tag is present
        (
            _scope_str(company="SN", transaction_scope="contract_conflict"),
            _scope_str(company="OTHER", transaction_scope="standard_discount"),
            False,
        ),
        (
            _scope_str(branch="HCM", transaction_scope="contract_conflict"),
            _scope_str(branch="HN", transaction_scope="standard_discount"),
            False,
        ),
    ],
)
def test_m03_scopes_overlap_6dim_hierarchical_and_conflict_matrix(
    scope_a: str,
    scope_b: str,
    expected: bool,
) -> None:
    """m-03: scopes_overlap_6dim obeys hierarchical parents, conflict tags, and symmetry."""
    assert scopes_overlap_6dim(scope_a, scope_b) is expected
    assert scopes_overlap_6dim(scope_b, scope_a) is expected


@pytest.mark.parametrize(
    ("case_name", "candidates", "expected_conflict"),
    [
        (
            "doc001_policy_vs_doc006_contract",
            [
                _cand(
                    version_id="DOC-001:VER-001",
                    policy_id="POL-001",
                    authority_tier=AuthorityTier.POLICY,
                    scope=_scope_str(
                        role="sales|sales_manager",
                        customer_group="b2b",
                        product="industrial|motor_3phase|mv_inverter",
                        transaction_scope="standard_discount|quote_renewal",
                    ),
                ),
                _cand(
                    version_id="DOC-006:DOC006-VER-001",
                    policy_id="POL-DOC:DOC-006",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="sales",
                        customer_group="b2b_key_account",
                        product="mv_inverter",
                        transaction_scope="contract_conflict",
                    ),
                ),
            ],
            True,
        ),
        (
            "doc002_policy_vs_doc008_contract",
            [
                _cand(
                    version_id="DOC-002:VER-001",
                    policy_id="POL-002",
                    authority_tier=AuthorityTier.POLICY,
                    scope=_scope_str(
                        role="crm",
                        customer_group="b2b",
                        product="all",
                        transaction_scope="contact_update|legal_update_under_500m",
                    ),
                ),
                _cand(
                    version_id="DOC-008:DOC008-VER-001",
                    policy_id="POL-DOC:DOC-008",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="crm",
                        customer_group="b2b_key_account",
                        product="all",
                        transaction_scope="contract_conflict",
                    ),
                ),
            ],
            True,
        ),
        (
            "contract_vs_sop_overlap",
            [
                _cand(
                    version_id="DOC-004:VER-001",
                    policy_id="POL-DOC:DOC-004",
                    authority_tier=AuthorityTier.SOP,
                    scope=_scope_str(
                        role="sales",
                        customer_group="b2b",
                        product="industrial",
                        transaction_scope="standard_discount",
                    ),
                ),
                _cand(
                    version_id="DOC-006:VER-001",
                    policy_id="POL-DOC:DOC-006",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="sales",
                        customer_group="b2b_key_account",
                        product="mv_inverter",
                        transaction_scope="contract_conflict",
                    ),
                ),
            ],
            True,
        ),
        (
            "contract_vs_manufacturer_terms_overlap",
            [
                _cand(
                    version_id="DOC-010:VER-001",
                    policy_id="POL-DOC:DOC-010",
                    authority_tier=AuthorityTier.MANUFACTURER_TERMS,
                    scope=_scope_str(
                        role="cskh",
                        customer_group="b2b",
                        product="industrial",
                        transaction_scope="oem_contract_conflict",
                    ),
                ),
                _cand(
                    version_id="DOC-011:VER-001",
                    policy_id="POL-DOC:DOC-011",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="cskh",
                        customer_group="b2b_key_account",
                        product="mv_inverter",
                        transaction_scope="warranty_intake",
                    ),
                ),
            ],
            True,
        ),
        (
            "contract_vs_contract_distinct_policies_overlap",
            [
                _cand(
                    version_id="DOC-006:VER-001",
                    policy_id="POL-DOC:DOC-006",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="sales",
                        customer_group="b2b_key_account",
                        product="industrial",
                        transaction_scope="contract_conflict",
                    ),
                ),
                _cand(
                    version_id="DOC-007:VER-001",
                    policy_id="POL-DOC:DOC-007",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(
                        role="sales_manager",
                        customer_group="b2b",
                        product="mv_inverter",
                        transaction_scope="standard_discount",
                    ),
                ),
            ],
            True,
        ),
        (
            "policy_vs_manufacturer_terms_preserves_issue_78",
            [
                _cand(
                    version_id="DOC-003:VER-001",
                    policy_id="POL-003",
                    authority_tier=AuthorityTier.POLICY,
                    scope=_scope_str(
                        role="cskh",
                        customer_group="b2b",
                        product="industrial",
                        transaction_scope="warranty_intake",
                    ),
                ),
                _cand(
                    version_id="DOC-010:VER-001",
                    policy_id="POL-DOC:DOC-010",
                    authority_tier=AuthorityTier.MANUFACTURER_TERMS,
                    scope=_scope_str(
                        role="cskh",
                        customer_group="b2b",
                        product="industrial",
                        transaction_scope="warranty_intake",
                    ),
                ),
            ],
            False,
        ),
        (
            "contract_vs_staff_note_non_conflict",
            [
                _cand(
                    version_id="DOC-006:VER-001",
                    policy_id="POL-DOC:DOC-006",
                    authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
                    scope=_scope_str(transaction_scope="contract_conflict"),
                ),
                _cand(
                    version_id="NOTE-001:VER-001",
                    policy_id="POL-NOTE",
                    authority_tier=AuthorityTier.STAFF_NOTE,
                    scope=_scope_str(transaction_scope="standard_discount"),
                ),
            ],
            False,
        ),
    ],
)
def test_m03_has_authoritative_scope_conflict_matrix_and_service_parity(
    case_name: str,
    candidates: list[ApplicabilityCandidate],
    expected_conflict: bool,
) -> None:
    """m-03: shared conflict helper matches PolicyService.evaluate_candidates & SelectionService."""
    _ = case_name
    assert has_authoritative_scope_conflict(candidates) is expected_conflict

    policy_svc = PolicyService()
    gate = policy_svc.evaluate_candidates(
        candidates,
        requested_date=date(2026, 6, 1),
    )
    assert gate.has_conflict is expected_conflict

    selection_svc = SelectionService()
    neutral_gate = PolicyGateDecision(
        governing_date=date(2026, 6, 1),
        timezone="Asia/Ho_Chi_Minh",
        is_historical=False,
        is_future_preview=False,
        applicable_version_ids=tuple(c.version_id for c in candidates),
        has_conflict=False,
        can_proceed=True,
    )
    hold = selection_svc.evaluate_hold(
        neutral_gate,
        [],
        applicable_version_ids=[c.version_id for c in candidates],
        matched_candidates=candidates,
    )
    has_dat05_trigger = any(t.code == "DAT05_SOURCE_CONFLICT" for t in hold.triggers)
    assert has_dat05_trigger is expected_conflict


def _cf021_fx(
    *,
    source_clause: str = "Điều 4.2, trang 4 (PAS-036 / QBG-01-12)",
    document_version_id: str = "DOC-001:VER-001",
) -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id="CF-021",
        policy_id="POL-001",
        policy_version_id="PV-001",
        document_version_id=document_version_id,
        field_name="tỷ giá quy đổi USD",
        field_type=CriticalFieldType.CURRENCY,
        operator=ComparisonOperator.EQ,
        value="25000",
        unit="VND",
        currency="VND",
        approval_role="sales",
        source_clause=source_clause,
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


def test_m03_paired_version_clause_prevents_cross_doc_cf021_false_positive() -> None:
    """m-03: paired (dv_id, clause) stops DOC-006 Điều 4.2 triggering DOC-001 CF-021."""
    validator = ValidationService()
    cf021 = _cf021_fx()
    guidance = (
        "Theo Điều 2.1 Chính sách Báo giá, mức chiết khấu chuẩn tối đa là 10%. "
        "Lưu ý Điều 4.2 Hợp đồng khung quy định riêng về điều kiện thương mại."
    )

    # Paired check: DOC-001 cited only on Điều 2.1, DOC-006 cited on Điều 4.2 Hợp đồng khung.
    # CF-021 belongs to DOC-001 Điều 4.2 -> MUST NOT false-positive.
    errors = validator.verify_critical_fields_integrity(
        guidance,
        [cf021],
        cited_clause_refs={"Điều 2.1", "Điều 4.2 Hợp đồng khung"},
        cited_document_version_ids={"DOC-001:VER-001", "DOC-006:DOC006-VER-001"},
        cited_version_clause_pairs={
            ("DOC-001:VER-001", "Điều 2.1"),
            ("DOC-006:DOC006-VER-001", "Điều 4.2 Hợp đồng khung"),
        },
    )
    assert errors == ()

    # End-to-end verify_final_delivery passes cleanly without false positive HOLD.
    pas_doc1 = PassageSummary(
        passage_id="PAS-004",
        document_id="DOC-001",
        document_version_id="DOC-001:VER-001",
        title="Chính sách Báo giá",
        content="Mức chiết khấu chuẩn tối đa là 10% theo Điều 2.1.",
        source_ref="DOC-001#2.1",
        page_number=1,
        clause_ref="Điều 2.1",
        language="vi",
        scope=_scope_str(),
        audience=["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
    )
    pas_doc6 = PassageSummary(
        passage_id="PAS-055",
        document_id="DOC-006",
        document_version_id="DOC-006:DOC006-VER-001",
        title="Hợp đồng khung",
        content="Điều kiện thương mại riêng theo Điều 4.2 Hợp đồng khung.",
        source_ref="DOC-006#4.2",
        page_number=2,
        clause_ref="Điều 4.2 Hợp đồng khung",
        language="vi",
        scope=_scope_str(customer_group="b2b_key_account", transaction_scope="contract_conflict"),
        audience=["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
    )
    package = AnswerPackage(
        answer_id="ANS-M03-CROSS",
        task_id="TASK-M03-CROSS",
        status=AnswerStatus.ANSWERED,
        original_question="Chiết khấu chuẩn và điều khoản hợp đồng khung?",
        governing_date=date(2026, 6, 1),
        scope=_scope_str(),
        guidance_text=guidance,
        verbatim_quotes=[pas_doc1.content],
        citations=[
            AnswerCitation(
                document_id="DOC-001",
                document_version_id="DOC-001:VER-001",
                passage_id="PAS-004",
                title=pas_doc1.title,
                page_number=1,
                clause_ref="Điều 2.1",
                quoted_text=pas_doc1.content,
                evidence_url="/evidence?passage_id=PAS-004",
            ),
            AnswerCitation(
                document_id="DOC-006",
                document_version_id="DOC-006:DOC006-VER-001",
                passage_id="PAS-055",
                title=pas_doc6.title,
                page_number=2,
                clause_ref="Điều 4.2 Hợp đồng khung",
                quoted_text=pas_doc6.content,
                evidence_url="/evidence?passage_id=PAS-055",
            ),
        ],
        critical_fields=[cf021],
        internal_use_warning="Nội bộ.",
    )
    delivered = validator.verify_final_delivery(
        _reader(),
        package,
        {"PAS-004": pas_doc1, "PAS-055": pas_doc6},
    )
    assert delivered.status == AnswerStatus.ANSWERED
    assert len(delivered.citations) == 2


def test_m03_paired_version_clause_catches_mismatch_empty_blank_and_legacy() -> None:
    """m-03: same-doc CF mismatch, empty-pairs fail-closed, blank clause, and legacy fallback."""
    validator = ValidationService()
    cf021 = _cf021_fx()
    guidance_missing_fx = "Áp dụng chiết khấu chuẩn 10% theo Điều 4.2."

    # 1. Same-doc citation on DOC-001 Điều 4.2 without 25000 MUST fail closed.
    same_doc_errors = validator.verify_critical_fields_integrity(
        guidance_missing_fx,
        [cf021],
        cited_version_clause_pairs={("DOC-001:VER-001", "Điều 4.2")},
    )
    assert len(same_doc_errors) == 1
    assert "tỷ giá quy đổi USD" in same_doc_errors[0]

    # End-to-end verify_final_delivery also fails closed to HOLD with 0 citations.
    pas_doc1_42 = PassageSummary(
        passage_id="PAS-036",
        document_id="DOC-001",
        document_version_id="DOC-001:VER-001",
        title="Chính sách Báo giá",
        content="Áp dụng tỷ giá quy đổi 25,000 VND/USD theo Điều 4.2.",
        source_ref="DOC-001#4.2",
        page_number=4,
        clause_ref="Điều 4.2",
        language="vi",
        scope=_scope_str(),
        audience=["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
    )
    bad_package = AnswerPackage(
        answer_id="ANS-M03-BAD",
        task_id="TASK-M03-BAD",
        status=AnswerStatus.ANSWERED,
        original_question="Tỷ giá quy đổi báo giá USD?",
        governing_date=date(2026, 6, 1),
        scope=_scope_str(),
        guidance_text=guidance_missing_fx,
        verbatim_quotes=[pas_doc1_42.content],
        citations=[
            AnswerCitation(
                document_id="DOC-001",
                document_version_id="DOC-001:VER-001",
                passage_id="PAS-036",
                title=pas_doc1_42.title,
                page_number=4,
                clause_ref="Điều 4.2",
                quoted_text=pas_doc1_42.content,
                evidence_url="/evidence?passage_id=PAS-036",
            )
        ],
        critical_fields=[cf021],
        internal_use_warning="Nội bộ.",
    )
    failed_delivery = validator.verify_final_delivery(
        _reader(), bad_package, {"PAS-036": pas_doc1_42}
    )
    assert failed_delivery.status == AnswerStatus.HOLD
    assert failed_delivery.citations == []

    # 2. Empty cited_version_clause_pairs (or blank pairs) fails closed (does not skip CF check).
    assert len(
        validator.verify_critical_fields_integrity(
            guidance_missing_fx, [cf021], cited_version_clause_pairs=set()
        )
    ) == 1
    assert len(
        validator.verify_critical_fields_integrity(
            guidance_missing_fx, [cf021], cited_version_clause_pairs={(" ", " ")}
        )
    ) == 1

    # 3. Blank source_clause: matches when cf.document_version_id is cited or empty; skips other DV.
    cf_blank_same_dv = _cf021_fx(source_clause="", document_version_id="DOC-001:VER-001")
    cf_blank_other_dv = _cf021_fx(source_clause="", document_version_id="DOC-999:VER-001")
    cf_blank_empty_dv = _cf021_fx(source_clause="", document_version_id="")
    pairs = {("DOC-001:VER-001", "Điều 2.1")}
    assert len(
        validator.verify_critical_fields_integrity(
            guidance_missing_fx, [cf_blank_same_dv], cited_version_clause_pairs=pairs
        )
    ) == 1
    assert (
        validator.verify_critical_fields_integrity(
            guidance_missing_fx, [cf_blank_other_dv], cited_version_clause_pairs=pairs
        )
        == ()
    )
    assert len(
        validator.verify_critical_fields_integrity(
            guidance_missing_fx, [cf_blank_empty_dv], cited_version_clause_pairs=pairs
        )
    ) == 1

    # 4. Legacy cited_version_clause_pairs=None fallback preserves backward compatibility.
    assert len(
        validator.verify_critical_fields_integrity(
            guidance_missing_fx,
            [cf021],
            cited_clause_refs={"Điều 4.2"},
            cited_document_version_ids={"DOC-001:VER-001"},
            cited_version_clause_pairs=None,
        )
    ) == 1
    assert (
        validator.verify_critical_fields_integrity(
            guidance_missing_fx,
            [cf021],
            cited_clause_refs={"Điều 4.2"},
            cited_document_version_ids={"DOC-006:DOC006-VER-001"},
            cited_version_clause_pairs=None,
        )
        == ()
    )
