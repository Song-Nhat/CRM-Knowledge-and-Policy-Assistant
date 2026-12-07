"""Bounded-timeout, fail-safe runtime query embedding helper for hybrid retrieval (ANS 02)."""

from __future__ import annotations

import logging
import math
import os

import httpx

from src.config import settings

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
MAX_EMBEDDING_TIMEOUT_SECONDS = 10.0


def _resolve_embedding_api_key() -> str:
    return (
        settings.EMBEDDING_API_KEY.strip()
        or os.getenv("EMBEDDING_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
        or settings.LLM_API_KEY.strip()
    )


def _resolve_embedding_base_url() -> str:
    raw = (
        settings.EMBEDDING_BASE_URL.strip()
        or os.getenv("EMBEDDING_BASE_URL", "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
        or settings.LLM_BASE_URL.strip()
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
) -> list[float] | None:
    """Generate a bounded-timeout query embedding, silently degrading to None on any failure.

    Guarantees 0ms network overhead when ``EMBEDDING_RUNTIME_ENABLED`` is False or no API key
    is configured, preserving offline/test determinism and OPS 02 p95 latency budgets.
    """
    cleaned = query.strip()
    if not cleaned or not settings.EMBEDDING_RUNTIME_ENABLED:
        return None

    api_key = _resolve_embedding_api_key()
    if not api_key:
        return None

    timeout = min(
        max(float(settings.EMBEDDING_TIMEOUT_SECONDS), 0.1),
        MAX_EMBEDDING_TIMEOUT_SECONDS,
    )
    endpoint = f"{_resolve_embedding_base_url()}/embeddings"
    payload = {
        "model": settings.EMBEDDING_MODEL,
        "input": cleaned,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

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
        return vector
    except Exception as exc:
        logger.warning(
            "runtime_query_embedding_fallback_to_lexical",
            extra={"error": str(exc)},
        )
        return None
