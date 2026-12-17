"""Shared pure token-budget evaluator enforcing OPS 08 hard ceilings (<=6000 in / <=900 out)."""

from __future__ import annotations

from dataclasses import dataclass

from src.config import settings
from src.shared.exceptions import QuotaExceeded


@dataclass(frozen=True, slots=True)
class TokenBudgetVerdict:
    """Pure evaluation result for OPS 08 token caps without domain-module coupling."""

    allowed: bool
    input_tokens: int
    instruction_tokens: int
    total_input_tokens: int
    max_input_tokens: int
    output_tokens: int
    max_output_tokens: int
    silent_truncation_permitted: bool = False
    reason: str | None = None


def evaluate_token_budget(
    *,
    input_tokens: int,
    output_tokens: int = 0,
    instruction_tokens: int = 0,
    max_input_tokens: int | None = None,
    max_output_tokens: int | None = None,
    raise_on_exceed: bool = True,
) -> TokenBudgetVerdict:
    """Evaluate <=6000 in (incl. instructions) / <=900 out caps; never silently truncate."""
    if input_tokens < 0 or output_tokens < 0 or instruction_tokens < 0:
        raise ValueError("Token counts must be non-negative.")

    total_input = input_tokens + instruction_tokens
    max_in = settings.LLM_MAX_INPUT_TOKENS if max_input_tokens is None else max_input_tokens
    max_out = settings.LLM_MAX_OUTPUT_TOKENS if max_output_tokens is None else max_output_tokens
    reason: str | None = None
    allowed = True

    if total_input > max_in:
        allowed = False
        reason = (
            f"OPS 08 input token cap exceeded ({total_input}/{max_in}, "
            "including instructions); silent truncation is forbidden."
        )
    elif output_tokens > max_out:
        allowed = False
        reason = (
            f"OPS 08 output token cap exceeded ({output_tokens}/{max_out}); "
            "silent truncation is forbidden."
        )

    verdict = TokenBudgetVerdict(
        allowed=allowed,
        input_tokens=input_tokens,
        instruction_tokens=instruction_tokens,
        total_input_tokens=total_input,
        max_input_tokens=max_in,
        output_tokens=output_tokens,
        max_output_tokens=max_out,
        silent_truncation_permitted=False,
        reason=reason,
    )
    if not allowed and raise_on_exceed:
        raise QuotaExceeded(reason or "OPS 08 token budget exceeded.")
    return verdict


__all__ = ["TokenBudgetVerdict", "evaluate_token_budget"]
