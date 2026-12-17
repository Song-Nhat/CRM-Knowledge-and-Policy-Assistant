"""Regression tests for embedding config hygiene across gateway & worker (015 Stream B)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.ai_gateway.embeddings import embed_query_safe
from src.config import settings
from src.modules.policy.admin.service import AdminService
from src.shared.embedding_config import (
    DEFAULT_EMBEDDING_BASE_URL,
    is_openai_embedding_compatible_url,
    resolve_embedding_config,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WORKER_DIR = _REPO_ROOT / "worker"


def _load_index_task_module() -> Any:
    """Import worker/src/tasks/index_task.py cleanly without colliding with backend src."""
    module_path = _WORKER_DIR / "src" / "tasks" / "index_task.py"
    celery_app_path = _WORKER_DIR / "src" / "celery_app.py"

    saved_src = sys.modules.get("src")
    saved_celery = sys.modules.get("src.celery_app")
    saved_tasks = sys.modules.get("src.tasks")
    try:
        celery_spec = importlib.util.spec_from_file_location("src.celery_app", celery_app_path)
        assert celery_spec is not None and celery_spec.loader is not None
        celery_mod = importlib.util.module_from_spec(celery_spec)
        sys.modules["src.celery_app"] = celery_mod
        celery_spec.loader.exec_module(celery_mod)

        spec = importlib.util.spec_from_file_location("worker_index_task_015", module_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if saved_src is not None:
            sys.modules["src"] = saved_src
        if saved_celery is not None:
            sys.modules["src.celery_app"] = saved_celery
        else:
            sys.modules.pop("src.celery_app", None)
        if saved_tasks is not None:
            sys.modules["src.tasks"] = saved_tasks


def _clear_embedding_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "EMBEDDING_PROVIDER",
        "EMBEDDING_API_KEY",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_API_BASE",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "LLM_API_KEY",
        "LLM_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)


def _clear_embedding_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMBEDDING_RUNTIME_ENABLED", True)
    monkeypatch.setattr(settings, "EMBEDDING_DIM", 4)
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "")
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "")
    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "")


@pytest.mark.asyncio
async def test_embed_query_safe_skips_non_openai_and_lookalike_hosts_with_zero_http_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests_seen: list[httpx.Request] = []

    def _fail_if_called(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_if_called)) as client:
        # 1) Chat-only Groq LLM_BASE_URL
        _clear_embedding_env(monkeypatch)
        _clear_embedding_settings(monkeypatch)
        monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.groq.com/openai/v1")
        monkeypatch.setattr(settings, "LLM_API_KEY", "groq-key")
        assert await embed_query_safe("chính sách bảo hành", client=client) is None

        # 2) Lookalike domain must never match api.openai.com
        _clear_embedding_env(monkeypatch)
        _clear_embedding_settings(monkeypatch)
        monkeypatch.setattr(
            settings, "LLM_BASE_URL", "https://api.openai.com.attacker.example/v1"
        )
        monkeypatch.setattr(settings, "LLM_API_KEY", "secret-llm-key")
        assert await embed_query_safe("chính sách bảo hành", client=client) is None

        # 3) Non-OpenAI OPENAI_BASE_URL with empty LLM_BASE_URL must not send LLM_API_KEY
        _clear_embedding_env(monkeypatch)
        _clear_embedding_settings(monkeypatch)
        monkeypatch.setenv("OPENAI_BASE_URL", "https://api.groq.com/openai/v1")
        monkeypatch.setattr(settings, "LLM_API_KEY", "secret-llm-key")
        assert await embed_query_safe("chính sách bảo hành", client=client) is None

    assert requests_seen == []


@pytest.mark.asyncio
async def test_embed_query_safe_supports_embedding_api_base_and_controlled_llm_key_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)

    seen: list[tuple[str, str | None]] = []

    def _ok_transport(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"embedding": [0.5, 0.5, 0.5, 0.5]}]})

    # 1) Legacy EMBEDDING_API_BASE + EMBEDDING_API_KEY
    monkeypatch.setenv("EMBEDDING_API_BASE", "https://legacy-embed.example.test/v1/")
    monkeypatch.setenv("EMBEDDING_API_KEY", "embed-key-1")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("bảo hành", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]
    assert seen[-1] == ("https://legacy-embed.example.test/v1/embeddings", "Bearer embed-key-1")

    # 2) LLM_API_KEY fallback allowed when explicit EMBEDDING_BASE_URL targets api.openai.com
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "LLM_API_KEY", "openai-shared-key")
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://api.openai.com/v1/")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("chiết khấu", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]
    assert seen[-1] == ("https://api.openai.com/v1/embeddings", "Bearer openai-shared-key")

    # 3) LLM_API_KEY fallback allowed when LLM_BASE_URL targets api.openai.com
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "openai-llm-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("hoàn tiền", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]
    assert seen[-1] == ("https://api.openai.com/v1/embeddings", "Bearer openai-llm-key")


@pytest.mark.asyncio
async def test_embed_query_safe_never_leaks_llm_key_to_custom_embedding_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC HIGH-01: custom third-party EMBEDDING_BASE_URL without EMBEDDING_API_KEY fails closed."""
    requests_seen: list[httpx.Request] = []

    def _fail_if_called(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]})

    scenarios = [
        {
            "EMBEDDING_BASE_URL": "https://embed.example.test/v1",
            "LLM_BASE_URL": "https://api.groq.com/openai/v1",
            "LLM_API_KEY": "groq-secret-key",
        },
        {
            "EMBEDDING_BASE_URL": "https://embed.example.test/v1",
            "LLM_BASE_URL": "https://api.openai.com/v1",
            "LLM_API_KEY": "openai-secret-key",
            "OPENAI_API_KEY": "sk-openai-should-not-leak",
        },
        {
            "EMBEDDING_BASE_URL": "https://embed.example.test/v1",
            "LLM_BASE_URL": "",
            "LLM_API_KEY": "openai-secret-key",
        },
        {
            "EMBEDDING_API_BASE": "https://legacy-embed.example.test/v1",
            "LLM_BASE_URL": "",
            "LLM_API_KEY": "openai-secret-key",
        },
        {
            "EMBEDDING_BASE_URL": "https://api.openai.com/v1",
            "LLM_BASE_URL": "https://api.groq.com/openai/v1",
            "LLM_API_KEY": "groq-secret-key",
        },
    ]

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_if_called)) as client:
        for case in scenarios:
            _clear_embedding_env(monkeypatch)
            _clear_embedding_settings(monkeypatch)
            for key, value in case.items():
                if hasattr(settings, key):
                    monkeypatch.setattr(settings, key, value)
                else:
                    monkeypatch.setenv(key, value)
            assert await embed_query_safe("chính sách bảo hành", client=client) is None

    assert requests_seen == []


