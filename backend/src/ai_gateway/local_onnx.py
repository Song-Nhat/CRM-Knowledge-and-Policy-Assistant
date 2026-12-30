"""Zero-egress manifest-driven ONNX bi-encoder & cross-encoder helpers (Spec 021, ANS 02)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.config import settings

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = _BACKEND_ROOT.parent
_PASSAGE_CACHE_MAX_ENTRIES = 1024
_EMBED_BATCH_SIZE = 8
_RERANK_BATCH_SIZE = 8
_HORIZ_WS_RE = re.compile(r"[ \t\f\v\u00a0]+")
_MULTI_NL_RE = re.compile(r"\n{2,}")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
_DEFAULT_FALLBACK_MIN_COSINE = 0.28
_DEFAULT_FALLBACK_MIN_LOGIT = -4.0
_DEFAULT_FALLBACK_RERANKER_MAX_LENGTH = 256


class ModelIntegrityError(RuntimeError):
    """Raised fail-closed on manifest validation, SHA-256 check, or strict startup failure."""


class CudaProbeError(RuntimeError):
    """Raised fail-closed when requested CUDA execution falls back or fails dummy tensor probing."""


@dataclass(frozen=True, slots=True)
class SlidingWindowConfig:
    """Bounds for conditional >512-token sliding-window inference (OPS 08)."""

    max_length: int = 512
    window_tokens: int = 360
    stride_tokens: int = 180
    query_max_tokens: int = 96
    header_max_tokens: int = 128
    passage_max_chars: int = 6000


class GpuRerankerFifoGuard:
    """Whole-query strict FIFO ticket scheduler preventing per-batch thread starvation."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._queue: deque[int] = deque()
        self._active = False
        self._next_ticket = 0

    def acquire_query_slot(self, timeout_seconds: float) -> int:
        timeout = max(0.01, float(timeout_seconds))
        deadline = time.monotonic() + timeout
        with self._condition:
            ticket = self._next_ticket
            self._next_ticket += 1
            self._queue.append(ticket)
            while self._active or self._queue[0] != ticket:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    try:
                        self._queue.remove(ticket)
                    except ValueError:
                        pass
                    self._condition.notify_all()
                    raise TimeoutError(
                        f"GPU reranker FIFO queue wait exceeded {timeout:.2f}s"
                    )
                self._condition.wait(timeout=remaining)
            self._active = True
            return ticket

    def release_query_slot(self, ticket: int) -> None:
        with self._condition:
            if self._queue and self._queue[0] == ticket:
                self._queue.popleft()
            else:
                try:
                    self._queue.remove(ticket)
                except ValueError:
                    pass
            self._active = False
            self._condition.notify_all()


def _clean_nfc(text: str) -> str:
    """Normalize Unicode NFC and collapse whitespace while preserving header newline."""
    norm = unicodedata.normalize("NFC", text or "").replace("\r\n", "\n").replace("\r", "\n")
    norm = _HORIZ_WS_RE.sub(" ", norm)
    norm = "\n".join(line.strip() for line in norm.split("\n"))
    return _MULTI_NL_RE.sub("\n", norm).strip()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_manifest_path(manifest_path: Path | None = None) -> Path | None:
    if manifest_path is not None:
        return manifest_path if manifest_path.is_file() else None
    configured = str(getattr(settings, "LOCAL_MODEL_MANIFEST_PATH", "models/model_manifest.json"))
    cfg_norm = configured.strip()
    candidates: list[Path] = []
    if cfg_norm:
        cfg_path = Path(cfg_norm)
        candidates.append(cfg_path)
        if not cfg_path.is_absolute():
            candidates.append(_BACKEND_ROOT / cfg_path)
    models_dir = Path(str(getattr(settings, "LOCAL_MODELS_DIR", "/opt/ckpa/models")))
    candidates.append(models_dir / "model_manifest.json")
    candidates.append(_BACKEND_ROOT / "models" / "model_manifest.json")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_manifest_v2(manifest_path: Path | None = None) -> dict[str, Any]:
    """Load and strictly validate ModelManifestV2 metadata."""
    resolved = _resolve_manifest_path(manifest_path)
    if resolved is None:
        raise ModelIntegrityError("Missing ONNX model manifest v2.0.")
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ModelIntegrityError(f"Unreadable ONNX manifest {resolved}: {exc}") from exc

    if not isinstance(data, dict) or str(data.get("schema_version") or "") != "2.0":
        raise ModelIntegrityError(
            f"Unsupported manifest schema_version={data.get('schema_version')!r}; expected '2.0'."
        )
    models = data.get("models")
    if not isinstance(models, list) or not models:
        raise ModelIntegrityError("Manifest 'models' must be a non-empty list.")

    seen_names: set[str] = set()
    for entry in models:
        if not isinstance(entry, dict):
            raise ModelIntegrityError("Manifest model entry must be a JSON object.")
        name = str(entry.get("name") or "").strip()
        if not name or name in seen_names:
            raise ModelIntegrityError(f"Invalid or duplicate manifest model name={name!r}.")
        seen_names.add(name)
        rev = str(entry.get("revision") or "").strip()
        if not _SHA40_RE.match(rev):
            raise ModelIntegrityError(f"Model {name!r} has non-immutable revision={rev!r}.")
        role = str(entry.get("role") or "")
        if role not in {"bi_encoder", "cross_encoder"}:
            raise ModelIntegrityError(f"Model {name!r} has invalid role={role!r}.")
        max_len = entry.get("max_length")
        if not isinstance(max_len, int) or isinstance(max_len, bool) or not (128 <= max_len <= 512):
            raise ModelIntegrityError(f"Model {name!r} has invalid max_length={max_len!r}.")
        provider_files = entry.get("provider_files")
        files = entry.get("files")
        if not isinstance(provider_files, dict) or not provider_files:
            raise ModelIntegrityError(f"Model {name!r} missing 'provider_files'.")
        if not isinstance(files, list) or not files:
            raise ModelIntegrityError(f"Model {name!r} missing 'files'.")
    return data


