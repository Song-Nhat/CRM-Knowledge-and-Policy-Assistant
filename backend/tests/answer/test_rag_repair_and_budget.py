"""Phase 2 / US3 tests: Call #2 repair, token budget, CircuitBreaker, prompt/cost, follow-up."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import httpx
import pytest

from src.ai_gateway import (
    CircuitBreaker,
    OpenAICompatibleGateway,
    PromptRegistry,
    compute_prompt_version,
    count_tokens_vi,
    prune_passages_to_budget,
)
from src.ai_gateway.embeddings import embed_query_safe
from src.config import settings
from src.modules.answer.models import AnswerPackageRecord
from src.modules.answer.schemas import AnswerCitation, AnswerQueryRequest
from src.modules.answer.service import AnswerOrchestratorService, compute_estimated_cost_vnd
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import ApplicabilityCandidate, CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.callbacks import CallbackManager, MetricsCollectorCallback
from src.shared.contracts import (
    HybridQuerySpec,
    LLMGenerationRequest,
    LLMGenerationResult,
    QuotaStatus,
)
from src.shared.enums import (
    AnswerStatus,
    AuthorityTier,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.exceptions import AccessDenied


def _user(uid: str = "u-us3") -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=uid,
        email=f"{uid}@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def _passage(
    pid: str = "PAS-002",
    content: str = "Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc kể từ ngày phát hành.",
    status: PolicyLifecycleStatus = PolicyLifecycleStatus.EFFECTIVE,
) -> PassageSummary:
    return PassageSummary(
        passage_id=pid,
        document_id="DOC-001",
        document_version_id="VER-001",
        title="Chính sách Báo giá - Hiệu lực báo giá",
        content=content,
        source_ref="DOC-001#1.2",
        page_number=2,
        clause_ref="Điều 1.2",
        language="vi",
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
        audience=["reader"],
        status=status,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _candidate() -> ApplicabilityCandidate:
    return ApplicabilityCandidate(
        version_id="PVER-001",
        policy_id="POL-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        scope="company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
    )


def _critical_field() -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id="CF-004",
        policy_id="POL-001",
        policy_version_id="PVER-001",
        document_version_id="VER-001",
        field_name="quote_validity_days",
        field_type=CriticalFieldType.DURATION,
        operator=ComparisonOperator.LE,
        value="15",
        unit="ngày làm việc",
        approval_role="sales",
        source_clause="Điều 1.2",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


class _StubRetrieval:
    def __init__(
        self,
        passages: list[PassageSummary],
        auth_passages: list[PassageSummary] | None = None,
    ):
        self._passages = passages
        self._auth = auth_passages if auth_passages is not None else passages

    def compute_rrf_score(self, vector_rank, fts_rank, trgm_rank=None, *, k=60) -> float:
        return 1.0 / (k + (fts_rank or 1))

    async def search_hybrid(self, user, spec: HybridQuerySpec, *, db=None, query_embedding=None):
        _ = (user, spec, db, query_embedding)
        return list(self._passages)

    async def fetch_authoritative_passages(self, user, passage_ids, db=None):
        _ = (user, db)
        return {p.passage_id: p for p in self._auth if p.passage_id in set(passage_ids)}


class _StubAudit:
    def __init__(self) -> None:
        self.usages: list[dict[str, object]] = []
        self.audits: list[dict[str, object]] = []

    async def check_monthly_quota(self, db=None, month_key=None) -> QuotaStatus:
        _ = (db, month_key)
        return QuotaStatus(
            month_key="2026-12",
            packages_used=5,
            package_quota=1000,
            llm_calls_used=5,
            llm_call_quota=2000,
            allowed=True,
        )

    async def record_usage_meter(self, db=None, **kwargs) -> None:
        _ = db
        self.usages.append(dict(kwargs))

    async def record_audit_event(self, db=None, **kwargs) -> None:
        _ = db
        self.audits.append(dict(kwargs))


@pytest.mark.asyncio
async def test_bounded_repair_call_2_fixes_recoverable_citation_glitch() -> None:
    """Call #1 misquoted passage -> Repair Call #2 fixes verbatim quote & passes Layer 5."""
    passage = _passage()
    seen_envelopes: list[str] = []

    class _RepairableLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            self.calls += 1
            seen_envelopes.append(request.user_prompt_envelope)
            if self.calls == 1:
                # Recoverable glitch: slightly altered verbatim quote fails Layer 5 check
                return LLMGenerationResult(
                    guidance_text="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                    verbatim_quotes=["Báo giá chuẩn có hiệu lực 15 ngày."],
                    citations=(
                        AnswerCitation(
                            document_id=passage.document_id,
                            document_version_id=passage.document_version_id,
                            passage_id=passage.passage_id,
                            title=passage.title,
                            page_number=passage.page_number,
                            clause_ref=passage.clause_ref,
                            quoted_text="Báo giá chuẩn có hiệu lực 15 ngày.",
                            evidence_url="/api/v1/knowledge/passages/PAS-002",
                        ),
                    ),
                    input_tokens=400,
                    output_tokens=100,
                    llm_calls_used=1,
                )
            # Call #2 repairs quote verbatim
            return LLMGenerationResult(
                guidance_text=(
                    "Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc "
                    "kể từ ngày phát hành."
                ),
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=450,
                output_tokens=110,
                llm_calls_used=1,
            )

    llm = _RepairableLLM()
    audit = _StubAudit()
    callbacks = CallbackManager()
    collector = MetricsCollectorCallback()
    callbacks.register(collector)

    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=audit,
        callback_manager=callbacks,
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 2
    assert "<repair_feedback>" in seen_envelopes[1]
    assert pkg.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
    assert pkg.llm_calls_used == 2
    assert timings.repair_attempted is True
    assert timings.repair_succeeded is True
    assert timings.input_tokens == 850
    assert timings.output_tokens == 210
    assert timings.estimated_cost_vnd == compute_estimated_cost_vnd(850, 210)
    assert timings.estimated_cost_vnd > 0.0
    assert timings.prompt_version.startswith("v1-")
    assert timings.guidance_length_status in {"below_min", "in_range", "above_max"}
    assert audit.usages[-1]["estimated_cost_vnd"] == timings.estimated_cost_vnd
    assert audit.audits[-1]["metadata"]["prompt_version"] == timings.prompt_version
    assert len(collector.events) == 1
    assert collector.events[0].metadata["repair_succeeded"] is True


