"""Phase 4 tests: LLM Gateway diagnostics, 429 retry, reasoning_effort, scope-options, reindex."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any, cast

import httpx
import pytest
from sqlalchemy import Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.ai_gateway.gateway import MAX_OUTPUT_TOKENS_CEILING, OpenAICompatibleGateway
from src.config import settings
from src.db import Base, get_db
from src.main import app
from src.modules.audit.models import AuditLog
from src.modules.knowledge.models import Document, DocumentVersion, Passage, PassageEmbedding
from src.modules.policy.admin.router import service as admin_service
from src.modules.policy.models import AuthorityEntry, Policy, PolicyVersion
from src.shared.auth import AuthenticatedUser, create_access_token
from src.shared.contracts import LLMGenerationRequest
from src.shared.enums import PolicyLifecycleStatus, UserRole


class _AsyncSessionAdapter:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    def add(self, instance: Any) -> None:
        self.session.add(instance)

    def add_all(self, instances: list[Any]) -> None:
        self.session.add_all(instances)

    async def commit(self) -> None:
        self.session.commit()

    async def rollback(self) -> None:
        self.session.rollback()


def _make_req() -> LLMGenerationRequest:
    return LLMGenerationRequest(
        task_id="TASK-DIAG-01",
        question="Chiết khấu tối đa?",
        governing_date=date(2026, 6, 1),
        passages=(),
        system_prompt="Trả về JSON hợp lệ.",
        user_prompt_envelope="<question>Chiết khấu tối đa?</question>",
        max_input_tokens=4000,
        max_output_tokens=900,
        timeout_seconds=10,
    )


def _auth_header(role: UserRole = UserRole.ADMINISTRATOR) -> dict[str, str]:
    user = AuthenticatedUser(
        user_id="test-phase4-admin",
        email="phase4@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=frozenset({"reader", role.value}),
    )
    return {"Authorization": f"Bearer {create_access_token(user)}"}


@pytest.mark.asyncio
async def test_gateway_attaches_reasoning_effort_and_preserves_900_ceiling() -> None:
    """reasoning_effort is forwarded when set, while OPS 06 max_output_tokens<=900 still holds."""
    captured_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen3.8-27b",
                "usage": {"prompt_tokens": 20, "completion_tokens": 15},
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "guidance_text": "Chiết khấu chuẩn tối đa 5%.",
                                    "verbatim_quotes": [],
                                }
                            )
                        },
                    }
                ],
            },
        )

    assert MAX_OUTPUT_TOKENS_CEILING == 900
    with pytest.raises(ValueError, match="OPS 06"):
        OpenAICompatibleGateway(api_key="k", max_output_tokens=901)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gw = OpenAICompatibleGateway(
            api_key="test-key",
            model="qwen/qwen3.8-27b",
            reasoning_effort="low",
            client=client,
        )
        res = await gw.generate(_make_req())

    assert res.hold_reason is None
    assert res.guidance_text == "Chiết khấu chuẩn tối đa 5%."
    assert captured_payloads[0]["reasoning_effort"] == "low"
    assert captured_payloads[0]["max_tokens"] <= 900
    assert captured_payloads[0]["stream"] is False


@pytest.mark.asyncio
async def test_gateway_retries_429_transiently_and_emits_distinct_diagnostics(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Retry HTTP 429 transiently within max_transient_retries; distinct hold diagnostics."""
    attempts = 0

    def handler_429_then_ok(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}})
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen3.8-27b",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps({"guidance_text": "Thành công sau retry."})
                        },
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_429_then_ok)) as client:
        gw = OpenAICompatibleGateway(
            api_key="test-key",
            model="qwen/qwen3.8-27b",
            max_transient_retries=1,
            client=client,
        )
        ok_res = await gw.generate(_make_req())
    assert attempts == 2
    assert ok_res.llm_calls_used == 2
    assert ok_res.guidance_text == "Thành công sau retry."

    # Length truncation + empty content -> output_budget_exceeded & log without secrets
    def handler_length(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen3.8-27b",
                "usage": {"prompt_tokens": 100, "completion_tokens": 900},
                "choices": [{"finish_reason": "length", "message": {"content": ""}}],
            },
        )

    caplog.set_level(logging.WARNING)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_length)) as client:
        gw_len = OpenAICompatibleGateway(api_key="secret-should-not-log", client=client)
        len_res = await gw_len.generate(_make_req())
    assert len_res.hold_reason and "LLM_INVALID_OUTPUT" in len_res.hold_reason
    assert "output_budget_exceeded" in len_res.hold_reason
    assert "secret-should-not-log" not in caplog.text

    # 400 vs 429 vs 401 produce distinct diagnostic hold_reason categories
    for status_code, expected_tag in [
        (400, "invalid_request"),
        (401, "auth_error"),
        (429, "rate_limited"),
    ]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req, sc=status_code: httpx.Response(sc, json={"error": {"code": f"e{sc}"}})
            )
        ) as client:
            gw_err = OpenAICompatibleGateway(api_key="k", client=client)
            err_res = await gw_err.generate(_make_req())
        assert err_res.hold_reason and expected_tag in err_res.hold_reason


