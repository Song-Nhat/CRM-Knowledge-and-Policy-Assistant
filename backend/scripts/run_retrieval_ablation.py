"""Controlled 1-variable-at-a-time retrieval ablation runner (non-sealed benchmarks)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from src.ai_gateway import local_onnx  # noqa: E402
from src.config import settings  # noqa: E402
from src.modules.audit.evaluation.harness import (  # noqa: E402
    RagEvaluationHarness,
    _percentile,
    load_corpus_passages_csv,
    load_eval_cases_from_csv,
    load_eval_cases_from_json,
)
from src.modules.knowledge.retrieval.service import RetrievalService  # noqa: E402
from src.shared.auth import AuthenticatedUser  # noqa: E402
from src.shared.contracts import HybridQuerySpec  # noqa: E402
from src.shared.enums import EvalPartition, UserRole  # noqa: E402

DEFAULT_CORPUS = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"
DEFAULT_HARD_BENCH = BACKEND_ROOT / "tests" / "fixtures" / "hard_enterprise_benchmark.json"
DEFAULT_DEV60 = REPO_ROOT / "data" / "eval" / "60_dev_tasks_nonleaking_clean_pii.csv"


def _peak_rss_mib() -> float:
    try:
        import os
        import subprocess

        pid = os.getpid()
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Process -Id {pid}).PeakWorkingSet64",
            ],
            text=True,
        ).strip()
        return round(int(out) / (1024.0 * 1024.0), 2)
    except Exception:
        return 0.0


def _evaluator() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="ablation-runner",
        email="ablation@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "administrator"}),
    )


async def _run_benchmark(
    svc: RetrievalService,
    dataset_path: Path,
    corpus_path: Path,
    *,
    measure_latencies: bool = True,
) -> tuple[dict[str, Any], list[float]]:
    corpus = load_corpus_passages_csv(corpus_path)
    corpus_by_id = {p.passage_id: p for p in corpus}
    dataset = (
        load_eval_cases_from_json(dataset_path)
        if dataset_path.suffix.lower() == ".json"
        else load_eval_cases_from_csv(dataset_path)
    )
    latencies: list[float] = []

    async def _ret(
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        trace_sink: dict[str, Any] | None = None,
    ):
        t0 = time.perf_counter()
        out = svc.search_prefiltered_candidates(user, spec, corpus, trace_sink=trace_sink)
        if measure_latencies:
            latencies.append((time.perf_counter() - t0) * 1000.0)
        return out

    # Warmup once so model load cost isn't counted as query p95
    if dataset.cases:
        warm_case = dataset.cases[0]
        svc.search_prefiltered_candidates(
            _evaluator(),
            HybridQuerySpec(
                query=warm_case.question,
                governing_date=warm_case.governing_date,
                scope_filter=warm_case.scope,
                top_k=8,
            ),
            corpus,
        )

    report = await RagEvaluationHarness().run_retrieval_only(
        evaluator=_evaluator(),
        partition=EvalPartition.DEV_60,
        dataset=dataset,
        retrieval_fn=_ret,
        corpus_by_id=corpus_by_id,
    )

    s1_cov = report.retrieval_telemetry.get("stage1_coverage", {}).get("stage1", {})
    denom = max(1, report.recall_denominator)
    r40 = float(s1_cov.get("le_40", 0)) / denom if report.recall_denominator else 0.0
    miss_ids = [c.case_id for c in report.cases if c.retrieval_recall_at_5_hit is False]
    summary = {
        "usable": report.usable_cases,
        "recall_denominator": report.recall_denominator,
        "recall_at_5": round(report.recall_at_5, 4),
        "recall_at_40": round(r40, 4),
        "hit_at_8": round(report.hit_at_8, 4),
        "mrr": round(report.mrr, 4),
        "cc_errors": report.critical_control_errors,
        "p50_ms": round(_percentile(latencies, 0.50), 2) if latencies else 0.0,
        "p95_ms": round(_percentile(latencies, 0.95), 2) if latencies else 0.0,
        "max_ms": round(max(latencies), 2) if latencies else 0.0,
        "phase_latency_ms": report.retrieval_telemetry.get("phase_latency_ms", {}),
        "stage1_coverage": report.retrieval_telemetry.get("stage1_coverage", {}),
        "stage1_to_stage2_shift": report.retrieval_telemetry.get("stage1_to_stage2_shift", {}),
        "miss_ids": miss_ids,
    }
    return summary, latencies


def _measure_5ccu(
    svc: RetrievalService,
    dataset_path: Path,
    corpus_path: Path,
    *,
    num_queries: int = 20,
) -> float:
    corpus = load_corpus_passages_csv(corpus_path)
    dataset = load_eval_cases_from_json(dataset_path)
    sample = list(dataset.cases[:num_queries])
    reader = AuthenticatedUser(
        user_id="ccu-reader",
        email="ccu@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )

    def _run_one(case_idx: int) -> float:
        c = sample[case_idx % len(sample)]
        t0 = time.perf_counter()
        svc.search_prefiltered_candidates(
            reader,
            HybridQuerySpec(
                query=c.question,
                governing_date=c.governing_date,
                scope_filter=c.scope,
                top_k=8,
            ),
            corpus,
        )
        return (time.perf_counter() - t0) * 1000.0

    with ThreadPoolExecutor(max_workers=5) as pool:
        lats = list(pool.map(_run_one, range(num_queries)))
    return round(_percentile(lats, 0.95), 2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--dataset", default=str(DEFAULT_HARD_BENCH))
    parser.add_argument("--mem-arena", choices=["keep", "true", "false"], default="keep")
    parser.add_argument("--rerank-k", type=int, default=0)
    parser.add_argument("--contextual-v2", action="store_true")
    parser.add_argument("--simplify-fusion", action="store_true")
    parser.add_argument("--skip-dev60", action="store_true")
    parser.add_argument("--skip-5ccu", action="store_true")
    args = parser.parse_args()

    if args.mem_arena != "keep":
        enable_arena = args.mem_arena == "true"

        def _patched_make_ort_session(
            onnx_path: Path,
            ort_module: Any,
            np_module: Any,
            *,
            execution_provider: str = "cpu",
            gpu_mem_limit_mb: int = 2560,
        ) -> tuple[Any, str]:
            import os

            opts = ort_module.SessionOptions()
            cpu_count = os.cpu_count() or 2
            opts.intra_op_num_threads = max(
                1, min(int(settings.LOCAL_ONNX_INTRA_THREADS), cpu_count)
            )
            opts.inter_op_num_threads = 1
            opts.enable_cpu_mem_arena = enable_arena
            opts.enable_mem_pattern = enable_arena
            opts.graph_optimization_level = ort_module.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.log_severity_level = 3
            sess = ort_module.InferenceSession(
                str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            return sess, str(sess.get_providers()[0])

        local_onnx._make_ort_session = _patched_make_ort_session
        local_onnx.reset_local_onnx_engines()

    if args.rerank_k > 0:
        settings.RETRIEVAL_RERANK_CANDIDATES = args.rerank_k

    if args.contextual_v2:
        from src.modules.knowledge.retrieval import service as ret_svc
        from src.shared.scope import SCOPE_LABELS_VI, parse_scope_6dim

        def _contextual_v2(passage: Any) -> str:
            clean_content = ret_svc._strip_synthetic_boilerplate(passage.content)
            scope_dims = parse_scope_6dim(passage.scope)
            scope_tags: list[str] = []
            for dim in ("role", "customer_group", "product", "transaction_scope"):
                for val in sorted(scope_dims.get(dim, ())):
                    label = SCOPE_LABELS_VI.get(val)
                    if label and label not in scope_tags:
                        scope_tags.append(label)
            doc_tag = passage.document_id
            header = f"{doc_tag} | {passage.title} | {passage.clause_ref}"
            if scope_tags:
                header = f"{header} | {', '.join(scope_tags[:6])}"
            return f"{header}\n{clean_content}"

        ret_svc.RetrievalService._contextual_passage_text = staticmethod(_contextual_v2)  # type: ignore[method-assign]
        local_onnx.reset_local_onnx_engines()

    if args.simplify_fusion:
        import math

        from src.modules.knowledge.retrieval import service as ret_svc

        orig_fuse = ret_svc.RetrievalService._fuse_and_sort_ranked

        def _simplified_fuse(
            self: Any,
            *,
            prefiltered: Any,
            bm25_scores: dict[str, float],
            trgm_scores: dict[str, float],
            vector_ranks: dict[str, int],
            dense_sims: dict[str, float] | None = None,
            soft_scope_scores: dict[str, float] | None = None,
            numeric_cf_scores: dict[str, float] | None = None,
            numeric_contradictions: dict[str, float] | None = None,
            trgm_ranks_override: dict[str, int] | None = None,
            neural_query: str = "",
            raw_query: str = "",
            query_terms: set[str] | None = None,
            allow_rerank: bool = True,
            has_status_filter: bool = False,
            top_k: int | None = None,
            trace_sink: dict[str, Any] | None = None,
        ) -> list[Any]:
            local_trace: dict[str, Any] = {}
            res = orig_fuse(
                self,
                prefiltered=prefiltered,
                bm25_scores=bm25_scores,
                trgm_scores=trgm_scores,
                vector_ranks=vector_ranks,
                dense_sims=dense_sims,
                soft_scope_scores=soft_scope_scores,
                numeric_cf_scores=numeric_cf_scores,
                numeric_contradictions=numeric_contradictions,
                trgm_ranks_override=trgm_ranks_override,
                neural_query=neural_query,
                raw_query=raw_query,
                query_terms=query_terms,
                allow_rerank=allow_rerank,
                has_status_filter=has_status_filter,
                top_k=top_k,
                trace_sink=local_trace,
            )
            r_logits: dict[str, float] = local_trace.get("rerank_logits") or {}
            s1_ranks: dict[str, int] = local_trace.get("stage1_ranks") or {}
            if not res or not r_logits:
                if trace_sink is not None:
                    trace_sink.update(local_trace)
                return res

            pool_by_id = {p.passage_id: p for p in prefiltered}
            cands = [pool_by_id[pid] for pid in r_logits if pid in pool_by_id]
            scope_map = soft_scope_scores or {}
            code_tokens = {
                m.group(0).lower()
                for m in ret_svc._EXACT_CODE_TOKEN_RE.finditer(f"{raw_query} {neural_query}")
            }
            exact_pid_hits = {p.passage_id for p in cands if p.passage_id.lower() in code_tokens}
            scores: dict[str, float] = {}
            for p in cands:
                pid = p.passage_id
                clamped = max(-20.0, min(20.0, r_logits[pid]))
                rerank_prob = 1.0 / (1.0 + math.exp(-clamped))
                s1_rank = max(1, int(s1_ranks.get(pid, len(cands))))
                s1_rrf = 10.0 / (9.0 + s1_rank)
                soft_scope = scope_map.get(pid, 0.0)
                exact_bonus = 0.50 if pid in exact_pid_hits else 0.0
                scores[pid] = (
                    exact_bonus
                    + (0.85 * rerank_prob)
                    + (0.10 * s1_rrf)
                    + (0.05 * soft_scope)
                )
            reranked = sorted(
                cands,
                key=lambda p: (-scores[p.passage_id], -r_logits[p.passage_id], p.passage_id),
            )
            limit = min(top_k or settings.ANSWER_MAX_PASSAGES, settings.ANSWER_MAX_PASSAGES)
            if trace_sink is not None:
                local_trace["final_ranks"] = {
                    p.passage_id: idx for idx, p in enumerate(reranked, start=1)
                }
                local_trace["stage1_consensus_bonus_triggered"] = False
                trace_sink.update(local_trace)
            return reranked[:limit]

        ret_svc.RetrievalService._fuse_and_sort_ranked = _simplified_fuse  # type: ignore[method-assign]

    dataset_path = Path(args.dataset)
    svc = RetrievalService()
    hard_summary, _ = asyncio.run(_run_benchmark(svc, dataset_path, DEFAULT_CORPUS))
    dev60_summary = (
        {"recall_at_5": None}
        if args.skip_dev60
        else asyncio.run(_run_benchmark(svc, DEFAULT_DEV60, DEFAULT_CORPUS))[0]
    )
    ccu5_p95 = (
        None
        if args.skip_5ccu
        else _measure_5ccu(svc, dataset_path, DEFAULT_CORPUS, num_queries=20)
    )
    out = {
        "variant": args.variant,
        "hard": hard_summary,
        "dev60_recall_at_5": dev60_summary["recall_at_5"],
        "ccu5_p95_ms": ccu5_p95,
        "peak_rss_mib": _peak_rss_mib(),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
