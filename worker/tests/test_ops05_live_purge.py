"""OPS 05 integration & contract tests: register_policy_cache_key -> withdraw_and_purge_cache."""

from __future__ import annotations

import builtins
import os
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import redis

from src.tasks import index_task


class _InProcessRedis:
    """In-memory Redis fake enforcing O(1) reverse-index sets (forbids glob scan_iter)."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.closed = False

    def set(self, key: str, value: str) -> bool:
        self.kv[key] = value
        return True

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def incr(self, key: str, amount: int = 1) -> int:
        new_val = int(self.kv.get(key, "0")) + amount
        self.kv[key] = str(new_val)
        return new_val

    def sadd(self, key: str, *values: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(values)
        return len(bucket) - before

    def smembers(self, key: str) -> builtins.set[str]:
        return builtins.set(self.sets.get(key, builtins.set()))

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

    def scan_iter(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Glob scan_iter is forbidden; OPS 05 requires O(1) reverse sets.")

    def close(self) -> None:
        self.closed = True


def _decode(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _is_live_redis_available() -> bool:
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    try:
        client = redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except redis.RedisError:
        return False


def _assert_ops05_purge_contract(
    client: Any,
    *,
    pv_id: str,
    dv_id: str,
    run_purge: Callable[[], dict[str, Any]],
) -> None:
    """Verify OPS 05 key deletion, reverse-index clearing, VN tombstones, and <=5m SLA."""
    ret_key = f"ret:ops05:{pv_id}:q1"
    idx_key = f"idx:ops05:{dv_id}:s1"
    unrelated_key = f"ret:ops05:unrelated:{pv_id}"

    client.set(ret_key, "cached-retrieval-payload")
    client.set(idx_key, "cached-search-index-payload")
    client.set(unrelated_key, "must-remain-intact")

    index_task.register_policy_cache_key(
        client,
        cache_key=ret_key,
        policy_version_id=pv_id,
        document_version_id=dv_id,
    )
    index_task.register_policy_cache_key(
        client,
        cache_key=idx_key,
        policy_version_id=pv_id,
        document_version_id=dv_id,
        is_search_index=True,
    )

    reverse_sets = (
        f"{index_task.POLICY_CACHE_INDEX_PREFIX}{pv_id}",
        f"{index_task.DOC_CACHE_INDEX_PREFIX}{dv_id}",
        f"{index_task.SEARCH_INDEX_CACHE_PREFIX}{pv_id}",
        f"{index_task.SEARCH_INDEX_CACHE_PREFIX}{dv_id}",
    )
    assert all(len(client.smembers(set_key)) == 1 for set_key in reverse_sets)

    result = run_purge()

    assert int(result["purged_keys"]) == 2
    assert int(result["reverse_index_sets_cleared"]) == len(reverse_sets)
    elapsed_seconds = float(result["elapsed_seconds"])
    assert elapsed_seconds <= 300.0
    assert result["sla_max_seconds"] == 300
    assert result["within_sla"] is True
    assert result["fail_closed_enforced"] is True

    assert _decode(client.get(ret_key)) is None
    assert _decode(client.get(idx_key)) is None
    assert _decode(client.get(unrelated_key)) == "must-remain-intact"
    for set_key in reverse_sets:
        assert len(client.smembers(set_key)) == 0

    for tombstone_key in (
        f"{index_task.WITHDRAWN_TOMBSTONE_PREFIX}pv:{pv_id}",
        f"{index_task.WITHDRAWN_TOMBSTONE_PREFIX}dv:{dv_id}",
    ):
        raw_ts = _decode(client.get(tombstone_key))
        assert raw_ts is not None
        parsed_ts = datetime.fromisoformat(raw_ts)
        assert parsed_ts.utcoffset() == timedelta(hours=7)


def test_ops05_inprocess_register_and_withdraw_purge_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Always verify OPS 05 key/reverse-set/tombstone contract in-process without Redis socket."""
    fake = _InProcessRedis()
    suffix = uuid4().hex[:12].upper()
    pv_id = f"PV-OPS05-{suffix}"
    dv_id = f"DV-OPS05-{suffix}"

    monkeypatch.setattr(index_task.redis, "from_url", lambda *args, **kwargs: fake)

    _assert_ops05_purge_contract(
        fake,
        pv_id=pv_id,
        dv_id=dv_id,
        run_purge=lambda: index_task.withdraw_and_purge_cache.run(
            pv_id,
            dv_id,
            purge_db_search_index=False,
        ),
    )
    assert fake.closed is True


