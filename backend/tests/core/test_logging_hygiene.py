"""Tests for runtime logging configuration and uvicorn health access-log filtering."""

from __future__ import annotations

import logging

import pytest

from src.config import settings
from src.main import _configure_logging, _HealthAccessLogFilter


def _access_record(msg: str, args: tuple[object, ...] = ()) -> logging.LogRecord:
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="uvicorn/protocols/http/h11_impl.py",
        lineno=1,
        msg=msg,
        args=args,
        exc_info=None,
    )


def test_health_access_log_filter_suppresses_only_health_200() -> None:
    log_filter = _HealthAccessLogFilter()

    # Uvicorn-formatted GET /health 200 (both tuple args and pre-formatted message) -> suppressed.
    assert (
        log_filter.filter(
            _access_record(
                '%s - "%s %s HTTP/%s" %d',
                ("127.0.0.1:50000", "GET", "/health", "1.1", 200),
            )
        )
        is False
    )
    assert log_filter.filter(_access_record('127.0.0.1 - "GET /health HTTP/1.1" 200')) is False
    assert (
        log_filter.filter(_access_record('127.0.0.1 - "GET /health?probe=1 HTTP/1.1" 200'))
        is False
    )

    # Degraded /health 503, /health/detail 200, /ready 200, and /api/* 200 -> preserved.
    assert (
        log_filter.filter(
            _access_record(
                '%s - "%s %s HTTP/%s" %d',
                ("127.0.0.1:50000", "GET", "/health", "1.1", 503),
            )
        )
        is True
    )
    assert (
        log_filter.filter(_access_record('127.0.0.1 - "GET /health/detail HTTP/1.1" 200')) is True
    )
    assert log_filter.filter(_access_record('127.0.0.1 - "GET /ready HTTP/1.1" 200')) is True
    assert (
        log_filter.filter(_access_record('127.0.0.1 - "POST /api/v1/answer HTTP/1.1" 200'))
        is True
    )


def test_ckpa_http_middleware_suppresses_health_200_log(caplog: pytest.LogCaptureFixture) -> None:
    from fastapi.testclient import TestClient

    from src.main import app

    caplog.set_level(logging.INFO, logger="ckpa.http")
    with TestClient(app) as client:
        res = client.get("/health")
    assert res.status_code == 200
    assert not any("path=/health" in rec.message for rec in caplog.records)


def test_configure_logging_is_idempotent_and_falls_back_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    ckpa_logger = logging.getLogger("ckpa")
    access_logger = logging.getLogger("uvicorn.access")

    orig_root_handlers = list(root.handlers)
    orig_root_level = root.level
    orig_ckpa_level = ckpa_logger.level
    orig_access_filters = list(access_logger.filters)

    try:
        root.handlers.clear()
        access_logger.filters[:] = [
            f for f in access_logger.filters if not isinstance(f, _HealthAccessLogFilter)
        ]

        monkeypatch.setattr(settings, "LOG_LEVEL", "INVALID_LEVEL")
        _configure_logging()
        _configure_logging()

        assert len(root.handlers) == 1
        assert root.level == logging.INFO
        assert ckpa_logger.level == logging.INFO
        assert sum(isinstance(f, _HealthAccessLogFilter) for f in access_logger.filters) == 1

        monkeypatch.setattr(settings, "LOG_LEVEL", "DEBUG")
        _configure_logging()
        assert len(root.handlers) == 1
        assert root.level == logging.DEBUG
        assert ckpa_logger.level == logging.DEBUG
        assert sum(isinstance(f, _HealthAccessLogFilter) for f in access_logger.filters) == 1
    finally:
        root.handlers[:] = orig_root_handlers
        root.setLevel(orig_root_level)
        ckpa_logger.setLevel(orig_ckpa_level)
        access_logger.filters[:] = orig_access_filters
