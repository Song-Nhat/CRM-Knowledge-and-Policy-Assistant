"""Transient-only retry classifier and thread-safe CircuitBreaker (OPS 02/06/08).

Adapted from RAG-Anything's resilience primitives, strictly bounded for CKPA's
2-call/package cap and 25s p95 latency target.
"""

from __future__ import annotations

import threading
import time
from typing import Literal

import httpx

_TRANSIENT_HTTP_STATUSES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class CircuitOpenError(RuntimeError):
    """Raised when the outbound provider circuit breaker is open (fail-closed)."""


def is_transient_http_error(exc: BaseException) -> bool:
    """Return True only for retryable network/timeout/429/5xx upstream failures."""
    if isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.PoolTimeout,
        ),
    ):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _TRANSIENT_HTTP_STATUSES
    return False


class CircuitBreaker:
    """Lightweight closed/open/half-open circuit breaker protecting OPS 02 p95 budgets."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        recovery_seconds: float = 30.0,
        name: str = "llm_gateway",
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_seconds <= 0.0:
            raise ValueError("recovery_seconds must be > 0")
        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._lock = threading.Lock()
        self._state: Literal["closed", "open", "half_open"] = "closed"
        self._consecutive_failures = 0
        self._opened_at = 0.0

    @property
    def state(self) -> Literal["closed", "open", "half_open"]:
        with self._lock:
            if self._state == "open" and (
                time.monotonic() - self._opened_at >= self._recovery_seconds
            ):
                self._state = "half_open"
            return self._state

    @property
    def consecutive_failures(self) -> int:
        with self._lock:
            return self._consecutive_failures

    def allow_request(self) -> bool:
        """Return True if a call may proceed; transitions expired OPEN -> HALF_OPEN."""
        with self._lock:
            if self._state == "closed":
                return True
            if self._state == "open":
                if time.monotonic() - self._opened_at >= self._recovery_seconds:
                    self._state = "half_open"
                    return True
                return False
            # half_open permits probe calls
            return True

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._state = "closed"
            self._opened_at = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if (
                self._state == "half_open"
                or self._consecutive_failures >= self._failure_threshold
            ):
                self._state = "open"
                self._opened_at = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._state = "closed"
            self._opened_at = 0.0
