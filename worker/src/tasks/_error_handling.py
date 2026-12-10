"""Shared fault classification & bounded exponential retry helpers for Celery worker tasks."""

from __future__ import annotations

import json
import urllib.error
from typing import Any

import redis
from celery import Task
from sqlalchemy.exc import (
    DataError,
    DBAPIError,
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import TimeoutError as SATimeoutError

DEFAULT_MAX_RETRIES = 3
_TRANSIENT_HTTP_STATUSES: frozenset[int] = frozenset({408, 429})


class WorkerTransientError(RuntimeError):
    """Retryable transient infrastructure or upstream HTTP fault (408/429/5xx/network)."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class WorkerPermanentError(RuntimeError):
    """Non-retryable permanent validation, config, auth, or upstream 4xx fault."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


def is_transient_worker_error(exc: BaseException) -> bool:
    """Classify worker exceptions into transient (retryable) vs permanent (fail-fast).

    Explicitly excludes PermissionError/FileNotFoundError/IsADirectoryError/NotADirectoryError
    before checking OSError so Chinese Wall and missing-file failures never retry.
    """
    if isinstance(
        exc,
        WorkerPermanentError
        | PermissionError
        | FileNotFoundError
        | IsADirectoryError
        | NotADirectoryError
        | ValueError
        | TypeError
        | json.JSONDecodeError
        | IntegrityError
        | DataError,
    ):
        return False
    if isinstance(exc, WorkerTransientError):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _TRANSIENT_HTTP_STATUSES or exc.code >= 500
    if isinstance(exc, urllib.error.URLError):
        return True
    if isinstance(
        exc,
        OperationalError
        | InterfaceError
        | DisconnectionError
        | SATimeoutError
        | redis.RedisError
        | ConnectionError
        | TimeoutError,
    ):
        return True
    if isinstance(exc, DBAPIError) and getattr(exc, "connection_invalidated", False):
        return True
    return isinstance(exc, OSError)


def compute_backoff_seconds(retries: int) -> int:
    """Bounded exponential retry delay (5s -> 10s -> 20s, capped at 60s)."""
    attempt = max(0, int(retries))
    return min(60, 5 * (2**attempt))


def handle_task_exception(
    task: Task,
    exc: Exception,
    *,
    logger: Any,
    event: str,
    context: dict[str, Any] | None = None,
) -> None:
    """Log PII-free structured fault metadata and retry only when transient & under ceiling."""
    transient = is_transient_worker_error(exc)
    classification = "transient" if transient else "permanent"
    retries = int(getattr(getattr(task, "request", None), "retries", 0) or 0)
    max_retries = int(getattr(task, "max_retries", DEFAULT_MAX_RETRIES) or DEFAULT_MAX_RETRIES)
    safe_ctx = dict(context or {})

    if transient and retries < max_retries:
        countdown = compute_backoff_seconds(retries)
        logger.warning(
            f"{event}_retrying",
            classification=classification,
            error_type=type(exc).__name__,
            retry_attempt=retries + 1,
            max_retries=max_retries,
            backoff_seconds=countdown,
            **safe_ctx,
        )
        raise task.retry(exc=exc, countdown=countdown) from exc

    logger.error(
        f"{event}_failed",
        classification=classification,
        error_type=type(exc).__name__,
        retry_attempt=retries,
        max_retries=max_retries,
        **safe_ctx,
    )
    raise exc


retry_or_raise = handle_task_exception
