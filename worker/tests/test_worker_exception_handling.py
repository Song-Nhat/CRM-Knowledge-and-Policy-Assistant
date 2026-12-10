"""Spec 005 worker exception handling, fault classification, bounded retry & uptime probe tests."""

from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from unittest.mock import MagicMock, patch

import pytest
import redis
from celery.exceptions import Retry
from sqlalchemy.exc import DataError, IntegrityError, OperationalError

from src.tasks import eval_task, import_task, index_task
from src.tasks._error_handling import (
    WorkerPermanentError,
    WorkerTransientError,
    compute_backoff_seconds,
    is_transient_worker_error,
)


def _http_error(code: int, body: bytes = b"upstream detail") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://api.example.test/v1/embeddings",
        code=code,
        msg="ERR",
        hdrs=Message(),
        fp=io.BytesIO(body),
    )


def test_fault_classifier_separates_transient_from_permanent_and_security_errors() -> None:
    """Transient DB/network/429/5xx errors retry; Chinese Wall/4xx/value/integrity fail fast."""
    assert is_transient_worker_error(OperationalError("SELECT 1", {}, Exception("down"))) is True
    assert is_transient_worker_error(redis.ConnectionError("redis down")) is True
    assert is_transient_worker_error(ConnectionRefusedError("refused")) is True
    assert is_transient_worker_error(TimeoutError("timeout")) is True
    assert is_transient_worker_error(urllib.error.URLError("dns error")) is True
    assert is_transient_worker_error(_http_error(429)) is True
    assert is_transient_worker_error(_http_error(503)) is True
    assert is_transient_worker_error(WorkerTransientError("retryable", status_code=502)) is True

    # Permanent errors including OSError subclasses PermissionError & FileNotFoundError
    assert is_transient_worker_error(PermissionError("CHINESE_WALL_BLOCKED")) is False
    assert is_transient_worker_error(FileNotFoundError("missing.csv")) is False
    assert is_transient_worker_error(ValueError("bad input")) is False
    assert is_transient_worker_error(TypeError("bad type")) is False
    assert is_transient_worker_error(json.JSONDecodeError("bad", "{", 1)) is False
    assert is_transient_worker_error(IntegrityError("INSERT", {}, Exception("dup"))) is False
    assert is_transient_worker_error(DataError("INSERT", {}, Exception("bad"))) is False
    assert is_transient_worker_error(_http_error(400)) is False
    assert is_transient_worker_error(_http_error(401)) is False
    assert is_transient_worker_error(_http_error(403)) is False
    assert is_transient_worker_error(WorkerPermanentError("bad key", status_code=401)) is False

    assert [compute_backoff_seconds(i) for i in range(5)] == [5, 10, 20, 40, 60]


def test_generate_embeddings_classifies_http_429_5xx_vs_4xx_and_malformed_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_generate_embeddings distinguishes transient 429/5xx/network from permanent 4xx/JSON."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-test-secret-never-leak")
    monkeypatch.setenv("EMBEDDING_API_BASE", "https://api.example.test/v1")

    with patch("urllib.request.urlopen", side_effect=_http_error(429)):
        with pytest.raises(WorkerTransientError) as exc_429:
            index_task._generate_embeddings(["hello"], dim=4)
    assert exc_429.value.status_code == 429
    assert "sk-test-secret" not in str(exc_429.value)

    with patch("urllib.request.urlopen", side_effect=_http_error(502)):
        with pytest.raises(WorkerTransientError) as exc_502:
            index_task._generate_embeddings(["hello"], dim=4)
    assert exc_502.value.status_code == 502

    with patch("urllib.request.urlopen", side_effect=_http_error(401)):
        with pytest.raises(WorkerPermanentError) as exc_401:
            index_task._generate_embeddings(["hello"], dim=4)
    assert exc_401.value.status_code == 401
    assert "sk-test-secret" not in str(exc_401.value)

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("dns timeout")):
        with pytest.raises(WorkerTransientError):
            index_task._generate_embeddings(["hello"], dim=4)

    class _BadJsonResp:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return b"<html>502 Bad Gateway</html>"

    with patch("urllib.request.urlopen", return_value=_BadJsonResp()):
        with pytest.raises(ValueError, match="malformed JSON"):
            index_task._generate_embeddings(["hello"], dim=4)


def test_embed_fallback_does_not_loop_per_item_on_permanent_auth_error() -> None:
    """Permanent upstream errors (401/403) abort immediately without N per-item API calls."""
    calls = 0

    def _always_401(_texts: list[str], *, dim: int):
        nonlocal calls
        calls += 1
        raise WorkerPermanentError("HTTP 401", status_code=401)

    with patch.object(index_task, "_generate_embeddings", side_effect=_always_401):
        with pytest.raises(WorkerPermanentError):
            index_task._embed_passages_with_fallback(["p1", "p2", "p3"], dim=4)
    assert calls == 1


