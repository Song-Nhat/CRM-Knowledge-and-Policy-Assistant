"""Regression tests for GitHub Issue #76 Gate G2 blockers (P0-A, P0-B, P0-C, P1-B)."""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from src.db import Base, get_db
from src.main import app
from src.modules.answer.schemas import AnswerPackage
from src.modules.answer.service import PipelineStageTimings
from src.modules.knowledge.ingestion.service import (
    MANIFEST_CSV_COLUMNS,
    PASSAGES_CSV_COLUMNS,
    IngestionService,
)
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.policy.models import Policy, PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate
from src.modules.policy.selection.schemas import ScopeDimensions
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser, get_current_user
from src.shared.contracts import HybridQuerySpec, PolicyGateDecision
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    BatchType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.scope import normalize_scope_value, parse_scope_6dim


class _AsyncSessionAdapter:
    """Thin async adapter over sync SQLite Session (matches repo test pattern)."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.bind = session.get_bind()

    @property
    def no_autoflush(self) -> Any:
        return self.session.no_autoflush

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self.session.execute(statement, params)
        return self.session.execute(statement)

    async def get(self, entity: Any, ident: Any) -> Any:
        return self.session.get(entity, ident)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    def add_all(self, entities: Any) -> None:
        self.session.add_all(entities)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


@contextmanager
def _sqlite_session() -> Iterator[AsyncSession]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield cast(AsyncSession, _AsyncSessionAdapter(session))
    finally:
        engine.dispose()


def _reader(audiences: frozenset[str] = frozenset({"sales", "all"})) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="reader-76",
        email="reader76@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=audiences,
    )


def _policy_owner() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="owner-76",
        email="owner76@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
        allowed_audiences=frozenset({"sales", "all"}),
    )


# ---------------------------------------------------------------------------
# P0-A: DAT 03 authority tier inference + scoped load_gate_inputs + DAT 05
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p0a_ingestion_infers_all_five_dat03_authority_tiers_and_upgrades_existing() -> None:
    svc = IngestionService()
    assert (
        svc._infer_authority_tier("DOC-003", "Chính sách bảo hành", "SOP-CRM-BH-01")
        == AuthorityTier.POLICY.value
    )
    passage_rows = [
        ("PAS-001", "DOC-001", "Chính sách báo giá", "Nội dung POL-001", "POL-001"),
        ("PAS-004", "DOC-004", "Quy trình xử lý", "Nội dung SOP", "SOP-004"),
        ("PAS-006", "DOC-006", "Hợp đồng nguyên tắc", "Nội dung HDNT", "HDNT-006"),
        ("PAS-007", "DOC-007", "Ghi chú nhân viên", "Nội dung note", "STAFF-NOTES-007"),
        ("PAS-010", "DOC-010", "Điều khoản hãng OEM", "Nội dung OEM", "OEM-TERMS-010"),
    ]
    csv_buf = io.StringIO()
    csv_writer = csv.DictWriter(csv_buf, fieldnames=list(PASSAGES_CSV_COLUMNS))
    csv_writer.writeheader()
    for pid, did, title, content, sref in passage_rows:
        csv_writer.writerow(
            {
                "passage_id": pid,
                "document_id": did,
                "document_version_id": "V1",
                "title": title,
                "content": content,
                "source_ref": sref,
                "page_number": "1",
                "clause_ref": "1.1",
                "language": "vi",
                "owner": "P3",
                "approver": "P2",
                "recorded_at": "2026-01-01T00:00:00+07:00",
                "published_at": "2026-01-01T00:00:00+07:00",
                "effective_from": "2026-01-01T00:00:00+07:00",
                "effective_to": "",
                "status": "effective",
                "supersedes": "",
                "scope": (
                    "company:SN;branch:all;role:all;"
                    "customer_group:all;product:all;transaction_scope:all"
                ),
                "audience": "reader",
                "has_essential_attachments": "true",
                "record_action": "upsert",
            }
        )
    csv_bytes = csv_buf.getvalue().encode("utf-8")
    manifest_buf = io.StringIO()
    writer = csv.DictWriter(manifest_buf, fieldnames=list(MANIFEST_CSV_COLUMNS))
    writer.writeheader()
    for raw_row in csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))):
        norm_row = svc._normalize_row(raw_row)
        writer.writerow(
            {
                "record_type": "passage",
                "record_id": norm_row["passage_id"],
                "document_id": norm_row["document_id"],
                "version_id": norm_row["document_version_id"],
                "status": norm_row["status"],
                "source_ref": norm_row["source_ref"],
                "source_uri": "",
                "source_uri_exists": "true",
                "dat08_has_essential_attachments": "true",
                "unicode_char_len": str(len(norm_row["content"] or "")),
                "sha256_checksum": svc._row_checksum(norm_row, "passages"),
                "reverified_by": "owner-76",
                "reverified_at_vn": "2026-02-01T00:00:00+07:00",
            }
        )
    manifest_bytes = manifest_buf.getvalue().encode("utf-8")

    with _sqlite_session() as db:
        # Pre-seed DOC-010 with legacy hardcoded "policy" to verify re-import upgrades it.
        db.add(
            Document(
                id="DOC-010",
                title="Legacy OEM",
                policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                authority_tier=AuthorityTier.POLICY.value,
                owner="P3",
                source_ref="OEM-TERMS-010",
            )
        )
        await db.commit()

        report = await svc.import_csv_bytes(
            db,
            csv_bytes,
            source_type="passages",
            batch_type=BatchType.FULL_SNAPSHOT,
            expected_rows=5,
            manifest_bytes=manifest_bytes,
            idempotency_key="issue76-p0a-passages",
            submitted_by="owner-76",
            batch_timestamp=datetime(2026, 2, 1, tzinfo=UTC),
        )
        assert report.imported_rows == 5, report.quarantine_issues
        await db.commit()

        docs = {
            doc.id: doc.authority_tier
            for doc in (await db.execute(select(Document))).scalars().all()
        }

    assert docs == {
        "DOC-001": AuthorityTier.POLICY.value,
        "DOC-004": AuthorityTier.SOP.value,
        "DOC-006": AuthorityTier.CUSTOMER_CONTRACT.value,
        "DOC-007": AuthorityTier.STAFF_NOTE.value,
        "DOC-010": AuthorityTier.MANUFACTURER_TERMS.value,
    }


@pytest.mark.asyncio
async def test_p0a_load_gate_inputs_does_not_pull_unretrieved_oem_version() -> None:
    eff = datetime(2026, 1, 1, tzinfo=UTC)
    with _sqlite_session() as db:
        db.add_all(
            [
                Document(
                    id="DOC-003",
                    title="Chính sách bảo hành",
                    policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                    authority_tier=AuthorityTier.POLICY.value,
                    owner="P3",
                    source_ref="POL-003",
                ),
                Document(
                    id="DOC-010",
                    title="Điều khoản hãng OEM",
                    policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                    authority_tier=AuthorityTier.MANUFACTURER_TERMS.value,
                    owner="P3",
                    source_ref="OEM-TERMS",
                ),
                DocumentVersion(
                    id="DOC-003:V1",
                    document_id="DOC-003",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                DocumentVersion(
                    id="DOC-010:V1",
                    document_id="DOC-010",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Policy(
                    id="POL-003",
                    title="Chính sách bảo hành",
                    policy_family=PolicyFamily.SERVICE_WARRANTY_ROUTING.value,
                ),
                PolicyVersion(
                    id="PV-003",
                    policy_id="POL-003",
                    document_version_id="DOC-003:V1",
                    scope="company:SN",
                    audience="all",
                    owner="P3",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                PolicyVersion(
                    id="PV-003-OEM",
                    policy_id="POL-003",
                    document_version_id="DOC-010:V1",
                    scope="company:SN",
                    audience="all",
                    owner="P3",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
            ]
        )
        await db.commit()

        policy_svc = PolicyService()
        candidates, _ = await policy_svc.load_gate_inputs_for_versions(
            db, _reader(), ["DOC-003:V1"]
        )

    assert [c.version_id for c in candidates] == ["DOC-003:V1"]
    res = policy_svc.evaluate_candidates(candidates, requested_date=date(2026, 6, 1))
    assert res.has_conflict is False
    assert res.hold_reason is None


def test_p0a_evaluate_candidates_distinguishes_tier_pairing_vs_true_conflict() -> None:
    svc = PolicyService()
    eff = datetime(2026, 1, 1, tzinfo=UTC)
    target = date(2026, 6, 1)

    pol_v1 = ApplicabilityCandidate(
        version_id="DOC-003:V1",
        policy_id="POL-003",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN",
    )
    pol_v2 = ApplicabilityCandidate(
        version_id="DOC-003:V2",
        policy_id="POL-003",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN",
    )
    sop_v1 = ApplicabilityCandidate(
        version_id="DOC-009:V1",
        policy_id="POL-003",
        authority_tier=AuthorityTier.SOP,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN",
    )
    oem_v1 = ApplicabilityCandidate(
        version_id="DOC-010:V1",
        policy_id="POL-003",
        authority_tier=AuthorityTier.MANUFACTURER_TERMS,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN",
    )
    contract_v1 = ApplicabilityCandidate(
        version_id="DOC-006:V1",
        policy_id="POL-003",
        authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN",
    )

    assert svc.evaluate_candidates([pol_v1, sop_v1], requested_date=target).has_conflict is False
    assert svc.evaluate_candidates([pol_v1, oem_v1], requested_date=target).has_conflict is False
    assert svc.evaluate_candidates([pol_v1, pol_v2], requested_date=target).has_conflict is True
    assert (
        svc.evaluate_candidates([pol_v1, contract_v1], requested_date=target).has_conflict is True
    )


# ---------------------------------------------------------------------------
# P0-B: Canonical company & role scope alias matching
# ---------------------------------------------------------------------------


def test_p0b_scope_aliases_match_songnhat_sn_and_cs_warranty_without_hold() -> None:
    assert normalize_scope_value("company", "SongNhat") == "sn"
    assert normalize_scope_value("role", "cs") == "crm"
    assert normalize_scope_value("role", "warranty") == "cskh"
    assert parse_scope_6dim("company:SongNhat;role:cs,warranty") == {
        "company": {"sn"},
        "role": {"crm", "cskh"},
    }

    sel = SelectionService()
    eff = datetime(2026, 1, 1, tzinfo=UTC)
    cand_crm = ApplicabilityCandidate(
        version_id="DOC-002:V1",
        policy_id="POL-002",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN;role:crm",
    )
    cand_cskh = ApplicabilityCandidate(
        version_id="DOC-003:V1",
        policy_id="POL-003",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:SN;role:cskh",
    )

    match_crm = sel.match_scope_6dim(
        cand_crm, ScopeDimensions(company="SongNhat", role="cs")
    )
    assert match_crm.matched is True
    assert match_crm.unmatched_dimensions == []

    match_cskh = sel.match_scope_6dim(
        cand_cskh, ScopeDimensions(company="SongNhat", role="warranty")
    )
    assert match_cskh.matched is True
    assert match_cskh.unmatched_dimensions == []

    gate_ok = PolicyGateDecision(
        governing_date=date(2026, 6, 1),
        timezone="Asia/Ho_Chi_Minh",
        is_historical=False,
        is_future_preview=False,
        applicable_version_ids=("DOC-002:V1",),
        has_conflict=False,
        can_proceed=True,
        hold_reason=None,
        critical_fields=(),
    )
    res = sel.run_selection(
        candidates=[cand_crm],
        dimensions=ScopeDimensions(company="SongNhat", role="cs"),
        all_critical_fields=[],
        gate_decision=gate_ok,
        requested_date=date(2026, 6, 1),
    )
    assert res.hold_decision.must_hold is False
    assert [m.version_id for m in res.scope_matches if m.matched] == ["DOC-002:V1"]


# ---------------------------------------------------------------------------
# P0-C: RetrievalService zero-lexical guard (no trigram noise)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p0c_retrieval_returns_empty_on_zero_lexical_and_no_vector_match() -> None:
    eff = datetime(2026, 1, 1, tzinfo=UTC)
    with _sqlite_session() as db:
        db.add_all(
            [
                Document(
                    id="DOC-001",
                    title="Chính sách chiết khấu",
                    policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL.value,
                    authority_tier=AuthorityTier.POLICY.value,
                    owner="P3",
                    source_ref="POL-001",
                ),
                DocumentVersion(
                    id="DOC-001:V1",
                    document_id="DOC-001",
                    recorded_at=eff,
                    effective_from=eff,
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                ),
                Passage(
                    id="PAS-001",
                    document_id="DOC-001",
                    document_version_id="DOC-001:V1",
                    title="Chính sách chiết khấu bán hàng",
                    content="Hạn mức chiết khấu tối đa 5% cho đơn hàng công nghiệp.",
                    source_ref="POL-001",
                    page_number=1,
                    clause_ref="1.1",
                    language="vi",
                    scope="company:SN",
                    audience="all",
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                    has_essential_attachments=True,
                    is_tombstoned=False,
                ),
            ]
        )
        await db.commit()

        retrieval = RetrievalService()
        positive_spec = HybridQuerySpec(
            query="hạn mức chiết khấu bán hàng",
            governing_date=date(2026, 6, 1),
            top_k=5,
        )
        positive_hits = await retrieval.search_hybrid(_reader(), positive_spec, db=db)
        assert [p.passage_id for p in positive_hits] == ["PAS-001"]

        off_topic_spec = HybridQuerySpec(
            query="quy định hoàn thuế xuất nhập khẩu châu âu",
            governing_date=date(2026, 6, 1),
            top_k=5,
        )
        hits = await retrieval.search_hybrid(_reader(), off_topic_spec, db=db)

    assert hits == []


# ---------------------------------------------------------------------------
# P1-B: HTTP 403 on allow_future_preview for reader; allowed for policy_owner
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p1b_future_preview_rbac_blocks_reader_403_and_allows_policy_owner() -> None:
    dummy_pkg = AnswerPackage(
        answer_id="ans-76",
        task_id="task-76",
        status=AnswerStatus.HOLD,
        original_question="Chính sách chiết khấu năm sau?",
        governing_date=date(2026, 12, 31),
        scope="company:SN",
        guidance_text="Chưa có dữ liệu hiệu lực.",
        citations=[],
        hold_reason="Test stub.",
        internal_use_warning="Chỉ sử dụng nội bộ.",
    )
    dummy_timings = PipelineStageTimings()

    async def _fake_db() -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    payload = {
        "question": "Chính sách chiết khấu năm sau?",
        "governing_date": "2026-12-31",
        "allow_future_preview": True,
    }

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Reader -> 403 on all 3 answer endpoints
            app.dependency_overrides[get_current_user] = lambda: _reader()
            for path in ("/api/v1/answer", "/api/v1/answer/follow-up", "/api/v1/answer/regenerate"):
                resp = await client.post(path, json=payload)
                assert resp.status_code == 403, f"Expected 403 on {path}, got {resp.status_code}"

            # Independent evaluator -> 403
            eval_user = AuthenticatedUser(
                user_id="s4-eval",
                email="eval@songnhat.vn",
                roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
                company="SN",
                branch="HCM",
                allowed_audiences=frozenset({"all"}),
            )
            app.dependency_overrides[get_current_user] = lambda: eval_user
            resp_eval = await client.post("/api/v1/answer", json=payload)
            assert resp_eval.status_code == 403

            # Policy Owner & Steward -> allowed (200)
            steward_user = AuthenticatedUser(
                user_id="p3-steward",
                email="steward@songnhat.vn",
                roles=frozenset({UserRole.STEWARD}),
                company="SN",
                branch="HCM",
                allowed_audiences=frozenset({"all", "steward"}),
            )
            def _make_user_override(u: AuthenticatedUser) -> Any:
                return lambda: u

            for priv_user in (_policy_owner(), steward_user):
                app.dependency_overrides[get_current_user] = _make_user_override(priv_user)
                with (
                    patch(
                        "src.modules.answer.router.admin_service.is_emergency_disabled",
                        new=AsyncMock(return_value=False),
                    ),
                    patch(
                        "src.modules.answer.router.service.execute_pipeline_with_timings",
                        new=AsyncMock(return_value=(dummy_pkg, dummy_timings)),
                    ),
                    patch(
                        "src.modules.answer.router._resolve_snapshot_age_hours",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    resp_priv = await client.post("/api/v1/answer", json=payload)
                    assert resp_priv.status_code == 200
    finally:
        app.dependency_overrides.clear()
