"""Spec 031 (T015 / FR-006, FR-008, FR-009, FR-014, SC-004): Validation, stale, ONNX & budget."""

from __future__ import annotations

import threading
import unicodedata
import warnings
from datetime import date
from typing import Any, cast

import numpy as np
import pytest
from sqlalchemy import Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.ai_gateway import gateway as gateway_module
from src.ai_gateway.gateway import OpenAICompatibleGateway, _TokenBudgetExceededError
from src.ai_gateway.local_onnx import (
    GpuRerankerFifoGuard,
    LocalOnnxEmbedder,
    LocalOnnxReranker,
    SlidingWindowConfig,
)
from src.config import settings
from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.answer.stale import AnswerStaleService
from src.modules.answer.validation.schemas import FinalValidationRequest
from src.modules.answer.validation.service import ValidationService
from src.modules.policy.schemas import CriticalFieldItem
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import LLMGenerationRequest
from src.shared.enums import (
    AnswerStatus,
    ComparisonOperator,
    CriticalFieldType,
    PolicyLifecycleStatus,
    UserRole,
)
from src.shared.token_budget_guard import evaluate_token_budget as real_evaluate_token_budget


class _AsyncSessionAdapter:
    """Minimal async DB adapter backed by an in-memory SQLite Session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, statement: Any) -> Any:
        return self._session.execute(statement)

    def add(self, entity: Any) -> None:
        self._session.add(entity)

    async def commit(self) -> None:
        self._session.commit()


def _make_cf(
    *,
    field_id: str = "CF-SCALE-1",
    operator: ComparisonOperator = ComparisonOperator.LT,
    value: str = "500",
    unit: str | None = "triệu VND",
    field_type: CriticalFieldType = CriticalFieldType.CURRENCY,
) -> CriticalFieldItem:
    return CriticalFieldItem(
        field_id=field_id,
        policy_id="POL-002",
        policy_version_id="PV-002",
        document_version_id="DOC-002:VER-001",
        field_name="Hạn mức hợp đồng",
        field_type=field_type,
        operator=operator,
        value=value,
        unit=unit,
        approval_role="CRM Manager",
        source_clause="Điều 2.1",
        status=PolicyLifecycleStatus.EFFECTIVE,
    )


# ---------------------------------------------------------------------------
# FR-006 / SC-004: AnswerStaleService atomic is_stale=True + status="stale"
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_answer_stale_service_sets_both_is_stale_and_stale_status() -> None:
    """Matched AnswerPackageRecords transition atomically to is_stale=True & status='stale'."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, AnswerPackageRecord.__table__),
            cast(Table, AnswerCitationRecord.__table__),
        ],
    )

    with Session(engine) as session:
        session.add_all(
            [
                AnswerPackageRecord(
                    id="ANS-DV-MATCH",
                    task_id="T-1",
                    user_id="u1",
                    original_question="Q1",
                    governing_date=date(2026, 11, 15),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="G1",
                    is_stale=False,
                    llm_calls_used=1,
                    package_payload={},
                ),
                AnswerPackageRecord(
                    id="ANS-PV-MATCH",
                    task_id="T-2",
                    user_id="u2",
                    original_question="Q2",
                    governing_date=date(2026, 11, 15),
                    scope="company:SN",
                    status=AnswerStatus.HOLD.value,
                    guidance_text="G2",
                    is_stale=False,
                    llm_calls_used=1,
                    package_payload={},
                ),
                AnswerPackageRecord(
                    id="ANS-UNRELATED",
                    task_id="T-3",
                    user_id="u3",
                    original_question="Q3",
                    governing_date=date(2026, 11, 15),
                    scope="company:SN",
                    status=AnswerStatus.ANSWERED.value,
                    guidance_text="G3",
                    is_stale=False,
                    llm_calls_used=1,
                    package_payload={},
                ),
            ]
        )
        session.add_all(
            [
                AnswerCitationRecord(
                    answer_package_id="ANS-DV-MATCH",
                    passage_id="PAS-001",
                    document_version_id="DV-WITHDRAWN",
                    policy_version_id="PV-OTHER",
                    page_number=1,
                    clause_ref="Điều 1",
                ),
                AnswerCitationRecord(
                    answer_package_id="ANS-PV-MATCH",
                    passage_id="PAS-002",
                    document_version_id="DV-OTHER",
                    policy_version_id="PV-WITHDRAWN",
                    page_number=1,
                    clause_ref="Điều 2",
                ),
                AnswerCitationRecord(
                    answer_package_id="ANS-UNRELATED",
                    passage_id="PAS-003",
                    document_version_id="DV-KEEP",
                    policy_version_id="PV-KEEP",
                    page_number=1,
                    clause_ref="Điều 3",
                ),
            ]
        )
        session.commit()

        db = _AsyncSessionAdapter(session)
        service = AnswerStaleService()

        # Boundary: empty arguments must be a safe no-op.
        noop_count = await service.mark_answers_stale(db)  # type: ignore[arg-type]
        assert noop_count == 0

        marked = await service.mark_answers_stale(
            db,  # type: ignore[arg-type]
            document_version_id="DV-WITHDRAWN",
            policy_version_id="PV-WITHDRAWN",
        )
        await db.commit()
        session.expire_all()

        assert marked == 2

        by_dv = session.get(AnswerPackageRecord, "ANS-DV-MATCH")
        by_pv = session.get(AnswerPackageRecord, "ANS-PV-MATCH")
        unrelated = session.get(AnswerPackageRecord, "ANS-UNRELATED")
        assert by_dv is not None and by_pv is not None and unrelated is not None

        assert by_dv.is_stale is True
        assert by_dv.status == AnswerStatus.STALE.value == "stale"

        assert by_pv.is_stale is True
        assert by_pv.status == AnswerStatus.STALE.value == "stale"

        assert unrelated.is_stale is False
        assert unrelated.status == AnswerStatus.ANSWERED.value == "answered"