@pytest.mark.skipif(
    not _is_live_redis_available(),
    reason="Live Redis server unavailable at REDIS_URL.",
)
def test_ops05_live_redis_register_and_withdraw_purge() -> None:
    """Verify real register_policy_cache_key -> withdraw_and_purge_cache against live Redis."""
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    suffix = uuid4().hex[:12].upper()
    pv_id = f"PV-OPS05-LIVE-{suffix}"
    dv_id = f"DV-OPS05-LIVE-{suffix}"

    client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
    try:
        _assert_ops05_purge_contract(
            client,
            pv_id=pv_id,
            dv_id=dv_id,
            run_purge=lambda: index_task.withdraw_and_purge_cache.run(
                pv_id,
                dv_id,
                purge_db_search_index=False,
            ),
        )
    finally:
        client.delete(
            f"ret:ops05:{pv_id}:q1",
            f"idx:ops05:{dv_id}:s1",
            f"ret:ops05:unrelated:{pv_id}",
            f"{index_task.POLICY_CACHE_INDEX_PREFIX}{pv_id}",
            f"{index_task.DOC_CACHE_INDEX_PREFIX}{dv_id}",
            f"{index_task.SEARCH_INDEX_CACHE_PREFIX}{pv_id}",
            f"{index_task.SEARCH_INDEX_CACHE_PREFIX}{dv_id}",
            f"{index_task.WITHDRAWN_TOMBSTONE_PREFIX}pv:{pv_id}",
            f"{index_task.WITHDRAWN_TOMBSTONE_PREFIX}dv:{dv_id}",
        )
        client.close()


def test_scheduled_activation_bump_increments_retrieval_cache_epoch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify scheduled activation cache epoch bump increments ckpa:retrieval_cache:epoch."""
    fake = _InProcessRedis()
    monkeypatch.setattr(index_task.redis, "from_url", lambda *args, **kwargs: fake)

    first = index_task._bump_retrieval_cache_epoch()
    second = index_task._bump_retrieval_cache_epoch()

    assert first == 1
    assert second == 2
    assert fake.get("ckpa:retrieval_cache:epoch") == "2"
    assert fake.closed is True


def test_scheduled_activation_bump_warns_and_returns_none_on_redis_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Redis hiccups during epoch bump log a warning without failing activation."""

    def _raise_redis(*args: Any, **kwargs: Any) -> Any:
        raise redis.ConnectionError("Redis unavailable")

    monkeypatch.setattr(index_task.redis, "from_url", _raise_redis)
    assert index_task._bump_retrieval_cache_epoch() is None


@pytest.mark.parametrize(
    ("due_rows", "expected_activated", "expected_bumps"),
    [
        (
            [
                {
                    "id": "PV-DUE-1",
                    "document_version_id": "DV-DUE-1",
                    "policy_id": "POL-1",
                    "supersedes_version_id": None,
                    "source_supersedes_version_id": None,
                }
            ],
            1,
            1,
        ),
        ([], 0, 0),
    ],
    ids=("activated-bumps-epoch", "zero-activated-skips-bump"),
)
@pytest.mark.asyncio
async def test_activate_scheduled_policies_bumps_cache_epoch_only_when_activated(
    monkeypatch: pytest.MonkeyPatch,
    due_rows: list[dict[str, object]],
    expected_activated: int,
    expected_bumps: int,
) -> None:
    """Verify _activate_scheduled_policies bumps Redis epoch iff activated_count > 0."""

    class _StubResult:
        def __init__(self, rows: list[dict[str, object]] | None = None) -> None:
            self._rows = rows or []
            self.rowcount = 1

        def mappings(self) -> _StubResult:
            return self

        def scalars(self) -> _StubResult:
            return self

        def all(self) -> list[dict[str, object]]:
            return self._rows

    class _StubConn:
        async def execute(self, statement: object, params: object = None) -> _StubResult:
            _ = params
            if "SELECT pv.id, pv.document_version_id" in str(statement):
                return _StubResult(due_rows)
            return _StubResult()

    class _StubEngine:
        def begin(self) -> _StubEngine:
            return self

        async def __aenter__(self) -> _StubConn:
            return _StubConn()

        async def __aexit__(self, *args: object) -> None:
            _ = args

        async def dispose(self) -> None:
            return None

    bump_calls = 0

    def _fake_bump() -> int:
        nonlocal bump_calls
        bump_calls += 1
        return bump_calls

    monkeypatch.setattr(index_task, "create_async_engine", lambda _url: _StubEngine())
    monkeypatch.setattr(index_task, "_bump_retrieval_cache_epoch", _fake_bump)

    result = await index_task._activate_scheduled_policies("postgresql+asyncpg://stub/test")

    assert result["activated_count"] == expected_activated
    assert bump_calls == expected_bumps
