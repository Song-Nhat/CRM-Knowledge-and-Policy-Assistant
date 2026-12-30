"""Regression tests for UX-FIX-01 (leading-zero normalization) and UX-BUG-01 (hold_reason)."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.db import Base, get_db
from src.main import app
from src.modules.answer.schemas import AnswerCitation, AnswerPackage
from src.modules.answer.validation.service import (
    ValidationService,
    _normalize_numeric_text,
    _normalize_verbatim_text,
)
from src.modules.collaboration.referral.models import LocalReferral
from src.modules.collaboration.referral.schemas import ReferralCreateRequest
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import CriticalFieldItem
from src.shared.auth import AuthenticatedUser, create_access_token
from src.shared.enums import (
    AnswerStatus,
    ComparisonOperator,
    CriticalFieldType,
    PolicyFamily,
    PolicyLifecycleStatus,
    UserRole,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def test_validation_gate_accepts_nfc_whitespace_and_typographic_quotes() -> None:
    """Whitespace, Unicode normalization, and curly quote differences verify cleanly."""
    gate = ValidationService()
    authoritative_content = 'Chiết khấu   tối đa "5%"\náp dụng cho đơn hàng B2B.'
    passage = _passage(authoritative_content)
    llm_quote = unicodedata.normalize("NFD", "Chiết khấu tối đa “5%” áp dụng cho đơn hàng B2B.")
    package = _package(
        guidance_text="Vui lòng kiểm tra điều kiện áp dụng trước khi xử lý.",
        quoted_text=llm_quote,
    )

    verified = gate.verify_final_delivery(
        _user(),
        package,
        {"PAS-012": passage},
    )

    assert verified.status == AnswerStatus.ANSWERED
    assert verified.hold_reason is None


def test_validation_gate_rejects_altered_verbatim_quote() -> None:
    """Changing the quoted value must still fail closed with HOLD."""
    gate = ValidationService()
    passage = _passage('Chiết khấu tối đa "5%" áp dụng cho đơn hàng B2B.')
    fabricated_quote = 'Chiết khấu tối đa "10%" áp dụng cho đơn hàng B2B.'
    package = _package(
        guidance_text="Vui lòng kiểm tra điều kiện áp dụng trước khi xử lý.",
        quoted_text=fabricated_quote,
    )

    verified = gate.verify_final_delivery(
        _user(),
        package,
        {"PAS-012": passage},
    )

    assert verified.status == AnswerStatus.HOLD
    assert verified.hold_reason and "verbatim quote" in verified.hold_reason.lower()


def _user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="ux-reader",
        email="ux@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader", "sales", "cskh"}),
    )


def _passage(content: str, *, clause_ref: str = "Điều 1.4") -> PassageSummary:
    return PassageSummary(
        passage_id="PAS-012",
        document_id="DOC-002",
        document_version_id="DOC-002:VER-001",
        title="Quy trình cập nhật thông tin liên hệ",
        content=content,
        source_ref="POL-002",
        page_number=1,
        clause_ref=clause_ref,
        language="vi",
        scope="company:SN;branch:all",
        audience=["reader", "sales", "cskh"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=VN_TZ),
        effective_to=None,
    )


def _critical_field(
    *,
    field_id: str = "CF-005",
    field_name: str = "sla_hours",
    field_type: CriticalFieldType = CriticalFieldType.DURATION,
    value: str = "2",
    unit: str = "giờ làm việc",
    clause_ref: str = "Điều 1.4",
) -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id=field_id,
        policy_id="POL-002",
        policy_version_id="PV-002",
        document_version_id="DOC-002:VER-001",
        field_name=field_name,
        field_type=field_type,
        operator=ComparisonOperator.LE,
        value=value,
        unit=unit,
        approval_role="CRM Staff",
        source_clause=clause_ref,
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


def _package(
    *,
    guidance_text: str,
    quoted_text: str,
    verbatim_quotes: list[str] | None = None,
    critical_fields: list[CriticalFieldItem] | None = None,
) -> AnswerPackage:
    return AnswerPackage(
        answer_id="ANS-UX01",
        task_id="TASK-UX01",
        status=AnswerStatus.ANSWERED,
        original_question="Thời hạn xử lý cập nhật thông tin liên hệ là bao lâu?",
        governing_date=datetime(2026, 11, 15, tzinfo=VN_TZ).date(),
        scope="company:SN;branch:all",
        guidance_text=guidance_text,
        verbatim_quotes=verbatim_quotes if verbatim_quotes is not None else [quoted_text],
        citations=[
            AnswerCitation(
                document_id="DOC-002",
                document_version_id="DOC-002:VER-001",
                passage_id="PAS-012",
                title="Quy trình cập nhật thông tin liên hệ",
                page_number=1,
                clause_ref="Điều 1.4",
                quoted_text=quoted_text,
                evidence_url="/api/v1/knowledge/passages/PAS-012",
            )
        ],
        critical_fields=critical_fields or [],
        internal_use_warning="Tài liệu lưu hành nội bộ SongNhat CRM.",
    )


def test_normalize_leading_zero_integers_and_preserves_protected_formats() -> None:
    """UX-FIX-01: Normalize standalone 01..09 while keeping decimals, dates, codes, phones safe."""
    assert _normalize_numeric_text("01 02 03 05 08") == "1 2 3 5 8"
    assert (
        _normalize_numeric_text("Tối đa 02 giờ làm việc, đủ 03 chứng từ và 05% chiết khấu.")
        == "tối đa 2 giờ làm việc, đủ 3 chứng từ và 5% chiết khấu."
    )
    assert _normalize_verbatim_text("Tối đa 02 giờ làm việc (08 giờ xử lý).") == (
        "Tối đa 2 giờ làm việc (8 giờ xử lý)."
    )

    # Decimals must stay intact
    assert _normalize_numeric_text("0.5") == "0.5"
    assert _normalize_numeric_text("0,5") == "0.5"
    assert _normalize_numeric_text("1.05") == "1.05"
    assert _normalize_numeric_text("02.5") == "02.5"
    assert _normalize_verbatim_text("Phí 0.5% và 1.05%.") == "Phí 0.5% và 1.05%."

    # Dates, times, codes, and phone-like sequences must stay intact
    assert _normalize_numeric_text("Ngày 01/05/2026 lúc 08:00 và 2026-01-05") == (
        "ngày 01/05/2026 lúc 08:00 và 2026-01-05"
    )
    assert _normalize_verbatim_text("DOC-001 QBG-01-06 SOP-01 R02 01A #01") == (
        "DOC-001 QBG-01-06 SOP-01 R02 01A #01"
    )
    assert _normalize_verbatim_text(
        "Hotline 0901234567 hoặc 028 3812 3456 hoặc 08 3812 3456 hoặc (08) 3812 3456."
    ) == "Hotline 0901234567 hoặc 028 3812 3456 hoặc 08 3812 3456 hoặc (08) 3812 3456."


def test_validation_accepts_leading_zero_variants_in_quotes_and_critical_fields() -> None:
    """UX-FIX-01: Answers citing '2 giờ' vs passage '02 giờ' pass deterministic validation."""
    gate = ValidationService()
    passage = _passage(
        "Thời hạn xử lý tối đa 02 giờ làm việc, kiểm tra đủ 03 chứng từ và phản hồi trong 08 giờ."
    )
    cfs = [
        _critical_field(field_id="CF-005", field_name="sla_contact", value="2"),
        _critical_field(
            field_id="CF-009",
            field_name="doc_count",
            field_type=CriticalFieldType.NUMBER,
            value="3",
            unit="chứng từ",
        ),
        _critical_field(
            field_id="CF-039",
            field_name="referral_sla",
            value="08",
            unit="giờ",
        ),
    ]

    pkg = _package(
        guidance_text=(
            "Thời hạn xử lý tối đa 2 giờ làm việc, kiểm tra đủ 3 chứng từ "
            "và phản hồi trong 8 giờ."
        ),
        quoted_text=(
            "Thời hạn xử lý tối đa 2 giờ làm việc, kiểm tra đủ 3 chứng từ "
            "và phản hồi trong 8 giờ."
        ),
        critical_fields=cfs,
    )
    verified = gate.verify_final_delivery(_user(), pkg, {"PAS-012": passage})
    assert verified.status == AnswerStatus.ANSWERED
    assert verified.hold_reason is None

    # Reverse direction: passage uses '2 giờ', answer/CF uses '02 giờ' / '02'
    passage_unpadded = _passage("Thời hạn xử lý tối đa 2 giờ làm việc.")
    pkg_padded = _package(
        guidance_text="Thời hạn xử lý tối đa 02 giờ làm việc.",
        quoted_text="Thời hạn xử lý tối đa 02 giờ làm việc.",
        critical_fields=[_critical_field(value="02")],
    )
    verified_rev = gate.verify_final_delivery(_user(), pkg_padded, {"PAS-012": passage_unpadded})
    assert verified_rev.status == AnswerStatus.ANSWERED
    assert verified_rev.hold_reason is None


@pytest.mark.parametrize(
    ("passage_text", "bad_quote"),
    [
        ("Thời hạn xử lý tối đa 02 giờ làm việc.", "Thời hạn xử lý tối đa 20 giờ làm việc."),
        ("Thời hạn xử lý tối đa 02 giờ làm việc.", "Thời hạn xử lý tối đa 12 giờ làm việc."),
        ("Phí giao dịch 0.5% theo quy định.", "Phí giao dịch 5% theo quy định."),
        ("Hồ sơ DOC-001 ngày 01/05/2026.", "Hồ sơ DOC-1 ngày 01/05/2026."),
        ("Hồ sơ DOC-001 ngày 01/05/2026.", "Hồ sơ DOC-001 ngày 1/5/2026."),
        ("Hotline hỗ trợ 0901234567.", "Hotline hỗ trợ 901234567."),
    ],
)
def test_validation_rejects_mismatched_numbers_decimals_dates_codes_and_phones(
    passage_text: str,
    bad_quote: str,
) -> None:
    """UX-FIX-01: Must still fail closed (HOLD) on real mismatches or corrupted codes/dates."""
    gate = ValidationService()
    passage = _passage(passage_text)
    pkg = _package(guidance_text=bad_quote, quoted_text=bad_quote)

    verified = gate.verify_final_delivery(_user(), pkg, {"PAS-012": passage})
    assert verified.status == AnswerStatus.HOLD
    assert verified.hold_reason and "verbatim quote" in verified.hold_reason.lower()


@pytest.mark.asyncio
async def test_referral_accepts_long_vietnamese_hold_reason_without_422_and_redacts_pii() -> None:
    """UX-BUG-01: POST /api/v1/referral accepts >64-char hold_reason up to 512 and strips PII."""
    long_vn_reason = (
        "Cổng chính sách xác định HOLD do phát hiện xung đột phạm vi giữa hợp đồng khung "
        "dự án và chính sách chiết khấu B2B hiện hành (DAT 05); liên hệ 0901234567 hoặc "
        "khach@example.com để xác nhận ngoại lệ."
    )
    assert 64 < len(long_vn_reason) <= 512
    req = ReferralCreateRequest(
        task_id="TASK-UXBUG-01",
        target_owner="p2-huu-tai",
        policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL,
        question_summary="Hợp đồng khung xung đột chính sách báo giá cần chuyển chủ sở hữu.",
        hold_reason=long_vn_reason,
    )
    assert req.hold_reason == long_vn_reason

    with pytest.raises(ValidationError):
        ReferralCreateRequest(
            task_id="TASK-UXBUG-OVER",
            target_owner="p2-huu-tai",
            policy_family=PolicyFamily.COMMERCIAL_QUOTING_APPROVAL,
            question_summary="Kiểm tra vượt trần 512 ký tự.",
            hold_reason="x" * 513,
        )

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[LocalReferral.__table__])
    session = Session(engine)

    class _Adapter:
        async def execute(self, stmt: Any) -> Any:
            return session.execute(stmt)

        async def get(self, entity: Any, identity: Any) -> Any:
            return session.get(entity, identity)

        def add(self, entity: Any) -> None:
            session.add(entity)

        async def commit(self) -> None:
            session.commit()

        async def refresh(self, entity: Any) -> None:
            session.refresh(entity)

    async def _override_get_db() -> Any:
        yield _Adapter()

    app.dependency_overrides[get_db] = _override_get_db
    token = create_access_token(_user())
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/referral",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "task_id": "TASK-UXBUG-01",
                    "answer_package_id": "ANS-UXBUG-01",
                    "owner_role": "policy_owner",
                    "target_owner": "p2-huu-tai",
                    "policy_family": "commercial_quoting_approval",
                    "question_summary": "Chuyển xử lý xung đột hợp đồng khung và chính sách.",
                    "hold_reason": long_vn_reason,
                    "minimal_context": {"status": "hold"},
                },
            )
            assert resp.status_code == 201
            body = resp.json()
            assert body["hold_reason"] is not None
            assert len(body["hold_reason"]) > 64
            assert "0901234567" not in body["hold_reason"]
            assert "khach@example.com" not in body["hold_reason"]
            assert "[REDACTED_PHONE]" in body["hold_reason"]
            assert "[REDACTED_EMAIL]" in body["hold_reason"]
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()

