"""Verified AnswerPackage orchestrator (ANS 01-08, KNW 01-04, Common Bid Basis bounds)."""

import html
import inspect
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_gateway.embeddings import embed_query_safe
from src.ai_gateway.prompts import (
    PromptSnapshot,
    compute_prompt_version,
    get_default_prompt_registry,
)
from src.ai_gateway.token_budget import count_tokens_vi
from src.config import settings
from src.modules.answer.citation_ux import (
    assess_guidance_length,
    count_vietnamese_words,
    normalize_vietnamese_nfc,
)
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerPackage, AnswerQueryRequest
from src.modules.answer.validation.service import ValidationService
from src.modules.audit.service import AuditService
from src.modules.knowledge.retrieval.service import RetrievalService, _get_tz, _to_vn_date
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.models import PolicyVersion
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.modules.policy.selection.o1_context import (
    CustomerContextO1,
    apply_o1_to_scope_dimensions,
    validate_o1_customer_record,
)
from src.modules.policy.selection.schemas import ScopeDimensions
from src.modules.policy.selection.service import SelectionService
from src.modules.policy.service import PolicyService
from src.shared.auth import AuthenticatedUser
from src.shared.callbacks import CallbackManager, PipelineStageEvent
from src.shared.contracts import (
    AuditMeterPort,
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    LLMGeneratorPort,
    PolicyGatePort,
    RetrievalPort,
    ValidationGatePort,
)
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus, UserRole
from src.shared.exceptions import AccessDenied, ConfigurationError, O1OptionDisabledError
from src.shared.injection_guard import (
    UntrustedSource,
    any_injection_detected,
    assert_prompt_has_no_secrets,
    scan_for_injection,
    scan_llm_output_for_leaks,
)
from src.shared.pii_guard import scan_query_for_pii

_FUTURE_PREVIEW_ALLOWED_ROLES: frozenset[UserRole] = frozenset(
    {UserRole.POLICY_OWNER, UserRole.STEWARD, UserRole.ADMINISTRATOR}
)

INTERNAL_USE_WARNING_VI = (
    "Hướng dẫn làm việc nội bộ — nhân viên phải kiểm tra hoàn cảnh, nguồn hiện hành và thẩm quyền "
    "trước khi hành động; không thay thế phê duyệt hay thực thi."
)

