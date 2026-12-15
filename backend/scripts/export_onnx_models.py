"""Reproducible HuggingFace-to-ONNX exporter with immutable SHA pinning and parity checks.

Exports FP16 (CUDA) and INT8 dynamic-quantized (CPU) ONNX artifacts for approved
commercial-license (MIT / Apache-2.0) Vietnamese retrieval bi-encoders and cross-encoders,
auto-detects pooling from ``1_Pooling/config.json``, handles external ``.onnx_data``
sidecars, verifies FP32 PyTorch parity, and emits a SHA-256 manifest.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import re
import shutil
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

_SCRIPT_DIR = Path(__file__).resolve().parent
_BACKEND_ROOT = _SCRIPT_DIR.parent
_DEFAULT_MANIFEST = _BACKEND_ROOT / "models" / "model_manifest.json"
_DEFAULT_OUTPUT_DIR = _BACKEND_ROOT / "models"
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_ALLOWED_COMMERCIAL_LICENSES: frozenset[str] = frozenset({"mit", "apache-2.0"})
_FP16_OP_BLOCK_ADDITIONS: tuple[str, ...] = (
    "LayerNormalization",
    "SimplifiedLayerNormalization",
    "SkipLayerNormalization",
    "Softmax",
    "ReduceMean",
    "Pow",
    "Sqrt",
)
_EXTERNAL_DATA_THRESHOLD_BYTES = 1_900_000_000

_PARITY_QUERIES: tuple[str, ...] = (
    "Thư chào giá chính thức có hiệu lực tối đa bao nhiêu ngày?",
    "Chiết khấu 10% cho đơn hàng 700 triệu cần cấp nào phê duyệt?",
    "Khách hàng mới chưa cung cấp hồ sơ pháp lý có được lập báo giá cam kết không?",
    "Thẩm quyền duyệt bảo hành đặc biệt cho thiết bị công nghiệp",
    "Chuyển xử lý hồ sơ khách hàng B2B khiếu nại hóa đơn VAT",
    "Quy định lưu giữ dữ liệu cá nhân khách hàng trong CRM nội bộ",
)
_PARITY_PASSAGES: tuple[str, ...] = (
    "Quy định báo giá chuẩn | QBG-01-02\n"
    "Thư chào giá chính thức có hiệu lực tối đa 15 ngày làm việc kể từ ngày phát hành, "
    "không áp dụng gia hạn tự động nếu chưa có xác nhận bằng văn bản.",
    "Thẩm quyền chiết khấu thương mại | QBG-02-04\n"
    "Đề xuất giảm giá trên 8% đến 12% đối với đơn hàng dưới 1 tỷ đồng phải đính kèm "
    "bảng phân tích biên lợi nhuận và trình Giám đốc Kinh doanh phê duyệt trong 24 giờ.",
    "Hồ sơ định danh khách hàng B2B | KH-01-01\n"
    "Nhân viên không được phát hành bảng giá cam kết nếu đối tác chưa cung cấp đủ "
    "giấy phép đăng ký kinh doanh và mã số thuế hợp lệ.",
    "Chính sách bảo hành mở rộng | BH-03-01\n"
    "Mọi yêu cầu bảo hành ngoài tiêu chuẩn hoặc sửa chữa hiện trường vượt hạn mức "
    "phải chuyển Bộ phận Kỹ thuật và Quản lý Chính sách xem xét, không tự phê duyệt.",
    "Xử lý khiếu nại và chuyển tuyến nội bộ | KH-04-03\n"
    "Các thắc mắc về hóa đơn thuế GTGT hoặc tranh chấp hợp đồng phải tạo phiếu chuyển "
    "nội bộ tới Kế toán trưởng và Pháp chế; trợ lý không đưa ra kết luận pháp lý.",
    "Bảo vệ dữ liệu CRM | SEC-02-01\n"
    "Không sao chép thông tin định danh cá nhân khách hàng sang môi trường thử nghiệm "
    "khi chưa có phê duyệt tuân thủ pháp luật hiện hành.",
)


@dataclass(frozen=True, slots=True)
class ModelExportSpec:
    """Configuration for a candidate retrieval or reranking model."""

    name: str
    repo_id: str
    role: str  # "bi_encoder" | "cross_encoder"
    max_length: int = 512
    query_prefix: str = ""
    passage_prefix: str = ""
    required: bool = True
    min_cosine: float | None = None
    min_logit: float | None = None


DEFAULT_SPECS: dict[str, ModelExportSpec] = {
    "vietnamese-embedding": ModelExportSpec(
        name="vietnamese-embedding",
        repo_id="AITeamVN/Vietnamese_Embedding",
        role="bi_encoder",
        max_length=512,
        required=True,
        min_cosine=0.28,
        min_logit=None,
    ),
    "vietnamese-reranker": ModelExportSpec(
        name="vietnamese-reranker",
        repo_id="AITeamVN/Vietnamese_Reranker",
        role="cross_encoder",
        max_length=512,
        required=False,
        min_cosine=None,
        min_logit=-4.0,
    ),
    "bge-m3": ModelExportSpec(
        name="bge-m3",
        repo_id="BAAI/bge-m3",
        role="bi_encoder",
        max_length=512,
        required=False,
        min_cosine=0.45,
        min_logit=None,
    ),
    "bge-reranker-v2-m3": ModelExportSpec(
        name="bge-reranker-v2-m3",
        repo_id="BAAI/bge-reranker-v2-m3",
        role="cross_encoder",
        max_length=512,
        required=False,
        min_cosine=None,
        min_logit=-4.0,
    ),
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_bi_encoder_pooling(
    repo_id: str,
    revision: str,
    dest_dir: Path,
) -> tuple[str, int | None]:
    """Read 1_Pooling/config.json from HF at pinned SHA and return ('cls'|'mean', dim)."""
    from huggingface_hub import hf_hub_download

    pooling_path = Path(
        hf_hub_download(repo_id=repo_id, filename="1_Pooling/config.json", revision=revision)
    )
    cfg = json.loads(pooling_path.read_text(encoding="utf-8"))

    target_pooling_dir = dest_dir / "1_Pooling"
    target_pooling_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pooling_path, target_pooling_dir / "config.json")

    use_cls = bool(cfg.get("pooling_mode_cls_token", False))
    use_mean = bool(cfg.get("pooling_mode_mean_tokens", False))
    unsupported = [
        key
        for key in (
            "pooling_mode_max_tokens",
            "pooling_mode_mean_sqrt_len_tokens",
            "pooling_mode_weightedmean_tokens",
            "pooling_mode_lasttoken",
        )
        if bool(cfg.get(key, False))
    ]
    if unsupported:
        raise ValueError(f"{repo_id}: unsupported pooling flags enabled: {unsupported}")
    if use_cls == use_mean:
        raise ValueError(
            f"{repo_id}: ambiguous 1_Pooling/config.json "
            f"(cls={use_cls}, mean={use_mean})"
        )
    dim = cfg.get("word_embedding_dimension")
    return ("cls" if use_cls else "mean"), (int(dim) if dim is not None else None)


def _resolve_repo_metadata(repo_id: str, explicit_rev: str | None) -> tuple[str, str]:
    """Resolve immutable 40-char commit SHA and verify commercial license."""
    from huggingface_hub import HfApi

    api = HfApi()
    info = api.model_info(repo_id, revision=explicit_rev or "main")
    sha = str(info.sha or "").strip().lower()
    if not _SHA40_RE.match(sha):
        raise ValueError(f"{repo_id}: expected 40-char commit SHA, got {sha!r}")

    raw_license: Any = info.card_data.license if info.card_data else None
    if isinstance(raw_license, list):
        licenses = [str(item).strip().lower() for item in raw_license]
    elif raw_license:
        licenses = [str(raw_license).strip().lower()]
    else:
        licenses = []

    matching = [lic for lic in licenses if lic in _ALLOWED_COMMERCIAL_LICENSES]
    if not matching:
        raise ValueError(
            f"{repo_id}: license {licenses!r} is not in allowed commercial list "
            f"{sorted(_ALLOWED_COMMERCIAL_LICENSES)}"
        )
    return sha, matching[0]


def _pool_embeddings(
    last_hidden_state: np.ndarray,
    attention_mask: np.ndarray,
    pooling_mode: str,
) -> np.ndarray:
    if pooling_mode == "cls":
        pooled = last_hidden_state[:, 0, :]
    elif pooling_mode == "mean":
        mask = attention_mask[:, :, None].astype(np.float32)
        summed = (last_hidden_state * mask).sum(axis=1)
        counts = np.clip(mask.sum(axis=1), a_min=1e-9, a_max=None)
        pooled = summed / counts
    else:
        raise ValueError(f"Unsupported pooling_mode={pooling_mode!r}")

    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    norms = np.clip(norms, a_min=1e-12, a_max=None)
    return (pooled / norms).astype(np.float32)


def _cosine_stats(ref: np.ndarray, cand: np.ndarray) -> tuple[float, float]:
    dots = np.sum(ref * cand, axis=1)
    denom = np.clip(
        np.linalg.norm(ref, axis=1) * np.linalg.norm(cand, axis=1),
        a_min=1e-12,
        a_max=None,
    )
    cos = dots / denom
    return float(np.mean(cos)), float(np.min(cos))


def _spearman_corr(a: np.ndarray, b: np.ndarray) -> float:
    from scipy.stats import spearmanr

    res = spearmanr(a, b)
    return float(res.statistic)


def _build_parity_inputs(
    tokenizer: Any,
    spec: ModelExportSpec,
) -> tuple[dict[str, np.ndarray], list[str]]:
    if spec.role == "bi_encoder":
        texts = [
            f"{spec.query_prefix}{q}" for q in _PARITY_QUERIES
        ] + [
            f"{spec.passage_prefix}{p}" for p in _PARITY_PASSAGES
        ]
        enc = tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=spec.max_length,
            return_tensors="np",
        )
    else:
        pairs = [(q, p) for q, p in zip(_PARITY_QUERIES, _PARITY_PASSAGES, strict=True)]
        texts = [f"{q} || {p[:60]}" for q, p in pairs]
        enc = tokenizer(
            [q for q, _ in pairs],
            [p for _, p in pairs],
            padding=True,
            truncation="only_second",
            max_length=spec.max_length,
            return_tensors="np",
        )
    feed = {
        "input_ids": enc["input_ids"].astype(np.int64),
        "attention_mask": enc["attention_mask"].astype(np.int64),
    }
    return feed, texts


def _save_onnx_with_optional_external_data(
    model_proto: Any,
    dest_path: Path,
) -> list[Path]:
    """Save ONNX model cleanly as single file when <1.9 GB, else with .onnx_data sidecar."""
    import onnx

    sidecar_name = f"{dest_path.name}_data"
    sidecar_path = dest_path.with_name(sidecar_name)
    if sidecar_path.exists():
        sidecar_path.unlink()
    if dest_path.exists():
        dest_path.unlink()

    approx_bytes = model_proto.ByteSize()
    if approx_bytes < _EXTERNAL_DATA_THRESHOLD_BYTES:
        onnx.save_model(model_proto, str(dest_path), save_as_external_data=False)
        return [dest_path]

    onnx.save_model(
        model_proto,
        str(dest_path),
        save_as_external_data=True,
        all_tensors_to_one_file=True,
        location=sidecar_name,
        size_threshold=1024,
    )
    saved = [dest_path]
    if sidecar_path.is_file():
        saved.append(sidecar_path)
    return saved


def _analyze_linear_nodes(fp32_proto: Any) -> tuple[list[str], list[str], list[str]]:
    """Return (const_linear_nodes, gelu_down_nodes, tail_12_nodes) from FP32 ONNX graph."""
    init_names = {init.name for init in fp32_proto.graph.initializer}
    const_linear = [
        node
        for node in fp32_proto.graph.node
        if node.op_type in {"MatMul", "Gemm"}
        and len(node.input) >= 2
        and node.input[1] in init_names
        and node.name
    ]
    all_names = [node.name for node in const_linear]
    gelu_down = [
        node.name
        for node in const_linear
        if node.input[0].lower().startswith("gelu")
    ]
    tail_12 = [name for name in all_names[-12:] if name not in set(gelu_down)]
    return all_names, gelu_down, tail_12


def _evaluate_parity(
    spec: ModelExportSpec,
    onnx_path: Path,
    parity_feed: dict[str, np.ndarray],
    ref_vec: np.ndarray,
    pooling_mode: str | None,
) -> dict[str, Any]:
    """Run CPU ORT inference on parity batch and compute exact FP32 similarity/error stats."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3
    sess = ort.InferenceSession(
        str(onnx_path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    out_raw = sess.run(None, parity_feed)[0]
    del sess
    gc.collect()

    if np.isnan(out_raw).any() or np.isinf(out_raw).any():
        raise RuntimeError(f"{spec.name} ({onnx_path.name}): NaN/Inf detected in ONNX output")

    if spec.role == "bi_encoder":
        assert pooling_mode is not None
        cand_vec = _pool_embeddings(out_raw, parity_feed["attention_mask"], pooling_mode)
        mean_cos, min_cos = _cosine_stats(ref_vec, cand_vec)
        return {"mean_cosine": round(mean_cos, 6), "min_cosine": round(min_cos, 6)}

    cand_vec = out_raw.reshape(-1).astype(np.float32)
    mae = float(np.mean(np.abs(ref_vec - cand_vec)))
    max_abs = float(np.max(np.abs(ref_vec - cand_vec)))
    rho = _spearman_corr(ref_vec, cand_vec)
    return {
        "logit_mae": round(mae, 6),
        "logit_max_abs_err": round(max_abs, 6),
        "spearman": round(rho, 6),
    }


def _collect_manifest_files(model_dir: Path) -> list[dict[str, Any]]:
    tracked: list[dict[str, Any]] = []
    for path in sorted(model_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(model_dir).as_posix()
        tracked.append(
            {
                "local_name": rel,
                "size_bytes": path.stat().st_size,
                "sha256": _sha256_file(path),
            }
        )
    return tracked


def export_single_model(
    spec: ModelExportSpec,
    *,
    output_dir: Path,
    explicit_revision: str | None = None,
    keep_fp32: bool = False,
) -> dict[str, Any]:
    """Export one HF model to FP16 + INT8 ONNX, verify parity, and return manifest metadata."""
    import onnx
    import torch
    from onnxconverter_common import float16 as f16
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import (
        AutoConfig,
        AutoModel,
        AutoModelForSequenceClassification,
        AutoTokenizer,
    )

    revision, license_id = _resolve_repo_metadata(spec.repo_id, explicit_revision)
    model_dir = output_dir / spec.name
    model_dir.mkdir(parents=True, exist_ok=True)

    pooling_mode: str | None = None
    embedding_dim: int | None = None
    if spec.role == "bi_encoder":
        pooling_mode, embedding_dim = _detect_bi_encoder_pooling(
            spec.repo_id, revision, model_dir
        )

    tokenizer = AutoTokenizer.from_pretrained(spec.repo_id, revision=revision)
    tokenizer.save_pretrained(str(model_dir))
    hf_cfg = AutoConfig.from_pretrained(spec.repo_id, revision=revision)
    hf_cfg.save_pretrained(str(model_dir))

    if embedding_dim is None and spec.role == "bi_encoder":
        embedding_dim = int(getattr(hf_cfg, "hidden_size", 0)) or None

    parity_feed, _ = _build_parity_inputs(tokenizer, spec)

    if spec.role == "bi_encoder":
        base_model = AutoModel.from_pretrained(spec.repo_id, revision=revision).eval()

        class _EmbedderWrapper(torch.nn.Module):
            def __init__(self, inner: torch.nn.Module) -> None:
                super().__init__()
                self.inner = inner

            def forward(
                self,
                input_ids: torch.Tensor,
                attention_mask: torch.Tensor,
            ) -> torch.Tensor:
                return self.inner(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                ).last_hidden_state

        wrapped: torch.nn.Module = _EmbedderWrapper(base_model).eval()
        output_name = "last_hidden_state"
    else:
        base_model = AutoModelForSequenceClassification.from_pretrained(
            spec.repo_id, revision=revision
        ).eval()

        class _RerankerWrapper(torch.nn.Module):
            def __init__(self, inner: torch.nn.Module) -> None:
                super().__init__()
                self.inner = inner

            def forward(
                self,
                input_ids: torch.Tensor,
                attention_mask: torch.Tensor,
            ) -> torch.Tensor:
                return self.inner(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                ).logits

        wrapped = _RerankerWrapper(base_model).eval()
        output_name = "logits"

    with torch.no_grad():
        ref_raw = wrapped(
            torch.from_numpy(parity_feed["input_ids"]),
            torch.from_numpy(parity_feed["attention_mask"]),
        ).numpy()

    if spec.role == "bi_encoder":
        assert pooling_mode is not None
        ref_vec = _pool_embeddings(ref_raw, parity_feed["attention_mask"], pooling_mode)
    else:
        ref_vec = ref_raw.reshape(-1).astype(np.float32)

    batch_dim = torch.export.Dim("batch", min=1, max=256)
    seq_dim = torch.export.Dim("seq", min=1, max=max(1024, spec.max_length))
    dynamic_shapes = {
        "input_ids": {0: batch_dim, 1: seq_dim},
        "attention_mask": {0: batch_dim, 1: seq_dim},
    }

    sample_ids = torch.from_numpy(parity_feed["input_ids"][:2, :16])
    sample_mask = torch.from_numpy(parity_feed["attention_mask"][:2, :16])

    fp16_path = model_dir / "model_fp16.onnx"
    int8_path = model_dir / "model_int8.onnx"
    parity_report: dict[str, Any] = {}
    quant_meta: dict[str, Any] = {
        "method": "dynamic",
        "weight_type": "QInt8",
        "per_channel": True,
        "reduce_range": False,
        "strategy": "full_per_channel",
        "excluded_node_count": 0,
        "total_const_linear_nodes": 0,
        "int8_size_mb": 0.0,
    }

    with tempfile.TemporaryDirectory(prefix=f"ckpa_fp32_{spec.name}_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        fp32_path = model_dir / "model_fp32.onnx" if keep_fp32 else tmp_dir / "model_fp32.onnx"

        torch.onnx.export(
            wrapped,
            (sample_ids, sample_mask),
            str(fp32_path),
            input_names=["input_ids", "attention_mask"],
            output_names=[output_name],
            dynamic_shapes=dynamic_shapes,
            opset_version=18,
            dynamo=True,
            external_data=True,
        )

        # Free PyTorch model RAM before loading FP32 ONNX for FP16 conversion.
        del wrapped, base_model
        gc.collect()

        onnx.shape_inference.infer_shapes_path(str(fp32_path), str(fp32_path))
        fp32_proto = onnx.load(str(fp32_path), load_external_data=True)
        all_const_linear, gelu_down_nodes, tail_12_nodes = _analyze_linear_nodes(fp32_proto)
        quant_meta["total_const_linear_nodes"] = len(all_const_linear)
        op_block = list(f16.DEFAULT_OP_BLOCK_LIST) + list(_FP16_OP_BLOCK_ADDITIONS)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="the float32 number.*will be truncated")
            fp16_proto = f16.convert_float_to_float16(
                fp32_proto,
                keep_io_types=True,
                disable_shape_infer=True,
                op_block_list=op_block,
            )
        del fp32_proto
        gc.collect()

        _save_onnx_with_optional_external_data(fp16_proto, fp16_path)
        del fp16_proto
        gc.collect()

        def _run_int8(excluded: list[str], strategy_name: str) -> dict[str, Any]:
            quantize_dynamic(
                model_input=str(fp32_path),
                model_output=str(int8_path),
                per_channel=True,
                reduce_range=False,
                weight_type=QuantType.QInt8,
                op_types_to_quantize=["MatMul", "Gemm"],
                nodes_to_exclude=excluded,
                use_external_data_format=False,
            )
            gc.collect()
            quant_meta["strategy"] = strategy_name
            quant_meta["excluded_node_count"] = len(excluded)
            quant_meta["int8_size_mb"] = round(int8_path.stat().st_size / (1024 * 1024), 2)
            return _evaluate_parity(spec, int8_path, parity_feed, ref_vec, pooling_mode)

        def _needs_int8_fallback(stats: dict[str, Any]) -> bool:
            if spec.role == "bi_encoder":
                return float(stats["mean_cosine"]) < 0.985
            return float(stats["spearman"]) < 0.99 or float(stats["logit_mae"]) > 0.50

        parity_report["fp16"] = _evaluate_parity(
            spec, fp16_path, parity_feed, ref_vec, pooling_mode
        )
        parity_report["int8"] = _run_int8([], "full_per_channel")

        if _needs_int8_fallback(parity_report["int8"]) and gelu_down_nodes:
            print(
                f"{spec.name} int8 full_per_channel={parity_report['int8']}; "
                f"retrying selective INT8 excluding {len(gelu_down_nodes)} gelu_down nodes ...",
                flush=True,
            )
            parity_report["int8"] = _run_int8(gelu_down_nodes, "exclude_gelu_down")

        if (
            spec.role == "bi_encoder"
            and _needs_int8_fallback(parity_report["int8"])
            and tail_12_nodes
        ):
            combined_excl = gelu_down_nodes + tail_12_nodes
            print(
                f"{spec.name} int8 exclude_gelu_down={parity_report['int8']}; "
                f"retrying excluding {len(combined_excl)} nodes (gelu_down + tail_12) ...",
                flush=True,
            )
            parity_report["int8"] = _run_int8(combined_excl, "exclude_gelu_down_plus_tail12")

    print(
        f"{spec.name} parity summary: {json.dumps(parity_report, ensure_ascii=False)}",
        flush=True,
    )
    if spec.role == "bi_encoder":
        if parity_report["fp16"]["mean_cosine"] < 0.999:
            raise RuntimeError(
                f"{spec.name} fp16 parity failed: "
                f"mean_cosine={parity_report['fp16']['mean_cosine']} < 0.999"
            )
        if parity_report["int8"]["mean_cosine"] < 0.985:
            raise RuntimeError(
                f"{spec.name} int8 parity failed: "
                f"mean_cosine={parity_report['int8']['mean_cosine']} < 0.985"
            )
    elif parity_report["fp16"]["logit_mae"] >= 0.02:
        raise RuntimeError(
            f"{spec.name} fp16 parity failed: "
            f"logit_mae={parity_report['fp16']['logit_mae']} >= 0.02"
        )

    provider_files = {"cuda": fp16_path.name, "cpu": int8_path.name}
    if keep_fp32:
        provider_files["fp32"] = "model_fp32.onnx"

    return {
        "name": spec.name,
        "required": spec.required,
        "role": spec.role,
        "repo_id": spec.repo_id,
        "revision": revision,
        "license": license_id,
        "pooling_mode": pooling_mode,
        "embedding_dim": embedding_dim,
        "normalize_embeddings": spec.role == "bi_encoder",
        "query_prefix": spec.query_prefix,
        "passage_prefix": spec.passage_prefix,
        "max_length": spec.max_length,
        "min_cosine": spec.min_cosine,
        "min_logit": spec.min_logit,
        "provider_files": provider_files,
        "quantization": quant_meta,
        "parity": parity_report,
        "files": _collect_manifest_files(model_dir),
    }


def _select_provider_files_to_verify(
    model: dict[str, Any],
    *,
    model_dir: Path,
    provider: str,
) -> tuple[list[dict[str, Any]], bool]:
    files = list(model.get("files", []))
    is_required = bool(model.get("required", True))
    role = str(model.get("role") or "")
    provider_files = dict(model.get("provider_files") or {})

    if provider == "all":
        if not is_required and not model_dir.is_dir():
            return [], False
        return files, True

    if provider == "cpu":
        if not is_required and not model_dir.is_dir():
            return [], False
        active_onnx = str(provider_files.get("cpu") or "")
    elif provider == "cuda":
        # CUDA profile needs CPU INT8 bi-encoder (or CUDA) plus CUDA FP16 reranker.
        need_key = "cuda" if role == "cross_encoder" else "cpu"
        active_onnx = str(provider_files.get(need_key) or provider_files.get("cuda") or "")
    else:
        raise ValueError(f"Unsupported --provider={provider!r}")

    active_stem = Path(active_onnx).stem if active_onnx else ""
    selected: list[dict[str, Any]] = []
    for entry in files:
        local_name = str(entry.get("local_name") or "")
        is_onnx_artifact = ".onnx" in Path(local_name).name
        matches_active = bool(active_onnx) and (
            local_name == active_onnx or local_name.startswith(f"{active_stem}.onnx")
        )
        if not is_onnx_artifact or matches_active or (model_dir / local_name).is_file():
            selected.append(entry)
    return selected, True


def verify_manifest_files(
    *,
    output_dir: Path,
    manifest_path: Path,
    provider: str = "all",
) -> dict[str, Any]:
    """Verify SHA-256 checksums, byte sizes, and file presence recorded in manifest v2.0."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if str(manifest.get("schema_version") or "") != "2.0":
        ver = manifest.get("schema_version")
        raise ValueError(f"Unsupported manifest schema_version={ver!r}; expected '2.0'.")
    models = manifest.get("models")
    if not isinstance(models, list) or not models:
        raise ValueError(f"Invalid manifest at {manifest_path}: 'models' must be non-empty.")

    verified_files = 0
    verified_models = 0
    errors: list[str] = []
    for model in models:
        name = str(model["name"])
        rev = str(model.get("revision") or "")
        if not _SHA40_RE.match(rev):
            errors.append(f"NON_IMMUTABLE_REVISION: {name} revision={rev!r}")
        model_dir = output_dir / name
        selected_entries, should_check = _select_provider_files_to_verify(
            model, model_dir=model_dir, provider=provider
        )
        if not should_check:
            continue
        verified_models += 1
        for entry in selected_entries:
            local_name = str(entry["local_name"])
            expected_sha = str(entry.get("sha256") or "").lower()
            expected_size = entry.get("size_bytes")
            target = model_dir / local_name
            if not target.is_file():
                errors.append(f"MISSING_FILE: {target}")
                continue
            if isinstance(expected_size, int) and target.stat().st_size != expected_size:
                errors.append(
                    f"SIZE_MISMATCH: {target} expected={expected_size} "
                    f"actual={target.stat().st_size}"
                )
                continue
            actual_sha = _sha256_file(target)
            if actual_sha != expected_sha:
                errors.append(
                    f"SHA256_MISMATCH: {target} expected={expected_sha} actual={actual_sha}"
                )
                continue
            verified_files += 1

    if errors:
        raise RuntimeError("Manifest verification failed:\n" + "\n".join(errors))
    return {
        "status": "ok",
        "provider": provider,
        "verified_files": verified_files,
        "models": verified_models,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export immutable, SHA-256-pinned FP16/INT8 ONNX models with parity checks."
    )
    parser.add_argument("--output-dir", default=str(_DEFAULT_OUTPUT_DIR))
    parser.add_argument("--manifest", default=str(_DEFAULT_MANIFEST))
    parser.add_argument(
        "--models",
        nargs="+",
        choices=sorted(DEFAULT_SPECS.keys()),
        default=["vietnamese-embedding", "bge-reranker-v2-m3"],
        help="Subset of candidate model keys to export.",
    )
    parser.add_argument(
        "--provider",
        choices=["all", "cpu", "cuda"],
        default="all",
        help="Target runtime provider profile during --verify-only.",
    )
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--keep-fp32", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output_dir = Path(args.output_dir)
    manifest_path = Path(args.manifest) if args.manifest else _DEFAULT_MANIFEST

    if args.verify_only:
        summary = verify_manifest_files(
            output_dir=output_dir,
            manifest_path=manifest_path,
            provider=str(args.provider),
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    merged_by_name: dict[str, dict[str, Any]] = {}
    if manifest_path.is_file():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        for old_entry in existing.get("models", []):
            merged_by_name[str(old_entry["name"])] = old_entry

    for key in args.models:
        base_spec = DEFAULT_SPECS[key]
        spec = ModelExportSpec(
            name=base_spec.name,
            repo_id=base_spec.repo_id,
            role=base_spec.role,
            max_length=int(args.max_length),
            query_prefix=base_spec.query_prefix,
            passage_prefix=base_spec.passage_prefix,
            required=base_spec.required,
            min_cosine=base_spec.min_cosine,
            min_logit=base_spec.min_logit,
        )
        print(f"Exporting {spec.name} ({spec.repo_id}) ...", flush=True)
        entry = export_single_model(
            spec,
            output_dir=output_dir,
            keep_fp32=bool(args.keep_fp32),
        )
        merged_by_name[spec.name] = entry
        print(
            f"Exported {spec.name}: sha={entry['revision']} parity={entry['parity']}",
            flush=True,
        )
        manifest = {"schema_version": "2.0", "models": list(merged_by_name.values())}
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    verified = verify_manifest_files(
        output_dir=output_dir,
        manifest_path=manifest_path,
        provider=str(args.provider),
    )
    print(json.dumps({"manifest": str(manifest_path), "verified": verified}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
