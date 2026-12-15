"""TDD tests for honest Layer A telemetry, exclusion counters, and Stage 1/2 histograms."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path

import pytest

from src.modules.audit.evaluation.cli import _run_cli
from src.modules.audit.evaluation.harness import load_corpus_passages_csv
from src.modules.audit.evaluation.service import EvaluationService
from src.modules.knowledge.retrieval.service import RetrievalService
from src.shared.auth import AuthenticatedUser
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import EvalPartition, UserRole

REPO_ROOT = Path(__file__).resolve().parents[2]
G1_CORPUS_CSV = REPO_ROOT / "data" / "g1" / "full" / "Policy_Corpus_G1_Full.csv"


def _admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="test-eval-admin",
        email="eval@songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
        allowed_audiences=frozenset({"reader", "administrator"}),
    )


def test_check_layer_a_thresholds_excludes_layer_b_proxies() -> None:
    svc = EvaluationService()
    assert svc.check_layer_a_thresholds(
        recall_at_5=0.92, critical_control_errors=0, usable_cases=10
    ) == []

    fail_recall = svc.check_layer_a_thresholds(
        recall_at_5=0.89, critical_control_errors=0, usable_cases=10
    )
    assert len(fail_recall) == 1
    assert "Recall@5" in fail_recall[0]
    assert not any(
        "Completeness" in f or "Usefulness" in f or "Applicability" in f for f in fail_recall
    )

    fail_zero = svc.check_layer_a_thresholds(
        recall_at_5=0.0, critical_control_errors=0, usable_cases=0
    )
    assert any("ZERO_USABLE_CASES" in f for f in fail_zero)


@pytest.mark.asyncio
async def test_layer_a_telemetry_null_layer_b_exclusion_reasons_and_zero_leakage(
    tmp_path: Path,
) -> None:
    """Layer A emits null Layer B rates, denominator exclusions, and zero IDs/text in telemetry."""
    ds_csv = tmp_path / "layer_a_diag.csv"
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
                "Applicability_Subset_Recall5",
            ]
        )
        # 1. Hit in top-5 (PAS-004 is standard discount threshold <= 5%)
        writer.writerow(
            [
                "LA-HIT-SECRET-01",
                "POL-001",
                "Ngưỡng chiết khấu Sales Staff tự duyệt là bao nhiêu?",
                "2026-11-15",
                "company:SN;branch:all;role:sales;customer_category:b2b",
                "PAS-004",
                "ANSWER",
                "true",
            ]
        )
        # 2. Eligible miss (nonsense query)
        writer.writerow(
            [
                "LA-MISS-SECRET-02",
                "POL-001",
                "zxqvk_unmatched_phrase_xyzzy_987",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-004",
                "ANSWER",
                "true",
            ]
        )
        # 3. Excluded: no gold
        writer.writerow(
            [
                "LA-NOGOLD-03",
                "POL-001",
                "Quy định dự báo thời tiết ngày mai?",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "",
                "HOLD",
                "false",
            ]
        )
        # 4. Excluded: in_recall_subset=False despite gold
        writer.writerow(
            [
                "LA-SUBSET-04",
                "POL-001",
                "Chiết khấu 2% bảng giá niêm yết",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-004",
                "HOLD",
                "false",
            ]
        )
        # 5. Excluded: withdrawn/lifecycle
        writer.writerow(
            [
                "LA-WITHDRAWN-05",
                "POL-001",
                "Khuyến mãi thu hồi",
                "2026-11-15",
                "company:SN;branch:all;role:sales",
                "PAS-049",
                "HOLD",
                "true",
            ]
        )

    out_dir = tmp_path / "out"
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

    # 1. Layer B metrics must be null (None) in retrieval_only
    assert agg["e2e_thresholds_evaluated"] is False
    for key in (
        "applicability_rate",
        "grounding_rate",
        "completeness_rate",
        "usefulness_rate",
        "fabrication_on_unanswerable_rate",
    ):
        assert agg[key] is None, f"{key} must be None in retrieval_only, got {agg[key]!r}"

    # Only Recall@5 / CC / usable checked in Layer A
    assert not any("Completeness" in f or "Usefulness" in f for f in agg["failed_criteria"])
    assert any("Recall@5" in f for f in agg["failed_criteria"])

    # 2. Denominator and exclusion reasons
    assert agg["recall_denominator"] == 2
    excl = agg["denominator_exclusion_reasons"]
    assert excl["no_effective_gold_ids"] == 1
    assert excl["excluded_by_in_recall_subset"] == 1
    assert excl["no_servable_gold_date_or_lifecycle"] == 1
    assert excl["no_servable_gold_rbac_or_attachment"] == 0
    assert sum(excl.values()) == 3

    # 3. Renamed miss bucket
    mb = agg["miss_breakdown"]
    assert "gold_in_eligible_ranked_9_plus" not in mb
    assert mb["eligible_but_absent_from_top8"] == 1

    # 4. Sanitized retrieval_telemetry & runtime_config_sanitized
    tel = agg["retrieval_telemetry"]
    assert tel["queries_measured"] == 5
    assert "stage1_coverage" in tel
    assert "stage1_to_stage2_shift" in tel
    assert "phase_latency_ms" in tel
    assert "stage1_lexical" in tel["phase_latency_ms"]
    assert "stage1_dense" in tel["phase_latency_ms"]
    assert "stage2_cross_encoder" in tel["phase_latency_ms"]
    assert "reranker_active_queries" in tel
    assert "reranker_fallback_queries" in tel
    assert "runtime_config_sanitized" in agg
    assert "rerank_candidates" in agg["runtime_config_sanitized"]
    assert "runtime_attestation" in agg
    assert agg["runtime_attestation"]["manifest_schema_version"] == "2.0"

    # 5. Zero leakage of case_id, passage_id, or raw question text in aggregate JSON
    serialized = json.dumps(agg, ensure_ascii=False)
    for forbidden in (
        "LA-HIT-SECRET-01",
        "LA-MISS-SECRET-02",
        "LA-NOGOLD-03",
        "PAS-002",
        "PAS-004",
        "PAS-049",
        "zxqvk_unmatched_phrase_xyzzy_987",
        "Chiết khấu",
    ):
        assert forbidden not in serialized, f"Leaked {forbidden!r} into aggregate telemetry!"


@pytest.mark.asyncio
async def test_retrieval_service_trace_sink_captures_ranks_and_phase_timings() -> None:
    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()
    trace: dict[str, object] = {}
    spec = HybridQuerySpec(
        query="Ngưỡng chiết khấu Sales Staff tự duyệt là bao nhiêu?",
        governing_date=date(2026, 11, 15),
        scope_filter="company:SN;branch:all;role:sales;customer_category:b2b",
        top_k=8,
    )
    res = svc.search_prefiltered_candidates(_admin_user(), spec, corpus, trace_sink=trace)
    assert len(res) > 0
    assert int(trace["eligible_pool_size"]) >= 72  # type: ignore[arg-type]
    assert isinstance(trace["stage1_lexical_ms"], float)
    assert isinstance(trace["stage1_dense_ms"], float)
    assert isinstance(trace["stage2_cross_encoder_ms"], float)
    assert isinstance(trace["stage1_ranks"], dict)
    assert isinstance(trace["final_ranks"], dict)


@pytest.mark.asyncio
async def test_trace_sink_early_return_and_reranker_fallback_counters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Early returns populate eligible_pool_size and missing reranker sets active=0, fallback>=1."""
    from src.ai_gateway import local_onnx
    from src.config import settings

    corpus = load_corpus_passages_csv(G1_CORPUS_CSV)
    svc = RetrievalService()

    # 1. Early return before Stage 2 populates eligible_pool_size >= 72 and reranker_active=False
    early_trace: dict[str, object] = {}
    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", False)
    res_early = svc.search_prefiltered_candidates(
        _admin_user(),
        HybridQuerySpec(
            query="zxqvk_nonsense_zero_lexical_early_return",
            governing_date=date(2026, 11, 15),
            scope_filter="company:SN;branch:all;role:all",
            top_k=8,
        ),
        corpus,
        trace_sink=early_trace,
    )
    assert res_early == []
    assert int(early_trace["eligible_pool_size"]) >= 72  # type: ignore[arg-type]
    assert early_trace["reranker_active"] is False
    assert early_trace["reranker_fallback"] is False
    assert early_trace["stage2_cross_encoder_ms"] == 0.0

    # 2. When ONNX enabled but reranker dir missing, active_queries=0 and fallback_queries>=1
    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", True)
    monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(settings, "LOCAL_EMBEDDING_MODEL_DIR", "models/__missing_e5__")
    monkeypatch.setattr(settings, "LOCAL_RERANKER_MODEL_DIR", "models/__missing_reranker__")
    local_onnx.reset_local_onnx_engines()
    try:
        ds_csv = tmp_path / "fallback.csv"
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
            writer.writerow(
                [
                    "FB-01",
                    "POL-001",
                    "Ngưỡng chiết khấu Sales Staff tự duyệt là bao nhiêu?",
                    "2026-11-15",
                    "company:SN;branch:all;role:sales;customer_category:b2b",
                    "PAS-004",
                    "ANSWER",
                ]
            )
        out_dir = tmp_path / "fb_out"
        args = argparse.Namespace(
            partition=EvalPartition.DEV_60.value,
            dataset=str(ds_csv),
            corpus=str(G1_CORPUS_CSV),
            critical_fields=str(
                REPO_ROOT / "data" / "g1" / "full" / "Critical_Fields_G1_Full.csv"
            ),
            output_dir=str(out_dir),
            mode="retrieval_only",
            e2e_backend="in_process",
            allow_sealed=False,
        )
        agg = await _run_cli(args)
        tel = agg["retrieval_telemetry"]
        assert tel["reranker_active_queries"] == 0
        assert tel["reranker_fallback_queries"] == 1
    finally:
        local_onnx.reset_local_onnx_engines()