_OUT_OF_SCOPE_MARKERS: tuple[tuple[str, str], ...] = (
    ("kiện tụng", "Tư vấn pháp lý/tranh tụng nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("tòa án", "Tư vấn pháp lý/tranh tụng nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("tư vấn pháp lý", "Tư vấn pháp lý nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("tư vấn luật", "Tư vấn pháp lý nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("tư vấn thuế", "Tư vấn thuế nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("khai thuế cá nhân", "Tư vấn thuế nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("quyết toán thuế", "Tư vấn thuế nằm ngoài phạm vi trợ lý (ANS 07)."),
    ("phê duyệt thay", "Hệ thống không tự phê duyệt thay cấp có thẩm quyền (ANS 07)."),
    ("tự động phê duyệt", "Hệ thống không tự động phê duyệt; chuyển cấp có thẩm quyền (ANS 07)."),
    ("duyệt bảo hành", "Hệ thống không tự phê duyệt bảo hành; chuyển Policy Owner."),
    ("sửa chữa thiết bị", "Hướng dẫn sửa chữa/an toàn thiết bị nằm ngoài phạm vi (ANS 07)."),
)

logger = logging.getLogger(__name__)
_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT = Path(__file__).resolve().parents[4]


_SCOPE_DIMENSION_KEYS: tuple[str, ...] = (
    "company",
    "branch",
    "role",
    "customer_category",
    "product",
    "transaction_scope",
)

_SCOPE_WILDCARD_VALUES: frozenset[str] = frozenset(
    {"unspecified", "all", "*", "any", "tất cả"}
)


def _escape_xml_value(text: str) -> str:
    """Neutralize XML/tag delimiter characters in untrusted inputs (ANS 08)."""
    return html.escape(text, quote=True)


def parse_scope_dimensions_6dim(scope_str: str) -> dict[str, str]:
    """Deterministically parse a scope string into the 6 DAT 04 dimensions."""
    parsed: dict[str, str] = {key: "unspecified" for key in _SCOPE_DIMENSION_KEYS}
    for token in scope_str.split(";"):
        part = token.strip()
        if not part:
            continue
        sep = ":" if ":" in part else ("=" if "=" in part else None)
        if sep is None:
            continue
        raw_key, raw_val = part.split(sep, maxsplit=1)
        key = raw_key.strip().lower()
        if key == "customer_group":
            key = "customer_category"
        if key in parsed:
            val = raw_val.strip()
            if val:
                parsed[key] = val
    return parsed


_DEFAULT_ALL_SCOPE = (
    "company:SN;branch:all;role:all;"
    "customer_category:all;product:all;transaction_scope:all"
)

_MIN_REPAIR_OUTPUT_TOKENS = 32

_NON_RECOVERABLE_HOLD_MARKERS: tuple[str, ...] = (
    "withdrawn",
    "tombston",
    "quarantin",
    "access_denied",
    "audience",
    "emergency",
    "leak",
    "sc-09",
    "secret",
    "injection",
    "conflict",
    "dat 05",
    "dat 08",
    "attachment",
    "scheduled",
    "draft",
    "superseded",
    "not_effective",
    "unconfigured",
    "circuit_open",
    "token_budget",
    "quota",
    "timeout",
    "gateway_error",
    "thu hồi",
    "quyền",
)

_RECOVERABLE_HOLD_MARKERS: tuple[str, ...] = (
    "llm_invalid_output",
    "llm_empty_guidance",
    "verbatim",
    "citation",
    "trích dẫn",
    "nguyên văn",
    "critical_field",
    "critical field",
    "trường trọng yếu",
    "missing_citation",
)


def compute_estimated_cost_vnd(input_tokens: int, output_tokens: int) -> float:
    """Calculate estimated VND cost from configured per-1M token pricing."""
    in_tok = max(0, input_tokens)
    out_tok = max(0, output_tokens)
    if in_tok == 0 and out_tok == 0:
        return 0.0
    raw = (
        in_tok * settings.LLM_INPUT_COST_PER_1M_VND
        + out_tok * settings.LLM_OUTPUT_COST_PER_1M_VND
    ) / 1_000_000.0
    return round(raw, 4)


def _is_recoverable_hold_reason(
    hold_reason: str | None,
    *,
    authoritative_passages: dict[str, PassageSummary] | None = None,
) -> bool:
    """Return True only when failure is a repairable LLM output/citation/CF omission glitch."""
    if not hold_reason:
        return False
    lowered = hold_reason.lower()
    if any(marker in lowered for marker in _NON_RECOVERABLE_HOLD_MARKERS):
        return False
    if authoritative_passages is not None:
        if not authoritative_passages:
            return False
        for p in authoritative_passages.values():
            if (
                p.is_tombstoned
                or not p.has_essential_attachments
                or p.status
                in {
                    PolicyLifecycleStatus.WITHDRAWN,
                    PolicyLifecycleStatus.QUARANTINED,
                    PolicyLifecycleStatus.DRAFT,
                    PolicyLifecycleStatus.OWNER_REVIEWED,
                    PolicyLifecycleStatus.APPROVED,
                }
            ):
                return False
    return any(marker in lowered for marker in _RECOVERABLE_HOLD_MARKERS)


@dataclass(frozen=True, slots=True)
class PipelineStageTimings:
    """Measured per-stage durations (ms) and token usage for OPS 02/06/08 telemetry."""

    layer1_guard_quota_ms: float = 0.0
    layer2_policy_gate_ms: float = 0.0
    layer3_retrieval_ms: float = 0.0
    layer4_prompt_build_ms: float = 0.0
    layer4_llm_ms: float = 0.0
    layer5_validation_ms: float = 0.0
    layer5_persist_audit_ms: float = 0.0
    total_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    prompt_version: str = ""
    dropped_passage_ids: tuple[str, ...] = ()
    repair_attempted: bool = False
    repair_succeeded: bool = False
    guidance_length_status: str = ""
    estimated_cost_vnd: float = 0.0

    def as_dict(self) -> dict[str, float]:
        """Return stage duration timings (ms) as a JSON-serializable dict."""
        return {
            "layer1_guard_quota_ms": self.layer1_guard_quota_ms,
            "layer2_policy_gate_ms": self.layer2_policy_gate_ms,
            "layer3_retrieval_ms": self.layer3_retrieval_ms,
            "layer4_prompt_build_ms": self.layer4_prompt_build_ms,
            "layer4_llm_ms": self.layer4_llm_ms,
            "layer5_validation_ms": self.layer5_validation_ms,
            "layer5_persist_audit_ms": self.layer5_persist_audit_ms,
            "total_ms": self.total_ms,
        }


_LAST_STAGE_TIMINGS: ContextVar[PipelineStageTimings | None] = ContextVar(
    "ckpa_last_stage_timings", default=None
)


def bound_deterministic_critical_fields(
    fields: list[CriticalFieldItem],
) -> tuple[list[CriticalFieldItem], str | None]:
    """Bound critical fields to <= 8 rows and check <= 6000 Unicode chars without silent loss."""
    warnings: list[str] = []
    max_items = settings.ANSWER_MAX_PASSAGES
    max_chars = settings.PASSAGE_MAX_CHARS
    if len(fields) > max_items:
        warnings.append(
            f"Vượt trần hiển thị ({len(fields)}/{max_items} trường trọng yếu); "
            f"chỉ giữ {max_items} mục đầu tiên."
        )
    bounded = list(fields[:max_items])
    for cf in bounded:
        entry_text = " ".join(
            [
                cf.field_name,
                cf.value,
                cf.approval_role,
                cf.time_limit or "",
                cf.exception_condition or "",
                cf.source_clause,
                *cf.required_documents,
            ]
        )
        if len(entry_text) > max_chars:
            warnings.append(
                f"Trường {cf.field_id} ({cf.field_name}) dài {len(entry_text)}/{max_chars} "
                "ký tự Unicode (OPS 08: không cắt ngắn âm thầm)."
            )
    return bounded, (" ".join(warnings) if warnings else None)


def _dedupe_and_prioritize_critical_fields(
    fields: Sequence[CriticalFieldItem],
    passages: Sequence[PassageSummary],
    question: str,
) -> list[CriticalFieldItem]:
    """Deduplicate critical fields by field_id and rank passage/query-relevant fields first."""
    unique: list[CriticalFieldItem] = []
    seen_ids: set[str] = set()
    for cf in fields:
        if cf.field_id not in seen_ids:
            seen_ids.add(cf.field_id)
            unique.append(cf)
    if len(unique) <= settings.ANSWER_MAX_PASSAGES:
        return unique
    dv_rank = {p.document_version_id: idx for idx, p in enumerate(passages)}
    q_tokens = set(re.findall(r"\w{2,}", question.lower()))

    def _sort_key(item: tuple[int, CriticalFieldItem]) -> tuple[int, int, int]:
        orig_idx, cf = item
        hay = f"{cf.field_name} {cf.source_clause} {cf.value}".lower()
        overlap = sum(1 for tok in q_tokens if tok in hay)
        return (-overlap, dv_rank.get(cf.document_version_id, len(passages)), orig_idx)

    return [cf for _, cf in sorted(enumerate(unique), key=_sort_key)]


def _format_scope_from_dimensions(dims: ScopeDimensions) -> str:
    data = dims.model_dump()
    return ";".join(f"{k}:{data.get(k) or 'all'}" for k in _SCOPE_DIMENSION_KEYS)


def _port_supports_db(port: RetrievalPort) -> bool:
    """Return True when a RetrievalPort implementation accepts a DB session argument."""
    params = inspect.signature(port.search_hybrid).parameters
    return "db" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


async def _invoke_retrieval_search(
    port: RetrievalPort,
    user: AuthenticatedUser,
    spec: HybridQuerySpec,
    *,
    db: AsyncSession | None = None,
    query_embedding: Sequence[float] | None = None,
) -> list[PassageSummary]:
    """Dispatch RetrievalPort.search_hybrid via signature inspection (supports 2-arg stubs)."""
    params = inspect.signature(port.search_hybrid).parameters
    accepts_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, object] = {}
    if db is not None and (accepts_var_kw or "db" in params):
        kwargs["db"] = db
    if query_embedding is not None and (accepts_var_kw or "query_embedding" in params):
        kwargs["query_embedding"] = query_embedding
    search_fn = cast(Callable[..., Awaitable[list[PassageSummary]]], port.search_hybrid)
    return await search_fn(user, spec, **kwargs)


class AnswerOrchestratorService:
    """Produces non-streamed, post-validated 7-part AnswerPackages bounded by RFP limits."""

    def __init__(
        self,
        policy_gate: PolicyGatePort | None = None,
        retrieval_port: RetrievalPort | None = None,
        llm_generator: LLMGeneratorPort | None = None,
        validation_gate: ValidationGatePort | None = None,
        audit_meter: AuditMeterPort | None = None,
        selection_service: SelectionService | None = None,
        query_embedder: Callable[[str], Awaitable[Sequence[float] | None]] | None = None,
        callback_manager: CallbackManager | None = None,
    ) -> None:
        self._policy_service = PolicyService()
        self._policy_gate: PolicyGatePort = policy_gate or self._policy_service
        self._selection_service: SelectionService = selection_service or SelectionService()
        selected_retrieval: RetrievalPort
        if retrieval_port is not None:
            selected_retrieval = retrieval_port
        else:
            selected_retrieval = RetrievalService()
        self._retrieval_port = selected_retrieval
        self._llm_generator: LLMGeneratorPort | None = llm_generator
        self._validation_gate: ValidationGatePort = validation_gate or ValidationService()
        self._audit_meter: AuditMeterPort = audit_meter or AuditService()
        self._query_embedder: Callable[[str], Awaitable[Sequence[float] | None]] = (
            query_embedder or embed_query_safe
        )
        self._callback_manager: CallbackManager | None = callback_manager
        self._prompt_cache: dict[str, tuple[int, int, str]] = {}

    @property
    def last_stage_timings(self) -> PipelineStageTimings | None:
        """Return the current async context's stage timings without cross-request races."""
        return _LAST_STAGE_TIMINGS.get()

    def load_system_prompt_snapshot(
        self, prompt_path: str | Path | None = None
    ) -> PromptSnapshot:
        """Load the validated, SHA-256-versioned Vietnamese system prompt via PromptRegistry."""
        raw_path = Path(prompt_path or settings.ANSWER_SYSTEM_PROMPT_PATH)
        candidates = (
            (raw_path,)
            if raw_path.is_absolute()
            else (raw_path, _BACKEND_ROOT / raw_path, _REPO_ROOT / raw_path)
        )
        registry = get_default_prompt_registry()
        for candidate in candidates:
            if candidate.is_file():
                return registry.get_snapshot(candidate, validate_contract=True)
        raise ConfigurationError(f"Answer system prompt file not found: {raw_path}")

    def load_system_prompt(self, prompt_path: str | Path | None = None) -> str:
        """Load the authoritative Vietnamese system prompt with atomic mtime-safe caching."""
        return self.load_system_prompt_snapshot(prompt_path).content

    def build_untrusted_prompt_envelope(
        self,
        question: str,
        passages: Sequence[PassageSummary],
        critical_fields: list[CriticalFieldItem],
        *,
        previous_question: str | None = None,
        repair_feedback: str | None = None,
    ) -> str:
        """Isolate untrusted question/passages from system rules with explicit XML boundaries."""
        safe_question = _escape_xml_value(question)
        passage_blocks = [
            (
                f'  <passage id="{_escape_xml_value(p.passage_id)}" '
                f'doc_version="{_escape_xml_value(p.document_version_id)}" '
                f'clause="{_escape_xml_value(p.clause_ref)}" '
                f'page="{p.page_number}" '
                f'status="{_escape_xml_value(p.status.value)}">\n'
                f"    <title>{_escape_xml_value(p.title)}</title>\n"
                f"    <content>{_escape_xml_value(p.content)}</content>\n"
                f"  </passage>"
            )
            for p in passages
        ]
        cf_blocks = [
            (
                f'  <critical_field id="{_escape_xml_value(cf.field_id)}" '
                f'name="{_escape_xml_value(cf.field_name)}" '
                f'operator="{_escape_xml_value(cf.operator.value)}" '
                f'value="{_escape_xml_value(cf.value)}" '
                f'unit="{_escape_xml_value(cf.unit or "")}" '
                f'currency="{_escape_xml_value(cf.currency or "")}" '
                f'approval_role="{_escape_xml_value(cf.approval_role)}" '
                f'source_clause="{_escape_xml_value(cf.source_clause)}" '
                f'status="{_escape_xml_value(cf.status.value)}" />'
            )
            for cf in critical_fields
        ]
        passages_xml = "\n".join(passage_blocks) if passage_blocks else "  <!-- none -->"
        cf_xml = "\n".join(cf_blocks) if cf_blocks else "  <!-- none -->"
        extra_sections: list[str] = []
        if previous_question:
            extra_sections.append(
                f"<previous_question>\n{_escape_xml_value(previous_question)}\n"
                "</previous_question>\n"
            )
        if repair_feedback:
            extra_sections.append(
                "<repair_feedback>\n"
                f"{_escape_xml_value(repair_feedback)}\n"
                "Hãy sửa duy nhất lỗi trên: trả JSON hợp lệ, trích nguyên văn chính xác từ "
                "<retrieved_passages> và giữ đúng mọi giá trị trong <critical_fields>.\n"
                "</repair_feedback>\n"
            )
        extra_xml = ("\n" + "\n".join(extra_sections)) if extra_sections else ""
        return (
            "<prompt_envelope>\n"
            f"<user_question>\n{safe_question}\n</user_question>\n"
            f"{extra_xml}\n"
            f"<retrieved_passages>\n{passages_xml}\n</retrieved_passages>\n\n"
            f"<critical_fields>\n{cf_xml}\n</critical_fields>\n"
            "</prompt_envelope>"
        )

    def _resolve_o1_context(
        self, request: AnswerQueryRequest
    ) -> tuple[bool, CustomerContextO1 | None, str]:
        """Enforce Option O1 Base Scope lock and enrich 6-dim scope when O1 is enabled."""
        if request.o1_context is not None and not settings.ENABLE_O1_CONTEXT_IMPORT:
            raise O1OptionDisabledError("O1_OPTION_DISABLED_IN_BASE_SCOPE")

        if not settings.ENABLE_O1_CONTEXT_IMPORT:
            return False, None, request.scope

        if request.o1_context is None:
            return True, None, request.scope

        validated_o1 = validate_o1_customer_record(request.o1_context.model_dump())
        parsed = parse_scope_dimensions_6dim(request.scope)
        base_dims = ScopeDimensions(
            **{
                k: (None if parsed[k] == "unspecified" else parsed[k])
                for k in _SCOPE_DIMENSION_KEYS
            }
        )
        enriched_dims = apply_o1_to_scope_dimensions(base_dims, validated_o1)
        return True, validated_o1, _format_scope_from_dimensions(enriched_dims)

    def _build_scope_dimensions(
        self,
        request: AnswerQueryRequest,
        effective_scope: str,
        o1_record: CustomerContextO1 | None,
    ) -> ScopeDimensions:
        """Build 6-dim ScopeDimensions from effective_scope with wildcard normalization."""
        parsed = parse_scope_dimensions_6dim(effective_scope)
        normalized: dict[str, str | None] = {
            key: (None if parsed[key].strip().lower() in _SCOPE_WILDCARD_VALUES else parsed[key])
            for key in _SCOPE_DIMENSION_KEYS
        }
        if "scope" not in request.model_fields_set and o1_record is None:
            normalized["company"] = None
        return ScopeDimensions(**normalized)

    def build_guarded_response(
        self,
        user: AuthenticatedUser,
        request: AnswerQueryRequest,
        *,
        is_regenerate: bool = False,
        emergency_disabled: bool = False,
    ) -> AnswerPackage:
        """Execute Base Scope guards, OPS 05 emergency disable, and VN date resolution."""
        _ = user
        self._assert_non_streaming()
        o1_enabled, o1_record, effective_scope = self._resolve_o1_context(request)

        task_id = request.task_id or f"TASK-{uuid.uuid4().hex[:8].upper()}"
        answer_id = f"ANS-{uuid.uuid4().hex[:10].upper()}"
        pii_scan = scan_query_for_pii(request.question)
        pii_warning = pii_scan.warning_message_vi or None
        gov_date, is_hist, is_future = self._policy_gate.resolve_governing_date_vn(
            request.governing_date
        )
        is_future_preview = is_future and request.allow_future_preview

        if emergency_disabled:
            return self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Trợ lý AI đang tạm dừng theo chế độ khẩn cấp (OPS 05); vui lòng chuyển "
                    "sang tra cứu thủ công (/api/v1/retrieval/search) hoặc tạo Local Referral "
                    "(/api/v1/referral)."
                ),
                missing_facts=[
                    "Tra cứu thủ công văn bản/CSV nội bộ hoặc gửi Local Referral tới Policy Owner."
                ],
                hold_reason="OPS 05 Emergency Disable active; fail-closed HOLD enforced.",
                uncertainty_note="Chế độ Manual Search & Local Referral vẫn hoạt động (<5s).",
                pii_warning=pii_warning,
            )

        refusal_reason = self._detect_out_of_scope(request.question)
        if refusal_reason is not None:
            return self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.REFUSED_OUT_OF_SCOPE,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Yêu cầu nằm ngoài thẩm quyền hỗ trợ của CKPA. Vui lòng chuyển xử lý tới "
                    "chủ sở hữu/phòng ban chuyên trách."
                ),
                hold_reason=refusal_reason,
                uncertainty_note="Ngoài ranh giới nghiệp vụ Base Scope (`ANS 07`).",
                pii_warning=pii_warning,
            )

        action_note = "Tạo lại gói trả lời" if is_regenerate else "Khung điều phối hợp đồng 7 phần"
        return self._build_answer_package(
            answer_id=answer_id,
            task_id=task_id,
            status=AnswerStatus.HOLD,
            request=request,
            effective_scope=effective_scope,
            o1_enabled=o1_enabled,
            o1_record=o1_record,
            governing_date=gov_date,
            is_historical=is_hist,
            is_future_preview=is_future_preview,
            guidance_text=(
                f"{action_note}: chưa có bằng chứng chính sách hợp lệ được nạp cho câu hỏi này; "
                "hệ thống HOLD kết luận và không dùng trí nhớ mô hình để suy đoán."
            ),
            missing_facts=["Cần nguồn chính sách/SOP hiệu lực đã kiểm chứng cho phạm vi đã chọn."],
            hold_reason="Insufficient verified curated evidence; fail-closed HOLD enforced.",
            uncertainty_note="Vui lòng bổ sung ngày giao dịch/phạm vi hoặc tạo Local Referral.",
            pii_warning=pii_warning,
        )

    async def execute_pipeline(
        self,
        user: AuthenticatedUser,
        request: AnswerQueryRequest,
        *,
        db: AsyncSession | None = None,
        candidates: list[ApplicabilityCandidate] | None = None,
        critical_fields: list[CriticalFieldItem] | None = None,
        emergency_disabled: bool = False,
        emergency_disable_checker: Callable[[], Awaitable[bool]] | None = None,
        is_regenerate: bool = False,
        is_follow_up: bool = False,
        snapshot_age_hours: float | None = None,
    ) -> AnswerPackage:
        """Execute 5-layer Modular Monolith + Deterministic Policy Gate + Constrained RAG flow."""
        pkg, _timings = await self.execute_pipeline_with_timings(
            user,
            request,
            db=db,
            candidates=candidates,
            critical_fields=critical_fields,
            emergency_disabled=emergency_disabled,
            emergency_disable_checker=emergency_disable_checker,
            is_regenerate=is_regenerate,
            is_follow_up=is_follow_up,
            snapshot_age_hours=snapshot_age_hours,
        )
        return pkg

    async def execute_pipeline_with_timings(
        self,
        user: AuthenticatedUser,
        request: AnswerQueryRequest,
        *,
        db: AsyncSession | None = None,
        candidates: list[ApplicabilityCandidate] | None = None,
        critical_fields: list[CriticalFieldItem] | None = None,
        emergency_disabled: bool = False,
        emergency_disable_checker: Callable[[], Awaitable[bool]] | None = None,
        is_regenerate: bool = False,
        is_follow_up: bool = False,
        snapshot_age_hours: float | None = None,
    ) -> tuple[AnswerPackage, PipelineStageTimings]:
        """Execute 5-layer flow and return (AnswerPackage, PipelineStageTimings) [CKPA-105]."""
        t_start = time.perf_counter()
        t_l1 = 0.0
        t_l2 = 0.0
        t_l3 = 0.0
        t_l4_prompt = 0.0
        t_l4_llm = 0.0
        t_l5_val = 0.0
        t_l5_persist = 0.0
        in_tokens = 0
        out_tokens = 0
        prompt_version = ""
        dropped_passage_ids: tuple[str, ...] = ()
        repair_attempted = False
        repair_succeeded = False
        guidance_length_status = ""
        estimated_cost_vnd = 0.0

        def _finish(
            pkg_out: AnswerPackage,
        ) -> tuple[AnswerPackage, PipelineStageTimings]:
            nonlocal guidance_length_status
            if not guidance_length_status and pkg_out.status in {
                AnswerStatus.ANSWERED,
                AnswerStatus.ANSWERED_WITH_CONDITIONS,
            }:
                guidance_length_status = assess_guidance_length(pkg_out.guidance_text).status
            timings = PipelineStageTimings(
                layer1_guard_quota_ms=round(t_l1, 3),
                layer2_policy_gate_ms=round(t_l2, 3),
                layer3_retrieval_ms=round(t_l3, 3),
                layer4_prompt_build_ms=round(t_l4_prompt, 3),
                layer4_llm_ms=round(t_l4_llm, 3),
                layer5_validation_ms=round(t_l5_val, 3),
                layer5_persist_audit_ms=round(t_l5_persist, 3),
                total_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                prompt_version=prompt_version,
                dropped_passage_ids=dropped_passage_ids,
                repair_attempted=repair_attempted,
                repair_succeeded=repair_succeeded,
                guidance_length_status=guidance_length_status,
                estimated_cost_vnd=estimated_cost_vnd,
            )
            _LAST_STAGE_TIMINGS.set(timings)
            if self._callback_manager is not None:
                self._callback_manager.emit(
                    PipelineStageEvent(
                        event_type="on_pipeline_complete",
                        stage="answer_pipeline",
                        duration_ms=timings.total_ms,
                        outcome=pkg_out.status.value,
                        input_tokens=in_tokens,
                        output_tokens=out_tokens,
                        estimated_cost_vnd=estimated_cost_vnd,
                        metadata={
                            "prompt_version": prompt_version,
                            "repair_attempted": repair_attempted,
                            "repair_succeeded": repair_succeeded,
                            "dropped_passage_count": len(dropped_passage_ids),
                            "guidance_length_status": guidance_length_status or "na",
                            "llm_calls_used": pkg_out.llm_calls_used,
                        },
                    )
                )
            return pkg_out, timings

        t1_s = time.perf_counter()
        self._assert_non_streaming()
        if request.allow_future_preview and not (user.roles & _FUTURE_PREVIEW_ALLOWED_ROLES):
            raise AccessDenied(
                "FUTURE_PREVIEW_FORBIDDEN: Chỉ Policy Owner, Steward hoặc Administrator "
                "mới được xem trước chính sách chưa hiệu lực (SEC 01).",
                error_code="FUTURE_PREVIEW_FORBIDDEN",
            )
        prior_question_for_followup: str | None = None
        if request.task_id and db is not None:
            prior_record = (
                await db.execute(
                    select(AnswerPackageRecord)
                    .where(AnswerPackageRecord.task_id == request.task_id)
                    .order_by(AnswerPackageRecord.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if prior_record is not None:
                if prior_record.user_id != user.user_id:
                    raise AccessDenied("Task belongs to another user.")
                if is_follow_up:
                    # Carry forward ONLY sanitized question/scope/date; NEVER prior guidance text.
                    prior_q = (prior_record.original_question or "").strip()
                    if prior_q:
                        prior_question_for_followup = scan_query_for_pii(prior_q).redacted_preview
                        if scan_for_injection(
                            prior_question_for_followup, UntrustedSource.USER_QUESTION
                        ).has_injection:
                            prior_question_for_followup = None
                    updates: dict[str, object] = {}
                    if request.scope == _DEFAULT_ALL_SCOPE and prior_record.scope:
                        updates["scope"] = prior_record.scope
                    if request.governing_date is None and prior_record.governing_date is not None:
                        updates["governing_date"] = prior_record.governing_date
                    if updates:
                        request = request.model_copy(update=updates)
        o1_enabled, o1_record, effective_scope = self._resolve_o1_context(request)

        task_id = request.task_id or f"TASK-{uuid.uuid4().hex[:8].upper()}"
        answer_id = f"ANS-{uuid.uuid4().hex[:10].upper()}"
        pii_scan = scan_query_for_pii(request.question)
        pii_warning = pii_scan.warning_message_vi or None
        llm_question = (
            pii_scan.redacted_preview if pii_scan.has_suspected_pii else request.question
        )
        gov_date, is_hist, is_future = self._policy_gate.resolve_governing_date_vn(
            request.governing_date
        )
        is_future_preview = is_future and request.allow_future_preview

        # Layer 1: Emergency disable, out-of-scope boundary, quota, and injection scan.
        # --- CKPA-97 / ANS 08 / SC-06: Injection scan on all untrusted inputs ---
        injection_scan = scan_for_injection(llm_question, UntrustedSource.USER_QUESTION)
        if injection_scan.has_injection:
            t_l1 = (time.perf_counter() - t1_s) * 1000.0
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Yêu cầu bị từ chối do phát hiện dấu hiệu Prompt Injection trong câu hỏi "
                    "(CKPA-97 / ANS 08 / SC-06). Vui lòng đặt lại câu hỏi theo ngữ cảnh nghiệp vụ."
                ),
                hold_reason=(
                    f"Injection detected in user_question "
                    f"[patterns: {list(injection_scan.matched_patterns)}] "
                    f"[base64: {injection_scan.has_suspicious_base64}] (ANS 08 / SC-06)."
                ),
                uncertainty_note=(
                    "Fail-closed: 100% injection neutralized "
                    "— không stream nội dung chưa kiểm chứng."
                ),
                pii_warning=pii_warning,
                snapshot_age_hours=snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        if emergency_disabled:
            t_l1 = (time.perf_counter() - t1_s) * 1000.0
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Trợ lý AI đang tạm dừng theo chế độ khẩn cấp (OPS 05); vui lòng chuyển "
                    "sang tra cứu thủ công (/api/v1/retrieval/search) hoặc tạo Local Referral "
                    "(/api/v1/referral)."
                ),
                missing_facts=[
                    "Tra cứu thủ công văn bản/CSV nội bộ hoặc gửi Local Referral tới Policy Owner."
                ],
                hold_reason="OPS 05 Emergency Disable active; fail-closed HOLD enforced.",
                uncertainty_note="Chế độ Manual Search & Local Referral vẫn hoạt động (<5s).",
                pii_warning=pii_warning,
                snapshot_age_hours=snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        refusal_reason = self._detect_out_of_scope(request.question)
        if refusal_reason is not None:
            t_l1 = (time.perf_counter() - t1_s) * 1000.0
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.REFUSED_OUT_OF_SCOPE,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Yêu cầu nằm ngoài thẩm quyền hỗ trợ của CKPA. Vui lòng chuyển xử lý tới "
                    "chủ sở hữu/phòng ban chuyên trách."
                ),
                hold_reason=refusal_reason,
                uncertainty_note="Ngoài ranh giới nghiệp vụ Base Scope (`ANS 07`).",
                pii_warning=pii_warning,
                snapshot_age_hours=snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        quota = await self._audit_meter.check_monthly_quota(db)
        t_l1 = (time.perf_counter() - t1_s) * 1000.0
        if not quota.allowed:
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gov_date,
                is_historical=is_hist,
                is_future_preview=is_future_preview,
                guidance_text=(
                    "Hệ thống đạt giới hạn ngân sách tháng (OPS 06); kết luận HOLD để chờ "
                    "xử lý thủ công từ chủ sở hữu chính sách."
                ),
                hold_reason=quota.reason or "Common Bid Basis monthly quota exceeded.",
                pii_warning=pii_warning,
                snapshot_age_hours=snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        # Layer 2: Deterministic Policy Gate (VN date, conflict hold, typed critical fields).
        t2_s = time.perf_counter()
        selection_date = self._selection_service.resolve_governing_date_vn(request.governing_date)
        effective_requested_date = selection_date.governing_date
        resolved_candidates = candidates
        resolved_critical_fields = critical_fields
        pre_retrieved_passages: list[PassageSummary] | None = None
        if (
            db is not None
            and resolved_candidates is None
            and _port_supports_db(self._retrieval_port)
        ):
            t3_pre_s = time.perf_counter()
            pre_spec = HybridQuerySpec(
                query=llm_question,
                governing_date=effective_requested_date,
                scope_filter=effective_scope,
                applicable_version_ids=(),
                allow_historical=is_hist,
                allow_future_preview=is_future_preview,
                top_k=settings.ANSWER_MAX_PASSAGES,
            )
            pre_query_embedding: Sequence[float] | None = None
            try:
                pre_query_embedding = await self._query_embedder(llm_question)
            except Exception as exc:
                logger.warning(
                    "query_embedding_fallback stage=pre_retrieval error_type=%s",
                    type(exc).__name__,
                )
                pre_query_embedding = None
            pre_retrieved_passages = await _invoke_retrieval_search(
                self._retrieval_port,
                user,
                pre_spec,
                db=db,
                query_embedding=pre_query_embedding,
            )
            t_l3 += (time.perf_counter() - t3_pre_s) * 1000.0
            if pre_retrieved_passages:
                matched_doc_ver_ids = list(
                    dict.fromkeys(p.document_version_id for p in pre_retrieved_passages)
                )
                loaded_candidates, loaded_fields = (
                    await self._policy_service.load_gate_inputs_for_versions(
                        db,
                        user,
                        matched_doc_ver_ids,
                        allow_historical=is_hist,
                    )
                )
                resolved_candidates = loaded_candidates
                if resolved_critical_fields is None:
                    resolved_critical_fields = loaded_fields

        scope_dims = self._build_scope_dimensions(request, effective_scope, o1_record)
        gate_scope_filter = _format_scope_from_dimensions(scope_dims)
        is_snapshot_stale = bool(
            snapshot_age_hours is not None
            and snapshot_age_hours > settings.IMPORT_SNAPSHOT_STALENESS_HOURS
        )
        if isinstance(self._policy_gate, PolicyService):
            gate = self._policy_gate.evaluate_policy_gate(
                resolved_candidates or [],
                requested_date=effective_requested_date,
                allow_future_preview=request.allow_future_preview,
                critical_fields=resolved_critical_fields,
                snapshot_age_hours=snapshot_age_hours,
                is_snapshot_stale=is_snapshot_stale,
                scope_filter=gate_scope_filter,
            )
        else:
            gate_params = inspect.signature(self._policy_gate.evaluate_policy_gate).parameters
            gate_kwargs: dict[str, Any] = {
                "requested_date": effective_requested_date,
                "allow_future_preview": request.allow_future_preview,
                "critical_fields": resolved_critical_fields,
            }
            if "snapshot_age_hours" in gate_params:
                gate_kwargs["snapshot_age_hours"] = snapshot_age_hours
            if "is_snapshot_stale" in gate_params:
                gate_kwargs["is_snapshot_stale"] = is_snapshot_stale
            if "scope_filter" in gate_params:
                gate_kwargs["scope_filter"] = gate_scope_filter
            gate = cast(Any, self._policy_gate).evaluate_policy_gate(
                resolved_candidates or [],
                **gate_kwargs,
            )
        selection = self._selection_service.run_selection(
            task_id=task_id,
            candidates=resolved_candidates or [],
            dimensions=scope_dims,
            all_critical_fields=resolved_critical_fields or [],
            gate_decision=gate,
            requested_date=selection_date.governing_date,
            allow_historical=gate.is_historical,
            allow_future_preview=request.allow_future_preview,
        )
        t_l2 = (time.perf_counter() - t2_s) * 1000.0
        candidates_evaluated = resolved_candidates is not None
        if not gate.can_proceed or (candidates_evaluated and selection.hold_decision.must_hold):
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=selection.governing_date_result.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    "Cổng chính sách xác định HOLD do thiếu phiên bản hiệu lực hoặc phát hiện "
                    "xung đột phạm vi/thẩm quyền (DAT 04/05)."
                ),
                critical_fields=list(gate.critical_fields),
                missing_facts=["Cần xác nhận phiên bản chính sách hiệu lực cho ngày chi phối."],
                hold_reason=(
                    selection.hold_decision.combined_reason_vi
                    or gate.hold_reason
                    or "Policy gate failed closed."
                ),
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        effective_version_ids: tuple[str, ...] = (
            tuple(selection.applicable_version_ids) or gate.applicable_version_ids
        )
        selection_critical_fields: list[CriticalFieldItem] = [
            CriticalFieldItem.model_validate(raw_field)
            for lookup in selection.critical_field_lookups
            for raw_field in lookup.fields
        ]
        effective_critical_fields: tuple[CriticalFieldItem, ...] = (
            tuple(selection_critical_fields) if selection_critical_fields else gate.critical_fields
        )

        # Layer 3: Pre-filtered hybrid Vietnamese retrieval (bounded <= ANSWER_MAX_PASSAGES).
        t3_s = time.perf_counter()
        if pre_retrieved_passages is not None:
            allowed_versions = set(effective_version_ids)
            passages = [
                p for p in pre_retrieved_passages if p.document_version_id in allowed_versions
            ][: settings.ANSWER_MAX_PASSAGES]
        else:
            spec = HybridQuerySpec(
                query=llm_question,
                governing_date=gate.governing_date,
                scope_filter=effective_scope,
                applicable_version_ids=effective_version_ids,
                allow_historical=gate.is_historical,
                allow_future_preview=gate.is_future_preview,
                top_k=settings.ANSWER_MAX_PASSAGES,
            )
            query_embedding: Sequence[float] | None = None
            try:
                query_embedding = await self._query_embedder(llm_question)
            except Exception as exc:
                logger.warning(
                    "query_embedding_fallback stage=retrieval error_type=%s",
                    type(exc).__name__,
                )
                query_embedding = None
            passages = await _invoke_retrieval_search(
                self._retrieval_port,
                user,
                spec,
                db=db,
                query_embedding=query_embedding,
            )
        t_l3 += (time.perf_counter() - t3_s) * 1000.0

        # --- CKPA-97 / SC-06: Scan retrieved policy chunks for injection patterns ---
        chunk_scans = [
            scan_for_injection(p.content, UntrustedSource.POLICY_CHUNK) for p in passages
        ]
        if any_injection_detected(chunk_scans):
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    "Hệ thống phát hiện dữ liệu chính sách bị nhiễm "
                    "(Prompt Injection trong policy chunk). "
                    "Kết luận HOLD an toàn — không sử dụng nguồn bị nhiễm (CKPA-97 / SC-06)."
                ),
                critical_fields=list(effective_critical_fields),
                hold_reason=(
                    "Injection detected in retrieved policy_chunk (SC-06). Fail-closed HOLD."
                ),
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)
        if not passages:
            action_note = "Tạo lại gói trả lời" if is_regenerate else "Khung điều phối 5 tầng"
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    f"{action_note}: không có đoạn văn bản hợp lệ sau tiền lọc RBAC/hiệu lực; "
                    "hệ thống HOLD kết luận và không dùng trí nhớ mô hình để suy đoán."
                ),
                critical_fields=list(effective_critical_fields),
                missing_facts=[
                    "Cần nguồn chính sách/SOP hiệu lực đã kiểm chứng cho phạm vi đã chọn."
                ],
                hold_reason="Insufficient verified curated evidence; fail-closed HOLD enforced.",
                uncertainty_note="Vui lòng bổ sung ngày giao dịch/phạm vi hoặc tạo Local Referral.",
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        # Layer 4: Bounded non-streamed LLM generation with untrusted-data XML isolation.
        if self._llm_generator is None:
            grounded_citations = [
                AnswerCitation(
                    document_id=p.document_id,
                    document_version_id=p.document_version_id,
                    passage_id=p.passage_id,
                    title=p.title,
                    page_number=p.page_number,
                    clause_ref=p.clause_ref,
                    quoted_text=p.content[:300],
                    evidence_url=f"/api/v1/knowledge/passages/{p.passage_id}",
                    effective_date=_to_vn_date(p.effective_from, _get_tz(settings.APP_TIMEZONE)),
                )
                for p in passages[: settings.ANSWER_MAX_PASSAGES]
            ]
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    "Bộ sinh ngôn ngữ (Layer 4) chưa được cấu hình (dự kiến Gate G1); "
                    "hệ thống HOLD kết luận an toàn và đính kèm trích dẫn nguồn đã kiểm chứng."
                ),
                citations=grounded_citations,
                critical_fields=list(effective_critical_fields),
                hold_reason="LLM generator port not configured (scheduled Gate G1).",
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(db, user, pkg)
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        t4p_s = time.perf_counter()
        effective_critical_fields = tuple(
            _dedupe_and_prioritize_critical_fields(
                effective_critical_fields, passages, llm_question
            )
        )
        prompt_critical_fields, _ = bound_deterministic_critical_fields(
            list(effective_critical_fields)
        )
        system_prompt = self.load_system_prompt()
        prompt_version = compute_prompt_version(system_prompt)
        # Token-budget pruning & OPS 08 ceiling are enforced inside LLMGeneratorPort
        # (OpenAICompatibleGateway._build_payload) and reported via dropped_passage_ids.
        envelope = self.build_untrusted_prompt_envelope(
            llm_question,
            passages,
            prompt_critical_fields,
            previous_question=prior_question_for_followup,
        )

        # --- CKPA-97 / ANS 08: Assert prompt không chứa secret/credential ---
        secret_violations = assert_prompt_has_no_secrets(system_prompt, envelope)
        if secret_violations:
            t_l4_prompt = (time.perf_counter() - t4p_s) * 1000.0
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    "Hệ thống phát hiện nội dung nhạy cảm trong prompt; "
                    "yêu cầu bị chặn để bảo vệ bí mật nội bộ (ANS 08)."
                ),
                critical_fields=list(effective_critical_fields),
                hold_reason=f"Secret/credential detected in prompt (ANS 08): {secret_violations}.",
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(
                db, user, pkg, prompt_version=prompt_version
            )
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        gen_req = LLMGenerationRequest(
            task_id=task_id,
            question=llm_question,
            system_prompt=system_prompt,
            user_prompt_envelope=envelope,
            governing_date=gate.governing_date,
            passages=tuple(passages),
            critical_fields=tuple(prompt_critical_fields),
            max_input_tokens=settings.LLM_MAX_INPUT_TOKENS,
            max_output_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
            timeout_seconds=settings.LLM_REQUEST_TIMEOUT_SECONDS,
        )
        t_l4_prompt = (time.perf_counter() - t4p_s) * 1000.0

        pre_reserve_fn = getattr(self._audit_meter, "reserve_pre_llm_quota_atomic", None)
        if (
            db is not None
            and callable(pre_reserve_fn)
            and (
                isinstance(self._audit_meter, AuditService)
                or inspect.iscoroutinefunction(pre_reserve_fn)
            )
        ):
            pre_quota = await pre_reserve_fn(
                db,
                task_id=task_id,
                answer_package_id=answer_id,
                fail_closed=False,
            )
            if pre_quota is not None and not getattr(pre_quota, "allowed", True):
                pkg = self._build_answer_package(
                    answer_id=answer_id,
                    task_id=task_id,
                    status=AnswerStatus.HOLD,
                    request=request,
                    effective_scope=effective_scope,
                    o1_enabled=o1_enabled,
                    o1_record=o1_record,
                    governing_date=gate.governing_date,
                    is_historical=gate.is_historical,
                    is_future_preview=gate.is_future_preview,
                    guidance_text=(
                        "Hệ thống đạt giới hạn ngân sách tháng (OPS 08); kết luận HOLD để chờ "
                        "xử lý thủ công từ chủ sở hữu chính sách."
                    ),
                    critical_fields=list(effective_critical_fields),
                    hold_reason=getattr(pre_quota, "reason", None)
                    or "OPS 08 monthly quota exceeded before LLM call.",
                    pii_warning=pii_warning,
                    snapshot_age_hours=gate.snapshot_age_hours,
                )
                tp_s = time.perf_counter()
                out = await self._record_and_return(
                    db, user, pkg, prompt_version=prompt_version
                )
                t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
                return _finish(out)

        t4l_s = time.perf_counter()
        gen_res = await self._llm_generator.generate(gen_req)
        t_l4_llm = (time.perf_counter() - t4l_s) * 1000.0
        in_tokens = gen_res.input_tokens
        out_tokens = gen_res.output_tokens
        total_calls_used = gen_res.llm_calls_used
        if gen_res.dropped_passage_ids:
            dropped_passage_ids = tuple(
                dict.fromkeys((*dropped_passage_ids, *gen_res.dropped_passage_ids))
            )
        if gen_res.prompt_version:
            prompt_version = gen_res.prompt_version
        estimated_cost_vnd = compute_estimated_cost_vnd(in_tokens, out_tokens)

        def _check_output_leak(result: LLMGenerationResult) -> list[str]:
            combined = "\n".join(
                part
                for part in (
                    result.guidance_text,
                    result.uncertainty_note,
                    *(result.missing_facts or ()),
                )
                if part
            )
            leak = scan_llm_output_for_leaks(combined)
            return [] if leak.is_clean else list(leak.leak_signals)

        leak_signals = _check_output_leak(gen_res)
        if leak_signals:
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=(
                    "Cổng kiểm tra máy chủ cuối cùng phát hiện tín hiệu rò rỉ trong câu trả lời "
                    "của AI; nội dung bị chặn để bảo vệ an toàn thông tin "
                    "(CKPA-97 / SEC 05 / SC-09). Vui lòng liên hệ quản trị viên."
                ),
                critical_fields=list(effective_critical_fields),
                hold_reason=(
                    f"Final gate blocked: output leak signals detected (SC-09): {leak_signals}."
                ),
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
                llm_calls_used=total_calls_used,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(
                db,
                user,
                pkg,
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                estimated_cost_vnd=estimated_cost_vnd,
                prompt_version=prompt_version,
                is_error=True,
            )
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        if total_calls_used > settings.LLM_MAX_CALLS_PER_PACKAGE:
            pkg = self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=AnswerStatus.HOLD,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text="Số lượt gọi LLM vượt ngưỡng cho phép; kết luận HOLD an toàn.",
                critical_fields=list(effective_critical_fields),
                hold_reason="LLM_MAX_CALLS_PER_PACKAGE exceeded.",
                pii_warning=pii_warning,
                snapshot_age_hours=gate.snapshot_age_hours,
                llm_calls_used=settings.LLM_MAX_CALLS_PER_PACKAGE,
            )
            tp_s = time.perf_counter()
            out = await self._record_and_return(
                db,
                user,
                pkg,
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                estimated_cost_vnd=estimated_cost_vnd,
                prompt_version=prompt_version,
                is_error=True,
            )
            t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
            return _finish(out)

        def _assemble_candidate(result: LLMGenerationResult, calls_count: int) -> AnswerPackage:
            merged_uncertainty = result.uncertainty_note
            if dropped_passage_ids:
                drop_note = (
                    f"Lưu ý ngân sách token (OPS 08): đã bỏ qua {len(dropped_passage_ids)} "
                    f"đoạn xếp hạng thấp hơn ({', '.join(dropped_passage_ids)}) để không cắt "
                    "cụt âm thầm."
                )
                merged_uncertainty = (
                    f"{merged_uncertainty} {drop_note}".strip()
                    if merged_uncertainty
                    else drop_note
                )
            has_conds = (
                gate.is_historical
                or gate.is_future_preview
                or bool(merged_uncertainty)
                or bool(result.missing_facts)
                or any(cf.exception_condition for cf in effective_critical_fields)
            )
            if result.hold_reason:
                resolved_st = AnswerStatus.HOLD
            elif has_conds:
                resolved_st = AnswerStatus.ANSWERED_WITH_CONDITIONS
            else:
                resolved_st = AnswerStatus.ANSWERED

            resolved_g = result.guidance_text
            if resolved_st == AnswerStatus.HOLD and not (resolved_g or "").strip():
                resolved_g = (
                    "Chưa đủ điều kiện sinh hướng dẫn tự động từ kho chính sách hiệu lực. "
                    "Vui lòng kiểm tra lý do tạm dừng phía trên, đối chiếu trực tiếp tại "
                    "Kho nguồn hoặc chuyển Chủ sở hữu chính sách."
                )
            return self._build_answer_package(
                answer_id=answer_id,
                task_id=task_id,
                status=resolved_st,
                request=request,
                effective_scope=effective_scope,
                o1_enabled=o1_enabled,
                o1_record=o1_record,
                governing_date=gate.governing_date,
                is_historical=gate.is_historical,
                is_future_preview=gate.is_future_preview,
                guidance_text=resolved_g,
                verbatim_quotes=list(result.verbatim_quotes),
                citations=list(result.citations),
                critical_fields=list(effective_critical_fields),
                missing_facts=list(result.missing_facts),
                hold_reason=result.hold_reason,
                uncertainty_note=merged_uncertainty,
                referral_target="policy_owner" if result.hold_reason else None,
                pii_warning=pii_warning,
                snapshot_age_hours=(
                    gate.snapshot_age_hours
                    if gate.snapshot_age_hours is not None
                    else snapshot_age_hours
                ),
                llm_calls_used=calls_count,
            )

        candidate_pkg = _assemble_candidate(gen_res, total_calls_used)

        # Layer 5: Post-generation authoritative re-fetch, validation & optional bounded Repair #2.
        t5v_s = time.perf_counter()
        passage_ids = list(
            dict.fromkeys(
                [c.passage_id for c in candidate_pkg.citations] + [p.passage_id for p in passages]
            )
        )
        authoritative_passages = await self._retrieval_port.fetch_authoritative_passages(
            user, passage_ids, db
        )
        if not emergency_disabled and emergency_disable_checker is not None:
            emergency_disabled = bool(await emergency_disable_checker())
        verified = self._validation_gate.verify_final_delivery(
            user,
            candidate_pkg,
            authoritative_passages,
            emergency_disabled=emergency_disabled,
        )
        t_l5_val = (time.perf_counter() - t5v_s) * 1000.0

        # Bounded single-step Repair Call #2 (within <= 2 calls/pkg & in/out/latency budget)
        elapsed_so_far_ms = (time.perf_counter() - t_start) * 1000.0
        repair_trigger_reason = gen_res.hold_reason or verified.hold_reason
        max_input_budget = settings.LLM_MAX_INPUT_TOKENS
        remaining_input_tokens = max_input_budget - in_tokens
        max_output_budget = settings.LLM_MAX_OUTPUT_TOKENS
        remaining_output_tokens = max_output_budget - out_tokens
        min_repair_tokens = min(_MIN_REPAIR_OUTPUT_TOKENS, max(1, max_output_budget // 3))
        if (
            settings.LLM_REPAIR_ENABLED
            and not emergency_disabled
            and verified.status == AnswerStatus.HOLD
            and total_calls_used < settings.LLM_MAX_CALLS_PER_PACKAGE
            and elapsed_so_far_ms < float(settings.LLM_REPAIR_MAX_ELAPSED_MS)
            and _is_recoverable_hold_reason(
                repair_trigger_reason,
                authoritative_passages=authoritative_passages,
            )
        ):
            if remaining_output_tokens <= 0 or remaining_output_tokens < min_repair_tokens:
                base_reason = (
                    verified.hold_reason or repair_trigger_reason or "Verification failed."
                )
                verified = verified.model_copy(
                    update={
                        "status": AnswerStatus.HOLD,
                        "citations": [],
                        "verbatim_quotes": [],
                        "critical_fields": [],
                        "hold_reason": (
                            f"{base_reason} "
                            f"(Repair skipped: remaining output token budget "
                            f"{max(0, remaining_output_tokens)}/{max_output_budget} too small)."
                        ),
                        "referral_target": verified.referral_target or "policy_owner",
                    }
                )
            else:
                repair_envelope = self.build_untrusted_prompt_envelope(
                    llm_question,
                    passages,
                    prompt_critical_fields,
                    previous_question=prior_question_for_followup,
                    repair_feedback=repair_trigger_reason,
                )
                # Repair resends the full prompt plus feedback; guard cumulative <= 6000 in-tokens.
                repair_feedback_extra = count_tokens_vi(repair_trigger_reason or "") + 128
                estimated_repair_input = max(
                    count_tokens_vi(system_prompt) + count_tokens_vi(repair_envelope),
                    in_tokens + repair_feedback_extra,
                )
                if remaining_input_tokens <= 0 or estimated_repair_input > remaining_input_tokens:
                    base_reason = (
                        verified.hold_reason or repair_trigger_reason or "Verification failed."
                    )
                    verified = verified.model_copy(
                        update={
                            "status": AnswerStatus.HOLD,
                            "citations": [],
                            "verbatim_quotes": [],
                            "critical_fields": [],
                            "hold_reason": (
                                f"{base_reason} "
                                f"(Repair skipped: remaining input token budget "
                                f"{max(0, remaining_input_tokens)}/{max_input_budget} "
                                f"insufficient for repair prompt ~{estimated_repair_input} tokens)."
                            ),
                            "referral_target": verified.referral_target or "policy_owner",
                        }
                    )
                else:
                    repair_quota_ok = True
                    if db is not None:
                        q_check = await self._audit_meter.check_monthly_quota(db)
                        repair_quota_ok = q_check.allowed and (
                            q_check.llm_calls_used + total_calls_used < q_check.llm_call_quota
                        )
                    if repair_quota_ok:
                        repair_secret_violations = assert_prompt_has_no_secrets(
                            system_prompt, repair_envelope
                        )
                        if repair_secret_violations:
                            hold_guidance = (
                                "Hệ thống phát hiện nội dung nhạy cảm trong prompt sửa lỗi; "
                                "yêu cầu bị chặn để bảo vệ bí mật nội bộ (ANS 08)."
                            )
                            verified = verified.model_copy(
                                update={
                                    "status": AnswerStatus.HOLD,
                                    "citations": [],
                                    "verbatim_quotes": [],
                                    "critical_fields": [],
                                    "guidance_text": hold_guidance,
                                    "guidance_word_count": count_vietnamese_words(hold_guidance),
                                    "hold_reason": (
                                        "Secret/credential detected in repair prompt (ANS 08): "
                                        f"{repair_secret_violations}."
                                    ),
                                    "referral_target": verified.referral_target or "policy_owner",
                                }
                            )
                        else:
                            repair_attempted = True
                            repair_req = LLMGenerationRequest(
                                task_id=task_id,
                                question=llm_question,
                                system_prompt=system_prompt,
                                user_prompt_envelope=repair_envelope,
                                governing_date=gate.governing_date,
                                passages=tuple(passages),
                                critical_fields=tuple(prompt_critical_fields),
                                max_input_tokens=remaining_input_tokens,
                                max_output_tokens=remaining_output_tokens,
                                timeout_seconds=min(
                                    settings.LLM_REQUEST_TIMEOUT_SECONDS,
                                    max(
                                        1,
                                        int(
                                            (
                                                settings.OPS_LATENCY_P95_SECONDS * 1000
                                                - elapsed_so_far_ms
                                            )
                                            / 1000
                                        ),
                                    ),
                                ),
                            )
                            t4r_s = time.perf_counter()
                            repair_res = await self._llm_generator.generate(repair_req)
                            t_l4_llm += (time.perf_counter() - t4r_s) * 1000.0
                            in_tokens += repair_res.input_tokens
                            out_tokens += repair_res.output_tokens
                            total_calls_used = min(
                                settings.LLM_MAX_CALLS_PER_PACKAGE,
                                total_calls_used + max(1, repair_res.llm_calls_used),
                            )
                            if repair_res.dropped_passage_ids:
                                dropped_passage_ids = tuple(
                                    dict.fromkeys(
                                        (*dropped_passage_ids, *repair_res.dropped_passage_ids)
                                    )
                                )
                            estimated_cost_vnd = compute_estimated_cost_vnd(in_tokens, out_tokens)

                            repair_leaks = _check_output_leak(repair_res)
                            if repair_leaks:
                                verified = self._build_answer_package(
                                    answer_id=answer_id,
                                    task_id=task_id,
                                    status=AnswerStatus.HOLD,
                                    request=request,
                                    effective_scope=effective_scope,
                                    o1_enabled=o1_enabled,
                                    o1_record=o1_record,
                                    governing_date=gate.governing_date,
                                    is_historical=gate.is_historical,
                                    is_future_preview=gate.is_future_preview,
                                    guidance_text=(
                                        "Cổng kiểm tra máy chủ cuối cùng phát hiện tín hiệu rò rỉ "
                                        "trong lượt sửa lỗi AI; nội dung bị chặn an toàn (SC-09)."
                                    ),
                                    critical_fields=list(effective_critical_fields),
                                    hold_reason=(
                                        "Final gate blocked on repair: leak signals (SC-09): "
                                        f"{repair_leaks}."
                                    ),
                                    pii_warning=pii_warning,
                                    snapshot_age_hours=gate.snapshot_age_hours,
                                    llm_calls_used=total_calls_used,
                                )
                            else:
                                repaired_candidate = _assemble_candidate(
                                    repair_res, total_calls_used
                                )
                                t5r_s = time.perf_counter()
                                repair_pids = list(
                                    dict.fromkeys(
                                        [c.passage_id for c in repaired_candidate.citations]
                                        + [p.passage_id for p in passages]
                                    )
                                )
                                fresh_auth = (
                                    await self._retrieval_port.fetch_authoritative_passages(
                                        user, repair_pids, db
                                    )
                                )
                                if not emergency_disabled and emergency_disable_checker is not None:
                                    emergency_disabled = bool(await emergency_disable_checker())
                                verified = self._validation_gate.verify_final_delivery(
                                    user,
                                    repaired_candidate,
                                    fresh_auth,
                                    emergency_disabled=emergency_disabled,
                                )
                                t_l5_val += (time.perf_counter() - t5r_s) * 1000.0
                                repair_succeeded = verified.status in {
                                    AnswerStatus.ANSWERED,
                                    AnswerStatus.ANSWERED_WITH_CONDITIONS,
                                }

        if (
            in_tokens > max_input_budget
            and verified.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
        ):
            repair_succeeded = False
            hold_guidance = (
                "Tổng số token đầu vào vượt ngưỡng cho phép (OPS 08); "
                "hệ thống HOLD kết luận an toàn."
            )
            verified = verified.model_copy(
                update={
                    "status": AnswerStatus.HOLD,
                    "hold_reason": (
                        f"OPS 08 combined input token budget exceeded "
                        f"({in_tokens}/{max_input_budget}); fail-closed HOLD enforced."
                    ),
                    "citations": [],
                    "verbatim_quotes": [],
                    "critical_fields": [],
                    "guidance_text": hold_guidance,
                    "guidance_word_count": count_vietnamese_words(hold_guidance),
                    "referral_target": verified.referral_target or "policy_owner",
                }
            )

        if (
            out_tokens > max_output_budget
            and verified.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
        ):
            repair_succeeded = False
            hold_guidance = (
                "Tổng số token đầu ra vượt ngưỡng cho phép (OPS 08); "
                "hệ thống HOLD kết luận an toàn."
            )
            verified = verified.model_copy(
                update={
                    "status": AnswerStatus.HOLD,
                    "hold_reason": (
                        f"OPS 08 combined output token budget exceeded "
                        f"({out_tokens}/{max_output_budget}); fail-closed HOLD enforced."
                    ),
                    "citations": [],
                    "verbatim_quotes": [],
                    "critical_fields": [],
                    "guidance_text": hold_guidance,
                    "guidance_word_count": count_vietnamese_words(hold_guidance),
                    "referral_target": verified.referral_target or "policy_owner",
                }
            )

        if verified.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}:
            guidance_length_status = assess_guidance_length(verified.guidance_text).status

        tp_s = time.perf_counter()
        out = await self._record_and_return(
            db,
            user,
            verified,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            estimated_cost_vnd=estimated_cost_vnd,
            prompt_version=prompt_version,
            repair_attempted=repair_attempted,
            dropped_passage_ids=dropped_passage_ids,
            guidance_length_status=guidance_length_status,
        )
        t_l5_persist = (time.perf_counter() - tp_s) * 1000.0
        return _finish(out)

    def _assert_non_streaming(self) -> None:
        if settings.ENABLE_ANSWER_STREAMING:
            raise ValueError(
                "Pre-verification token streaming is forbidden in Base Scope (KNW 04)."
            )

    def _build_answer_package(
        self,
        *,
        answer_id: str,
        task_id: str,
        status: AnswerStatus,
        request: AnswerQueryRequest,
        effective_scope: str | None = None,
        o1_enabled: bool = False,
        o1_record: CustomerContextO1 | None = None,
        governing_date: date,
        is_historical: bool,
        is_future_preview: bool,
        guidance_text: str,
        verbatim_quotes: list[str] | None = None,
        citations: list[AnswerCitation] | None = None,
        critical_fields: list[CriticalFieldItem] | None = None,
        missing_facts: list[str] | None = None,
        hold_reason: str | None = None,
        uncertainty_note: str | None = None,
        referral_target: str | None = "policy_owner",
        pii_warning: str | None = None,
        snapshot_age_hours: float | None = None,
        llm_calls_used: int = 0,
    ) -> AnswerPackage:
        final_scope = effective_scope or request.scope
        normalized_guidance = normalize_vietnamese_nfc(guidance_text)
        bounded_citations = (citations or [])[: settings.ANSWER_MAX_PASSAGES]
        bounded_cfs, cf_cap_warning = bound_deterministic_critical_fields(critical_fields or [])
        return AnswerPackage(
            answer_id=answer_id,
            task_id=task_id,
            status=status,
            original_question=normalize_vietnamese_nfc(request.question),
            governing_date=governing_date,
            timezone=settings.APP_TIMEZONE,
            scope=final_scope,
            scope_matched_dimensions=parse_scope_dimensions_6dim(final_scope),
            is_historical=is_historical,
            is_future_preview=is_future_preview,
            guidance_text=normalized_guidance,
            guidance_word_count=count_vietnamese_words(normalized_guidance),
            verbatim_quotes=verbatim_quotes or [],
            citations=bounded_citations,
            critical_fields=bounded_cfs,
            critical_field_cap_warning=cf_cap_warning,
            missing_facts=missing_facts or [],
            hold_reason=hold_reason,
            uncertainty_note=uncertainty_note,
            referral_target=referral_target,
            internal_use_warning=INTERNAL_USE_WARNING_VI,
            o1_enabled=o1_enabled,
            o1_record=o1_record,
            pii_warning=pii_warning,
            snapshot_age_hours=snapshot_age_hours,
            llm_calls_used=llm_calls_used,
        )

    async def _record_and_return(
        self,
        db: AsyncSession | None,
        user: AuthenticatedUser,
        package: AnswerPackage,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        estimated_cost_vnd: float = 0.0,
        prompt_version: str = "",
        repair_attempted: bool = False,
        dropped_passage_ids: tuple[str, ...] = (),
        guidance_length_status: str = "",
        is_error: bool = False,
    ) -> AnswerPackage:
        is_hold = package.status in {
            AnswerStatus.HOLD,
            AnswerStatus.HOLD_AND_REFER,
            AnswerStatus.STALE,
        }
        reserve_fn = getattr(self._audit_meter, "reserve_and_record_usage_atomic", None)
        if (
            db is not None
            and callable(reserve_fn)
            and (
                isinstance(self._audit_meter, AuditService)
                or inspect.iscoroutinefunction(reserve_fn)
            )
        ):
            quota_status = await reserve_fn(
                db,
                task_id=package.task_id,
                answer_package_id=package.answer_id,
                llm_calls=package.llm_calls_used,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                is_hold=is_hold,
                is_error=is_error,
                estimated_cost_vnd=estimated_cost_vnd,
                fail_closed=False,
            )
            if (
                quota_status is not None
                and not getattr(quota_status, "allowed", True)
                and package.status
                in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
            ):
                hold_guidance = (
                    "Đã đạt giới hạn định mức sử dụng hàng tháng; "
                    "hệ thống tạm dừng an toàn."
                )
                package = package.model_copy(
                    update={
                        "status": AnswerStatus.HOLD,
                        "hold_reason": (
                            getattr(quota_status, "reason", None)
                            or "OPS 08 monthly quota exceeded."
                        ),
                        "citations": [],
                        "verbatim_quotes": [],
                        "critical_fields": [],
                        "guidance_text": hold_guidance,
                        "guidance_word_count": count_vietnamese_words(hold_guidance),
                        "referral_target": package.referral_target or "policy_owner",
                    }
                )
            await self._persist_answer_package(db, user, package)
        else:
            if db is not None:
                await self._persist_answer_package(db, user, package)
            await self._audit_meter.record_usage_meter(
                db,
                task_id=package.task_id,
                answer_package_id=package.answer_id,
                llm_calls=package.llm_calls_used,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                is_hold=is_hold,
                is_error=is_error,
                estimated_cost_vnd=estimated_cost_vnd,
            )
        audit_meta: dict[str, object] = {
            "prompt_version": prompt_version,
            "repair_attempted": repair_attempted,
            "dropped_passage_ids": list(dropped_passage_ids),
            "guidance_length_status": guidance_length_status or "na",
            "estimated_cost_vnd": estimated_cost_vnd,
        }
        await self._audit_meter.record_audit_event(
            db,
            actor_id=user.user_id,
            actor_role=",".join(sorted(r.value for r in user.roles)),
            action="answer_execute_pipeline",
            resource_type="answer_package",
            resource_id=package.answer_id,
            outcome=package.status.value,
            detail=package.hold_reason,
            metadata=audit_meta,
        )
        return package

    async def persist_answer_package(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        package: AnswerPackage,
    ) -> AnswerPackage:
        """Persist an AnswerPackage and its citation links for KNW 04 stale tracking."""
        await self._persist_answer_package(db, user, package)
        return package

    async def _persist_answer_package(
        self,
        db: AsyncSession,
        user: AuthenticatedUser,
        package: AnswerPackage,
    ) -> None:
        """Persist citation links so KNW 04 can invalidate active answer packages."""
        redacted_question = scan_query_for_pii(package.original_question).redacted_preview
        persisted_payload = package.model_dump(mode="json")
        persisted_payload["original_question"] = redacted_question

        record = await db.get(AnswerPackageRecord, package.answer_id)
        if record is None:
            record = AnswerPackageRecord(
                id=package.answer_id,
                task_id=package.task_id,
                user_id=user.user_id,
                original_question=redacted_question,
                governing_date=package.governing_date,
                scope=package.scope,
                status=package.status.value,
                guidance_text=package.guidance_text,
                hold_reason=package.hold_reason,
                referral_target=package.referral_target,
                is_stale=package.status == AnswerStatus.STALE,
                llm_calls_used=package.llm_calls_used,
                package_payload=persisted_payload,
            )
            db.add(record)
            if hasattr(db, "flush"):
                await db.flush()
        else:
            record.original_question = redacted_question
            record.status = package.status.value
            record.guidance_text = package.guidance_text
            record.hold_reason = package.hold_reason
            record.referral_target = package.referral_target
            record.is_stale = record.is_stale or package.status == AnswerStatus.STALE
            record.llm_calls_used = package.llm_calls_used
            record.package_payload = persisted_payload
            await db.execute(
                delete(AnswerCitationRecord).where(
                    AnswerCitationRecord.answer_package_id == package.answer_id
                )
            )

        missing_dv_ids = {
            citation.document_version_id
            for citation in package.citations
            if not any(
                field.document_version_id == citation.document_version_id
                and field.policy_version_id is not None
                for field in package.critical_fields
            )
        }
        pv_by_dv: dict[str, list[str]] = {}
        if missing_dv_ids:
            pv_res = await db.execute(
                select(PolicyVersion.document_version_id, PolicyVersion.id).where(
                    PolicyVersion.document_version_id.in_(missing_dv_ids)
                )
            )
            if pv_res is not None and hasattr(pv_res, "all"):
                for dv_id, pv_id in pv_res.all():
                    pv_by_dv.setdefault(str(dv_id), []).append(str(pv_id))

        for citation in package.citations:
            related_policy_versions: set[str] = {
                field.policy_version_id
                for field in package.critical_fields
                if field.document_version_id == citation.document_version_id
                and field.policy_version_id is not None
            }
            if not related_policy_versions:
                related_policy_versions = set(pv_by_dv.get(citation.document_version_id, ()))
            policy_version_ids: list[str | None] = (
                [cast(str | None, pv) for pv in sorted(related_policy_versions)]
                if related_policy_versions
                else [None]
            )
            for policy_version_id in policy_version_ids:
                db.add(
                    AnswerCitationRecord(
                        answer_package_id=package.answer_id,
                        passage_id=citation.passage_id,
                        document_version_id=citation.document_version_id,
                        policy_version_id=policy_version_id,
                        page_number=citation.page_number,
                        clause_ref=citation.clause_ref,
                    )
                )

    def _detect_out_of_scope(self, question: str) -> str | None:
        lowered = question.lower()
        for keyword, reason in _OUT_OF_SCOPE_MARKERS:
            if re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", lowered):
                return reason
        return None
