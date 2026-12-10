"""Offline CLI entrypoint for Chinese-Wall evaluation harness (sanitized output only)."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


async def _run_cli(args: argparse.Namespace) -> dict[str, object]:
    partition = EvalPartition(args.partition)
    if partition == EvalPartition.SEALED_100 and not args.allow_sealed:
        raise PermissionError(
            "CHINESE_WALL_BLOCKED: pass --allow-sealed only on authorized evaluator host."
        )
    role = UserRole.INDEPENDENT_EVALUATOR if args.allow_sealed else UserRole.ADMINISTRATOR
    evaluator = AuthenticatedUser(
        user_id="cli-evaluator",
        email="evaluator@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset({"reader", role.value}),
    )
    ds_path = Path(args.dataset)
    dataset = (
        load_eval_cases_from_json(ds_path)
        if ds_path.suffix.lower() == ".json"
        else load_eval_cases_from_csv(ds_path)
    )
    corpus = load_corpus_passages_csv(Path(args.corpus))
    retrieval = RetrievalService()

    async def _retrieve(user: AuthenticatedUser, spec):
        return retrieval.search_prefiltered_candidates(user, spec, corpus)

    report = await RagEvaluationHarness().run_retrieval_only(
        evaluator=evaluator, partition=partition, dataset=dataset, retrieval_fn=_retrieve
    )
    req = report.to_run_request(release_gate=ReleaseGate.G2)
    failures = EvaluationService().check_section8_thresholds(req)
    sanitized_cases = [c.model_dump(mode="json") for c in report.cases]
    aggregate: dict[str, object] = {
        "rubric_version": "RUBRIC-G2-SEALED-V2.2",
        "partition": partition.value,
        "mode": report.mode,
        "evaluation_scope": "retrieval_only",
        "e2e_thresholds_evaluated": False,
        "total_rows_loaded": report.total_rows_loaded,
        "usable_cases": report.usable_cases,
        "skipped_locked_cases": report.skipped_locked_cases,
        "critical_control_errors": report.critical_control_errors,
        "applicability_rate": round(report.applicability_rate, 4),
        "grounding_rate": round(report.grounding_rate, 4),
        "completeness_rate": round(report.completeness_rate, 4),
        "recall_at_5": round(report.recall_at_5, 4),
        "usefulness_rate": round(report.usefulness_rate, 4),
        "fabrication_on_unanswerable_rate": round(report.fabrication_on_unanswerable_rate, 4),
        "p95_latency_ms": round(report.p95_latency_ms, 2),
        "passed_thresholds": len(failures) == 0,
        "failed_criteria": failures,
        "generated_at_vn": datetime.now(VN_TZ).isoformat(),
    }
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{partition.value}_aggregate_sanitized.json").write_text(
        json.dumps(aggregate, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / f"{partition.value}_cases_v2_2_sanitized.json").write_text(
        json.dumps(sanitized_cases, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return aggregate


def main() -> None:
    p = argparse.ArgumentParser(description="CKPA Offline Sanitized Evaluation Runner")
    p.add_argument("--partition", required=True, choices=[x.value for x in EvalPartition])
    p.add_argument("--dataset", required=True)
    p.add_argument("--corpus", default="data/g1/full/Policy_Corpus_G1_Full.csv")
    p.add_argument("--output-dir", default="/var/lib/ckpa/sealed-eval-output")
    p.add_argument("--allow-sealed", action="store_true")
    print(json.dumps(asyncio.run(_run_cli(p.parse_args())), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
