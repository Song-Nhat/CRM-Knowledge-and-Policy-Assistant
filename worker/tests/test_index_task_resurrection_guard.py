"""Regression tests for C-01: scheduled activation & supersession resurrection guard.

Verifies via real SQL execution (in-memory SQLite executing the exact SQL statements from
``_activate_scheduled_policies``) that withdrawn, quarantined, and tombstoned rows in
``passages`` and ``critical_fields`` are NEVER mutated during scheduled activation or
policy supersession, while eligible rows transition cleanly.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from src.tasks import index_task

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
VN_NOW = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)
EFFECTIVE_DUE_ISO = datetime(2026, 12, 28, 8, 0, tzinfo=VN_TZ).isoformat()


class _SQLiteResultAdapter:
    """Minimal SQLAlchemy Result shim over a real sqlite3.Cursor."""

    def __init__(self, rows: list[dict[str, Any]], rowcount: int) -> None:
        self._rows = rows
        self.rowcount = rowcount
        self._mode = "rows"

    def mappings(self) -> _SQLiteResultAdapter:
        self._mode = "mappings"
        return self

    def scalars(self) -> _SQLiteResultAdapter:
        self._mode = "scalars"
        return self

    def all(self) -> list[Any]:
        if self._mode == "scalars":
            return [next(iter(row.values())) for row in self._rows if row]
        return list(self._rows)


class _SQLiteAsyncConnection:
    """Async connection adapter executing index_task SQL statements against real SQLite tables."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    async def execute(
        self,
        statement: object,
        parameters: dict[str, object] | None = None,
    ) -> _SQLiteResultAdapter:
        sql = str(statement).replace("FOR UPDATE OF pv", "")
        params: dict[str, object] = {}
        for key, value in (parameters or {}).items():
            params[key] = value.isoformat() if isinstance(value, datetime) else value

        cursor = self._conn.execute(sql, params)
        rows: list[dict[str, Any]] = []
        if cursor.description:
            col_names = [col[0] for col in cursor.description]
            rows = [dict(zip(col_names, raw_row, strict=True)) for raw_row in cursor.fetchall()]
        return _SQLiteResultAdapter(rows=rows, rowcount=cursor.rowcount)


class _SQLiteAsyncEngine:
    """Async engine wrapper over an in-memory sqlite3.Connection."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    async def __aenter__(self) -> _SQLiteAsyncConnection:
        return _SQLiteAsyncConnection(self._conn)

    async def __aexit__(self, *args: object) -> None:
        _ = args
        self._conn.commit()

    def begin(self) -> _SQLiteAsyncEngine:
        return self

    async def dispose(self) -> None:
        return None


def _create_resurrection_test_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.create_function("now", 0, lambda: VN_NOW.isoformat())
    conn.executescript(
        """
        CREATE TABLE document_versions (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            supersedes_version_id TEXT,
            updated_at TEXT
        );

        CREATE TABLE policy_versions (
            id TEXT PRIMARY KEY,
            document_version_id TEXT NOT NULL,
            policy_id TEXT NOT NULL,
            status TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            supersedes_version_id TEXT,
            updated_at TEXT
        );

        CREATE TABLE passages (
            id TEXT PRIMARY KEY,
            document_version_id TEXT NOT NULL,
            status TEXT NOT NULL,
            is_tombstoned BOOLEAN NOT NULL DEFAULT 0,
            updated_at TEXT
        );

        CREATE TABLE critical_fields (
            id TEXT PRIMARY KEY,
            policy_version_id TEXT NOT NULL,
            status TEXT NOT NULL,
            is_tombstoned BOOLEAN NOT NULL DEFAULT 0,
            updated_at TEXT
        );

        CREATE TABLE answer_citations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            answer_package_id TEXT NOT NULL,
            document_version_id TEXT,
            policy_version_id TEXT
        );

        CREATE TABLE answer_packages (
            id TEXT PRIMARY KEY,
            is_stale BOOLEAN NOT NULL DEFAULT 0,
            updated_at TEXT
        );

        CREATE TABLE policy_lifecycle_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_version_id TEXT NOT NULL,
            from_status TEXT NOT NULL,
            to_status TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            reason TEXT NOT NULL
        );

        CREATE TABLE change_impact_reports (
            id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            policy_version_id TEXT NOT NULL,
            document_version_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            stale_answers_marked INTEGER NOT NULL,
            active_view_refresh_interval_seconds INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    return conn


def _freeze_vn_now(monkeypatch: pytest.MonkeyPatch, conn: sqlite3.Connection) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            assert tz == VN_TZ
            return VN_NOW

    monkeypatch.setattr(index_task, "datetime", FrozenDateTime)
    monkeypatch.setattr(index_task, "create_async_engine", lambda _: _SQLiteAsyncEngine(conn))


def _fetch_status_map(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int]]:
    rows = conn.execute(f"SELECT id, status, is_tombstoned FROM {table}").fetchall()
    return {str(row[0]): (str(row[1]), int(row[2])) for row in rows}


