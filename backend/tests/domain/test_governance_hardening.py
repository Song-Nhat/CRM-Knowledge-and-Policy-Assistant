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
from src.modules.identity.service import (
    MAX_SESSIONS_PER_USER,
    SSO_ASSERTION_PREFIX,
    IdentityService,
)
from src.modules.knowledge.retrieval.cache import get_shared_retrieval_cache
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.policy.admin import router as admin_router
from src.modules.policy.admin.service import AdminService
from src.modules.policy.schemas import ApplicabilityCandidate
from src.modules.policy.service import PolicyService
from src.shared.auth import G1_NAMED_USERS_DIRECTORY, AuthenticatedUser, create_access_token
from src.shared.contracts import HybridQuerySpec, LLMGenerationRequest
from src.shared.enums import AuthorityTier, FeedbackReason, PolicyLifecycleStatus, UserRole
from src.shared.scope import parse_scope_6dim, scope_matches_filter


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
    assert db_calls == 1  # no embedding query when query_embedding is None

    # Second call hits shared process-local cache (no additional DB calls)
    second = await svc.search_hybrid(user, spec, db=_FakeDB())
    assert [p.passage_id for p in second] == ["P-1", "P-2"]
    assert db_calls == 1

    # AdminService._trigger_cache_purge must purge the shared retrieval cache
    custom_purger = MagicMock()
    custom_purger.purge_policy_caches = AsyncMock(return_value=1)
    admin_svc = AdminService()
    await admin_svc._trigger_cache_purge("PV-1", "DV-SHARED-1", custom_purger)

    assert shared_cache.get(user, spec) is None

    # Passing a genuine query_embedding falls back gracefully when pgvector is unavailable
    db_calls = 0
    third = await svc.search_hybrid(user, spec, db=_FakeDB(), query_embedding=[1.0, 0.0])
    assert [p.passage_id for p in third] == ["P-1", "P-2"]
    assert db_calls == 2  # passages query + embedding query (gracefully caught)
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


# 8. Multi-policy DAT 05 conflict detection (distinct policies vs same policy_id)


def test_multi_policy_dat05_no_false_hold_for_distinct_policies_and_hold_for_same_policy() -> None:
    svc = PolicyService()
    eff = datetime(2026, 1, 1, tzinfo=UTC)
    target = date(2026, 6, 1)

    c_pol1 = ApplicabilityCandidate(
        version_id="DV-POL1-V1",
        policy_id="POL-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:sn;branch:hcm",
    )
    c_pol2 = ApplicabilityCandidate(
        version_id="DV-POL2-V1",
        policy_id="POL-002",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:sn;branch:hcm",
    )
    distinct_res = svc.evaluate_candidates([c_pol1, c_pol2], requested_date=target)
    assert distinct_res.has_conflict is False
    assert distinct_res.hold_reason is None
    assert set(distinct_res.applicable_version_ids) == {"DV-POL1-V1", "DV-POL2-V1"}

    # Two effective versions of the SAME policy_id MUST trigger DAT 05 Hold
    c_pol1_v2 = ApplicabilityCandidate(
        version_id="DV-POL1-V2",
        policy_id="POL-001",
        authority_tier=AuthorityTier.POLICY,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:sn;branch:hcm",
    )
    same_policy_res = svc.evaluate_candidates([c_pol1, c_pol1_v2], requested_date=target)
    assert same_policy_res.has_conflict is True
    assert same_policy_res.hold_reason is not None and "DAT 05" in same_policy_res.hold_reason

    # CUSTOMER_CONTRACT vs POLICY across distinct policy_ids MUST still trigger DAT 05 Hold
    c_contract = ApplicabilityCandidate(
        version_id="DV-CTR1-V1",
        policy_id="CTR-001",
        authority_tier=AuthorityTier.CUSTOMER_CONTRACT,
        status=PolicyLifecycleStatus.EFFECTIVE,
        effective_from=eff,
        scope="company:sn;branch:hcm",
    )
    contract_res = svc.evaluate_candidates([c_pol1, c_contract], requested_date=target)
    assert contract_res.has_conflict is True

    # Backward compatibility: two candidates with policy_id=None still trigger DAT 05 Hold
    c_none_1 = c_pol1.model_copy(update={"policy_id": None})
    c_none_2 = c_pol2.model_copy(update={"policy_id": None})
    legacy_res = svc.evaluate_candidates([c_none_1, c_none_2], requested_date=target)
    assert legacy_res.has_conflict is True


# 9. Shared 6D scope parity across RetrievalService and PolicyService


