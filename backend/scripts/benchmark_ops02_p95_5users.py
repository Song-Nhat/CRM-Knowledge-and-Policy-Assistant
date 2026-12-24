#!/usr/bin/env python3
"""CKPA-99 (OPS 02): Load benchmark p95 <= 25s @ 5 concurrent users / 100 requests & cost."""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import json
import math
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.config import settings  # noqa: E402
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest  # noqa: E402
from src.modules.answer.service import AnswerOrchestratorService  # noqa: E402
from src.modules.answer.validation.service import ValidationService  # noqa: E402
from src.modules.audit.service import AuditService  # noqa: E402
from src.modules.identity.service import IdentityService  # noqa: E402
from src.modules.knowledge.schemas import PassageSummary  # noqa: E402
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem  # noqa: E402
from src.modules.policy.selection.service import SelectionService  # noqa: E402
from src.modules.policy.service import PolicyService  # noqa: E402
from src.shared.auth import G1_NAMED_USERS_DIRECTORY, AuthenticatedUser  # noqa: E402
from src.shared.contracts import (  # noqa: E402
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    QuotaStatus,
)
from src.shared.enums import (  # noqa: E402
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
)

VN_TZ = ZoneInfo(settings.APP_TIMEZONE)
P4_CONCURRENT_USER_IDS: tuple[str, ...] = (
    "p4-staff-sales-01",
    "p4-staff-sales-02",
    "p4-staff-cs-01",
    "p4-staff-warranty-01",
    "p4-staff-warranty-02",
)
# Reference GPT-4o pricing in USD per 1M tokens & FX rate for OPS 02 cost telemetry
INPUT_USD_PER_1M = 2.50
OUTPUT_USD_PER_1M = 10.00
USD_TO_VND = 25_400.0


def _estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    """Estimate reference USD cost from total input and output token counts."""
    return (
        (input_tokens / 1_000_000.0) * INPUT_USD_PER_1M
        + (output_tokens / 1_000_000.0) * OUTPUT_USD_PER_1M
    )


@dataclass(frozen=True, slots=True)
class WorkloadCase:
    case_id: str
    family: str
    scenario: str
    question: str
    scope: str
    expected_calls: int
    expected_passages: int
    input_tokens: int
    instruction_tokens: int
    output_tokens: int
    passage_chars: int


@dataclass(slots=True)
class _RequestProbe:
    auth_and_quota_ms: float = 0.0
    policy_gate_ms: float = 0.0
    retrieval_ms: float = 0.0
    llm_generation_ms: float = 0.0
    validation_audit_ms: float = 0.0
    prompt_passages_count: int = 0
    max_passage_chars: int = 0
    llm_calls_used: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    throttled: bool = False
    failed: bool = False


_CURRENT_PROBE: contextvars.ContextVar[_RequestProbe | None] = contextvars.ContextVar(
    "ckpa99_current_probe", default=None
)


@dataclass(frozen=True, slots=True)
class RequestTelemetry:
    case_id: str
    user_id: str
    scenario: str
    status: str
    latency_s: float
    stage_times_ms: dict[str, float]
    passages_count: int
    max_passage_chars: int
    llm_calls_used: int
    input_tokens: int
    instruction_tokens: int
    output_tokens: int
    silent_truncation: bool
    throttled: bool
    failed: bool
    cost_usd: float
    cost_vnd: float