@pytest.mark.asyncio
async def test_verify_stored_answer_state_blocks_stale_status_even_if_is_stale_flag_false() -> None:
    """verify_stored_answer_state must fail closed with stale=True when status == 'stale'."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=[cast(Table, AnswerPackageRecord.__table__)])

    with Session(engine) as session:
        session.add(
            AnswerPackageRecord(
                id="ANS-STATUS-STALE",
                task_id="T-STALE",
                user_id="reader-1",
                original_question="Q?",
                governing_date=date(2026, 11, 15),
                scope="company:SN",
                status=AnswerStatus.STALE.value,
                guidance_text="G",
                is_stale=False,
                llm_calls_used=1,
                package_payload={},
            )
        )
        session.commit()

        class _GetAdapter(_AsyncSessionAdapter):
            async def get(self, model: Any, ident: Any) -> Any:
                return self._session.get(model, ident)

        user = AuthenticatedUser(
            user_id="reader-1",
            email="reader@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        )
        res = await ValidationService().verify_stored_answer_state(
            _GetAdapter(session),  # type: ignore[arg-type]
            user,
            FinalValidationRequest(answer_id="ANS-STATUS-STALE"),
        )
        assert res.is_valid is False
        assert res.stale is True


# ---------------------------------------------------------------------------
# FR-008: ValidationService.verify_critical_fields_integrity scaled VN units
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cf", "guidance"),
    [
        (
            _make_cf(value="500", unit="triệu VND"),
            "Áp dụng cho hợp đồng có giá trị dưới 500 triệu trong năm tài chính.",
        ),
        (
            _make_cf(value="500", unit="triệu VND"),
            "Áp dụng cho hợp đồng có giá trị dưới 500.000.000 VND theo quy định.",
        ),
        (
            _make_cf(
                field_id="CF-BETWEEN",
                operator=ComparisonOperator.BETWEEN,
                value="1;2",
                unit="tỷ VND",
            ),
            "Đơn hàng từ 1 tỷ đến 2 tỷ VND thuộc thẩm quyền Giám đốc Kinh doanh.",
        ),
        (
            _make_cf(
                field_id="CF-ALREADY-SCALED",
                value="500000000",
                unit="VND",
            ),
            "Chỉ áp dụng khi tổng giá trị hợp đồng lũy kế dưới 500 triệu VND.",
        ),
        (
            _make_cf(
                field_id="CF-NO-DOUBLE-SCALE",
                value="500 triệu",
                unit="triệu VND",
            ),
            "Ngưỡng áp dụng là 500.000.000 VND.",
        ),
        (
            _make_cf(
                field_id="CF-THOUSANDS-DOT-TRIEU",
                value="1.500 triệu",
                unit="triệu VND",
            ),
            "Đơn hàng từ 1,5 tỷ VND (1.500.000.000 VND) trở lên trình Giám đốc duyệt.",
        ),
        (
            _make_cf(
                field_id="CF-THOUSANDS-COMMA-TRIEU",
                value="1,500 triệu",
                unit="triệu VND",
            ),
            "Đơn hàng từ 1.500.000.000 VND trở lên trình Giám đốc duyệt.",
        ),
        (
            _make_cf(
                field_id="CF-THOUSANDS-DOT-TY",
                value="1.000 tỷ",
                unit="tỷ VND",
            ),
            "Hạn mức tổng danh mục 1.000.000.000.000 VND.",
        ),
        (
            _make_cf(
                field_id="CF-UNACCENTED-SLASH",
                value="15",
                unit="trieu/lượt",
            ),
            "Hạn mức chi phí giám định tối đa 15.000.000 VND/lượt.",
        ),
        (
            _make_cf(
                field_id="CF-NFD-UNIT",
                value="500",
                unit=unicodedata.normalize("NFD", "triệu VND"),
            ),
            "Tổng giá trị hợp đồng dưới 500 triệu VND.",
        ),
    ],
)
def test_verify_critical_fields_integrity_accepts_scaled_vietnamese_units(
    cf: CriticalFieldItem,
    guidance: str,
) -> None:
    """Scaled VN unit metadata (triệu/tỷ/unaccented/NFD/BETWEEN) verifies with 0 errors."""
    svc = ValidationService()
    errors = svc.verify_critical_fields_integrity(guidance, [cf])
    assert errors == (), f"Unexpected integrity errors for {cf.field_id}: {errors}"


@pytest.mark.parametrize(
    ("cf", "guidance"),
    [
        (
            _make_cf(field_id="CF-ALTERED", value="500", unit="triệu VND"),
            "Áp dụng cho hợp đồng có giá trị dưới 600 triệu theo quy định.",
        ),
        (
            _make_cf(field_id="CF-UNSCALED-MISMATCH", value="500", unit="triệu VND"),
            "Áp dụng cho hợp đồng có giá trị dưới 500 VND theo quy định.",
        ),
        (
            _make_cf(
                field_id="CF-BETWEEN-ALTERED",
                operator=ComparisonOperator.BETWEEN,
                value="1;2",
                unit="tỷ VND",
            ),
            "Đơn hàng từ 1 tỷ đến 3 tỷ VND thuộc thẩm quyền Giám đốc Kinh doanh.",
        ),
    ],
)
def test_verify_critical_fields_integrity_fails_closed_on_altered_scaled_numbers(
    cf: CriticalFieldItem,
    guidance: str,
) -> None:
    """Altered numeric thresholds MUST still fail closed with an explicit error."""
    svc = ValidationService()
    errors = svc.verify_critical_fields_integrity(guidance, [cf])
    assert len(errors) == 1
    assert cf.field_name in errors[0]
    assert cf.value in errors[0]


# ---------------------------------------------------------------------------
# FR-009: LocalOnnxEmbedder & LocalOnnxReranker non-finite NaN/Inf guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pooling_mode", ["mean", "cls"])
def test_local_onnx_embedder_sanitizes_nan_and_inf_outputs_to_finite_float32(
    pooling_mode: str,
) -> None:
    """Non-finite ONNX embedder outputs (NaN, +Inf, -Inf) must sanitize to finite float32."""
    raw_output = np.array(
        [
            [[np.nan, 1.0, np.inf, -np.inf], [2.0, 2.0, 2.0, 2.0]],
            [[3.0, 4.0, 0.0, 0.0], [np.nan, np.inf, 0.0, 0.0]],
        ],
        dtype=np.float32,
    )

    class _CorruptSession:
        def run(self, _output_names: Any, _feed: dict[str, Any]) -> list[Any]:
            return [raw_output]

    embedder = object.__new__(LocalOnnxEmbedder)
    embedder._np = np
    embedder._window_cfg = SlidingWindowConfig(max_length=16)
    embedder._pad_id = 0
    embedder._input_names = {"input_ids", "attention_mask"}
    embedder._session = _CorruptSession()
    embedder._pooling_mode = pooling_mode
    embedder._normalize = True

    # Row 0 has 2 active tokens (one containing NaN/Inf); Row 1 has 1 active token + 1 pad token
    # where the pad position contains NaN/Inf. Masked PAD slots must not emit RuntimeWarning or
    # corrupt Row 1's valid token under mean pooling.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        result = embedder._run_id_sequences([([10, 11], [0, 0]), ([12], [0])])

    runtime_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert runtime_warnings == [], f"Unexpected RuntimeWarning: {runtime_warnings}"
    assert result.dtype == np.float32
    assert result.shape == (2, 4)
    assert np.isfinite(result).all(), f"Non-finite values leaked from embedder: {result}"

    # Row 1 active token is finite [3, 4, 0, 0] -> normalized [0.6, 0.8, 0.0, 0.0] in both modes.
    assert np.allclose(result[1], np.array([0.6, 0.8, 0.0, 0.0], dtype=np.float32), atol=1e-5)


class _StubEncoding:
    def __init__(self, ids: list[int]) -> None:
        self.ids = ids
        self.type_ids = [0] * len(ids)


class _StubPairTokenizer:
    def encode_batch(self, pairs: list[tuple[str, str]]) -> list[_StubEncoding]:
        return [_StubEncoding([1, 2, 3, 4]) for _ in pairs]


@pytest.mark.parametrize(
    ("bad_logits", "use_fifo_guard"),
    [
        (np.array([[0.2, np.nan]], dtype=np.float32), False),
        (np.array([[np.inf, -np.inf]], dtype=np.float32), False),
        (np.array([[0.1, np.nan]], dtype=np.float32), True),
        (np.array([[np.nan]], dtype=np.float32), True),
    ],
)
def test_local_onnx_reranker_returns_none_on_non_finite_logits_and_releases_fifo_slot(
    bad_logits: np.ndarray,
    use_fifo_guard: bool,
) -> None:
    """Reranker must fail closed to None on NaN/Inf logits and never leak FIFO slots."""

    class _BadLogitsSession:
        def run(self, _output_names: Any, _feed: dict[str, Any]) -> list[Any]:
            return [bad_logits]

    reranker = object.__new__(LocalOnnxReranker)
    reranker._np = np
    reranker._window_cfg = SlidingWindowConfig(max_length=32, passage_max_chars=500)
    reranker._pad_id = 0
    reranker._input_names = {"input_ids", "attention_mask"}
    reranker._session = _BadLogitsSession()
    reranker._tokenizer = _StubPairTokenizer()
    reranker._lock = threading.Lock()
    reranker._tok_lock = threading.Lock()
    reranker._cls_prefix = [0]
    reranker._mid_seps = [2]
    reranker._sep_suffix = [2]

    fifo_guard: GpuRerankerFifoGuard | None = GpuRerankerFifoGuard() if use_fifo_guard else None
    reranker._fifo_guard = fifo_guard

    scores = reranker.score_pairs("Chính sách chiết khấu", ["Đoạn 1 có chiết khấu 5%."])
    assert scores is None

    if fifo_guard is not None:
        # Verify the FIFO slot was released cleanly in finally: (immediate re-acquire succeeds).
        ticket = fifo_guard.acquire_query_slot(timeout_seconds=0.1)
        fifo_guard.release_query_slot(ticket)


def test_local_onnx_reranker_returns_finite_scores_for_valid_logits() -> None:
    """Positive control: finite ONNX cross-encoder logits still return numeric scores."""

    class _ValidLogitsSession:
        def run(self, _output_names: Any, _feed: dict[str, Any]) -> list[Any]:
            return [np.array([[-1.0, 2.75]], dtype=np.float32)]

    reranker = object.__new__(LocalOnnxReranker)
    reranker._np = np
    reranker._window_cfg = SlidingWindowConfig(max_length=32, passage_max_chars=500)
    reranker._pad_id = 0
    reranker._input_names = {"input_ids", "attention_mask"}
    reranker._session = _ValidLogitsSession()
    reranker._tokenizer = _StubPairTokenizer()
    reranker._lock = threading.Lock()
    reranker._tok_lock = threading.Lock()
    reranker._cls_prefix = [0]
    reranker._mid_seps = [2]
    reranker._sep_suffix = [2]
    reranker._fifo_guard = None

    scores = reranker.score_pairs("Chính sách chiết khấu", ["Đoạn 1 có chiết khấu 5%."])
    assert scores is not None
    assert len(scores) == 1
    assert scores[0] == pytest.approx(2.75, abs=1e-5)


# ---------------------------------------------------------------------------
# FR-014: OpenAICompatibleGateway._build_payload_with_budget per-request overrides
# ---------------------------------------------------------------------------


def test_gateway_build_payload_with_budget_passes_per_request_caps_to_budget_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Per-request max_input_tokens and max_output_tokens reach evaluate_token_budget."""
    recorded_calls: list[dict[str, Any]] = []

    def _spy_evaluate_token_budget(**kwargs: Any) -> Any:
        recorded_calls.append(dict(kwargs))
        return real_evaluate_token_budget(**kwargs)

    monkeypatch.setattr(gateway_module, "evaluate_token_budget", _spy_evaluate_token_budget)
    # Set global settings lower than the gateway/request override to prove global settings do NOT
    # override per-request effective_max_output / effective_max_input inside evaluate_token_budget.
    monkeypatch.setattr(settings, "LLM_MAX_INPUT_TOKENS", 6000)
    monkeypatch.setattr(settings, "LLM_MAX_OUTPUT_TOKENS", 120)

    gw = OpenAICompatibleGateway(
        api_key="test-key",
        max_input_tokens=6000,
        max_output_tokens=500,
    )
    envelope = (
        "<prompt_envelope>\n"
        "<user_question>Hiệu lực báo giá?</user_question>\n"
        "<retrieved_passages>\n"
        '  <passage id="PAS-1">Hiệu lực báo giá tối đa 15 ngày làm việc.</passage>\n'
        '  <passage id="PAS-2">Đoạn thứ hai bổ sung thông tin hợp đồng mẫu.</passage>\n'
        "</retrieved_passages>\n"
        "</prompt_envelope>"
    )
    req = LLMGenerationRequest(
        task_id="TASK-BUDGET-1",
        question="Hiệu lực báo giá?",
        system_prompt="Trả lời JSON ngắn gọn.",
        user_prompt_envelope=envelope,
        governing_date=date(2026, 11, 15),
        passages=(),
        max_input_tokens=400,
        max_output_tokens=250,
        timeout_seconds=10,
    )

    payload, timeout, dropped, est_tokens = gw._build_payload_with_budget(req)

    assert recorded_calls, "evaluate_token_budget must be invoked"
    assert recorded_calls[-1]["max_input_tokens"] == 400
    assert recorded_calls[-1]["max_output_tokens"] == 250
    assert payload["max_tokens"] == 250
    assert payload["stream"] is False
    assert timeout == 10.0
    assert dropped == ()
    assert est_tokens <= 400

    # Adversarial boundary: a very small per-request max_input_tokens must trigger fail-closed
    # _TokenBudgetExceededError even though settings.LLM_MAX_INPUT_TOKENS is 6000.
    tight_req = LLMGenerationRequest(
        task_id="TASK-BUDGET-2",
        question="Hiệu lực báo giá?",
        system_prompt="Trả lời JSON ngắn gọn.",
        user_prompt_envelope=envelope,
        governing_date=date(2026, 11, 15),
        passages=(),
        max_input_tokens=10,
        max_output_tokens=50,
        timeout_seconds=10,
    )
    with pytest.raises(_TokenBudgetExceededError):
        gw._build_payload_with_budget(tight_req)

    # Dropping trailing passage respects per-request effective cap when two passages exceed it
    # while a single passage fits.
    one_passage_env = (
        "<prompt_envelope>\n"
        "<user_question>Hỏi?</user_question>\n"
        "<retrieved_passages>\n"
        '  <passage id="PAS-A">Ngắn.</passage>\n'
        "</retrieved_passages>\n"
        "</prompt_envelope>"
    )
    _, _, one_toks = gw._estimate_token_split("Trả lời JSON.", one_passage_env)
    two_passage_env = (
        "<prompt_envelope>\n"
        "<user_question>Hỏi?</user_question>\n"
        "<retrieved_passages>\n"
        '  <passage id="PAS-A">Ngắn.</passage>\n'
        '  <passage id="PAS-B">' + ("quy định thương mại " * 30) + "</passage>\n"
        "</retrieved_passages>\n"
        "</prompt_envelope>"
    )
    _, _, two_toks = gw._estimate_token_split("Trả lời JSON.", two_passage_env)
    assert two_toks > one_toks + 20

    pruned_req = LLMGenerationRequest(
        task_id="TASK-BUDGET-3",
        question="Hỏi?",
        system_prompt="Trả lời JSON.",
        user_prompt_envelope=two_passage_env,
        governing_date=date(2026, 11, 15),
        passages=(),
        max_input_tokens=one_toks + 10,
        max_output_tokens=180,
        timeout_seconds=10,
    )
    payload2, _, dropped2, est2 = gw._build_payload_with_budget(pruned_req)
    assert dropped2 == ("PAS-B",)
    assert est2 <= one_toks + 10
    assert payload2["max_tokens"] == 180
