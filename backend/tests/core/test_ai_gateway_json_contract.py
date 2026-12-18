"""Regression tests for prompt/gateway JSON output contract with strict providers."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import httpx
import pytest

from src.ai_gateway.gateway import OpenAICompatibleGateway
from src.modules.answer.service import AnswerOrchestratorService
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.schemas import PolicyLifecycleStatus
from src.shared.contracts import LLMGenerationRequest


def _sample_passage() -> PassageSummary:
    return PassageSummary(
        passage_id="OPS05-TEST-PASSAGE-01",
        document_id="OPS05-TEST-DOC-01",
        document_version_id="OPS05-TEST-VER-01",
        title="Chính sách chiết khấu thử nghiệm OPS05",
        content="Mức chiết khấu tối đa cho đại lý cấp 1 là 12% trên doanh số quý.",
        source_ref="OPS05-TEST-01#dieu-2",
        page_number=2,
        clause_ref="Điều 2.1",
        language="vi",
        scope="b2b_sales",
        audience=["sales_rep"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=False,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _strict_json_provider_transport(
    seen_payloads: list[dict],
) -> httpx.MockTransport:
    """Simulate Groq/OpenAI strict enforcement of 'json' in messages for json_object."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)

        response_format = body.get("response_format") or {}
        messages = body.get("messages") or []
        combined_text = " ".join(str(m.get("content") or "") for m in messages)

        if response_format.get("type") == "json_object" and "json" not in combined_text.lower():
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": (
                            "messages must contain the word 'json' in some form, "
                            "to use response_format json_object"
                        ),
                        "type": "invalid_request_error",
                    }
                },
            )

        return httpx.Response(
            200,
            json={
                "model": body.get("model", "openai/gpt-oss-120b"),
                "usage": {"prompt_tokens": 320, "completion_tokens": 95},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "guidance_text": (
                                        "Đại lý cấp 1 được áp dụng mức chiết khấu tối đa 12% "
                                        "trên doanh số quý theo Điều 2.1."
                                    ),
                                    "verbatim_quotes": [
                                        "Mức chiết khấu tối đa cho đại lý cấp 1 "
                                        "là 12% trên doanh số quý."
                                    ],
                                    "cited_passage_ids": ["OPS05-TEST-PASSAGE-01"],
                                    "missing_facts": [],
                                    "hold_reason": None,
                                    "uncertainty_note": None,
                                },
                                ensure_ascii=False,
                            ),
                        }
                    }
                ],
            },
        )

    return httpx.MockTransport(handler)


def test_authoritative_vi_prompt_includes_json_schema_instructions() -> None:
    prompt = AnswerOrchestratorService().load_system_prompt()
    assert "json" in prompt.lower()
    for field in (
        "guidance_text",
        "verbatim_quotes",
        "cited_passage_ids",
        "missing_facts",
        "hold_reason",
        "uncertainty_note",
    ):
        assert field in prompt


@pytest.mark.asyncio
async def test_gateway_with_authoritative_prompt_passes_strict_json_provider() -> None:
    seen_payloads: list[dict] = []
    passage = _sample_passage()
    prompt = AnswerOrchestratorService().load_system_prompt()
    envelope = AnswerOrchestratorService().build_untrusted_prompt_envelope(
        question="Mức chiết khấu tối đa cho đại lý cấp 1 là bao nhiêu?",
        passages=[passage],
        critical_fields=[],
    )

    transport = _strict_json_provider_transport(seen_payloads)
    async with httpx.AsyncClient(transport=transport) as client:
        gateway = OpenAICompatibleGateway(
            base_url="https://api.groq.com/openai/v1",
            api_key="test-key",
            model="openai/gpt-oss-120b",
            client=client,
        )
        result = await gateway.generate(
            LLMGenerationRequest(
                task_id="TASK-OPS05-BASELINE",
                question="Mức chiết khấu tối đa cho đại lý cấp 1 là bao nhiêu?",
                system_prompt=prompt,
                user_prompt_envelope=envelope,
                governing_date=date(2026, 12, 5),
                passages=(passage,),
            )
        )

    assert len(seen_payloads) == 1
    assert seen_payloads[0]["response_format"] == {"type": "json_object"}
    assert result.hold_reason is None
    assert "12%" in result.guidance_text
    assert len(result.citations) == 1
    assert result.citations[0].passage_id == "OPS05-TEST-PASSAGE-01"


@pytest.mark.asyncio
async def test_gateway_injects_json_instruction_when_custom_prompt_omits_json() -> None:
    seen_payloads: list[dict] = []
    passage = _sample_passage()

    transport = _strict_json_provider_transport(seen_payloads)
    async with httpx.AsyncClient(transport=transport) as client:
        gateway = OpenAICompatibleGateway(
            base_url="https://api.groq.com/openai/v1",
            api_key="test-key",
            model="openai/gpt-oss-120b",
            client=client,
        )
        result = await gateway.generate(
            LLMGenerationRequest(
                task_id="TASK-OPS05-CUSTOM",
                question="Chiết khấu tối đa?",
                system_prompt="Trả lời ngắn gọn bằng tiếng Việt dựa trên ngữ cảnh.",
                user_prompt_envelope="<user_question>Chiết khấu tối đa?</user_question>",
                governing_date=date(2026, 12, 5),
                passages=(passage,),
            )
        )

    assert len(seen_payloads) == 1
    sent_system = seen_payloads[0]["messages"][0]["content"]
    assert "json" in sent_system.lower()
    assert result.hold_reason is None
    assert result.citations[0].passage_id == "OPS05-TEST-PASSAGE-01"


@pytest.mark.asyncio
async def test_gateway_citation_fallback_extracts_excerpt_without_min_words_crash() -> None:
    """CKPA-184: Missing quoted_text in LLM citations falls back cleanly without ValueError."""
    passage = _sample_passage()

    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": "answered",
                                    "guidance_text": "Chiết khấu tối đa cho đại lý cấp 1 là 12%.",
                                    "verbatim_quotes": [],
                                    "citations": [{"passage_id": passage.passage_id}],
                                    "uncertainty_note": None,
                                    "hold_reason": None,
                                },
                                ensure_ascii=False,
                            )
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 35},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gw = OpenAICompatibleGateway(
            base_url="https://api.openai.com/v1",
            api_key="test-key",
            model="gpt-4o-mini",
            client=client,
        )
        result = await gw.generate(
            LLMGenerationRequest(
                task_id="CKPA-184-CIT-FALLBACK",
                question="Chiết khấu tối đa cho đại lý cấp 1?",
                system_prompt="Trả lời JSON.",
                user_prompt_envelope="<question>Chiết khấu?</question>",
                governing_date=date(2026, 12, 19),
                passages=(passage,),
            )
        )

    assert result.hold_reason is None
    assert len(result.citations) == 1
    assert result.citations[0].passage_id == passage.passage_id
    assert result.citations[0].quoted_text == passage.content


def test_gateway_empty_env_base_url_falls_back_to_default_openai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CKPA-184: Blank LLM_BASE_URL='' must resolve to https://api.openai.com/v1."""
    from src.ai_gateway.gateway import DEFAULT_OPENAI_BASE_URL
    from src.config import settings

    monkeypatch.setattr(settings, "LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_BASE_URL", "")
    gw = OpenAICompatibleGateway(api_key="test-key", model="gpt-4o-mini")
    assert gw._base_url == DEFAULT_OPENAI_BASE_URL

