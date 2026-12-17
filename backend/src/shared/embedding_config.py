"""Canonical embedding provider, base URL, and API key resolution (SEC HIGH-01)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

DEFAULT_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
ALLOWED_LOCAL_EMBEDDING_ENVS: frozenset[str] = frozenset(
    {"test", "local", "development", "isolated-test"}
)


@dataclass(frozen=True, slots=True)
class EmbeddingConfig:
    """Resolved embedding provider configuration with fail-closed key isolation."""

    provider: str
    base_url: str
    api_key: str
    local_allowed: bool
    is_configured: bool


def is_openai_embedding_compatible_url(raw_url: str) -> bool:
    """Return True when the URL is empty (default OpenAI) or targets https://api.openai.com."""
    cleaned = raw_url.strip()
    if not cleaned:
        return True
    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    try:
        parsed = urlparse(candidate)
        port = parsed.port
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return (
        parsed.scheme.lower() == "https"
        and host == "api.openai.com"
        and port in (None, 443)
        and "@" not in parsed.netloc
        and not parsed.username
        and not parsed.password
    )


def _read_setting_or_env(settings_obj: Any, attr: str, *env_names: str) -> str:
    if settings_obj is not None:
        setting_val = (getattr(settings_obj, attr, "") or "").strip()
        if setting_val:
            return setting_val
    for name in env_names:
        env_val = os.getenv(name, "").strip()
        if env_val:
            return env_val
    return ""


def _read_setting_only_or_env(
    settings_obj: Any, attr: str, env_name: str, default: str = ""
) -> str:
    if settings_obj is not None:
        return (getattr(settings_obj, attr, "") or "").strip()
    return os.getenv(env_name, default).strip()


def resolve_embedding_config(settings_obj: Any = None) -> EmbeddingConfig:
    """Resolve embedding provider, base URL, and API key without leaking LLM_API_KEY.

    ``LLM_API_KEY`` and ``OPENAI_API_KEY`` fallbacks are permitted ONLY when the
    resolved embedding target is ``api.openai.com`` (and for ``LLM_API_KEY``,
    ``LLM_BASE_URL`` also targets OpenAI or is unset). An explicit third-party
    ``EMBEDDING_BASE_URL`` / ``EMBEDDING_API_BASE`` / ``OPENAI_BASE_URL`` with a
    blank ``EMBEDDING_API_KEY`` resolves to an empty API key so chat credentials
    are never sent to external embedding endpoints.
    """
    provider = os.getenv("EMBEDDING_PROVIDER", "").strip().lower()
    app_env = _read_setting_only_or_env(
        settings_obj, "APP_ENV", "APP_ENV", "development"
    ).lower()
    local_allowed = app_env in ALLOWED_LOCAL_EMBEDDING_ENVS

    llm_base = _read_setting_only_or_env(settings_obj, "LLM_BASE_URL", "LLM_BASE_URL")
    compatible_llm_base = llm_base if is_openai_embedding_compatible_url(llm_base) else ""
    explicit_embedding_base = _read_setting_or_env(
        settings_obj,
        "EMBEDDING_BASE_URL",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_API_BASE",
    )
    openai_base = os.getenv("OPENAI_BASE_URL", "").strip()
    raw_base = (
        explicit_embedding_base
        or openai_base
        or compatible_llm_base
        or DEFAULT_EMBEDDING_BASE_URL
    )
    base_url = raw_base.rstrip("/")

    explicit_embedding_key = _read_setting_or_env(
        settings_obj, "EMBEDDING_API_KEY", "EMBEDDING_API_KEY"
    )
    if explicit_embedding_key:
        api_key = explicit_embedding_key
    elif is_openai_embedding_compatible_url(base_url):
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        if openai_key:
            api_key = openai_key
        elif is_openai_embedding_compatible_url(llm_base):
            api_key = _read_setting_only_or_env(settings_obj, "LLM_API_KEY", "LLM_API_KEY")
        else:
            api_key = ""
    else:
        api_key = ""

    is_configured = local_allowed if provider == "local" else bool(api_key)
    return EmbeddingConfig(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        local_allowed=local_allowed,
        is_configured=is_configured,
    )


def resolve_embedding_base_url(settings_obj: Any = None) -> str:
    """Resolve the normalized embedding endpoint base URL without trailing slash."""
    return resolve_embedding_config(settings_obj).base_url


def resolve_embedding_api_key(settings_obj: Any = None) -> str:
    """Resolve the embedding API key with fail-closed third-party endpoint isolation."""
    return resolve_embedding_config(settings_obj).api_key


def is_embedding_provider_configured(settings_obj: Any = None) -> bool:
    """Return True when embedding credentials or an allowed local provider are configured."""
    return resolve_embedding_config(settings_obj).is_configured
