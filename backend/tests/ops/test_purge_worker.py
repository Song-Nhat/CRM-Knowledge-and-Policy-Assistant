"""CKPA-98 Pillar 1 (OPS 05): Physical cache & search-index purge <=5m + fail-closed."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import redis
from kombu.exceptions import KombuError

from src.modules.policy.admin.service import AdminService
from src.shared.exceptions import AuthorityUnavailable

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WORKER_DIR = _REPO_ROOT / "worker"


def _load_index_task_module() -> Any:
    """Import worker/src/tasks/index_task.py cleanly without colliding with backend src."""
    module_path = _WORKER_DIR / "src" / "tasks" / "index_task.py"
    celery_app_path = _WORKER_DIR / "src" / "celery_app.py"

    saved_src = sys.modules.get("src")
    saved_celery = sys.modules.get("src.celery_app")
    saved_tasks = sys.modules.get("src.tasks")
    try:
        celery_spec = importlib.util.spec_from_file_location("src.celery_app", celery_app_path)
        assert celery_spec is not None and celery_spec.loader is not None
        celery_mod = importlib.util.module_from_spec(celery_spec)
        sys.modules["src.celery_app"] = celery_mod
        celery_spec.loader.exec_module(celery_mod)

        spec = importlib.util.spec_from_file_location("worker_index_task_ckpa98", module_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if saved_src is not None:
            sys.modules["src"] = saved_src
        if saved_celery is not None:
            sys.modules["src.celery_app"] = saved_celery
        else:
            sys.modules.pop("src.celery_app", None)
        if saved_tasks is not None:
            sys.modules["src.tasks"] = saved_tasks


class _FakeRedisNoScan:
    """In-memory Redis fake that forbids glob scan_iter to enforce O(1) reverse-index sets."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.closed = False

    def set(self, key: str, value: str) -> bool:
        self.kv[key] = value
        return True

    def sadd(self, key: str, *values: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(values)
        return len(bucket) - before

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                deleted += 1
            if key in self.sets:
                del self.sets[key]
                deleted += 1
        return deleted

    def incr(self, key: str) -> int:
        next_val = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(next_val)
        return next_val

    def scan_iter(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Glob scan_iter is forbidden; must use reverse-index sets.")

    def close(self) -> None:
        self.closed = True


def test_ckpa98_p1_reverse_index_purge_deletes_cache_and_search_index_within_5m() -> None:
    """Verify O(1) reverse-index purge removes cache & search index keys well under 300s."""
    mod = _load_index_task_module()
    fake = _FakeRedisNoScan()

    fake.set("ans:hash-abc123", "cached-answer-body")
    fake.set("ret:hash-def456", "cached-retrieval-body")
    fake.set("idx:bm25:ver-01", "cached-search-index-entry")
    fake.set("ans:unrelated-policy", "must-stay-intact")

    mod.register_policy_cache_key(
        fake,
        cache_key="ans:hash-abc123",
        policy_version_id="PV-98",
        document_version_id="DV-98",
    )
    mod.register_policy_cache_key(
        fake,
        cache_key="ret:hash-def456",
        policy_version_id="PV-98",
        document_version_id="DV-98",
    )
    mod.register_policy_cache_key(
        fake,
        cache_key="idx:bm25:ver-01",
        policy_version_id="PV-98",
        document_version_id="DV-98",
        is_search_index=True,
    )

    with (
        patch.object(mod.redis, "from_url", return_value=fake),
        patch.object(mod, "_purge_pg_search_index", return_value=4) as mock_pg_purge,
    ):
        result = mod.withdraw_and_purge_cache.run(
            "PV-98",
            "DV-98",
            purge_db_search_index=True,
        )

    assert result["purged_keys"] == 3
    assert result["purged_search_index_rows"] == 4
    assert result["within_sla"] is True
    assert result["sla_max_seconds"] == 300
    assert result["elapsed_seconds"] <= 300.0
    assert result["fail_closed_enforced"] is True
    mock_pg_purge.assert_called_once_with("DV-98")

    # Physically deleted from Redis; unrelated policy remains intact; tombstones recorded
    assert "ans:hash-abc123" not in fake.kv
    assert "ret:hash-def456" not in fake.kv
    assert "idx:bm25:ver-01" not in fake.kv
    assert fake.kv["ans:unrelated-policy"] == "must-stay-intact"
    assert "ckpa:withdrawn:pv:PV-98" in fake.kv
    assert "ckpa:withdrawn:dv:DV-98" in fake.kv
    assert fake.sets == {}
    assert fake.closed is True


def test_ckpa98_p1_purge_worker_fails_closed_when_redis_unavailable() -> None:
    """Verify OPS 05 purge worker retries and fails closed (never silent success) on outage."""
    mod = _load_index_task_module()
    task_obj = mod.withdraw_and_purge_cache

    with (
        patch.object(mod.redis, "from_url", side_effect=redis.ConnectionError("Redis down")),
        patch.object(task_obj, "retry", side_effect=RuntimeError("Retry scheduled")) as mock_retry,
    ):
        task_obj.push_request(retries=0)
        try:
            with pytest.raises(RuntimeError, match="Retry scheduled"):
                task_obj.run("PV-FAIL", "DV-FAIL", purge_db_search_index=False)
            mock_retry.assert_called_once()
        finally:
            task_obj.pop_request()

    # Exhausted retries -> must raise fail-closed RuntimeError
    with patch.object(mod.redis, "from_url", side_effect=redis.ConnectionError("Redis down")):
        task_obj.push_request(retries=task_obj.max_retries)
        try:
            with pytest.raises(RuntimeError, match="OPS 05 fail-closed"):
                task_obj.run("PV-FAIL", "DV-FAIL", purge_db_search_index=False)
        finally:
            task_obj.pop_request()


@pytest.mark.asyncio
async def test_ckpa98_p1_admin_purge_falls_back_to_direct_redis_and_fails_closed() -> None:
    """Verify AdminService falls back to direct Redis purge or fails closed on dual outage."""
    service = AdminService()
    fake = _FakeRedisNoScan()
    fake.set("ans:direct-key", "stale-val")
    fake.sadd("policy_cache_keys:PV-FALLBACK", "ans:direct-key")

    mock_celery = MagicMock()
    mock_celery.send_task.side_effect = KombuError("Broker down")

    with (
        patch("src.modules.policy.admin.service.Celery", return_value=mock_celery),
        patch("src.modules.policy.admin.service.redis.from_url", return_value=fake),
    ):
        await service._trigger_cache_purge("PV-FALLBACK", "DV-FALLBACK", None)

    assert "ans:direct-key" not in fake.kv
    assert "ckpa:withdrawn:pv:PV-FALLBACK" in fake.kv
    assert fake.kv.get("ckpa:retrieval_cache:epoch") == "1"
    assert await service.is_emergency_disabled() is False

    # Dual outage (Celery + Redis down) -> fail-closed AuthorityUnavailable & emergency disable
    with (
        patch("src.modules.policy.admin.service.Celery", return_value=mock_celery),
        patch(
            "src.modules.policy.admin.service.redis.from_url",
            side_effect=redis.ConnectionError("Redis also down"),
        ),
    ):
        with pytest.raises(AuthorityUnavailable, match="OPS 05 fail-closed"):
            await service._trigger_cache_purge("PV-DUAL-FAIL", "DV-DUAL-FAIL", None)

    assert await service.is_emergency_disabled() is True