def test_shared_6dim_scope_parity_between_retrieval_and_policy_services() -> None:
    parsed = parse_scope_6dim(
        "company:SongNhat;branch=HCM,HN;customer_category:B2B;product:unspecified;role:tất cả"
    )
    assert parsed == {
        "company": {"sn"},
        "branch": {"hcm", "hn"},
        "customer_group": {"b2b"},
    }

    cases = [
        ("company:sn;branch:hcm;customer_group:b2b", "company:songnhat;branch=HCM,HN", True),
        ("company:sn;branch:dn;customer_group:b2b", "company:songnhat;branch=HCM,HN", False),
        ("company=SN;branch=HCM/HN", "company:songnhat;branch:unspecified", True),
        ("company:sn;customer_category:b2b", "company:songnhat;customer_group=B2B", True),
        ("company:sn;customer_category:b2c", "company:songnhat;customer_group=B2B", False),
        ("company:sn;branch:all", "company=SongNhat;branch=HN", True),
    ]
    for candidate_scope, scope_filter, expected in cases:
        assert scope_matches_filter(candidate_scope, scope_filter) is expected
        assert RetrievalService._scope_matches(candidate_scope, scope_filter) is expected
        assert PolicyService._candidate_matches_scope_filter(candidate_scope, scope_filter) is (
            expected
        )


# 10. Multi-worker staging/prod uses Redis-only shared cache (never process-local RAM)


