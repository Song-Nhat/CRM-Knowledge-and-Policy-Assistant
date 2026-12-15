"""Contract tests for the isolated evaluation Compose overlay and GPU/RO-volume specs."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_FILES = (
    "-f",
    str(REPO_ROOT / "docker-compose.yml"),
    "-f",
    str(REPO_ROOT / "docker-compose.eval.yml"),
)
GPU_COMPOSE_FILES = (
    "-f",
    str(REPO_ROOT / "docker-compose.yml"),
    "-f",
    str(REPO_ROOT / "docker-compose.gpu.yml"),
)
APP_SERVICES = {"db", "redis", "backend", "worker", "beat", "frontend", "nginx"}
EVAL_SERVICES = {"db", "redis", "backend", "worker"}
LOCKED_LLM_ENV = {
    "LLM_ALLOW_TRAINING": "false",
    "LLM_ZERO_DATA_RETENTION": "true",
    "LLM_TELEMETRY_ENABLED": "false",
    "DO_NOT_TRACK": "1",
    "ANONYMIZED_TELEMETRY": "false",
    "POSTHOG_DISABLED": "true",
    "OPENAI_API_KEY": "",
    "GEMINI_API_KEY": "",
    "GROQ_API_KEY": "",
    "LLM_API_KEY": "",
    "PYTHONNOUSERSITE": "1",
}


def _resolved_config(
    profile: str, *, compose_files: tuple[str, ...] = COMPOSE_FILES
) -> dict[str, Any]:
    result = subprocess.run(
        [
            "docker",
            "compose",
            *compose_files,
            "--profile",
            profile,
            "config",
            "--format",
            "json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        pytest.fail(
            f"docker compose config failed for profile {profile}: {result.stderr.strip()}",
            pytrace=False,
        )
    return json.loads(result.stdout)


def _assert_isolated_config(config: dict[str, Any], expected_services: set[str]) -> None:
    services = config["services"]
    assert set(services) == expected_services
    assert set(config["networks"]) == {"ckpa-strict-internal"}
    assert config["networks"]["ckpa-strict-internal"]["internal"] is True
    assert config["networks"]["ckpa-strict-internal"]["name"] == "ckpa-strict-internal"

    for service_name, service in services.items():
        assert set(service.get("networks", {})) == {"ckpa-strict-internal"}, service_name
        assert service.get("ports", []) == [], service_name
        assert service["pull_policy"] == "never", service_name
        assert "ollama" not in service.get("image", "").lower(), service_name

    for service_name in {"backend", "worker", "beat"} & expected_services:
        environment = services[service_name]["environment"]
        for key, expected_value in LOCKED_LLM_ENV.items():
            if environment.get(key) != expected_value:
                pytest.fail(f"{service_name} must lock {key}", pytrace=False)


def _volume_mounts(service: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [
        (volume["source"], volume["target"], volume.get("read_only", False))
        for volume in service.get("volumes", [])
    ]


def test_eval_compose_declares_isolation_overrides_and_no_legacy_models() -> None:
    overlay_path = REPO_ROOT / "docker-compose.eval.yml"
    source = overlay_path.read_text(encoding="utf-8")
    assert source.count("networks: !override") == len(APP_SERVICES) + 1
    assert source.count("ports: !reset []") == len(APP_SERVICES)
    assert source.count("pull_policy: never") == len(APP_SERVICES)
    assert source.count("env_file: !reset []") == 4
    assert source.count("volumes: !override") == 3
    assert source.count("profiles: !override [app, eval]") == 2
    assert "./backend:/app" not in source
    assert "./worker:/app" not in source
    assert "ollama" not in source.lower()
    assert "local-llm" not in source.lower()
    for key, value in LOCKED_LLM_ENV.items():
        declaration = f'{key}: "{value}"'
        expected_count = 4 if key == "DO_NOT_TRACK" else 3
        if source.count(declaration) != expected_count:
            pytest.fail(f"{key} must be explicitly locked for backend, worker, and beat")
    if source.count('NEXT_TELEMETRY_DISABLED: "1"') != 1:
        pytest.fail("frontend must explicitly set NEXT_TELEMETRY_DISABLED")

    # Verify zero legacy models / downloader & clean /var/lib/ckpa/sealed-eval-output ownership
    infra_files = [
        REPO_ROOT / "docker-compose.yml",
        REPO_ROOT / "docker-compose.eval.yml",
        REPO_ROOT / "docker-compose.gpu.yml",
        REPO_ROOT / "backend" / "Dockerfile",
        REPO_ROOT / "backend" / "Dockerfile.gpu",
        REPO_ROOT / "worker" / "Dockerfile",
    ]
    for path in infra_files:
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "multilingual-e5-small",
            "mmarco-minilm-reranker",
            "mmarco-mMiniLMv2",
            "download_onnx_models",
        ):
            assert forbidden not in text, f"{forbidden} must be removed from {path}"

    for dockerfile in (
        REPO_ROOT / "backend" / "Dockerfile",
        REPO_ROOT / "backend" / "Dockerfile.gpu",
        REPO_ROOT / "worker" / "Dockerfile",
    ):
        dtxt = dockerfile.read_text(encoding="utf-8")
        assert "/var/lib/ckpa/sealed-eval-output" in dtxt
        assert "/opt/ckpa/models" in dtxt
        assert "chown -R appuser:appuser" in dtxt
        assert "LOCAL_RERANKER_ENABLED=" in dtxt

    gpu_df = (REPO_ROOT / "backend" / "Dockerfile.gpu").read_text(encoding="utf-8")
    assert "ARG CUDA_MAJOR=13" in gpu_df
    assert 'CUDA_MAJOR}" = "12"' in gpu_df
    assert "--workers" in gpu_df


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_eval_profile_resolves_to_four_isolated_services() -> None:
    config = _resolved_config("eval")
    _assert_isolated_config(config, EVAL_SERVICES)
    services = config["services"]
    assert services["backend"]["profiles"] == ["app", "eval"]
    assert services["worker"]["profiles"] == ["app", "eval"]
    assert services["backend"]["environment"]["LOCAL_RERANKER_ENABLED"] == "false"
    assert services["worker"]["environment"]["LOCAL_RERANKER_ENABLED"] == "false"
    assert services["backend"]["environment"]["LOCAL_ONNX_STRICT_STARTUP"] == "true"
    assert services["backend"]["environment"]["RETRIEVAL_RERANK_CANDIDATES"] == "25"
    assert _volume_mounts(services["backend"]) == [
        (str(REPO_ROOT / "data"), "/app/data", True),
        (str(REPO_ROOT / "prompts"), "/app/prompts", True),
        (str(REPO_ROOT / "models_cache"), "/opt/ckpa/models", True),
    ]
    assert _volume_mounts(services["worker"]) == [
        (str(REPO_ROOT / "data"), "/app/data", True),
        (str(REPO_ROOT / "backend"), "/backend", True),
        (str(REPO_ROOT / "models_cache"), "/opt/ckpa/models", True),
    ]


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_app_profile_resolves_all_seven_services_with_sec04_locks() -> None:
    config = _resolved_config("app")
    _assert_isolated_config(config, APP_SERVICES)
    services = config["services"]
    assert services["frontend"]["environment"]["NEXT_TELEMETRY_DISABLED"] == "1"
    assert services["frontend"]["environment"]["DO_NOT_TRACK"] == "1"
    assert _volume_mounts(services["beat"]) == []


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_gpu_compose_overlay_contract_isolates_cuda_to_single_backend_worker(
    tmp_path: Path,
) -> None:
    no_env = tmp_path / "ci_reset_env_file.yml"
    no_env.write_text(
        "services:\n"
        "  backend:\n"
        "    env_file: !reset []\n"
        "  worker:\n"
        "    env_file: !reset []\n"
        "  beat:\n"
        "    env_file: !reset []\n"
        "  frontend:\n"
        "    env_file: !reset []\n",
        encoding="utf-8",
    )
    config = _resolved_config("app", compose_files=(*GPU_COMPOSE_FILES, "-f", str(no_env)))
    services = config["services"]
    be = services["backend"]
    assert be["environment"]["LOCAL_RERANKER_ENABLED"] == "true"
    assert be["environment"]["LOCAL_ONNX_EXECUTION_PROVIDER"] == "cuda"
    assert be["environment"]["UVICORN_WORKERS"] == "1"
    assert be["environment"]["RETRIEVAL_RERANK_CANDIDATES"] == "25"
    assert be["environment"]["RETRIEVAL_RERANK_FUSION_MODE"] == "pure_rerank"
    assert "--workers" in " ".join(str(x) for x in be["command"])
    assert (str(REPO_ROOT / "models_cache"), "/opt/ckpa/models", True) in _volume_mounts(be)
    devices = be["deploy"]["resources"]["reservations"]["devices"]
    assert len(devices) == 1 and "gpu" in devices[0]["capabilities"]

    for cpu_only_svc in ("worker", "beat"):
        env = services[cpu_only_svc]["environment"]
        assert env["LOCAL_RERANKER_ENABLED"] == "false"
        assert env["LOCAL_ONNX_EXECUTION_PROVIDER"] == "cpu"
        assert "deploy" not in services[cpu_only_svc]
