"""BDD & Contract Tests for CKPA-46 (CRM-G1-SUB01): Isolated Test Env & 4-Role IAM."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from redis.exceptions import RedisError

import src.modules.identity.service as identity_service_module
import src.shared.auth as auth_module
from src.config import Settings, settings
from src.db import get_db
from src.main import app
from src.modules.identity.router import service as identity_service
from src.modules.identity.service import SSO_ASSERTION_PREFIX
from src.shared.auth import (
    G1_NAMED_USERS_DIRECTORY,
    SECTION2_CORE_SYSTEM_ROLES,
    AuthenticatedUser,
    create_access_token,
    ensure_partition_access,
    reset_revoked_tokens,
    validate_compatible_roles,
    verify_access_token,
)
from src.shared.enums import EvalPartition, UserRole
from src.shared.exceptions import AccessDenied


def test_g1_sub01_sec06_dev_test_isolated_from_prod_and_sec04_training_locked() -> None:
    """Given DEL01-F & DEL 06, verify Dev/Test is 100% isolated from Prod & SEC 04 locked."""
    report = settings.verify_sec06_test_prod_isolation()
    assert report["isolated_from_production"] is True
    assert report["isolation_layers"] == {
        "vpc": True,
        "db": True,
        "storage": True,
        "keys": True,
    }
    assert report["llm_allow_training"] is False
    assert report["llm_zero_data_retention"] is True
    assert report["llm_telemetry_enabled"] is False
    assert report["pilot_max_named_users"] == 20
    assert report["pilot_max_concurrent_sessions"] == 5

    # SEC 06: VPC network pointing to prod or Storage pointing to prod must fail closed.
    bad_vpc = Settings(ISOLATED_VPC_NETWORK="songnhat-prod-vpc")
    with pytest.raises(ValueError, match="SEC 06 violation"):
        bad_vpc.verify_sec06_test_prod_isolation()

    bad_storage = Settings(IMPORT_OUTPUT_DIR="s3://songnhat-prod/exports")
    with pytest.raises(ValueError, match="SEC 06 violation"):
        bad_storage.verify_sec06_test_prod_isolation()

    # SEC 04: enabling model training or disabling ZDR must fail closed.
    bad_training = Settings(LLM_ALLOW_TRAINING=True)
    with pytest.raises(ValueError, match="SEC 04 violation"):
        bad_training.verify_sec06_test_prod_isolation()

    bad_zdr = Settings(LLM_ZERO_DATA_RETENTION=False)
    with pytest.raises(ValueError, match="SEC 04 violation"):
        bad_zdr.verify_sec06_test_prod_isolation()

    # SEC 06: Test/Dev pointing to a production database host must fail closed.
    leaked_prod_db = Settings(
        APP_ENV="test",
        DATABASE_URL="postgresql+asyncpg://u:p@prod-db.songnhat.vn:5432/prod",
    )
    with pytest.raises(ValueError, match="SEC 06 violation"):
        leaked_prod_db.verify_sec06_test_prod_isolation()

    # SEC 06: Production using default/weak secret or dev/test DB must fail closed.
    weak_prod_secret = Settings(
        APP_ENV="production",
        APP_SECRET_KEY="change-me-in-production",
        DATABASE_URL="postgresql+asyncpg://u:strong@db.internal:5432/ckpa_prod",
    )
    with pytest.raises(ValueError, match="SEC 06 violation"):
        weak_prod_secret.verify_sec06_test_prod_isolation()

    prod_on_dev_db = Settings(
        APP_ENV="production",
        APP_SECRET_KEY="prod-super-strong-secret-key-2026",
        DATABASE_URL="postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db",
    )
    with pytest.raises(ValueError, match="SEC 06 violation"):
        prod_on_dev_db.verify_sec06_test_prod_isolation()

    # SEC 06: Cross-environment token reuse (token minted for 'production' used in 'test') fails.
    admin_user = G1_NAMED_USERS_DIRECTORY["s5-ngoc-duy"]
    prod_token = create_access_token(admin_user, app_env="production")
    with pytest.raises(Exception) as exc_info:
        verify_access_token(prod_token)
    assert "SEC 06 environment boundary violation" in str(exc_info.value)


def test_g1_sub01_sec01_four_core_roles_and_20_named_users_directory() -> None:
    """Verify 4 RFP Section 2 core roles across 20 named users and RULE-11-04/05 SoD rules."""
    assert SECTION2_CORE_SYSTEM_ROLES == frozenset(
        {
            UserRole.READER,
            UserRole.POLICY_OWNER,
            UserRole.STEWARD,
            UserRole.ADMINISTRATOR,
        }
    )
    assert len(G1_NAMED_USERS_DIRECTORY) == 20
    assert len(G1_NAMED_USERS_DIRECTORY) == settings.PILOT_MAX_NAMED_USERS

    # Every one of the 4 core roles is represented in the 20 named users directory.
    present_core_roles = {
        role
        for user in G1_NAMED_USERS_DIRECTORY.values()
        for role in user.roles
        if role in SECTION2_CORE_SYSTEM_ROLES
    }
    assert present_core_roles == SECTION2_CORE_SYSTEM_ROLES

    # Every named user in the G1 directory passes RULE-11-04/05 role compatibility.
    for user in G1_NAMED_USERS_DIRECTORY.values():
        assert validate_compatible_roles(user.roles) is True

    # RULE-11-05 SoD: Independent evaluator (S4) cannot combine with Steward or Policy Owner.
    assert (
        validate_compatible_roles(
            frozenset({UserRole.INDEPENDENT_EVALUATOR, UserRole.STEWARD})
        )
        is False
    )
    sod_violating_user = AuthenticatedUser(
        user_id="bad-sod",
        email="bad@songnhat.vn",
        roles=frozenset({UserRole.INDEPENDENT_EVALUATOR, UserRole.POLICY_OWNER}),
    )
    with pytest.raises(ValueError, match="RULE-11-04/05"):
        create_access_token(sod_violating_user)


def test_g1_sub01_bdd_iam_four_roles_session_cap_and_sec08_audit_log() -> None:
    """When S5 configures Test infra & 4-role IAM, Then 4 role groups work with SEC 08 audit."""
    identity_service.reset_sessions()
    client = TestClient(app)

    # 1. Invalid SSO assertion fails closed (401) and logs a SEC 08 audit event.
    bad_res = client.post("/api/v1/identity/token", json={"id_token": "invalid-assertion-token"})
    assert bad_res.status_code == 401

    # 2. Authenticate 4 distinct named users covering the 4 core roles (SYS-01..SYS-04):
    #    - SYS-01 reader: p4-tra-my
    #    - SYS-02 policy_owner: p2-huu-tai
    #    - SYS-03 steward: p3-chi-kha
    #    - SYS-04 administrator: s5-ngoc-duy
    four_role_users = [
        ("p4-tra-my", UserRole.READER),
        ("p2-huu-tai", UserRole.POLICY_OWNER),
        ("p3-chi-kha", UserRole.STEWARD),
        ("s5-ngoc-duy", UserRole.ADMINISTRATOR),
    ]
    tokens: dict[str, str] = {}
    for uid, expected_role in four_role_users:
        tok_res = client.post(
            "/api/v1/identity/token",
            json={"id_token": f"{SSO_ASSERTION_PREFIX}{uid}"},
        )
        assert tok_res.status_code == 200
        access_token = tok_res.json()["access_token"]
        tokens[uid] = access_token

        me_res = client.get(
            "/api/v1/identity/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert me_res.status_code == 200
        assert expected_role.value in me_res.json()["roles"]

    # 3. Verify least-privilege RBAC across endpoints:
    #    - reader (p4-tra-my) is forbidden (403) from /api/v1/identity/iam-status and /admin
    reader_headers = {"Authorization": f"Bearer {tokens['p4-tra-my']}"}
    assert client.get("/api/v1/identity/iam-status", headers=reader_headers).status_code == 403
    assert client.get("/api/v1/admin/ops-summary", headers=reader_headers).status_code == 403

    #    - reader audience check succeeds for 'sales', fails for 'steward'
    aud_ok = client.post(
        "/api/v1/identity/check-permission",
        json={"required_audiences": ["sales"]},
        headers=reader_headers,
    )
    assert aud_ok.status_code == 200 and aud_ok.json()["allowed"] is True
    aud_deny = client.post(
        "/api/v1/identity/check-permission",
        json={"required_audiences": ["steward"]},
        headers=reader_headers,
    )
    assert aud_deny.status_code == 200 and aud_deny.json()["allowed"] is False

    #    - steward (p3-chi-kha) and policy_owner (p2-huu-tai) can access /api/v1/admin/ops-summary
    steward_headers = {"Authorization": f"Bearer {tokens['p3-chi-kha']}"}
    owner_headers = {"Authorization": f"Bearer {tokens['p2-huu-tai']}"}
    assert client.get("/api/v1/admin/ops-summary", headers=steward_headers).status_code == 200
    assert client.get("/api/v1/admin/ops-summary", headers=owner_headers).status_code == 200

    #    - administrator (s5-ngoc-duy) can access /api/v1/identity/iam-status
    admin_headers = {"Authorization": f"Bearer {tokens['s5-ngoc-duy']}"}
    iam_res = client.get("/api/v1/identity/iam-status", headers=admin_headers)
    assert iam_res.status_code == 200
    iam_body = iam_res.json()
    assert iam_body["isolated_from_production"] is True
    assert iam_body["isolation_layers"] == {
        "vpc": True,
        "db": True,
        "storage": True,
        "keys": True,
    }
    assert iam_body["llm_allow_training"] is False
    assert iam_body["llm_zero_data_retention"] is True
    assert iam_body["named_users_count"] == 20
    assert iam_body["max_named_users"] == 20
    assert iam_body["active_sessions_count"] == 4
    assert iam_body["max_concurrent_sessions"] == 5
    assert set(iam_body["core_system_roles"]) == {
        "reader",
        "policy_owner",
        "steward",
        "administrator",
    }

    # 4. Enforce 5 concurrent sessions limit (RFP Section 2):
    #    5th session (p5-anh-khoa) succeeds; 6th session (p4-staff-sales-01) is blocked (429).
    fifth_res = client.post(
        "/api/v1/identity/token",
        json={"id_token": f"{SSO_ASSERTION_PREFIX}p5-anh-khoa"},
    )
    assert fifth_res.status_code == 200

    sixth_res = client.post(
        "/api/v1/identity/token",
        json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-staff-sales-01"},
    )
    assert sixth_res.status_code == 429

    # Release one session and verify the next user can now authenticate.
    identity_service.release_session("p4-tra-my")
    retry_sixth = client.post(
        "/api/v1/identity/token",
        json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-staff-sales-01"},
    )
    assert retry_sixth.status_code == 200

    # 5. Verify SEC 08 audit log events were recorded for all actions.
    audit_events = identity_service.get_recent_audit_events()
    recorded_actions = {str(e["action"]) for e in audit_events}
    assert "iam.token_exchange" in recorded_actions
    assert "iam.get_profile" in recorded_actions
    assert "iam.check_audience" in recorded_actions
    assert "sec08.verify_iam_and_env_isolation" in recorded_actions
    assert "iam.concurrent_session_check" in recorded_actions


def test_g1_sub01_logout_releases_session_slot_and_sealed100_denies_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify logout frees a slot, prod blocks static prefix, and SEALED_100 denies admin."""
    identity_service.reset_sessions()
    with TestClient(app) as client:
        # Fill all 5 concurrent session slots
        slot_users = [
            "p4-tra-my",
            "p2-huu-tai",
            "p3-chi-kha",
            "s5-ngoc-duy",
            "p5-anh-khoa",
        ]
        tokens: dict[str, str] = {}
        for uid in slot_users:
            res = client.post(
                "/api/v1/identity/token",
                json={"id_token": f"{SSO_ASSERTION_PREFIX}{uid}"},
            )
            assert res.status_code == 200
            tokens[uid] = res.json()["access_token"]

        # 6th user is rejected while 5 slots are active
        blocked = client.post(
            "/api/v1/identity/token",
            json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-staff-sales-01"},
        )
        assert blocked.status_code == 429

        # Logout via API releases the slot and logs SEC 08 audit event
        logout_res = client.post(
            "/api/v1/identity/logout",
            headers={"Authorization": f"Bearer {tokens['p4-tra-my']}"},
        )
        assert logout_res.status_code == 200
        assert logout_res.json()["status"] == "logged_out"

        # 6th user can now authenticate
        admitted = client.post(
            "/api/v1/identity/token",
            json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-staff-sales-01"},
        )
        assert admitted.status_code == 200
        assert any(
            e["action"] == "iam.logout" for e in identity_service.get_recent_audit_events()
        )

    # Static G1 SSO prefix is rejected in production (401)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "prod-super-strong-secret-key-2026")
    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql+asyncpg://u:strong@db.internal:5432/ckpa_prod",
    )
    monkeypatch.setattr(settings, "REDIS_URL", "redis://:prod-redis-secret@redis.internal:6379/0")
    monkeypatch.setattr(
        settings, "CELERY_BROKER_URL", "redis://:prod-redis-secret@redis.internal:6379/1"
    )
    monkeypatch.setattr(
        settings, "CELERY_RESULT_BACKEND", "redis://:prod-redis-secret@redis.internal:6379/2"
    )
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://crm.songnhat.vn"])
    monkeypatch.setattr(settings, "OIDC_ISSUER", "https://idp.songnhat.vn")
    monkeypatch.setattr(settings, "OIDC_AUDIENCE", "ckpa-prod")
    monkeypatch.setattr(settings, "OIDC_SHARED_SECRET", "prod-oidc-signing-secret-2026")
    monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", True)
    with pytest.raises(Exception) as exc_info:
        identity_service.exchange_token(f"{SSO_ASSERTION_PREFIX}s5-ngoc-duy")
    assert "Static G1 SSO assertion prefix is forbidden in production." in str(exc_info.value)

    # Chinese Wall: SEALED_100 strictly denies ADMINISTRATOR and allows INDEPENDENT_EVALUATOR
    admin_user = G1_NAMED_USERS_DIRECTORY["s5-ngoc-duy"]
    evaluator_user = G1_NAMED_USERS_DIRECTORY["s4-quy-hai"]
    with pytest.raises(AccessDenied):
        ensure_partition_access(admin_user, EvalPartition.SEALED_100)
    ensure_partition_access(evaluator_user, EvalPartition.SEALED_100)


