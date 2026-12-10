"""CKPA-98 Pillar 4 (OPS 05): Emergency Disable Redis switch <5s & manual fallback."""

from __future__ import annotations

import json
import time
from typing import Any
from unittest.mock import patch

import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.db import Base, get_db
from src.main import app
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.audit.models import AuditLog, UsageCostMeter
from src.modules.knowledge.ingestion.models import ImportBatch
from src.modules.policy.admin.router import service as admin_router_service
from src.shared.auth import AuthenticatedUser, create_access_token
from src.shared.enums import UserRole
from src.shared.exceptions import AuthorityUnavailable


class _FakeRedisKV:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.closed = False

    def set(self, key: str, value: str) -> bool:
        self.store[key] = value
        return True

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def close(self) -> None:
        self.closed = True


class _AsyncSessionAdapter:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


@pytest.mark.asyncio
async def test_ckpa98_p4_emergency_disable_persists_redis_and_audit_under_5s() -> None:
    """Verify toggling Emergency Disable persists to Redis, logs SEC 08 audit, in <5s."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            AuditLog.__table__,
            UsageCostMeter.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ImportBatch.__table__,
        ],
    )
    fake_redis = _FakeRedisKV()
    admin_user = AuthenticatedUser(
        user_id="s5-ngoc-duy",
        email="ngoc.duy@supplier.songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
    )

    with Session(engine) as session:
        db = _AsyncSessionAdapter(session)
        with patch("src.modules.policy.admin.service.redis.from_url", return_value=fake_redis):
            res = await admin_router_service.set_emergency_disable(
                admin_user,
                True,
                "OPS 05 incident drill",
                db=db,  # type: ignore[arg-type]
            )
            assert res["disabled"] is True
            assert res["redis_persisted"] is True
            assert res["fallback_mode"] == "manual_search_and_referral"
            assert res["manual_search_endpoint"] == "/api/v1/retrieval/search"
            assert res["referral_endpoint"] == "/api/v1/referral"
            assert res["within_5s_sla"] is True
            assert float(str(res["elapsed_seconds"])) < 5.0
            current_state = await admin_router_service.get_emergency_disable_state()
            assert current_state["manual_search_endpoint"] == "/api/v1/retrieval/search"
            assert current_state["referral_endpoint"] == "/api/v1/referral"
            assert current_state["actor_id"] == admin_user.user_id
            assert current_state["updated_at_vn"] == res["updated_at_vn"]
            assert await admin_router_service.is_emergency_disabled() is True

            raw_json = fake_redis.store["ckpa:emergency_disable"]
            assert json.loads(raw_json)["disabled"] is True

            audit_rows = session.execute(select(AuditLog)).scalars().all()
            assert len(audit_rows) == 1
            assert audit_rows[0].action == "ops05.emergency_disable"
            assert audit_rows[0].outcome == "enabled"

            # Re-enable
            res_off = await admin_router_service.set_emergency_disable(
                admin_user,
                False,
                "Incident resolved",
                db=db,  # type: ignore[arg-type]
            )
            assert res_off["disabled"] is False
            assert await admin_router_service.is_emergency_disabled() is False


@pytest.mark.asyncio
async def test_ckpa98_p4_reenable_fails_closed_when_redis_unavailable() -> None:
    """Verify clearing emergency disable fails closed if Redis cannot be reached."""
    admin_user = AuthenticatedUser(
        user_id="s5-ngoc-duy",
        email="ngoc.duy@supplier.songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
    )
    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=redis.ConnectionError("Redis down"),
    ):
        with pytest.raises(AuthorityUnavailable, match="OPS 05 fail-closed"):
            await admin_router_service.set_emergency_disable(
                admin_user, False, "Try re-enable during Redis outage"
            )


def test_ckpa98_p4_live_answer_endpoint_switches_to_manual_fallback_under_5s() -> None:
    """Verify /api/v1/answer switches to Manual Search & Referral fallback <5s when toggled."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            AuditLog.__table__,
            UsageCostMeter.__table__,
            AnswerPackageRecord.__table__,
            AnswerCitationRecord.__table__,
            ImportBatch.__table__,
        ],
    )
    fake_redis = _FakeRedisKV()

    admin_token = create_access_token(
        AuthenticatedUser(
            user_id="s5-ngoc-duy",
            email="ngoc.duy@supplier.songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR}),
        )
    )
    reader_token = create_access_token(
        AuthenticatedUser(
            user_id="p4-tra-my",
            email="tra.my@songnhat.vn",
            roles=frozenset({UserRole.READER}),
        )
    )

    async def _override_get_db() -> Any:
        with Session(engine) as session:
            yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch("src.modules.policy.admin.service.redis.from_url", return_value=fake_redis):
            client = TestClient(app)
            started = time.perf_counter()

            toggle_resp = client.post(
                "/api/v1/admin/emergency-disable",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"disabled": True, "reason": "Manual fallback SLA test"},
            )
            assert toggle_resp.status_code == 200
            assert toggle_resp.json()["fallback_mode"] == "manual_search_and_referral"

            status_resp = client.get(
                "/api/v1/admin/emergency-disable",
                headers={"Authorization": f"Bearer {reader_token}"},
            )
            assert status_resp.status_code == 200
            status_body = status_resp.json()
            assert status_body["disabled"] is True
            assert status_body["actor_id"] == "s5-ngoc-duy"
            assert isinstance(status_body["updated_at_vn"], str) and status_body["updated_at_vn"]

            ans_resp = client.post(
                "/api/v1/answer",
                headers={"Authorization": f"Bearer {reader_token}"},
                json={"question": "Muc chiet khau toi da la bao nhieu?"},
            )
            elapsed = time.perf_counter() - started
            assert elapsed < 5.0
            assert ans_resp.status_code == 200
            body = ans_resp.json()
            assert body["status"] == "hold"
            assert "Emergency Disable" in (body["hold_reason"] or "")
            assert "/api/v1/retrieval/search" in body["guidance_text"]
            assert "/api/v1/referral" in body["guidance_text"]

            # Cleanly reset state
            client.post(
                "/api/v1/admin/emergency-disable",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"disabled": False, "reason": "Test cleanup"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_emergency_disable_memory_fallback_exposes_actor_and_timestamp() -> None:
    """OPS 05 parity: memory fallback preserves actor_id and updated_at_vn."""
    admin_user = AuthenticatedUser(
        user_id="s5-ngoc-duy",
        email="ngoc.duy@supplier.songnhat.vn",
        roles=frozenset({UserRole.ADMINISTRATOR}),
    )
    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=redis.ConnectionError("Redis temporarily unavailable"),
    ):
        res = await admin_router_service.set_emergency_disable(
            admin_user, True, "Memory fallback audit test"
        )
        state = await admin_router_service.get_emergency_disable_state()
        assert state["source"] == "memory_fallback"
        assert state["disabled"] is True
        assert state["actor_id"] == "s5-ngoc-duy"
        assert state["updated_at_vn"] == res["updated_at_vn"]
    # Restore local service state so subsequent tests start cleanly
    admin_router_service._emergency_disabled = False
    admin_router_service._emergency_disable_reason = None
    admin_router_service._emergency_disable_actor_id = None
    admin_router_service._emergency_disable_updated_at_vn = None
