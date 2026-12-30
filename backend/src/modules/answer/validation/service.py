"""Post-generation citation, permission, and authoritative withdrawal guard (KNW 04)."""

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.answer.citation_ux import count_vietnamese_words
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerPackage
from src.modules.answer.validation.models import ValidationOutcome
from src.modules.answer.validation.schemas import (
    CitationCheckInput,
    FinalValidationRequest,
    FinalValidationResponse,
)
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.models import CriticalField, PolicyVersion
from src.modules.policy.schemas import CriticalFieldItem
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.constants import ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
from src.shared.enums import (
    AnswerStatus,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)
from src.shared.exceptions import AccessDenied, CitationValidationFailed, PolicyWithdrawn

if TYPE_CHECKING:
    from src.modules.knowledge.service import KnowledgeService

_FAIL_CLOSED_HOLD_GUIDANCE_VI = (
    "Không thể xác minh đầy đủ nguồn chính sách hoặc thông số trọng yếu hiện hành; "
    "hệ thống HOLD kết luận an toàn và đề nghị chuyển chủ sở hữu chính sách."
)
_FAIL_CLOSED_STALE_GUIDANCE_VI = (
    "Nguồn chính sách dẫn chiếu đã bị thu hồi hoặc hết hiệu lực trong quá trình xử lý "
    "(KNW 04); kết luận tạm giữ để tránh sử dụng quy định cũ."
)
_EMERGENCY_DISABLE_GUIDANCE_VI = (
    "Trợ lý đang tạm dừng theo chế độ khẩn cấp (OPS 05); vui lòng tra cứu "
    "nguồn CSV nội bộ hoặc liên hệ chủ sở hữu chính sách."
)


_VN_SCALE_FACTORS: dict[str, Decimal] = {
    "tỷ": Decimal("1000000000"),
    "tỉ": Decimal("1000000000"),
    "triệu": Decimal("1000000"),
    "nghìn": Decimal("1000"),
    "ngàn": Decimal("1000"),
}
_VN_UNIT_SCALE_FACTORS: dict[str, Decimal] = {
    **_VN_SCALE_FACTORS,
    "ty": Decimal("1000000000"),
    "ti": Decimal("1000000000"),
    "trieu": Decimal("1000000"),
    "nghin": Decimal("1000"),
    "ngan": Decimal("1000"),
}
_VN_SCALE_RE = re.compile(
    r"(?<![\d.,])(\d+(?:[.,]\d{1,2})?)\s*(tỷ|tỉ|triệu|nghìn|ngàn)(?!\w)",
    re.IGNORECASE | re.UNICODE,
)
_THOUSANDS_GROUP_RE = re.compile(r"(?<![\d.,_])[1-9]\d{0,2}(?:([.,_])\d{3}(?:\1\d{3})*)(?!\d)")
_DECIMAL_COMMA_RE = re.compile(r"(?<=\d),(?=\d{1,2}(?!\d))")
_LEADING_ZERO_DECIMAL_COMMA_RE = re.compile(r"(?<![\d.,])0,(?=\d+)")
_LEADING_ZERO_INT_RE = re.compile(
    r"(?<![\w.,/:+\-#])0([1-9])(?![\w/:+\-])(?![.,]\d)(?!\)?\s+\d{3,})"
)
_CLAUSE_CODE_RE = re.compile(r"[A-Z]{2,}-\d+-[A-Z0-9]+", re.IGNORECASE)


def _normalize_leading_zero_integers(text: str) -> str:
    """Normalize standalone 2-digit leading-zero integers (01..09 -> 1..9).

    Preserves decimals (0.5, 1.05), dates/times (01/05/2026, 08:00),
    codes (DOC-001, QBG-01-06, R02), and phone-like digit sequences.
    """
    return _LEADING_ZERO_INT_RE.sub(r"\1", text)


