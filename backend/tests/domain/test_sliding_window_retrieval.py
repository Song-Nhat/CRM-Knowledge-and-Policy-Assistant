"""Unit tests for dynamic batch padding and conditional >512-token sliding window (OPS 08)."""

from __future__ import annotations

import threading
from collections import OrderedDict

import numpy as np
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from tokenizers.processors import TemplateProcessing

from src.ai_gateway import local_onnx


def _build_word_tokenizer() -> Tokenizer:
    vocab = {
        "<s>": 0,
        "<pad>": 1,
        "</s>": 2,
        "<unk>": 3,
        "header": 4,
        "filler": 5,
        "needle": 6,
        "query": 7,
    }
    for i in range(100):
        vocab[f"tok{i}"] = 10 + i
    tok = Tokenizer(WordLevel(vocab=vocab, unk_token="<unk>"))
    tok.pre_tokenizer = Whitespace()
    tok.post_processor = TemplateProcessing(
        single="<s> $A </s>",
        pair="<s> $A </s> </s> $B </s>",
        special_tokens=[("<s>", 0), ("</s>", 2)],
    )
    tok.no_padding()
    tok.no_truncation()
    return tok


def test_sliding_window_fast_path_vs_tail_needle_bi_encoder_and_reranker() -> None:
    tok = _build_word_tokenizer()
    cfg = local_onnx.SlidingWindowConfig(
        max_length=512,
        window_tokens=360,
        stride_tokens=180,
        query_max_tokens=96,
        header_max_tokens=128,
        passage_max_chars=6000,
    )

    # --- 1. Bi-encoder stub ---
    embedder = local_onnx.LocalOnnxEmbedder.__new__(local_onnx.LocalOnnxEmbedder)
    embedder._np = np
    embedder._input_names = {"input_ids", "attention_mask"}
    embedder._pooling_mode = "cls"
    embedder._normalize = True
    embedder._q_prefix = ""
    embedder._p_prefix = ""
    embedder._window_cfg = cfg
    embedder._tokenizer = tok
    embedder._pad_id = 1
    embedder._cls_prefix, _, embedder._sep_suffix = local_onnx._probe_special_layout(tok)
    embedder._passage_cache = OrderedDict()
    embedder._lock = threading.Lock()

    bi_forward_widths: list[int] = []

    class _BiSession:
        def run(self, _outputs, feed):
            ids = feed["input_ids"]
            bsz, seq_len = ids.shape
            bi_forward_widths.append(seq_len)
            out = np.zeros((bsz, seq_len, 4), dtype=np.float32)
            for row_i in range(bsz):
                row_tokens = set(ids[row_i].tolist())
                # Sequence carrying query/needle (6 or 7) + header (4) aligns with axis 0
                if (6 in row_tokens and 4 in row_tokens) or 7 in row_tokens:
                    out[row_i, 0, :] = [10.0, 1.0, 0.0, 0.0]
                else:
                    out[row_i, 0, :] = [0.0, 1.0, 0.0, 0.0]
            return [out]

    embedder._session = _BiSession()

    # Fast path: <= 512 tokens runs 1 window per passage with dynamic padding < 512
    short_passage = "header\n" + " ".join(["filler"] * 20)
    short_scores = embedder.score_passages("query", [("P-SHORT", short_passage)])
    assert bi_forward_widths == [3, 23]  # exact dynamic widths < 512 without fixed padding
    assert embedder._passage_cache[next(iter(embedder._passage_cache))].shape[0] == 1
    assert short_scores["P-SHORT"] < 0.25

    # Long path: ~4,400 chars (630 tokens > 512) with needle at tail -> max(cos) catches tail!
    bi_forward_widths.clear()
    long_body = " ".join(["filler"] * 620) + " needle " + " ".join(["filler"] * 5)
    assert len(long_body) <= 6000
    long_scores = embedder.score_passages("query", [("P-LONG", f"header\n{long_body}")])
    long_mat = [v for (pid, _), v in embedder._passage_cache.items() if pid == "P-LONG"][0]
    assert long_mat.shape[0] >= 2  # sliding windows activated ONLY when > 512 tokens
    assert all(w <= 512 for w in bi_forward_widths)
    assert long_scores["P-LONG"] > 0.90  # max(cos) surfaced tail needle cleanly!

    # --- 2. Cross-encoder stub ---
    reranker = local_onnx.LocalOnnxReranker.__new__(local_onnx.LocalOnnxReranker)
    reranker._np = np
    reranker._input_names = {"input_ids", "attention_mask"}
    reranker._window_cfg = cfg
    reranker._tokenizer = tok
    reranker._pad_id = 1
    reranker._cls_prefix, reranker._mid_seps, reranker._sep_suffix = (
        local_onnx._probe_special_layout(tok)
    )
    reranker._tok_lock = threading.Lock()
    reranker._fifo_guard = local_onnx.GpuRerankerFifoGuard()
    reranker._lock = threading.Lock()

    ce_widths: list[int] = []

    class _CeSession:
        def run(self, _outputs, feed):
            ids = feed["input_ids"]
            ce_widths.append(int(ids.shape[1]))
            logits = []
            for row_i in range(ids.shape[0]):
                tok_set = set(ids[row_i].tolist())
                # High logit only when header (4), query (7), and tail needle (6) co-occur in window
                score = 4.25 if {4, 6, 7}.issubset(tok_set) else -3.0
                logits.append([score])
            return [np.asarray(logits, dtype=np.float32)]

    reranker._session = _CeSession()

    logits = reranker.score_pairs("query", [short_passage, f"header\n{long_body}"])
    assert logits is not None
    assert len(logits) == 2
    assert logits[0] == -3.0
    assert logits[1] == 4.25  # max(logit_i) recovered tail needle in long passage
    assert all(w <= 512 for w in ce_widths)
    assert min(ce_widths) < 512  # short passage remained dynamic padded < 512


def test_sliding_window_enforces_passage_max_chars_cap() -> None:
    tok = _build_word_tokenizer()
    cfg = local_onnx.SlidingWindowConfig(passage_max_chars=6000)
    reranker = local_onnx.LocalOnnxReranker.__new__(local_onnx.LocalOnnxReranker)
    reranker._np = np
    reranker._input_names = {"input_ids", "attention_mask"}
    reranker._window_cfg = cfg
    reranker._tokenizer = tok
    reranker._pad_id = 1
    reranker._cls_prefix, reranker._mid_seps, reranker._sep_suffix = (
        local_onnx._probe_special_layout(tok)
    )
    reranker._tok_lock = threading.Lock()
    reranker._fifo_guard = local_onnx.GpuRerankerFifoGuard()
    reranker._lock = threading.Lock()

    class _CountSession:
        calls = 0

        def run(self, _outputs, feed):
            _CountSession.calls += len(feed["input_ids"])
            return [np.zeros((len(feed["input_ids"]), 1), dtype=np.float32)]

    reranker._session = _CountSession()
    # Huge 20,000 char payload must be cleanly bounded to passage_max_chars=6000
    huge = "header\n" + ("filler " * 3000)
    out = reranker.score_pairs("query", [huge])
    assert out == [0.0]
    assert _CountSession.calls <= 6
