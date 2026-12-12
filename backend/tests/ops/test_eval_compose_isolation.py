"""Contract tests for the isolated evaluation Compose overlay."""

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


def _resolved_config(profile: str) -> dict[str, Any]:
    result = subprocess.run(
        [
            "docker",
            "compose",
            *COMPOSE_FILES,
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


def test_eval_compose_declares_isolation_overrides_and_no_ollama() -> None:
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


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_eval_profile_resolves_to_four_isolated_services() -> None:
    config = _resolved_config("eval")
    _assert_isolated_config(config, EVAL_SERVICES)
    services = config["services"]
    assert services["backend"]["profiles"] == ["app", "eval"]
    assert services["worker"]["profiles"] == ["app", "eval"]
    assert _volume_mounts(services["backend"]) == [
        (str(REPO_ROOT / "data"), "/app/data", True),
        (str(REPO_ROOT / "prompts"), "/app/prompts", True),
    ]
    assert _volume_mounts(services["worker"]) == [
        (str(REPO_ROOT / "data"), "/app/data", True),
        (str(REPO_ROOT / "backend"), "/backend", True),
    ]


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is not installed")
def test_app_profile_resolves_all_seven_services_with_sec04_locks() -> None:
    config = _resolved_config("app")
    _assert_isolated_config(config, APP_SERVICES)
    services = config["services"]
    assert services["frontend"]["environment"]["NEXT_TELEMETRY_DISABLED"] == "1"
    assert services["frontend"]["environment"]["DO_NOT_TRACK"] == "1"
    assert _volume_mounts(services["beat"]) == []
