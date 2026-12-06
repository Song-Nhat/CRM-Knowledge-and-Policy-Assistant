"""Focused regression tests for Issue #73 pilot stabilization hardening (Items 1-7)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import src.main as main_module
from src.ai_gateway.gateway import OpenAICompatibleGateway
from src.config import Settings
from src.db import get_db
from src.modules.audit.models import AuditLog
from src.modules.collaboration.feedback.schemas import FeedbackCreateRequest
from src.modules.collaboration.feedback.service import FeedbackService
from src.modules.identity.service import SSO_ASSERTION_PREFIX, IdentityService
from src.modules.knowledge.retrieval.cache import get_shared_retrieval_cache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.policy.admin import router as admin_router
from src.modules.policy.admin.service import AdminService
from src.shared.auth import G1_NAMED_USERS_DIRECTORY, AuthenticatedUser, create_access_token
from src.shared.contracts import HybridQuerySpec, LLMGenerationRequest
from src.shared.enums import FeedbackReason, PolicyLifecycleStatus, UserRole


def _make_user(
    user_id: str = "u-sales-1",
    roles: frozenset[UserRole] = frozenset({UserRole.READER}),
    audiences: frozenset[str] = frozenset({"sales"}),
) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=roles,
        company="SongNhat",
        branch="hcm",
        allowed_audiences=audiences,
    )


# 1. OPS 08 token budget enforcement in OpenAICompatibleGateway


def test_gateway_drops_lowest_ranked_passage_preserving_xml_and_critical_fields() -> None:
    gw = OpenAICompatibleGateway(api_key="test-key", model="gpt-4o", max_input_tokens=200)
    envelope = (
        "<prompt_envelope>"
        "<user_question>Chính sách chiết khấu?</user_question>"
        "<critical_fields><field>max_discount=10%</field></critical_fields>"
        "<retrieved_passages>"
        '<passage id="P1">Chiết khấu tối đa 10% cho đơn hàng B2B.</passage>'
        f'<passage id="P2">{"Nội dung phụ rất dài. " * 30}</passage>'
        "</retrieved_passages>"
        "</prompt_envelope>"
    )
    req = LLMGenerationRequest(
        task_id="TASK-OPS08-1",
        question="Chính sách chiết khấu?",
        governing_date=date(2026, 6, 1),
        passages=(),
        system_prompt="Return valid JSON.",
        user_prompt_envelope=envelope,
        max_input_tokens=200,
    )
    payload, _ = gw._build_payload(req)
    user_msg = payload["messages"][1]["content"]

    assert 'id="P1"' in user_msg
    assert 'id="P2"' not in user_msg
    assert "<user_question>Chính sách chiết khấu?</user_question>" in user_msg
    assert "<critical_fields><field>max_discount=10%</field></critical_fields>" in user_msg
    assert user_msg.endswith("</retrieved_passages></prompt_envelope>")


@pytest.mark.asyncio
async def test_gateway_fails_closed_when_still_over_budget_after_dropping_passages() -> None:
    mock_client = MagicMock()
    mock_client.post = AsyncMock()
    gw = OpenAICompatibleGateway(
        api_key="test-key",
        model="gpt-4o",
        max_input_tokens=80,
        client=mock_client,
    )
    envelope = (
        "<prompt_envelope>"
        f"<user_question>{'Câu hỏi quá dài ' * 40}</user_question>"
        "<retrieved_passages>"
        '<passage id="P1">Đoạn ngắn.</passage>'
        "</retrieved_passages>"
        "</prompt_envelope>"
    )
    req = LLMGenerationRequest(
        task_id="TASK-OPS08-2",
        question="Câu hỏi quá dài",
        governing_date=date(2026, 6, 1),
        passages=(),
        system_prompt="Return valid JSON.",
        user_prompt_envelope=envelope,
        max_input_tokens=80,
    )
    result = await gw.generate(req)

    assert result.guidance_text == ""
    assert (
        result.hold_reason
        == "OPS_08_TOKEN_BUDGET_EXCEEDED: input exceeds max_input_tokens ceiling "
        "without silent truncation."
    )
    assert result.llm_calls_used == 0
    mock_client.post.assert_not_awaited()


# 2. Shared retrieval cache, punctuation tokenization, PassageEmbedding fallback, and admin purge


@pytest.mark.asyncio
async def test_retrieval_hybrid_tokenization_shared_cache_embedding_fallback_and_admin_purge() -> (
    None
):
    shared_cache = get_shared_retrieval_cache()
    assert shared_cache is get_shared_retrieval_cache()
    shared_cache.invalidate_all()

    now = datetime(2026, 1, 1, tzinfo=UTC)
    p1 = SimpleNamespace(
        id="P-1",
        document_id="DOC-1",
        document_version_id="DV-SHARED-1",
        title="Quy định chiết khấu",
        content="Mức chiết khấu tối đa cho khách hàng B2B là 10%.",
        source_ref="POL-01#1",
        page_number=1,
        clause_ref="Điều 1",
        language="vi",
        scope="all",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        has_essential_attachments=True,
        is_tombstoned=False,
    )
    p2 = SimpleNamespace(
        id="P-2",
        document_id="DOC-1",
        document_version_id="DV-SHARED-1",
        title="Quy định bảo hành",
        content="Thời hạn bảo hành tiêu chuẩn là 12 tháng.",
        source_ref="POL-01#2",
        page_number=2,
        clause_ref="Điều 2",
        language="vi",
        scope="all",
        audience="sales",
        status=PolicyLifecycleStatus.EFFECTIVE.value,
        has_essential_attachments=True,
        is_tombstoned=False,
    )
    dv = SimpleNamespace(
        id="DV-SHARED-1",
        effective_from=now,
        effective_to=None,
        supersedes_version_id=None,
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )

    class _FakeResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def all(self) -> list[object]:
            return self._rows

    db_calls = 0

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeResult:
            nonlocal db_calls
            db_calls += 1
            if db_calls == 1:
                return _FakeResult([(p2, dv), (p1, dv)])
            # Simulate SQLite / missing pgvector embedding query failure -> graceful fallback
            raise RuntimeError("pgvector unavailable on sqlite")

    svc = RetrievalService()  # Uses shared cache for DB-backed search_hybrid
    user = _make_user("u-ret-1")
    spec = HybridQuerySpec(query="chiết khấu?", governing_date=date(2026, 6, 1), top_k=2)

    first = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert [p.passage_id for p in first] == ["P-1", "P-2"]
    assert db_calls == 2  # passages query + embedding query (gracefully caught)

    # Second call hits shared process-local cache (no additional DB calls)
    second = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert [p.passage_id for p in second] == ["P-1", "P-2"]
    assert db_calls == 2

    # AdminService._trigger_cache_purge must purge the shared retrieval cache
    custom_purger = MagicMock()
    custom_purger.purge_policy_caches = AsyncMock(return_value=1)
    admin_svc = AdminService()
    await admin_svc._trigger_cache_purge("PV-1", "DV-SHARED-1", custom_purger)

    assert shared_cache.get(user, spec) is None
    shared_cache.invalidate_all()


# 3. Admin emergency-disable allows POLICY_OWNER and ADMINISTRATOR


def test_emergency_disable_allows_policy_owner_and_administrator(monkeypatch) -> None:
    async def _fake_get_db():
        yield MagicMock()

    monkeypatch.setattr(
        admin_router.service,
        "set_emergency_disable",
        AsyncMock(return_value={"emergency_disabled": False, "reason": "ok"}),
    )
    main_module.app.dependency_overrides[get_db] = _fake_get_db
    try:
        client = TestClient(main_module.app)

        owner_token = create_access_token(
            _make_user(
                "u-owner",
                roles=frozenset({UserRole.POLICY_OWNER}),
                audiences=frozenset({"*"}),
            )
        )
        admin_token = create_access_token(
            _make_user(
                "u-admin",
                roles=frozenset({UserRole.ADMINISTRATOR}),
                audiences=frozenset({"*"}),
            )
        )
        reader_token = create_access_token(_make_user("u-reader"))

        r_reader = client.post(
            "/api/v1/admin/emergency-disable",
            json={"disabled": False, "reason": "check"},
            headers={"Authorization": f"Bearer {reader_token}"},
        )
        assert r_reader.status_code == 403

        r_owner = client.post(
            "/api/v1/admin/emergency-disable",
            json={"disabled": False, "reason": "owner toggle"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_owner.status_code == 200

        r_admin = client.post(
            "/api/v1/admin/emergency-disable",
            json={"disabled": False, "reason": "admin toggle"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r_admin.status_code == 200
    finally:
        main_module.app.dependency_overrides.pop(get_db, None)


# 4. config.py accepts APP_ENV="isolated-test"


def test_config_allows_isolated_test_app_env() -> None:
    cfg = Settings(APP_ENV="isolated-test")
    result = cfg.verify_sec06_test_prod_isolation()
    assert result["app_env"] == "isolated-test"
    assert result["isolated_from_production"] is True


# 5. FeedbackService redacts PII before persisting


@pytest.mark.asyncio
async def test_feedback_service_redacts_pii_before_persist() -> None:
    added: list[object] = []
    db = MagicMock()
    db.add = lambda obj: added.append(obj)
    db.commit = AsyncMock()

    async def _refresh(obj: object) -> None:
        obj.created_at = datetime.now(UTC)  # type: ignore[attr-defined]

    db.refresh = _refresh

    svc = FeedbackService()
    payload = FeedbackCreateRequest(
        task_id="TASK-PII-1",
        reason=next(iter(FeedbackReason)),
        unanswered_topic="Khách hàng email test.user@songnhat.vn hỏi chiết khấu",
        comment="Liên hệ SĐT 0912345678 hoặc CCCD 079099123456 để xử lý.",
    )
    resp = await svc.submit_feedback(db, _make_user("u-fb-1"), payload)

    assert len(added) == 1
    assert "test.user@songnhat.vn" not in (resp.unanswered_topic or "")
    assert "0912345678" not in (resp.comment or "")
    assert "079099123456" not in (resp.comment or "")


# 6. IdentityService._persist_sec08_audit persists AuditLog in exchange_token_async


@pytest.mark.asyncio
async def test_identity_exchange_token_async_persists_sec08_audit_log(monkeypatch) -> None:
    svc = IdentityService()
    monkeypatch.setattr(
        "src.modules.identity.service.get_iam_redis_client",
        lambda: (_ for _ in ()).throw(OSError("redis off")),
    )
    added_rows: list[object] = []
    db = MagicMock()
    db.add = lambda row: added_rows.append(row)
    db.commit = AsyncMock()

    valid_uid = next(iter(G1_NAMED_USERS_DIRECTORY.keys()))
    token_resp = await svc.exchange_token_async(
        f"{SSO_ASSERTION_PREFIX}{valid_uid}",
        db=db,
    )
    assert token_resp.access_token
    assert any(
        isinstance(row, AuditLog) and row.action == "iam.token_exchange" for row in added_rows
    )
    assert any(evt["action"] == "iam.token_exchange" for evt in svc.get_recent_audit_events())
    db.commit.assert_awaited()

    # Sync / no-DB path still works cleanly
    token_no_db = await svc.exchange_token_async(
        f"{SSO_ASSERTION_PREFIX}{valid_uid}", db=None
    )
    assert token_no_db.access_token


# 7. main.py uses P1..P5, S1..S5 instead of legacy C1/B2/B3 comments


def test_main_docstring_uses_canonical_p_s_roles() -> None:
    doc = main_module.__doc__ or ""
    assert "P1..P5" in doc
    assert "S1..S5" in doc
    for legacy in ("C1", "B2", "B3"):
        assert legacy not in doc