def _normalize_verbatim_text(text: str) -> str:
    """Normalize NFC, quotes, whitespace, and leading-zero integers for quote matching."""
    normalized = unicodedata.normalize("NFC", text or "")
    normalized = normalized.translate(str.maketrans("“”‘’", "\"\"''"))
    collapsed = re.sub(r"\s+", " ", normalized).strip()
    return _normalize_leading_zero_integers(collapsed)


def _format_scaled_decimal(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f").rstrip("0").rstrip(".")


def _normalize_numeric_text(text: str) -> str:
    """Normalize Unicode NFC, Vietnamese scale units, separators, and leading-zero integers."""
    lowered = unicodedata.normalize("NFC", text or "").lower()
    ungrouped = _THOUSANDS_GROUP_RE.sub(
        lambda m: re.sub(r"[.,_]", "", m.group(0)),
        lowered,
    )

    def _replace_scale(match: re.Match[str]) -> str:
        raw_num = match.group(1).replace(",", ".")
        unit = match.group(2).lower()
        try:
            scaled = Decimal(raw_num) * _VN_SCALE_FACTORS[unit]
        except InvalidOperation:
            return match.group(0)
        return _format_scaled_decimal(scaled)

    expanded = _VN_SCALE_RE.sub(_replace_scale, ungrouped)
    decimal_norm = _LEADING_ZERO_DECIMAL_COMMA_RE.sub("0.", expanded)
    decimal_norm = _DECIMAL_COMMA_RE.sub(".", decimal_norm)
    leading_zero_norm = _normalize_leading_zero_integers(decimal_norm)
    return re.sub(r"\s+", " ", leading_zero_norm).strip()


def _normalize_numeric_token(text: str) -> str:
    return _normalize_numeric_text(text).rstrip("%").strip()


def _normalize_cf_numeric_token(raw_num: str, unit: str | None = None) -> str:
    """Normalize a critical-field numeric value, scaling by leading VN scale unit when present."""
    base = _normalize_numeric_token(raw_num)
    if not base or not unit:
        return base
    raw_ungrouped = _THOUSANDS_GROUP_RE.sub(
        lambda m: re.sub(r"[.,_]", "", m.group(0)),
        unicodedata.normalize("NFC", raw_num or "").lower(),
    )
    if _VN_SCALE_RE.search(raw_ungrouped):
        return base
    unit_norm = unicodedata.normalize("NFC", unit).strip().lower()
    if not unit_norm:
        return base
    leading_token = re.split(r"[\s/]+", unit_norm, maxsplit=1)[0]
    factor = _VN_UNIT_SCALE_FACTORS.get(leading_token)
    if factor is None:
        return base
    try:
        parsed = Decimal(base)
        if not parsed.is_finite():
            return base
        return _format_scaled_decimal(parsed * factor)
    except InvalidOperation:
        return base


def _contains_numeric_token(normalized_text: str, norm_val: str) -> bool:
    """Match a normalized numeric token only on non-digit boundaries (prevents '5' in '15'/'50')."""
    return bool(re.search(rf"(?<!\d){re.escape(norm_val)}(?!\d)", normalized_text))


def _has_bounded_match(needle: str, haystack: str) -> bool:
    """Match needle in haystack only on word/digit boundaries."""
    return bool(re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack))


