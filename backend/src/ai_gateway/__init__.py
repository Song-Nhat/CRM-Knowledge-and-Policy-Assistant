"""Layer 4 vendor-neutral AI Gateway package (Cloud API first, AI Local later)."""

from src.ai_gateway.gateway import OpenAICompatibleGateway
from src.ai_gateway.prompts import PromptRegistry, PromptSnapshot, compute_prompt_version
from src.ai_gateway.resilience import CircuitBreaker, CircuitOpenError, is_transient_http_error
from src.ai_gateway.token_budget import (
    PassageBudgetResult,
    count_tokens_vi,
    prune_passages_to_budget,
)

__all__ = [
    "CircuitBreaker",
    "CircuitOpenError",
    "OpenAICompatibleGateway",
    "PassageBudgetResult",
    "PromptRegistry",
    "PromptSnapshot",
    "compute_prompt_version",
    "count_tokens_vi",
    "is_transient_http_error",
    "prune_passages_to_budget",
]