def _find_manifest_entry(manifest: dict[str, Any], name_or_dir: str) -> dict[str, Any] | None:
    models: list[dict[str, Any]] = manifest.get("models", [])
    for entry in models:
        if str(entry.get("name")) == name_or_dir:
            return entry
    return None


def verify_model_checksums(
    model_dir: Path,
    entry: dict[str, Any],
    *,
    execution_provider: str = "cpu",
) -> list[dict[str, str]]:
    """Fail-closed verification of file existence, byte length, and SHA-256 checksums."""
    provider_key = execution_provider.strip().lower() or "cpu"
    provider_files = dict(entry.get("provider_files") or {})
    active_onnx = str(provider_files.get(provider_key) or "")
    if not active_onnx:
        raise ModelIntegrityError(
            f"Model {entry.get('name')!r} has no provider_files entry for {provider_key!r}."
        )
    active_stem = Path(active_onnx).stem
    files = list(entry.get("files") or [])

    verified: list[dict[str, str]] = []
    saw_active_onnx = False
    for file_item in files:
        local_name = str(file_item.get("local_name") or "").strip()
        expected_size = file_item.get("size_bytes")
        expected_sha = str(file_item.get("sha256") or "").strip().lower()
        if (
            not local_name
            or ".." in Path(local_name).parts
            or Path(local_name).is_absolute()
            or not _SHA64_RE.match(expected_sha)
            or not isinstance(expected_size, int)
            or expected_size <= 0
        ):
            raise ModelIntegrityError(
                f"Invalid manifest checksum metadata for {entry.get('name')!r}: {local_name!r}."
            )

        is_onnx_binary = ".onnx" in Path(local_name).name
        is_active_artifact = local_name == active_onnx or local_name.startswith(
            f"{active_stem}.onnx"
        )
        if local_name == active_onnx:
            saw_active_onnx = True

        target = model_dir / local_name
        must_exist = (not is_onnx_binary) or is_active_artifact
        if not target.is_file():
            if must_exist:
                raise ModelIntegrityError(
                    f"Missing required model file for {entry.get('name')!r}: {target}"
                )
            continue

        actual_size = target.stat().st_size
        if actual_size != expected_size:
            raise ModelIntegrityError(
                f"Size mismatch for {target}: expected={expected_size}, actual={actual_size}"
            )
        actual_sha = _sha256_file(target)
        if actual_sha != expected_sha:
            raise ModelIntegrityError(
                f"SHA-256 mismatch for {target}: expected={expected_sha}, actual={actual_sha}"
            )
        verified.append({"local_name": local_name, "sha256": actual_sha})

    if not saw_active_onnx:
        model_name = entry.get("name")
        raise ModelIntegrityError(
            f"Active ONNX file {active_onnx!r} missing from manifest 'files' for {model_name!r}."
        )
    return verified


def _candidate_model_dirs(configured: str, default_subdir: str) -> list[Path]:
    configured_norm = configured.strip().replace("\\", "/").rstrip("/")
    default_rel = f"models/{default_subdir}"
    candidates: list[Path] = []
    if configured_norm:
        cfg_path = Path(configured.strip())
        candidates.append(cfg_path)
        if not cfg_path.is_absolute():
            candidates.append(_BACKEND_ROOT / cfg_path)
            candidates.append(_REPO_ROOT / cfg_path)
    if not configured_norm or configured_norm == default_rel:
        models_dir = Path(str(getattr(settings, "LOCAL_MODELS_DIR", "/opt/ckpa/models")))
        candidates.append(models_dir / default_subdir)
        candidates.append(_BACKEND_ROOT / "models" / default_subdir)

    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def _resolve_model_dir(configured: str, default_subdir: str) -> Path | None:
    """Resolve local ONNX model directory containing tokenizer.json and ONNX weights."""
    for candidate in _candidate_model_dirs(configured, default_subdir):
        if not candidate.is_dir():
            continue
        if (candidate / "tokenizer.json").is_file() and any(candidate.glob("*.onnx")):
            return candidate
    return None


def _pick_existing_dir(configured: str, default_subdir: str) -> Path | None:
    for candidate in _candidate_model_dirs(configured, default_subdir):
        if candidate.is_dir():
            return candidate
    return None


def _resolve_pad_token(model_dir: Path, tokenizer: Any) -> tuple[int, str]:
    """Resolve PAD token cleanly, never binding BOS/CLS ID 0 (e.g. '<s>') when <pad> exists."""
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

    forbidden_ids = {
        tid
        for tok in ("<s>", "[CLS]", "<unk>", "</s>", "[SEP]")
        if isinstance((tid := tokenizer.token_to_id(tok)), int)
    }

    if pad_id is not None and pad_id not in forbidden_ids:
        for tok in ("<pad>", "[PAD]"):
            tok_id = tokenizer.token_to_id(tok)
            if isinstance(tok_id, int) and tok_id == pad_id:
                return tok_id, tok

    for tok in ("<pad>", "[PAD]"):
        tok_id = tokenizer.token_to_id(tok)
        if isinstance(tok_id, int) and tok_id >= 0:
            return tok_id, tok

    if pad_id is not None and pad_id not in forbidden_ids:
        decoded = tokenizer.id_to_token(pad_id)
        if isinstance(decoded, str) and decoded:
            return pad_id, decoded
        return pad_id, "<pad>"
    return 1, "<pad>"


