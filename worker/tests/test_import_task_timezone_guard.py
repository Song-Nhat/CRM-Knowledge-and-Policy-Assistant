"""Independent QA regression tests for Spec 026 PR-2 worker timezone guard (T014 / M-04).

Verifies `_check_staleness_async` handles:
- SQLite ISO `str` timestamps (`"2026-12-27T00:00:00Z"` and naive `"2026-12-27 00:00:00"`)
- Naive UTC `datetime` values
- Aware `Asia/Ho_Chi_Minh` (`UTC+7`) `datetime` values
- Exact staleness threshold boundaries and empty-DB fail-closed behavior
without `AttributeError` or +7h timezone drift.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from src.tasks import import_task

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
# 2026-12-27 10:00:00+07:00 == 2026-12-27 03:00:00Z
FROZEN_VN_NOW = datetime(2026, 12, 27, 10, 0, 0, tzinfo=VN_TZ)


class _FrozenDateTime(datetime):
    """Deterministic datetime replacement freezing `datetime.now(tz)` to FROZEN_VN_NOW."""

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        if tz is None:
            return FROZEN_VN_NOW.replace(tzinfo=None)
        return FROZEN_VN_NOW.astimezone(tz)  # type: ignore[arg-type]


class _FakeMappingsResult:
    def __init__(self, latest_ts: object) -> None:
        self._latest_ts = latest_ts

    def mappings(self) -> _FakeMappingsResult:
        return self

    def first(self) -> dict[str, object]:
        return {"latest_ts": self._latest_ts}


class _FakeConnection:
    def __init__(self, latest_ts: object) -> None:
        self._latest_ts = latest_ts

    async def execute(self, statement: object) -> _FakeMappingsResult:
        _ = statement
        return _FakeMappingsResult(self._latest_ts)


class _FakeEngine:
    def __init__(self, latest_ts: object) -> None:
        self._conn = _FakeConnection(latest_ts)
        self.disposed = False

    def begin(self) -> _FakeEngine:
        return self

    async def __aenter__(self) -> _FakeConnection:
        return self._conn

    async def __aexit__(self, *args: object) -> None:
        _ = args

    async def dispose(self) -> None:
        self.disposed = True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_latest_ts", "expected_vn_iso", "expected_age_hours"),
    [
        # SQLite ISO string with trailing 'Z' (00:00Z == 07:00+07:00 -> 3.0h before 10:00+07:00)
        ("2026-12-27T00:00:00Z", "2026-12-27T07:00:00+07:00", 3.0),
        # SQLite naive ISO string (00:00 UTC == 07:00+07:00 -> 3.0h before 10:00+07:00)
        ("2026-12-27 00:00:00", "2026-12-27T07:00:00+07:00", 3.0),
        # Naive UTC datetime object (00:00 UTC == 07:00+07:00 -> 3.0h before 10:00+07:00)
        (datetime(2026, 12, 27, 0, 0, 0), "2026-12-27T07:00:00+07:00", 3.0),
        # Aware UTC datetime object
        (datetime(2026, 12, 27, 0, 0, 0, tzinfo=UTC), "2026-12-27T07:00:00+07:00", 3.0),
        # Aware VN datetime object (already UTC+7)
        (datetime(2026, 12, 27, 7, 0, 0, tzinfo=VN_TZ), "2026-12-27T07:00:00+07:00", 3.0),
    ],
)
async def test_m04_check_staleness_async_handles_sqlite_strings_and_naive_utc(
    monkeypatch: pytest.MonkeyPatch,
    raw_latest_ts: object,
    expected_vn_iso: str,
    expected_age_hours: float,
) -> None:
    """SQLite ISO strings and naive UTC datetimes convert to VN time without drift or crash."""
    fake_engine = _FakeEngine(raw_latest_ts)
    monkeypatch.setattr(import_task, "datetime", _FrozenDateTime)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _url: fake_engine)

    result = await import_task._check_staleness_async("sqlite+aiosqlite:///:memory:", 25)

    assert fake_engine.disposed is True
    assert result["last_successful_import_at"] == expected_vn_iso
    assert result["snapshot_age_hours"] == expected_age_hours
    assert result["is_stale"] is False
    assert result["status"] == "fresh"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_latest_ts", "threshold_hours", "expected_stale", "expected_status"),
    [
        # Exactly 25.0h old (2026-12-26 02:00:00Z == 09:00+07:00) -> NOT stale (> threshold)
        ("2026-12-26T02:00:00Z", 25, False, "fresh"),
        # 26.0h old (2026-12-26 01:00:00 naive UTC == 08:00+07:00) -> STALE
        ("2026-12-26 01:00:00", 25, True, "stale"),
        # 26.0h old naive UTC datetime -> STALE
        (datetime(2026, 12, 26, 1, 0, 0), 25, True, "stale"),
    ],
)
async def test_m04_check_staleness_async_threshold_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    raw_latest_ts: object,
    threshold_hours: int,
    expected_stale: bool,
    expected_status: str,
) -> None:
    """Staleness threshold comparison is strictly > threshold_hours without +7h shift."""
    fake_engine = _FakeEngine(raw_latest_ts)
    monkeypatch.setattr(import_task, "datetime", _FrozenDateTime)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _url: fake_engine)

    result = await import_task._check_staleness_async(
        "sqlite+aiosqlite:///:memory:", threshold_hours
    )

    assert fake_engine.disposed is True
    assert result["is_stale"] is expected_stale
    assert result["status"] == expected_status


@pytest.mark.asyncio
async def test_m04_check_staleness_async_empty_table_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No non-rejected import batches fails closed with is_stale=True."""
    fake_engine = _FakeEngine(None)
    monkeypatch.setattr(import_task, "datetime", _FrozenDateTime)
    monkeypatch.setattr(import_task, "create_async_engine", lambda _url: fake_engine)

    result = await import_task._check_staleness_async("sqlite+aiosqlite:///:memory:", 25)

    assert fake_engine.disposed is True
    assert result["last_successful_import_at"] is None
    assert result["snapshot_age_hours"] is None
    assert result["is_stale"] is True
    assert result["status"] == "stale"
