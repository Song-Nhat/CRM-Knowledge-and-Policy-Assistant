"""Regression tests for worker cache epoch bump and tombstone-before-delete order."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.tasks import import_task, index_task


@pytest.mark.asyncio
async def test_run_batch_import_bumps_retrieval_cache_epoch_after_commit() -> None:
    fake_session = AsyncMock()
    fake_session.begin = MagicMock(
        return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock())
    )
    fake_session_cm = AsyncMock(
        __aenter__=AsyncMock(return_value=fake_session), __aexit__=AsyncMock()
    )
    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    fake_service = MagicMock()
    fake_service.process_staged_batch = AsyncMock(return_value={"status": "completed"})

    with (
        patch.object(import_task, "create_async_engine", return_value=fake_engine),
        patch.object(import_task, "_session_factory", return_value=lambda: fake_session_cm),
        patch.object(import_task, "_load_ingestion_service", return_value=lambda: fake_service),
        patch.object(import_task, "_bump_retrieval_cache_epoch", return_value=2) as bump_mock,
    ):
        res = await import_task._run_batch_import_async(
            "BATCH-1", "passages", "delta", "postgresql+asyncpg://localhost/db"
        )
    assert res["status"] == "completed"
    bump_mock.assert_called_once()


def test_withdraw_and_purge_cache_writes_tombstone_before_deleting_keys() -> None:
    ops: list[str] = []

    class _OrderedRedis:
        def smembers(self, _key: str) -> set[str]:
            return {"ret:k1"}

        def set(self, key: str, _val: str) -> bool:
            ops.append(f"set:{key}")
            return True

        def delete(self, *keys: str) -> int:
            ops.append(f"del:{','.join(keys)}")
            return len(keys)

        def incr(self, key: str) -> int:
            ops.append(f"incr:{key}")
            return 1

        def close(self) -> None:
            pass

    with (
        patch.object(index_task.redis, "from_url", return_value=_OrderedRedis()),
        patch.object(index_task, "_purge_pg_search_index", return_value=0),
    ):
        result = index_task.withdraw_and_purge_cache.run("PV-1", "DV-1")
    assert result["purged_keys"] == 1
    first_del = next(i for i, o in enumerate(ops) if o.startswith("del:"))
    assert ops.index("set:ckpa:withdrawn:pv:PV-1") < first_del
    assert ops.index("set:ckpa:withdrawn:dv:DV-1") < first_del
    assert ops[-1] == f"incr:{index_task.RETRIEVAL_CACHE_EPOCH_KEY}"
