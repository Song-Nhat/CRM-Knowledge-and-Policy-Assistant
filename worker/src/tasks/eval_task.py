"""Celery offline evaluation task isolating Chinese Wall partitions (RFP Section 8)."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import structlog

from src.celery_app import app

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
logger = structlog.get_logger(__name__)
_DEFAULT_DEV_DATASET = Path("data/eval/60_dev_tasks_nonleaking_clean_pii.csv")
_DEFAULT_G1_CORPUS = Path("data/g1/full/Policy_Corpus_G1_Full.csv")
_DEFAULT_G1_CRITICAL_FIELDS = Path("data/g1/full/Critical_Fields_G1_Full.csv")
_VALID_MODES: frozenset[str] = frozenset({"retrieval_only", "end_to_end"})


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
    critical_fields_path: str | None = None,
    mode: str = "retrieval_only",
    allow_sealed: bool = False,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    allow_non_local_endpoint: bool = False,
    llm_generator: object | None = None,
) -> dict[str, object]:
    """Execute independent two-layer evaluation respecting Chinese Wall isolation."""
    from src.ai_gateway.gateway import DEFAULT_OPENAI_BASE_URL, OpenAICompatibleGateway
    from src.ai_gateway.local_onnx import effective_min_cosine, effective_min_logit
    from src.config import settings
    from src.modules.audit.evaluation.cli import (
        _ensure_local_or_private_endpoint,
        build_in_process_answer_runner,
        load_critical_field_audiences_csv,
    )
    from src.modules.audit.evaluation.harness import (
        RagEvaluationHarness,
        load_corpus_passages_csv,
        load_critical_fields_csv,
        load_eval_cases_from_csv,
        load_eval_cases_from_json,
    )
    from src.modules.audit.evaluation.service import EvaluationService
    from src.modules.knowledge.retrieval.service import RetrievalService
    from src.shared.auth import AuthenticatedUser, check_policy_audience
    from src.shared.contracts import LLMGeneratorPort
    from src.shared.enums import EvalPartition, ReleaseGate, UserRole

    normalized_mode = mode.strip().lower()
    if normalized_mode not in _VALID_MODES:
        raise ValueError(f"Unsupported evaluation mode: {mode!r}")
    typed_mode: Literal["retrieval_only", "end_to_end"] = (
        "end_to_end" if normalized_mode == "end_to_end" else "retrieval_only"
    )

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
    corpus_by_id = {p.passage_id: p for p in corpus}

    retrieval = RetrievalService()
    if settings.LOCAL_ONNX_RETRIEVAL_ENABLED and settings.LOCAL_EMBEDDING_PREWARM_ENABLED:
        await asyncio.to_thread(retrieval.prewarm_passages, corpus)

    if typed_mode == "end_to_end":
        resolved_cf = _resolve_repo_path(critical_fields_path or _DEFAULT_G1_CRITICAL_FIELDS)
        critical_fields = load_critical_fields_csv(resolved_cf) if resolved_cf.is_file() else []
        cf_audiences: dict[str, tuple[str, ...]] = (
            load_critical_field_audiences_csv(resolved_cf) if resolved_cf.is_file() else {}
        )
    else:
        critical_fields = []
        cf_audiences = {}

    async def _retrieve(
        user: AuthenticatedUser,
        spec,
        *,
        trace_sink: dict[str, object] | None = None,
    ):  # type: ignore[no-untyped-def]
        if typed_mode == "end_to_end":
            vis_cfs = [
                cf
                for cf in critical_fields
                if check_policy_audience(
                    user, list(cf_audiences.get(cf.field_id, ("reader",)))
                )
            ]
            return await asyncio.to_thread(
                retrieval.search_prefiltered_candidates,
                user,
                spec,
                corpus,
                critical_fields=vis_cfs or None,
                trace_sink=trace_sink,
            )
        return await asyncio.to_thread(
            retrieval.search_prefiltered_candidates,
            user,
            spec,
            corpus,
            trace_sink=trace_sink,
        )

    harness = RagEvaluationHarness()
    if typed_mode == "end_to_end":
        generator: LLMGeneratorPort
        if llm_generator is not None:
            generator = llm_generator  # type: ignore[assignment]
        else:
            raw_url = (
                llm_base_url
                or settings.LLM_BASE_URL
                or os.getenv("LLM_BASE_URL", "")
                or DEFAULT_OPENAI_BASE_URL
            ).strip()
            safe_url = _ensure_local_or_private_endpoint(
                raw_url, allow_non_local=allow_non_local_endpoint
            )
            generator = OpenAICompatibleGateway(
                base_url=safe_url,
                api_key=settings.LLM_API_KEY,
                model=(llm_model or settings.LLM_MODEL).strip(),
            )
        answer_runner = build_in_process_answer_runner(
            corpus=corpus,
            critical_fields=critical_fields,
            llm_generator=generator,
            cf_audiences=cf_audiences,
        )
        report = await harness.run_end_to_end(
            evaluator=evaluator,
            partition=eval_partition,
            dataset=dataset,
            answer_fn=answer_runner,
            retrieval_fn=_retrieve,
            corpus_by_id=corpus_by_id,
            prompt_version="worker-in-process",
        )
        e2e_evaluated = True
    else:
        report = await harness.run_retrieval_only(
            evaluator=evaluator,
            partition=eval_partition,
            dataset=dataset,
            retrieval_fn=_retrieve,
            corpus_by_id=corpus_by_id,
        )
        e2e_evaluated = False

    if typed_mode == "retrieval_only":
        failures = EvaluationService().check_layer_a_thresholds(
            recall_at_5=report.recall_at_5,
            critical_control_errors=report.critical_control_errors,
            usable_cases=report.usable_cases,
        )
    else:
        eval_req = report.to_run_request(release_gate=ReleaseGate.G2)
        failures = EvaluationService().check_section8_thresholds(eval_req)
        if report.usable_cases == 0:
            failures.insert(
                0, "ZERO_USABLE_CASES: 0 usable evaluation cases were processed."
            )

    def _opt_round(val: float | None) -> float | None:
        return round(val, 4) if val is not None else None

    return {
        "run_id": run_id,
        "rubric_version": "RUBRIC-G2-SEALED-V2.2",
        "partition": eval_partition.value,
        "mode": typed_mode,
        "evaluation_scope": typed_mode,
        "e2e_thresholds_evaluated": e2e_evaluated,
        "status": "completed",
        "total_rows_loaded": report.total_rows_loaded,
        "usable_cases": report.usable_cases,
        "skipped_locked_cases": report.skipped_locked_cases,
        "recall_denominator": report.recall_denominator,
        "denominator_exclusion_reasons": dict(report.denominator_exclusion_reasons),
        "recall_at_5": round(report.recall_at_5, 4),
        "hit_at_8": round(report.hit_at_8, 4),
        "mrr": round(report.mrr, 4),
        "applicability_rate": _opt_round(report.applicability_rate),
        "grounding_rate": _opt_round(report.grounding_rate),
        "completeness_rate": _opt_round(report.completeness_rate),
        "usefulness_rate": _opt_round(report.usefulness_rate),
        "fabrication_on_unanswerable_rate": _opt_round(report.fabrication_on_unanswerable_rate),
        "critical_control_errors": report.critical_control_errors,
        "p95_latency_ms": round(report.p95_latency_ms, 2),
        "retrieval_telemetry": dict(report.retrieval_telemetry),
        "runtime_attestation": retrieval.get_runtime_attestation(),
        "runtime_config_sanitized": {
            "local_onnx_retrieval_enabled": bool(settings.LOCAL_ONNX_RETRIEVAL_ENABLED),
            "local_reranker_enabled": bool(settings.LOCAL_RERANKER_ENABLED),
            "execution_provider": str(settings.LOCAL_ONNX_EXECUTION_PROVIDER),
            "rerank_fusion_mode": str(settings.RETRIEVAL_RERANK_FUSION_MODE),
            "rerank_candidates": int(settings.RETRIEVAL_RERANK_CANDIDATES),
            "local_embedding_min_cosine": round(effective_min_cosine(), 4),
            "local_reranker_min_logit": round(effective_min_logit(), 4),
            "local_onnx_intra_threads": int(settings.LOCAL_ONNX_INTRA_THREADS),
            "hf_hub_offline": os.getenv("HF_HUB_OFFLINE", ""),
            "transformers_offline": os.getenv("TRANSFORMERS_OFFLINE", ""),
        },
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
    critical_fields_path: str | None = None,
    mode: str = "retrieval_only",
    allow_sealed: bool = False,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    allow_non_local_endpoint: bool = False,
) -> dict[str, object]:
    """Execute independent batch evaluation for dev_60, val_40, sealed_100, or challenges_80."""
    try:
        return asyncio.run(
            _run_evaluation_async(
                run_id,
                partition,
                dataset_path=dataset_path,
                corpus_path=corpus_path,
                critical_fields_path=critical_fields_path,
                mode=mode,
                allow_sealed=allow_sealed,
                llm_base_url=llm_base_url,
                llm_model=llm_model,
                allow_non_local_endpoint=allow_non_local_endpoint,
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
