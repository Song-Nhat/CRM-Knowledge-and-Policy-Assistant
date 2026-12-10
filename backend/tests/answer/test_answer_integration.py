"""Pre-RC (CKPA-101) regression tests for critical-field resolution & answer persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.db import Base, get_db
from src.main import app
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.knowledge.change_impact import ChangeImpactService
from src.modules.knowledge.ingestion.models import ImportBatch
from src.modules.knowledge.ingestion.service import IngestionService
from src.modules.knowledge.models import ChangeImpactReport, Document, DocumentVersion, Passage
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.shared.auth import AuthenticatedUser, create_access_token
from src.shared.contracts import LLMGenerationResult
from src.shared.enums import UserRole
from src.shared.exceptions import SourceConflict


def _make_doc(doc_id: str, policy_family: str, source_ref: str) -> Document:
    return Document(
        id=doc_id,
        title=f"Title {doc_id}",
        policy_family=policy_family,
        authority_tier="policy",
        owner="Policy Owner",
        source_ref=source_ref,
    )


def _make_ver(doc_id: str, ver_suffix: str = "VER-001") -> DocumentVersion:
    now = datetime(2026, 11, 6, 2, 0, tzinfo=UTC)
    return DocumentVersion(
        id=f"{doc_id}:{ver_suffix}",
        document_id=doc_id,
        recorded_at=now,
        effective_from=now,
        status="effective",
    )


def test_critical_field_version_resolves_across_multi_doc_corpus_by_policy_and_passage() -> None:
    """Resolve VER-001 unambiguously across 11 docs using document_id, policy_id, and PAS-xxx."""
    svc = IngestionService()
    docs = {
        "DOC-001": _make_doc("DOC-001", "quotation_discount_approval", "POL-001 / DOC-001.docx"),
        "DOC-002": _make_doc("DOC-002", "quotation_discount_approval", "POL-001 / DOC-002.docx"),
        "DOC-005": _make_doc("DOC-005", "customer_data_handling", "POL-002 / DOC-005.docx"),
        "DOC-009": _make_doc("DOC-009", "warranty_returns_exceptions", "POL-003 / DOC-009.docx"),
    }
    versions = {f"{doc_id}:VER-001": _make_ver(doc_id, "VER-001") for doc_id in docs}
    passage_versions = {
        "PAS-004": "DOC-001:VER-001",
        "PAS-010": "DOC-002:VER-001",
        "PAS-050": "DOC-005:VER-001",
    }

    # 1) Unique policy family match (POL-002 -> DOC-005:VER-001)
    doc_id, ver_id = svc._resolve_critical_field_document_version(
        {"policy_id": "POL-002", "document_version_id": "VER-001", "source_clause": "Điều 3"},
        versions,
        known_documents=docs,
        known_passage_versions=passage_versions,
    )
    assert (doc_id, ver_id) == ("DOC-005", "DOC-005:VER-001")

    # 2) Multi-doc policy family narrowed via PAS-004 in source_clause
    doc_id, ver_id = svc._resolve_critical_field_document_version(
        {
            "policy_id": "POL-001",
            "document_version_id": "VER-001",
            "source_clause": "Điều 2.1, trang 1 (PAS-004 / QBG-01-04)",
        },
        versions,
        known_documents=docs,
        known_passage_versions=passage_versions,
    )
    assert (doc_id, ver_id) == ("DOC-001", "DOC-001:VER-001")

    # 3) Explicit document_id resolves directly even with multiple VER-001 docs
    doc_id, ver_id = svc._resolve_critical_field_document_version(
        {
            "document_id": "DOC-002",
            "policy_id": "POL-001",
            "document_version_id": "VER-001",
        },
        versions,
        known_documents=docs,
        known_passage_versions=passage_versions,
    )
    assert (doc_id, ver_id) == ("DOC-002", "DOC-002:VER-001")

    # 4) Still fails closed with SourceConflict when genuinely ambiguous within POL-001
    with pytest.raises(SourceConflict, match="matches multiple authoritative document versions"):
        svc._resolve_critical_field_document_version(
            {
                "policy_id": "POL-001",
                "document_version_id": "VER-001",
                "source_clause": "Điều chung không nêu mã đoạn",
            },
            versions,
            known_documents=docs,
            known_passage_versions=passage_versions,
        )


class _AsyncSessionAdapter:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


@pytest.mark.asyncio
async def test_post_answer_persists_record_and_withdraw_marks_it_stale() -> None:
    """POST /api/v1/answer persists AnswerPackageRecord + AnswerCitationRecord for KNW 04 stale."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            Document.__table__,
            DocumentVersion.__table__,
            Passage.__table__,
            Policy.__table__,
            PolicyVersion.__table__,
            CriticalField.__table__,
            AuditLog.__table__,
            UsageCostMeter.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ChangeImpactReport.__table__,
            ImportBatch.__table__,
        ],
    )
    now = datetime(2026, 11, 6, 2, 0, tzinfo=UTC)
    with Session(engine) as seed:
        seed.add(_make_doc("DOC-007", "commercial_quoting_approval", "POL-001 / DOC-007.docx"))
        seed.add(_make_ver("DOC-007", "VER-001"))
        seed.add(
            Passage(
                id="PAS-070",
                document_id="DOC-007",
                document_version_id="DOC-007:VER-001",
                title="Chính sách chiết khấu hiện hành",
                content=(
                    "Mức chiết khấu tối đa cho đơn hàng tiêu chuẩn là 10% "
                    "do Trưởng phòng duyệt."
                ),
                source_ref="POL-001 / DOC-007.docx",
                page_number=1,
                clause_ref="Điều 1",
                language="vi",
                scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
                audience="reader,policy_owner,steward,administrator",
                status="effective",
                has_essential_attachments=True,
                is_tombstoned=False,
            )
        )
        seed.add(
            Policy(
                id="POL-001",
                title="Chính sách chiết khấu",
                policy_family="commercial_quoting_approval",
            )
        )
        seed.add(
            PolicyVersion(
                id="PVER-007",
                policy_id="POL-001",
                document_version_id="DOC-007:VER-001",
                scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
                audience="reader,policy_owner,steward,administrator",
                status="effective",
                effective_from=now,
                recorded_at=now,
                owner="Policy Owner",
            )
        )
        seed.add(
            CriticalField(
                id="CF-007",
                policy_id="POL-001",
                policy_version_id="PVER-007",
                document_version_id="DOC-007:VER-001",
                field_name="max_discount_pct",
                field_type="number",
                operator="<=",
                value="10",
                unit="%",
                approval_role="Trưởng phòng Kinh doanh",
                source_clause="Điều 1 (PAS-070)",
                scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
                audience="reader,policy_owner,steward,administrator",
                status="effective",
                is_tombstoned=False,
            )
        )
        seed.commit()

    reader_token = create_access_token(
        AuthenticatedUser(
            user_id="p4-tra-my",
            email="tra.my@songnhat.vn",
            roles=frozenset({UserRole.READER}),
        )
    )

    async def _override_get_db() -> Any:
        with Session(engine) as session:
            yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    mock_llm_result = LLMGenerationResult(
        guidance_text=(
            "Theo chính sách chiết khấu hiện hành, mức chiết khấu tối đa cho đơn hàng "
            "tiêu chuẩn là 10% và cần Trưởng phòng Kinh doanh phê duyệt."
        ),
        verbatim_quotes=(
            "Mức chiết khấu tối đa cho đơn hàng tiêu chuẩn là 10% do Trưởng phòng duyệt.",
        ),
        citations=(
            AnswerCitation(
                document_id="DOC-007",
                document_version_id="DOC-007:VER-001",
                passage_id="PAS-070",
                title="Chính sách chiết khấu hiện hành",
                page_number=1,
                clause_ref="Điều 1",
                quoted_text=(
                    "Mức chiết khấu tối đa cho đơn hàng tiêu chuẩn là 10% "
                    "do Trưởng phòng duyệt."
                ),
                evidence_url="/api/v1/knowledge/passages/PAS-070",
                effective_date=now.date(),
            ),
        ),
        input_tokens=120,
        output_tokens=60,
        llm_calls_used=1,
        model_name="test-model",
    )
    try:
        with (
            patch(
                "src.modules.policy.admin.router.service.is_emergency_disabled",
                return_value=False,
            ),
            patch(
                "src.modules.answer.router.service._llm_generator.generate",
                new=AsyncMock(return_value=mock_llm_result),
            ),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/answer",
                headers={"Authorization": f"Bearer {reader_token}"},
                json={"question": "Chính sách chiết khấu hiện hành là gì?"},
            )
            assert resp.status_code == 200
            body = resp.json()
            answer_id = body["answer_id"]
            assert len(body["citations"]) == 1
            assert body["citations"][0]["document_version_id"] == "DOC-007:VER-001"
            assert len(body["critical_fields"]) == 1
            assert body["critical_fields"][0]["policy_version_id"] == "PVER-007"

        with Session(engine) as session:
            stored = session.get(AnswerPackageRecord, answer_id)
            assert stored is not None
            assert stored.user_id == "p4-tra-my"
            assert stored.is_stale is False

            stored_citations = (
                session.execute(
                    select(AnswerCitationRecord).where(
                        AnswerCitationRecord.answer_package_id == answer_id
                    )
                )
                .scalars()
                .all()
            )
            assert len(stored_citations) == 1
            assert stored_citations[0].document_version_id == "DOC-007:VER-001"
            assert stored_citations[0].policy_version_id == "PVER-007"

            report = await ChangeImpactService().record_impact(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                event_type="withdrawn",
                source_type="policy_lifecycle",
                source_id="DOC-007:VER-001",
                document_version_id="DOC-007:VER-001",
                policy_version_id="PVER-007",
                actor_id="p2-huu-tai",
                reason="Thu hồi khẩn cấp trước RC",
            )
            session.commit()

            refreshed = session.execute(
                select(AnswerPackageRecord).where(AnswerPackageRecord.id == answer_id)
            ).scalar_one()
            assert report.stale_answers_marked == 1
            assert refreshed.is_stale is True
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
