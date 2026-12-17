"""Unit and contract tests for ModelManifestV2 integrity and ONNX boundary isolation."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

import jsonschema
import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from src.ai_gateway import local_onnx
from src.config import settings

REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = REPO_ROOT / "backend" / "models" / "model_manifest.json"
SCHEMA_PATH = (
    REPO_ROOT
    / "specs"
    / "021-vietnamese-onnx-retrieval-architecture"
    / "contracts"
    / "model_manifest_v2.schema.json"
)


def _write_tiny_tokenizer(path: Path) -> None:
    vocab = {"<s>": 0, "<pad>": 1, "</s>": 2, "<unk>": 3, "crm": 4, "chính": 5, "sách": 6}
    tok = Tokenizer(WordLevel(vocab=vocab, unk_token="<unk>"))
    tok.pre_tokenizer = Whitespace()
    tok.save(str(path))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_production_manifest_matches_schema_v2_and_excludes_legacy_models() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if SCHEMA_PATH.is_file():
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=manifest, schema=schema)

    assert set(manifest.keys()) == {"schema_version", "models"}
    assert manifest["schema_version"] == "2.0"
    local_onnx.load_manifest_v2(MANIFEST_PATH)

    by_name = {entry["name"]: entry for entry in manifest["models"]}
    assert set(by_name) == {"vietnamese-embedding", "bge-reranker-v2-m3"}
    for name, entry in by_name.items():
        assert re.match(r"^[0-9a-f]{40}$", entry["revision"]), name
        assert entry["license"] in {"mit", "apache-2.0"}
        assert 128 <= entry["max_length"] <= 512
        for f_item in entry["files"]:
            assert f_item["size_bytes"] > 0
            assert re.match(r"^[0-9a-f]{64}$", f_item["sha256"])

    assert by_name["vietnamese-embedding"]["required"] is True
    assert by_name["vietnamese-embedding"]["pooling_mode"] == "cls"
    assert by_name["vietnamese-embedding"]["embedding_dim"] == 1024
    assert by_name["vietnamese-embedding"]["max_length"] == 512
    assert by_name["bge-reranker-v2-m3"]["required"] is False
    assert by_name["bge-reranker-v2-m3"]["max_length"] == 256
    serialized = json.dumps(manifest).lower()
    assert "multilingual-e5" not in serialized
    assert "mmarco-mminilm" not in serialized


def test_local_onnx_has_zero_upward_module_imports_and_safe_xlmr_pad_token(
    tmp_path: Path,
) -> None:
    tree = ast.parse(Path(local_onnx.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("src.modules"), (
                f"Architecture violation: local_onnx imports {node.module}"
            )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("src.modules")

    # If config.json wrongly sets pad_token_id=0 (BOS/<s>), _resolve_pad_token picks <pad>=1
    mdir = tmp_path / "xlmr-mock"
    mdir.mkdir()
    (mdir / "config.json").write_text(json.dumps({"pad_token_id": 0}), encoding="utf-8")
    tok_path = mdir / "tokenizer.json"
    _write_tiny_tokenizer(tok_path)
    tok = Tokenizer.from_file(str(tok_path))
    pad_id, pad_tok = local_onnx._resolve_pad_token(mdir, tok)
    assert pad_id == 1
    assert pad_tok == "<pad>"


def test_verify_model_checksums_fail_closed_on_tamper_missing_or_bad_revision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mdir = tmp_path / "vietnamese-embedding"
    mdir.mkdir()
    cfg_p = mdir / "config.json"
    cfg_p.write_text('{"pad_token_id": 1}', encoding="utf-8")
    tok_p = mdir / "tokenizer.json"
    _write_tiny_tokenizer(tok_p)
    onnx_p = mdir / "model_int8.onnx"
    onnx_p.write_bytes(b"fake-onnx-binary-payload-v2")

    entry = {
        "name": "vietnamese-embedding",
        "required": True,
        "role": "bi_encoder",
        "repo_id": "AITeamVN/Vietnamese_Embedding",
        "revision": "a" * 40,
        "license": "apache-2.0",
        "max_length": 512,
        "provider_files": {"cpu": "model_int8.onnx"},
        "files": [
            {
                "local_name": "config.json",
                "size_bytes": cfg_p.stat().st_size,
                "sha256": _sha256(cfg_p),
            },
            {
                "local_name": "tokenizer.json",
                "size_bytes": tok_p.stat().st_size,
                "sha256": _sha256(tok_p),
            },
            {
                "local_name": "model_int8.onnx",
                "size_bytes": onnx_p.stat().st_size,
                "sha256": _sha256(onnx_p),
            },
        ],
    }

    verified = local_onnx.verify_model_checksums(mdir, entry, execution_provider="cpu")
    assert len(verified) == 3

    # 1-byte tamper in ONNX artifact must fail closed with ModelIntegrityError
    orig_bytes = onnx_p.read_bytes()
    onnx_p.write_bytes(orig_bytes[:-1] + b"X")
    with pytest.raises(local_onnx.ModelIntegrityError, match="SHA-256 mismatch"):
        local_onnx.verify_model_checksums(mdir, entry, execution_provider="cpu")

    # Missing active ONNX file must fail closed
    onnx_p.unlink()
    with pytest.raises(local_onnx.ModelIntegrityError, match="Missing required model file"):
        local_onnx.verify_model_checksums(mdir, entry, execution_provider="cpu")

    # Manifest with mutable revision or old schema v1.0 must fail closed
    bad_manifest = tmp_path / "bad_manifest.json"
    bad_manifest.write_text(
        json.dumps({"schema_version": "1.0", "models": [entry]}), encoding="utf-8"
    )
    with pytest.raises(local_onnx.ModelIntegrityError, match="schema_version"):
        local_onnx.load_manifest_v2(bad_manifest)

    mutable_entry = {**entry, "revision": "main"}
    bad_manifest.write_text(
        json.dumps({"schema_version": "2.0", "models": [mutable_entry]}), encoding="utf-8"
    )
    with pytest.raises(local_onnx.ModelIntegrityError, match="non-immutable revision"):
        local_onnx.load_manifest_v2(bad_manifest)

    # Strict startup fails closed when directory is absent; non-strict returns None cleanly
    missing_dir = str(tmp_path / "does-not-exist-anywhere")
    monkeypatch.setattr(settings, "LOCAL_EMBEDDING_MODEL_DIR", missing_dir)
    monkeypatch.setattr(settings, "LOCAL_ONNX_RETRIEVAL_ENABLED", True)
    monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", True)
    local_onnx.reset_local_onnx_engines()
    try:
        with pytest.raises(local_onnx.ModelIntegrityError, match="not found"):
            local_onnx.get_local_onnx_embedder()

        monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", False)
        local_onnx.reset_local_onnx_engines()
        assert local_onnx.get_local_onnx_embedder() is None
    finally:
        local_onnx.reset_local_onnx_engines()


def test_reranker_max_length_256_default_and_override_with_option_a_ram_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RET-01: Reranker defaults to max_length=256 and LOCAL_RERANKER_ENABLED=False."""
    assert settings.LOCAL_RERANKER_ENABLED is False
    assert settings.LOCAL_RERANKER_MAX_LENGTH is None

    local_onnx.reset_local_onnx_engines()
    assert local_onnx.effective_reranker_max_length() == 256
    status = local_onnx.get_runtime_manifest_status()
    assert status["max_length"] == 512
    assert status["reranker_max_length"] == 256
    assert status["reranker_enabled"] is False

    monkeypatch.setattr(settings, "LOCAL_RERANKER_MAX_LENGTH", 192)
    assert local_onnx.effective_reranker_max_length() == 192
    assert local_onnx.get_runtime_manifest_status()["reranker_max_length"] == 192

    # Bounds clamp safely into [128, 512]
    monkeypatch.setattr(settings, "LOCAL_RERANKER_MAX_LENGTH", 64)
    assert local_onnx.effective_reranker_max_length() == 128
    monkeypatch.setattr(settings, "LOCAL_RERANKER_MAX_LENGTH", 1024)
    assert local_onnx.effective_reranker_max_length() == 512