def _clause_ref_matches(cf_source_clause: str, cited_clause_refs: set[str]) -> bool:
    """Match a critical field's source_clause against cited passage clause_ref values."""
    norm_src = unicodedata.normalize("NFC", cf_source_clause).strip().lower()
    if not norm_src or not cited_clause_refs:
        return False
    src_prefix = re.split(r"[,(]", norm_src, maxsplit=1)[0].strip()
    src_codes = {m.upper() for m in _CLAUSE_CODE_RE.findall(norm_src)}

    for ref in cited_clause_refs:
        norm_ref = unicodedata.normalize("NFC", ref).strip().lower()
        if not norm_ref:
            continue
        if (
            norm_ref == norm_src
            or _has_bounded_match(norm_ref, norm_src)
            or _has_bounded_match(norm_src, norm_ref)
        ):
            return True
        ref_prefix = re.split(r"[,(]", norm_ref, maxsplit=1)[0].strip()
        if len(ref_prefix) >= 3 and _has_bounded_match(ref_prefix, norm_src):
            return True
        if len(src_prefix) >= 3 and _has_bounded_match(src_prefix, norm_ref):
            return True
        ref_codes = {m.upper() for m in _CLAUSE_CODE_RE.findall(norm_ref)}
        if src_codes and ref_codes and (src_codes & ref_codes):
            return True
    return False


_UNPUBLISHED_VALIDATION_STATUSES: frozenset[PolicyLifecycleStatus] = frozenset(
    {
        PolicyLifecycleStatus.DRAFT,
        PolicyLifecycleStatus.OWNER_REVIEWED,
        PolicyLifecycleStatus.APPROVED,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
    }
)