class _FakeRedis:
    """In-memory Redis double supporting ZSET sessions and key revocation."""

    def __init__(self) -> None:
        self.zsets: dict[str, dict[str, float]] = {}
        self.kv: dict[str, str] = {}

    def zremrangebyscore(self, key: str, _min: str | float, max_score: float) -> int:
        zset = self.zsets.setdefault(key, {})
        expired = [m for m, score in zset.items() if score <= float(max_score)]
        for member in expired:
            del zset[member]
        return len(expired)

    def zscore(self, key: str, member: str) -> float | None:
        return self.zsets.get(key, {}).get(member)

    def zcard(self, key: str) -> int:
        return len(self.zsets.get(key, {}))

    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        zset = self.zsets.setdefault(key, {})
        for member, score in mapping.items():
            zset[member] = float(score)
        return len(mapping)

    def zrem(self, key: str, member: str) -> int:
        return 1 if self.zsets.get(key, {}).pop(member, None) is not None else 0

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.zsets:
                del self.zsets[key]
                removed += 1
            if key in self.kv:
                del self.kv[key]
                removed += 1
        return removed

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        _ = ex
        self.kv[key] = value
        return True

    def exists(self, key: str) -> int:
        return 1 if key in self.kv else 0

    def scan_iter(self, match: str = "*") -> list[str]:
        prefix = match.rstrip("*")
        return [k for k in self.kv if k.startswith(prefix)]


