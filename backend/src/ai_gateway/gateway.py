"""Vendor-neutral OpenAI-compatible LLM Gateway satisfying LLMGeneratorPort (Layer 4).

Enforces:
- INV-03: stream=False strictly (no pre-verification streaming).
- SEC 04: LLM_ALLOW_TRAINING=False and LLM_ZERO_DATA_RETENTION=True.
- OPS 06: max_input_tokens <= 6000, max_output_tokens <= 900, timeout_seconds <= 20.

Supports Cloud API providers (OpenAI, Gemini OpenAI-compat, etc.) first and future
self-hosted AI Local runtimes (vLLM, Ollama, llama.cpp) via the same OpenAI-compatible
``base_url`` contract without modifying domain modules.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import weakref
from typing import Any

import httpx

from src.config import settings
from src.modules.answer.schemas import AnswerCitation
from src.modules.audit.service import AuditService
from src.modules.knowledge.schemas import PassageSummary
from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
MAX_INPUT_TOKENS_CEILING = 6000
MAX_OUTPUT_TOKENS_CEILING = 900
MAX_TIMEOUT_SECONDS_CEILING = 20

_RETRIEVED_PASSAGES_RE = re.compile(
    r"(<retrieved_passages\b[^>]*>)(.*?)(</retrieved_passages>)",
    re.DOTALL,
)
_PASSAGE_BLOCK_RE = re.compile(r"\s*<passage\b[^>]*>.*?</passage>", re.DOTALL)


class _TokenBudgetExceededError(ValueError):
    """Raised internally when input exceeds OPS 08 token ceiling without silent truncation."""


class OpenAICompatibleGateway:
    """Layer 4 bounded, non-streaming OpenAI-compatible adapter for ``LLMGeneratorPort``."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        allow_training: bool | None = None,
        zero_data_retention: bool | None = None,
        max_input_tokens: int | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        resolved_base_url = (
            base_url
            if base_url is not None
            else (
                getattr(settings, "LLM_BASE_URL", "")
                or os.getenv("LLM_BASE_URL", DEFAULT_OPENAI_BASE_URL)
            )
        )
        self._base_url = resolved_base_url.rstrip("/")
        self._api_key = (settings.LLM_API_KEY if api_key is None else api_key).strip()
        self._model = (settings.LLM_MODEL if model is None else model).strip()
        self._allow_training = (
            settings.LLM_ALLOW_TRAINING if allow_training is None else allow_training
        )
        self._zero_data_retention = (
            settings.LLM_ZERO_DATA_RETENTION
            if zero_data_retention is None
            else zero_data_retention
        )
        self._max_input_tokens = (
            settings.LLM_MAX_INPUT_TOKENS if max_input_tokens is None else max_input_tokens
        )
        self._max_output_tokens = (
            settings.LLM_MAX_OUTPUT_TOKENS if max_output_tokens is None else max_output_tokens
        )
        self._timeout_seconds = (
            settings.LLM_REQUEST_TIMEOUT_SECONDS
            if timeout_seconds is None
            else timeout_seconds
        )
        self._client = client
        self._loop_clients: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, httpx.AsyncClient
        ] = weakref.WeakKeyDictionary()

        self._validate_policy_guards()

    def _get_or_create_loop_client(self) -> httpx.AsyncClient:
        """Return an httpx.AsyncClient pooled per running event loop."""
        loop = asyncio.get_running_loop()
        client = self._loop_clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient()
            self._loop_clients[loop] = client
        return client

    async def aclose(self) -> None:
        """Close and release the pooled httpx.AsyncClient for the current event loop."""
        loop = asyncio.get_running_loop()
        client = self._loop_clients.pop(loop, None)
        if client is not None and not client.is_closed:
            await client.aclose()

    @staticmethod
    def _truncate_envelope_safely(envelope: str, max_chars: int) -> str:
        """Truncate envelope to <= max_chars without slicing mid-tag, closing open tags."""
        if max_chars <= 0:
            return ""
        if len(envelope) <= max_chars:
            return envelope

        tracked_tags = ("passage", "retrieved_passages", "critical_fields", "prompt_envelope")
        tag_pattern = re.compile(
            r"<(/?)(" + "|".join(tracked_tags) + r")\b[^>]*>"
        )

        def _cut_without_partial_tag(text: str, limit: int) -> str:
            snippet = text[:limit]
            last_lt = snippet.rfind("<")
            last_gt = snippet.rfind(">")
            if last_lt > last_gt:
                snippet = snippet[:last_lt]
            return snippet

        def _closing_suffix(snippet: str) -> str:
            stack: list[str] = []
            for match in tag_pattern.finditer(snippet):
                is_close = bool(match.group(1))
                tag = match.group(2)
                if not is_close:
                    stack.append(tag)
                elif tag in stack:
                    while stack:
                        popped = stack.pop()
                        if popped == tag:
                            break
            return "".join(f"</{tag}>" for tag in reversed(stack))

        budget = max_chars
        while budget > 0:
            truncated = _cut_without_partial_tag(envelope, budget)
            suffix = _closing_suffix(truncated)
            if len(truncated) + len(suffix) <= max_chars:
                return f"{truncated}{suffix}"
            next_budget = max_chars - len(suffix)
            budget = next_budget if next_budget < budget else budget - 1
        return ""

    def _validate_policy_guards(self) -> None:
        """Fail fast on SEC 04, INV-03, or OPS 06 ceiling violations."""
        if self._allow_training:
            raise ValueError("SEC 04 violation: LLM_ALLOW_TRAINING must be strictly False.")
        if not self._zero_data_retention:
            raise ValueError("SEC 04 violation: LLM_ZERO_DATA_RETENTION must be True.")
        if settings.ENABLE_ANSWER_STREAMING:
            raise ValueError("INV-03 violation: pre-verification answer streaming is forbidden.")
        if not (1 <= self._max_input_tokens <= MAX_INPUT_TOKENS_CEILING):
            raise ValueError(
                f"OPS 06 violation: max_input_tokens must be in 1..{MAX_INPUT_TOKENS_CEILING}."
            )
        if not (1 <= self._max_output_tokens <= MAX_OUTPUT_TOKENS_CEILING):
            raise ValueError(
                f"OPS 06 violation: max_output_tokens must be in 1..{MAX_OUTPUT_TOKENS_CEILING}."
            )
        if not (1 <= self._timeout_seconds <= MAX_TIMEOUT_SECONDS_CEILING):
            raise ValueError(
                f"OPS 06 violation: timeout_seconds must be in 1..{MAX_TIMEOUT_SECONDS_CEILING}."
            )

    @staticmethod
    def _estimate_token_split(system_prompt: str, envelope: str) -> tuple[int, int, int]:
        """Estimate (instruction_tokens, envelope_tokens, total_tokens) at ~2 chars/token."""
        total_tokens = (len(system_prompt) + len(envelope) + 1) // 2
        instruction_tokens = (len(system_prompt) + 1) // 2
        envelope_tokens = max(0, total_tokens - instruction_tokens)
        return instruction_tokens, envelope_tokens, total_tokens

    @staticmethod
    def _drop_last_passage(envelope: str) -> tuple[str, bool]:
        """Drop the lowest-ranked <passage> block inside <retrieved_passages> preserving XML."""
        section_match = _RETRIEVED_PASSAGES_RE.search(envelope)
        if section_match is None:
            return envelope, False
        inner = section_match.group(2)
        passage_matches = list(_PASSAGE_BLOCK_RE.finditer(inner))
        if len(passage_matches) <= 1:
            return envelope, False
        last = passage_matches[-1]
        updated_inner = inner[: last.start()] + inner[last.end() :]
        updated_envelope = (
            envelope[: section_match.start(2)]
            + updated_inner
            + envelope[section_match.end(2) :]
        )
        return updated_envelope, True

    def _build_payload(self, request: LLMGenerationRequest) -> tuple[dict[str, Any], float]:
        """Build a strictly bounded, non-streaming OpenAI-compatible chat payload (OPS 08)."""
        effective_max_input = min(
            max(1, request.max_input_tokens),
            self._max_input_tokens,
            MAX_INPUT_TOKENS_CEILING,
        )
        effective_max_output = min(
            max(1, request.max_output_tokens),
            self._max_output_tokens,
            MAX_OUTPUT_TOKENS_CEILING,
        )
        effective_timeout = float(
            min(
                max(1, request.timeout_seconds),
                self._timeout_seconds,
                MAX_TIMEOUT_SECONDS_CEILING,
            )
        )

        system_prompt = request.system_prompt
        # Providers such as OpenAI/Groq reject response_format={"type":"json_object"}
        # with HTTP 400 unless "json" appears in messages.
        if (
            "json" not in system_prompt.lower()
            and "json" not in request.user_prompt_envelope.lower()
        ):
            system_prompt = (
                f"{system_prompt.rstrip()}\n\n"
                "Trả về duy nhất một đối tượng JSON hợp lệ (valid JSON object)."
            )

        audit_service = AuditService()
        bounded_envelope = request.user_prompt_envelope

        def _within_budget(envelope_text: str) -> bool:
            inst_toks, env_toks, total_toks = self._estimate_token_split(
                system_prompt, envelope_text
            )
            if total_toks > effective_max_input:
                return False
            check = audit_service.validate_token_budget(
                input_tokens=env_toks,
                instruction_tokens=inst_toks,
                output_tokens=effective_max_output,
                raise_on_exceed=False,
            )
            return check.allowed

        while not _within_budget(bounded_envelope):
            candidate, dropped = self._drop_last_passage(bounded_envelope)
            if not dropped:
                raise _TokenBudgetExceededError(
                    "OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds max_input_tokens ceiling "
                    "without silent truncation."
                )
            bounded_envelope = candidate

        payload: dict[str, Any] = {
            "model": self._model,
            "stream": False,  # INV-03: non-streaming only
            "temperature": 0.0,
            "max_tokens": effective_max_output,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": bounded_envelope},
            ],
        }
        return payload, effective_timeout

    @staticmethod
    def _safe_nonneg_int(value: Any) -> int:
        if value is None or isinstance(value, bool):
            return 0
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _build_grounded_citations(
        parsed: dict[str, Any],
        request: LLMGenerationRequest | None,
        verbatim_quotes: tuple[str, ...],
    ) -> tuple[AnswerCitation, ...]:
        """Build deterministic AnswerCitation objects strictly from request.passages."""
        if request is None or not request.passages:
            return ()

        passages_by_id = {p.passage_id: p for p in request.passages}
        seen_ids: set[str] = set()
        citations: list[AnswerCitation] = []

        def _make_citation(passage: PassageSummary, quote_text: str) -> AnswerCitation:
            return AnswerCitation(
                document_id=passage.document_id,
                document_version_id=passage.document_version_id,
                passage_id=passage.passage_id,
                title=passage.title,
                page_number=passage.page_number,
                clause_ref=passage.clause_ref,
                quoted_text=quote_text,
                evidence_url=f"/api/v1/knowledge/passages/{passage.passage_id}",
                effective_date=passage.effective_from.date(),
                owner=None,
            )

        raw_citations = parsed.get("citations")
        raw_cited_ids = parsed.get("cited_passage_ids")

        if raw_citations is not None or raw_cited_ids is not None:
            entries: list[Any] = [*(raw_citations or []), *(raw_cited_ids or [])]
            for entry in entries:
                if isinstance(entry, dict):
                    pid = str(entry.get("passage_id") or "").strip()
                    raw_quote = str(entry.get("quoted_text") or "").strip()
                elif isinstance(entry, str):
                    pid = entry.strip()
                    raw_quote = ""
                else:
                    continue

                if not pid or pid in seen_ids:
                    continue
                passage = passages_by_id.get(pid)
                if passage is None:
                    continue

                if raw_quote:
                    quote_text = raw_quote
                else:
                    matched_quote = next(
                        (q for q in verbatim_quotes if q in passage.content),
                        "",
                    )
                    quote_text = matched_quote or passage.content

                citations.append(_make_citation(passage, quote_text))
                seen_ids.add(pid)
            return tuple(citations)

        for quote in verbatim_quotes:
            for passage in request.passages:
                if passage.passage_id in seen_ids:
                    continue
                if quote in passage.content:
                    citations.append(_make_citation(passage, quote))
                    seen_ids.add(passage.passage_id)
                    break

        return tuple(citations)

    def _parse_response(
        self,
        data: dict[str, Any],
        request: LLMGenerationRequest | None = None,
    ) -> LLMGenerationResult:
        """Parse OpenAI-compatible JSON completion into ``LLMGenerationResult`` (fail-closed)."""
        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        input_tokens = self._safe_nonneg_int(usage.get("prompt_tokens"))
        output_tokens = self._safe_nonneg_int(usage.get("completion_tokens"))
        model_name = str(data.get("model") or self._model)

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: empty choices from provider.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        first = choices[0] if isinstance(choices[0], dict) else {}
        raw_message = first.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        raw_content = message.get("content")
        if not isinstance(raw_content, str) or not raw_content.strip():
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: empty message content from provider.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        try:
            parsed = json.loads(raw_content)
        except json.JSONDecodeError:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: provider returned non-JSON response.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        if not isinstance(parsed, dict):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: provider JSON root must be an object.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        raw_quotes = parsed.get("verbatim_quotes")
        if raw_quotes is not None and not isinstance(raw_quotes, list):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: verbatim_quotes must be a list.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        raw_missing = parsed.get("missing_facts")
        if raw_missing is not None and not isinstance(raw_missing, list):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: missing_facts must be a list.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        raw_citations = parsed.get("citations")
        if raw_citations is not None and not isinstance(raw_citations, list):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: citations must be a list.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        raw_cited_ids = parsed.get("cited_passage_ids")
        if raw_cited_ids is not None and not isinstance(raw_cited_ids, list):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: cited_passage_ids must be a list.",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=1,
                model_name=model_name,
            )

        guidance_text = str(parsed.get("guidance_text") or "").strip()
        verbatim_quotes = tuple(
            str(q).strip() for q in (raw_quotes or []) if str(q).strip()
        )
        missing_facts = tuple(
            str(f).strip() for f in (raw_missing or []) if str(f).strip()
        )
        raw_hold = parsed.get("hold_reason")
        hold_reason = str(raw_hold).strip() if raw_hold else None
        raw_uncertainty = parsed.get("uncertainty_note")
        uncertainty_note = str(raw_uncertainty).strip() if raw_uncertainty else None

        if not guidance_text and not hold_reason:
            hold_reason = "LLM_EMPTY_GUIDANCE: provider returned no grounded guidance."

        citations = (
            ()
            if hold_reason
            else self._build_grounded_citations(parsed, request, verbatim_quotes)
        )

        return LLMGenerationResult(
            guidance_text=guidance_text,
            verbatim_quotes=verbatim_quotes,
            citations=citations,
            missing_facts=missing_facts,
            hold_reason=hold_reason,
            uncertainty_note=uncertainty_note,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            llm_calls_used=1,
            model_name=model_name,
        )

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        """Execute a single bounded, non-streaming constrained RAG call (fail-closed)."""
        self._validate_policy_guards()

        if not self._api_key:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    "LLM_UNCONFIGURED: LLM_API_KEY is not configured; "
                    "fail-closed without fabrication."
                ),
                llm_calls_used=0,
                model_name=self._model,
            )

        try:
            payload, timeout_seconds = self._build_payload(request)
        except _TokenBudgetExceededError:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    "OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds max_input_tokens ceiling "
                    "without silent truncation."
                ),
                llm_calls_used=0,
                model_name=self._model,
            )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-Zero-Data-Retention": "true",
        }
        endpoint = f"{self._base_url}/chat/completions"

        try:
            client = (
                self._client
                if self._client is not None
                else self._get_or_create_loop_client()
            )
            response = await client.post(
                endpoint,
                json=payload,
                headers=headers,
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    f"LLM_TIMEOUT: provider exceeded {int(timeout_seconds)}s timeout (OPS 06)."
                ),
                llm_calls_used=1,
                model_name=self._model,
            )
        except (httpx.HTTPError, ValueError) as exc:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=f"LLM_GATEWAY_ERROR: {type(exc).__name__}.",
                llm_calls_used=1,
                model_name=self._model,
            )

        if not isinstance(data, dict):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: provider response body is not a JSON object.",
                llm_calls_used=1,
                model_name=self._model,
            )

        return self._parse_response(data, request)
