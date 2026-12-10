"""Phase 0 / US1 tests: Two-layer RAG evaluation harness, locked-row skipping & Chinese Wall."""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.modules.answer.schemas import AnswerCitation, AnswerPackage, AnswerQueryRequest
from src.modules.audit.evaluation.harness import (
    RagEvaluationHarness,
    load_corpus_passages_csv,
    load_eval_cases_from_csv,
    load_eval_cases_from_json,
)
from src.modules.audit.evaluation.models import EvaluationCaseResult, EvaluationRun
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

    from src.modules.audit.evaluation.schemas import EvaluationCaseOutcome, SafeDiagnosticCode

    valid = EvaluationCaseOutcome(
        case_id="SYN-001", category="POL-001", detail=SafeDiagnosticCode.OK_ANSWERED
    )
    dumped = valid.model_dump()
    assert len(dumped) == 21 and "adjudication_note" in dumped and dumped["detail"] == "OK_ANSWERED"
    with pytest.raises(ValidationError):
        EvaluationCaseOutcome(case_id="SYN-001", detail="FREE_TEXT_LEAK")  # type: ignore[arg-type]