@pytest.mark.asyncio
async def test_scope_options_and_admin_vector_reindex(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /selection/scope-options corpus tokens & /admin/reindex-embeddings provider gate."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, Document.__table__),
            cast(Table, DocumentVersion.__table__),
            cast(Table, Passage.__table__),
            cast(Table, PassageEmbedding.__table__),
            cast(Table, AuthorityEntry.__table__),
            cast(Table, Policy.__table__),
            cast(Table, PolicyVersion.__table__),
            cast(Table, AuditLog.__table__),
        ],
    )
    db = _AsyncSessionAdapter(Session(engine))
    db.add(
        Document(
            id="DOC-P4",
            title="Test Doc",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="P2",
            source_ref="REF-P4",
        )
    )
    db.add(
        DocumentVersion(
            id="DOC-P4:V1",
            document_id="DOC-P4",
            recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
            effective_from=datetime(2026, 1, 1, tzinfo=UTC),
            status=PolicyLifecycleStatus.EFFECTIVE.value,
        )
    )
    db.add(
        Passage(
            id="PAS-P4-1",
            document_id="DOC-P4",
            document_version_id="DOC-P4:V1",
            title="Test",
            content="Chính sách biến tần trung thế.",
            source_ref="REF-P4",
            page_number=1,
            clause_ref="Đ1",
            language="vi",
            scope="company:SN;branch:HCM;role:sales;customer_group:b2b_key_account;product:mv_inverter;transaction_scope:standard_discount",
            audience="reader",
            status=PolicyLifecycleStatus.EFFECTIVE.value,
            is_tombstoned=False,
        )
    )
    await db.commit()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            reader_hdr = _auth_header(UserRole.READER)
            admin_hdr = _auth_header(UserRole.ADMINISTRATOR)

            # 1. Scope options returns corpus_db dimensions + Vietnamese labels
            scope_res = await client.get("/api/v1/selection/scope-options", headers=reader_hdr)
            assert scope_res.status_code == 200
            scope_body = scope_res.json()
            assert scope_body["source"] == "corpus_db"
            prod_dim = next(d for d in scope_body["dimensions"] if d["key"] == "product")
            assert any(
                opt["value"] == "mv_inverter" and opt["label_vi"] == "Biến tần trung thế"
                for opt in prod_dim["options"]
            )

            # 2. Ops summary shows active_passages_count=1, indexed_passages_count=0
            monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "")
            monkeypatch.setattr(settings, "LLM_API_KEY", "")
            monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)

            sum_res = await client.get("/api/v1/admin/ops-summary", headers=admin_hdr)
            assert sum_res.status_code == 200
            assert sum_res.json()["active_passages_count"] == 1
            assert sum_res.json()["indexed_passages_count"] == 0
            assert sum_res.json()["embedding_provider_configured"] is False

            # 3. Reindex fails closed 503 when embedding provider is unconfigured
            fail_reindex = await client.post("/api/v1/admin/reindex-embeddings", headers=admin_hdr)
            assert fail_reindex.status_code == 503
            assert fail_reindex.json()["error_code"] == "EMBEDDING_PROVIDER_UNCONFIGURED"

            # 4. Reindex returns 202 when provider configured and logs audit event
            monkeypatch.setattr(settings, "EMBEDDING_API_KEY", "test-embed-key")
            dispatched_batches: list[list[str]] = []

            class _FakeCelery:
                def send_task(self, _name: str, args: list[str]) -> None:
                    dispatched_batches.append(args)

            monkeypatch.setattr(
                "src.modules.policy.admin.service.Celery", lambda *a, **k: _FakeCelery()
            )
            ok_reindex = await client.post("/api/v1/admin/reindex-embeddings", headers=admin_hdr)
            assert ok_reindex.status_code == 202
            assert ok_reindex.json()["dispatched_versions"] == 1
            assert ok_reindex.json()["unindexed_passages_before"] == 1
            assert dispatched_batches == [["DOC-P4:V1"]]

            # Reader is forbidden from reindex
            assert (
                await client.post("/api/v1/admin/reindex-embeddings", headers=reader_hdr)
            ).status_code == 403
            _ = admin_service
    finally:
        app.dependency_overrides.pop(get_db, None)
