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
import logging
import os
import re
import time
import weakref
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from src.ai_gateway.prompts import compute_prompt_version
from src.ai_gateway.resilience import CircuitBreaker, is_transient_http_error
from src.ai_gateway.token_budget import count_tokens_vi
from src.config import settings
from src.shared.citation_text import extract_citation_excerpt
from src.shared.contracts import LLMGenerationRequest, LLMGenerationResult
from src.shared.dto import AnswerCitation, PassageSummary
from src.shared.token_budget_guard import evaluate_token_budget

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
MAX_INPUT_TOKENS_CEILING = 6000
MAX_OUTPUT_TOKENS_CEILING = 900
MAX_TIMEOUT_SECONDS_CEILING = 20

logger = logging.getLogger(__name__)

def _to_vn_date(dt: datetime | date) -> date:
    if isinstance(dt, datetime):
        tz = ZoneInfo(settings.APP_TIMEZONE)
        localized = dt.astimezone(tz) if dt.tzinfo is not None else dt.replace(tzinfo=tz)
        return localized.date()
    return dt


_RETRIEVED_PASSAGES_RE = re.compile(
    r"(<retrieved_passages\b[^>]*>)(.*?)(</retrieved_passages>)",
    re.DOTALL,
)
_PASSAGE_BLOCK_RE = re.compile(r"\s*<passage\b[^>]*>.*?</passage>", re.DOTALL)
_PASSAGE_ID_ATTR_RE = re.compile(r'<passage\b[^>]*\bid="([^"]+)"')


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
        reasoning_effort: str | None = None,
        client: httpx.AsyncClient | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        max_transient_retries: int = 0,
    ) -> None:
        resolved_base_url = (
            base_url
            if base_url is not None
            else (
                getattr(settings, "LLM_BASE_URL", "")
                or os.getenv("LLM_BASE_URL", "")
                or DEFAULT_OPENAI_BASE_URL
            )
        )
        self._base_url = resolved_base_url.rstrip("/")
        self._api_key = (settings.LLM_API_KEY if api_key is None else api_key).strip()
        self._model = (settings.LLM_MODEL if model is None else model).strip()
        resolved_effort = (
            getattr(settings, "LLM_REASONING_EFFORT", "")
            if reasoning_effort is None
            else reasoning_effort
        )
        self._reasoning_effort = str(resolved_effort or "").strip().lower()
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
        self._circuit_breaker = circuit_breaker or CircuitBreaker(
            failure_threshold=settings.LLM_CIRCUIT_BREAKER_FAILURE_THRESHOLD,
            recovery_seconds=settings.LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS,
            name="llm_gateway",
        )
        self._max_transient_retries = max(
            0, min(max_transient_retries, settings.LLM_MAX_CALLS_PER_PACKAGE - 1)
        )
        self._loop_clients: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, httpx.AsyncClient
        ] = weakref.WeakKeyDictionary()

        self._validate_policy_guards()

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        return self._circuit_breaker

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
        """Estimate (instruction, envelope, total) token counts calibrated for Vietnamese."""
        instruction_tokens = count_tokens_vi(system_prompt)
        envelope_tokens = count_tokens_vi(envelope)
        return instruction_tokens, envelope_tokens, instruction_tokens + envelope_tokens

    @staticmethod
    def _drop_last_passage(envelope: str) -> tuple[str, str | None]:
        """Drop the lowest-ranked <passage> block preserving XML and returning its passage_id."""
        section_match = _RETRIEVED_PASSAGES_RE.search(envelope)
        if section_match is None:
            return envelope, None
        inner = section_match.group(2)
        passage_matches = list(_PASSAGE_BLOCK_RE.finditer(inner))
        if len(passage_matches) <= 1:
            return envelope, None
        last = passage_matches[-1]
        id_match = _PASSAGE_ID_ATTR_RE.search(last.group(0))
        dropped_id = id_match.group(1) if id_match else "unknown"
        updated_inner = inner[: last.start()] + inner[last.end() :]
        updated_envelope = (
            envelope[: section_match.start(2)]
            + updated_inner
            + envelope[section_match.end(2) :]
        )
        return updated_envelope, dropped_id

    def _build_payload(self, request: LLMGenerationRequest) -> tuple[dict[str, Any], float]:
        """Build a strictly bounded OpenAI-compatible payload (2-tuple backward compat)."""
        payload, effective_timeout, _, _ = self._build_payload_with_budget(request)
        return payload, effective_timeout

    def _build_payload_with_budget(
        self, request: LLMGenerationRequest
    ) -> tuple[dict[str, Any], float, tuple[str, ...], int]:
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
        if (
            "json" not in system_prompt.lower()
            and "json" not in request.user_prompt_envelope.lower()
        ):
            system_prompt = (
                f"{system_prompt.rstrip()}\n\n"
                "Trả về duy nhất một đối tượng JSON hợp lệ (valid JSON object)."
            )

        bounded_envelope = request.user_prompt_envelope
        dropped_ids: list[str] = []

        def _measure_budget(envelope_text: str) -> tuple[bool, int]:
            inst_toks, env_toks, total_toks = self._estimate_token_split(
                system_prompt, envelope_text
            )
            if total_toks > effective_max_input:
                return False, total_toks
            check = evaluate_token_budget(
                input_tokens=env_toks,
                instruction_tokens=inst_toks,
                output_tokens=effective_max_output,
                max_input_tokens=settings.LLM_MAX_INPUT_TOKENS,
                max_output_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
                raise_on_exceed=False,
            )
            return check.allowed, total_toks

        allowed, estimated_tokens = _measure_budget(bounded_envelope)
        while not allowed:
            candidate, dropped_id = self._drop_last_passage(bounded_envelope)
            if dropped_id is None:
                raise _TokenBudgetExceededError(
                    "OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds max_input_tokens ceiling "
                    "without silent truncation."
                )
            dropped_ids.append(dropped_id)
            bounded_envelope = candidate
            allowed, estimated_tokens = _measure_budget(bounded_envelope)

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
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        return payload, effective_timeout, tuple(dropped_ids), estimated_tokens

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
                effective_date=_to_vn_date(passage.effective_from),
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
                    if matched_quote:
                        quote_text = matched_quote
                    else:
                        excerpt = extract_citation_excerpt(
                            passage.content, min_words=1, max_words=60
                        )
                        quote_text = excerpt.raw_excerpt or passage.content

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
        *,
        llm_calls_used: int = 1,
        dropped_passage_ids: tuple[str, ...] = (),
        prompt_version: str = "",
        estimated_input_tokens: int = 0,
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
        finish_reason = str(first.get("finish_reason") or "").strip().lower()
        raw_message = first.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        raw_content = message.get("content")
        if not isinstance(raw_content, str) or not raw_content.strip():
            logger.warning(
                "llm_gateway_empty_content model=%s finish_reason=%s "
                "prompt_tokens=%d completion_tokens=%d",
                model_name,
                finish_reason or "unknown",
                input_tokens,
                output_tokens,
            )
            if finish_reason == "length":
                hold_detail = (
                    f"LLM_INVALID_OUTPUT: output_budget_exceeded finish_reason=length "
                    f"(model={model_name}, completion_tokens={output_tokens})."
                )
            else:
                hold_detail = (
                    f"LLM_INVALID_OUTPUT: empty message content from provider "
                    f"(finish_reason={finish_reason or 'unknown'}, model={model_name})."
                )
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=hold_detail,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_calls_used=llm_calls_used,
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
            llm_calls_used=llm_calls_used,
            model_name=model_name,
            dropped_passage_ids=dropped_passage_ids,
            prompt_version=prompt_version,
            estimated_input_tokens=estimated_input_tokens,
        )

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        """Execute a bounded, non-streaming constrained RAG call (fail-closed + resilient)."""
        self._validate_policy_guards()
        prompt_version = compute_prompt_version(request.system_prompt)

        if not self._api_key:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    "LLM_UNCONFIGURED: LLM_API_KEY is not configured; "
                    "fail-closed without fabrication."
                ),
                llm_calls_used=0,
                model_name=self._model,
                prompt_version=prompt_version,
            )

        if not self._circuit_breaker.allow_request():
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    "LLM_CIRCUIT_OPEN: upstream provider temporarily paused after repeated "
                    "transient errors (OPS 02/06)."
                ),
                llm_calls_used=0,
                model_name=self._model,
                prompt_version=prompt_version,
            )

        try:
            payload, timeout_seconds, dropped_ids, est_tokens = self._build_payload_with_budget(
                request
            )
        except _TokenBudgetExceededError:
            return LLMGenerationResult(
                guidance_text="",
                hold_reason=(
                    "OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds max_input_tokens ceiling "
                    "without silent truncation."
                ),
                llm_calls_used=0,
                model_name=self._model,
                prompt_version=prompt_version,
            )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-Zero-Data-Retention": "true",
        }
        endpoint = f"{self._base_url}/chat/completions"

        max_attempts = 1 + self._max_transient_retries
        calls_used = 0
        data: Any = None
        for attempt in range(1, max_attempts + 1):
            calls_used += 1
            attempt_started = time.perf_counter()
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
                self._circuit_breaker.record_success()
                break
            except httpx.TimeoutException as exc:
                latency_ms = (time.perf_counter() - attempt_started) * 1000.0
                logger.warning(
                    "llm_gateway_timeout model=%s attempt=%d latency_ms=%.1f",
                    self._model,
                    attempt,
                    latency_ms,
                )
                self._circuit_breaker.record_failure()
                if (
                    attempt < max_attempts
                    and is_transient_http_error(exc)
                    and self._circuit_breaker.allow_request()
                ):
                    await asyncio.sleep(0.05)
                    continue
                return LLMGenerationResult(
                    guidance_text="",
                    hold_reason=(
                        f"LLM_TIMEOUT: provider exceeded {int(timeout_seconds)}s timeout (OPS 06)."
                    ),
                    llm_calls_used=calls_used,
                    model_name=self._model,
                    dropped_passage_ids=dropped_ids,
                    prompt_version=prompt_version,
                    estimated_input_tokens=est_tokens,
                )
            except (httpx.HTTPError, ValueError) as exc:
                latency_ms = (time.perf_counter() - attempt_started) * 1000.0
                status_code: int | None = None
                err_code = ""
                if isinstance(exc, httpx.HTTPStatusError):
                    status_code = exc.response.status_code
                    try:
                        err_body = exc.response.json()
                        if isinstance(err_body, dict):
                            err_obj = err_body.get("error")
                            if isinstance(err_obj, dict):
                                err_code = str(
                                    err_obj.get("code") or err_obj.get("type") or ""
                                ).strip()[:64]
                            elif err_body.get("code") or err_body.get("type"):
                                err_code = str(
                                    err_body.get("code") or err_body.get("type") or ""
                                ).strip()[:64]
                    except Exception:
                        err_code = ""

                transient = is_transient_http_error(exc)
                logger.warning(
                    "llm_gateway_http_error model=%s status=%s code=%s "
                    "transient=%s attempt=%d latency_ms=%.1f",
                    self._model,
                    status_code if status_code is not None else type(exc).__name__,
                    err_code or "none",
                    transient,
                    attempt,
                    latency_ms,
                )
                if transient:
                    self._circuit_breaker.record_failure()
                    if attempt < max_attempts and self._circuit_breaker.allow_request():
                        await asyncio.sleep(0.05)
                        continue

                if status_code == 429:
                    diagnostic = (
                        f"LLM_GATEWAY_ERROR: rate_limited HTTP 429 "
                        f"({err_code or 'rate_limit_exceeded'}, model={self._model})."
                    )
                elif status_code in {401, 403}:
                    diagnostic = (
                        f"LLM_GATEWAY_ERROR: auth_error HTTP {status_code} "
                        f"({err_code or 'unauthorized'})."
                    )
                elif status_code is not None and 400 <= status_code < 500:
                    diagnostic = (
                        f"LLM_GATEWAY_ERROR: invalid_request HTTP {status_code} "
                        f"({err_code or type(exc).__name__})."
                    )
                elif status_code is not None and status_code >= 500:
                    diagnostic = (
                        f"LLM_GATEWAY_ERROR: upstream_unavailable HTTP {status_code} "
                        f"({err_code or type(exc).__name__})."
                    )
                else:
                    diagnostic = f"LLM_GATEWAY_ERROR: {type(exc).__name__}."

                return LLMGenerationResult(
                    guidance_text="",
                    hold_reason=diagnostic,
                    llm_calls_used=calls_used,
                    model_name=self._model,
                    dropped_passage_ids=dropped_ids,
                    prompt_version=prompt_version,
                    estimated_input_tokens=est_tokens,
                )

        if not isinstance(data, dict):
            return LLMGenerationResult(
                guidance_text="",
                hold_reason="LLM_INVALID_OUTPUT: provider response body is not a JSON object.",
                llm_calls_used=calls_used,
                model_name=self._model,
                dropped_passage_ids=dropped_ids,
                prompt_version=prompt_version,
                estimated_input_tokens=est_tokens,
            )

        return self._parse_response(
            data,
            request,
            llm_calls_used=calls_used,
            dropped_passage_ids=dropped_ids,
            prompt_version=prompt_version,
            estimated_input_tokens=est_tokens,
        )