class _FailingRedis:
    """Redis double simulating an unreachable Redis server."""

    def _boom(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RedisError("Redis connection refused")

    zremrangebyscore = _boom
    zscore = _boom
    zcard = _boom
    zadd = _boom
    zrem = _boom
    delete = _boom
    set = _boom
    exists = _boom
    scan_iter = _boom


class _FakeExecuteResult:
    def __init__(self, *, scalar_item: Any = None, scalar_list: list[Any] | None = None) -> None:
        self._scalar_item = scalar_item
        self._scalar_list = scalar_list or []

    def scalar_one_or_none(self) -> Any:
        return self._scalar_item

    def scalars(self) -> Any:
        items = self._scalar_list
        return SimpleNamespace(all=lambda: items)


class _FakeAsyncSession:
    """Stub AsyncSession returning a configured User and list of UserRoleAssignment."""

    def __init__(self, user: Any, roles: list[Any]) -> None:
        self._responses = [
            _FakeExecuteResult(scalar_item=user),
            _FakeExecuteResult(scalar_list=roles),
        ]
        self._idx = 0

    async def execute(self, _stmt: Any) -> _FakeExecuteResult:
        res = self._responses[self._idx]
        self._idx += 1
        return res


async def test_ckpa114_logout_revokes_jwt_so_subsequent_me_returns_401(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Calling /logout must revoke the bearer JWT jti so subsequent /me fails with 401."""
    fake_redis = _FakeRedis()
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: fake_redis)
    monkeypatch.setattr(identity_service_module, "get_iam_redis_client", lambda: fake_redis)
    identity_service.reset_sessions()
    reset_revoked_tokens()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        tok_res = await client.post(
            "/api/v1/identity/token",
            json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-tra-my"},
        )
        assert tok_res.status_code == 200
        token = tok_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        me_before = await client.get("/api/v1/identity/me", headers=headers)
        assert me_before.status_code == 200

        logout_res = await client.post("/api/v1/identity/logout", headers=headers)
        assert logout_res.status_code == 200

        me_after = await client.get("/api/v1/identity/me", headers=headers)
        assert me_after.status_code == 401
        assert "revoked" in me_after.json()["detail"].lower()


async def test_ckpa114_oidc_signed_id_token_db_backed_login_succeeds_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production OIDC JWT login verifies signature, resolves DB User+roles, and uses Redis."""
    fake_redis = _FakeRedis()
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: fake_redis)
    monkeypatch.setattr(identity_service_module, "get_iam_redis_client", lambda: fake_redis)

    oidc_secret = "songnhat-oidc-idp-signing-secret-2026"
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "prod-super-strong-secret-key-2026")
    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql+asyncpg://u:strong@db.internal:5432/ckpa_prod",
    )
    monkeypatch.setattr(settings, "REDIS_URL", "redis://:prod-redis-secret@redis.internal:6379/0")
    monkeypatch.setattr(
        settings, "CELERY_BROKER_URL", "redis://:prod-redis-secret@redis.internal:6379/1"
    )
    monkeypatch.setattr(
        settings, "CELERY_RESULT_BACKEND", "redis://:prod-redis-secret@redis.internal:6379/2"
    )
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://crm.songnhat.vn"])
    monkeypatch.setattr(settings, "OIDC_SHARED_SECRET", oidc_secret)
    monkeypatch.setattr(settings, "OIDC_ISSUER", "https://sso.songnhat.vn")
    monkeypatch.setattr(settings, "OIDC_AUDIENCE", "ckpa-api")
    monkeypatch.setattr(settings, "OIDC_JWKS_JSON", "")
    monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", True)

    identity_service.reset_sessions()
    reset_revoked_tokens()

    db_user = SimpleNamespace(
        id="prod-user-01",
        email="prod.owner@songnhat.vn",
        company="SN",
        branch="HCM",
        is_active=True,
    )
    db_roles = [
        SimpleNamespace(
            user_id="prod-user-01",
            role_name=UserRole.POLICY_OWNER.value,
            allowed_audiences="reader,policy_owner;sales",
        ),
    ]

    async def _override_get_db() -> Any:
        yield _FakeAsyncSession(db_user, db_roles)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        now = datetime.now(UTC)
        id_token = jwt.encode(
            {
                "sub": "prod-user-01",
                "email": "prod.owner@songnhat.vn",
                "iss": "https://sso.songnhat.vn",
                "aud": "ckpa-api",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=10)).timestamp()),
            },
            oidc_secret,
            algorithm="HS256",
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post("/api/v1/identity/token", json={"id_token": id_token})
            assert res.status_code == 200
            access_token = res.json()["access_token"]

            me_res = await client.get(
                "/api/v1/identity/me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert me_res.status_code == 200
            body = me_res.json()
            assert body["user_id"] == "prod-user-01"
            assert body["roles"] == ["policy_owner"]
            assert set(body["allowed_audiences"]) == {"reader", "policy_owner", "sales"}
            assert fake_redis.zcard("ckpa:iam:active_sessions") == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


async def test_ckpa114_production_fails_closed_503_when_redis_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In production, unreachable Redis must fail closed with 503 on session & revocation checks."""
    failing_redis = _FailingRedis()
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: failing_redis)
    monkeypatch.setattr(identity_service_module, "get_iam_redis_client", lambda: failing_redis)

    oidc_secret = "songnhat-oidc-idp-signing-secret-2026"
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "prod-super-strong-secret-key-2026")
    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql+asyncpg://u:strong@db.internal:5432/ckpa_prod",
    )
    monkeypatch.setattr(settings, "REDIS_URL", "redis://:prod-redis-secret@redis.internal:6379/0")
    monkeypatch.setattr(
        settings, "CELERY_BROKER_URL", "redis://:prod-redis-secret@redis.internal:6379/1"
    )
    monkeypatch.setattr(
        settings, "CELERY_RESULT_BACKEND", "redis://:prod-redis-secret@redis.internal:6379/2"
    )
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://crm.songnhat.vn"])
    monkeypatch.setattr(settings, "OIDC_SHARED_SECRET", oidc_secret)
    monkeypatch.setattr(settings, "OIDC_ISSUER", "https://idp.songnhat.vn")
    monkeypatch.setattr(settings, "OIDC_AUDIENCE", "ckpa-prod")
    monkeypatch.setattr(settings, "OIDC_JWKS_JSON", "")
    monkeypatch.setattr(settings, "LOCAL_ONNX_STRICT_STARTUP", True)

    # 1. Token exchange fails closed with 503 when Redis ZSET session store is unreachable
    db_user = SimpleNamespace(
        id="prod-user-02",
        email="prod.reader@songnhat.vn",
        company="SN",
        branch="HN",
        is_active=True,
    )
    db_roles = [
        SimpleNamespace(
            user_id="prod-user-02",
            role_name=UserRole.READER.value,
            allowed_audiences="reader",
        ),
    ]
    now = datetime.now(UTC)
    id_token = jwt.encode(
        {
            "sub": "prod-user-02",
            "email": "prod.reader@songnhat.vn",
            "iss": "https://idp.songnhat.vn",
            "aud": "ckpa-prod",
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        oidc_secret,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc_session:
        await identity_service.exchange_token_async(
            id_token, db=_FakeAsyncSession(db_user, db_roles)  # type: ignore[arg-type]
        )
    assert exc_session.value.status_code == 503

    # 2. Token verification fails closed with 503 when Redis revocation store is unreachable
    prod_user = AuthenticatedUser(
        user_id="prod-user-02",
        email="prod.reader@songnhat.vn",
        roles=frozenset({UserRole.READER}),
    )
    token = create_access_token(prod_user, app_env="production")
    with pytest.raises(HTTPException) as exc_revoke:
        verify_access_token(token)
    assert exc_revoke.value.status_code == 503


def test_dev_role_sso_accounts_cover_all_system_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every UserRole has a dev SSO account using the sso:songnhat:<role> prefix."""
    assert SSO_ASSERTION_PREFIX == "sso:songnhat:"

    def _no_redis() -> Any:
        raise OSError("redis disabled in unit test")

    monkeypatch.setattr("src.modules.identity.service.get_iam_redis_client", _no_redis)
    monkeypatch.setattr("src.shared.auth.get_iam_redis_client", _no_redis)

    for role in UserRole:
        identity_service.reset_sessions()
        token_resp = identity_service.exchange_token(f"sso:songnhat:{role.value}")
        claims = verify_access_token(token_resp.access_token)
        assert claims.user_id == role.value
        assert claims.roles == frozenset({role})
