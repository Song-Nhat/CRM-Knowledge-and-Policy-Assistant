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

    # 2) LLM_API_KEY fallback allowed when explicit EMBEDDING_BASE_URL is configured
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "shared-key")
    monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", "https://embed.example.test/v1")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("chiết khấu", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]
    assert seen[-1] == ("https://embed.example.test/v1/embeddings", "Bearer shared-key")

    # 3) LLM_API_KEY fallback allowed when LLM_BASE_URL targets api.openai.com
    _clear_embedding_env(monkeypatch)
    _clear_embedding_settings(monkeypatch)
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "openai-llm-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport)) as client:
        vec = await embed_query_safe("hoàn tiền", client=client)
    assert vec == [0.5, 0.5, 0.5, 0.5]
    assert seen[-1] == ("https://api.openai.com/v1/embeddings", "Bearer openai-llm-key")


def test_worker_generate_embeddings_rejects_groq_llm_key_and_prefers_embedding_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index_task = _load_index_task_module()
    _clear_embedding_env(monkeypatch)

    urlopen_calls: list[str] = []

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
        urlopen_calls.append(request.full_url)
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

    # 4) EMBEDDING_BASE_URL takes precedence over EMBEDDING_API_BASE
    _clear_embedding_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://primary-embed.example.test/v1/")
    monkeypatch.setenv("EMBEDDING_API_BASE", "https://legacy-embed.example.test/v1")
    monkeypatch.setenv("EMBEDDING_API_KEY", "embed-key-2")
    vectors, _model = index_task._generate_embeddings(["hello"], dim=4)
    assert vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert urlopen_calls == ["https://primary-embed.example.test/v1/embeddings"]