def test_worker_generate_embeddings_rejects_groq_llm_key_and_prefers_embedding_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index_task = _load_index_task_module()
    _clear_embedding_env(monkeypatch)

    urlopen_calls: list[tuple[str, str | None]] = []

    class _FakeResponse:
        def __init__(self, body: dict[str, object]) -> None:
            self._payload = json.dumps(body).encode("utf-8")

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            _ = args

        def read(self) -> bytes:
            return self._payload

    def _fake_urlopen(request: Any, timeout: int = 60) -> _FakeResponse:
        _ = timeout
        urlopen_calls.append((request.full_url, request.headers.get("Authorization")))
        return _FakeResponse({"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}]})

    monkeypatch.setattr(index_task.urllib.request, "urlopen", _fake_urlopen)

    # 1) Groq LLM key without embedding key/base raises WorkerPermanentError (0 HTTP calls)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "groq-key")
    with pytest.raises(index_task.WorkerPermanentError):
        index_task._generate_embeddings(["hello"], dim=4)
    assert urlopen_calls == []

    # 2) Lookalike domain must never match api.openai.com
    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com.attacker.example/v1")
    monkeypatch.setenv("LLM_API_KEY", "secret-llm-key")
    with pytest.raises(index_task.WorkerPermanentError):
        index_task._generate_embeddings(["hello"], dim=4)
    assert urlopen_calls == []

    # 3) Non-OpenAI OPENAI_BASE_URL with empty LLM_BASE_URL must not send LLM_API_KEY
    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "secret-llm-key")
    with pytest.raises(index_task.WorkerPermanentError):
        index_task._generate_embeddings(["hello"], dim=4)
    assert urlopen_calls == []

    # 4) Custom non-OpenAI EMBEDDING_BASE_URL with blank EMBEDDING_API_KEY never leaks LLM_API_KEY
    for bad_env in (
        {
            "EMBEDDING_BASE_URL": "https://embed.example.test/v1",
            "LLM_API_KEY": "secret-llm-key",
        },
        {
            "EMBEDDING_BASE_URL": "https://embed.example.test/v1",
            "LLM_BASE_URL": "https://api.openai.com/v1",
            "LLM_API_KEY": "openai-llm-key",
            "OPENAI_API_KEY": "sk-openai-should-not-leak",
        },
        {
            "EMBEDDING_API_BASE": "https://legacy-embed.example.test/v1",
            "LLM_API_KEY": "secret-llm-key",
        },
        {
            "EMBEDDING_BASE_URL": "https://api.openai.com/v1",
            "LLM_BASE_URL": "https://api.groq.com/openai/v1",
            "LLM_API_KEY": "groq-key",
        },
    ):
        _clear_embedding_env(monkeypatch)
        for k, v in bad_env.items():
            monkeypatch.setenv(k, v)
        with pytest.raises(index_task.WorkerPermanentError):
            index_task._generate_embeddings(["hello"], dim=4)
        assert urlopen_calls == []

    # 5) Explicit api.openai.com EMBEDDING_BASE_URL allows LLM_API_KEY when LLM_BASE_URL is OpenAI
    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://api.openai.com/v1/")
    monkeypatch.setenv("LLM_API_KEY", "openai-shared-key")
    vectors, _model = index_task._generate_embeddings(["hello"], dim=4)
    assert vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert urlopen_calls == [("https://api.openai.com/v1/embeddings", "Bearer openai-shared-key")]
    urlopen_calls.clear()

    # 6) EMBEDDING_BASE_URL takes precedence over EMBEDDING_API_BASE when EMBEDDING_API_KEY is set
    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://primary-embed.example.test/v1/")
    monkeypatch.setenv("EMBEDDING_API_BASE", "https://legacy-embed.example.test/v1")
    monkeypatch.setenv("EMBEDDING_API_KEY", "embed-key-2")
    vectors, _model = index_task._generate_embeddings(["hello"], dim=4)
    assert vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert urlopen_calls == [
        ("https://primary-embed.example.test/v1/embeddings", "Bearer embed-key-2")
    ]


def test_admin_service_is_embedding_provider_configured_enforces_key_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AdminService.is_embedding_provider_configured matches canonical fail-closed rules."""
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "APP_ENV", "development")

    # Custom third-party EMBEDDING_BASE_URL + blank EMBEDDING_API_KEY must be False even with LLM
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://embed.example.test/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "secret-llm-key")
    assert AdminService.is_embedding_provider_configured() is False

    # Chat-only Groq LLM_BASE_URL + LLM_API_KEY without embedding key must be False
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "groq-key")
    assert AdminService.is_embedding_provider_configured() is False

    # Explicit EMBEDDING_API_KEY with custom EMBEDDING_BASE_URL is True
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://embed.example.test/v1")
    monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "embed-key-custom")
    assert AdminService.is_embedding_provider_configured() is True

    # OpenAI host with LLM_API_KEY fallback is True
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "openai-llm-key")
    assert AdminService.is_embedding_provider_configured() is True

    # Local provider allowed only in explicit non-prod envs
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    assert AdminService.is_embedding_provider_configured() is True
    for blocked_env in ("production", "staging", "ci"):
        monkeypatch.setattr(settings, "APP_ENV", blocked_env)
        assert AdminService.is_embedding_provider_configured() is False


def test_shared_embedding_config_url_and_boundary_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Direct unit tests for shared canonical URL & config helper."""
    assert is_openai_embedding_compatible_url("") is True
    assert is_openai_embedding_compatible_url("https://api.openai.com/v1") is True
    assert is_openai_embedding_compatible_url("http://api.openai.com/v1") is False
    assert is_openai_embedding_compatible_url("https://api.openai.com:8443/v1") is False
    assert is_openai_embedding_compatible_url("https://api.openai.com:badport/v1") is False
    assert is_openai_embedding_compatible_url("https://[::1/v1") is False
    assert is_openai_embedding_compatible_url("https://@api.openai.com/v1") is False
    assert is_openai_embedding_compatible_url("https://api.openai.com@evil.example/v1") is False
    assert is_openai_embedding_compatible_url("https://api.openai.com.attacker.example/v1") is False

    # Malformed EMBEDDING_BASE_URL fails closed in AdminService without raising ValueError (500)
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://api.openai.com:badport/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "secret-llm-key")
    assert AdminService.is_embedding_provider_configured() is False

    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://third-party.example.test/v1/")
    monkeypatch.setenv("LLM_API_KEY", "should-never-leak")
    cfg = resolve_embedding_config()
    assert cfg.base_url == "https://third-party.example.test/v1"
    assert cfg.api_key == ""
    assert cfg.is_configured is False

    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("LLM_API_KEY", "openai-default-key")
    cfg_default = resolve_embedding_config()
    assert cfg_default.base_url == DEFAULT_EMBEDDING_BASE_URL
    assert cfg_default.api_key == "openai-default-key"
    assert cfg_default.is_configured is True


def test_worker_index_task_import_succeeds_without_backend_shared_for_beat(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Beat container runs without backend/ mounted; importing celery_app/index_task must work."""
    monkeypatch.setenv("CKPA_BACKEND_ROOT", str(tmp_path / "missing-backend"))
    monkeypatch.setitem(sys.modules, "src.shared", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "src.shared.embedding_config", None)  # type: ignore[arg-type]
    monkeypatch.delitem(sys.modules, "shared_embedding_config", raising=False)

    mod = _load_index_task_module()
    assert hasattr(mod, "activate_scheduled_policies")
    assert hasattr(mod, "probe_ops06_uptime")

    with pytest.raises(RuntimeError, match="unavailable in this worker"):
        mod._generate_embeddings(["hello"], dim=4)
