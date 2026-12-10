"""Tests for DB-backed IAM single source of truth, RBAC governance API & revocation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import httpx
import pytest
from sqlalchemy import Table, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import src.modules.identity.service as identity_service_module
import src.shared.auth as auth_module
from src.config import settings
from src.db import Base, get_db
from src.main import app
from src.modules.audit.models import AuditLog
from src.modules.identity.baseline_users import seed_baseline_identity_users_async
from src.modules.identity.models import User, UserRoleAssignment
from src.modules.identity.router import service as identity_service
from src.shared.auth import reset_revoked_tokens
from src.shared.enums import UserRole


class _AsyncSessionAdapter:
    """Minimal AsyncSession wrapper over an isolated in-memory SQLite Session."""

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

    async def refresh(self, instance: Any) -> None:
        self.session.refresh(instance)

    async def rollback(self) -> None:
        self.session.rollback()


class _FakeRedis:
    """Deterministic in-memory Redis substitute for session & per-user revocation checks."""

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
        self.kv[key] = str(value)
        return True

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def exists(self, key: str) -> int:
        return 1 if key in self.kv else 0

    def scan_iter(self, match: str = "*") -> list[str]:
        prefix = match.rstrip("*")
        return [k for k in self.kv if k.startswith(prefix)]


def _make_db_session() -> _AsyncSessionAdapter:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, User.__table__),
            cast(Table, UserRoleAssignment.__table__),
            cast(Table, AuditLog.__table__),
        ],
    )
    return _AsyncSessionAdapter(Session(engine))


@pytest.fixture
async def iam_env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_AsyncSessionAdapter]:
    fake_redis = _FakeRedis()
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: fake_redis)
    monkeypatch.setattr(identity_service_module, "get_iam_redis_client", lambda: fake_redis)
    identity_service.reset_sessions()
    reset_revoked_tokens()

    db = _make_db_session()
    seeded = await seed_baseline_identity_users_async(db)  # type: ignore[arg-type]
    assert seeded["users_inserted"] == 20

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield db
    finally:
        app.dependency_overrides.pop(get_db, None)


async def _login(client: httpx.AsyncClient, user_id: str) -> dict[str, str]:
    res = await client.post(
        "/api/v1/identity/token",
        json={"id_token": f"sso:songnhat:{user_id}"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_covers_all_7_roles(iam_env: _AsyncSessionAdapter) -> None:
    """Re-running seeder inserts 0 duplicates, and the 20 baseline users cover all 7 roles."""
    second = await seed_baseline_identity_users_async(iam_env)  # type: ignore[arg-type]
    assert second["users_inserted"] == 0
    assert second["existing_users"] == 20

    roles_in_db = {
        UserRole(row.role_name)
        for row in iam_env.session.execute(select(UserRoleAssignment)).scalars().all()
    }
    assert roles_in_db == set(UserRole)


@pytest.mark.asyncio
async def test_users_crud_cap_sod_antilockout_and_instant_revocation(
    iam_env: _AsyncSessionAdapter,
) -> None:
    """Verify 20-cap, SoD, anti-lockout, zero-password, instant revocation, and SEC 08 audit."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        admin_hdrs = await _login(client, "s5-ngoc-duy")
        reader_hdrs = await _login(client, "p4-tra-my")
        privacy_hdrs = await _login(client, "p5-anh-khoa")
        staff_hdrs = await _login(client, "p4-staff-sales-01")

        # 1. Reader forbidden from /users; privacy_security_owner is read-only on /users
        assert (await client.get("/api/v1/identity/users", headers=reader_hdrs)).status_code == 403
        list_priv = await client.get("/api/v1/identity/users", headers=privacy_hdrs)
        assert list_priv.status_code == 200
        assert list_priv.json()["active_count"] == 20
        assert list_priv.json()["max_named_users"] == 20

        # 2. 20 active named user cap blocks creating a 21st active user
        create_at_cap = await client.post(
            "/api/v1/identity/users",
            headers=admin_hdrs,
            json={
                "user_id": "new-sales-21",
                "email": "new21@songnhat.vn",
                "full_name": "Nhân viên 21",
                "roles": ["reader"],
                "reason": "Thử nghiệm vượt cap 20",
            },
        )
        assert create_at_cap.status_code == 409
        assert create_at_cap.json()["detail"]["error_code"] == "NAMED_USER_CAP_EXCEEDED"

        # 3. Extra password fields are strictly rejected (422)
        extra_pw = await client.post(
            "/api/v1/identity/users",
            headers=admin_hdrs,
            json={
                "user_id": "new-sales-21",
                "email": "new21@songnhat.vn",
                "full_name": "Nhân viên 21",
                "roles": ["reader"],
                "password": "should-never-be-accepted",
            },
        )
        assert extra_pw.status_code == 422

        # 4. Deactivate p4-staff-sales-01 -> frees 1 cap slot AND immediately revokes its JWT
        deact = await client.post(
            "/api/v1/identity/users/p4-staff-sales-01/status",
            headers=admin_hdrs,
            json={"is_active": False, "reason": "Nhân viên nghỉ phép dài hạn"},
        )
        assert deact.status_code == 200
        assert deact.json()["is_active"] is False

        revoked_me = await client.get("/api/v1/identity/me", headers=staff_hdrs)
        assert revoked_me.status_code == 401
        deactivated_login = await client.post(
            "/api/v1/identity/token",
            json={"id_token": "sso:songnhat:p4-staff-sales-01"},
        )
        assert deactivated_login.status_code == 403

        # 5. SoD violation rejected on POST /users (422 ROLE_SOD_VIOLATION)
        sod_res = await client.post(
            "/api/v1/identity/users",
            headers=admin_hdrs,
            json={
                "user_id": "new-sales-21",
                "email": "new21@songnhat.vn",
                "full_name": "Nhân viên 21",
                "roles": ["independent_evaluator", "steward"],
            },
        )
        assert sod_res.status_code == 422
        assert sod_res.json()["detail"]["error_code"] == "ROLE_SOD_VIOLATION"

        # 6. Create valid new DB user (not in hardcoded G1 directory!) -> logs in via DB only
        created = await client.post(
            "/api/v1/identity/users",
            headers=admin_hdrs,
            json={
                "user_id": "new-sales-21",
                "email": "new21@songnhat.vn",
                "full_name": "Nhân viên Mới 21",
                "company": "SN",
                "branch": "HCM",
                "department": "sales",
                "roles": ["reader"],
                "allowed_audiences": ["reader", "sales"],
                "reason": "Bổ sung nhân sự thay thế",
            },
        )
        assert created.status_code == 201
        new_user_hdrs = await _login(client, "new-sales-21")
        me_new = await client.get("/api/v1/identity/me", headers=new_user_hdrs)
        assert me_new.status_code == 200
        assert me_new.json()["branch"] == "HCM"

        # 7. Update metadata via PATCH
        patched = await client.patch(
            "/api/v1/identity/users/new-sales-21",
            headers=admin_hdrs,
            json={"branch": "DN", "reason": "Điều chuyển Đà Nẵng"},
        )
        assert patched.status_code == 200
        assert patched.json()["branch"] == "DN"

        # 8. Update roles via PUT -> immediately revokes old token, new login reflects new role
        role_upd = await client.put(
            "/api/v1/identity/users/new-sales-21/roles",
            headers=admin_hdrs,
            json={
                "roles": ["steward", "referral_handler"],
                "reason": "Giao kiêm nhiệm quản lý tri thức",
            },
        )
        assert role_upd.status_code == 200
        assert (await client.get("/api/v1/identity/me", headers=new_user_hdrs)).status_code == 401

        identity_service.release_session("new-sales-21")
        relogin_hdrs = await _login(client, "new-sales-21")
        me_updated = await client.get("/api/v1/identity/me", headers=relogin_hdrs)
        assert me_updated.status_code == 200
        assert set(me_updated.json()["roles"]) == {"steward", "referral_handler"}

        # 9. Anti-lockout: admin cannot demote or deactivate self or last admin
        self_demote = await client.put(
            "/api/v1/identity/users/s5-ngoc-duy/roles",
            headers=admin_hdrs,
            json={"roles": ["reader"], "reason": "Thử tự gỡ admin"},
        )
        assert self_demote.status_code == 409
        assert self_demote.json()["detail"]["error_code"] == "SELF_ADMIN_LOCKOUT"

        self_deact = await client.post(
            "/api/v1/identity/users/s5-ngoc-duy/status",
            headers=admin_hdrs,
            json={"is_active": False, "reason": "Thử tự vô hiệu hóa"},
        )
        assert self_deact.status_code == 409

        # Remove admin from p5-anh-khoa succeeds (s5-ngoc-duy remains), then s5-ngoc-duy cannot
        # be deactivated by another admin? No other admin exists now, and self check blocks it too.
        demote_p5 = await client.put(
            "/api/v1/identity/users/p5-anh-khoa/roles",
            headers=admin_hdrs,
            json={"roles": ["privacy_security_owner"], "reason": "Tách quyền bảo mật"},
        )
        assert demote_p5.status_code == 200

        # 10. AuditLog persisted all IAM mutations
        actions = {
            row.action for row in iam_env.session.execute(select(AuditLog)).scalars().all()
        }
        assert {
            "iam.user_created",
            "iam.user_updated",
            "iam.user_roles_updated",
            "iam.user_deactivated",
        } <= actions


@pytest.mark.asyncio
async def test_dev_users_endpoint_returns_active_db_users_and_404_in_prod(
    iam_env: _AsyncSessionAdapter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /identity/dev-users returns DB active users in dev/test and hard 404 in staging/prod."""
    _ = iam_env
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        dev_res = await client.get("/api/v1/identity/dev-users")
        assert dev_res.status_code == 200
        body = dev_res.json()
        assert len(body) == 20
        assert all("user_id" in item and "roles" in item for item in body)

        monkeypatch.setattr(settings, "APP_ENV", "production")
        prod_res = await client.get("/api/v1/identity/dev-users")
        assert prod_res.status_code == 404

        monkeypatch.setattr(settings, "APP_ENV", "staging")
        stg_res = await client.get("/api/v1/identity/dev-users")
        assert stg_res.status_code == 404
