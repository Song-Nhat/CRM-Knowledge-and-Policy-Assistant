"""CKPA-98 Pillar 3 (OPS 06): Uptime probe >=99.5% in 08:00-17:00 Asia/Ho_Chi_Minh."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import redis
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.audit.models import AuditLog
from src.modules.policy.admin.service import AdminService
from src.shared.exceptions import AuthorityUnavailable

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_REPO_ROOT = Path(__file__).resolve().parents[3]
_WORKER_DIR = _REPO_ROOT / "worker"


def _load_worker_modules() -> tuple[Any, Any]:
    celery_spec = importlib.util.spec_from_file_location(
        "src.celery_app", _WORKER_DIR / "src" / "celery_app.py"
    )
    assert celery_spec is not None and celery_spec.loader is not None
    celery_mod = importlib.util.module_from_spec(celery_spec)
    saved_celery = sys.modules.get("src.celery_app")
    sys.modules["src.celery_app"] = celery_mod
    celery_spec.loader.exec_module(celery_mod)

    task_spec = importlib.util.spec_from_file_location(
        "worker_index_task_ops06", _WORKER_DIR / "src" / "tasks" / "index_task.py"
    )
    assert task_spec is not None and task_spec.loader is not None
    task_mod = importlib.util.module_from_spec(task_spec)
    task_spec.loader.exec_module(task_mod)

    if saved_celery is not None:
        sys.modules["src.celery_app"] = saved_celery
    else:
        sys.modules.pop("src.celery_app", None)
    return celery_mod, task_mod


class _FakeRedisHash:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, int]] = {}
        self.closed = False

    def ping(self) -> bool:
        return True

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hget(self, key: str, field: str) -> str | None:
        bucket = self.hashes.get(key)
        if not bucket or field not in bucket:
            return None
        return str(bucket[field])

    def close(self) -> None:
        self.closed = True


class _SQLiteDb:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    def add(self, item: object) -> None:
        self.session.add(item)

    async def flush(self) -> None:
        self.session.flush()

    async def commit(self) -> None:
        self.session.commit()


class _FailingDb:
    async def execute(self, statement: Any) -> Any:
        _ = statement
        raise SQLAlchemyError("DB unreachable")


def test_ckpa98_p3_vn_support_hours_window_boundaries() -> None:
    """Verify 08:00-17:00 Asia/Ho_Chi_Minh support window boundary checks."""
    is_open = AdminService.is_within_support_hours
    assert is_open(datetime(2026, 11, 27, 7, 59, tzinfo=VN_TZ)) is False
    assert is_open(datetime(2026, 11, 27, 8, 0, tzinfo=VN_TZ)) is True
    assert is_open(datetime(2026, 11, 27, 12, 30, tzinfo=VN_TZ)) is True
    assert is_open(datetime(2026, 11, 27, 17, 0, tzinfo=VN_TZ)) is True
    assert is_open(datetime(2026, 11, 27, 17, 1, tzinfo=VN_TZ)) is False


@pytest.mark.asyncio
async def test_ckpa98_p3_uptime_probe_tracks_995_sla_in_window() -> None:
    """Verify 199/200 = 99.5% meets SLA while 198/200 = 99.0% breaches SLA."""
    service = AdminService()
    fake_redis = _FakeRedisHash()
    in_window_ts = datetime(2026, 11, 27, 10, 0, tzinfo=VN_TZ)
    day_key = "ckpa:ops06:uptime:2026-11-27"
    fake_redis.hashes[day_key] = {"total": 199, "healthy": 199}

    with patch("src.modules.policy.admin.service.redis.from_url", return_value=fake_redis):
        # 200th probe fails -> 199/200 = 99.5% -> still meets >=99.5%
        res_995 = await service.run_ops06_uptime_probe(
            _FailingDb(),  # type: ignore[arg-type]
            now_vn=in_window_ts,
        )
        assert res_995.within_support_window is True
        assert res_995.healthy is False
        assert res_995.total_probes == 200
        assert res_995.healthy_probes == 199
        assert res_995.uptime_percent == 99.5
        assert res_995.sla_met is True

        # 201st probe also fails -> 199/201 = 99.005% < 99.5% -> SLA breach
        res_breach = await service.run_ops06_uptime_probe(
            _FailingDb(),  # type: ignore[arg-type]
            now_vn=in_window_ts,
        )
        assert res_breach.total_probes == 201
        assert res_breach.uptime_percent < 99.5
        assert res_breach.sla_met is False


@pytest.mark.asyncio
async def test_ckpa98_p3_uptime_probe_uses_persistent_database_when_redis_is_down() -> None:
    """Verify fallback counters persist across service instances and skip off-hours writes."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[AuditLog.__table__])
    in_hours_ts = datetime(2026, 11, 27, 10, 0, tzinfo=VN_TZ)
    off_hours_ts = datetime(2026, 11, 27, 22, 0, tzinfo=VN_TZ)
    with Session(engine) as session:
        db = _SQLiteDb(session)
        with patch(
            "src.modules.policy.admin.service.redis.from_url",
            side_effect=redis.ConnectionError("Redis down"),
        ):
            recorded = await AdminService().run_ops06_uptime_probe(
                db,  # type: ignore[arg-type]
                now_vn=in_hours_ts,
            )
            reread = await AdminService().run_ops06_uptime_probe(
                db,  # type: ignore[arg-type]
                now_vn=in_hours_ts,
                record_sample=False,
            )
            off_hours = await AdminService().run_ops06_uptime_probe(
                db,  # type: ignore[arg-type]
                now_vn=off_hours_ts,
            )

    assert recorded.total_probes == 1
    assert recorded.healthy_probes == 0
    assert reread.total_probes == 1
    assert off_hours.within_support_window is False
    assert off_hours.total_probes == 1
    assert off_hours.components == {"database": True, "redis": False}
    engine.dispose()


@pytest.mark.asyncio
async def test_ckpa98_p3_uptime_probe_fails_without_a_persistent_counter_store() -> None:
    with patch(
        "src.modules.policy.admin.service.redis.from_url",
        side_effect=redis.ConnectionError("Redis down"),
    ):
        with pytest.raises(AuthorityUnavailable, match="neither Redis counters nor a database"):
            await AdminService().run_ops06_uptime_probe(
                now_vn=datetime(2026, 11, 27, 22, 0, tzinfo=VN_TZ),
            )


def test_ckpa98_p3_celery_beat_registers_and_runs_ops06_probe() -> None:
    """Verify Celery Beat schedules probe_ops06_uptime and executes cleanly."""
    celery_mod, task_mod = _load_worker_modules()
    assert "probe-ops06-uptime" in celery_mod.app.conf.beat_schedule

    fake_redis = _FakeRedisHash()
    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.__exit__.return_value = False
    fake_engine = MagicMock()
    fake_engine.connect.return_value = fake_conn

    with (
        patch.dict("os.environ", {"DATABASE_URL": "postgresql+asyncpg://ckpa:pass@db:5432/ckpa"}),
        patch.object(task_mod, "create_engine", return_value=fake_engine),
        patch.object(task_mod.redis, "from_url", return_value=fake_redis),
        patch.object(task_mod, "_within_vn_support_hours", return_value=True),
    ):
        result = task_mod.probe_ops06_uptime.run()

    assert result["healthy"] is True
    assert result["uptime_percent"] == 100.0
    assert result["sla_met"] is True
    assert result["total_probes"] == 1