def _make_ort_session(
    onnx_path: Path,
    ort_module: Any,
    np_module: Any,
    *,
    execution_provider: str = "cpu",
    gpu_mem_limit_mb: int = 2560,
) -> tuple[Any, str]:
    opts = ort_module.SessionOptions()
    cpu_count = os.cpu_count() or 2
    opts.intra_op_num_threads = max(1, min(int(settings.LOCAL_ONNX_INTRA_THREADS), cpu_count))
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = True
    opts.enable_mem_pattern = True
    opts.graph_optimization_level = ort_module.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3

    provider_req = execution_provider.strip().lower() or "cpu"
    if provider_req == "cuda":
        cuda_opts = {
            "device_id": 0,
            "gpu_mem_limit": max(512, int(gpu_mem_limit_mb)) * 1024 * 1024,
            "arena_extend_strategy": "kSameAsRequested",
            "cudnn_conv_algo_search": "HEURISTIC",
        }
        sess = ort_module.InferenceSession(
            str(onnx_path),
            sess_options=opts,
            providers=[("CUDAExecutionProvider", cuda_opts), "CPUExecutionProvider"],
        )
        active = str(sess.get_providers()[0])
        if active != "CUDAExecutionProvider":
            raise CudaProbeError(
                f"CUDA execution requested but ORT active provider fell back to {active!r}."
            )
        inp_names = {inp.name for inp in sess.get_inputs()}
        feed: dict[str, Any] = {}
        dummy_ids = np_module.ones((2, 16), dtype=np_module.int64)
        dummy_mask = np_module.ones((2, 16), dtype=np_module.int64)
        if "input_ids" in inp_names:
            feed["input_ids"] = dummy_ids
        if "attention_mask" in inp_names:
            feed["attention_mask"] = dummy_mask
        if "token_type_ids" in inp_names:
            feed["token_type_ids"] = np_module.zeros((2, 16), dtype=np_module.int64)
        probe_out = np_module.asarray(sess.run(None, feed)[0], dtype=np_module.float32)
        if not np_module.isfinite(probe_out).all():
            raise CudaProbeError("CUDA dummy forward probe returned non-finite/NaN output.")
        return sess, active

    sess = ort_module.InferenceSession(
        str(onnx_path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    return sess, str(sess.get_providers()[0])


def _import_onnx_runtime() -> tuple[Any, Any, Any] | None:
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as exc:
        logger.debug("local_onnx_runtime_dependencies_missing error=%s", exc)
        return None
    return np, ort, Tokenizer


def _probe_special_layout(tokenizer: Any) -> tuple[list[int], list[int], list[int]]:
    """Discover [CLS]/[BOS], mid-pair separator(s), and trailing [SEP]/[EOS] token IDs."""
    try:
        single = list(tokenizer.encode("", add_special_tokens=True).ids)
        pair = list(tokenizer.encode("", "", add_special_tokens=True).ids)
    except Exception:
        return [], [], []
    if len(single) < 2 or len(pair) < 3:
        return [], [], []
    cls_prefix = [int(single[0])]
    sep_suffix = [int(single[-1])]
    mid_seps = [int(x) for x in pair[1:-1]]
    return cls_prefix, mid_seps, sep_suffix


def _slice_sliding_windows(
    tokens: list[int], *, window_cap: int, stride_tokens: int
) -> list[list[int]]:
    if not tokens:
        return [[]]
    cap = max(1, int(window_cap))
    step = max(1, min(int(stride_tokens), cap))
    chunks: list[list[int]] = []
    pos = 0
    while pos < len(tokens):
        chunk = tokens[pos : pos + cap]
        chunks.append(chunk)
        if pos + cap >= len(tokens):
            break
        pos += step
    return chunks


class LocalOnnxEmbedder:
    """Manifest-driven offline bi-encoder with dynamic padding & conditional sliding window."""

    _cache_epoch: int = 0

    def __init__(
        self,
        model_dir: Path,
        manifest_entry: dict[str, Any],
        np_mod: Any,
        ort_mod: Any,
        tok_cls: Any,
        *,
        verified_files: Sequence[dict[str, str]] | None = None,
    ) -> None:
        self._meta = dict(manifest_entry)
        provider_files = dict(self._meta.get("provider_files") or {})
        onnx_name = str(provider_files.get("cpu") or "")
        onnx_path = model_dir / onnx_name
        tok_path = model_dir / "tokenizer.json"
        if not onnx_name or not onnx_path.is_file() or not tok_path.is_file():
            raise ModelIntegrityError(
                f"Missing required CPU ONNX ({onnx_name!r}) or tokenizer.json in {model_dir}"
            )

        self._np = np_mod
        self._model_dir = model_dir
        self._model_name = str(self._meta["name"])
        self._revision = str(self._meta["revision"])
        self._onnx_filename = onnx_name
        file_shas = {f["local_name"]: f["sha256"] for f in (verified_files or [])}
        self._onnx_sha256 = file_shas.get(onnx_name) or _sha256_file(onnx_path)
        self._session, self.active_provider = _make_ort_session(
            onnx_path, ort_mod, np_mod, execution_provider="cpu"
        )
        self._input_names = {inp.name for inp in self._session.get_inputs()}

        self._pooling_mode = str(self._meta.get("pooling_mode") or "cls").strip().lower()
        if self._pooling_mode not in {"cls", "mean"}:
            raise ModelIntegrityError(f"Unsupported pooling_mode={self._pooling_mode!r}")
        self._normalize = bool(self._meta.get("normalize_embeddings", True))
        self._q_prefix = str(self._meta.get("query_prefix") or "")
        self._p_prefix = str(self._meta.get("passage_prefix") or "")
        max_len = int(self._meta.get("max_length") or 512)
        h_cap = 128 if max_len >= 512 else min(128, max(16, max_len // 4))
        w_cap = 360 if max_len >= 512 else min(360, max(32, max_len - h_cap - 4))
        s_tok = 180 if max_len >= 512 else min(180, max(16, w_cap // 2))
        self._window_cfg = SlidingWindowConfig(
            max_length=max_len,
            window_tokens=w_cap,
            stride_tokens=s_tok,
            header_max_tokens=h_cap,
            passage_max_chars=max(512, int(getattr(settings, "PASSAGE_MAX_CHARS", 6000))),
        )

        self._tokenizer = tok_cls.from_file(str(tok_path))
        self._pad_id, _ = _resolve_pad_token(model_dir, self._tokenizer)
        self._tokenizer.no_padding()
        self._tokenizer.no_truncation()
        self._cls_prefix, _, self._sep_suffix = _probe_special_layout(self._tokenizer)

        self._passage_cache: OrderedDict[tuple[str, str], Any] = OrderedDict()
        self._cache_epoch: int = 0
        self._lock = threading.Lock()

    def _run_id_sequences(self, seqs: Sequence[tuple[list[int], list[int]]]) -> Any:
        np = self._np
        max_len = min(
            self._window_cfg.max_length,
            max((len(ids) for ids, _ in seqs), default=1),
        )
        bsz = len(seqs)
        input_ids = np.full((bsz, max_len), self._pad_id, dtype=np.int64)
        attention_mask = np.zeros((bsz, max_len), dtype=np.int64)
        type_ids = np.zeros((bsz, max_len), dtype=np.int64)
        for row_i, (ids, t_ids) in enumerate(seqs):
            n = min(len(ids), max_len)
            input_ids[row_i, :n] = ids[:n]
            attention_mask[row_i, :n] = 1
            if t_ids:
                m = min(len(t_ids), n)
                type_ids[row_i, :m] = t_ids[:m]

        feed: dict[str, Any] = {}
        if "input_ids" in self._input_names:
            feed["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = type_ids

        token_embeddings = self._session.run(None, feed)[0]
        if self._pooling_mode == "cls":
            pooled = token_embeddings[:, 0, :]
        else:
            mask_expanded = attention_mask[:, :, None].astype(np.float32)
            masked_embeddings = np.where(mask_expanded > 0.0, token_embeddings, np.float32(0.0))
            summed = masked_embeddings.sum(axis=1)
            counts = np.clip(mask_expanded.sum(axis=1), a_min=1e-9, a_max=None)
            pooled = summed / counts

        if not np.isfinite(pooled).all():
            logger.warning("local_embedder_non_finite_output_sanitized batch_size=%d", bsz)
            pooled = np.nan_to_num(pooled, nan=0.0, posinf=0.0, neginf=0.0)

        if self._normalize:
            norms = np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), a_min=1e-12, a_max=None)
            pooled = pooled / norms
        return pooled.astype(np.float32)

    def _build_passage_windows(self, prefixed_text: str) -> list[tuple[list[int], list[int]]]:
        cfg = self._window_cfg
        full_enc = self._tokenizer.encode(prefixed_text, add_special_tokens=True)
        full_ids = [int(x) for x in full_enc.ids]
        if len(full_ids) <= cfg.max_length:
            return [(full_ids, [int(x) for x in full_enc.type_ids])]

        if "\n" in prefixed_text:
            header_part, body_part = prefixed_text.split("\n", 1)
            header_raw = f"{header_part}\n"
        else:
            header_raw, body_part = "", prefixed_text

        header_ids = (
            [int(x) for x in self._tokenizer.encode(header_raw, add_special_tokens=False).ids][
                : cfg.header_max_tokens
            ]
            if header_raw
            else []
        )
        body_ids = [int(x) for x in self._tokenizer.encode(body_part, add_special_tokens=False).ids]
        overhead = len(self._cls_prefix) + len(self._sep_suffix)
        avail = max(16, cfg.max_length - overhead - len(header_ids))
        body_cap = min(cfg.window_tokens, avail)
        windows = _slice_sliding_windows(
            body_ids, window_cap=body_cap, stride_tokens=cfg.stride_tokens
        )
        seqs: list[tuple[list[int], list[int]]] = []
        for win in windows:
            ids = [*self._cls_prefix, *header_ids, *win, *self._sep_suffix]
            seqs.append((ids[: cfg.max_length], [0] * min(len(ids), cfg.max_length)))
        return seqs

    def encode_query(self, query: str) -> Any | None:
        cleaned = _clean_nfc(query)
        if not cleaned:
            return None
        with self._lock:
            enc = self._tokenizer.encode(f"{self._q_prefix}{cleaned}", add_special_tokens=True)
            ids = [int(x) for x in enc.ids][: self._window_cfg.max_length]
            t_ids = [int(x) for x in enc.type_ids][: self._window_cfg.max_length]
            vecs = self._run_id_sequences([(ids, t_ids)])
        return vecs[0]

    def encode_passages(self, items: Sequence[tuple[str, str]]) -> dict[str, Any]:
        """Encode passages into cached 2D (n_windows, dim) normalized float32 matrices."""
        if not items:
            return {}
        np = self._np
        cfg = self._window_cfg
        results: dict[str, Any] = {}
        misses: list[tuple[str, str, list[tuple[list[int], list[int]]]]] = []

        with self._lock:
            start_epoch = self._cache_epoch
            for pid, raw_text in items:
                cleaned = _clean_nfc(raw_text)[: cfg.passage_max_chars]
                digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
                cache_key = (pid, digest)
                cached = self._passage_cache.get(cache_key)
                if cached is not None:
                    self._passage_cache.move_to_end(cache_key)
                    results[pid] = cached
                else:
                    seqs = self._build_passage_windows(f"{self._p_prefix}{cleaned}")
                    misses.append((pid, digest, seqs))

        if misses:
            flat_tasks: list[tuple[int, int, list[int], list[int]]] = []
            for item_idx, (_, _, seqs) in enumerate(misses):
                for win_idx, (ids, t_ids) in enumerate(seqs):
                    flat_tasks.append((item_idx, win_idx, ids, t_ids))
            flat_tasks.sort(key=lambda row: len(row[2]))

            window_vecs: list[list[Any]] = [[None] * len(m[2]) for m in misses]
            for off in range(0, len(flat_tasks), _EMBED_BATCH_SIZE):
                batch = flat_tasks[off : off + _EMBED_BATCH_SIZE]
                # Release lock between batches so concurrent encode_query waits at most one batch.
                with self._lock:
                    vecs = self._run_id_sequences([(row[2], row[3]) for row in batch])
                for row_i, (item_idx, win_idx, _, _) in enumerate(batch):
                    window_vecs[item_idx][win_idx] = vecs[row_i]

            computed: list[tuple[str, str, Any]] = [
                (pid, digest, np.stack(window_vecs[item_idx], axis=0).astype(np.float32))
                for item_idx, (pid, digest, _) in enumerate(misses)
            ]
            with self._lock:
                # Guard against TOCTOU resurrection if a passage was evicted mid-encode.
                if self._cache_epoch == start_epoch:
                    for pid, digest, mat in computed:
                        cache_key = (pid, digest)
                        self._passage_cache[cache_key] = mat
                        self._passage_cache.move_to_end(cache_key)
                        while len(self._passage_cache) > _PASSAGE_CACHE_MAX_ENTRIES:
                            self._passage_cache.popitem(last=False)
            for pid, _, mat in computed:
                results[pid] = mat
        return results

    def evict_passages(self, passage_ids: Iterable[str]) -> int:
        """Evict cached embeddings for passage_ids and bump epoch to block in-flight writes."""
        targets = {pid for pid in passage_ids if pid}
        if not targets:
            return 0
        with self._lock:
            keys_to_delete = [key for key in self._passage_cache if key[0] in targets]
            for key in keys_to_delete:
                del self._passage_cache[key]
            # Always bump epoch when targets is non-empty to block TOCTOU writes.
            self._cache_epoch += 1
            return len(keys_to_delete)

    def clear_passage_cache(self) -> int:
        """Clear all cached passage embeddings and bump epoch to block in-flight writes."""
        with self._lock:
            count = len(self._passage_cache)
            self._passage_cache.clear()
            self._cache_epoch += 1
            return count

    def score_passages(self, query: str, items: Sequence[tuple[str, str]]) -> dict[str, float]:
        q_vec = self.encode_query(query)
        if q_vec is None or not items:
            return {}
        p_vecs = self.encode_passages(items)
        np = self._np
        scores: dict[str, float] = {}
        for pid, mat in p_vecs.items():
            if getattr(mat, "ndim", 1) == 1:
                scores[pid] = float(np.dot(mat, q_vec))
            else:
                scores[pid] = float(np.max(mat @ q_vec))
        return scores


class LocalOnnxReranker:
    """Manifest-driven cross-encoder with dynamic padding, sliding window & whole-query FIFO."""

    def __init__(
        self,
        model_dir: Path,
        manifest_entry: dict[str, Any],
        np_mod: Any,
        ort_mod: Any,
        tok_cls: Any,
        *,
        execution_provider: str = "cpu",
        verified_files: Sequence[dict[str, str]] | None = None,
    ) -> None:
        self._meta = dict(manifest_entry)
        provider_req = execution_provider.strip().lower() or "cpu"
        provider_files = dict(self._meta.get("provider_files") or {})
        onnx_name = str(provider_files.get(provider_req) or "")
        onnx_path = model_dir / onnx_name
        tok_path = model_dir / "tokenizer.json"
        if not onnx_name or not onnx_path.is_file() or not tok_path.is_file():
            raise ModelIntegrityError(
                f"Missing reranker ONNX ({onnx_name!r}) or tokenizer.json in {model_dir}"
            )

        self._np = np_mod
        self._model_dir = model_dir
        self._model_name = str(self._meta["name"])
        self._revision = str(self._meta["revision"])
        self._onnx_filename = onnx_name
        file_shas = {f["local_name"]: f["sha256"] for f in (verified_files or [])}
        self._onnx_sha256 = file_shas.get(onnx_name) or _sha256_file(onnx_path)
        self._session, self.active_provider = _make_ort_session(
            onnx_path,
            ort_mod,
            np_mod,
            execution_provider=provider_req,
            gpu_mem_limit_mb=int(getattr(settings, "LOCAL_GPU_MEM_LIMIT_MB", 2560)),
        )
        self._input_names = {inp.name for inp in self._session.get_inputs()}

        rerank_max_len = effective_reranker_max_length(self._meta)
        q_cap = 96 if rerank_max_len >= 512 else min(96, max(24, rerank_max_len // 4))
        h_cap = 128 if rerank_max_len >= 512 else min(128, max(24, rerank_max_len // 4))
        w_cap = 360 if rerank_max_len >= 512 else min(360, max(48, rerank_max_len - 48))
        s_tok = 180 if rerank_max_len >= 512 else min(180, max(24, w_cap // 2))
        self._window_cfg = SlidingWindowConfig(
            max_length=rerank_max_len,
            window_tokens=w_cap,
            stride_tokens=s_tok,
            query_max_tokens=q_cap,
            header_max_tokens=h_cap,
            passage_max_chars=max(512, int(getattr(settings, "PASSAGE_MAX_CHARS", 6000))),
        )
        self._tokenizer = tok_cls.from_file(str(tok_path))
        self._pad_id, _ = _resolve_pad_token(model_dir, self._tokenizer)
        self._tokenizer.no_padding()
        self._tokenizer.no_truncation()
        self._cls_prefix, self._mid_seps, self._sep_suffix = _probe_special_layout(
            self._tokenizer
        )

        self._tok_lock = threading.Lock()
        self._fifo_guard = GpuRerankerFifoGuard()
        self._lock = threading.Lock()

    def _expand_pair_windows(
        self, query_text: str, passage_text: str, enc: Any
    ) -> list[tuple[list[int], list[int]]]:
        cfg = getattr(self, "_window_cfg", SlidingWindowConfig())
        enc_ids = [int(x) for x in enc.ids]
        enc_tids = [int(x) for x in getattr(enc, "type_ids", [0] * len(enc_ids))]
        if len(enc_ids) <= cfg.max_length:
            return [(enc_ids, enc_tids)]

        q_enc = self._tokenizer.encode(query_text, add_special_tokens=False)
        q_ids = [int(x) for x in q_enc.ids][: cfg.query_max_tokens]

        if "\n" in passage_text:
            header_raw, body_raw = passage_text.split("\n", 1)
            header_str = f"{header_raw}\n"
        else:
            header_str, body_raw = "", passage_text

        h_ids = (
            [int(x) for x in self._tokenizer.encode(header_str, add_special_tokens=False).ids][
                : cfg.header_max_tokens
            ]
            if header_str
            else []
        )
        b_ids = [int(x) for x in self._tokenizer.encode(body_raw, add_special_tokens=False).ids]
        cls_prefix = getattr(self, "_cls_prefix", [])
        mid_seps = getattr(self, "_mid_seps", [])
        sep_suffix = getattr(self, "_sep_suffix", [])
        overhead = len(cls_prefix) + len(mid_seps) + len(sep_suffix)
        avail = max(16, cfg.max_length - overhead - len(q_ids) - len(h_ids))
        body_cap = min(cfg.window_tokens, avail)
        chunks = _slice_sliding_windows(
            b_ids, window_cap=body_cap, stride_tokens=cfg.stride_tokens
        )
        second_type = 1 if (len(mid_seps) == 1 and mid_seps == sep_suffix) else 0
        out: list[tuple[list[int], list[int]]] = []
        for win in chunks:
            p_part = [*h_ids, *win]
            ids = [*cls_prefix, *q_ids, *mid_seps, *p_part, *sep_suffix]
            t_ids = [0] * (len(cls_prefix) + len(q_ids) + len(mid_seps)) + [second_type] * (
                len(p_part) + len(sep_suffix)
            )
            out.append((ids[: cfg.max_length], t_ids[: cfg.max_length]))
        return out

    def _run_batch(self, batch: Sequence[tuple[int, list[int], list[int]]]) -> list[float]:
        np = self._np
        cfg = getattr(self, "_window_cfg", SlidingWindowConfig())
        pad_id = int(getattr(self, "_pad_id", 1))
        max_len = min(cfg.max_length, max((len(row[1]) for row in batch), default=1))
        bsz = len(batch)
        input_ids = np.full((bsz, max_len), pad_id, dtype=np.int64)
        attention_mask = np.zeros((bsz, max_len), dtype=np.int64)
        type_ids = np.zeros((bsz, max_len), dtype=np.int64)
        for row_i, (_, ids, t_ids) in enumerate(batch):
            n = min(len(ids), max_len)
            input_ids[row_i, :n] = ids[:n]
            attention_mask[row_i, :n] = 1
            if t_ids:
                m = min(len(t_ids), n)
                type_ids[row_i, :m] = t_ids[:m]

        feed: dict[str, Any] = {}
        if "input_ids" in self._input_names:
            feed["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = type_ids

        logits = np.asarray(self._session.run(None, feed)[0], dtype=np.float32)
        if not np.isfinite(logits).all():
            raise RuntimeError("Non-finite NaN/Inf logits returned by ONNX cross-encoder.")
        if logits.ndim == 2 and logits.shape[1] >= 2:
            batch_scores = logits[:, 1]
        elif logits.ndim == 2:
            batch_scores = logits[:, 0]
        else:
            batch_scores = logits.reshape(-1)
        return [float(val) for val in batch_scores.tolist()]

    def score_pairs(self, query: str, passages: Sequence[str]) -> list[float] | None:
        cleaned_q = _clean_nfc(query)
        if not cleaned_q or not passages:
            return None

        cfg = getattr(self, "_window_cfg", SlidingWindowConfig())
        cleaned_passages = [_clean_nfc(p)[: cfg.passage_max_chars] for p in passages]
        indexed_texts = sorted(enumerate(cleaned_passages), key=lambda item: len(item[1]))

        tok_lock = getattr(self, "_tok_lock", None) or getattr(self, "_lock", None)
        if tok_lock is None:
            tok_lock = threading.Lock()
            self._tok_lock = tok_lock

        window_tasks: list[tuple[int, list[int], list[int]]] = []
        with tok_lock:
            for off in range(0, len(indexed_texts), _RERANK_BATCH_SIZE):
                text_chunk = indexed_texts[off : off + _RERANK_BATCH_SIZE]
                encs = self._tokenizer.encode_batch([(cleaned_q, p_txt) for _, p_txt in text_chunk])
                for (orig_idx, p_txt), enc in zip(text_chunk, encs, strict=True):
                    for w_ids, w_tids in self._expand_pair_windows(cleaned_q, p_txt, enc):
                        window_tasks.append((orig_idx, w_ids, w_tids))

        # Preserve strict length-sorted ordering when sliding window created multi-chunks
        if len(window_tasks) > len(cleaned_passages):
            window_tasks.sort(key=lambda row: len(row[1]))

        fifo_guard: GpuRerankerFifoGuard | None = getattr(self, "_fifo_guard", None)
        best_scores: list[float | None] = [None] * len(cleaned_passages)

        if fifo_guard is not None:
            timeout = float(getattr(settings, "LOCAL_RERANKER_QUEUE_TIMEOUT_SECONDS", 5.0))
            try:
                ticket = fifo_guard.acquire_query_slot(timeout)
            except TimeoutError:
                logger.warning("reranker_queue_timeout timeout_seconds=%.2f", timeout)
                return None
            try:
                for off in range(0, len(window_tasks), _RERANK_BATCH_SIZE):
                    batch = window_tasks[off : off + _RERANK_BATCH_SIZE]
                    vals = self._run_batch(batch)
                    for (orig_idx, _, _), val in zip(batch, vals, strict=True):
                        prev = best_scores[orig_idx]
                        if prev is None or val > prev:
                            best_scores[orig_idx] = val
            except RuntimeError as exc:
                logger.warning("reranker_inference_failed error=%s", exc)
                return None
            finally:
                fifo_guard.release_query_slot(ticket)
        else:
            fallback_lock = getattr(self, "_lock", None) or threading.Lock()
            with fallback_lock:
                try:
                    for off in range(0, len(window_tasks), _RERANK_BATCH_SIZE):
                        batch = window_tasks[off : off + _RERANK_BATCH_SIZE]
                        vals = self._run_batch(batch)
                        for (orig_idx, _, _), val in zip(batch, vals, strict=True):
                            prev = best_scores[orig_idx]
                            if prev is None or val > prev:
                                best_scores[orig_idx] = val
                except RuntimeError as exc:
                    logger.warning("reranker_inference_failed error=%s", exc)
                    return None

        return [float(s if s is not None else 0.0) for s in best_scores]


_SINGLETON_LOCK = threading.Lock()
_EMBEDDER_INSTANCE: LocalOnnxEmbedder | None = None
_EMBEDDER_INIT_ATTEMPTED = False
_RERANKER_INSTANCE: LocalOnnxReranker | None = None
_RERANKER_INIT_ATTEMPTED = False
_ACTIVE_BI_ENTRY: dict[str, Any] | None = None
_ACTIVE_RERANK_ENTRY: dict[str, Any] | None = None
_CHECKSUM_VERIFIED = False


def reset_local_onnx_engines() -> None:
    """Reset cached local ONNX singletons and manifest status (primarily for tests)."""
    global _EMBEDDER_INSTANCE, _EMBEDDER_INIT_ATTEMPTED
    global _RERANKER_INSTANCE, _RERANKER_INIT_ATTEMPTED
    global _ACTIVE_BI_ENTRY, _ACTIVE_RERANK_ENTRY, _CHECKSUM_VERIFIED
    with _SINGLETON_LOCK:
        _EMBEDDER_INSTANCE = None
        _EMBEDDER_INIT_ATTEMPTED = False
        _RERANKER_INSTANCE = None
        _RERANKER_INIT_ATTEMPTED = False
        _ACTIVE_BI_ENTRY = None
        _ACTIVE_RERANK_ENTRY = None
        _CHECKSUM_VERIFIED = False


def _entry_by_role_or_dir(manifest: dict[str, Any], model_dir: Path, role: str) -> dict[str, Any]:
    by_name = _find_manifest_entry(manifest, model_dir.name)
    if by_name is not None and str(by_name.get("role")) == role:
        return by_name
    for entry in manifest.get("models", []):
        if str(entry.get("role")) == role:
            return dict(entry)
    raise ModelIntegrityError(f"Manifest v2.0 has no entry for role={role!r} ({model_dir.name!r}).")


def effective_min_cosine(manifest_entry: dict[str, Any] | None = None) -> float:
    """Resolve active bi-encoder OOS floor: settings override -> manifest -> fallback default."""
    override = getattr(settings, "LOCAL_EMBEDDING_MIN_COSINE", None)
    if override is not None:
        return float(override)
    entry = manifest_entry or _ACTIVE_BI_ENTRY
    if entry is None:
        try:
            manifest = load_manifest_v2()
            entry = next(
                (m for m in manifest.get("models", []) if m.get("role") == "bi_encoder"), None
            )
        except Exception:
            entry = None
    if isinstance(entry, dict) and isinstance(entry.get("min_cosine"), int | float):
        return float(entry["min_cosine"])
    logger.warning("local_embedding_min_cosine_fallback value=%.2f", _DEFAULT_FALLBACK_MIN_COSINE)
    return _DEFAULT_FALLBACK_MIN_COSINE


def effective_min_logit(manifest_entry: dict[str, Any] | None = None) -> float:
    """Resolve active cross-encoder OOS logit floor: settings override -> manifest -> default."""
    override = getattr(settings, "LOCAL_RERANKER_MIN_LOGIT", None)
    if override is not None:
        return float(override)
    entry = manifest_entry or _ACTIVE_RERANK_ENTRY
    if entry is None:
        try:
            manifest = load_manifest_v2()
            entry = next(
                (m for m in manifest.get("models", []) if m.get("role") == "cross_encoder"), None
            )
        except Exception:
            entry = None
    if isinstance(entry, dict) and isinstance(entry.get("min_logit"), int | float):
        return float(entry["min_logit"])
    logger.warning("local_reranker_min_logit_fallback value=%.2f", _DEFAULT_FALLBACK_MIN_LOGIT)
    return _DEFAULT_FALLBACK_MIN_LOGIT


def effective_reranker_max_length(manifest_entry: dict[str, Any] | None = None) -> int:
    """Resolve active cross-encoder max_length: settings override -> manifest -> 256."""
    override = getattr(settings, "LOCAL_RERANKER_MAX_LENGTH", None)
    if override is not None and not isinstance(override, bool):
        return max(128, min(512, int(override)))
    entry = manifest_entry or _ACTIVE_RERANK_ENTRY
    if entry is None:
        try:
            manifest = load_manifest_v2()
            entry = next(
                (m for m in manifest.get("models", []) if m.get("role") == "cross_encoder"), None
            )
        except Exception:
            entry = None
    if isinstance(entry, dict):
        raw_len = entry.get("max_length")
        if isinstance(raw_len, int) and not isinstance(raw_len, bool):
            return max(128, min(512, raw_len))
    return _DEFAULT_FALLBACK_RERANKER_MAX_LENGTH


def get_runtime_manifest_status() -> dict[str, Any]:
    """Return sanitized runtime attestation fields for CLI, Celery worker, and /health/ready."""
    manifest_ver = "unavailable"
    try:
        manifest = load_manifest_v2()
        manifest_ver = str(manifest.get("schema_version") or "unavailable")
    except Exception:
        manifest_ver = "unavailable"

    emb = _EMBEDDER_INSTANCE
    rer = _RERANKER_INSTANCE
    return {
        "manifest_schema_version": manifest_ver,
        "active_bi_encoder": emb._model_name if emb is not None else None,
        "bi_encoder_revision": emb._revision if emb is not None else None,
        "bi_encoder_file": emb._onnx_filename if emb is not None else None,
        "bi_encoder_sha256": emb._onnx_sha256 if emb is not None else None,
        "bi_encoder_provider": emb.active_provider if emb is not None else None,
        "reranker_enabled": bool(settings.LOCAL_RERANKER_ENABLED),
        "active_reranker": rer._model_name if rer is not None else None,
        "reranker_revision": rer._revision if rer is not None else None,
        "reranker_file": rer._onnx_filename if rer is not None else None,
        "reranker_sha256": rer._onnx_sha256 if rer is not None else None,
        "reranker_provider": rer.active_provider if rer is not None else None,
        "rerank_fusion_mode": str(settings.RETRIEVAL_RERANK_FUSION_MODE),
        "rerank_candidates": int(settings.RETRIEVAL_RERANK_CANDIDATES),
        "max_length": int(emb._window_cfg.max_length if emb is not None else 512),
        "reranker_max_length": int(
            rer._window_cfg.max_length
            if rer is not None
            else effective_reranker_max_length()
        ),
        "sliding_window_enabled": True,
        "checksum_verified": bool(_CHECKSUM_VERIFIED and emb is not None),
    }


def get_local_onnx_embedder() -> LocalOnnxEmbedder | None:
    """Return lazy-initialized local ONNX bi-encoder; fails closed on tamper or strict missing."""
    global _EMBEDDER_INSTANCE, _EMBEDDER_INIT_ATTEMPTED, _ACTIVE_BI_ENTRY, _CHECKSUM_VERIFIED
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

        existing_dir = _pick_existing_dir(
            settings.LOCAL_EMBEDDING_MODEL_DIR, "vietnamese-embedding"
        )
        strict = bool(getattr(settings, "LOCAL_ONNX_STRICT_STARTUP", False))
        if existing_dir is None:
            _EMBEDDER_INIT_ATTEMPTED = True
            if strict:
                raise ModelIntegrityError(
                    f"Required bi-encoder model directory not found: "
                    f"{settings.LOCAL_EMBEDDING_MODEL_DIR!r}"
                )
            logger.debug("local_onnx_embedder_dir_not_found")
            return None

        try:
            manifest = load_manifest_v2()
            entry = _entry_by_role_or_dir(manifest, existing_dir, "bi_encoder")
            verified = verify_model_checksums(existing_dir, entry, execution_provider="cpu")
            _ACTIVE_BI_ENTRY = entry
            _EMBEDDER_INSTANCE = LocalOnnxEmbedder(
                existing_dir, entry, *deps, verified_files=verified
            )
            _CHECKSUM_VERIFIED = True
        except ModelIntegrityError:
            _EMBEDDER_INSTANCE = None
            _CHECKSUM_VERIFIED = False
            raise
        except Exception as exc:
            logger.warning("local_onnx_embedder_init_failed error=%s", type(exc).__name__)
            _EMBEDDER_INSTANCE = None
            _CHECKSUM_VERIFIED = False
        finally:
            _EMBEDDER_INIT_ATTEMPTED = True
        return _EMBEDDER_INSTANCE


def evict_loaded_embedder_passages(passage_ids: Iterable[str] | None = None) -> int:
    """Evict cached passages on an already-loaded embedder without triggering lazy init."""
    with _SINGLETON_LOCK:
        embedder = _EMBEDDER_INSTANCE
    if embedder is None:
        return 0
    if passage_ids is None:
        return embedder.clear_passage_cache()
    return embedder.evict_passages(passage_ids)


def get_local_onnx_reranker() -> LocalOnnxReranker | None:
    """Return lazy-initialized optional cross-encoder reranker; fails closed on tamper/CUDA err."""
    global _RERANKER_INSTANCE, _RERANKER_INIT_ATTEMPTED, _ACTIVE_RERANK_ENTRY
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

        provider = str(getattr(settings, "LOCAL_ONNX_EXECUTION_PROVIDER", "cpu")).strip().lower()
        existing_dir = _pick_existing_dir(settings.LOCAL_RERANKER_MODEL_DIR, "bge-reranker-v2-m3")
        strict = bool(getattr(settings, "LOCAL_ONNX_STRICT_STARTUP", False))
        if existing_dir is None:
            _RERANKER_INIT_ATTEMPTED = True
            if strict:
                raise ModelIntegrityError(
                    f"Reranker model directory not found: {settings.LOCAL_RERANKER_MODEL_DIR!r}"
                )
            logger.debug("local_onnx_reranker_dir_not_found")
            return None

        try:
            manifest = load_manifest_v2()
            entry = _entry_by_role_or_dir(manifest, existing_dir, "cross_encoder")
            verified = verify_model_checksums(existing_dir, entry, execution_provider=provider)
            _ACTIVE_RERANK_ENTRY = entry
            _RERANKER_INSTANCE = LocalOnnxReranker(
                existing_dir,
                entry,
                *deps,
                execution_provider=provider,
                verified_files=verified,
            )
        except (ModelIntegrityError, CudaProbeError):
            _RERANKER_INSTANCE = None
            raise
        except Exception as exc:
            logger.warning("local_onnx_reranker_init_failed error=%s", type(exc).__name__)
            _RERANKER_INSTANCE = None
        finally:
            _RERANKER_INIT_ATTEMPTED = True
        return _RERANKER_INSTANCE
