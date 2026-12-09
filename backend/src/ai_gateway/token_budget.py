"""Vietnamese-calibrated token counting and transparent passage budget pruning (OPS 08).

Adapted from RAG-Anything's structure-preserving binary-search token budget guard.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from src.modules.knowledge.schemas import PassageSummary

_TOKEN_CHUNK_RE = re.compile(r"[A-Za-z0-9_]+|[^\W\d_]+|\S", re.UNICODE)


@lru_cache(maxsize=1)
def _optional_tiktoken_encoder() -> object | None:
    try:
        import tiktoken  # type: ignore[import-not-found]

        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def count_tokens_vi(text: str) -> int:
    """Count tokens accurately for Vietnamese UTF-8 text and XML prompt envelopes.

    Uses ``tiktoken`` when installed; otherwise applies a calibrated Vietnamese/ASCII
    subword estimator that safely upper-bounds BPE expansion on accented Vietnamese
    without over-penalizing ASCII XML markup.
    """
    if not text:
        return 0
    encoder = _optional_tiktoken_encoder()
    if encoder is not None and hasattr(encoder, "encode"):
        return len(encoder.encode(text))  # type: ignore[no-any-return]

    estimate = 0.0
    for chunk in _TOKEN_CHUNK_RE.findall(text):
        if chunk.isascii():
            if chunk.isalnum() or "_" in chunk:
                # English/ASCII identifiers average ~1 token per 4 chars
                estimate += max(1.0, len(chunk) / 4.0)
            else:
                # Punctuation / XML delimiters
                estimate += 0.75 * len(chunk)
        else:
            # Vietnamese accented syllables typically encode to ~1.7-2.2 BPE tokens
            estimate += max(1.6, len(chunk) * 0.65)
    return max(1, int(math.ceil(estimate)))


@dataclass(frozen=True, slots=True)
class PassageBudgetResult:
    """Result of transparently pruning retrieved passages to fit the OPS 08 token ceiling."""

    kept_passages: tuple[PassageSummary, ...]
    dropped_passage_ids: tuple[str, ...]
    envelope: str
    instruction_tokens: int
    envelope_tokens: int
    total_tokens: int
    exceeds_budget: bool


def prune_passages_to_budget(
    *,
    system_prompt: str,
    passages: Sequence[PassageSummary],
    envelope_builder: Callable[[Sequence[PassageSummary]], str],
    max_input_tokens: int = 6000,
) -> PassageBudgetResult:
    """Retain the longest highest-ranked prefix of passages fitting ``max_input_tokens``.

    Never truncates silently: returns exact ``dropped_passage_ids`` for disclosure via
    headers and ``uncertainty_note``, or flags ``exceeds_budget=True`` if even the top
    passage (or empty-passage prompt) cannot fit within budget.
    """
    inst_tokens = count_tokens_vi(system_prompt)
    passage_tuple = tuple(passages)

    def _measure(count: int) -> tuple[str, int, int]:
        env = envelope_builder(passage_tuple[:count])
        env_tok = count_tokens_vi(env)
        return env, env_tok, inst_tokens + env_tok

    if not passage_tuple:
        env, env_tok, total = _measure(0)
        return PassageBudgetResult(
            kept_passages=(),
            dropped_passage_ids=(),
            envelope=env,
            instruction_tokens=inst_tokens,
            envelope_tokens=env_tok,
            total_tokens=total,
            exceeds_budget=total > max_input_tokens,
        )

    # Fast path: all passages fit without pruning.
    full_env, full_env_tok, full_total = _measure(len(passage_tuple))
    if full_total <= max_input_tokens:
        return PassageBudgetResult(
            kept_passages=passage_tuple,
            dropped_passage_ids=(),
            envelope=full_env,
            instruction_tokens=inst_tokens,
            envelope_tokens=full_env_tok,
            total_tokens=full_total,
            exceeds_budget=False,
        )

    # Check minimum viable 1-passage budget before binary search.
    min_env, min_env_tok, min_total = _measure(1)
    if min_total > max_input_tokens:
        return PassageBudgetResult(
            kept_passages=(),
            dropped_passage_ids=tuple(p.passage_id for p in passage_tuple),
            envelope=min_env,
            instruction_tokens=inst_tokens,
            envelope_tokens=min_env_tok,
            total_tokens=min_total,
            exceeds_budget=True,
        )

    low, high = 1, len(passage_tuple) - 1
    best_env, best_env_tok, best_total = min_env, min_env_tok, min_total
    while low < high:
        mid = (low + high + 1) // 2
        env, env_tok, total = _measure(mid)
        if total <= max_input_tokens:
            low = mid
            best_env, best_env_tok, best_total = env, env_tok, total
        else:
            high = mid - 1

    if low > 1:
        best_env, best_env_tok, best_total = _measure(low)

    kept = passage_tuple[:low]
    dropped = tuple(p.passage_id for p in passage_tuple[low:])
    return PassageBudgetResult(
        kept_passages=kept,
        dropped_passage_ids=dropped,
        envelope=best_env,
        instruction_tokens=inst_tokens,
        envelope_tokens=best_env_tok,
        total_tokens=best_total,
        exceeds_budget=False,
    )