@pytest.mark.asyncio
async def test_non_recoverable_withdrawn_passage_never_triggers_repair() -> None:
    """When passage is withdrawn mid-flight, Layer 5 fails closed with 0 repair calls."""
    live_passage = _passage()
    withdrawn_passage = _passage(status=PolicyLifecycleStatus.WITHDRAWN)

    class _CountingLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            _ = request
            self.calls += 1
            return LLMGenerationResult(
                guidance_text="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                verbatim_quotes=[live_passage.content],
                citations=(
                    AnswerCitation(
                        document_id=live_passage.document_id,
                        document_version_id=live_passage.document_version_id,
                        passage_id=live_passage.passage_id,
                        title=live_passage.title,
                        page_number=live_passage.page_number,
                        clause_ref=live_passage.clause_ref,
                        quoted_text=live_passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=300,
                output_tokens=80,
                llm_calls_used=1,
            )

    llm = _CountingLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([live_passage], auth_passages=[withdrawn_passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 1
    assert pkg.status in {AnswerStatus.STALE, AnswerStatus.HOLD}
    assert pkg.citations == []
    assert timings.repair_attempted is False


@pytest.mark.asyncio
async def test_transparent_token_budget_pruning_surfaces_dropped_passages() -> None:
    """Oversized passages prune lowest-ranked items transparently (zero silent truncation)."""
    p1 = _passage("PAS-TOP", content="Báo giá chuẩn hiệu lực 15 ngày làm việc. " * 15)
    p2 = _passage("PAS-MID", content="Quy định bổ sung chi tiết về hồ sơ khách hàng. " * 60)
    p3 = _passage("PAS-LOW", content="Phụ lục diễn giải chi tiết toàn bộ quy trình. " * 90)

    orch = AnswerOrchestratorService()
    res = prune_passages_to_budget(
        system_prompt="Trả lời JSON.",
        passages=[p1, p2, p3],
        envelope_builder=lambda kept: orch.build_untrusted_prompt_envelope("Hỏi báo giá", kept, []),
        max_input_tokens=1500,
    )
    assert res.exceeds_budget is False
    assert [p.passage_id for p in res.kept_passages] == ["PAS-TOP"]
    assert res.dropped_passage_ids == ("PAS-MID", "PAS-LOW")
    assert count_tokens_vi(res.envelope) + res.instruction_tokens <= 1500


@pytest.mark.asyncio
async def test_gateway_circuit_breaker_opens_after_threshold_and_fails_closed() -> None:
    """Repeated transient 503s trip CircuitBreaker -> immediate fail-closed LLM_CIRCUIT_OPEN."""
    call_count = 0

    def _failing_503(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        _ = request
        call_count += 1
        return httpx.Response(503, text="service unavailable")

    breaker = CircuitBreaker(failure_threshold=2, recovery_seconds=60.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_failing_503)) as client:
        gw = OpenAICompatibleGateway(
            api_key="test-key",
            client=client,
            circuit_breaker=breaker,
        )
        req = LLMGenerationRequest(
            task_id="T1",
            question="Hỏi?",
            system_prompt="Trả về JSON với guidance_text và verbatim_quotes.",
            user_prompt_envelope="<prompt_envelope>test</prompt_envelope>",
            governing_date=date(2026, 11, 15),
            passages=(_passage(),),
        )
        r1 = await gw.generate(req)
        r2 = await gw.generate(req)
        r3 = await gw.generate(req)

    assert call_count == 2
    assert r1.hold_reason and "LLM_GATEWAY_ERROR" in r1.hold_reason
    assert r2.hold_reason and "LLM_GATEWAY_ERROR" in r2.hold_reason
    assert r3.llm_calls_used == 0
    assert r3.hold_reason and "LLM_CIRCUIT_OPEN" in r3.hold_reason


@pytest.mark.asyncio
async def test_embedding_circuit_breaker_skips_network_when_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Open embedding circuit breaker degrades immediately to None without HTTP calls."""
    monkeypatch.setattr(settings, "EMBEDDING_RUNTIME_ENABLED", True)
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-embed-key")
    calls = 0

    def _fail(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="down")

    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=60.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail)) as client:
        assert await embed_query_safe("báo giá", client=client, circuit_breaker=breaker) is None
        assert await embed_query_safe("báo giá", client=client, circuit_breaker=breaker) is None
    assert calls == 1


def test_prompt_registry_validates_contract_and_versions_deterministically(tmp_path) -> None:
    """PromptRegistry computes deterministic SHA-256 versions and rejects broken prompts."""
    good = tmp_path / "good.txt"
    good.write_text("Return JSON with guidance_text and verbatim_quotes.", encoding="utf-8")
    registry = PromptRegistry()
    snap = registry.get_snapshot(good)
    assert snap.version == compute_prompt_version(snap.content)

    bad = tmp_path / "bad.txt"
    bad.write_text("Just answer freely without structured output.", encoding="utf-8")
    with pytest.raises(ValueError, match="SEC 08 prompt validation failed"):
        registry.get_snapshot(bad)


@pytest.mark.asyncio
async def test_safe_followup_carries_owned_scope_and_question_never_stale_guidance() -> None:
    """Follow-up inherits owned scope/date + <previous_question>, blocks cross-user (403)."""
    passage = _passage()
    captured_envelopes: list[str] = []

    class _CaptureLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            captured_envelopes.append(request.user_prompt_envelope)
            return LLMGenerationResult(
                guidance_text="Theo Điều 1.2, hiệu lực báo giá tối đa 15 ngày làm việc.",
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=200,
                output_tokens=60,
                llm_calls_used=1,
            )

    prior_rec = AnswerPackageRecord(
        id="ANS-PREV",
        task_id="TASK-FOLLOW",
        user_id="u-owner",
        original_question="Hiệu lực báo giá chuẩn cho đại lý là bao lâu?",
        governing_date=date(2026, 11, 15),
        scope="company:SN;branch:hcm;role:sales;customer_category:b2b;product:industrial;transaction_scope:standard_quotation",
        status=AnswerStatus.STALE.value,
        guidance_text="STALE_GUIDANCE_MUST_NEVER_BE_REUSED",
        is_stale=True,
    )

    class _FakeScalarResult:
        def __init__(self, obj):
            self._obj = obj

        def scalar_one_or_none(self):
            return self._obj

    class _FakeDB:
        async def execute(self, stmt):
            _ = stmt
            return _FakeScalarResult(prior_rec)

        async def get(self, model, pk):
            _ = (model, pk)
            return None

        def add(self, obj):
            _ = obj

        def add_all(self, objs):
            _ = objs

        async def flush(self):
            return None

    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=_CaptureLLM(),
        audit_meter=_StubAudit(),
    )

    # Cross-user access must still raise AccessDenied
    with pytest.raises(AccessDenied):
        await orch.execute_pipeline_with_timings(
            _user("u-intruder"),
            AnswerQueryRequest(question="Còn chứng từ gì?", task_id="TASK-FOLLOW"),
            db=_FakeDB(),  # type: ignore[arg-type]
            is_follow_up=True,
        )

    pkg, _ = await orch.execute_pipeline_with_timings(
        _user("u-owner"),
        AnswerQueryRequest(question="Còn điều kiện gì khác?", task_id="TASK-FOLLOW"),
        db=_FakeDB(),  # type: ignore[arg-type]
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
        is_follow_up=True,
    )
    assert pkg.governing_date == date(2026, 11, 15)
    assert "branch:hcm" in pkg.scope
    assert len(captured_envelopes) == 1
    assert "<previous_question>" in captured_envelopes[0]
    assert "Hiệu lực báo giá chuẩn" in captured_envelopes[0]
    assert "STALE_GUIDANCE_MUST_NEVER_BE_REUSED" not in captured_envelopes[0]
    _ = json.dumps({"ok": True})


@pytest.mark.asyncio
async def test_orchestrator_with_gateway_prunes_oversized_passages_end_to_end() -> None:
    """Orchestrator + OpenAICompatibleGateway prunes oversized passages and surfaces dropped IDs."""
    top_passage = _passage(
        "PAS-TOP",
        content="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc kể từ ngày phát hành.",
    )
    large_mid = _passage(
        "PAS-MID",
        content="Điều khoản phụ lục chi tiết về hồ sơ đại lý B2B tại khu vực miền Nam. " * 70,
    )
    large_low = _passage(
        "PAS-LOW",
        content="Phụ lục mở rộng về quy trình đối chiếu công nợ và phê duyệt ngoại lệ. " * 70,
    )
    sent_payloads: list[dict[str, object]] = []

    def _mock_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_payloads.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "guidance_text": (
                                        "Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa "
                                        "15 ngày làm việc kể từ ngày phát hành."
                                    ),
                                    "verbatim_quotes": [top_passage.content],
                                    "cited_passage_ids": ["PAS-TOP"],
                                    "missing_facts": [],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 90},
            },
        )

    audit = _StubAudit()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_llm)) as client:
        gw = OpenAICompatibleGateway(
            api_key="test-key",
            client=client,
            max_input_tokens=2200,
        )
        orch = AnswerOrchestratorService(
            retrieval_port=_StubRetrieval([top_passage, large_mid, large_low]),
            llm_generator=gw,
            audit_meter=audit,
        )
        pkg, timings = await orch.execute_pipeline_with_timings(
            _user(),
            AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
            candidates=[_candidate()],
            critical_fields=[_critical_field()],
        )

    assert len(sent_payloads) == 1
    assert pkg.status == AnswerStatus.ANSWERED_WITH_CONDITIONS
    assert set(timings.dropped_passage_ids) == {"PAS-MID", "PAS-LOW"}
    assert pkg.uncertainty_note and "PAS-LOW" in pkg.uncertainty_note
    assert set(audit.audits[-1]["metadata"]["dropped_passage_ids"]) == {"PAS-MID", "PAS-LOW"}


@pytest.mark.asyncio
async def test_repair_call_2_clamps_max_output_tokens_to_remaining_budget() -> None:
    """UX-FIX-02: Call 2 max_output_tokens is clamped to (LLM_MAX_OUTPUT_TOKENS - call1_out)."""
    passage = _passage()
    seen_max_output_tokens: list[int] = []

    class _ClampedRepairLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            self.calls += 1
            seen_max_output_tokens.append(request.max_output_tokens)
            if self.calls == 1:
                return LLMGenerationResult(
                    guidance_text="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                    verbatim_quotes=["Báo giá chuẩn có hiệu lực 15 ngày."],
                    citations=(
                        AnswerCitation(
                            document_id=passage.document_id,
                            document_version_id=passage.document_version_id,
                            passage_id=passage.passage_id,
                            title=passage.title,
                            page_number=passage.page_number,
                            clause_ref=passage.clause_ref,
                            quoted_text="Báo giá chuẩn có hiệu lực 15 ngày.",
                            evidence_url="/api/v1/knowledge/passages/PAS-002",
                        ),
                    ),
                    input_tokens=400,
                    output_tokens=700,
                    llm_calls_used=1,
                )
            return LLMGenerationResult(
                guidance_text=(
                    "Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc "
                    "kể từ ngày phát hành."
                ),
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=420,
                output_tokens=150,
                llm_calls_used=1,
            )

    llm = _ClampedRepairLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 2
    assert seen_max_output_tokens == [
        settings.LLM_MAX_OUTPUT_TOKENS,
        settings.LLM_MAX_OUTPUT_TOKENS - 700,
    ]
    assert pkg.status in {AnswerStatus.ANSWERED, AnswerStatus.ANSWERED_WITH_CONDITIONS}
    assert timings.repair_attempted is True
    assert timings.repair_succeeded is True
    assert timings.output_tokens == 850
    assert timings.output_tokens <= settings.LLM_MAX_OUTPUT_TOKENS


@pytest.mark.parametrize("call1_output_tokens", [900, 950, 885])
@pytest.mark.asyncio
async def test_repair_fails_closed_hold_when_output_budget_exhausted_or_too_small(
    call1_output_tokens: int,
) -> None:
    """UX-FIX-02: Skip Call 2 and fail closed HOLD when remaining budget <= 0 or too small."""
    passage = _passage()

    class _ExhaustedBudgetLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            _ = request
            self.calls += 1
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: output_budget_exceeded finish_reason=length.",
                input_tokens=500,
                output_tokens=call1_output_tokens,
                llm_calls_used=1,
            )

    llm = _ExhaustedBudgetLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 1
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.citations == []
    assert pkg.verbatim_quotes == []
    assert pkg.critical_fields == []
    assert pkg.hold_reason and "remaining output token budget" in pkg.hold_reason.lower()
    assert timings.repair_attempted is False
    assert timings.repair_succeeded is False
    assert timings.output_tokens == call1_output_tokens


@pytest.mark.asyncio
async def test_combined_output_tokens_exceeding_900_after_repair_fails_closed_hold() -> None:
    """UX-FIX-02: Fail closed to HOLD if Call 1 + Call 2 actual output tokens exceed 900."""
    passage = _passage()

    class _OverCapRepairLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            _ = request
            self.calls += 1
            if self.calls == 1:
                return LLMGenerationResult(
                    guidance_text="Báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc.",
                    verbatim_quotes=["Báo giá chuẩn có hiệu lực 15 ngày."],
                    citations=(
                        AnswerCitation(
                            document_id=passage.document_id,
                            document_version_id=passage.document_version_id,
                            passage_id=passage.passage_id,
                            title=passage.title,
                            page_number=passage.page_number,
                            clause_ref=passage.clause_ref,
                            quoted_text="Báo giá chuẩn có hiệu lực 15 ngày.",
                            evidence_url="/api/v1/knowledge/passages/PAS-002",
                        ),
                    ),
                    input_tokens=400,
                    output_tokens=700,
                    llm_calls_used=1,
                )
            return LLMGenerationResult(
                guidance_text=(
                    "Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc "
                    "kể từ ngày phát hành."
                ),
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=450,
                output_tokens=250,
                llm_calls_used=1,
            )

    llm = _OverCapRepairLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 2
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.citations == []
    assert pkg.verbatim_quotes == []
    assert pkg.critical_fields == []
    assert pkg.hold_reason and "combined output token budget exceeded" in pkg.hold_reason.lower()
    assert timings.repair_attempted is True
    assert timings.repair_succeeded is False
    assert timings.output_tokens == 950


@pytest.mark.parametrize("call1_input_tokens", [3500, 5900, 6000])
@pytest.mark.asyncio
async def test_repair_skips_call2_when_remaining_input_token_budget_insufficient(
    call1_input_tokens: int,
) -> None:
    """CKPA-184: Skip Repair Call 2 and fail closed HOLD if Call 1 + Call 2 would exceed 6000."""
    passage = _passage()

    class _LargeInputLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            _ = request
            self.calls += 1
            return LLMGenerationResult(
                guidance_text="Báo giá chuẩn có hiệu lực 15 ngày.",
                verbatim_quotes=["Trích dẫn sai để kích hoạt repair."],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text="Trích dẫn sai để kích hoạt repair.",
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=call1_input_tokens,
                output_tokens=150,
                llm_calls_used=1,
            )

    llm = _LargeInputLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 1
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.citations == []
    assert pkg.hold_reason and "remaining input token budget" in pkg.hold_reason.lower()
    assert timings.repair_attempted is False
    assert timings.repair_succeeded is False
    assert timings.input_tokens == call1_input_tokens
    assert timings.input_tokens <= settings.LLM_MAX_INPUT_TOKENS


@pytest.mark.asyncio
async def test_combined_input_tokens_exceeding_6000_after_repair_fails_closed_hold() -> None:
    """CKPA-184: Clamps repair max_input_tokens and fails closed HOLD if actual total > 6000."""
    passage = _passage()
    seen_max_input_tokens: list[int] = []

    class _OverInputCapRepairLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            seen_max_input_tokens.append(request.max_input_tokens)
            self.calls += 1
            if self.calls == 1:
                return LLMGenerationResult(
                    guidance_text="Báo giá chuẩn có hiệu lực 15 ngày.",
                    verbatim_quotes=["Trích dẫn sai để kích hoạt repair."],
                    citations=(
                        AnswerCitation(
                            document_id=passage.document_id,
                            document_version_id=passage.document_version_id,
                            passage_id=passage.passage_id,
                            title=passage.title,
                            page_number=passage.page_number,
                            clause_ref=passage.clause_ref,
                            quoted_text="Trích dẫn sai để kích hoạt repair.",
                            evidence_url="/api/v1/knowledge/passages/PAS-002",
                        ),
                    ),
                    input_tokens=1000,
                    output_tokens=120,
                    llm_calls_used=1,
                )
            return LLMGenerationResult(
                guidance_text=(
                    "Theo Điều 1.2, báo giá chuẩn có hiệu lực tối đa 15 ngày làm việc "
                    "kể từ ngày phát hành."
                ),
                verbatim_quotes=[passage.content],
                citations=(
                    AnswerCitation(
                        document_id=passage.document_id,
                        document_version_id=passage.document_version_id,
                        passage_id=passage.passage_id,
                        title=passage.title,
                        page_number=passage.page_number,
                        clause_ref=passage.clause_ref,
                        quoted_text=passage.content,
                        evidence_url="/api/v1/knowledge/passages/PAS-002",
                    ),
                ),
                input_tokens=5100,
                output_tokens=120,
                llm_calls_used=1,
            )

    llm = _OverInputCapRepairLLM()
    orch = AnswerOrchestratorService(
        retrieval_port=_StubRetrieval([passage]),
        llm_generator=llm,
        audit_meter=_StubAudit(),
    )
    pkg, timings = await orch.execute_pipeline_with_timings(
        _user(),
        AnswerQueryRequest(question="Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?"),
        candidates=[_candidate()],
        critical_fields=[_critical_field()],
    )

    assert llm.calls == 2
    assert seen_max_input_tokens == [
        settings.LLM_MAX_INPUT_TOKENS,
        settings.LLM_MAX_INPUT_TOKENS - 1000,
    ]
    assert pkg.status == AnswerStatus.HOLD
    assert pkg.citations == []
    assert pkg.hold_reason and "combined input token budget exceeded" in pkg.hold_reason.lower()
    assert timings.repair_attempted is True
    assert timings.repair_succeeded is False
    assert timings.input_tokens == 6100