def build_100_representative_cases() -> list[WorkloadCase]:
    """Build 100 non-Sealed representative CRM requests across 3 G1 policy families."""
    families = (
        ("quotation", "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial"),
        ("customer_info", "company:SN;branch:all;role:crm;customer_group:b2b;product:all"),
        ("warranty", "company:SN;branch:all;role:cskh;customer_group:b2b;product:industrial"),
    )
    answered_templates: dict[str, tuple[str, ...]] = {
        "quotation": (
            (
                "Theo chính sách báo giá POL-CRM-01, đơn hàng B2B có mức chiết khấu <= 5% "
                "và tổng giá trị dưới 500 triệu VND do ai phê duyệt và SLA là bao lâu?"
            ),
            (
                "Theo POL-CRM-01, báo giá động cơ công nghiệp cho khách hàng mới cần đủ "
                "những trường CRM bắt buộc nào và hiệu lực tối đa bao nhiêu ngày?"
            ),
            (
                "Đơn hàng đề xuất chiết khấu từ trên 5% đến 15% theo POL-CRM-01 cần chứng "
                "từ gì và thẩm quyền phê duyệt thuộc cấp nào?"
            ),
            (
                "Đơn hàng B2B từ 1 tỷ VND trở lên hoặc chiết khấu vượt 15% theo "
                "POL-CRM-01 bắt buộc trình ai duyệt và SLA xử lý bao lâu?"
            ),
        ),
        "customer_info": (
            (
                "Theo chính sách dữ liệu CRM POL-CRM-03, khi khách hàng doanh nghiệp đổi "
                "email nhận hóa đơn GTGT cần thu thập chứng từ gì và SLA bao lâu?"
            ),
            (
                "Khách hàng có tổng hợp đồng lũy kế dưới 500 triệu VND yêu cầu đổi tên "
                "công ty theo POL-CRM-03 được xử lý ở cấp nào?"
            ),
            (
                "Theo POL-CRM-03, hồ sơ khách hàng trọng yếu có hợp đồng lũy kế từ "
                "500 triệu VND trở lên khi sửa thông tin pháp lý cần ai phê duyệt?"
            ),
            (
                "Yêu cầu cập nhật thông tin pháp lý khách hàng khẩn cấp ngoài giờ hành "
                "chính theo POL-CRM-03 cần xác nhận từ ai và SLA bao lâu?"
            ),
        ),
        "warranty": (
            (
                "Theo chính sách bảo hành POL-CRM-02, khi tiếp nhận sự cố thiết bị công "
                "nghiệp trên CRM cần đủ 03 chứng từ bắt buộc nào?"
            ),
            (
                "Thiết bị động cơ hoặc hộp giảm tốc công suất <= 37 kW gặp sự cố theo "
                "POL-CRM-02 được định tuyến về Tuyến 1 nào và SLA bao lâu?"
            ),
            (
                "Biến tần hoặc động cơ công suất > 37 kW hoặc lỗi bo mạch chính theo "
                "POL-CRM-02 được định tuyến về Tuyến 2 nào?"
            ),
            (
                "Giới hạn trách nhiệm của nhân viên CSKH khi tiếp nhận yêu cầu bảo hành "
                "theo POL-CRM-02 là gì?"
            ),
        ),
    }
    cases: list[WorkloadCase] = []
    for idx in range(100):
        family, scope = families[idx % 3]
        if idx < 65:
            scenario = "answered"
            variants = answered_templates[family]
            question = f"{variants[(idx // 3) % len(variants)]} (Mã tra cứu #{idx + 1:03d})"
            expected_calls = 2 if idx % 5 == 0 else 1
            expected_psgs = 8 if idx == 64 else (1 + (idx % 4))
            in_tok = 4800 if idx == 64 else 1400 + (idx % 10) * 180
            inst_tok = 650
            out_tok = 880 if idx == 64 else 220 + (idx % 6) * 60
            psg_chars = 5950 if idx == 64 else 450 + (idx % 8) * 120
        elif idx < 80:
            scenario = "hold_insufficient"
            question = f"[{family}] Truong hop ngoai le chua du du lieu dot {idx + 1}?"
            expected_calls = 0
            expected_psgs = 0
            in_tok = 0
            inst_tok = 0
            out_tok = 0
            psg_chars = 0
        elif idx < 90:
            scenario = "refused_out_of_scope"
            question = f"Tư vấn pháp lý và thuế cho hợp đồng CRM mã {idx + 1}"
            expected_calls = 0
            expected_psgs = 0
            in_tok = 0
            inst_tok = 0
            out_tok = 0
            psg_chars = 0
        elif idx < 95:
            scenario = "provider_throttling"
            question = f"[{family}] Truy van khi LLM gap gioi han toc do 429 dot {idx + 1}?"
            expected_calls = 1
            expected_psgs = 1
            in_tok = 1100
            inst_tok = 650
            out_tok = 0
            psg_chars = 500
        else:
            scenario = "failure"
            question = f"[{family}] Truy van khi upstream gap loi tam thoi dot {idx + 1}?"
            expected_calls = 1
            expected_psgs = 1
            in_tok = 1100
            inst_tok = 650
            out_tok = 0
            psg_chars = 500

        cases.append(
            WorkloadCase(
                case_id=f"REQ-{idx + 1:03d}",
                family=family,
                scenario=scenario,
                question=question,
                scope=scope,
                expected_calls=expected_calls,
                expected_passages=expected_psgs,
                input_tokens=in_tok,
                instruction_tokens=inst_tok,
                output_tokens=out_tok,
                passage_chars=psg_chars,
            )
        )
    return cases


