"""Zero-egress CPU ONNX Runtime bi-encoder & cross-encoder retrieval helpers (ANS 02)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.config import settings

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_PASSAGE_CACHE_MAX_ENTRIES = 1024
_EMBED_BATCH_SIZE = 8
_RERANK_BATCH_SIZE = 8
_WHITESPACE_RE = re.compile(r"\s+")


def _clean_nfc(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", text or "")).strip()


def _resolve_model_dir(configured: str, default_subdir: str) -> Path | None:
    """Resolve local ONNX model directory without masking explicit non-default overrides."""
    configured_norm = configured.strip().replace("\\", "/").rstrip("/")
    default_rel = f"models/{default_subdir}"
    candidates: list[Path] = []
    if configured_norm:
        cfg_path = Path(configured.strip())
        candidates.append(cfg_path)
        if not cfg_path.is_absolute():
            candidates.append(_BACKEND_ROOT / cfg_path)
    if not configured_norm or configured_norm == default_rel:
        candidates.append(Path("/opt/ckpa/models") / default_subdir)
        candidates.append(_BACKEND_ROOT / "models" / default_subdir)

    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if not resolved.is_dir():
            continue
        has_tok = (resolved / "tokenizer.json").is_file()
        has_onnx = any(resolved.glob("*.onnx"))
        if has_tok and has_onnx:
            return resolved
    return None


def _pick_onnx_file(model_dir: Path, preferred_names: Sequence[str]) -> Path | None:
    for fname in preferred_names:
        candidate = model_dir / fname
        if candidate.is_file():
            return candidate
    for candidate in sorted(model_dir.glob("*.onnx")):
        if candidate.is_file():
            return candidate
    return None


def _resolve_pad_token(model_dir: Path, tokenizer: Any) -> tuple[int, str]:
    pad_id: int | None = None
    config_path = model_dir / "config.json"
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            raw_pad = cfg.get("pad_token_id")
            if isinstance(raw_pad, int) and not isinstance(raw_pad, bool) and raw_pad >= 0:
                pad_id = raw_pad
        except Exception:
            pad_id = None

    for tok in ("<pad>", "[PAD]"):
        tok_id = tokenizer.token_to_id(tok)
        if isinstance(tok_id, int) and (pad_id is None or tok_id == pad_id):
            return tok_id, tok

    if pad_id is not None:
        decoded = tokenizer.id_to_token(pad_id)
        if isinstance(decoded, str) and decoded:
            return pad_id, decoded
        return pad_id, "<pad>"
    return 1, "<pad>"


def _make_ort_session(onnx_path: Path, ort_module: Any) -> Any:
    opts = ort_module.SessionOptions()
    cpu_count = os.cpu_count() or 2
    opts.intra_op_num_threads = max(1, min(int(settings.LOCAL_ONNX_INTRA_THREADS), cpu_count))
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = True
    opts.enable_mem_pattern = True
    opts.graph_optimization_level = ort_module.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3
    return ort_module.InferenceSession(
        str(onnx_path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )


def _import_onnx_runtime() -> tuple[Any, Any, Any] | None:
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as exc:
        logger.debug("local_onnx_runtime_dependencies_missing error=%s", exc)
        return None
    return np, ort, Tokenizer


class LocalOnnxEmbedder:
    """Offline INT8 bi-encoder (Xenova/multilingual-e5-small) on CPU ONNX Runtime."""

    def __init__(self, model_dir: Path, np_mod: Any, ort_mod: Any, tok_cls: Any) -> None:
        onnx_path = _pick_onnx_file(
            model_dir, ("model_quantized.onnx", "model_int8.onnx", "model.onnx")
        )
        tok_path = model_dir / "tokenizer.json"
        if onnx_path is None or not tok_path.is_file():
            raise FileNotFoundError(f"Missing ONNX model or tokenizer.json in {model_dir}")

        self._np = np_mod
        self._model_dir = model_dir
        self._session = _make_ort_session(onnx_path, ort_mod)
        self._input_names = {inp.name for inp in self._session.get_inputs()}

        self._tokenizer = tok_cls.from_file(str(tok_path))
        pad_id, pad_tok = _resolve_pad_token(model_dir, self._tokenizer)
        self._tokenizer.enable_truncation(max_length=384)
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_tok)

        self._passage_cache: OrderedDict[tuple[str, str], Any] = OrderedDict()
        self._lock = threading.Lock()

    def _encode_texts(self, texts: Sequence[str], *, is_query: bool) -> Any:
        np = self._np
        self._tokenizer.enable_truncation(max_length=256 if is_query else 384)
        encodings = self._tokenizer.encode_batch(list(texts))
        input_ids = np.asarray([enc.ids for enc in encodings], dtype=np.int64)
        attention_mask = np.asarray([enc.attention_mask for enc in encodings], dtype=np.int64)

        feed: dict[str, Any] = {}
        if "input_ids" in self._input_names:
            feed["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.asarray(
                [enc.type_ids for enc in encodings], dtype=np.int64
            )

        outputs = self._session.run(None, feed)
        token_embeddings = outputs[0]
        mask_expanded = attention_mask[:, :, None].astype(np.float32)
        summed = (token_embeddings * mask_expanded).sum(axis=1)
        counts = np.clip(mask_expanded.sum(axis=1), a_min=1e-9, a_max=None)
        pooled = summed / counts
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms = np.clip(norms, a_min=1e-12, a_max=None)
        return (pooled / norms).astype(np.float32)

    def encode_query(self, query: str) -> Any | None:
        cleaned = _clean_nfc(query)
        if not cleaned:
            return None
        with self._lock:
            vecs = self._encode_texts([f"query: {cleaned}"], is_query=True)
        return vecs[0]

    def encode_passages(self, items: Sequence[tuple[str, str]]) -> dict[str, Any]:
        if not items:
            return {}
        results: dict[str, Any] = {}
        misses: list[tuple[str, str, str]] = []

        with self._lock:
            for pid, raw_text in items:
                cleaned = _clean_nfc(raw_text)
                digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
                cache_key = (pid, digest)
                cached = self._passage_cache.get(cache_key)
                if cached is not None:
                    self._passage_cache.move_to_end(cache_key)
                    results[pid] = cached
                else:
                    misses.append((pid, digest, f"passage: {cleaned}"))

            for offset in range(0, len(misses), _EMBED_BATCH_SIZE):
                chunk = misses[offset : offset + _EMBED_BATCH_SIZE]
                vecs = self._encode_texts([row[2] for row in chunk], is_query=False)
                for idx, (pid, digest, _) in enumerate(chunk):
                    vec = vecs[idx]
                    cache_key = (pid, digest)
                    self._passage_cache[cache_key] = vec
                    self._passage_cache.move_to_end(cache_key)
                    while len(self._passage_cache) > _PASSAGE_CACHE_MAX_ENTRIES:
                        self._passage_cache.popitem(last=False)
                    results[pid] = vec
        return results

    def score_passages(self, query: str, items: Sequence[tuple[str, str]]) -> dict[str, float]:
        q_vec = self.encode_query(query)
        if q_vec is None or not items:
            return {}
        p_vecs = self.encode_passages(items)
        np = self._np
        return {pid: float(np.dot(vec, q_vec)) for pid, vec in p_vecs.items()}


class LocalOnnxReranker:
    """Offline INT8 cross-encoder reranker (mmarco-mMiniLMv2-L12-H384-v1) on CPU ONNX Runtime."""

    def __init__(self, model_dir: Path, np_mod: Any, ort_mod: Any, tok_cls: Any) -> None:
        onnx_path = _pick_onnx_file(
            model_dir,
            ("model_quint8_avx2.onnx", "model_quantized.onnx", "model_int8.onnx", "model.onnx"),
        )
        tok_path = model_dir / "tokenizer.json"
        if onnx_path is None or not tok_path.is_file():
            raise FileNotFoundError(f"Missing ONNX reranker or tokenizer.json in {model_dir}")

        self._np = np_mod
        self._model_dir = model_dir
        self._session = _make_ort_session(onnx_path, ort_mod)
        self._input_names = {inp.name for inp in self._session.get_inputs()}

        self._tokenizer = tok_cls.from_file(str(tok_path))
        pad_id, pad_tok = _resolve_pad_token(model_dir, self._tokenizer)
        self._tokenizer.enable_truncation(max_length=384, strategy="only_second")
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_tok)
        self._lock = threading.Lock()

    def score_pairs(self, query: str, passages: Sequence[str]) -> list[float] | None:
        cleaned_q = _clean_nfc(query)
        if not cleaned_q or not passages:
            return None
        np = self._np
        indexed = [(idx, cleaned_q, _clean_nfc(p)) for idx, p in enumerate(passages)]
        indexed.sort(key=lambda item: len(item[2]))
        scores = [0.0] * len(passages)

        with self._lock:
            for offset in range(0, len(indexed), _RERANK_BATCH_SIZE):
                chunk = indexed[offset : offset + _RERANK_BATCH_SIZE]
                encodings = self._tokenizer.encode_batch([(q, text) for _, q, text in chunk])
                feed: dict[str, Any] = {}
                if "input_ids" in self._input_names:
                    feed["input_ids"] = np.asarray([enc.ids for enc in encodings], dtype=np.int64)
                if "attention_mask" in self._input_names:
                    feed["attention_mask"] = np.asarray(
                        [enc.attention_mask for enc in encodings], dtype=np.int64
                    )
                if "token_type_ids" in self._input_names:
                    feed["token_type_ids"] = np.asarray(
                        [enc.type_ids for enc in encodings], dtype=np.int64
                    )
                logits = np.asarray(self._session.run(None, feed)[0], dtype=np.float32)
                if logits.ndim == 2 and logits.shape[1] >= 2:
                    batch_scores = logits[:, 1]
                elif logits.ndim == 2:
                    batch_scores = logits[:, 0]
                else:
                    batch_scores = logits.reshape(-1)
                for (orig_idx, _, _), val in zip(chunk, batch_scores.tolist(), strict=True):
                    scores[orig_idx] = float(val)
        return scores


_SINGLETON_LOCK = threading.Lock()
_EMBEDDER_INSTANCE: LocalOnnxEmbedder | None = None
_EMBEDDER_INIT_ATTEMPTED = False
_RERANKER_INSTANCE: LocalOnnxReranker | None = None
_RERANKER_INIT_ATTEMPTED = False


def reset_local_onnx_engines() -> None:
    """Reset cached local ONNX singletons (primarily for tests/config changes)."""
    global _EMBEDDER_INSTANCE, _EMBEDDER_INIT_ATTEMPTED
    global _RERANKER_INSTANCE, _RERANKER_INIT_ATTEMPTED
    with _SINGLETON_LOCK:
        _EMBEDDER_INSTANCE = None
        _EMBEDDER_INIT_ATTEMPTED = False
        _RERANKER_INSTANCE = None
        _RERANKER_INIT_ATTEMPTED = False


def get_local_onnx_embedder() -> LocalOnnxEmbedder | None:
    """Return lazy-initialized local ONNX bi-encoder, or None when disabled/unavailable."""
    global _EMBEDDER_INSTANCE, _EMBEDDER_INIT_ATTEMPTED
    if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
        return None
    if _EMBEDDER_INIT_ATTEMPTED:
        return _EMBEDDER_INSTANCE
    with _SINGLETON_LOCK:
        if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
            return None
        if _EMBEDDER_INIT_ATTEMPTED:
            return _EMBEDDER_INSTANCE
        deps = _import_onnx_runtime()
        if deps is None:
            _EMBEDDER_INIT_ATTEMPTED = True
            return None
        model_dir = _resolve_model_dir(
            settings.LOCAL_EMBEDDING_MODEL_DIR, "multilingual-e5-small"
        )
        if model_dir is None:
            logger.debug("local_onnx_embedder_dir_not_found")
            _EMBEDDER_INIT_ATTEMPTED = True
            return None
        try:
            _EMBEDDER_INSTANCE = LocalOnnxEmbedder(model_dir, *deps)
        except Exception as exc:
            logger.warning("local_onnx_embedder_init_failed error=%s", type(exc).__name__)
            _EMBEDDER_INSTANCE = None
        finally:
            _EMBEDDER_INIT_ATTEMPTED = True
        return _EMBEDDER_INSTANCE


def get_local_onnx_reranker() -> LocalOnnxReranker | None:
    """Return lazy-initialized local ONNX reranker, or None when disabled/unavailable."""
    global _RERANKER_INSTANCE, _RERANKER_INIT_ATTEMPTED
    if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED or not settings.LOCAL_RERANKER_ENABLED:
        return None
    if _RERANKER_INIT_ATTEMPTED:
        return _RERANKER_INSTANCE
    with _SINGLETON_LOCK:
        if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED or not settings.LOCAL_RERANKER_ENABLED:
            return None
        if _RERANKER_INIT_ATTEMPTED:
            return _RERANKER_INSTANCE
        deps = _import_onnx_runtime()
        if deps is None:
            _RERANKER_INIT_ATTEMPTED = True
            return None
        model_dir = _resolve_model_dir(
            settings.LOCAL_RERANKER_MODEL_DIR, "mmarco-minilm-reranker"
        )
        if model_dir is None:
            logger.debug("local_onnx_reranker_dir_not_found")
            _RERANKER_INIT_ATTEMPTED = True
            return None
        try:
            _RERANKER_INSTANCE = LocalOnnxReranker(model_dir, *deps)
        except Exception as exc:
            logger.warning("local_onnx_reranker_init_failed error=%s", type(exc).__name__)
            _RERANKER_INSTANCE = None
        finally:
            _RERANKER_INIT_ATTEMPTED = True
        return _RERANKER_INSTANCE
