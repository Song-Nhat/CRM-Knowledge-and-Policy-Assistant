"""Thread-safe prompt registry with contract validation and SHA-256 versioning (SEC 08).

Adapted from RAG-Anything's atomic prompt_manager snapshot pattern.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

_REQUIRED_PROMPT_MARKERS: tuple[str, ...] = ("json", "guidance_text", "verbatim_quotes")


@dataclass(frozen=True, slots=True)
class PromptSnapshot:
    """Immutable validated system prompt version audited on every AnswerPackage."""

    path: str
    content: str
    version: str
    mtime_ns: int


def compute_prompt_version(content: str, *, prefix: str = "v1") -> str:
    """Compute a deterministic short SHA-256 version tag for change-control audits (SEC 08)."""
    digest = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def validate_system_prompt_contract(content: str) -> None:
    """Ensure the authoritative prompt keeps mandatory JSON/grounding markers."""
    lowered = content.lower()
    missing = [marker for marker in _REQUIRED_PROMPT_MARKERS if marker not in lowered]
    if missing:
        raise ValueError(
            "SEC 08 prompt validation failed; missing required contract markers: "
            + ", ".join(missing)
        )


class PromptRegistry:
    """Atomic mtime-aware cache returning validated PromptSnapshot instances."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: dict[str, PromptSnapshot] = {}

    def get_snapshot(
        self,
        prompt_path: Path,
        *,
        validate_contract: bool = True,
    ) -> PromptSnapshot:
        """Load, validate, and version a prompt file atomically when modified on disk."""
        resolved = str(prompt_path.resolve())
        stat = prompt_path.stat()
        with self._lock:
            cached = self._cache.get(resolved)
            if cached is not None and cached.mtime_ns == stat.st_mtime_ns:
                return cached

        content = prompt_path.read_text(encoding="utf-8").strip()
        if validate_contract:
            validate_system_prompt_contract(content)
        snapshot = PromptSnapshot(
            path=resolved,
            content=content,
            version=compute_prompt_version(content),
            mtime_ns=stat.st_mtime_ns,
        )
        with self._lock:
            self._cache[resolved] = snapshot
        return snapshot

    def reset(self) -> None:
        with self._lock:
            self._cache.clear()


_DEFAULT_PROMPT_REGISTRY = PromptRegistry()


def get_default_prompt_registry() -> PromptRegistry:
    """Return the process-wide atomic PromptRegistry instance."""
    return _DEFAULT_PROMPT_REGISTRY