@pytest.mark.asyncio
async def test_retrieval_skips_process_local_shared_cache_in_staging_and_production(
    monkeypatch,
) -> None:
    import redis

    class _FakeRedis:
        def __init__(self, *, fail: bool = False) -> None:
            self.fail = fail
            self.kv: dict[str, str] = {}
            self.sets: dict[str, set[str]] = {}

        def _guard(self) -> None:
            if self.fail:
                raise redis.ConnectionError("Simulated Redis outage")

        def get(self, key: str) -> str | None:
            self._guard()
            return self.kv.get(key)

        def mget(self, keys: list[str]) -> list[str | None]:
            self._guard()
            return [self.kv.get(k) for k in keys]

        def set(self, key: str, value: str) -> bool:
            self._guard()
            self.kv[key] = value
            return True

        def setex(self, key: str, _ttl: int, value: str) -> bool:
            self._guard()
            self.kv[key] = value
            return True

        def sadd(self, key: str, *values: str) -> int:
            self._guard()
            self.sets.setdefault(key, set()).update(values)
            return len(values)

        def expire(self, _key: str, _ttl: int) -> bool:
            self._guard()
            return True

        def pipeline(self, *, transaction: bool = False) -> _FakeRedis:
            _ = transaction
            return self

        def execute(self) -> list[object]:
            self._guard()
            return []

        def incr(self, key: str) -> int:
            self._guard()
            val = int(self.kv.get(key, "0")) + 1
            self.kv[key] = str(val)
            return val

        def delete(self, *keys: str) -> int:
            self._guard()
            removed = 0
            for key in keys:
                removed += int(self.kv.pop(key, None) is not None)
                removed += int(self.sets.pop(key, None) is not None)
            return removed

    shared_cache = get_shared_retrieval_cache()
    shared_cache.invalidate_all()

    now = datetime(2026, 1, 1, tzinfo=UTC)
    passage = SimpleNamespace(
        id="P-PROD-1",
        document_id="DOC-1",
        document_version_id="DV-PROD-1",
        title="Quy định",
        content="Chiết khấu tối đa 10%.",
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
    dv = SimpleNamespace(
        id="DV-PROD-1",
        effective_from=now,
        effective_to=None,
        supersedes_version_id=None,
        status=PolicyLifecycleStatus.EFFECTIVE.value,
    )

    class _FakeResult:
        def all(self) -> list[object]:
            return [(passage, dv)]

    db_calls = 0

    class _FakeDB:
        async def execute(self, stmt: object) -> _FakeResult:
            nonlocal db_calls
            db_calls += 1
            return _FakeResult()

    monkeypatch.setattr("src.modules.knowledge.retrieval.service.settings.APP_ENV", "production")
    svc = RetrievalService()
    user = _make_user("u-prod-1")
    spec = HybridQuerySpec(query="chiết khấu", governing_date=date(2026, 6, 1), top_k=2)

    # 1) When Redis is unavailable in production: fail-closed to DB on every call, no local RAM
    monkeypatch.setattr(shared_cache, "_redis_client", _FakeRedis(fail=True))
    monkeypatch.setattr(shared_cache, "_explicit_redis_client", True)
    await svc.search_hybrid(user, spec, db=_FakeDB())
    await svc.search_hybrid(user, spec, db=_FakeDB())
    assert db_calls == 2
    assert len(shared_cache._entries) == 0
    assert shared_cache.get(user, spec) is None

    # 2) When Redis is available in production/staging: call 2 hits Redis, local RAM stays empty
    db_calls = 0
    healthy_redis = _FakeRedis(fail=False)
    monkeypatch.setattr(shared_cache, "_redis_client", healthy_redis)
    monkeypatch.setattr(shared_cache, "_explicit_redis_client", True)
    monkeypatch.setattr(shared_cache, "_redis_backoff_until", 0.0)
    await svc.search_hybrid(user, spec, db=_FakeDB())
    await svc.search_hybrid(user, spec, db=_FakeDB())
    assert db_calls == 1
    assert len(shared_cache._entries) == 0
    assert shared_cache.get(user, spec) is not None

    monkeypatch.setattr("src.modules.knowledge.retrieval.service.settings.APP_ENV", "staging")
    assert shared_cache.get(user, spec) is not None
    assert len(shared_cache._entries) == 0


# 11. SCHEDULED lifecycle transition invalidates shared retrieval cache


@pytest.mark.asyncio
async def test_scheduled_transition_invalidates_shared_retrieval_cache() -> None:
    shared_cache = get_shared_retrieval_cache()
    shared_cache.invalidate_all()

    user = _make_user(
        "u-owner-sched",
        roles=frozenset({UserRole.POLICY_OWNER}),
        audiences=frozenset({"*"}),
    )
    spec = HybridQuerySpec(query="chiết khấu", governing_date=date(2026, 6, 1), top_k=2)
    shared_cache.put(user, spec, [])
    assert shared_cache.get(user, spec) == []

    version = SimpleNamespace(
        id="PV-SCHED-1",
        policy_id="POL-SCHED-1",
        document_version_id="DV-SCHED-1",
        status=PolicyLifecycleStatus.APPROVED.value,
        effective_from=datetime(2026, 7, 1, tzinfo=UTC),
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=version)
    db.execute = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()

    admin_svc = AdminService()
    resp = await admin_svc.transition_policy_status(
        db,
        user,
        "PV-SCHED-1",
        PolicyLifecycleStatus.SCHEDULED,
        reason="Schedule future policy version",
    )
    assert resp.current_status == PolicyLifecycleStatus.SCHEDULED
    assert shared_cache.get(user, spec) is None


# 12. Per-user ZSET session cap bounds active jtis per user


def test_identity_per_user_session_cap_bounds_entries_per_user(monkeypatch) -> None:
    svc = IdentityService()
    svc.reset_sessions()

    # In-memory fallback path
    monkeypatch.setattr(
        "src.modules.identity.service.get_iam_redis_client",
        lambda: (_ for _ in ()).throw(OSError("redis off")),
    )
    for i in range(MAX_SESSIONS_PER_USER + 3):
        u = AuthenticatedUser(
            user_id="u-cap-mem",
            email="u-cap-mem@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            company="SongNhat",
            branch="hcm",
            allowed_audiences=frozenset({"sales"}),
            jti=f"jti-{i}",
        )
        svc._acquire_session_slot(u)

    user_entries = [k for k in svc._active_sessions if k.startswith("u-cap-mem::")]
    assert len(user_entries) == MAX_SESSIONS_PER_USER
    assert "u-cap-mem::jti-0" not in svc._active_sessions
    assert f"u-cap-mem::jti-{MAX_SESSIONS_PER_USER + 2}" in svc._active_sessions

    # Non-Lua Redis ZSET fallback path
    class _FakeZSetRedis:
        def __init__(self) -> None:
            self.zsets: dict[str, dict[str, float]] = {}

        def zremrangebyscore(self, key: str, _min: object, max_score: float) -> int:
            z = self.zsets.setdefault(key, {})
            expired = [m for m, s in z.items() if s <= float(max_score)]
            for m in expired:
                z.pop(m, None)
            return len(expired)

        def zrange(self, key: str, _start: int, _end: int) -> list[str]:
            z = self.zsets.get(key, {})
            return [m for m, _ in sorted(z.items(), key=lambda item: item[1])]

        def zrem(self, key: str, member: str) -> int:
            return 1 if self.zsets.get(key, {}).pop(member, None) is not None else 0

        def zadd(self, key: str, mapping: dict[str, float]) -> int:
            z = self.zsets.setdefault(key, {})
            z.update(mapping)
            return len(mapping)

    fake_redis = _FakeZSetRedis()
    monkeypatch.setattr("src.modules.identity.service.get_iam_redis_client", lambda: fake_redis)

    for i in range(MAX_SESSIONS_PER_USER + 4):
        u = AuthenticatedUser(
            user_id="u-cap-redis",
            email="u-cap-redis@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            company="SongNhat",
            branch="hcm",
            allowed_audiences=frozenset({"sales"}),
            jti=f"r-jti-{i}",
        )
        svc._acquire_session_slot(u)

    redis_members = fake_redis.zrange("ckpa:iam:active_sessions", 0, -1)
    redis_user_entries = [m for m in redis_members if m.startswith("u-cap-redis::")]
    assert len(redis_user_entries) == MAX_SESSIONS_PER_USER
    assert "u-cap-redis::r-jti-0" not in redis_user_entries
    assert f"u-cap-redis::r-jti-{MAX_SESSIONS_PER_USER + 3}" in redis_user_entries
    assert "max_per_user" in svc._ACQUIRE_SESSION_LUA
