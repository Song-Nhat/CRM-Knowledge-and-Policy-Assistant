"""Regression tests for HOLD-04: Layer 5 ValidationGate verbatim quote normalization."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from src.modules.answer.schemas import AnswerCitation, AnswerPackage
from src.modules.answer.validation.service import ValidationService
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus, UserRole

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="p1-reader",
        email="p1@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader", "sales"}),
    )


def _passage(content: str) -> PassageSummary:
    return PassageSummary(
        passage_id="PAS-QUOTE-1",
        document_id="DOC-001",
        document_version_id="DOC-001:VER-001",
        title="Chính sách Báo giá",
        content=content,
        source_ref="POL-001",
        page_number=1,
        clause_ref="Điều 2.1",
        language="vi",
        scope="company:SN;branch:all",
        audience=["reader", "sales"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
        effective_to=None,
    )


def _package(quote: str) -> AnswerPackage:
    return AnswerPackage(
        answer_id="ANS-QUOTE-1",
        task_id="TASK-QUOTE-1",
        status=AnswerStatus.ANSWERED,
        original_question="Chiết khấu tối đa cho đơn hàng B2B là bao nhiêu?",
        governing_date=datetime(2026, 6, 1, tzinfo=VN_TZ).date(),
        scope="company:SN;branch:all",
        guidance_text="Áp dụng quy định chiết khấu chuẩn.",
        verbatim_quotes=[quote],
        citations=[
            AnswerCitation(
                document_id="DOC-001",
                document_version_id="DOC-001:VER-001",
                passage_id="PAS-QUOTE-1",
                title="Chính sách Báo giá",
                page_number=1,
                clause_ref="Điều 2.1",
                quoted_text=quote,
                evidence_url="/api/v1/knowledge/passages/PAS-QUOTE-1",
            )
        ],
        internal_use_warning="Tài liệu lưu hành nội bộ SongNhat CRM.",
    )


def test_validation_gate_accepts_nfc_whitespace_and_typographic_quotes() -> None:
    """Whitespace collapse, NFD/NFC normalization, and curly quotes should verify cleanly."""
    gate = ValidationService()
    authoritative_content = 'Chiết khấu   tối đa "5%"\náp dụng cho đơn hàng B2B.'
    passage = _passage(authoritative_content)
    # NFD + collapsed spaces + curly typographic quotes from LLM
    llm_quote = unicodedata.normalize("NFD", "Chiết khấu tối đa “5%” áp dụng cho đơn hàng B2B.")

    verified = gate.verify_final_delivery(
        _user(),
        _package(llm_quote),
        {"PAS-QUOTE-1": passage},
    )
    assert verified.status == AnswerStatus.ANSWERED
    assert verified.hold_reason is None


def test_validation_gate_rejects_altered_verbatim_quote() -> None:
    """Altering numbers or wording in verbatim quote MUST still fail closed (HOLD)."""
    gate = ValidationService()
    passage = _passage('Chiết khấu tối đa "5%" áp dụng cho đơn hàng B2B.')
    fabricated_quote = 'Chiết khấu tối đa "10%" áp dụng cho đơn hàng B2B.'

    verified = gate.verify_final_delivery(
        _user(),
        _package(fabricated_quote),
        {"PAS-QUOTE-1": passage},
    )
    assert verified.status == AnswerStatus.HOLD
    assert verified.hold_reason and "verbatim quote" in verified.hold_reason.lower()
