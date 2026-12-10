"""Celery offline evaluation task isolating Chinese Wall partitions (RFP Section 8)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import structlog

from src.celery_app import app

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
logger = structlog.get_logger(__name__)
_DEFAULT_DEV_DATASET = Path("data/eval/60_dev_tasks_nonleaking_clean_pii.csv")
_DEFAULT_G1_CORPUS = Path("data/g1/full/Policy_Corpus_G1_Full.csv")


def _resolve_repo_path(relative_or_abs: str | Path) -> Path:
    candidate = Path(relative_or_abs)
    if candidate.is_file():
        return candidate
    repo_root = Path(__file__).resolve().parents[3]
    anchored = repo_root / candidate
    if anchored.is_file():
        return anchored
    return candidate


async def _run_evaluation_async(
    run_id: str,
    partition: str,
    *,
    dataset_path: str | None = None,
    corpus_path: str | None = None,
    mode: str = "retrieval_only",
    allow_sealed: bool = False,
) -> dict[str, object]:
    """Execute independent two-layer evaluation respecting Chinese Wall isolation."""
    from src.modules.audit.evaluation.harness import (
        RagEvaluationHarness,
        load_corpus_passages_csv,
        load_eval_cases_from_csv,
        load_eval_cases_from_json,
    )
    from src.modules.audit.evaluation.service import EvaluationService
    from src.modules.knowledge.retrieval.service import RetrievalService
    from src.shared.auth import AuthenticatedUser
    from src.shared.enums import EvalPartition, ReleaseGate, UserRole

    eval_partition = EvalPartition(partition)
    if eval_partition == EvalPartition.SEALED_100 and not allow_sealed:
        raise PermissionError(
            "CHINESE_WALL_BLOCKED: sealed_100 requires authorized independent evaluator execution."
        )

    role = UserRole.INDEPENDENT_EVALUATOR if allow_sealed else UserRole.ADMINISTRATOR
    evaluator = AuthenticatedUser(
        user_id="worker-eval",
        email="eval-worker@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset({"reader", role.value}),
    )

    resolved_dataset = _resolve_repo_path(dataset_path or _DEFAULT_DEV_DATASET)
    resolved_corpus = _resolve_repo_path(corpus_path or _DEFAULT_G1_CORPUS)
    dataset = (
        load_eval_cases_from_json(resolved_dataset)
        if resolved_dataset.suffix.lower() == ".json"
        else load_eval_cases_from_csv(resolved_dataset)
    )
    corpus = load_corpus_passages_csv(resolved_corpus)

    retrieval = RetrievalService()

    async def _retrieve(user: AuthenticatedUser, spec):  # type: ignore[no-untyped-def]
        return retrieval.search_prefiltered_candidates(user, spec, corpus)

    harness = RagEvaluationHarness()
    report = await harness.run_retrieval_only(
        evaluator=evaluator,
        partition=eval_partition,
        dataset=dataset,
        retrieval_fn=_retrieve,
    )
    eval_req = report.to_run_request(release_gate=ReleaseGate.G2)
    failures = EvaluationService().check_section8_thresholds(eval_req)
    return {
        "run_id": run_id,
        "partition": eval_partition.value,
        "mode": mode,
        "status": "completed",
        "total_rows_loaded": report.total_rows_loaded,
        "usable_cases": report.usable_cases,
        "skipped_locked_cases": report.skipped_locked_cases,
        "recall_at_5": round(report.recall_at_5, 4),
        "hit_at_8": round(report.hit_at_8, 4),
        "mrr": round(report.mrr, 4),
        "critical_control_errors": report.critical_control_errors,
        "p95_latency_ms": round(report.p95_latency_ms, 2),
        "passed_thresholds": len(failures) == 0,
        "failed_criteria": failures,
        "completed_at_vn": datetime.now(VN_TZ).isoformat(),
    }


@app.task(name="src.tasks.eval_task.run_evaluation")
def run_evaluation(
    run_id: str,
    partition: str,
    dataset_path: str | None = None,
    corpus_path: str | None = None,
    mode: str = "retrieval_only",
    allow_sealed: bool = False,
) -> dict[str, object]:
    """Execute independent batch evaluation for dev_60, val_40, sealed_100, or challenges_80."""
    try:
        return asyncio.run(
            _run_evaluation_async(
                run_id,
                partition,
                dataset_path=dataset_path,
                corpus_path=corpus_path,
                mode=mode,
                allow_sealed=allow_sealed,
            )
        )
    except Exception as exc:
        logger.error(
            "run_evaluation_failed",
            classification="permanent",
            error_type=type(exc).__name__,
            run_id=run_id,
            partition=partition,
            mode=mode,
        )
        raise
