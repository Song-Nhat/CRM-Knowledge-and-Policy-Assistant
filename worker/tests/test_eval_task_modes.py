"""Worker tests verifying eval_task retrieval_only vs end_to_end dispatch and Chinese Wall."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.tasks.eval_task import _run_evaluation_async

REPO_ROOT = Path(__file__).resolve().parents[2]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
G1_CF_CSV = REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"
SYNTHETIC_FIXTURE = (
    REPO_ROOT / "backend" / "tests" / "eval" / "fixtures" / "synthetic_edge_cases.json"
)


@pytest.mark.asyncio
async def test_worker_eval_task_dispatches_retrieval_only_and_end_to_end(tmp_path: Path) -> None:
    from src.modules.answer.schemas import AnswerCitation
    from src.modules.audit.evaluation.harness import load_corpus_passages_csv
    from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult

    corpus = {p.passage_id: p for p in load_corpus_passages_csv(G1_CORPUS_CSV)}

    # 1) Chinese Wall: sealed_100 blocked without allow_sealed=True
    with pytest.raises(PermissionError, match="CHINESE_WALL_BLOCKED"):
        await _run_evaluation_async(
            "RUN-SEALED-DENY",
            "sealed_100",
            dataset_path=str(SYNTHETIC_FIXTURE),
            corpus_path=str(G1_CORPUS_CSV),
            mode="retrieval_only",
            allow_sealed=False,
        )

    # 2) Invalid mode raises ValueError
    with pytest.raises(ValueError, match="Unsupported evaluation mode"):
        await _run_evaluation_async(
            "RUN-BAD-MODE",
            "dev_60",
            dataset_path=str(SYNTHETIC_FIXTURE),
            corpus_path=str(G1_CORPUS_CSV),
            mode="invalid_mode",
        )

    # 3) Retrieval-only mode
    res_a = await _run_evaluation_async(
        "RUN-LA",
        "dev_60",
        dataset_path=str(SYNTHETIC_FIXTURE),
        corpus_path=str(G1_CORPUS_CSV),
        mode="retrieval_only",
    )
    assert res_a["evaluation_scope"] == "retrieval_only"
    assert res_a["e2e_thresholds_evaluated"] is False
    assert res_a["rubric_version"] == "RUBRIC-G2-SEALED-V2.2"

    # 4) End-to-end mode using non-sealed mini fixture and stub local LLM
    mini_fixture = tmp_path / "worker_mini.json"
    mini_fixture.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "W-SYN-01",
                        "category": "POL-001",
                        "question": "Hiệu lực báo giá chuẩn tối đa bao nhiêu ngày làm việc?",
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

    class _StubWorkerLLM:
        async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
            pids = re.findall(r'<passage\b[^>]*\bid="([^"]+)"', request.user_prompt_envelope)
            p = corpus[pids[0] if pids else "PAS-002"]
            quote = p.content[:50]
            return LLMGenerationResult(
                guidance_text=f"Theo {p.clause_ref}, hiệu lực báo giá tối đa 15 ngày làm việc.",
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
                input_tokens=80,
                output_tokens=30,
                llm_calls_used=1,
                model_name="stub-worker-llm",
                prompt_version="stub-v1",
            )

    res_b = await _run_evaluation_async(
        "RUN-LB",
        "val_40",
        dataset_path=str(mini_fixture),
        corpus_path=str(G1_CORPUS_CSV),
        critical_fields_path=str(G1_CF_CSV),
        mode="end_to_end",
        llm_generator=_StubWorkerLLM(),
    )
    assert res_b["evaluation_scope"] == "end_to_end"
    assert res_b["e2e_thresholds_evaluated"] is True
    assert res_b["usable_cases"] == 1
    assert res_b["critical_control_errors"] == 0
