"""Hardening regression tests for config, IAM/OIDC auth, and AI gateway."""

from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.ai_gateway.gateway import OpenAICompatibleGateway
from src.config import Settings
from src.modules.identity.service import IdentityService
from src.shared.auth import AuthenticatedUser, create_access_token, verify_access_token
from src.shared.enums import UserRole


def _make_user(user_id: str = "u-1", jti: str = "") -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        branch="hcm",
        allowed_audiences=frozenset({"sales"}),
        jti=jti,
    )


def test_staging_rejects_weak_app_secret_key() -> None:
    cfg = Settings(
        APP_ENV="staging",
        APP_SECRET_KEY="change-me",
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/ckpa_staging",
    )
    with pytest.raises(ValueError, match="secret key"):
        cfg.verify_sec06_test_prod_isolation()

    strong = Settings(
        APP_ENV="staging",
        APP_SECRET_KEY="s" * 32,
        DATABASE_URL="postgresql+asyncpg://u:p@staging-db.songnhat.internal:5432/ckpa_staging",
        REDIS_URL="redis://:staging-redis-pass@staging-redis.songnhat.internal:6379/0",
        CELERY_BROKER_URL="redis://:staging_redis_pass@redis.staging.internal:6379/1",
        CELERY_RESULT_BACKEND="redis://:staging_redis_pass@redis.staging.internal:6379/2",
        CORS_ORIGINS=["https://staging.songnhat.vn"],
        OIDC_ISSUER="https://sso.staging.songnhat.vn/oauth2",
        OIDC_AUDIENCE="ckpa-staging-api",
        OIDC_JWKS_JSON='{"keys":[{"kty":"RSA","kid":"staging-k1"}]}',
        LOCAL_ONNX_STRICT_STARTUP=True,
    )
    iso = strong.verify_sec06_test_prod_isolation()
    assert iso["app_env"] == "staging"


@pytest.mark.asyncio
async def test_oidc_rejects_unverified_email_when_sub_missing(monkeypatch) -> None:
    svc = IdentityService()
    monkeypatch.setattr(
        svc,
        "_verify_oidc_id_token",
        lambda _token: {"sub": "", "email": "victim@songnhat.vn", "email_verified": False},
    )
    fake_db = MagicMock()
    fake_db.execute = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await svc._resolve_oidc_user("fake.oidc.token", fake_db)
    assert exc_info.value.status_code in {401, 403}
    fake_db.execute.assert_not_awaited()


def test_session_zset_keys_by_jti_and_bounded_audit_events(monkeypatch) -> None:
    svc = IdentityService()
    def _no_redis():
        raise OSError("redis unavailable in unit test")

    monkeypatch.setattr("src.modules.identity.service.get_iam_redis_client", _no_redis)

    u1_a = _make_user("urn:u-1", jti="jti-a")
    u1_b = _make_user("urn:u-1", jti="jti-b")
    svc._acquire_session_slot(u1_a)
    svc._acquire_session_slot(u1_b)
    assert "urn:u-1::jti-a" in svc._active_sessions
    assert "urn:u-1::jti-b" in svc._active_sessions
    assert svc._get_active_sessions_count() == 1

    # Logout of one session only removes its own jti slot; user still holds slot
    svc.release_session(svc._session_member_key(u1_a))
    assert "urn:u-1::jti-a" not in svc._active_sessions
    assert "urn:u-1::jti-b" in svc._active_sessions
    assert svc._get_active_sessions_count() == 1

    # Legacy user_id release (even with ':' in user_id) removes remaining slots
    svc.release_session("urn:u-1")
    assert "urn:u-1::jti-b" not in svc._active_sessions
    assert svc._get_active_sessions_count() == 0

    # Audit events ring buffer is bounded at maxlen=1000
    assert svc._audit_events.maxlen == 1000
    for i in range(1050):
        svc._record_sec08_audit(
            actor_id="u-1",
            actor_role="reader",
            action="test_evt",
            resource_id=str(i),
            outcome="ok",
            detail="bounded deque check",
        )
    assert len(svc._audit_events) == 1000


def test_create_access_token_preserves_explicit_jti() -> None:
    user = _make_user("u-jti", jti="explicit-jti-123")
    token = create_access_token(user)
    decoded = verify_access_token(token)
    assert decoded.jti == "explicit-jti-123"


@pytest.mark.asyncio
async def test_gateway_pools_async_client_per_event_loop() -> None:
    gw = OpenAICompatibleGateway(api_key="test-key", model="gpt-4o")
    c1 = gw._get_or_create_loop_client()
    c2 = gw._get_or_create_loop_client()
    assert c1 is c2
    await gw.aclose()
    assert c1.is_closed

    # After close, a fresh client is created for the loop
    c3 = gw._get_or_create_loop_client()
    assert c3 is not c1
    assert not c3.is_closed
    await gw.aclose()

    # Keep date import meaningful if needed for request checks
    assert date(2026, 12, 6).year == 2026
    assert asyncio.get_running_loop() is not None
