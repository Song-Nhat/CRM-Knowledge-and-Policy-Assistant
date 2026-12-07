"""TDD hardening tests for SEC 08 DB audit persistence and thread-safe audit deque."""

from __future__ import annotations

import threading
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

import src.modules.identity.service as identity_service_module
import src.shared.auth as auth_module
from src.config import settings
from src.db import get_db
from src.main import app
from src.modules.audit.models import AuditLog
from src.modules.identity.router import service as router_identity_service
from src.modules.identity.service import SSO_ASSERTION_PREFIX, IdentityService
from src.shared.auth import G1_NAMED_USERS_DIRECTORY, AuthenticatedUser, reset_revoked_tokens
from src.shared.enums import UserRole


class _CapturingAsyncSession:
    """Minimal AsyncSession double capturing persisted ORM rows and commits."""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.committed = 0
        self.rolled_back = 0

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


def _disable_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_redis() -> Any:
        raise OSError("redis unavailable in unit test")

    monkeypatch.setattr(identity_service_module, "get_iam_redis_client", _no_redis)
    monkeypatch.setattr(auth_module, "get_iam_redis_client", _no_redis)


@pytest.mark.asyncio
async def test_logout_async_persists_sec08_audit_log_to_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IdentityService.logout_async must persist an iam.logout AuditLog row when db is provided."""
    _disable_redis(monkeypatch)
    reset_revoked_tokens()

    svc = IdentityService()
    user = AuthenticatedUser(
        user_id="p4-tra-my",
        email="tra.my@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        jti="logout-test-jti",
    )
    svc._acquire_session_slot(user)

    db = _CapturingAsyncSession()
    result = await svc.logout_async(user, db=db)  # type: ignore[arg-type]

    assert result == {"status": "logged_out", "user_id": "p4-tra-my"}
    assert db.committed == 1
    logout_rows = [
        row
        for row in db.added
        if isinstance(row, AuditLog)
        and row.action == "iam.logout"
        and row.outcome == "success"
    ]
    assert len(logout_rows) == 1
    row = logout_rows[0]
    assert row.actor_id == "p4-tra-my"
    assert row.actor_role == "reader"
    assert row.resource_type == "iam_environment"
    assert row.resource_id == "p4-tra-my"

    # Also succeeds cleanly when db is None
    result_no_db = await svc.logout_async(user, db=None)
    assert result_no_db == {"status": "logged_out", "user_id": "p4-tra-my"}


@pytest.mark.asyncio
async def test_post_identity_logout_endpoint_persists_audit_log_to_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/v1/identity/logout must pass DB session and persist iam.logout AuditLog."""
    _disable_redis(monkeypatch)
    router_identity_service.reset_sessions()
    reset_revoked_tokens()

    db = _CapturingAsyncSession()

    async def _override_get_db() -> Any:
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tok_res = await client.post(
                "/api/v1/identity/token",
                json={"id_token": f"{SSO_ASSERTION_PREFIX}p4-tra-my"},
            )
            assert tok_res.status_code == 200
            token = tok_res.json()["access_token"]

            db.added.clear()
            db.committed = 0

            logout_res = await client.post(
                "/api/v1/identity/logout",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert logout_res.status_code == 200
            assert logout_res.json() == {"status": "logged_out", "user_id": "p4-tra-my"}

        assert db.committed == 1
        logout_rows = [
            row
            for row in db.added
            if isinstance(row, AuditLog)
            and row.action == "iam.logout"
            and row.outcome == "success"
        ]
        assert len(logout_rows) == 1
        assert logout_rows[0].actor_id == "p4-tra-my"
        assert logout_rows[0].resource_id == "p4-tra-my"
    finally:
        app.dependency_overrides.pop(get_db, None)
        router_identity_service.reset_sessions()
        reset_revoked_tokens()


@pytest.mark.asyncio
async def test_exchange_token_async_429_session_cap_persists_denied_audit_log_to_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """429 session-cap denial in exchange_token_async must persist iam.session_cap_exceeded."""
    _disable_redis(monkeypatch)
    svc = IdentityService()

    named_uids = list(G1_NAMED_USERS_DIRECTORY.keys())
    cap = settings.PILOT_MAX_CONCURRENT_SESSIONS
    assert len(named_uids) > cap

    for uid in named_uids[:cap]:
        tok = await svc.exchange_token_async(f"{SSO_ASSERTION_PREFIX}{uid}", db=None)
        assert tok.access_token

    sixth_uid = named_uids[cap]
    db = _CapturingAsyncSession()
    with pytest.raises(HTTPException) as exc_info:
        await svc.exchange_token_async(
            f"{SSO_ASSERTION_PREFIX}{sixth_uid}",
            db=db,  # type: ignore[arg-type]
        )

    assert exc_info.value.status_code == 429
    assert db.committed == 1
    cap_rows = [
        row
        for row in db.added
        if isinstance(row, AuditLog)
        and row.action == "iam.session_cap_exceeded"
        and row.outcome == "denied"
    ]
    assert len(cap_rows) == 1
    assert cap_rows[0].actor_id == sixth_uid
    assert cap_rows[0].resource_id == "identity/token"
    assert any(
        evt["action"] == "iam.concurrent_session_check"
        for evt in svc.get_recent_audit_events()
    )


def test_concurrent_audit_record_and_read_is_thread_safe() -> None:
    """Concurrent _record_sec08_audit + get_recent_audit_events must never raise RuntimeError."""
    svc = IdentityService()
    # Pre-fill near maxlen so appends constantly rotate the deque during iteration.
    for i in range(990):
        svc._record_sec08_audit(
            actor_id="seed",
            actor_role="reader",
            action="iam.seed",
            resource_id=str(i),
            outcome="success",
            detail="seed",
        )

    writer_count = 4
    reader_count = 4
    barrier = threading.Barrier(writer_count + reader_count)
    errors: list[BaseException] = []
    errors_lock = threading.Lock()

    def _writer(worker_id: int) -> None:
        try:
            barrier.wait(timeout=5)
            for idx in range(400):
                svc._record_sec08_audit(
                    actor_id=f"u-{worker_id}",
                    actor_role="reader",
                    action="iam.concurrent_write",
                    resource_id=f"{worker_id}-{idx}",
                    outcome="success",
                    detail="concurrent audit write",
                )
        except BaseException as exc:  # pragma: no cover - asserted empty below
            with errors_lock:
                errors.append(exc)

    def _reader() -> None:
        try:
            barrier.wait(timeout=5)
            for _ in range(400):
                snapshot = svc.get_recent_audit_events()
                assert len(snapshot) <= 1000
        except BaseException as exc:  # pragma: no cover - asserted empty below
            with errors_lock:
                errors.append(exc)

    threads = [
        *(threading.Thread(target=_writer, args=(i,)) for i in range(writer_count)),
        *(threading.Thread(target=_reader) for _ in range(reader_count)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()

    assert errors == []
    assert len(svc.get_recent_audit_events()) == 1000


def test_staging_fails_closed_when_redis_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Staging must fail closed with HTTP 503 when Redis session store is unavailable."""
    _disable_redis(monkeypatch)
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    svc = IdentityService()
    user = AuthenticatedUser(
        user_id="p4-tra-my",
        email="tra.my@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        jti="staging-jti",
    )

    with pytest.raises(HTTPException) as exc_acquire:
        svc._acquire_session_slot(user)
    assert exc_acquire.value.status_code == 503

    with pytest.raises(HTTPException) as exc_count:
        svc._get_active_sessions_count()
    assert exc_count.value.status_code == 503

    with pytest.raises(HTTPException) as exc_release:
        svc.release_session("p4-tra-my::staging-jti")
    assert exc_release.value.status_code == 503
