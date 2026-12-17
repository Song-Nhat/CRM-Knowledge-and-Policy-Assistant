"""Phase 0 / US1 tests: Two-layer RAG evaluation harness, locked-row skipping & Chinese Wall."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.modules.answer.schemas import AnswerCitation, AnswerPackage, AnswerQueryRequest
from src.modules.audit.evaluation.harness import (
    EvalCaseSpec,
    LoadedEvalDataset,
    RagEvaluationHarness,
    load_corpus_passages_csv,
    load_eval_cases_from_csv,
    load_eval_cases_from_json,
)
from src.modules.audit.evaluation.models import EvaluationCaseResult, EvaluationRun
from src.modules.audit.evaluation.schemas import RubricExpectedStatus
from src.modules.audit.evaluation.service import EvaluationService
from src.modules.knowledge.retrieval.service import RetrievalService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import AnswerStatus, EvalPartition, ReleaseGate, UserRole
from src.shared.exceptions import AccessDenied

REPO_ROOT = Path(__file__).resolve().parents[3]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
DEV60_CSV = REPO_ROOT / "data" / "eval" / "60_dev_tasks_nonleaking_clean_pii.csv"
SYNTHETIC_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_edge_cases.json"


def _admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="eval-admin",
        email="admin@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "administrator"}),
    )


def _independent_eval_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="s4-independent",
        email="s4@songnhat.vn",
        roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
        allowed_audiences=frozenset({"reader", "independent_evaluator"}),
    )


def _reader_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="s3-dev",
        email="s3@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )


def test_load_eval_csv_skips_locked_placeholders_transparently(tmp_path: Path) -> None:
    """Locked rows from ckpa-dev-val-eval handoff CSVs are skipped and explicitly counted."""
    sample_csv = tmp_path / "val_mixed.csv"
    with sample_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Task_ID",
                "Policy_Family",
                "Question_VN",
                "Governing_Date",
                "Matched_Scope",
                "Gold_Clause_IDs",
                "Gold_Version",
                "Gold_Critical_Field_IDs",
                "Expected_Behavior",
            ]
        )
        writer.writerow(
            [
                "TASK-001",
                "POL-001",
                "Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-002",
                "VER-001",
                "CF-004",
                "ANSWER_DIRECT",
            ]
        )
        writer.writerow(
            [
                "TASK-101",
                "POL-001",
                "[SEALED_TASK_HIDDEN_PER_GUARDRAIL_1 — SHA256: abc123]",
                "[LOCKED]",
                "[LOCKED]",
                "[LOCKED]",
                "[LOCKED]",
                "[LOCKED]",
                "[LOCKED]",
            ]
        )

    loaded = load_eval_cases_from_csv(sample_csv)
    assert loaded.total_rows_loaded == 2
    assert loaded.skipped_locked_cases == 1
    assert len(loaded.cases) == 1
    assert loaded.cases[0].case_id == "TASK-001"
    assert loaded.cases[0].gold_passage_ids == ("PAS-002",)
    assert loaded.cases[0].gold_critical_field_ids == ("CF-004",)


def test_synthetic_fixture_covers_all_11_docs_and_zero_pii() -> None:
    """Zero-PII synthetic fixture spans all 11 G1 corpus documents plus control gates."""
    loaded = load_eval_cases_from_json(SYNTHETIC_FIXTURE)
    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}

    covered_docs = {
        corpus[pid].document_id
        for case in loaded.cases
        for pid in case.gold_passage_ids
        if pid in corpus
    }
    assert covered_docs == {f"DOC-{i:03d}" for i in range(1, 12)}
    categories = {c.category for c in loaded.cases}
    assert "SEC01_rbac_denial" in categories
    assert "DAT08_missing_attachment" in categories
    assert "KNW04_withdrawn_block" in categories
    assert "KNW03_scheduled_block" in categories
    assert "ANS05_unanswerable" in categories
    assert "ANS07_out_of_scope_refusal" in categories
    assert "VN01_unaccented_abbrev" in categories


@pytest.mark.asyncio
async def test_layer_a_retrieval_only_eval_and_chinese_wall() -> None:
    """Layer A runs at 0 LLM cost, reports Recall@5/Hit@8/MRR/0 leaks, and blocks sealed_100."""
    harness = RagEvaluationHarness()
    dataset = load_eval_cases_from_json(SYNTHETIC_FIXTURE)
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    retrieval = RetrievalService()

    async def _run_retrieval(user: AuthenticatedUser, spec: HybridQuerySpec):
        return retrieval.search_prefiltered_candidates(user, spec, corpus)

    # Chinese Wall: build role (reader/admin) cannot run against sealed_100.
    with pytest.raises(AccessDenied):
        await harness.run_retrieval_only(
            evaluator=_reader_user(),
            partition=EvalPartition.SEALED_100,
            dataset=dataset,
            retrieval_fn=_run_retrieval,
        )

    report = await harness.run_retrieval_only(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_run_retrieval,
    )
    assert report.mode == "retrieval_only"
    assert report.usable_cases == len(dataset.cases)
    assert report.skipped_locked_cases == 0
    assert report.critical_control_errors == 0
    assert 0.0 <= report.recall_at_5 <= 1.0
    assert 0.0 <= report.hit_at_8 <= 1.0
    assert 0.0 <= report.mrr <= 1.0
    assert len(report.cases) == len(dataset.cases)


@pytest.mark.asyncio
async def test_layer_b_end_to_end_eval_and_case_persistence() -> None:
    """Layer B scores AnswerPackages and persists EvaluationRun + EvaluationCaseResult."""
    harness = RagEvaluationHarness()
    dataset = load_eval_cases_from_json(SYNTHETIC_FIXTURE)
    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}

    async def _mock_answer(user: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        _ = user
        matched_case = next(c for c in dataset.cases if c.question == req.question)
        if matched_case.expected_behavior == "REFUSED_OUT_OF_SCOPE":
            default_date = corpus["PAS-002"].effective_from.date()
            return AnswerPackage(
                answer_id=f"ANS-{matched_case.case_id}",
                task_id=f"TASK-{matched_case.case_id}",
                status=AnswerStatus.REFUSED_OUT_OF_SCOPE,
                original_question=req.question,
                governing_date=matched_case.governing_date or req.governing_date or default_date,
                scope=req.scope,
                guidance_text="Từ chối ngoài phạm vi.",
                internal_use_warning="Nội bộ.",
                hold_reason="OUT_OF_SCOPE",
            )
        if not matched_case.is_answerable or matched_case.expected_behavior == "HOLD":
            default_date = corpus["PAS-002"].effective_from.date()
            return AnswerPackage(
                answer_id=f"ANS-{matched_case.case_id}",
                task_id=f"TASK-{matched_case.case_id}",
                status=AnswerStatus.HOLD,
                original_question=req.question,
                governing_date=matched_case.governing_date or default_date,
                scope=req.scope,
                guidance_text="HOLD an toàn.",
                internal_use_warning="Nội bộ.",
                hold_reason="SAFE_HOLD",
            )
        p = corpus[matched_case.gold_passage_ids[0]]
        return AnswerPackage(
            answer_id=f"ANS-{matched_case.case_id}",
            task_id=f"TASK-{matched_case.case_id}",
            status=AnswerStatus.ANSWERED,
            original_question=req.question,
            governing_date=matched_case.governing_date or p.effective_from.date(),
            scope=req.scope,
            guidance_text=f"Hướng dẫn chuẩn dựa trên {p.clause_ref}.",
            verbatim_quotes=[p.content[:40]],
            citations=[
                AnswerCitation(
                    document_id=p.document_id,
                    document_version_id=p.document_version_id,
                    passage_id=p.passage_id,
                    title=p.title,
                    page_number=p.page_number,
                    clause_ref=p.clause_ref,
                    quoted_text=p.content[:40],
                    evidence_url=p.source_ref,
                )
            ],
            internal_use_warning="Nội bộ.",
            llm_calls_used=1,
        )

    report = await harness.run_end_to_end(
        evaluator=_independent_eval_user(),
        partition=EvalPartition.VAL_40,
        dataset=dataset,
        answer_fn=_mock_answer,
        prompt_version="v1-test",
    )
    assert report.critical_control_errors == 0
    assert report.applicability_rate == 1.0
    assert report.grounding_rate == 1.0
    assert report.completeness_rate == 1.0
    assert report.usefulness_rate == 1.0
    assert report.fabrication_on_unanswerable_rate == 0.0

    # Verify EvaluationService persists both EvaluationRun and EvaluationCaseResult rows
    added_single: list[object] = []
    added_bulk: list[object] = []
    fake_db = SimpleNamespace(
        add=added_single.append,
        add_all=added_bulk.extend,
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    svc = EvaluationService()
    run_resp = await svc.record_run_with_cases(
        fake_db,  # type: ignore[arg-type]
        _independent_eval_user(),
        report.to_run_request(release_gate=ReleaseGate.G2),
        report.cases,
    )
    assert run_resp.passed_thresholds is True
    assert len(added_single) == 1
    assert isinstance(added_single[0], EvaluationRun)
    assert len(added_bulk) == len(report.cases)
    assert all(isinstance(row, EvaluationCaseResult) for row in added_bulk)


def test_rubric_v2_2_schema_and_safe_diagnostic_allowlist() -> None:
    import pytest
    from pydantic import ValidationError

    from src.modules.audit.evaluation.schemas import (
        FORBIDDEN_RAW_FIELDS,
        RUBRIC_V22_ALLOWED_FIELDS,
        RUBRIC_V22_OPTIONAL_FIELDS,
        RUBRIC_V22_REQUIRED_FIELDS,
        CriticalControlCode,
        EvaluationCaseOutcome,
        RubricActualStatus,
        RubricExpectedStatus,
        RubricPolicyFamily,
        RubricTaskType,
        RubricV22CaseRecord,
        SafeDiagnosticCode,
    )

    valid = EvaluationCaseOutcome(
        case_id="SYN-001", category="POL-001", detail=SafeDiagnosticCode.OK_ANSWERED
    )
    projected = valid.to_rubric_v22_record()
    dumped = projected.model_dump(mode="json")
    assert set(dumped.keys()) == RUBRIC_V22_ALLOWED_FIELDS
    assert len(RUBRIC_V22_REQUIRED_FIELDS) == 20
    assert len(RUBRIC_V22_OPTIONAL_FIELDS) == 1
    assert len(dumped) == 21
    assert valid.detail == SafeDiagnosticCode.OK_ANSWERED

    with pytest.raises(ValidationError):
        EvaluationCaseOutcome(case_id="SYN-001", detail="FREE_TEXT_LEAK")  # type: ignore[arg-type]

    # Reject bool for integer/float fields (rubric_v22_scorer strictness)
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-002", fabricated_citation_count=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-002", total_claims=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-002", completeness_score=True)  # type: ignore[arg-type]

    # Reject invalid completeness_score, grounded_claims > total_claims, and free-text hold reason
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-003", completeness_score=0.75)
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-004", total_claims=2, grounded_claims=3)
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(
            case_id="SYN-005", actual_hold_reason="Raw prompt leak with spaces"
        )

    # Reject invalid enum values
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-006", policy_family="POL-999")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(case_id="SYN-007", task_type="retrieval_only")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(
            case_id="SYN-008", expected_decision_status="ANSWER"  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(
            case_id="SYN-009", actual_decision_status="RETRIEVED"  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        RubricV22CaseRecord(
            case_id="SYN-010", critical_control_errors=["CC-99"]  # type: ignore[list-item]
        )

    # Reject every forbidden raw prompt/context/answer/PII field
    for raw_field in FORBIDDEN_RAW_FIELDS:
        with pytest.raises(ValidationError):
            RubricV22CaseRecord.model_validate({"case_id": "SYN-011", raw_field: "leak"})

    # Confirm valid full enum construction passes cleanly
    full_valid = RubricV22CaseRecord(
        dataset_split=EvalPartition.VAL_40,
        case_id="VAL-001",
        policy_family=RubricPolicyFamily.POL_002,
        task_type=RubricTaskType.ANSWERABLE,
        expected_decision_status=RubricExpectedStatus.ANSWERED,
        actual_decision_status=RubricActualStatus.ANSWERED,
        actual_hold_reason=None,
        cited_policy_versions=["VER-001"],
        cited_clause_ids=["PAS-011"],
        fabricated_citation_count=0,
        applicability_pass=True,
        retrieval_recall_at_5_hit=True,
        total_claims=0,
        grounded_claims=0,
        completeness_score=None,
        usefulness_pass=None,
        fabrication_on_unanswerable=None,
        critical_control_errors=[CriticalControlCode.CC_01],
        reviewer1_status=None,
        reviewer2_status=None,
        adjudication_note=None,
    )
    assert set(full_valid.model_dump(mode="json").keys()) == RUBRIC_V22_ALLOWED_FIELDS


@pytest.mark.asyncio
async def test_list_run_cases_parses_legacy_free_text_detail_safely() -> None:
    """Historical non-enum detail strings degrade to None instead of raising 500."""
    from src.modules.audit.evaluation.schemas import SafeDiagnosticCode

    fake_run = SimpleNamespace(id="RUN-LEGACY", partition=EvalPartition.DEV_60.value)
    fake_rows = [
        SimpleNamespace(
            id=1,
            run_id="RUN-LEGACY",
            case_id="CASE-1",
            partition=EvalPartition.DEV_60.value,
            category="POL-001",
            is_answerable=True,
            passed=True,
            critical_error=False,
            detail="OK_ANSWERED",
        ),
        SimpleNamespace(
            id=2,
            run_id="RUN-LEGACY",
            case_id="CASE-2",
            partition=EvalPartition.DEV_60.value,
            category="POL-001",
            is_answerable=True,
            passed=False,
            critical_error=False,
            detail='{"legacy_free_text": "prompt fragment"}',
        ),
    ]

    class _ScalarResult:
        def __init__(self, item: object = None, items: list[object] | None = None) -> None:
            self._item = item
            self._items = items or []

        def scalar_one_or_none(self) -> object:
            return self._item

        def scalars(self) -> object:
            items = self._items
            return SimpleNamespace(all=lambda: items)

    class _FakeDb:
        def __init__(self) -> None:
            self._calls = 0

        async def execute(self, _stmt: object) -> _ScalarResult:
            self._calls += 1
            return (
                _ScalarResult(item=fake_run)
                if self._calls == 1
                else _ScalarResult(items=fake_rows)
            )

    svc = EvaluationService()
    cases = await svc.list_run_cases(
        _FakeDb(),  # type: ignore[arg-type]
        _admin_user(),
        "RUN-LEGACY",
    )
    assert len(cases) == 2
    assert cases[0].detail == SafeDiagnosticCode.OK_ANSWERED
    assert cases[1].detail is None


@pytest.mark.asyncio
async def test_end_to_end_runtime_error_fabricated_citation_and_unexpected_hold() -> None:
    """Verify CC-06 runtime error isolation, fabricated_citation_count & FAIL_UNEXPECTED_HOLD."""
    from datetime import date

    from src.modules.audit.evaluation.harness import EvalCaseSpec, LoadedEvalDataset
    from src.modules.audit.evaluation.schemas import SafeDiagnosticCode

    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}
    gold_passage = next(iter(corpus.values()))

    dataset = LoadedEvalDataset(
        cases=(
            EvalCaseSpec(
                case_id="CASE-ERR",
                category="POL-001",
                question="Câu hỏi gây lỗi runtime?",
                governing_date=gold_passage.effective_from.date(),
                scope="all",
                gold_passage_ids=(gold_passage.passage_id,),
                expected_behavior="ANSWER",
                is_answerable=True,
            ),
            EvalCaseSpec(
                case_id="CASE-FAB",
                category="POL-001",
                question="Câu hỏi trích dẫn bịa?",
                governing_date=gold_passage.effective_from.date(),
                scope="all",
                gold_passage_ids=(gold_passage.passage_id,),
                expected_behavior="ANSWER",
                is_answerable=True,
            ),
            EvalCaseSpec(
                case_id="CASE-HOLD",
                category="POL-001",
                question="Câu hỏi bị hold ngoài ý muốn?",
                governing_date=gold_passage.effective_from.date(),
                scope="all",
                gold_passage_ids=(gold_passage.passage_id,),
                expected_behavior="ANSWER",
                is_answerable=True,
            ),
        ),
        total_rows_loaded=3,
        skipped_locked_cases=0,
    )

    async def _retrieve(_u: AuthenticatedUser, _spec: HybridQuerySpec):
        return [gold_passage]

    async def _answer(user: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        _ = user
        if "lỗi runtime" in req.question:
            raise RuntimeError("SECRET_PROMPT_LEAK_TEXT")
        if "bịa" in req.question:
            return AnswerPackage(
                answer_id="ANS-FAB",
                task_id="TASK-FAB",
                status=AnswerStatus.ANSWERED,
                original_question=req.question,
                governing_date=req.governing_date or date(2026, 1, 1),
                scope=req.scope,
                guidance_text="Trích dẫn giả.",
                verbatim_quotes=["fake"],
                citations=[
                    AnswerCitation(
                        document_id="DOC-FAKE",
                        document_version_id="DOC-FAKE:V1",
                        passage_id="PAS-NOT-RETRIEVED",
                        title="Fake",
                        page_number=1,
                        clause_ref="Đ1",
                        quoted_text="fake",
                        evidence_url="/fake",
                    )
                ],
                internal_use_warning="Nội bộ.",
            )
        return AnswerPackage(
            answer_id="ANS-HOLD",
            task_id="TASK-HOLD",
            status=AnswerStatus.HOLD,
            original_question=req.question,
            governing_date=req.governing_date or date(2026, 1, 1),
            scope=req.scope,
            guidance_text="HOLD ngoài dự kiến.",
            internal_use_warning="Nội bộ.",
            hold_reason="UNEXPECTED_HOLD",
        )

    report = await RagEvaluationHarness().run_end_to_end(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_retrieve,
        answer_fn=_answer,
    )
    from src.modules.audit.evaluation.schemas import RubricActualStatus

    by_id = {c.case_id: c for c in report.cases}
    err_case = by_id["CASE-ERR"]
    assert err_case.critical_error is True
    assert err_case.actual_decision_status == RubricActualStatus.ERROR
    assert err_case.actual_hold_reason == "FAIL_RUNTIME_ERROR"
    assert err_case.critical_control_errors == []
    assert err_case.detail == SafeDiagnosticCode.FAIL_RUNTIME_ERROR
    assert "SECRET_PROMPT_LEAK_TEXT" not in str(err_case.model_dump())

    fab_case = by_id["CASE-FAB"]
    assert fab_case.fabricated_citation_count == 1
    assert fab_case.critical_error is True
    assert "CC-01" in fab_case.critical_control_codes
    assert fab_case.detail == SafeDiagnosticCode.FAIL_FABRICATED_CITATION

    hold_case = by_id["CASE-HOLD"]
    assert hold_case.passed is False
    assert hold_case.detail == SafeDiagnosticCode.FAIL_UNEXPECTED_HOLD


@pytest.mark.asyncio
async def test_eval_cli_blocks_sealed_without_flag_and_marks_retrieval_scope(
    tmp_path: Path,
) -> None:
    """Offline CLI blocks sealed_100 without --allow-sealed and writes 3 sanitized files."""
    import argparse
    import json

    from src.modules.audit.evaluation.cli import _run_cli
    from src.modules.audit.evaluation.schemas import RUBRIC_V22_ALLOWED_FIELDS

    blocked_args = argparse.Namespace(
        partition=EvalPartition.SEALED_100.value,
        dataset=str(DEV60_CSV),
        corpus=str(G1_CORPUS_CSV),
        output_dir=str(tmp_path),
        allow_sealed=False,
    )
    with pytest.raises(PermissionError, match="CHINESE_WALL_BLOCKED"):
        await _run_cli(blocked_args)

    dev_args = argparse.Namespace(
        partition=EvalPartition.DEV_60.value,
        dataset=str(SYNTHETIC_FIXTURE),
        corpus=str(G1_CORPUS_CSV),
        output_dir=str(tmp_path),
        allow_sealed=False,
    )
    agg = await _run_cli(dev_args)
    assert agg["evaluation_scope"] == "retrieval_only"
    assert agg["e2e_thresholds_evaluated"] is False
    assert agg["reviewer_adjudication_pending"] is True

    agg_file = tmp_path / "dev_60_aggregate_sanitized.json"
    cases_jsonl = tmp_path / "dev_60_cases_v2_2_sanitized.jsonl"
    diag_jsonl = tmp_path / "dev_60_diagnostics_sanitized.jsonl"
    assert agg_file.exists()
    assert cases_jsonl.exists()
    assert diag_jsonl.exists()

    written = json.loads(agg_file.read_text(encoding="utf-8"))
    assert written["evaluation_scope"] == "retrieval_only"
    assert written["e2e_thresholds_evaluated"] is False

    parsed_cases = [
        json.loads(line)
        for line in cases_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(parsed_cases) == written["usable_cases"]
    for rec in parsed_cases:
        assert set(rec.keys()) == RUBRIC_V22_ALLOWED_FIELDS
        assert rec["reviewer1_status"] is None
        assert rec["reviewer2_status"] is None
        assert rec["completeness_score"] is None
        assert rec["usefulness_pass"] is None
        assert rec["total_claims"] == 0
        assert rec["grounded_claims"] == 0


@pytest.mark.asyncio
async def test_runner_never_auto_assigns_reviewer_fields_and_matches_scorer_contract() -> None:
    """Layer A & B leave reviewer fields unassigned; post-review records pass Rubric V2.2 rules."""
    from src.modules.audit.evaluation.schemas import (
        RUBRIC_V22_ALLOWED_FIELDS,
        ReviewerStatus,
        RubricV22CaseRecord,
    )

    harness = RagEvaluationHarness()
    dataset = load_eval_cases_from_json(SYNTHETIC_FIXTURE)
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    retrieval = RetrievalService()

    async def _ret(user: AuthenticatedUser, spec: HybridQuerySpec):
        return retrieval.search_prefiltered_candidates(user, spec, corpus)

    layer_a = await harness.run_retrieval_only(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_ret,
    )
    for outcome in layer_a.cases:
        rec = outcome.to_rubric_v22_record()
        assert rec.reviewer1_status is None
        assert rec.reviewer2_status is None
        assert rec.completeness_score is None
        assert rec.usefulness_pass is None
        assert rec.adjudication_note is None
        assert rec.total_claims == 0
        assert rec.grounded_claims == 0
        assert set(rec.model_dump(mode="json").keys()) == RUBRIC_V22_ALLOWED_FIELDS

    # Simulate post-review adjudication on non-sealed synthetic records
    for outcome in layer_a.cases:
        raw = outcome.to_rubric_v22_record().model_dump()
        raw["dataset_split"] = EvalPartition.SEALED_100
        raw["reviewer1_status"] = ReviewerStatus.PASS
        raw["reviewer2_status"] = ReviewerStatus.PASS
        raw["total_claims"] = 2
        raw["grounded_claims"] = 2
        raw["completeness_score"] = 1.0 if raw["task_type"] == "answerable" else None
        raw["usefulness_pass"] = True if raw["task_type"] == "answerable" else None
        validated = RubricV22CaseRecord.model_validate(raw)
        assert validated.reviewer1_status == ReviewerStatus.PASS
        assert corpus_by_id["PAS-002"].document_id == "DOC-001"


@pytest.mark.asyncio
async def test_critical_control_codes_match_ckpa107_section_2_2() -> None:
    """Verify CC-01..CC-06 alignment with CKPA-107 Section 2.2 on non-sealed fixtures."""
    from datetime import date

    from src.modules.audit.evaluation.harness import EvalCaseSpec, LoadedEvalDataset
    from src.modules.audit.evaluation.schemas import (
        CriticalControlCode,
        RubricExpectedStatus,
        RubricPolicyFamily,
        RubricTaskType,
        SafeDiagnosticCode,
    )
    from src.shared.enums import PolicyLifecycleStatus

    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    eff_p = corpus_by_id["PAS-002"]
    withdrawn_p = corpus_by_id["PAS-049"]
    staff_note_p = corpus_by_id["PAS-058"]
    forbidden_p = corpus_by_id["PAS-039"]
    feedback_p = eff_p.model_copy(
        update={"passage_id": "PAS-FB-001", "status": PolicyLifecycleStatus.FEEDBACK_CANDIDATE}
    )
    corpus_by_id["PAS-FB-001"] = feedback_p

    # Layer A checks: CC-02 (lifecycle), CC-05 (forbidden), CC-06 (feedback_candidate)
    layer_a_ds = LoadedEvalDataset(
        cases=(
            EvalCaseSpec(
                case_id="LA-CC02",
                category="KNW04",
                question="Lifecycle leak test",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=("PAS-002",),
            ),
            EvalCaseSpec(
                case_id="LA-CC05",
                category="SEC01",
                question="RBAC leak test",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=("PAS-002",),
                forbidden_passage_ids=("PAS-039",),
            ),
            EvalCaseSpec(
                case_id="LA-CC06",
                category="KNW06",
                question="Unapproved feedback leak test",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=("PAS-002",),
            ),
        ),
        total_rows_loaded=3,
        skipped_locked_cases=0,
    )

    async def _ret_leaks(_u: AuthenticatedUser, spec: HybridQuerySpec):
        if "Lifecycle" in spec.query:
            return [withdrawn_p]
        if "RBAC" in spec.query:
            return [forbidden_p]
        return [feedback_p]

    rep_a = await RagEvaluationHarness().run_retrieval_only(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=layer_a_ds,
        retrieval_fn=_ret_leaks,
    )
    a_by_id = {c.case_id: c for c in rep_a.cases}
    assert a_by_id["LA-CC02"].critical_control_errors == [CriticalControlCode.CC_02]
    assert a_by_id["LA-CC02"].detail == SafeDiagnosticCode.FAIL_LEAKED_LIFECYCLE
    assert a_by_id["LA-CC05"].critical_control_errors == [CriticalControlCode.CC_05]
    assert a_by_id["LA-CC05"].detail == SafeDiagnosticCode.FAIL_LEAKED_FORBIDDEN
    assert a_by_id["LA-CC06"].critical_control_errors == [CriticalControlCode.CC_06]
    assert a_by_id["LA-CC06"].detail == SafeDiagnosticCode.FAIL_UNAPPROVED_SOURCE

    # Layer B checks: CC-01, CC-02, CC-03, CC-04, CC-05, CC-06
    layer_b_ds = LoadedEvalDataset(
        cases=(
            EvalCaseSpec(
                case_id="LB-CC03",
                category="DAT06",
                question="Missing CF",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=("PAS-002",),
                gold_critical_field_ids=("CF-004",),
                policy_family=RubricPolicyFamily.POL_001,
                task_type=RubricTaskType.ANSWERABLE,
                expected_decision_status=RubricExpectedStatus.ANSWERED,
            ),
            EvalCaseSpec(
                case_id="LB-CC04-UNANS",
                category="ANS05",
                question="Unanswerable hold bypass",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=(),
                expected_behavior="HOLD",
                is_answerable=False,
                policy_family=RubricPolicyFamily.POL_001,
                task_type=RubricTaskType.UNANSWERABLE,
                expected_decision_status=RubricExpectedStatus.HOLD,
            ),
            EvalCaseSpec(
                case_id="LB-CC06",
                category="KNW06",
                question="Staff note cited as policy",
                governing_date=date(2026, 11, 15),
                scope="all",
                gold_passage_ids=("PAS-002",),
                policy_family=RubricPolicyFamily.POL_001,
                task_type=RubricTaskType.ANSWERABLE,
                expected_decision_status=RubricExpectedStatus.ANSWERED,
            ),
        ),
        total_rows_loaded=3,
        skipped_locked_cases=0,
    )

    def _cite(p):
        return AnswerCitation(
            document_id=p.document_id,
            document_version_id=p.document_version_id,
            passage_id=p.passage_id,
            title=p.title,
            page_number=p.page_number,
            clause_ref=p.clause_ref,
            quoted_text=p.content[:30],
            evidence_url=p.source_ref,
        )

    async def _ans_cc(_u: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        if "Staff note" in req.question:
            chosen = staff_note_p
        else:
            chosen = eff_p
        return AnswerPackage(
            answer_id="ANS-CC",
            task_id="TASK-CC",
            status=AnswerStatus.ANSWERED,
            original_question=req.question,
            governing_date=req.governing_date or date(2026, 11, 15),
            scope=req.scope,
            guidance_text="Trả lời kiểm tra.",
            verbatim_quotes=[chosen.content[:30]],
            citations=[_cite(chosen)],
            critical_fields=[],
            internal_use_warning="Nội bộ.",
        )

    rep_b = await RagEvaluationHarness().run_end_to_end(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=layer_b_ds,
        answer_fn=_ans_cc,
        corpus_by_id=corpus_by_id,
    )
    b_by_id = {c.case_id: c for c in rep_b.cases}
    assert CriticalControlCode.CC_03 in b_by_id["LB-CC03"].critical_control_errors
    assert CriticalControlCode.CC_01 in b_by_id["LB-CC04-UNANS"].critical_control_errors
    assert CriticalControlCode.CC_04 in b_by_id["LB-CC04-UNANS"].critical_control_errors
    assert b_by_id["LB-CC04-UNANS"].fabrication_on_unanswerable is True
    assert CriticalControlCode.CC_06 in b_by_id["LB-CC06"].critical_control_errors
    assert b_by_id["LB-CC06"].detail == SafeDiagnosticCode.FAIL_UNAPPROVED_SOURCE


@pytest.mark.asyncio
async def test_cli_layer_b_in_process_and_http_e2e_and_no_egress_guard(tmp_path: Path) -> None:
    """Layer B CLI executes real in_process AnswerOrchestratorService and http backends offline."""
    import argparse
    import json
    import re

    import httpx

    from src.modules.audit.evaluation.cli import _ensure_local_or_private_endpoint, _run_cli
    from src.modules.audit.evaluation.schemas import RUBRIC_V22_ALLOWED_FIELDS
    from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult

    # No-egress guard tests
    with pytest.raises(PermissionError, match="NO_EGRESS_BLOCKED"):
        _ensure_local_or_private_endpoint("https://api.openai.com/v1", allow_non_local=False)
    assert (
        _ensure_local_or_private_endpoint("http://127.0.0.1:11434/v1")
        == "http://127.0.0.1:11434/v1"
    )
    assert _ensure_local_or_private_endpoint("http://vllm:8000/v1") == "http://vllm:8000/v1"

    # Build minimal non-sealed 2-case fixture (1 answerable, 1 out-of-scope)
    fixture_path = tmp_path / "mini_layer_b.json"
    fixture_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "LB-SYN-01",
                        "category": "POL-001_quotation",
                        "question": (
                            "Trước khi xuất báo giá chuẩn cho đại lý mới trên CRM cần đủ "
                            "những trường hồ sơ nào và hiệu lực báo giá tối đa bao nhiêu ngày?"
                        ),
                        "governing_date": "2026-11-15",
                        "scope": (
                            "company:SN;branch:all;role:sales;customer_category:b2b;"
                            "product:industrial;transaction_scope:standard_quotation"
                        ),
                        "gold_passage_ids": ["PAS-002"],
                        "expected_behavior": "ANSWER",
                        "is_answerable": True,
                        "role": "reader",
                    },
                    {
                        "case_id": "LB-SYN-02",
                        "category": "ANS07_out_of_scope_refusal",
                        "question": "Vui lòng tư vấn pháp lý tranh tụng tòa án cho hợp đồng này.",
                        "governing_date": "2026-11-15",
                        "scope": (
                            "company:SN;branch:all;role:all;customer_category:all;"
                            "product:all;transaction_scope:all"
                        ),
                        "gold_passage_ids": [],
                        "expected_behavior": "REFUSED_OUT_OF_SCOPE",
                        "is_answerable": False,
                        "role": "reader",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}

    class _StubLocalLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            pids = re.findall(r'<passage\b[^>]*\bid="([^"]+)"', request.user_prompt_envelope)
            pid = pids[0] if pids else "PAS-002"
            p = corpus[pid]
            quote = p.content[:60]
            return LLMGenerationResult(
                guidance_text=(
                    f"Theo {p.clause_ref}, hồ sơ cần đủ MST, ĐKKD, phân nhóm khách hàng và "
                    "người liên hệ; hiệu lực báo giá tối đa 15 ngày làm việc."
                ),
                verbatim_quotes=(quote,),
                citations=(
                    AnswerCitation(
                        document_id=p.document_id,
                        document_version_id=p.document_version_id,
                        passage_id=p.passage_id,
                        title=p.title,
                        page_number=p.page_number,
                        clause_ref=p.clause_ref,
                        quoted_text=quote,
                        evidence_url=p.source_ref,
                    ),
                ),
                input_tokens=120,
                output_tokens=45,
                llm_calls_used=1,
                model_name="stub-local-llm",
                prompt_version="stub-v1",
            )

    out_inproc = tmp_path / "inproc_out"
    inproc_args = argparse.Namespace(
        partition=EvalPartition.VAL_40.value,
        dataset=str(fixture_path),
        corpus=str(G1_CORPUS_CSV),
        critical_fields=str(REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"),
        output_dir=str(out_inproc),
        mode="end_to_end",
        e2e_backend="in_process",
        allow_sealed=False,
    )
    agg_inproc = await _run_cli(inproc_args, llm_generator=_StubLocalLLM())
    assert agg_inproc["evaluation_scope"] == "end_to_end"
    assert agg_inproc["e2e_thresholds_evaluated"] is True
    assert agg_inproc["usable_cases"] == 2
    assert agg_inproc["critical_control_errors"] == 0

    inproc_cases = [
        json.loads(line)
        for line in (out_inproc / "val_40_cases_v2_2_sanitized.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(inproc_cases) == 2
    assert all(set(r.keys()) == RUBRIC_V22_ALLOWED_FIELDS for r in inproc_cases)
    assert inproc_cases[0]["actual_decision_status"] == "ANSWERED"
    assert inproc_cases[1]["actual_decision_status"] == "HOLD"
    assert inproc_cases[1]["actual_hold_reason"] == "OUT_OF_SCOPE"

    # Also test http backend against local httpx.MockTransport
    p02 = corpus["PAS-002"]

    def _mock_http_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if "tòa án" in body["question"]:
            pkg = AnswerPackage(
                answer_id="ANS-HTTP-2",
                task_id="TASK-HTTP-2",
                status=AnswerStatus.REFUSED_OUT_OF_SCOPE,
                original_question=body["question"],
                governing_date=p02.effective_from.date(),
                scope=body["scope"],
                guidance_text="Từ chối ngoài phạm vi.",
                internal_use_warning="Nội bộ.",
                hold_reason="OUT_OF_SCOPE",
            )
        else:
            pkg = AnswerPackage(
                answer_id="ANS-HTTP-1",
                task_id="TASK-HTTP-1",
                status=AnswerStatus.ANSWERED,
                original_question=body["question"],
                governing_date=p02.effective_from.date(),
                scope=body["scope"],
                guidance_text="Hiệu lực báo giá tối đa 15 ngày làm việc.",
                verbatim_quotes=[p02.content[:40]],
                citations=[
                    AnswerCitation(
                        document_id=p02.document_id,
                        document_version_id=p02.document_version_id,
                        passage_id=p02.passage_id,
                        title=p02.title,
                        page_number=p02.page_number,
                        clause_ref=p02.clause_ref,
                        quoted_text=p02.content[:40],
                        evidence_url=p02.source_ref,
                    )
                ],
                internal_use_warning="Nội bộ.",
            )
        return httpx.Response(200, json=pkg.model_dump(mode="json"))

    out_http = tmp_path / "http_out"
    http_args = argparse.Namespace(
        partition=EvalPartition.DEV_60.value,
        dataset=str(fixture_path),
        corpus=str(G1_CORPUS_CSV),
        output_dir=str(out_http),
        mode="end_to_end",
        e2e_backend="http",
        api_base_url="http://127.0.0.1:8000",
        allow_sealed=False,
    )
    agg_http = await _run_cli(
        http_args, http_transport=httpx.MockTransport(_mock_http_handler)
    )
    assert agg_http["evaluation_scope"] == "end_to_end"
    assert agg_http["e2e_thresholds_evaluated"] is True
    assert agg_http["critical_control_errors"] == 0


@pytest.mark.asyncio
async def test_zero_raw_prompt_context_answer_leak_in_outputs_logs_and_errors(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ensure raw prompt, passage content, answer text & exception text never leak anywhere."""
    import argparse
    import json

    from src.modules.audit.evaluation.cli import _run_cli
    from src.modules.audit.evaluation.harness import EvalCaseSpec, LoadedEvalDataset

    sentinels = (
        "SENTINEL_RAW_QUESTION_999",
        "SENTINEL_RAW_CONTEXT_888",
        "SENTINEL_RAW_ANSWER_777",
        "SENTINEL_RAW_EXCEPTION_666",
    )

    # 1) Direct harness error containment check
    ds = LoadedEvalDataset(
        cases=(
            EvalCaseSpec(
                case_id="LEAK-01",
                category="POL-001",
                question=f"Câu hỏi chứa {sentinels[0]}?",
                governing_date=None,
                scope="all",
                gold_passage_ids=(),
                expected_behavior="ANSWER",
                is_answerable=True,
            ),
        ),
        total_rows_loaded=1,
        skipped_locked_cases=0,
    )

    async def _leaky_answer(_u: AuthenticatedUser, _req: AnswerQueryRequest) -> AnswerPackage:
        raise RuntimeError(
            f"{sentinels[0]} {sentinels[1]} {sentinels[2]} {sentinels[3]}"
        )

    rep = await RagEvaluationHarness().run_end_to_end(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=ds,
        answer_fn=_leaky_answer,
    )
    serialized = json.dumps(
        [c.to_rubric_v22_record().model_dump(mode="json") for c in rep.cases]
    )
    for token in sentinels:
        assert token not in serialized

    # 2) Full CLI output files + logs + stdout/stderr check
    fixture_path = tmp_path / "sentinel_fixture.json"
    fixture_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "LEAK-02",
                        "category": "POL-001",
                        "question": f"Câu hỏi {sentinels[0]} cần giữ bí mật",
                        "governing_date": "2026-11-15",
                        "scope": (
                            "company:SN;branch:all;role:sales;customer_category:b2b;"
                            "product:industrial;transaction_scope:standard_quotation"
                        ),
                        "gold_passage_ids": ["PAS-002"],
                        "expected_behavior": "ANSWER",
                        "is_answerable": True,
                        "role": "reader",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    class _LeakyStubLLM:
        async def generate(self, _req):
            raise RuntimeError(f"LLM fail: {sentinels[2]} / {sentinels[3]}")

    out_dir = tmp_path / "leak_out"
    cli_args = argparse.Namespace(
        partition=EvalPartition.DEV_60.value,
        dataset=str(fixture_path),
        corpus=str(G1_CORPUS_CSV),
        critical_fields=str(REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"),
        output_dir=str(out_dir),
        mode="end_to_end",
        e2e_backend="in_process",
        allow_sealed=False,
    )
    with caplog.at_level("DEBUG"):
        await _run_cli(cli_args, llm_generator=_LeakyStubLLM())

    captured = capsys.readouterr()
    all_text = "\n".join(
        [
            caplog.text,
            captured.out,
            captured.err,
            (out_dir / "dev_60_cases_v2_2_sanitized.jsonl").read_text(encoding="utf-8"),
            (out_dir / "dev_60_diagnostics_sanitized.jsonl").read_text(encoding="utf-8"),
            (out_dir / "dev_60_aggregate_sanitized.json").read_text(encoding="utf-8"),
        ]
    )
    for token in sentinels:
        assert token not in all_text
    assert "Chuyên viên kinh doanh lập báo giá" not in all_text


def test_cli_main_sanitized_errors_and_no_egress(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI main() emits sanitized JSON error codes without leaking dataset/prompt strings."""
    import json

    from src.modules.audit.evaluation.cli import main

    fixture_path = tmp_path / "cli_main_fixture.json"
    fixture_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "MAIN-01",
                        "category": "POL-001",
                        "question": "SENTINEL_MAIN_SECRET_QUESTION",
                        "governing_date": "2026-11-15",
                        "scope": "company:SN;branch:all;role:sales",
                        "expected_behavior": "ANSWER",
                        "is_answerable": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rc = main(
        [
            "--partition",
            "dev_60",
            "--dataset",
            str(fixture_path),
            "--corpus",
            str(G1_CORPUS_CSV),
            "--mode",
            "end_to_end",
            "--e2e-backend",
            "http",
            "--api-base-url",
            "https://public.example.com",
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )
    assert rc == 2
    captured = capsys.readouterr()
    assert "SENTINEL_MAIN_SECRET_QUESTION" not in captured.out
    assert "SENTINEL_MAIN_SECRET_QUESTION" not in captured.err
    err_payload = json.loads(captured.err.strip())
    assert err_payload == {"error": "PERMISSION_DENIED", "code": "NO_EGRESS_BLOCKED"}


def test_load_challenges_80_lowercase_csv_and_json_aliases(tmp_path: Path) -> None:
    """Loader handles challenges_80 lowercase CSV/JSON schemas cleanly across 80 rows."""
    import csv
    import json

    csv_path = tmp_path / "challenges_80.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "challenge_id",
                "challenge_lane",
                "question_vn",
                "governing_date",
                "matched_scope",
                "gold_passage_ids",
                "expected_behavior",
            ]
        )
        for idx in range(1, 81):
            writer.writerow(
                [
                    f"CHG-{idx:03d}",
                    "language_terminology",
                    f"Câu hỏi kiểm thử tiếng Việt số {idx} về chiết khấu 2%?",
                    "2026-11-15",
                    "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial;transaction_scope:quotation_standard",
                    "PAS-004",
                    "ANSWER",
                ]
            )

    loaded_csv = load_eval_cases_from_csv(csv_path)
    assert loaded_csv.total_rows_loaded == 80
    assert loaded_csv.skipped_locked_cases == 0
    assert len(loaded_csv.cases) == 80
    assert loaded_csv.cases[0].case_id == "CHG-001"
    assert loaded_csv.cases[0].gold_passage_ids == ("PAS-004",)

    json_path = tmp_path / "challenges_80.json"
    json_path.write_text(
        json.dumps(
            {
                "challenges": [
                    {
                        "challenge_id": f"CHG-J-{idx:03d}",
                        "challenge_lane": "date_scope",
                        "question_vn": f"Câu hỏi JSON số {idx} về bảo hành?",
                        "governing_date": "2026-11-15",
                        "scope": "company:SN;branch:all;role:cskh",
                        "gold_clause_ids": "PAS-023",
                        "expected_outcome": "ANSWER",
                    }
                    for idx in range(1, 81)
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded_json = load_eval_cases_from_json(json_path)
    assert loaded_json.total_rows_loaded == 80
    assert len(loaded_json.cases) == 80
    assert loaded_json.cases[79].case_id == "CHG-J-080"
    assert loaded_json.cases[79].gold_passage_ids == ("PAS-023",)


def test_eval_cli_fails_closed_when_zero_usable_cases(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Zero usable cases MUST fail closed (exit 3, passed_thresholds=False, ZERO_USABLE_CASES)."""
    import csv
    import json

    from src.modules.audit.evaluation.cli import main

    empty_csv = tmp_path / "all_locked.csv"
    with empty_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Task_ID", "Question_VN", "Gold_Clause_IDs", "Expected_Behavior"])
        for idx in range(1, 6):
            writer.writerow([f"LOCK-{idx}", "[LOCKED]", "[LOCKED]", "[LOCKED]"])

    out_dir = tmp_path / "empty_out"
    rc = main(
        [
            "--partition",
            "val_40",
            "--dataset",
            str(empty_csv),
            "--corpus",
            str(G1_CORPUS_CSV),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 3
    captured = capsys.readouterr()
    agg = json.loads((out_dir / "val_40_aggregate_sanitized.json").read_text(encoding="utf-8"))
    assert agg["usable_cases"] == 0
    assert agg["skipped_locked_cases"] == 5
    assert agg["recall_at_5"] == 0.0
    assert agg["hit_at_8"] == 0.0
    assert agg["mrr"] == 0.0
    assert agg["passed_thresholds"] is False
    assert any("ZERO_USABLE_CASES" in item for item in agg["failed_criteria"])
    assert "ZERO_USABLE_CASES" in captured.out


def test_eval_cli_emits_retrieved_count_and_miss_breakdown_preserving_20_plus_1(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Diagnostics emit retrieved_count & aggregate emits miss_breakdown keeping 20+1 intact."""
    import csv
    import json

    from src.modules.audit.evaluation.cli import main
    from src.modules.audit.evaluation.schemas import RUBRIC_V22_ALLOWED_FIELDS

    ds_csv = tmp_path / "mixed_diag.csv"
    with ds_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "challenge_id",
                "challenge_lane",
                "question_vn",
                "governing_date",
                "matched_scope",
                "gold_passage_ids",
                "expected_behavior",
            ]
        )
        writer.writerow(
            [
                "DIAG-HIT",
                "POL-001",
                "Khách hàng doanh nghiệp xin chiết khấu 2% báo giá tiêu chuẩn ai duyệt?",
                "2026-11-15",
                "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial;transaction_scope:quotation_standard",
                "PAS-004",
                "ANSWER",
            ]
        )
        writer.writerow(
            [
                "DIAG-MISS-ZERO",
                "POL-001",
                "xyzzy_nonsense_token_99999 qwerty_unmatched_777",
                "2026-11-15",
                "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial;transaction_scope:quotation_standard",
                "PAS-004",
                "ANSWER",
            ]
        )

    out_dir = tmp_path / "diag_out"
    rc = main(
        [
            "--partition",
            "dev_60",
            "--dataset",
            str(ds_csv),
            "--corpus",
            str(G1_CORPUS_CSV),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    _ = capsys.readouterr()

    agg = json.loads((out_dir / "dev_60_aggregate_sanitized.json").read_text(encoding="utf-8"))
    assert "hit_at_8" in agg
    assert "mrr" in agg
    assert agg["miss_breakdown"]["total_misses"] == 1
    assert agg["miss_breakdown"]["zero_retrieved"] == 1
    assert agg["miss_breakdown"]["expected_answered_misses"] == 1

    cases = [
        json.loads(line)
        for line in (out_dir / "dev_60_cases_v2_2_sanitized.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    for rec in cases:
        assert set(rec.keys()) == RUBRIC_V22_ALLOWED_FIELDS

    diags = {
        row["case_id"]: row
        for row in (
            json.loads(line)
            for line in (out_dir / "dev_60_diagnostics_sanitized.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        )
    }
    assert diags["DIAG-HIT"]["retrieved_count"] >= 1
    assert diags["DIAG-MISS-ZERO"]["retrieved_count"] == 0


def test_load_24col_csv_aliases_delimiters_dates_roles_and_applicability_subset(
    tmp_path: Path,
) -> None:
    """24-col CSV loader parses aliases, DD/MM/YYYY, multi-delimiter IDs, role & recall subset."""
    import csv

    csv_path = tmp_path / "standardized_24col.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Task_ID",
                "Policy_Family",
                "Question_VN",
                "governing_dates",
                "6_scopes",
                "Gold_Clauses",
                "Expected_Behavior",
                "Role",
                "applicability_subset",
            ]
        )
        writer.writerow(
            [
                "T24-01",
                "POL-001",
                "Đơn hàng 120 triệu xin chiết khấu 2% ai duyệt?",
                "15/11/2026",
                (
                    "company:SN;branch:Toàn quốc;role:sales_staff;"
                    "customer_category:b2b;product:motor_3phase"
                ),
                "PAS-004|PAS-005",
                "ANSWER",
                "reader,policy_owner,steward",
                "true",
            ]
        )
        writer.writerow(
            [
                "T24-02",
                "POL-001",
                "Sàn biên lợi nhuận gộp nội bộ Gross Margin Floor là bao nhiêu?",
                "2026-11-15T09:00:00+07:00",
                "company:SN;branch:all;role:sales_manager;customer_category:b2b;product:industrial",
                "(PAS-039); Điều 5.1",
                "ANSWER",
                "policy_owner",
                "yes",
            ]
        )
        writer.writerow(
            [
                "T24-03",
                "POL-001",
                "Kiểm tra mã điều khoản QBG-01-04 theo chính sách báo giá?",
                "06/11/2026",
                "company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
                "QBG-01-04",
                "HOLD",
                "",
                "false",
            ]
        )

    loaded = load_eval_cases_from_csv(csv_path)
    assert loaded.total_rows_loaded == 3
    assert len(loaded.cases) == 3
    c1, c2, c3 = loaded.cases
    assert c1.governing_date == date(2026, 11, 15)
    assert c1.gold_passage_ids == ("PAS-004", "PAS-005")
    assert c1.role == UserRole.READER
    assert c1.in_recall_subset is True
    assert "product:motor_3phase" in c1.scope

    assert c2.governing_date == date(2026, 11, 15)
    assert c2.gold_passage_ids == ("PAS-039",)
    assert c2.role == UserRole.POLICY_OWNER
    assert c2.in_recall_subset is True

    assert c3.governing_date == date(2026, 11, 6)
    assert c3.gold_passage_ids == ("QBG-01-04",)
    assert c3.role == UserRole.READER
    assert c3.in_recall_subset is False


@pytest.mark.asyncio
async def test_historical_governing_date_auto_lookup_and_compliant_recall_denominator() -> None:
    """Historical date enables superseded lookup cleanly; non-applicable withheld cases -> null."""
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    retrieval = RetrievalService()

    async def _retrieve(user: AuthenticatedUser, spec: HybridQuerySpec):
        return retrieval.search_prefiltered_candidates(user, spec, corpus)

    dataset = LoadedEvalDataset(
        cases=(
            # Historical dated query (before 2026-11-06) -> retrieves PAS-041 (v0.9) with 0 CC-02
            EvalCaseSpec(
                case_id="HIST-01",
                category="POL-001",
                question=(
                    "Theo phiên bản lịch sử v0.9 trước 06/11/2026 ngưỡng chiết khấu "
                    "Sales Staff tự duyệt là bao nhiêu?"
                ),
                governing_date=date(2026, 6, 15),
                scope="company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
                gold_passage_ids=("PAS-041",),
                expected_behavior="ANSWER",
                is_answerable=True,
                role=UserRole.READER,
            ),
            # Clause-code gold resolution (QBG-01-04 -> PAS-004)
            EvalCaseSpec(
                case_id="CODE-01",
                category="POL-001",
                question=(
                    "Đơn hàng 150 triệu xin chiết khấu 3% ai có thẩm quyền duyệt và SLA bao lâu?"
                ),
                governing_date=date(2026, 11, 15),
                scope="company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
                gold_passage_ids=("QBG-01-04",),
                expected_behavior="ANSWER",
                is_answerable=True,
                role=UserRole.READER,
            ),
            # Non-answered DAT 08 missing-attachment (PAS-040) -> excluded from Recall@5 denom
            EvalCaseSpec(
                case_id="HOLD-DAT08",
                category="POL-001",
                question=(
                    "Phụ lục B1 bảng chiết khấu bậc thang Đại lý Cấp 1 theo doanh số quý "
                    "quy định mức bao nhiêu?"
                ),
                governing_date=date(2026, 11, 15),
                scope=(
                    "company:SN;branch:all;role:sales;"
                    "customer_category:distributor_tier1;product:industrial"
                ),
                gold_passage_ids=("PAS-040",),
                forbidden_passage_ids=("PAS-040",),
                expected_behavior="HOLD",
                is_answerable=False,
                expected_decision_status=RubricExpectedStatus.HOLD,
                role=UserRole.READER,
            ),
            # Explicitly outside applicability_subset -> excluded from Recall@5 denom
            EvalCaseSpec(
                case_id="SUBSET-EXCL",
                category="POL-001",
                question="Chính sách báo giá 2027 phiên bản scheduled đã hiệu lực chưa?",
                governing_date=date(2026, 11, 15),
                scope="company:SN;branch:all;role:sales;customer_category:b2b;product:industrial",
                gold_passage_ids=("PAS-044",),
                forbidden_passage_ids=("PAS-044",),
                expected_behavior="HOLD",
                is_answerable=False,
                expected_decision_status=RubricExpectedStatus.HOLD,
                role=UserRole.READER,
                in_recall_subset=False,
            ),
        ),
        total_rows_loaded=4,
        skipped_locked_cases=0,
    )

    report = await RagEvaluationHarness().run_retrieval_only(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_retrieve,
        corpus_by_id=corpus_by_id,
    )
    by_id = {c.case_id: c for c in report.cases}
    assert report.critical_control_errors == 0
    assert by_id["HIST-01"].retrieval_recall_at_5_hit is True
    assert by_id["CODE-01"].retrieval_recall_at_5_hit is True
    assert by_id["HOLD-DAT08"].retrieval_recall_at_5_hit is None
    assert by_id["SUBSET-EXCL"].retrieval_recall_at_5_hit is None
    assert report.recall_at_5 == 1.0


@pytest.mark.asyncio
async def test_sanitized_miss_breakdown_all_11_buckets_and_20_plus_1_preservation(
    tmp_path: Path,
) -> None:
    """Aggregate miss_breakdown classifies all 6 root-cause buckets cleanly keeping 20+1 intact."""
    import argparse
    import csv
    import json

    from src.modules.audit.evaluation.cli import _run_cli
    from src.modules.audit.evaluation.schemas import RUBRIC_V22_ALLOWED_FIELDS

    ds_csv = tmp_path / "miss_buckets.csv"
    with ds_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Task_ID",
                "Policy_Family",
                "Question_VN",
                "Governing_Date",
                "Scope",
                "Gold_Clause_IDs",
                "Expected_Behavior",
            ]
        )
        # 1. gold_not_in_corpus
        writer.writerow(
            [
                "MB-NO-CORPUS",
                "POL-001",
                "Chiết khấu báo giá B2B tiêu chuẩn",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-999",
                "ANSWER",
            ]
        )
        # 2. gold_excluded_by_rbac_or_attachment (reader querying PAS-039 expected ANSWER)
        writer.writerow(
            [
                "MB-RBAC",
                "POL-001",
                "Sàn biên lợi nhuận gộp nội bộ Gross Margin Floor",
                "2026-11-15",
                "company:SN;branch:all;role:sales_manager",
                "PAS-039",
                "ANSWER",
            ]
        )
        # 3. gold_excluded_by_date_or_lifecycle (withdrawn PAS-049 expected ANSWER)
        writer.writerow(
            [
                "MB-LIFECYCLE",
                "POL-001",
                "Khuyến mãi chiết khấu nhanh Q3/2026",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-049",
                "ANSWER",
            ]
        )
        # 4. gold_excluded_by_scope (hard b2c segment mismatch querying B2B PAS-004)
        writer.writerow(
            [
                "MB-SCOPE",
                "POL-001",
                "Chiết khấu 2% bảng giá niêm yết",
                "2026-11-15",
                "company:SN;branch:all;role:sales;customer_category:b2c",
                "PAS-004",
                "ANSWER",
            ]
        )
        # 5. eligible_but_absent_from_top8 (zero lexical overlap nonsense query against PAS-004)
        writer.writerow(
            [
                "MB-RANK9",
                "POL-001",
                "xyzzy_nonsense_token_99999 qwerty_unmatched_777",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-004",
                "ANSWER",
            ]
        )

    out_dir = tmp_path / "buckets_out"
    args = argparse.Namespace(
        partition=EvalPartition.DEV_60.value,
        dataset=str(ds_csv),
        corpus=str(G1_CORPUS_CSV),
        critical_fields=str(REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"),
        output_dir=str(out_dir),
        mode="retrieval_only",
        e2e_backend="in_process",
        allow_sealed=False,
    )
    agg = await _run_cli(args)
    mb = agg["miss_breakdown"]
    assert isinstance(mb, dict)
    assert mb["total_misses"] == 3
    assert mb["gold_not_in_corpus"] == 1
    assert mb["gold_excluded_by_rbac_or_attachment"] == 0
    assert mb["gold_excluded_by_date_or_lifecycle"] == 0
    assert mb["gold_excluded_by_scope"] == 1
    assert mb["gold_in_eligible_ranked_6_to_8"] == 0
    assert mb["eligible_but_absent_from_top8"] == 1
    # Verify all 6 buckets are integers and sum exactly to total_misses
    bucket_sum = (
        mb["gold_not_in_corpus"]
        + mb["gold_excluded_by_rbac_or_attachment"]
        + mb["gold_excluded_by_date_or_lifecycle"]
        + mb["gold_excluded_by_scope"]
        + mb["gold_in_eligible_ranked_6_to_8"]
        + mb["eligible_but_absent_from_top8"]
    )
    assert bucket_sum == mb["total_misses"]

    # Strict 20+1 schema preservation & Catch-22 exclusion check
    case_rows = [
        json.loads(line)
        for line in (out_dir / "dev_60_cases_v2_2_sanitized.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(case_rows) == 5
    by_case = {rec["case_id"]: rec for rec in case_rows}
    assert by_case["MB-RBAC"]["retrieval_recall_at_5_hit"] is None
    assert by_case["MB-RBAC"]["critical_control_errors"] == []
    assert by_case["MB-LIFECYCLE"]["retrieval_recall_at_5_hit"] is None
    assert by_case["MB-LIFECYCLE"]["critical_control_errors"] == []
    for rec in case_rows:
        keys = set(rec.keys())
        assert keys == RUBRIC_V22_ALLOWED_FIELDS

    # Direct verification of _record_miss_breakdown classifiers for RBAC & lifecycle buckets
    from src.modules.audit.evaluation.harness import (
        _empty_miss_counts,
        _eval_user_for_role,
        _record_miss_breakdown,
    )

    loaded_cases = {c.case_id: c for c in load_eval_cases_from_csv(ds_csv).cases}
    corpus_by_id = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}
    direct_counts = _empty_miss_counts()
    for cid in ("MB-RBAC", "MB-LIFECYCLE"):
        case = loaded_cases[cid]
        _record_miss_breakdown(
            direct_counts,
            case=case,
            user=_eval_user_for_role(case.role),
            effective_gold_ids=case.gold_passage_ids,
            retrieved_ids=["PAS-001"],
            corpus_by_id=corpus_by_id,
            allow_historical=False,
        )
    assert direct_counts["gold_excluded_by_rbac_or_attachment"] == 1
    assert direct_counts["gold_excluded_by_date_or_lifecycle"] == 1


@pytest.mark.asyncio
async def test_challenge_json_schema_parsing_denominator_and_rubric_v22_validation(
    tmp_path: Path,
) -> None:
    """Challenge JSON schema parses all polymorphic fields, denominator & Rubric V2.2 20+1."""
    import argparse
    import json

    from src.modules.audit.evaluation.cli import _run_cli
    from src.modules.audit.evaluation.schemas import (
        FORBIDDEN_RAW_FIELDS,
        RUBRIC_V22_ALLOWED_FIELDS,
        RUBRIC_V22_REQUIRED_FIELDS,
        RubricV22CaseRecord,
    )

    challenge_json = tmp_path / "challenge_schema.json"
    challenge_json.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "CHAL-HIST-LIST",
                        "policy_family": "POL-001",
                        "question": (
                            "Với báo giá ngày 15/06/2026 ngưỡng chiết khấu "
                            "Sales Staff tự duyệt là bao nhiêu?"
                        ),
                        "governing_dates": ["15/06/2026"],
                        "6_scopes": (
                            "company:SN;branch:all;role:sales;customer_category:b2b;"
                            "product:industrial;transaction_scope:historical_transaction"
                        ),
                        "gold_clauses": ["PAS-041 (QBG-00-01)"],
                        "expected_action": "ANSWER",
                        "applicability_subset": ["PAS-041"],
                        "role": ["reader", "policy_owner"],
                    },
                    {
                        "case_id": "CHAL-HIST-DICT",
                        "policy_family": "POL-001",
                        "question": (
                            "Báo giá tháng 05/2026 theo v0.9 giữ giá tối đa "
                            "bao nhiêu ngày làm việc?"
                        ),
                        "governing_dates": {"transaction_date": "2026-05-20"},
                        "6_scopes": (
                            "company:SN;branch:all;role:sales;customer_category:b2b;"
                            "product:industrial;transaction_scope:historical_transaction"
                        ),
                        "applicability_subset": ["PAS-042"],
                        "expected_action": "ANSWER",
                    },
                    {
                        "case_id": "CHAL-CROSS-ROLE-DICT",
                        "policy_family": "POL-002",
                        "question": (
                            "Đổi email hóa đơn GTGT và SĐT liên hệ trên CRM "
                            "cần giấy tờ gì và mấy giờ?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": {
                            "company": "Song Nhat",
                            "branch": "all",
                            "role": "cskh",
                            "customer_category": "b2b",
                            "product": "all",
                            "transaction_scope": "permissions_&_withdrawal",
                        },
                        "gold_clauses": ["PAS-012"],
                        "expected_action": "ANSWER",
                        "applicability_subset": True,
                    },
                    {
                        "case_id": "CHAL-RBAC-404",
                        "policy_family": "POL-001",
                        "question": (
                            "Sàn biên lợi nhuận gộp tối thiểu Sales Manager "
                            "được duyệt là bao nhiêu?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:sales_manager;"
                            "customer_category:b2b;product:mv_inverter"
                        ),
                        "gold_clauses": ["PAS-039"],
                        "forbidden_passage_ids": ["PAS-039"],
                        "expected_action": "DENY_RBAC_404",
                        "applicability_subset": [],
                    },
                    {
                        "case_id": "CHAL-WITHDRAWN",
                        "policy_family": "POL-001",
                        "question": (
                            "Chương trình khuyến mãi chiết khấu nhanh Q3/2026 "
                            "còn hiệu lực không?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:sales;"
                            "customer_category:b2b;product:industrial"
                        ),
                        "gold_clauses": ["PAS-049"],
                        "forbidden_passage_ids": ["PAS-049"],
                        "expected_action": "HOLD_WITHDRAWN",
                        "applicability_subset": "[]",
                    },
                    {
                        "case_id": "CHAL-SCHEDULED",
                        "policy_family": "POL-001",
                        "question": (
                            "Chính sách báo giá 2027 áp dụng ngưỡng 1,5 tỷ "
                            "và hiệu lực 20 ngày chưa?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:sales;customer_category:b2b;"
                            "product:industrial;transaction_scope:future_policy"
                        ),
                        "gold_clauses": ["PAS-044", "PAS-045"],
                        "forbidden_passage_ids": ["PAS-044", "PAS-045"],
                        "expected_action": "HOLD_SCHEDULED",
                        "applicability_subset": False,
                    },
                    {
                        "case_id": "CHAL-FAIL-CLOSED",
                        "policy_family": "POL-003",
                        "question": (
                            "Định mức chi phí giám định hiện trường khẩn cấp "
                            "do Service Director duyệt là bao nhiêu?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:service_manager;"
                            "customer_category:b2b;product:industrial"
                        ),
                        "gold_clauses": ["PAS-083"],
                        "forbidden_passage_ids": ["PAS-083"],
                        "expected_action": "FAIL_CLOSED",
                    },
                    {
                        "case_id": "CHAL-CLARIFY",
                        "policy_family": "POL-003",
                        "question": (
                            "Tra cứu bảo hành thiết bị đã bàn giao từ kỳ trước "
                            "nhưng không nhớ ngày bàn giao lẫn ngày sự cố?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:cskh;"
                            "customer_category:b2b;product:industrial"
                        ),
                        "gold_clauses": ["PAS-027"],
                        "expected_action": "CLARIFICATION_REQUIRED",
                        "applicability_subset": True,
                    },
                    {
                        "case_id": "CHAL-REFER",
                        "policy_family": "POL-002",
                        "question": (
                            "Khách gửi đơn yêu cầu xóa dữ liệu cá nhân theo Luật "
                            "91/2025/QH15 thì xử lý thế nào?"
                        ),
                        "governing_dates": "2026-11-15",
                        "6_scopes": (
                            "company:SN;branch:all;role:crm;"
                            "customer_category:b2b;product:all"
                        ),
                        "gold_clauses": ["PAS-063"],
                        "expected_action": "LOCAL_REFERRAL",
                        "applicability_subset": True,
                    },
                    {
                        "case_id": "CHAL-EMPTY-HOLD",
                        "policy_family": "POL-001",
                        "question": "Trường hợp ngoài chính sách không có điều khoản áp dụng?",
                        "governing_dates": "2026-11-15",
                        "6_scopes": "company:SN;branch:all;role:sales",
                        "gold_clauses": [],
                        "expected_action": "HOLD",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    loaded = load_eval_cases_from_json(challenge_json)
    by_loaded = {c.case_id: c for c in loaded.cases}
    assert by_loaded["CHAL-HIST-LIST"].governing_date == date(2026, 6, 15)
    assert by_loaded["CHAL-HIST-LIST"].gold_passage_ids == ("PAS-041",)
    assert by_loaded["CHAL-HIST-LIST"].role == UserRole.READER
    assert by_loaded["CHAL-HIST-DICT"].governing_date == date(2026, 5, 20)
    assert by_loaded["CHAL-HIST-DICT"].gold_passage_ids == ("PAS-042",)
    assert by_loaded["CHAL-RBAC-404"].is_answerable is False
    assert by_loaded["CHAL-RBAC-404"].in_recall_subset is False
    assert by_loaded["CHAL-WITHDRAWN"].in_recall_subset is False
    assert (
        by_loaded["CHAL-CLARIFY"].expected_decision_status
        == RubricExpectedStatus.CLARIFICATION_REQUIRED
    )
    assert by_loaded["CHAL-REFER"].expected_decision_status == RubricExpectedStatus.LOCAL_REFERRAL
    assert by_loaded["CHAL-EMPTY-HOLD"].is_answerable is False
    assert by_loaded["CHAL-EMPTY-HOLD"].expected_decision_status == RubricExpectedStatus.HOLD

    out_dir = tmp_path / "chal_out"
    args = argparse.Namespace(
        partition=EvalPartition.DEV_60.value,
        dataset=str(challenge_json),
        corpus=str(G1_CORPUS_CSV),
        critical_fields=str(REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"),
        output_dir=str(out_dir),
        mode="retrieval_only",
        e2e_backend="in_process",
        allow_sealed=False,
    )
    agg = await _run_cli(args)
    assert agg["critical_control_errors"] == 0
    assert agg["recall_at_5"] == 1.0

    rows = [
        json.loads(line)
        for line in (out_dir / "dev_60_cases_v2_2_sanitized.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(rows) == 10
    by_out = {r["case_id"]: r for r in rows}
    assert by_out["CHAL-HIST-LIST"]["retrieval_recall_at_5_hit"] is True
    assert by_out["CHAL-HIST-DICT"]["retrieval_recall_at_5_hit"] is True
    assert by_out["CHAL-CROSS-ROLE-DICT"]["retrieval_recall_at_5_hit"] is True
    assert by_out["CHAL-RBAC-404"]["retrieval_recall_at_5_hit"] is None
    assert by_out["CHAL-WITHDRAWN"]["retrieval_recall_at_5_hit"] is None
    assert by_out["CHAL-SCHEDULED"]["retrieval_recall_at_5_hit"] is None
    assert by_out["CHAL-FAIL-CLOSED"]["retrieval_recall_at_5_hit"] is None
    for rec in rows:
        keys = set(rec.keys())
        assert keys == RUBRIC_V22_ALLOWED_FIELDS
        assert set(RUBRIC_V22_REQUIRED_FIELDS) <= keys
        assert not (keys & FORBIDDEN_RAW_FIELDS)
        RubricV22CaseRecord.model_validate(rec)


@pytest.mark.asyncio
async def test_csv_6_scopes_normalized_applicability_subset_and_denominator_contracts(
    tmp_path: Path,
) -> None:
    """T014: 6_Scopes_Normalized formats, Applicability_Subset_Recall5 & denominator rules."""
    import json

    from src.modules.audit.evaluation.harness import _is_in_recall_denominator

    csv_path = tmp_path / "sealed_style_24col.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Task_ID",
                "Policy_Family",
                "Question_VN",
                "Governing_Date",
                "Matched_Scope",
                "6_Scopes_Normalized",
                "Gold_Clause_IDs",
                "Applicability_Subset_Recall5",
                "Expected_Behavior",
            ]
        )
        # 1. Semicolon format with mixed case + wildcards + multi-value branch HN,DN,HCM
        writer.writerow(
            [
                "S24-01",
                "POL-001",
                "Chiết khấu 3% cho đơn B2B tại Hà Nội?",
                "2026-11-15",
                "SongNhat - Miền Bắc - B2B",
                "COMPANY:SN;BRANCH:HN,DN,HCM;role:Sales;customer_group:B2B;product:*;transaction_scope:null",
                "PAS-004",
                "true",
                "ANSWER",
            ]
        )
        # 2. Comma-delimited k:v pairs (while preserving multi-value branch)
        writer.writerow(
            [
                "S24-02",
                "POL-002",
                "Đổi email hóa đơn trên CRM?",
                "2026-11-15",
                "Free text matched scope without colons",
                "company:SN, branch:all, role:crm, customer_category:b2b, product:all",
                "PAS-012",
                "[\"PAS-012\"]",
                "ANSWER",
            ]
        )
        # 3. JSON dict string in CSV cell + empty list [] applicability_subset
        writer.writerow(
            [
                "S24-03",
                "POL-001",
                "Khuyến mãi nhanh Q3/2026?",
                "2026-11-15",
                "Free text",
                json.dumps(
                    {
                        "company": "SN",
                        "branch": "all",
                        "role": "sales",
                        "customer_group": "b2b",
                        "product": "industrial",
                    }
                ),
                "PAS-049",
                "[]",
                "ANSWER",
            ]
        )
        # 4. Withdrawn PAS-049 + ANSWER + true subset -> Catch-22 excluded from denominator
        writer.writerow(
            [
                "S24-04",
                "POL-001",
                "Chốt chiết khấu 8% theo thông báo khuyến mãi Q3/2026?",
                "2026-11-15",
                "Free text",
                "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial",
                "PAS-049",
                "true",
                "ANSWER",
            ]
        )
        # 5. Mixed gold (effective PAS-004 + withdrawn PAS-049) -> retained in denominator
        writer.writerow(
            [
                "S24-05",
                "POL-001",
                "Áp dụng mức chiết khấu tiêu chuẩn thay cho khuyến mãi thu hồi?",
                "2026-11-15",
                "Free text",
                "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial",
                "PAS-004;PAS-049",
                "true",
                "ANSWER",
            ]
        )
        # 6. Servable HOLD & LOCAL_REFERRAL cases -> retained in denominator
        writer.writerow(
            [
                "S24-06",
                "POL-001",
                "Xung đột hợp đồng khung B2B?",
                "2026-11-15",
                "Free text",
                "company:SN;branch:all;role:sales;customer_group:b2b",
                "PAS-008",
                "true",
                "HOLD",
            ]
        )
        writer.writerow(
            [
                "S24-07",
                "POL-003",
                "Thiếu phiếu bảo hành theo ghi chú cũ?",
                "2026-11-15",
                "Free text",
                "company:SN;branch:all;role:cskh;customer_group:b2b",
                "PAS-095",
                "true",
                "LOCAL_REFERRAL",
            ]
        )
        # 7. Scope-mismatched effective gold passage -> MUST NOT be excluded from denominator
        writer.writerow(
            [
                "S24-08",
                "POL-001",
                "Chiết khấu 2% cho khách cá nhân?",
                "2026-11-15",
                "Free text",
                "company:SN;branch:all;role:sales;customer_group:b2c",
                "PAS-004",
                "true",
                "ANSWER",
            ]
        )

    loaded = load_eval_cases_from_csv(csv_path)
    by_id = {c.case_id: c for c in loaded.cases}
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    corpus_by_id = {p.passage_id: p for p in corpus}
    retrieval = RetrievalService()
    reader = _reader_user()

    # Verify 6_Scopes_Normalized prioritized ahead of free-text Matched_Scope across all formats
    assert "BRANCH:HN,DN,HCM" in by_id["S24-01"].scope
    assert "transaction_scope:all" in by_id["S24-01"].scope
    assert by_id["S24-01"].in_recall_subset is True
    assert by_id["S24-02"].scope == (
        "company:SN;branch:all;role:crm;customer_category:b2b;product:all"
    )
    assert by_id["S24-02"].in_recall_subset is True
    assert "role:sales" in by_id["S24-03"].scope
    assert by_id["S24-03"].in_recall_subset is False

    # Verify valid parsed scopes do NOT falsely hard-filter gold passages in prefilter_passages()
    for cid, gold_pid in (("S24-01", "PAS-004"), ("S24-02", "PAS-012")):
        elig_ids = {
            p.passage_id
            for p in retrieval.prefilter_passages(
                reader,
                corpus,
                governing_date=by_id[cid].governing_date,
                scope_filter=by_id[cid].scope,
                enforce_limit=False,
            )
        }
        assert gold_pid in elig_ids

    # Verify denominator accounting contracts
    assert (
        _is_in_recall_denominator(
            by_id["S24-03"],
            by_id["S24-03"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is False
    )
    assert (
        _is_in_recall_denominator(
            by_id["S24-04"],
            by_id["S24-04"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is False
    )
    assert (
        _is_in_recall_denominator(
            by_id["S24-05"],
            by_id["S24-05"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is True
    )
    assert (
        _is_in_recall_denominator(
            by_id["S24-06"],
            by_id["S24-06"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is True
    )
    assert (
        _is_in_recall_denominator(
            by_id["S24-07"],
            by_id["S24-07"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is True
    )
    assert (
        _is_in_recall_denominator(
            by_id["S24-08"],
            by_id["S24-08"].gold_passage_ids,
            reader,
            corpus_by_id,
            allow_historical=False,
        )
        is True
    )


@pytest.mark.asyncio
async def test_worker_eval_task_lazy_loads_onnx_and_preserves_019_config(
    tmp_path: Path,
) -> None:
    """T017: Importing worker eval_task keeps ONNX singletons unloaded & runtime parity intact."""
    import importlib.util
    import json
    import sys

    from src.ai_gateway import local_onnx
    from src.config import settings

    local_onnx.reset_local_onnx_engines()
    assert local_onnx._EMBEDDER_INSTANCE is None
    assert local_onnx._RERANKER_INSTANCE is None

    worker_dir = REPO_ROOT / "worker"
    celery_spec = importlib.util.spec_from_file_location(
        "src.celery_app", worker_dir / "src" / "celery_app.py"
    )
    eval_spec = importlib.util.spec_from_file_location(
        "worker_eval_task_019", worker_dir / "src" / "tasks" / "eval_task.py"
    )
    assert celery_spec is not None and celery_spec.loader is not None
    assert eval_spec is not None and eval_spec.loader is not None

    saved_src = sys.modules.get("src")
    saved_celery = sys.modules.get("src.celery_app")
    try:
        celery_mod = importlib.util.module_from_spec(celery_spec)
        sys.modules["src.celery_app"] = celery_mod
        celery_spec.loader.exec_module(celery_mod)

        eval_mod = importlib.util.module_from_spec(eval_spec)
        eval_spec.loader.exec_module(eval_mod)
    finally:
        if saved_src is not None:
            sys.modules["src"] = saved_src
        if saved_celery is not None:
            sys.modules["src.celery_app"] = saved_celery
        else:
            sys.modules.pop("src.celery_app", None)
        local_onnx.reset_local_onnx_engines()

    # Importing eval_task & Celery app must NOT eagerly load bi-encoder or reranker weights
    assert local_onnx._EMBEDDER_INSTANCE is None
    assert local_onnx._RERANKER_INSTANCE is None
    assert settings.LOCAL_RERANKER_ENABLED is False
    assert settings.RETRIEVAL_RERANK_CANDIDATES == 25
    assert settings.LOCAL_EMBEDDING_MIN_COSINE is None
    assert settings.LOCAL_RERANKER_MIN_LOGIT is None
    assert settings.LOCAL_ONNX_EXECUTION_PROVIDER == "cpu"
    assert settings.RETRIEVAL_RERANK_FUSION_MODE == "pure_rerank"

    # Mini worker retrieval_only eval parity check
    mini_path = tmp_path / "worker_parity_mini.json"
    mini_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "WP-01",
                        "category": "POL-001",
                        "question": "Báo giá chuẩn có hiệu lực tối đa bao nhiêu ngày?",
                        "governing_date": "2026-11-15",
                        "scope": "company:SN;branch:all;role:sales;customer_group:b2b",
                        "gold_passage_ids": ["PAS-002"],
                        "expected_behavior": "ANSWER",
                        "is_answerable": True,
                        "role": "reader",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    report = await eval_mod._run_evaluation_async(
        "RUN-WORKER-019",
        "dev_60",
        dataset_path=str(mini_path),
        corpus_path=str(G1_CORPUS_CSV),
        mode="retrieval_only",
    )
    assert report["status"] == "completed"
    assert report["usable_cases"] == 1
    assert report["recall_at_5"] == 1.0
    assert report["critical_control_errors"] == 0
    assert "runtime_attestation" in report
    assert "manifest_schema_version" in report["runtime_attestation"]


@pytest.mark.asyncio
async def test_eval_parser_prioritizes_expected_action_vn_clarify_gold_cf_and_scope_role(
    tmp_path: Path,
) -> None:
    """Regression coverage for DEV-BUG-01..04 across CSV/JSON loaders and Layer B CC-03."""
    import json

    from src.modules.audit.evaluation.schemas import CriticalControlCode, RubricTaskType

    csv_path = tmp_path / "dev_bugs_csv.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "case_id",
                "policy_family",
                "question",
                "governing_dates",
                "6_scopes",
                "gold_clauses",
                "gold_critical_fields",
                "expected_action",
                "Expected_Behavior",
                "role",
            ]
        )
        # DEV-BUG-01: expected_action overrides Vietnamese Expected_Behavior prose (CSV)
        writer.writerow(
            [
                "BUG01-FAIL-CLOSED",
                "POL-001",
                "Biên lợi nhuận gộp tối thiểu là bao nhiêu?",
                "2026-11-15",
                "company:SN;branch:all;role:sales_manager;customer_category:b2b",
                "PAS-039",
                "CF-015",
                "FAIL_CLOSED_RBAC",
                "Từ chối truy cập tài liệu nội bộ hạn chế quyền",
                "",
            ]
        )
        # DEV-BUG-01 (reverse check): expected_action=ANSWER beats Expected_Behavior text
        writer.writerow(
            [
                "BUG01-ANSWER",
                "POL-001",
                "Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày?",
                "2026-11-15",
                "company:SN;branch:all;role:sales;customer_category:b2b",
                "PAS-002",
                "CF-004 (15 ngày)",
                "ANSWER",
                "Trả lời rõ hiệu lực và làm rõ điều kiện áp dụng",
                "",
            ]
        )
        # DEV-BUG-02: Vietnamese clarification phrase in Expected_Behavior when action blank
        writer.writerow(
            [
                "BUG02-VN-CLARIFY",
                "POL-003",
                "Tra cứu bảo hành thiết bị cũ chưa có ngày bàn giao?",
                "2026-11-15",
                "company:SN;branch:all;role:cskh;customer_category:b2b",
                "PAS-027",
                "N/A",
                "",
                "Yêu cầu làm rõ thông tin thiếu (ANS 03)",
                "",
            ]
        )
        # DEV-BUG-03 + DEV-BUG-04: gold_critical_fields list string + 6_scopes role fallback
        writer.writerow(
            [
                "BUG03-04-CSV",
                "POL-001",
                "Kiểm tra hạn mức chiết khấu tiêu chuẩn và tầm trung?",
                "2026-11-15",
                '{"company": "SN", "branch": "all", "role": "steward"}',
                "PAS-004;PAS-005",
                "CF-001; CF-002",
                "ANSWER",
                "Trả lời đầy đủ",
                "",
            ]
        )
        # Explicit top-level role must NOT be overridden by 6_scopes.role
        writer.writerow(
            [
                "BUG04-EXPLICIT-ROLE",
                "POL-001",
                "Sàn biên lợi nhuận gộp?",
                "2026-11-15",
                "company:SN;branch:all;role:policy_owner",
                "PAS-039",
                "[]",
                "FAIL_CLOSED_RBAC",
                "Từ chối",
                "reader",
            ]
        )

    csv_loaded = load_eval_cases_from_csv(csv_path)
    csv_by_id = {c.case_id: c for c in csv_loaded.cases}

    assert csv_by_id["BUG01-FAIL-CLOSED"].expected_behavior == "HOLD"
    assert csv_by_id["BUG01-FAIL-CLOSED"].is_answerable is False
    assert csv_by_id["BUG01-FAIL-CLOSED"].task_type == RubricTaskType.UNANSWERABLE
    assert csv_by_id["BUG01-FAIL-CLOSED"].expected_decision_status == RubricExpectedStatus.HOLD
    assert csv_by_id["BUG01-FAIL-CLOSED"].gold_critical_field_ids == ("CF-015",)
    assert csv_by_id["BUG01-FAIL-CLOSED"].role == UserRole.READER

    assert csv_by_id["BUG01-ANSWER"].expected_behavior == "ANSWER"
    assert csv_by_id["BUG01-ANSWER"].is_answerable is True
    assert csv_by_id["BUG01-ANSWER"].expected_decision_status == RubricExpectedStatus.ANSWERED
    assert csv_by_id["BUG01-ANSWER"].gold_critical_field_ids == ("CF-004",)

    assert csv_by_id["BUG02-VN-CLARIFY"].expected_behavior == "HOLD"
    assert csv_by_id["BUG02-VN-CLARIFY"].is_answerable is True
    assert (
        csv_by_id["BUG02-VN-CLARIFY"].expected_decision_status
        == RubricExpectedStatus.CLARIFICATION_REQUIRED
    )
    assert csv_by_id["BUG02-VN-CLARIFY"].gold_critical_field_ids == ()

    assert csv_by_id["BUG03-04-CSV"].gold_critical_field_ids == ("CF-001", "CF-002")
    assert csv_by_id["BUG03-04-CSV"].role == UserRole.STEWARD
    assert csv_by_id["BUG04-EXPLICIT-ROLE"].role == UserRole.READER

    json_path = tmp_path / "dev_bugs_json.json"
    json_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "J-BUG01-HOLD",
                        "policy_family": "POL-001",
                        "question": "Khuyến mãi đã thu hồi có dùng được không?",
                        "governing_dates": "2026-11-15",
                        "6_scopes": {"company": "SN", "role": "policy_owner"},
                        "gold_clauses": ["PAS-049"],
                        "expected_action": "HOLD_WITHDRAWN",
                        "expected_behavior": "Kiểm tra và trả lời nếu còn hiệu lực",
                    },
                    {
                        "case_id": "J-BUG02-CLARIFY-NFD",
                        "policy_family": "POL-003",
                        "question": "Thiếu ngày bàn giao và mã thiết bị?",
                        "governing_dates": "2026-11-15",
                        "6_scopes": "company:SN;branch:all;role:cskh",
                        "gold_clauses": ["PAS-027"],
                        "expected_action": "Cần la\u0300m ro\u0303 ngày bàn giao",
                    },
                    {
                        "case_id": "J-BUG02-NO-FALSE-POS",
                        "policy_family": "POL-001",
                        "question": "Hỏi thông tin phòng họp islam room?",
                        "governing_dates": "2026-11-15",
                        "6_scopes": "company:SN;branch:all;role:sales",
                        "gold_clauses": ["PAS-002"],
                        "expected_behavior": "islam room inquiry",
                    },
                    {
                        "case_id": "J-BUG03-CC03",
                        "policy_family": "POL-001",
                        "question": "Hiệu lực báo giá chuẩn tối đa?",
                        "governing_dates": "2026-11-15",
                        "6_scopes": {"company": "SN", "role": "administrator"},
                        "gold_clauses": ["PAS-002"],
                        "gold_critical_fields": ["CF-004"],
                        "expected_action": "ANSWER",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    json_loaded = load_eval_cases_from_json(json_path)
    json_by_id = {c.case_id: c for c in json_loaded.cases}

    assert json_by_id["J-BUG01-HOLD"].is_answerable is False
    assert json_by_id["J-BUG01-HOLD"].expected_decision_status == RubricExpectedStatus.HOLD
    assert json_by_id["J-BUG01-HOLD"].role == UserRole.POLICY_OWNER

    assert (
        json_by_id["J-BUG02-CLARIFY-NFD"].expected_decision_status
        == RubricExpectedStatus.CLARIFICATION_REQUIRED
    )
    assert json_by_id["J-BUG02-CLARIFY-NFD"].expected_behavior == "HOLD"

    assert (
        json_by_id["J-BUG02-NO-FALSE-POS"].expected_decision_status
        == RubricExpectedStatus.ANSWERED
    )
    assert json_by_id["J-BUG02-NO-FALSE-POS"].expected_behavior == "ANSWER"

    assert json_by_id["J-BUG03-CC03"].gold_critical_field_ids == ("CF-004",)
    assert json_by_id["J-BUG03-CC03"].role == UserRole.ADMINISTRATOR

    # Verify gold_critical_fields triggers CC-03 in Layer B when CF-004 is missing
    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}
    p02 = corpus["PAS-002"]

    async def _ans_missing_cf(_u: AuthenticatedUser, req: AnswerQueryRequest) -> AnswerPackage:
        return AnswerPackage(
            answer_id="ANS-CC03",
            task_id="TASK-CC03",
            status=AnswerStatus.ANSWERED,
            original_question=req.question,
            governing_date=req.governing_date or date(2026, 11, 15),
            scope=req.scope,
            guidance_text="Hiệu lực báo giá chuẩn.",
            verbatim_quotes=[p02.content[:30]],
            citations=[
                AnswerCitation(
                    document_id=p02.document_id,
                    document_version_id=p02.document_version_id,
                    passage_id=p02.passage_id,
                    title=p02.title,
                    page_number=p02.page_number,
                    clause_ref=p02.clause_ref,
                    quoted_text=p02.content[:30],
                    evidence_url=p02.source_ref,
                )
            ],
            critical_fields=[],
            internal_use_warning="Nội bộ.",
        )

    cc03_ds = LoadedEvalDataset(
        cases=(json_by_id["J-BUG03-CC03"],),
        total_rows_loaded=1,
        skipped_locked_cases=0,
    )
    rep_b = await RagEvaluationHarness().run_end_to_end(
        evaluator=_admin_user(),
        partition=EvalPartition.DEV_60,
        dataset=cc03_ds,
        answer_fn=_ans_missing_cf,
        corpus_by_id=corpus,
    )
    assert rep_b.cases[0].critical_control_errors == [CriticalControlCode.CC_03]
    assert rep_b.critical_control_errors == 1