class ValidationService:
    """Blocks delivery if any citation is unverified, unauthorized, or withdrawn mid-flight."""

    def verify_citations_and_state(
        self,
        user: AuthenticatedUser,
        citations: list[CitationCheckInput],
        authoritative_passages: dict[str, PassageSummary],
        *,
        allow_historical: bool = False,
        allow_future_preview: bool = False,
    ) -> ValidationOutcome:
        """Execute final DB/state re-check prior to releasing AnswerPackage (Worked Case 9)."""
        if not citations:
            return ValidationOutcome(
                is_valid=False,
                is_stale=False,
                failure_reasons=("Citation missing: cannot emit factual answer without evidence.",),
            )

        reasons: list[str] = []
        stale = False

        for c in citations:
            passage = authoritative_passages.get(c.passage_id)
            if (
                passage is None
                or passage.document_id != c.document_id
                or passage.document_version_id != c.document_version_id
            ):
                reasons.append(f"Unverified citation document/passage/version: {c.passage_id}")
                continue
            if not check_policy_audience(user, passage.audience):
                raise AccessDenied(f"Audience permission revoked for passage {c.passage_id}.")
            if passage.is_tombstoned or passage.status == PolicyLifecycleStatus.WITHDRAWN:
                stale = True
                reasons.append(f"Source withdrawn or tombstoned mid-answer: {c.passage_id}")
                continue
            if passage.status == PolicyLifecycleStatus.QUARANTINED or (
                not passage.has_essential_attachments
            ):
                stale = True
                reasons.append(f"Source quarantined or incomplete: {c.passage_id}")
                continue
            if passage.status in _UNPUBLISHED_VALIDATION_STATUSES:
                reasons.append(
                    f"Unpublished source cannot be cited ({passage.status.value}): {c.passage_id}"
                )
                continue
            if passage.status == PolicyLifecycleStatus.SCHEDULED and not allow_future_preview:
                reasons.append(f"Scheduled future source cannot govern present: {c.passage_id}")
                continue
            if passage.status == PolicyLifecycleStatus.SUPERSEDED and not allow_historical:
                stale = True
                reasons.append(f"Superseded source without historical mode: {c.passage_id}")
                continue
            quote = _normalize_verbatim_text(c.quoted_text)
            if not quote:
                reasons.append(f"Missing verbatim quoted_text for passage {c.passage_id}")
                continue
            if quote not in _normalize_verbatim_text(passage.content):
                reasons.append(f"Verbatim quote mismatch for passage {c.passage_id}")

        if stale:
            raise PolicyWithdrawn("; ".join(reasons))
        if reasons:
            raise CitationValidationFailed("; ".join(reasons))

        return ValidationOutcome(is_valid=True, is_stale=False, failure_reasons=())

    def verify_critical_fields_integrity(
        self,
        guidance_text: str,
        critical_fields: list[CriticalFieldItem],
        *,
        cited_clause_refs: set[str] | None = None,
        cited_document_version_ids: set[str] | None = None,
        cited_version_clause_pairs: set[tuple[str, str]] | None = None,
    ) -> tuple[str, ...]:
        """Verify deterministic critical fields are active and reflected in guidance."""
        if not critical_fields:
            return ()

        errors: list[str] = []
        nfc_guidance = unicodedata.normalize("NFC", guidance_text or "")
        normalized_guidance = _normalize_numeric_text(nfc_guidance)
        lowered_guidance = nfc_guidance.lower()

        clauses_by_dv: dict[str, set[str]] | None = None
        if cited_version_clause_pairs is not None:
            clauses_by_dv = {}
            for dv_id, clause_ref in cited_version_clause_pairs:
                dv_clean = dv_id.strip()
                clause_clean = clause_ref.strip()
                if dv_clean and clause_clean:
                    clauses_by_dv.setdefault(dv_clean, set()).add(clause_clean)

        for cf in critical_fields:
            if cf.status in (
                {
                    PolicyLifecycleStatus.WITHDRAWN,
                    PolicyLifecycleStatus.QUARANTINED,
                }
                | _UNPUBLISHED_VALIDATION_STATUSES
            ):
                errors.append(
                    f"Critical field {cf.field_id} ({cf.field_name}) is {cf.status.value}."
                )
                continue

            if clauses_by_dv is not None:
                if clauses_by_dv:
                    cf_dv = cf.document_version_id.strip()
                    if cf.source_clause.strip():
                        version_clauses = clauses_by_dv.get(cf_dv)
                        clause_matches = bool(
                            version_clauses
                            and _clause_ref_matches(cf.source_clause, version_clauses)
                        )
                    else:
                        clause_matches = not cf_dv or cf_dv in clauses_by_dv
                    field_name_norm = (
                        unicodedata.normalize("NFC", cf.field_name or "").strip().lower()
                    )
                    name_referenced = bool(field_name_norm) and field_name_norm in lowered_guidance
                    if not (clause_matches or name_referenced):
                        continue
            elif cited_clause_refs and cf.source_clause.strip():
                version_matches = (
                    cited_document_version_ids is None
                    or cf.document_version_id in cited_document_version_ids
                )
                clause_matches = version_matches and _clause_ref_matches(
                    cf.source_clause, cited_clause_refs
                )
                field_name_norm = unicodedata.normalize("NFC", cf.field_name or "").strip().lower()
                name_referenced = bool(field_name_norm) and field_name_norm in lowered_guidance
                if not (clause_matches or name_referenced):
                    continue

            if not guidance_text.strip():
                errors.append(
                    f"Guidance text missing while critical field {cf.field_name} is required."
                )
                continue

            raw_val = cf.value.strip()
            if (
                cf.field_type
                in {
                    CriticalFieldType.NUMBER,
                    CriticalFieldType.CURRENCY,
                    CriticalFieldType.DURATION,
                }
                and raw_val
            ):
                if cf.operator == ComparisonOperator.BETWEEN:
                    if ";" not in raw_val:
                        errors.append(
                            f"Critical field {cf.field_name} BETWEEN value "
                            f"'{raw_val}' is malformed."
                        )
                        continue
                    low_s, high_s = [part.strip() for part in raw_val.split(";", maxsplit=1)]
                    low_norm = _normalize_cf_numeric_token(low_s, cf.unit)
                    high_norm = _normalize_cf_numeric_token(high_s, cf.unit)
                    if (
                        not low_norm
                        or not high_norm
                        or not _contains_numeric_token(normalized_guidance, low_norm)
                        or not _contains_numeric_token(normalized_guidance, high_norm)
                    ):
                        errors.append(
                            f"Critical field {cf.field_name} range '{raw_val}' "
                            "missing or altered in guidance."
                        )
                elif ";" in raw_val:
                    parts = [part.strip() for part in raw_val.split(";") if part.strip()]
                    norm_parts = [_normalize_cf_numeric_token(p, cf.unit) for p in parts]
                    if not norm_parts or any(
                        not p or not _contains_numeric_token(normalized_guidance, p)
                        for p in norm_parts
                    ):
                        errors.append(
                            f"Critical field {cf.field_name} values '{raw_val}' "
                            "missing or altered in guidance."
                        )
                else:
                    normalized_val = _normalize_cf_numeric_token(raw_val, cf.unit)
                    if normalized_val and not _contains_numeric_token(
                        normalized_guidance, normalized_val
                    ):
                        errors.append(
                            f"Critical field {cf.field_name} value '{raw_val}' "
                            "missing or altered in guidance."
                        )

        return tuple(errors)

    def verify_final_delivery(
        self,
        user: AuthenticatedUser,
        package: AnswerPackage,
        authoritative_passages: dict[str, PassageSummary],
        *,
        emergency_disabled: bool = False,
    ) -> AnswerPackage:
        """Enforce non-streaming, emergency disable, citation state, and critical-field checks."""
        if settings.ENABLE_ANSWER_STREAMING:
            raise ValueError(
                "Pre-verification token streaming is forbidden in Base Scope (KNW 04)."
            )

        if emergency_disabled:
            return self._fail_closed_package(
                package,
                status=AnswerStatus.HOLD,
                reason="OPS 05 Emergency Disable active; live AI delivery blocked.",
                guidance_text=_EMERGENCY_DISABLE_GUIDANCE_VI,
            )

        if package.status not in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}:
            return package.model_copy(
                update={
                    "citations": [],
                    "verbatim_quotes": [],
                }
            )

        citation_inputs = [
            CitationCheckInput(
                passage_id=c.passage_id,
                document_id=c.document_id,
                document_version_id=c.document_version_id,
                quoted_text=c.quoted_text,
            )
            for c in package.citations
        ]

        try:
            outcome = self.verify_citations_and_state(
                user,
                citation_inputs,
                authoritative_passages,
                allow_historical=package.is_historical,
                allow_future_preview=package.is_future_preview,
            )
        except PolicyWithdrawn as exc:
            return self._fail_closed_package(
                package,
                status=AnswerStatus.STALE,
                reason=str(exc),
                guidance_text=_FAIL_CLOSED_STALE_GUIDANCE_VI,
                uncertainty_note=(
                    "Nguồn chính sách đã bị thu hồi hoặc hết hiệu lực "
                    "trong quá trình xử lý (KNW 04)."
                ),
            )
        except CitationValidationFailed as exc:
            return self._fail_closed_package(
                package,
                status=AnswerStatus.HOLD,
                reason=str(exc),
                guidance_text=_FAIL_CLOSED_HOLD_GUIDANCE_VI,
            )

        if not outcome.is_valid:
            target_status = AnswerStatus.STALE if outcome.is_stale else AnswerStatus.HOLD
            return self._fail_closed_package(
                package,
                status=target_status,
                reason="; ".join(outcome.failure_reasons),
                guidance_text=(
                    _FAIL_CLOSED_STALE_GUIDANCE_VI
                    if outcome.is_stale
                    else _FAIL_CLOSED_HOLD_GUIDANCE_VI
                ),
            )

        cited_passages = [
            authoritative_passages[c.passage_id]
            for c in package.citations
            if c.passage_id in authoritative_passages
        ]
        normalized_passages = [_normalize_verbatim_text(p.content) for p in cited_passages]
        for raw_quote in package.verbatim_quotes:
            quote = _normalize_verbatim_text(raw_quote)
            if not quote:
                continue
            if not any(quote in norm_content for norm_content in normalized_passages):
                return self._fail_closed_package(
                    package,
                    status=AnswerStatus.HOLD,
                    reason="Unverified verbatim quote not found in cited authoritative passages.",
                    guidance_text=_FAIL_CLOSED_HOLD_GUIDANCE_VI,
                )

        cited_clause_refs = {c.clause_ref for c in package.citations if c.clause_ref}
        cited_document_version_ids = {c.document_version_id for c in package.citations}
        cited_version_clause_pairs = {
            (c.document_version_id, c.clause_ref)
            for c in package.citations
            if c.document_version_id and c.clause_ref
        }
        cf_errors = self.verify_critical_fields_integrity(
            package.guidance_text,
            package.critical_fields,
            cited_clause_refs=cited_clause_refs,
            cited_document_version_ids=cited_document_version_ids,
            cited_version_clause_pairs=cited_version_clause_pairs,
        )
        if cf_errors:
            return self._fail_closed_package(
                package,
                status=AnswerStatus.HOLD,
                reason="; ".join(cf_errors),
                guidance_text=_FAIL_CLOSED_HOLD_GUIDANCE_VI,
            )

        return package

    def _fail_closed_package(
        self,
        package: AnswerPackage,
        *,
        status: AnswerStatus,
        reason: str,
        guidance_text: str,
        uncertainty_note: str | None = None,
    ) -> AnswerPackage:
        updates: dict[str, object] = {
            "status": status,
            "guidance_text": guidance_text,
            "guidance_word_count": count_vietnamese_words(guidance_text),
            "verbatim_quotes": [],
            "citations": [],
            "critical_fields": [],
            "hold_reason": reason,
            "referral_target": package.referral_target or "policy_owner",
        }
        if uncertainty_note is not None:
            updates["uncertainty_note"] = uncertainty_note
        return package.model_copy(update=updates)

    async def verify_stored_answer_state(
        self,
        db: AsyncSession,
        current_user: AuthenticatedUser,
        payload: FinalValidationRequest,
        *,
        knowledge_service: "KnowledgeService | None" = None,
    ) -> FinalValidationResponse:
        """Revalidate stored stale state and every citation against authoritative DB rows."""
        if knowledge_service is None:
            from src.modules.knowledge.service import KnowledgeService

            knowledge_service = KnowledgeService()

        stored_package = await db.get(AnswerPackageRecord, payload.answer_id)
        if stored_package is None:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                verified_citations_count=0,
                errors=["Stored answer package not found; answer blocked."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        if stored_package.user_id != current_user.user_id:
            raise AccessDenied("Answer package is not available to the current user.")
        if stored_package.is_stale or stored_package.status == AnswerStatus.STALE.value:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                verified_citations_count=0,
                errors=["Answer package was marked stale by a KNW 04 source change."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )

        package_payload = stored_package.package_payload
        if not isinstance(package_payload, dict):
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                errors=["Stored answer package data is invalid; answer blocked."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        stored_citations = package_payload.get("citations", [])
        if not isinstance(stored_citations, list):
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                errors=["Stored answer citation data is invalid; answer blocked."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        if not stored_citations:
            return FinalValidationResponse(
                is_valid=False,
                stale=False,
                verified_citations_count=0,
                errors=["Citation missing: cannot verify answer without evidence."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )

        try:
            authoritative_citations = [
                CitationCheckInput.model_validate(citation)
                for citation in stored_citations
            ]
        except (TypeError, ValueError):
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                errors=["Stored answer citation data is invalid; answer blocked."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        if authoritative_citations != payload.citations:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                errors=["Submitted citations do not match the stored answer package."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        citations = authoritative_citations

        stored_links = (
            await db.execute(
                select(AnswerCitationRecord).where(
                    AnswerCitationRecord.answer_package_id == payload.answer_id
                )
            )
        ).scalars().all()
        policy_version_ids = {
            link.policy_version_id for link in stored_links if link.policy_version_id
        }
        missing_dv_ids = {
            link.document_version_id
            for link in stored_links
            if link.policy_version_id is None and link.document_version_id
        }

        if policy_version_ids or missing_dv_ids:
            filters = []
            if policy_version_ids:
                filters.append(PolicyVersion.id.in_(policy_version_ids))
            if missing_dv_ids:
                filters.append(PolicyVersion.document_version_id.in_(missing_dv_ids))
            pv_where = filters[0] if len(filters) == 1 else (filters[0] | filters[1])
            policy_versions = (
                await db.execute(select(PolicyVersion).where(pv_where))
            ).scalars().all()
            policy_version_ids.update(pv.id for pv in policy_versions)
            for policy_version in policy_versions:
                status = PolicyLifecycleStatus(policy_version.status)
                if status in {
                    PolicyLifecycleStatus.WITHDRAWN,
                    PolicyLifecycleStatus.QUARANTINED,
                } or (
                    status == PolicyLifecycleStatus.SUPERSEDED
                    and not payload.allow_historical
                ):
                    return FinalValidationResponse(
                        is_valid=False,
                        stale=True,
                        verified_citations_count=0,
                        errors=[
                            f"Authoritative policy version {policy_version.id} is {status.value}."
                        ],
                        active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                    )
                if status in _UNPUBLISHED_VALIDATION_STATUSES or (
                    status == PolicyLifecycleStatus.SCHEDULED
                    and not payload.allow_future_preview
                ):
                    return FinalValidationResponse(
                        is_valid=False,
                        verified_citations_count=0,
                        errors=[
                            f"Authoritative policy version {policy_version.id} is not effective "
                            f"({status.value})."
                        ],
                        active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                    )

            if policy_version_ids:
                invalid_fields = (
                    await db.execute(
                        select(CriticalField).where(
                            CriticalField.policy_version_id.in_(policy_version_ids),
                            (
                                CriticalField.is_tombstoned.is_(True)
                                | CriticalField.status.in_(
                                    {
                                        PolicyLifecycleStatus.WITHDRAWN.value,
                                        PolicyLifecycleStatus.QUARANTINED.value,
                                    }
                                )
                            ),
                        )
                    )
                ).scalars().all()
                if invalid_fields:
                    return FinalValidationResponse(
                        is_valid=False,
                        stale=True,
                        verified_citations_count=0,
                        errors=[
                            "One or more authoritative critical fields are withdrawn or "
                            "quarantined."
                        ],
                        active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
                    )

        passage_ids = [citation.passage_id for citation in citations]
        try:
            authoritative_passages = await knowledge_service.get_passages_batch(
                db,
                current_user,
                passage_ids,
                allow_historical=payload.allow_historical,
            )
        except PolicyWithdrawn as exc:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                verified_citations_count=0,
                errors=[str(exc)],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        except AccessDenied:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                verified_citations_count=0,
                errors=["Citation is no longer available to the current user."],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )

        errors = [
            f"Authoritative source not found: {citation.passage_id}"
            for citation in citations
            if citation.passage_id not in authoritative_passages
        ]
        if errors:
            return FinalValidationResponse(
                is_valid=False,
                verified_citations_count=0,
                errors=errors,
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )

        try:
            outcome = self.verify_citations_and_state(
                current_user,
                citations,
                authoritative_passages,
                allow_historical=payload.allow_historical,
                allow_future_preview=payload.allow_future_preview,
            )
        except PolicyWithdrawn as exc:
            return FinalValidationResponse(
                is_valid=False,
                stale=True,
                verified_citations_count=0,
                errors=[str(exc)],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )
        except CitationValidationFailed as exc:
            return FinalValidationResponse(
                is_valid=False,
                verified_citations_count=0,
                errors=[str(exc)],
                active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
            )

        return FinalValidationResponse(
            is_valid=outcome.is_valid,
            stale=outcome.is_stale,
            verified_citations_count=len(citations),
            errors=list(outcome.failure_reasons),
            active_view_refresh_interval_seconds=ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS,
        )
