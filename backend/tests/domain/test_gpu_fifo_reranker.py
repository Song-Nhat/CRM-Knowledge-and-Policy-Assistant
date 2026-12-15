"""Unit tests for whole-query GPU FIFO guard, timeout fallback, and CUDA startup probe."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np
import pytest

from src.ai_gateway import local_onnx
from src.config import settings
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.schemas import PassageSummary
from src.shared.enums import PolicyLifecycleStatus


def test_gpu_reranker_whole_query_fifo_prevents_batch_interleaving() -> None:
    guard = local_onnx.GpuRerankerFifoGuard()
    events: list[tuple[int, int]] = []
    ready_barrier = threading.Barrier(5)

    def _run_multi_batch_query(worker_id: int) -> None:
        # Stagger slightly after barrier so enqueue order is clean and verify atomic batch grouping
        ready_barrier.wait(timeout=2.0)
        ticket = guard.acquire_query_slot(timeout_seconds=5.0)
        try:
            for batch_idx in range(3):
                events.append((worker_id, batch_idx))
                time.sleep(0.01)
        finally:
            guard.release_query_slot(ticket)

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_run_multi_batch_query, wid) for wid in range(5)]
        for fut in futures:
            fut.result(timeout=5.0)

    # Whole-query FIFO lock runs each worker's 3 batches contiguously without interleaving
    assert len(events) == 15
    for chunk_start in range(0, 15, 3):
        chunk = events[chunk_start : chunk_start + 3]
        worker_ids = {wid for wid, _ in chunk}
        assert len(worker_ids) == 1, f"Batch interleaving detected: {events}"
        assert [b for _, b in chunk] == [0, 1, 2]


def test_gpu_reranker_queue_timeout_triggers_clean_stage1_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeTok:
        def encode_batch(self, batch):
            return [
                type(
                    "Enc",
                    (),
                    {"ids": [0, 4, 2], "attention_mask": [1, 1, 1], "type_ids": [0, 0, 0]},
                )()
                for _ in batch
            ]

    reranker = local_onnx.LocalOnnxReranker.__new__(local_onnx.LocalOnnxReranker)
    reranker._np = np
    reranker._session = None
    reranker._input_names = {"input_ids", "attention_mask"}
    reranker._window_cfg = local_onnx.SlidingWindowConfig()
    reranker._tokenizer = _FakeTok()
    reranker._pad_id = 1
    reranker._tok_lock = threading.Lock()
    reranker._fifo_guard = local_onnx.GpuRerankerFifoGuard()
    reranker._lock = threading.Lock()

    monkeypatch.setattr(settings, "LOCAL_RERANKER_QUEUE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", False)
    monkeypatch.setattr(settings, "LOCAL_RERANKER_ENABLED", True)
    monkeypatch.setattr(
        "src.modules.knowledge.retrieval.service.get_local_onnx_reranker",
        lambda: reranker,
    )

    holder_ticket = reranker._fifo_guard.acquire_query_slot(1.0)
    try:
        assert reranker.score_pairs("chiết khấu", ["Đoạn 1"]) is None

        svc = RetrievalService()
        trace: dict[str, object] = {}
        p1 = PassageSummary(
            passage_id="PAS-T1",
            document_id="DOC-001",
            document_version_id="VER-1",
            title="Báo giá",
            content="Chiết khấu cơ bản tối đa 5% cho đơn hàng chuẩn.",
            source_ref="POL-001",
            page_number=1,
            clause_ref="Điều 2.1",
            language="vi",
            scope="company:SN;branch:all;role:all",
            audience=["reader"],
            status=PolicyLifecycleStatus.EFFECTIVE,
            has_essential_attachments=True,
            effective_from=date(2026, 1, 1),
        )
        res = svc._fuse_and_sort_ranked(
            prefiltered=[p1],
            bm25_scores={"PAS-T1": 10.0},
            trgm_scores={"PAS-T1": 0.5},
            vector_ranks={},
            neural_query="chiết khấu cơ bản",
            raw_query="chiết khấu cơ bản",
            query_terms={"chiết", "khấu", "cơ", "bản"},
            top_k=5,
            trace_sink=trace,
        )
        assert [p.passage_id for p in res] == ["PAS-T1"]
        assert trace["reranker_fallback"] is True
        assert trace["reranker_active"] is False
    finally:
        reranker._fifo_guard.release_query_slot(holder_ticket)


def test_cuda_probe_fail_closed_on_fallback_or_nan(tmp_path) -> None:
    class _SessionOpts:
        pass

    class _GraphLevel:
        ORT_ENABLE_ALL = 99

    class _FallbackOrt:
        GraphOptimizationLevel = _GraphLevel
        SessionOptions = _SessionOpts

        class InferenceSession:
            def __init__(self, *args, **kwargs):
                pass

            def get_providers(self):
                return ["CPUExecutionProvider"]

    with pytest.raises(local_onnx.CudaProbeError, match="fell back"):
        local_onnx._make_ort_session(
            tmp_path / "m.onnx", _FallbackOrt, np, execution_provider="cuda"
        )

    class _NanOrt(_FallbackOrt):
        class InferenceSession:
            def __init__(self, *args, **kwargs):
                pass

            def get_providers(self):
                return ["CUDAExecutionProvider", "CPUExecutionProvider"]

            def get_inputs(self):
                return [type("Inp", (), {"name": "input_ids"})()]

            def run(self, _outputs, _feed):
                return [np.asarray([[float("nan")]], dtype=np.float32)]

    with pytest.raises(local_onnx.CudaProbeError, match="non-finite/NaN"):
        local_onnx._make_ort_session(
            tmp_path / "m.onnx", _NanOrt, np, execution_provider="cuda"
        )