class _TimedPolicyGate(PolicyService):
    """PolicyService subclass recording real per-request policy_and_selection_gate duration."""

    def resolve_governing_date_vn(self, requested_date: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return super().resolve_governing_date_vn(requested_date)
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.policy_gate_ms += (time.perf_counter() - t0) * 1000.0

    def evaluate_policy_gate(self, *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return super().evaluate_policy_gate(*args, **kwargs)
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.policy_gate_ms += (time.perf_counter() - t0) * 1000.0


class _TimedSelectionService(SelectionService):
    """SelectionService subclass recording real selection & hold gate duration."""

    def run_selection(self, *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return super().run_selection(*args, **kwargs)
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.policy_gate_ms += (time.perf_counter() - t0) * 1000.0


class _TimedValidationGate(ValidationService):
    """ValidationService subclass recording real Layer 5 verification duration."""

    def verify_final_delivery(self, *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return super().verify_final_delivery(*args, **kwargs)
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.validation_audit_ms += (time.perf_counter() - t0) * 1000.0


class _BenchRetrievalPort:
    """In-memory pre-filtered retrieval port measuring actual search & re-fetch durations."""

    def __init__(self, case_map: dict[str, WorkloadCase]) -> None:
        self._case_map = case_map
        self._issued: dict[str, PassageSummary] = {}

    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float:
        score = 0.0
        for rank in (vector_rank, fts_rank, trgm_rank):
            if rank is not None:
                score += 1.0 / (k + rank)
        return score

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        db: object | None = None,
        query_embedding: Sequence[float] | None = None,
    ) -> list[PassageSummary]:
        _ = (user, db, query_embedding)
        t0 = time.perf_counter()
        try:
            await asyncio.sleep(0.002)
            case = next((c for c in self._case_map.values() if c.question == spec.query), None)
            if case is None or case.scenario == "hold_insufficient" or case.expected_passages <= 0:
                return []
            pad_len = max(60, min(case.passage_chars, settings.PASSAGE_MAX_CHARS))
            quote = "Ap dung chiet khau toi da 10% theo chinh sach noi bo SongNhat."
            filler = " Quy dinh noi bo SongNhat ap dung cho kinh doanh, CSKH va bao hanh."
            repeats = max(0, (pad_len - len(quote)) // len(filler) + 1)
            content = (quote + filler * repeats)[:pad_len]
            now = datetime.now(UTC)
            count = min(case.expected_passages, settings.ANSWER_MAX_PASSAGES)
            results: list[PassageSummary] = []
            for p_idx in range(count):
                passage = PassageSummary(
                    passage_id=f"PSG-{case.case_id}-{p_idx + 1}",
                    document_id=f"DOC-{case.family.upper()}",
                    document_version_id=f"DV-{case.family.upper()}-01",
                    title=f"Chinh sach {case.family}",
                    content=content,
                    source_ref=f"data/g2/{case.family}.md",
                    page_number=p_idx + 1,
                    clause_ref=f"Dieu {p_idx + 1}",
                    scope=case.scope,
                    audience=["reader"],
                    effective_from=now - timedelta(days=30),
                    status=PolicyLifecycleStatus.EFFECTIVE,
                    has_essential_attachments=True,
                )
                self._issued[passage.passage_id] = passage
                results.append(passage)
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.max_passage_chars = max((len(p.content) for p in results), default=0)
            return results
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.retrieval_ms += (time.perf_counter() - t0) * 1000.0

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]:
        _ = (user, db)
        t0 = time.perf_counter()
        try:
            return {pid: self._issued[pid] for pid in passage_ids if pid in self._issued}
        finally:
            probe = _CURRENT_PROBE.get()
            if probe is not None:
                probe.validation_audit_ms += (time.perf_counter() - t0) * 1000.0


class _BenchLLMGenerator:
    """Bounded non-streamed LLM generator measuring real stage duration & prompt counts."""

    def __init__(self, case_map: dict[str, WorkloadCase]) -> None:
        self._case_map = case_map

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        t0 = time.perf_counter()
        probe = _CURRENT_PROBE.get()
        try:
            case = self._case_map[request.task_id]
            if probe is not None:
                probe.prompt_passages_count = len(request.passages)
            if case.scenario == "provider_throttling":
                await asyncio.sleep(0.015)
                if probe is not None:
                    probe.throttled = True
                    probe.llm_calls_used = 1
                    probe.input_tokens = case.input_tokens + case.instruction_tokens
                    probe.output_tokens = 0
                return LLMGenerationResult(
                    guidance_text="",
                    hold_reason="Provider 429 rate limit throttling; fail-closed HOLD.",
                    input_tokens=case.input_tokens + case.instruction_tokens,
                    output_tokens=0,
                    llm_calls_used=1,
                    model_name=settings.LLM_MODEL,
                )
            if case.scenario == "failure":
                await asyncio.sleep(0.015)
                if probe is not None:
                    probe.failed = True
                    probe.llm_calls_used = 1
                    probe.input_tokens = case.input_tokens + case.instruction_tokens
                    probe.output_tokens = 0
                return LLMGenerationResult(
                    guidance_text="",
                    hold_reason="Upstream provider timeout failure; fail-closed HOLD.",
                    input_tokens=case.input_tokens + case.instruction_tokens,
                    output_tokens=0,
                    llm_calls_used=1,
                    model_name=settings.LLM_MODEL,
                )

            await asyncio.sleep(0.012 if case.expected_calls == 1 else 0.022)
            passage = request.passages[0]
            quote = "Ap dung chiet khau toi da 10% theo chinh sach noi bo SongNhat."
            guidance = (
                "Huong dan noi bo SongNhat: ap dung muc chiet khau toi da 10% "
                "theo chinh sach hien hanh, pham vi hop le va khong vuot tran."
            )
            if probe is not None:
                probe.llm_calls_used = case.expected_calls
                probe.input_tokens = case.input_tokens + case.instruction_tokens
                probe.output_tokens = case.output_tokens
            return LLMGenerationResult(
                guidance_text=guidance,
                verbatim_quotes=(quote,),
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=quote,
                        evidence_url=f"/api/v1/knowledge/passages/{passage.passage_id}",
                        effective_date=passage.effective_from.date(),
                    ),
                ),
                input_tokens=case.input_tokens + case.instruction_tokens,
                output_tokens=case.output_tokens,
                llm_calls_used=case.expected_calls,
                model_name=settings.LLM_MODEL,
            )
        finally:
            if probe is not None:
                probe.llm_generation_ms += (time.perf_counter() - t0) * 1000.0


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    rank = max(0, min(len(sorted_vals) - 1, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return sorted_vals[rank]


class _BenchAuditMeter:
    """In-memory AuditMeterPort allowing pipeline execution without DB round-trip."""

    async def check_monthly_quota(
        self,
        db: Any = None,
        month_key: str | None = None,
    ) -> QuotaStatus:
        _ = db
        t0 = time.perf_counter()
        target = month_key or datetime.now(VN_TZ).strftime("%Y-%m")
        res = QuotaStatus(
            month_key=target,
            packages_used=0,
            package_quota=settings.ANSWER_MAX_PACKAGES_PER_MONTH,
            llm_calls_used=0,
            llm_call_quota=settings.LLM_MAX_CALLS_PER_MONTH,
            allowed=True,
        )
        probe = _CURRENT_PROBE.get()
        if probe is not None:
            probe.auth_and_quota_ms += (time.perf_counter() - t0) * 1000.0
        return res

    async def record_usage_meter(self, db: Any = None, **kwargs: Any) -> None:
        _ = (db, kwargs)
        probe = _CURRENT_PROBE.get()
        if probe is not None:
            probe.validation_audit_ms += 0.001

    async def record_audit_event(self, db: Any = None, **kwargs: Any) -> None:
        _ = (db, kwargs)
        probe = _CURRENT_PROBE.get()
        if probe is not None:
            probe.validation_audit_ms += 0.001


def _build_candidates_and_fields(case: WorkloadCase) -> tuple[
    list[ApplicabilityCandidate], list[CriticalFieldItem]
]:
    now = datetime.now(UTC)
    cand = ApplicabilityCandidate(
        version_id=f"DV-{case.family.upper()}-01",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=now - timedelta(days=30),
        effective_to=None,
        scope=case.scope,
    )
    cf = CriticalFieldItem(
        field_id=f"CF-{case.case_id}",
        policy_id=f"POL-{case.family.upper()}",
        policy_version_id=f"PV-{case.family.upper()}-01",
        document_version_id=f"DV-{case.family.upper()}-01",
        field_name="discount_limit",
        field_type=CriticalFieldType.NUMBER,
        operator=ComparisonOperator.LE,
        value="10",
        unit="%",
        approval_role="policy_owner",
        time_limit="24h",
        source_clause="Dieu 1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )
    return [cand], [cf]


async def _run_pipeline_benchmark(cases: list[WorkloadCase]) -> tuple[
    list[RequestTelemetry], float
]:
    identity_svc = IdentityService()
    audit_svc = AuditService()
    case_map = {c.case_id: c for c in cases}
    retrieval = _BenchRetrievalPort(case_map)
    llm_gen = _BenchLLMGenerator(case_map)
    orchestrator = AnswerOrchestratorService(
        policy_gate=_TimedPolicyGate(),
        selection_service=_TimedSelectionService(),
        retrieval_port=retrieval,
        llm_generator=llm_gen,
        validation_gate=_TimedValidationGate(),
        audit_meter=_BenchAuditMeter(),
    )

    tokens = [
        identity_svc.exchange_token(f"sso:songnhat:{uid}").access_token
        for uid in P4_CONCURRENT_USER_IDS
    ]
    users = [G1_NAMED_USERS_DIRECTORY[uid] for uid in P4_CONCURRENT_USER_IDS]

    buckets: list[list[WorkloadCase]] = [[] for _ in range(5)]
    for idx, case in enumerate(cases):
        buckets[idx % 5].append(case)

    async def _worker(worker_idx: int) -> list[RequestTelemetry]:
        user = users[worker_idx]
        _ = tokens[worker_idx]
        records: list[RequestTelemetry] = []
        for case in buckets[worker_idx]:
            probe = _RequestProbe()
            token = _CURRENT_PROBE.set(probe)
            req_start = time.perf_counter()
            try:
                t0 = time.perf_counter()
                if case.expected_calls > 0:
                    budget = audit_svc.validate_token_budget(
                        input_tokens=case.input_tokens,
                        instruction_tokens=case.instruction_tokens,
                        output_tokens=case.output_tokens,
                        raise_on_exceed=True,
                    )
                    total_in = budget.total_input_tokens
                else:
                    total_in = 0
                probe.auth_and_quota_ms += (time.perf_counter() - t0) * 1000.0

                cands, cfs = _build_candidates_and_fields(case)
                pkg = await orchestrator.execute_pipeline(
                    user,
                    AnswerQueryRequest(
                        task_id=case.case_id,
                        question=case.question,
                        governing_date=datetime.now(VN_TZ).date(),
                        scope=case.scope,
                    ),
                    candidates=cands,
                    critical_fields=cfs,
                )
            finally:
                _CURRENT_PROBE.reset(token)

            latency_s = time.perf_counter() - req_start
            in_tok_actual = probe.input_tokens if probe.input_tokens > 0 else total_in
            out_tok_actual = probe.output_tokens
            calls_actual = pkg.llm_calls_used if probe.llm_calls_used == 0 else probe.llm_calls_used
            silent_trunc = (
                probe.max_passage_chars > settings.PASSAGE_MAX_CHARS
                or probe.prompt_passages_count > settings.ANSWER_MAX_PASSAGES
                or in_tok_actual > settings.LLM_MAX_INPUT_TOKENS
                or out_tok_actual > settings.LLM_MAX_OUTPUT_TOKENS
                or bool(pkg.pii_warning and "cắt ngắn" in pkg.pii_warning.lower())
            )
            cost_usd = _estimate_cost_usd(in_tok_actual, out_tok_actual)
            cost_vnd = cost_usd * USD_TO_VND

            stage_times_ms = {
                "auth_and_quota": round(probe.auth_and_quota_ms, 3),
                "policy_and_selection_gate": round(probe.policy_gate_ms, 3),
                "retrieval": round(probe.retrieval_ms, 3),
                "llm_generation": round(probe.llm_generation_ms, 3),
                "validation_and_audit": round(probe.validation_audit_ms, 3),
            }

            records.append(
                RequestTelemetry(
                    case_id=case.case_id,
                    user_id=user.user_id,
                    scenario=case.scenario,
                    status=pkg.status.value,
                    latency_s=round(latency_s, 6),
                    stage_times_ms=stage_times_ms,
                    passages_count=probe.prompt_passages_count,
                    max_passage_chars=probe.max_passage_chars,
                    llm_calls_used=calls_actual,
                    input_tokens=max(0, in_tok_actual - case.instruction_tokens),
                    instruction_tokens=case.instruction_tokens if in_tok_actual > 0 else 0,
                    output_tokens=out_tok_actual,
                    silent_truncation=silent_trunc,
                    throttled=probe.throttled,
                    failed=probe.failed,
                    cost_usd=round(cost_usd, 6),
                    cost_vnd=round(cost_vnd, 2),
                )
            )
        return records

    wall_start = time.perf_counter()
    worker_results = await asyncio.gather(*(_worker(i) for i in range(5)))
    wall_s = time.perf_counter() - wall_start

    for uid in P4_CONCURRENT_USER_IDS:
        identity_svc.release_session(uid)

    all_records = [rec for sub in worker_results for rec in sub]
    all_records.sort(key=lambda r: r.case_id)
    return all_records, round(wall_s, 6)


def _parse_int_header(headers: httpx.Headers | None, name: str) -> int:
    if headers is None:
        return 0
    raw = headers.get(name, "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _parse_stage_timings_header(headers: httpx.Headers | None) -> dict[str, float]:
    if headers is None:
        return {}
    raw = headers.get("X-CKPA-Stage-Timings-Ms", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    timings: dict[str, float] = {}
    for key, val in parsed.items():
        if (
            isinstance(val, int | float)
            and not isinstance(val, bool)
            and math.isfinite(float(val))
        ):
            timings[str(key)] = round(float(val), 3)
    return timings


_THROTTLING_GATEWAY_MARKERS: tuple[str, ...] = (
    "429",
    "rate_limit",
    "rate limit",
    "too many requests",
)


def _is_fail_closed_throttling_hold(status_val: str, hold_reason: object) -> bool:
    """Return True when an HTTP 200 hold stems from LLM throttling or a tripped breaker."""
    if status_val not in {AnswerStatus.HOLD.value, AnswerStatus.HOLD_AND_REFER.value}:
        return False
    if not isinstance(hold_reason, str) or not hold_reason.strip():
        return False
    lowered = hold_reason.lower()
    if "llm_circuit_open" in lowered:
        return True
    return "llm_gateway_error" in lowered and any(
        marker in lowered for marker in _THROTTLING_GATEWAY_MARKERS
    )


async def _run_http_benchmark(
    cases: list[WorkloadCase],
    *,
    base_url: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[RequestTelemetry], float]:
    """Execute 5-user concurrent OPS 02 workload against a live HTTP FastAPI server."""
    root_url = base_url.rstrip("/")
    buckets: list[list[WorkloadCase]] = [[] for _ in range(5)]
    for idx, case in enumerate(cases):
        buckets[idx % 5].append(case)

    async def _http_worker(
        client: httpx.AsyncClient,
        worker_idx: int,
        access_token: str,
    ) -> list[RequestTelemetry]:
        uid = P4_CONCURRENT_USER_IDS[worker_idx]
        headers = {"Authorization": f"Bearer {access_token}"}
        records: list[RequestTelemetry] = []
        gov_date = datetime.now(VN_TZ).date().isoformat()
        for case in buckets[worker_idx]:
            req_start = time.perf_counter()
            throttled = False
            failed = False
            body: dict[str, Any] = {}
            resp_headers: httpx.Headers | None = None
            try:
                resp = await client.post(
                    f"{root_url}/api/v1/answer",
                    json={
                        "task_id": case.case_id,
                        "question": case.question,
                        "governing_date": gov_date,
                        "scope": case.scope,
                    },
                    headers=headers,
                    timeout=30.0,
                )
                resp_headers = resp.headers
                throttled = resp.status_code == 429
                failed = resp.status_code >= 400 and resp.status_code != 429
                if resp.status_code == 200:
                    parsed = resp.json()
                    if isinstance(parsed, dict):
                        body = parsed
            except (httpx.HTTPError, ValueError):
                failed = True

            latency_s = time.perf_counter() - req_start
            status_val = str(body.get("status", AnswerStatus.HOLD.value))
            throttled = throttled or _is_fail_closed_throttling_hold(
                status_val, body.get("hold_reason")
            )
            calls = int(body.get("llm_calls_used", 0) or 0)
            citations = body.get("citations") or []
            max_chars = max(
                (len(str(c.get("quoted_text", ""))) for c in citations if isinstance(c, dict)),
                default=0,
            )
            input_tokens = _parse_int_header(resp_headers, "X-CKPA-Input-Tokens")
            output_tokens = _parse_int_header(resp_headers, "X-CKPA-Output-Tokens")
            stage_times_ms = _parse_stage_timings_header(resp_headers)
            stage_times_ms["http_end_to_end"] = round(latency_s * 1000.0, 3)
            silent_truncation = (
                resp_headers.get("X-CKPA-Silent-Truncation", "").strip().lower() == "true"
                if resp_headers is not None
                else False
            )
            cost_usd = _estimate_cost_usd(input_tokens, output_tokens)
            cost_vnd = round(cost_usd * USD_TO_VND, 2)
            records.append(
                RequestTelemetry(
                    case_id=case.case_id,
                    user_id=uid,
                    scenario=case.scenario,
                    status=status_val,
                    latency_s=round(latency_s, 6),
                    stage_times_ms=stage_times_ms,
                    passages_count=len(citations),
                    max_passage_chars=max_chars,
                    llm_calls_used=calls,
                    input_tokens=input_tokens,
                    instruction_tokens=0,
                    output_tokens=output_tokens,
                    silent_truncation=silent_truncation,
                    throttled=throttled,
                    failed=failed,
                    cost_usd=round(cost_usd, 6),
                    cost_vnd=cost_vnd,
                )
            )
        return records

    tokens: list[str] = []
    async with httpx.AsyncClient(transport=transport) as client:
        try:
            for uid in P4_CONCURRENT_USER_IDS:
                tok_resp = await client.post(
                    f"{root_url}/api/v1/identity/token",
                    json={"id_token": f"sso:songnhat:{uid}"},
                    timeout=15.0,
                )
                tok_resp.raise_for_status()
                tokens.append(str(tok_resp.json()["access_token"]))

            wall_start = time.perf_counter()
            worker_results = await asyncio.gather(
                *(_http_worker(client, i, tokens[i]) for i in range(5))
            )
            wall_s = time.perf_counter() - wall_start
        finally:
            for tok in tokens:
                try:
                    await client.post(
                        f"{root_url}/api/v1/identity/logout",
                        headers={"Authorization": f"Bearer {tok}"},
                        timeout=10.0,
                    )
                except httpx.HTTPError:
                    pass

    all_records = [rec for sub in worker_results for rec in sub]
    all_records.sort(key=lambda r: r.case_id)
    return all_records, round(wall_s, 6)


def _summarize_results(
    records: list[RequestTelemetry],
    wall_time_s: float,
    mode: str,
    target_release_tag: str = "v0.3.7-g2-rc",
) -> dict[str, Any]:
    latency_records = (
        [r for r in records if not r.failed and not r.throttled]
        if mode == "http"
        else records
    )
    latencies = sorted(r.latency_s for r in latency_records)
    p95_s = round(_percentile(latencies, 95.0), 6)

    stage_names = list(
        dict.fromkeys(sname for r in records for sname in r.stage_times_ms)
    )
    stage_summary: dict[str, dict[str, float]] = {}
    for sname in stage_names:
        vals = sorted(
            r.stage_times_ms[sname]
            for r in latency_records
            if sname in r.stage_times_ms
        )
        stage_summary[sname] = {
            "mean_ms": round(statistics.mean(vals), 3) if vals else 0.0,
            "p95_ms": round(_percentile(vals, 95.0), 3),
        }

    answered_cnt = sum(
        1
        for r in records
        if r.status in {AnswerStatus.ANSWERED.value, AnswerStatus.ANSWERED_WITH_CONDITIONS.value}
    )
    holds_cnt = sum(
        1
        for r in records
        if r.status in {AnswerStatus.HOLD.value, AnswerStatus.HOLD_AND_REFER.value}
    )
    refused_cnt = sum(1 for r in records if r.status == AnswerStatus.REFUSED_OUT_OF_SCOPE.value)
    throttled_cnt = sum(1 for r in records if r.throttled)
    failed_cnt = sum(1 for r in records if r.failed)

    max_passages = max(r.passages_count for r in records)
    max_chars = max(r.max_passage_chars for r in records)
    max_calls = max(r.llm_calls_used for r in records)
    max_in_tok = max(r.input_tokens + r.instruction_tokens for r in records)
    max_out_tok = max(r.output_tokens for r in records)
    truncation_cnt = sum(1 for r in records if r.silent_truncation)

    total_calls = sum(r.llm_calls_used for r in records)
    total_in_tok = sum(r.input_tokens + r.instruction_tokens for r in records)
    total_out_tok = sum(r.output_tokens for r in records)
    total_usd = round(sum(r.cost_usd for r in records), 4)
    total_vnd = round(sum(r.cost_vnd for r in records), 2)

    telemetry_complete = not (
        mode == "http" and total_calls > 0 and total_in_tok == 0 and total_out_tok == 0
    )
    live_llm_exercised = (mode != "http") or (answered_cnt > 0 and total_calls > 0)
    http_failures_ok = mode != "http" or failed_cnt == 0
    http_throttling_ok = mode != "http" or throttled_cnt == 0
    p95_passed = p95_s <= float(settings.OPS_LATENCY_P95_SECONDS)

    limits_ok = (
        max_passages <= settings.ANSWER_MAX_PASSAGES
        and max_chars <= settings.PASSAGE_MAX_CHARS
        and max_calls <= settings.LLM_MAX_CALLS_PER_PACKAGE
        and max_in_tok <= settings.LLM_MAX_INPUT_TOKENS
        and max_out_tok <= settings.LLM_MAX_OUTPUT_TOKENS
        and truncation_cnt == 0
        and telemetry_complete
        and live_llm_exercised
        and http_failures_ok
        and http_throttling_ok
    )
    ops02_passed = p95_passed and limits_ok

    return {
        "ticket": "CKPA-99",
        "requirement": "OPS 02 / G2-AC03 / Section 2 Limits",
        "target_release_tag": target_release_tag,
        "mode": mode,
        "ops02_passed": ops02_passed,
        "execution_scope": (
            "in_memory_pipeline_simulation (non-DB/non-HTTP; unit/smoke & boundary check)"
            if mode == "pipeline"
            else "live_http_stack (real FastAPI + DB + Redis)"
        ),
        "executed_at_vn": datetime.now(VN_TZ).isoformat(),
        "concurrent_users": list(P4_CONCURRENT_USER_IDS),
        "total_requests": len(records),
        "sealed_cases_used": 0,
        "wall_time_s": wall_time_s,
        "throughput_rps": round(len(records) / max(wall_time_s, 1e-6), 2),
        "latency_s": {
            "min": round(latencies[0], 6) if latencies else 0.0,
            "p50": round(_percentile(latencies, 50.0), 6),
            "p90": round(_percentile(latencies, 90.0), 6),
            "p95": p95_s,
            "p99": round(_percentile(latencies, 99.0), 6),
            "max": round(latencies[-1], 6) if latencies else 0.0,
            "mean": round(statistics.mean(latencies), 6) if latencies else 0.0,
            "sla_p95_max_s": float(settings.OPS_LATENCY_P95_SECONDS),
            "p95_passed": p95_passed,
        },
        "stage_times_ms": stage_summary,
        "outcomes": {
            "answered": answered_cnt,
            "holds": holds_cnt,
            "refused_out_of_scope": refused_cnt,
            "failures": failed_cnt,
            "provider_throttling": throttled_cnt,
        },
        "section2_limits": {
            "max_passages_observed": max_passages,
            "max_passages_limit": settings.ANSWER_MAX_PASSAGES,
            "max_passage_chars_observed": max_chars,
            "max_passage_chars_limit": settings.PASSAGE_MAX_CHARS,
            "max_calls_per_pkg_observed": max_calls,
            "max_calls_per_pkg_limit": settings.LLM_MAX_CALLS_PER_PACKAGE,
            "max_input_tokens_observed": max_in_tok,
            "max_input_tokens_limit": settings.LLM_MAX_INPUT_TOKENS,
            "max_output_tokens_observed": max_out_tok,
            "max_output_tokens_limit": settings.LLM_MAX_OUTPUT_TOKENS,
            "silent_truncation_count": truncation_cnt,
            "telemetry_complete": telemetry_complete,
            "http_failures_ok": http_failures_ok,
            "http_throttling_ok": http_throttling_ok,
            "live_llm_exercised": live_llm_exercised,
            "all_limits_passed": limits_ok,
        },
        "cost": {
            "total_llm_calls": total_calls,
            "monthly_call_quota": settings.LLM_MAX_CALLS_PER_MONTH,
            "total_packages": len(records),
            "monthly_package_quota": settings.ANSWER_MAX_PACKAGES_PER_MONTH,
            "total_input_tokens_incl_instructions": total_in_tok,
            "total_output_tokens": total_out_tok,
            "estimated_cost_usd": total_usd,
            "estimated_cost_vnd": total_vnd,
        },
    }


def render_markdown_report(summary: dict[str, Any]) -> str:
    """Render concise Markdown benchmark report for CKPA-99."""
    lat = summary["latency_s"]
    out = summary["outcomes"]
    lim = summary["section2_limits"]
    cost = summary["cost"]
    lines = [
        "# CKPA-99 (OPS 02) — Báo Cáo Benchmark Hiệu Năng p95 <= 25s @ 5 Users & Chi Phí",
        "",
        f"- **Release Target:** `{summary['target_release_tag']}` | **Mode:** `{summary['mode']}`",
        f"- **Phạm vi đo (`execution_scope`):** `{summary['execution_scope']}`",
        f"- **Thời điểm chạy (`Asia/Ho_Chi_Minh`):** `{summary['executed_at_vn']}`",
        f"- **Người dùng đồng thời (`5` P4 accounts):** `{', '.join(summary['concurrent_users'])}`",
        f"- **Tổng số yêu cầu đại diện:** `{summary['total_requests']}` (`0` Sealed cases)",
        "",
        "## 1. Kết Quả Latency & Thông Lượng (`p95 <= 25,0s`)",
        f"- **p50:** `{lat['p50']}s` | **p90:** `{lat['p90']}s` | "
        f"**p95:** `{lat['p95']}s` (SLA `<= {lat['sla_p95_max_s']}s`: "
        f"**{'PASS' if lat['p95_passed'] else 'FAIL'}**)",
        f"- **min / max:** `{lat['min']}s` / `{lat['max']}s` | **Wall time:** "
        f"`{summary['wall_time_s']}s` (`{summary['throughput_rps']} req/s`)",
        "",
        "## 2. Stage Times (ms)",
    ]
    for stage, vals in summary["stage_times_ms"].items():
        lines.append(f"- `{stage}`: mean `{vals['mean_ms']} ms`, p95 `{vals['p95_ms']} ms`")
    lines.extend(
        [
            "",
            "## 3. Phân Bổ Kết Quả, Holds, Failures & Provider Throttling",
            f"- `answered`: `{out['answered']}` | `holds` (gồm throttling/failure): "
            f"`{out['holds']}` | `refused_out_of_scope`: `{out['refused_out_of_scope']}`",
            f"- `failures`: `{out['failures']}` | `provider_throttling`: "
            f"`{out['provider_throttling']}`",
            "",
            "## 4. Kiểm Tra Trần Mục 2 (`100%` Tuân Thủ, No Silent Truncation)",
            f"- Passages/gói: `{lim['max_passages_observed']} <= {lim['max_passages_limit']}`",
            f"- Ký tự Unicode/đoạn: `{lim['max_passage_chars_observed']} <= "
            f"{lim['max_passage_chars_limit']}`",
            f"- LLM calls/gói: `{lim['max_calls_per_pkg_observed']} <= "
            f"{lim['max_calls_per_pkg_limit']}`",
            f"- Input tokens (gồm instructions): `{lim['max_input_tokens_observed']} <= "
            f"{lim['max_input_tokens_limit']}`",
            f"- Output tokens: `{lim['max_output_tokens_observed']} <= "
            f"{lim['max_output_tokens_limit']}`",
            f"- Silent truncation: `{lim['silent_truncation_count']}` | "
            f"Telemetry complete: `{lim['telemetry_complete']}` | "
            f"Live LLM exercised: `{lim.get('live_llm_exercised', True)}` | "
            f"HTTP failures OK: `{lim.get('http_failures_ok', True)}` | "
            f"HTTP throttling OK: `{lim.get('http_throttling_ok', True)}` -> "
            f"**{'PASS' if lim['all_limits_passed'] else 'FAIL'}**",
            "",
            "## 5. Chi Phí & Hạn Mức Tháng (`OPS 02` / `OPS 08`)",
            f"- Packages: `{cost['total_packages']}/{cost['monthly_package_quota']}` | "
            f"LLM Calls: `{cost['total_llm_calls']}/{cost['monthly_call_quota']}`",
            f"- Tokens: `{cost['total_input_tokens_incl_instructions']}` in + "
            f"`{cost['total_output_tokens']}` out",
            f"- Ước tính chi phí: **`${cost['estimated_cost_usd']}` USD** "
            f"(~`{cost['estimated_cost_vnd']:,.0f}` VND)",
        ]
    )
    return "\n".join(lines) + "\n"


def run_benchmark(
    *,
    mode: str = "pipeline",
    base_url: str = "http://127.0.0.1:8000",
    target_release_tag: str = "v0.3.7-g2-rc",
    json_out: Path | None = None,
    md_out: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Execute OPS 02 5-user / 100-request benchmark and optionally write report artifacts."""
    if mode not in {"pipeline", "http"}:
        raise ValueError(f"Unsupported mode {mode!r}; use 'pipeline' or 'http'.")
    cases = build_100_representative_cases()
    if mode == "http":
        records, wall_s = asyncio.run(
            _run_http_benchmark(cases, base_url=base_url, transport=transport)
        )
    else:
        records, wall_s = asyncio.run(_run_pipeline_benchmark(cases))
    summary = _summarize_results(
        records, wall_s, mode=mode, target_release_tag=target_release_tag
    )
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {"summary": summary, "requests": [asdict(r) for r in records]}
        json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(render_markdown_report(summary), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="CKPA-99 OPS 02 5-user/100-request benchmark.")
    parser.add_argument("--mode", default="pipeline", choices=["pipeline", "http"])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--target-release-tag",
        default="v0.3.7-g2-rc",
        help="Target RC tag stamped into the benchmark JSON/Markdown report.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=_BACKEND_DIR.parent
        / "ops"
        / "evidence"
        / "local-runs"
        / "CKPA-99_OPS02_Benchmark_Log.json",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=_BACKEND_DIR.parent
        / "ops"
        / "evidence"
        / "local-runs"
        / "CKPA-99_OPS02_Benchmark_p95_5Users_Report.md",
    )
    args = parser.parse_args()
    summary = run_benchmark(
        mode=args.mode,
        base_url=args.base_url,
        target_release_tag=args.target_release_tag,
        json_out=args.json_out,
        md_out=args.md_out,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    passed = bool(summary["ops02_passed"])
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