@pytest.mark.asyncio
async def test_scheduled_activation_preserves_withdrawn_quarantined_and_tombstoned_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-01 activation: only non-tombstoned scheduled rows become effective."""
    conn = _create_resurrection_test_db()
    try:
        conn.execute(
            "INSERT INTO document_versions (id, status, supersedes_version_id) VALUES (?, ?, ?)",
            ("DVER-V2", "scheduled", None),
        )
        conn.execute(
            """
            INSERT INTO policy_versions
                (id, document_version_id, policy_id, status, effective_from, supersedes_version_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("PVER-V2", "DVER-V2", "POL-001", "scheduled", EFFECTIVE_DUE_ISO, None),
        )
        conn.executemany(
            """
            INSERT INTO passages (id, document_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("PAS-SCHED-OK", "DVER-V2", "scheduled", 0),
                ("PAS-WITHDRAWN", "DVER-V2", "withdrawn", 0),
                ("PAS-QUARANTINED", "DVER-V2", "quarantined", 0),
                ("PAS-TOMBSTONED", "DVER-V2", "scheduled", 1),
                ("PAS-DRAFT", "DVER-V2", "draft", 0),
            ],
        )
        conn.executemany(
            """
            INSERT INTO critical_fields (id, policy_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("CF-SCHED-OK", "PVER-V2", "scheduled", 0),
                ("CF-WITHDRAWN", "PVER-V2", "withdrawn", 0),
                ("CF-QUARANTINED", "PVER-V2", "quarantined", 0),
                ("CF-TOMBSTONED", "PVER-V2", "scheduled", 1),
                ("CF-DRAFT", "PVER-V2", "draft", 0),
            ],
        )
        conn.commit()
        _freeze_vn_now(monkeypatch, conn)

        result = await index_task._activate_scheduled_policies("postgresql+asyncpg://unit-test")

        assert result["activated_count"] == 1
        assert _fetch_status_map(conn, "passages") == {
            "PAS-SCHED-OK": ("effective", 0),
            "PAS-WITHDRAWN": ("withdrawn", 0),
            "PAS-QUARANTINED": ("quarantined", 0),
            "PAS-TOMBSTONED": ("scheduled", 1),
            "PAS-DRAFT": ("draft", 0),
        }
        assert _fetch_status_map(conn, "critical_fields") == {
            "CF-SCHED-OK": ("effective", 0),
            "CF-WITHDRAWN": ("withdrawn", 0),
            "CF-QUARANTINED": ("quarantined", 0),
            "CF-TOMBSTONED": ("scheduled", 1),
            "CF-DRAFT": ("draft", 0),
        }
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_supersession_preserves_withdrawn_quarantined_and_tombstoned_prior_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-01 supersession: only non-tombstoned effective prior rows become superseded."""
    conn = _create_resurrection_test_db()
    try:
        conn.executemany(
            "INSERT INTO document_versions (id, status, supersedes_version_id) VALUES (?, ?, ?)",
            [
                ("DVER-V1", "effective", None),
                ("DVER-V2", "scheduled", "DVER-V1"),
            ],
        )
        conn.executemany(
            """
            INSERT INTO policy_versions
                (id, document_version_id, policy_id, status, effective_from, supersedes_version_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                ("PVER-V1", "DVER-V1", "POL-001", "effective", EFFECTIVE_DUE_ISO, None),
                ("PVER-V2", "DVER-V2", "POL-001", "scheduled", EFFECTIVE_DUE_ISO, "PVER-V1"),
            ],
        )
        conn.executemany(
            """
            INSERT INTO passages (id, document_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("PAS-V1-EFF-OK", "DVER-V1", "effective", 0),
                ("PAS-V1-WITHDRAWN", "DVER-V1", "withdrawn", 0),
                ("PAS-V1-QUARANTINED", "DVER-V1", "quarantined", 0),
                ("PAS-V1-TOMBSTONED", "DVER-V1", "effective", 1),
                ("PAS-V2-SCHED-OK", "DVER-V2", "scheduled", 0),
            ],
        )
        conn.executemany(
            """
            INSERT INTO critical_fields (id, policy_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("CF-V1-EFF-OK", "PVER-V1", "effective", 0),
                ("CF-V1-WITHDRAWN", "PVER-V1", "withdrawn", 0),
                ("CF-V1-QUARANTINED", "PVER-V1", "quarantined", 0),
                ("CF-V1-TOMBSTONED", "PVER-V1", "effective", 1),
                ("CF-V2-SCHED-OK", "PVER-V2", "scheduled", 0),
            ],
        )
        conn.commit()
        _freeze_vn_now(monkeypatch, conn)

        result = await index_task._activate_scheduled_policies("postgresql+asyncpg://unit-test")

        assert result["activated_count"] == 1
        pv_statuses = dict(conn.execute("SELECT id, status FROM policy_versions").fetchall())
        assert pv_statuses == {"PVER-V1": "superseded", "PVER-V2": "effective"}

        assert _fetch_status_map(conn, "passages") == {
            "PAS-V1-EFF-OK": ("superseded", 0),
            "PAS-V1-WITHDRAWN": ("withdrawn", 0),
            "PAS-V1-QUARANTINED": ("quarantined", 0),
            "PAS-V1-TOMBSTONED": ("effective", 1),
            "PAS-V2-SCHED-OK": ("effective", 0),
        }
        assert _fetch_status_map(conn, "critical_fields") == {
            "CF-V1-EFF-OK": ("superseded", 0),
            "CF-V1-WITHDRAWN": ("withdrawn", 0),
            "CF-V1-QUARANTINED": ("quarantined", 0),
            "CF-V1-TOMBSTONED": ("effective", 1),
            "CF-V2-SCHED-OK": ("effective", 0),
        }
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_activation_with_zero_eligible_scheduled_rows_completes_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Edge case: scheduled version with only withdrawn/quarantined/tombstoned rows mutates none."""
    conn = _create_resurrection_test_db()
    try:
        conn.execute(
            "INSERT INTO document_versions (id, status, supersedes_version_id) VALUES (?, ?, ?)",
            ("DVER-EMPTY", "scheduled", None),
        )
        conn.execute(
            """
            INSERT INTO policy_versions
                (id, document_version_id, policy_id, status, effective_from, supersedes_version_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("PVER-EMPTY", "DVER-EMPTY", "POL-002", "scheduled", EFFECTIVE_DUE_ISO, None),
        )
        conn.executemany(
            """
            INSERT INTO passages (id, document_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("PAS-W", "DVER-EMPTY", "withdrawn", 0),
                ("PAS-Q", "DVER-EMPTY", "quarantined", 0),
                ("PAS-T", "DVER-EMPTY", "scheduled", 1),
            ],
        )
        conn.executemany(
            """
            INSERT INTO critical_fields (id, policy_version_id, status, is_tombstoned)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("CF-W", "PVER-EMPTY", "withdrawn", 0),
                ("CF-Q", "PVER-EMPTY", "quarantined", 0),
                ("CF-T", "PVER-EMPTY", "scheduled", 1),
            ],
        )
        conn.commit()
        _freeze_vn_now(monkeypatch, conn)

        result = await index_task._activate_scheduled_policies("postgresql+asyncpg://unit-test")

        assert result["activated_count"] == 1
        assert _fetch_status_map(conn, "passages") == {
            "PAS-W": ("withdrawn", 0),
            "PAS-Q": ("quarantined", 0),
            "PAS-T": ("scheduled", 1),
        }
        assert _fetch_status_map(conn, "critical_fields") == {
            "CF-W": ("withdrawn", 0),
            "CF-Q": ("quarantined", 0),
            "CF-T": ("scheduled", 1),
        }
    finally:
        conn.close()