def test_celery_tasks_retry_transient_errors_and_fail_fast_on_permanent_errors() -> None:
    """index_passages, activate_scheduled_policies, run_batch_import, check_staleness retry."""
    retry_sentinel = Retry("scheduled")

    # 1) Transient OperationalError schedules bounded retry (countdown=5 on attempt 0)
    with (
        patch.object(
            index_task,
            "_index_passages_async",
            side_effect=OperationalError("SELECT 1", {}, Exception("conn reset")),
        ),
        patch.object(index_task.index_passages, "retry", side_effect=retry_sentinel) as mock_retry,
    ):
        with pytest.raises(Retry):
            index_task.index_passages.run("DVER-001")
    mock_retry.assert_called_once()
    assert mock_retry.call_args.kwargs["countdown"] == 5

    # 2) Permanent ValueError fails fast without retry
    with (
        patch.object(index_task, "_index_passages_async", side_effect=ValueError("invalid dim")),
        patch.object(index_task.index_passages, "retry", side_effect=retry_sentinel) as mock_retry,
    ):
        with pytest.raises(ValueError, match="invalid dim"):
            index_task.index_passages.run("DVER-001")
    mock_retry.assert_not_called()

    # 3) import_task.run_batch_import retries transient error, fails fast on permanent error
    with (
        patch.object(
            import_task,
            "_run_batch_import_async",
            side_effect=ConnectionRefusedError("postgres down"),
        ),
        patch.object(
            import_task.run_batch_import, "retry", side_effect=retry_sentinel
        ) as mock_imp_retry,
    ):
        with pytest.raises(Retry):
            import_task.run_batch_import.run("B-1", "passages", "delta")
    mock_imp_retry.assert_called_once()

    with (
        patch.object(
            import_task,
            "_run_batch_import_async",
            side_effect=ValueError("bad manifest"),
        ),
        patch.object(
            import_task.run_batch_import, "retry", side_effect=retry_sentinel
        ) as mock_imp_retry,
    ):
        with pytest.raises(ValueError, match="bad manifest"):
            import_task.run_batch_import.run("B-1", "passages", "delta")
    mock_imp_retry.assert_not_called()

    # 4) activate_scheduled_policies & check_staleness retry transient DB timeouts
    with (
        patch.object(
            index_task,
            "_activate_scheduled_policies",
            side_effect=TimeoutError("pg timeout"),
        ),
        patch.object(
            index_task.activate_scheduled_policies, "retry", side_effect=retry_sentinel
        ) as mock_act_retry,
    ):
        with pytest.raises(Retry):
            index_task.activate_scheduled_policies.run()
    mock_act_retry.assert_called_once()

    with (
        patch.object(
            import_task,
            "_check_staleness_async",
            side_effect=TimeoutError("pg timeout"),
        ),
        patch.object(
            import_task.check_staleness, "retry", side_effect=retry_sentinel
        ) as mock_stale_retry,
    ):
        with pytest.raises(Retry):
            import_task.check_staleness.run()
    mock_stale_retry.assert_called_once()


def test_eval_task_never_retries_chinese_wall_permission_error() -> None:
    """run_evaluation logs and immediately propagates Chinese Wall PermissionError."""
    with patch.object(eval_task.logger, "error") as mock_log:
        with pytest.raises(PermissionError, match="CHINESE_WALL_BLOCKED"):
            eval_task.run_evaluation.run("RUN-CW-1", "sealed_100", allow_sealed=False)
    mock_log.assert_called_once()
    assert mock_log.call_args.kwargs["classification"] == "permanent"
    assert mock_log.call_args.kwargs["error_type"] == "PermissionError"


def test_probe_ops06_uptime_handles_oserror_and_timeout_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """probe_ops06_uptime catches OSError & TimeoutError on DB and Redis without crashing."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://ckpa:pass@127.0.0.1:5432/ckpa")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")

    fake_engine = MagicMock()
    fake_engine.connect.side_effect = ConnectionRefusedError("postgres refused")

    with (
        patch.object(index_task, "create_engine", return_value=fake_engine),
        patch.object(index_task.redis, "from_url", side_effect=TimeoutError("redis timeout")),
    ):
        res = index_task.probe_ops06_uptime.run()

    assert res["healthy"] is False
    assert res["components"] == {"database": False, "redis": False}
    assert res["sla_met"] is False
    fake_engine.dispose.assert_called_once()
