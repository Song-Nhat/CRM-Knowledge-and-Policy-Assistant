"""Bounded-timeout, fail-safe runtime query embedding helper for hybrid retrieval (ANS 02)."""

from __future__ import annotations

import asyncio
import logging
import math
import os
from urllib.parse import urlparse

import httpx

from src.ai_gateway.resilience import CircuitBreaker, is_transient_http_error
from src.config import settings

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
MAX_EMBEDDING_TIMEOUT_SECONDS = 10.0

_EMBEDDING_CIRCUIT_BREAKER = CircuitBreaker(
    failure_threshold=settings.LLM_CIRCUIT_BREAKER_FAILURE_THRESHOLD,
    recovery_seconds=settings.LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS,
    name="embedding_gateway",
)


def get_embedding_circuit_breaker() -> CircuitBreaker:
    """Expose the shared runtime embedding circuit breaker for observability and tests."""
    return _EMBEDDING_CIRCUIT_BREAKER


def _is_openai_embedding_compatible_url(raw_url: str) -> bool:
    """Return True when the URL is empty (default OpenAI) or targets api.openai.com."""
    cleaned = raw_url.strip()
    if not cleaned:
        return True
    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    host = (urlparse(candidate).hostname or "").lower()
    return host == "api.openai.com"


def _has_explicit_embedding_base_url() -> bool:
    return bool(
        settings.EMBEDDING_BASE_URL.strip()
        or os.getenv("EMBEDDING_BASE_URL", "").strip()
        or os.getenv("EMBEDDING_API_BASE", "").strip()
    )


def _resolve_embedding_api_key() -> str:
    explicit_or_openai = (
        settings.EMBEDDING_API_KEY.strip()
        or os.getenv("EMBEDDING_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
    )
    if explicit_or_openai:
        return explicit_or_openai
    if _has_explicit_embedding_base_url() or (
        _is_openai_embedding_compatible_url(_resolve_embedding_base_url())
        and _is_openai_embedding_compatible_url(settings.LLM_BASE_URL)
    ):
        return settings.LLM_API_KEY.strip()
    return ""


def _resolve_embedding_base_url() -> str:
    llm_base = settings.LLM_BASE_URL.strip()
    compatible_llm_base = llm_base if _is_openai_embedding_compatible_url(llm_base) else ""
    raw = (
        settings.EMBEDDING_BASE_URL.strip()
        or os.getenv("EMBEDDING_BASE_URL", "").strip()
        or os.getenv("EMBEDDING_API_BASE", "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
        or compatible_llm_base
        or DEFAULT_EMBEDDING_BASE_URL
    )
    return raw.rstrip("/")


def validate_embedding_vector(
    raw_vector: object, *, expected_dim: int | None = None
) -> list[float] | None:
    """Validate fixed dimension, finite floats, and positive L2 norm; return None if invalid."""
    dim = expected_dim if expected_dim is not None else settings.EMBEDDING_DIM
    if not isinstance(raw_vector, list) or len(raw_vector) != dim:
        return None
    try:
        vector = [float(item) for item in raw_vector]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vector):
        return None
    if math.sqrt(sum(v * v for v in vector)) <= 0.0:
        return None
    return vector


async def embed_query_safe(
    query: str,
    *,
    client: httpx.AsyncClient | None = None,
    circuit_breaker: CircuitBreaker | None = None,
    max_attempts: int = 1,
) -> list[float] | None:
    """Generate a bounded-timeout query embedding, silently degrading to None on any failure.

    Guarantees 0ms network overhead when ``EMBEDDING_RUNTIME_ENABLED`` is False, no API key
    is configured, or the circuit breaker is open, preserving OPS 02 p95 latency budgets.
    """
    cleaned = query.strip()
    if not cleaned or not settings.EMBEDDING_RUNTIME_ENABLED:
        return None

    api_key = _resolve_embedding_api_key()
    if not api_key:
        return None

    breaker = circuit_breaker if circuit_breaker is not None else _EMBEDDING_CIRCUIT_BREAKER
    if not breaker.allow_request():
        logger.warning("runtime_query_embedding_circuit_open")
        return None

    timeout = min(
        max(float(settings.EMBEDDING_TIMEOUT_SECONDS), 0.1),
        MAX_EMBEDDING_TIMEOUT_SECONDS,
    )
    attempts = max(1, min(2, max_attempts))
    endpoint = f"{_resolve_embedding_base_url()}/embeddings"
    payload = {
        "model": settings.EMBEDDING_MODEL,
        "input": cleaned,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    for attempt in range(1, attempts + 1):
        try:
            if client is not None:
                response = await client.post(
                    endpoint,
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout) as owned_client:
                    response = await owned_client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, list) or not data or not isinstance(data[0], dict):
                logger.warning("runtime_query_embedding_invalid_payload")
                return None
            vector = validate_embedding_vector(data[0].get("embedding"))
            if vector is None:
                logger.warning(
                    "runtime_query_embedding_invalid_vector",
                    extra={"expected_dim": settings.EMBEDDING_DIM},
                )
                return None
            breaker.record_success()
            return vector
        except Exception as exc:
            transient = is_transient_http_error(exc)
            if transient:
                breaker.record_failure()
                if attempt < attempts and breaker.allow_request():
                    await asyncio.sleep(0.05)
                    continue
            logger.warning(
                "runtime_query_embedding_fallback_to_lexical",
                extra={"error": str(exc), "attempt": attempt},
            )
            return None
    return None