def test_settings_local_model_fallback_prefers_models_then_models_cache_and_keeps_env_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.config as config_mod

    backend_dir = tmp_path / "repo" / "backend"
    repo_dir = tmp_path / "repo"
    (backend_dir / "models").mkdir(parents=True)
    cache_emb = repo_dir / "models_cache" / "vietnamese-embedding"
    cache_rer = repo_dir / "models_cache" / "bge-reranker-v2-m3"
    cache_emb.mkdir(parents=True)
    cache_rer.mkdir(parents=True)
    (cache_emb / "tokenizer.json").write_text("{}", encoding="utf-8")
    (cache_emb / "model_int8.onnx").write_bytes(b"onnx")
    (cache_rer / "tokenizer.json").write_text("{}", encoding="utf-8")
    (cache_rer / "model_int8.onnx").write_bytes(b"onnx")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "_BACKEND_ROOT", backend_dir)
    monkeypatch.setattr(config_mod, "_REPO_ROOT", repo_dir)
    monkeypatch.setattr(config_mod, "_DEFAULT_OPT_MODELS_DIR", tmp_path / "missing-opt-models")
    for env_key in (
        "LOCAL_MODEL_MANIFEST_PATH",
        "LOCAL_MODELS_DIR",
        "LOCAL_EMBEDDING_MODEL_DIR",
        "LOCAL_RERANKER_MODEL_DIR",
    ):
        monkeypatch.delenv(env_key, raising=False)

    cfg_cache = config_mod.Settings(_env_file=None)
    assert Path(cfg_cache.LOCAL_MODELS_DIR) == (repo_dir / "models_cache").resolve()
    assert Path(cfg_cache.LOCAL_EMBEDDING_MODEL_DIR) == cache_emb.resolve()
    assert Path(cfg_cache.LOCAL_RERANKER_MODEL_DIR) == cache_rer.resolve()

    # Explicit Docker / env overrides remain intact even when models_cache exists
    monkeypatch.setenv("LOCAL_MODELS_DIR", "/opt/ckpa/models")
    monkeypatch.setenv("LOCAL_EMBEDDING_MODEL_DIR", "/opt/ckpa/models/vietnamese-embedding")
    monkeypatch.setenv("LOCAL_RERANKER_MODEL_DIR", "/opt/ckpa/models/bge-reranker-v2-m3")
    cfg_env = config_mod.Settings(_env_file=None)
    assert cfg_env.LOCAL_MODELS_DIR == "/opt/ckpa/models"
    assert cfg_env.LOCAL_EMBEDDING_MODEL_DIR == "/opt/ckpa/models/vietnamese-embedding"
    assert cfg_env.LOCAL_RERANKER_MODEL_DIR == "/opt/ckpa/models/bge-reranker-v2-m3"

    # Explicit LOCAL_MODELS_DIR alone keeps models/<subdir> so local_onnx uses LOCAL_MODELS_DIR
    monkeypatch.delenv("LOCAL_EMBEDDING_MODEL_DIR", raising=False)
    monkeypatch.delenv("LOCAL_RERANKER_MODEL_DIR", raising=False)
    cfg_root_only = config_mod.Settings(_env_file=None)
    assert cfg_root_only.LOCAL_MODELS_DIR == "/opt/ckpa/models"
    assert cfg_root_only.LOCAL_EMBEDDING_MODEL_DIR == "models/vietnamese-embedding"
    assert cfg_root_only.LOCAL_RERANKER_MODEL_DIR == "models/bge-reranker-v2-m3"

    # Explicit models/ weights take precedence over models_cache/
    for env_key in ("LOCAL_MODELS_DIR", "LOCAL_EMBEDDING_MODEL_DIR", "LOCAL_RERANKER_MODEL_DIR"):
        monkeypatch.delenv(env_key, raising=False)
    models_emb = backend_dir / "models" / "vietnamese-embedding"
    models_emb.mkdir(parents=True)
    (models_emb / "tokenizer.json").write_text("{}", encoding="utf-8")
    (models_emb / "model_int8.onnx").write_bytes(b"onnx")
    cfg_models = config_mod.Settings(_env_file=None)
    assert Path(cfg_models.LOCAL_MODELS_DIR) == (backend_dir / "models").resolve()
    assert cfg_models.LOCAL_EMBEDDING_MODEL_DIR == "models/vietnamese-embedding"

