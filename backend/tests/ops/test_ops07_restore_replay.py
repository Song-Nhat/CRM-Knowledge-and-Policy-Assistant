"""Tests for OPS 07 DR backup, restore & fail-closed post-restore replay gate."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import src.modules.audit.dr_restore as dr_restore_module
from src.config import settings
from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.audit.dr_restore import (
    ProtectionLedger,
    _compute_ledger_sha256,
    capture_protection_ledger,
    replay_protection_ledger,
    verify_ledger_integrity,
)
from src.modules.identity.models import User
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.knowledge.retrieval.cache import PermissionScopedRetrievalCache
from src.modules.knowledge.schemas import PassageSummary
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.shared import auth as auth_module
from src.shared.auth import (
    AuthenticatedUser,
    create_access_token,
    reset_revoked_tokens,
    verify_access_token,
)
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus, UserRole

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from scripts import ops07_backup_restore_replay as ops07_cli  # noqa: E402

_TABLES: list[Any] = [
    Document.__table__,
    DocumentVersion.__table__,
    Policy.__table__,
    PolicyVersion.__table__,
    Passage.__table__,
    CriticalField.__table__,
    User.__table__,
    AnswerPackageRecord.__table__,
    AnswerCitationRecord.__table__,
]


class _AsyncSessionAdapter:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    def add_all(self, entities: list[Any]) -> None:
        self.session.add_all(entities)

    async def commit(self) -> None:
        self.session.commit()


def _seed_db(db_path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        Base.metadata.create_all(engine, tables=_TABLES)
        now = datetime.now(UTC)
        eff = PolicyLifecycleStatus.EFFECTIVE.value
        with Session(engine) as session:
            session.add_all(
                [
                    Document(
                        id="DOC-1",
                        title="Policy 1",
                        policy_family="commercial_quoting_approval",
                        authority_tier="policy",
                        owner="P2",
                        source_ref="doc1.md",
                    ),
                    Document(
                        id="DOC-2",
                        title="Policy 2",
                        policy_family="service_warranty_routing",
                        authority_tier="policy",
                        owner="P2",
                        source_ref="doc2.md",
                    ),
                    DocumentVersion(
                        id="DV-1",
                        document_id="DOC-1",
                        approver="P1",
                        recorded_at=now - timedelta(hours=4),
                        effective_from=now - timedelta(hours=3),
                        status=eff,
                    ),
                    DocumentVersion(
                        id="DV-2",
                        document_id="DOC-2",
                        approver="P1",
                        recorded_at=now - timedelta(hours=4),
                        effective_from=now - timedelta(hours=3),
                        status=eff,
                    ),
                    Policy(id="POL-1", title="P1", policy_family="commercial_quoting_approval"),
                    Policy(id="POL-2", title="P2", policy_family="service_warranty_routing"),
                    PolicyVersion(
                        id="PV-1",
                        policy_id="POL-1",
                        document_version_id="DV-1",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        effective_from=now - timedelta(hours=3),
                        recorded_at=now - timedelta(hours=4),
                        owner="P2",
                        approver="P1",
                    ),
                    PolicyVersion(
                        id="PV-2",
                        policy_id="POL-2",
                        document_version_id="DV-2",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        effective_from=now - timedelta(hours=3),
                        recorded_at=now - timedelta(hours=4),
                        owner="P2",
                        approver="P1",
                    ),
                    Passage(
                        id="PSG-1",
                        document_id="DOC-1",
                        document_version_id="DV-1",
                        title="Clause 1",
                        content="Discount limit 10%.",
                        source_ref="doc1.md",
                        page_number=1,
                        clause_ref="1.1",
                        language="vi",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    Passage(
                        id="PSG-2",
                        document_id="DOC-2",
                        document_version_id="DV-2",
                        title="Clause 2",
                        content="Tombstoned passage.",
                        source_ref="doc2.md",
                        page_number=2,
                        clause_ref="2.1",
                        language="vi",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    Passage(
                        id="PSG-STAY",
                        document_id="DOC-2",
                        document_version_id="DV-2",
                        title="Clause Stay",
                        content="Remains effective.",
                        source_ref="doc2.md",
                        page_number=3,
                        clause_ref="2.2",
                        language="vi",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    CriticalField(
                        id="CF-1",
                        policy_id="POL-1",
                        policy_version_id="PV-1",
                        document_version_id="DV-1",
                        field_name="discount_cap",
                        field_type="number",
                        operator="<=",
                        value="10",
                        unit="%",
                        approval_role="policy_owner",
                        source_clause="1.1",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    CriticalField(
                        id="CF-2",
                        policy_id="POL-2",
                        policy_version_id="PV-2",
                        document_version_id="DV-2",
                        field_name="warranty_days",
                        field_type="duration",
                        operator="<=",
                        value="30",
                        unit="days",
                        approval_role="policy_owner",
                        source_clause="2.1",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    User(
                        id="USR-REVOKED",
                        email="revoked@songnhat.vn",
                        full_name="Revoked User",
                        is_active=True,
                    ),
                    User(
                        id="USR-ACTIVE",
                        email="active@songnhat.vn",
                        full_name="Active User",
                        is_active=True,
                    ),
                    AnswerPackageRecord(
                        id="ANS-CITING-PV",
                        task_id="T-1",
                        user_id="USR-ACTIVE",
                        original_question="Q1",
                        governing_date=date(2026, 12, 13),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="G1",
                        is_stale=False,
                    ),
                    AnswerPackageRecord(
                        id="ANS-CITING-PSG",
                        task_id="T-2",
                        user_id="USR-ACTIVE",
                        original_question="Q2",
                        governing_date=date(2026, 12, 13),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="G2",
                        is_stale=False,
                    ),
                    AnswerPackageRecord(
                        id="ANS-UNAFFECTED",
                        task_id="T-3",
                        user_id="USR-ACTIVE",
                        original_question="Q3",
                        governing_date=date(2026, 12, 13),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="G3",
                        is_stale=False,
                    ),
                    AnswerCitationRecord(
                        answer_package_id="ANS-CITING-PV",
                        passage_id="PSG-1",
                        document_version_id="DV-1",
                        policy_version_id="PV-1",
                        page_number=1,
                        clause_ref="1.1",
                    ),
                    AnswerCitationRecord(
                        answer_package_id="ANS-CITING-PSG",
                        passage_id="PSG-2",
                        document_version_id="DV-2",
                        policy_version_id="PV-2",
                        page_number=2,
                        clause_ref="2.1",
                    ),
                    AnswerCitationRecord(
                        answer_package_id="ANS-UNAFFECTED",
                        passage_id="PSG-STAY",
                        document_version_id="DV-2",
                        policy_version_id="PV-2",
                        page_number=3,
                        clause_ref="2.2",
                    ),
                ]
            )
            session.commit()
    finally:
        engine.dispose()


async def _mutate_and_capture_ledger(db_path: Path) -> Any:
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
            pv1 = session.get(PolicyVersion, "PV-1")
            dv1 = session.get(DocumentVersion, "DV-1")
            psg2 = session.get(Passage, "PSG-2")
            cf2 = session.get(CriticalField, "CF-2")
            usr = session.get(User, "USR-REVOKED")
            assert pv1 and dv1 and psg2 and cf2 and usr
            pv1.status = withdrawn
            dv1.status = withdrawn
            psg2.is_tombstoned = True
            cf2.is_tombstoned = True
            usr.is_active = False
            session.commit()
            return await capture_protection_ledger(_AsyncSessionAdapter(session))  # type: ignore[arg-type]
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_backup_restore_replay_prevents_resurrection_and_marks_stale(tmp_path: Path) -> None:
    db_path = tmp_path / "live.sqlite3"
    backup_path = tmp_path / "backup_before_withdrawal.sqlite3"
    _seed_db(db_path)
    shutil.copy2(db_path, backup_path)

    ledger = await _mutate_and_capture_ledger(db_path)
    assert verify_ledger_integrity(ledger) is True
    assert ledger.withdrawn_policy_version_ids == ["PV-1"]
    assert ledger.withdrawn_document_version_ids == ["DV-1"]
    assert ledger.tombstoned_passage_ids == ["PSG-2"]
    assert ledger.tombstoned_critical_field_ids == ["CF-2"]
    assert ledger.revoked_user_ids == ["USR-REVOKED"]

    # Restore pre-withdrawal backup (rows resurrect in DB before replay).
    shutil.copy2(backup_path, db_path)

    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            pv1_pre = session.get(PolicyVersion, "PV-1")
            psg2_pre = session.get(Passage, "PSG-2")
            usr_pre = session.get(User, "USR-REVOKED")
            assert pv1_pre and pv1_pre.status == PolicyLifecycleStatus.EFFECTIVE.value
            assert psg2_pre and psg2_pre.is_tombstoned is False
            assert usr_pre and usr_pre.is_active is True

            report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                allow_no_redis=True,
            )

            assert report.gate_passed is True
            assert report.access_unlocked is True
            assert report.reapplied_policy_versions == 1
            assert report.reapplied_document_versions == 1
            assert report.reapplied_passages == 2
            assert report.reapplied_critical_fields == 2
            assert report.reapplied_revoked_users == 1
            assert report.marked_stale_answers == 2
            assert report.resurrected_withdrawn_count == 0
            assert report.resurrected_tombstone_count == 0
            assert report.resurrected_revoked_users_count == 0
            assert report.unmarked_stale_answers_count == 0

            withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
            pv1 = session.get(PolicyVersion, "PV-1")
            dv1 = session.get(DocumentVersion, "DV-1")
            psg1 = session.get(Passage, "PSG-1")
            cf1 = session.get(CriticalField, "CF-1")
            psg2 = session.get(Passage, "PSG-2")
            cf2 = session.get(CriticalField, "CF-2")
            usr_revoked = session.get(User, "USR-REVOKED")
            usr_active = session.get(User, "USR-ACTIVE")
            assert pv1 and pv1.status == withdrawn
            assert dv1 and dv1.status == withdrawn
            assert psg1 and psg1.status == withdrawn
            assert cf1 and cf1.status == withdrawn
            assert psg2 and psg2.is_tombstoned is True and psg2.status == withdrawn
            assert cf2 and cf2.is_tombstoned is True and cf2.status == withdrawn
            assert usr_revoked and usr_revoked.is_active is False
            assert usr_active and usr_active.is_active is True

            ans_pv = session.get(AnswerPackageRecord, "ANS-CITING-PV")
            ans_psg = session.get(AnswerPackageRecord, "ANS-CITING-PSG")
            ans_ok = session.get(AnswerPackageRecord, "ANS-UNAFFECTED")
            assert ans_pv and ans_pv.is_stale is True and ans_pv.status == AnswerStatus.STALE.value
            assert (
                ans_psg
                and ans_psg.is_stale is True
                and ans_psg.status == AnswerStatus.STALE.value
            )
            assert (
                ans_ok
                and ans_ok.is_stale is False
                and ans_ok.status == AnswerStatus.ANSWERED.value
            )
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_tampered_ledger_sha256_fails_closed(tmp_path: Path) -> None:
    db_path = tmp_path / "tamper.sqlite3"
    _seed_db(db_path)
    ledger = await _mutate_and_capture_ledger(db_path)
    tampered = ledger.model_copy(update={"withdrawn_policy_version_ids": []})
    assert verify_ledger_integrity(tampered) is False

    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            with pytest.raises(ValueError, match="SHA-256"):
                await replay_protection_ledger(
                    _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                    tampered,
                )
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_redis_stub_epoch_bumped_on_replay_sync_and_async(tmp_path: Path) -> None:
    db_path = tmp_path / "redis.sqlite3"
    _seed_db(db_path)
    ledger = await _mutate_and_capture_ledger(db_path)

    class _SyncRedisStub:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.kv: dict[str, str] = {}
            self.ttls: dict[str, int | None] = {}
            self.zsets: dict[str, dict[str, float]] = {
                "ckpa:iam:active_sessions": {
                    "USR-REVOKED::jti-sync-1": 9999999999.0,
                    "USR-ACTIVE::jti-keep": 9999999999.0,
                }
            }

        def set(self, key: str, value: str, ex: int | None = None) -> bool:
            self.kv[key] = str(value)
            self.ttls[key] = ex
            return True

        def zrange(self, key: str, start: int, end: int) -> list[str]:
            _ = (start, end)
            return list(self.zsets.get(key, {}).keys())

        def zrem(self, key: str, *members: str) -> int:
            bucket = self.zsets.setdefault(key, {})
            removed = 0
            for member in members:
                if member in bucket:
                    del bucket[member]
                    removed += 1
            return removed

        def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    class _AsyncRedisStub:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.kv: dict[str, str] = {}
            self.ttls: dict[str, int | None] = {}
            self.zsets: dict[str, dict[str, float]] = {
                "ckpa:iam:active_sessions": {
                    "USR-REVOKED::jti-async-1": 9999999999.0,
                    "USR-ACTIVE::jti-keep": 9999999999.0,
                }
            }

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            self.kv[key] = str(value)
            self.ttls[key] = ex
            return True

        async def zrange(self, key: str, start: int, end: int) -> list[str]:
            _ = (start, end)
            return list(self.zsets.get(key, {}).keys())

        async def zrem(self, key: str, *members: str) -> int:
            bucket = self.zsets.setdefault(key, {})
            removed = 0
            for member in members:
                if member in bucket:
                    del bucket[member]
                    removed += 1
            return removed

        async def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    sync_redis = _SyncRedisStub()
    async_redis = _AsyncRedisStub()

    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            adapter = _AsyncSessionAdapter(session)
            report1 = await replay_protection_ledger(
                adapter, ledger, redis_client=sync_redis  # type: ignore[arg-type]
            )
            assert report1.cache_epoch_bumped is True
            assert report1.gate_passed is True
            assert sync_redis.counts["ckpa:retrieval_cache:epoch"] == 1
            assert "ckpa:withdrawn:pv:PV-1" in sync_redis.kv
            assert "ckpa:withdrawn:dv:DV-1" in sync_redis.kv
            assert "ckpa:iam:user_revoked_after:USR-REVOKED" in sync_redis.kv
            assert (
                sync_redis.ttls["ckpa:iam:user_revoked_after:USR-REVOKED"] or 0
            ) >= settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60
            assert set(sync_redis.zsets["ckpa:iam:active_sessions"].keys()) == {
                "USR-ACTIVE::jti-keep"
            }

            report2 = await replay_protection_ledger(
                adapter, ledger, redis_client=async_redis  # type: ignore[arg-type]
            )
            assert report2.cache_epoch_bumped is True
            assert report2.gate_passed is True
            assert async_redis.counts["ckpa:retrieval_cache:epoch"] == 1
            assert "ckpa:withdrawn:pv:PV-1" in async_redis.kv
            assert "ckpa:withdrawn:dv:DV-1" in async_redis.kv
            assert "ckpa:iam:user_revoked_after:USR-REVOKED" in async_redis.kv
            assert set(async_redis.zsets["ckpa:iam:active_sessions"].keys()) == {
                "USR-ACTIVE::jti-keep"
            }
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_rpo_over_24h_fails_gate_and_keeps_access_locked(tmp_path: Path) -> None:
    db_path = tmp_path / "rpo.sqlite3"
    _seed_db(db_path)
    ledger = await _mutate_and_capture_ledger(db_path)

    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                allow_no_redis=True,
                rpo_hours=24.5,
            )
            assert report.rpo_met is False
            assert report.gate_passed is False
            assert report.access_unlocked is False
    finally:
        engine.dispose()


def test_cli_drill_sqlite_runs_cleanly_to_tmp_path(tmp_path: Path) -> None:
    work_dir = tmp_path / "ops07_work"
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"

    exit_code = ops07_cli.main(
        [
            "--mode",
            "drill-sqlite",
            "--work-dir",
            str(work_dir),
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
        ]
    )

    assert exit_code == 0
    assert json_out.exists()
    assert md_out.exists()
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    report = payload["report"]
    assert report["gate_passed"] is True
    assert report["access_unlocked"] is True
    assert report["resurrected_withdrawn_count"] == 0
    assert report["resurrected_tombstone_count"] == 0
    assert report["resurrected_revoked_users_count"] == 0
    assert report["unmarked_stale_answers_count"] == 0
    assert report["marked_stale_answers"] >= 2
    assert "Gate Passed" in md_out.read_text(encoding="utf-8")


def test_postgres_subprocess_helpers_do_not_use_shell_and_move_password_to_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], bool, dict[str, str] | None]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> Any:
        calls.append((cmd, bool(kwargs.get("shell", False)), kwargs.get("env")))
        return None

    monkeypatch.setattr(ops07_cli.subprocess, "run", _fake_run)
    backup_file = tmp_path / "ckpa.dump"
    dsn = "postgresql+asyncpg://ckpa:secret%40pass@localhost:5432/ckpa"
    ops07_cli.run_pg_dump(dsn, backup_file)
    ops07_cli.run_pg_restore(dsn, backup_file)

    assert len(calls) == 2
    assert calls[0][0][0] == "pg_dump"
    assert calls[1][0][0] == "pg_restore"
    assert all(shell_flag is False for _, shell_flag, _ in calls)
    assert all("+asyncpg" not in arg for cmd, _, _ in calls for arg in cmd)
    for cmd, _, env in calls:
        assert all("secret" not in arg and "secret%40pass" not in arg for arg in cmd)
        assert any(arg == "postgresql://ckpa@localhost:5432/ckpa" for arg in cmd)
        assert env is not None
        assert env["PGPASSWORD"] == "secret@pass"


@pytest.mark.asyncio
async def test_run_postgres_restore_replay_bumps_redis_and_measures_replay_rto(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "pg_sim.sqlite3"
    backup_file = tmp_path / "pg_sim.dump"
    ledger_file = tmp_path / "ledger.json"
    _seed_db(db_path)
    backup_file.write_bytes(b"PGDMP")

    ledger = await _mutate_and_capture_ledger(db_path)
    ledger_file.write_text(ledger.model_dump_json(indent=2), encoding="utf-8")

    # Reset DB back to pre-withdrawal state so replay has real work to do.
    db_path.unlink()
    _seed_db(db_path)

    clock_now = 100.0

    class _FakeAsyncRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.kv: dict[str, str] = {}
            self.zsets: dict[str, dict[str, float]] = {}
            self.closed = False

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            _ = ex
            self.kv[key] = str(value)
            return True

        async def zrange(self, key: str, start: int, end: int) -> list[str]:
            _ = (start, end)
            return list(self.zsets.get(key, {}).keys())

        async def zrem(self, key: str, *members: str) -> int:
            bucket = self.zsets.setdefault(key, {})
            removed = 0
            for member in members:
                if member in bucket:
                    del bucket[member]
                    removed += 1
            return removed

        async def incr(self, key: str) -> int:
            nonlocal clock_now
            clock_now += 1.5
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def aclose(self) -> None:
            self.closed = True

    fake_redis = _FakeAsyncRedis()
    redis_urls_seen: list[str] = []

    def _fake_from_url(url: str, **kwargs: Any) -> _FakeAsyncRedis:
        redis_urls_seen.append(url)
        assert kwargs.get("socket_connect_timeout") == 5
        assert kwargs.get("socket_timeout") == 5
        return fake_redis

    class _FakeAsyncEngine:
        def __init__(self, sync_engine: Any) -> None:
            self.sync_engine = sync_engine

        async def dispose(self) -> None:
            self.sync_engine.dispose()

    class _SessionCtx:
        def __init__(self, sync_engine: Any) -> None:
            self._session = Session(sync_engine)

        async def __aenter__(self) -> _AsyncSessionAdapter:
            return _AsyncSessionAdapter(self._session)

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            self._session.close()

    sync_engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")

    def _fake_pg_restore(url: str, bkp: Path) -> None:
        nonlocal clock_now
        clock_now += 0.25

    monkeypatch.setattr(ops07_cli.aioredis, "from_url", _fake_from_url)
    monkeypatch.setattr(ops07_cli, "run_pg_restore", _fake_pg_restore)
    monkeypatch.setattr(
        ops07_cli,
        "create_async_engine",
        lambda url, **kwargs: _FakeAsyncEngine(sync_engine),
    )
    monkeypatch.setattr(
        ops07_cli,
        "async_sessionmaker",
        lambda engine, **kwargs: (lambda: _SessionCtx(engine.sync_engine)),
    )
    monkeypatch.setattr(ops07_cli.time, "monotonic", lambda: clock_now)

    _, report = await ops07_cli.run_postgres_restore_replay(
        database_url="postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa",
        backup_file=backup_file,
        ledger_file=ledger_file,
        redis_url="redis://localhost:6379/0",
    )

    assert redis_urls_seen == ["redis://localhost:6379/0"]
    assert fake_redis.counts["ckpa:retrieval_cache:epoch"] == 1
    assert "ckpa:withdrawn:pv:PV-1" in fake_redis.kv
    assert "ckpa:withdrawn:dv:DV-1" in fake_redis.kv
    assert "ckpa:iam:user_revoked_after:USR-REVOKED" in fake_redis.kv
    assert fake_redis.closed is True
    assert report.cache_epoch_bumped is True
    assert report.gate_passed is True
    assert report.access_unlocked is True
    # 101.75 (post-replay) - 100.0 (pre-restore) = 1.75s, proving replay duration is included.
    assert report.rto_elapsed_seconds == pytest.approx(1.75)


class _InMemoryRuntimeRedis:
    """In-memory Redis double supporting auth, retrieval cache, and DR replay commands."""

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.kv: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}
        self.sets: dict[str, set[str]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.fail_on = fail_on or set()
        self.closed = False

    def _maybe_fail(self, op: str) -> None:
        if op in self.fail_on:
            raise ConnectionError(f"Simulated Redis outage during {op}")

    def get(self, key: str) -> str | None:
        self._maybe_fail("get")
        return self.kv.get(key)

    def mget(self, keys: list[str]) -> list[str | None]:
        self._maybe_fail("mget")
        return [self.kv.get(k) for k in keys]

    def exists(self, key: str) -> int:
        self._maybe_fail("exists")
        return 1 if key in self.kv else 0

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self._maybe_fail("set")
        self.kv[key] = str(value)
        self.ttls[key] = ex
        return True

    def setex(self, key: str, ttl: int, value: str) -> bool:
        return self.set(key, value, ex=ttl)

    def incr(self, key: str) -> int:
        self._maybe_fail("incr")
        nxt = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(nxt)
        return nxt

    def sadd(self, key: str, *values: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(values)
        return len(bucket) - before

    def expire(self, _key: str, _ttl: int) -> bool:
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
            if key in self.sets:
                del self.sets[key]
                removed += 1
        return removed

    def zrange(self, key: str, start: int, end: int) -> list[bytes]:
        self._maybe_fail("zrange")
        _ = (start, end)
        return [m.encode("utf-8") for m in self.zsets.get(key, {}).keys()]

    def zrem(self, key: str, *members: str) -> int:
        self._maybe_fail("zrem")
        bucket = self.zsets.setdefault(key, {})
        removed = 0
        for member in members:
            if member in bucket:
                del bucket[member]
                removed += 1
        return removed

    def scan_iter(self, match: str | None = None, count: int = 200) -> list[str]:
        _ = count
        if not match or match == "*":
            return list(self.kv.keys())
        prefix = match.rstrip("*")
        return [k for k in self.kv if k.startswith(prefix)]

    def pipeline(self, transaction: bool = False) -> _InMemoryRuntimeRedis:
        _ = transaction
        return self

    def execute(self) -> list[object]:
        return []

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_sec_high02_redis_jwt_revocation_and_fail_closed_on_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "sec_high02.sqlite3"
    _seed_db(db_path)
    ledger = await _mutate_and_capture_ledger(db_path)

    runtime_redis = _InMemoryRuntimeRedis()
    reset_revoked_tokens()
    monkeypatch.setattr(auth_module, "get_iam_redis_client", lambda: runtime_redis)

    revoked_auth_user = AuthenticatedUser(
        user_id="USR-REVOKED",
        email="revoked@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        jti="jti-before-dr",
    )
    pre_dr_token = create_access_token(revoked_auth_user)
    assert verify_access_token(pre_dr_token).user_id == "USR-REVOKED"

    runtime_redis.zsets["ckpa:iam:active_sessions"] = {
        "USR-REVOKED::jti-before-dr": 9999999999.0,
        "USR-REVOKED": 9999999999.0,
        "USR-ACTIVE::jti-active": 9999999999.0,
    }

    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                redis_client=runtime_redis,
            )
            assert report.gate_passed is True
            assert report.access_unlocked is True

            rev_key = "ckpa:iam:user_revoked_after:USR-REVOKED"
            assert rev_key in runtime_redis.kv
            assert int(runtime_redis.kv[rev_key]) > 0
            assert (runtime_redis.ttls[rev_key] or 0) >= (
                settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60
            )
            assert set(runtime_redis.zsets["ckpa:iam:active_sessions"].keys()) == {
                "USR-ACTIVE::jti-active"
            }

            with pytest.raises(HTTPException) as exc_info:
                verify_access_token(pre_dr_token)
            assert exc_info.value.status_code == 401

            # Fail closed if Redis user revocation or active_sessions cleanup fails.
            failing_redis = _InMemoryRuntimeRedis(fail_on={"zrem"})
            failed_report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                redis_client=failing_redis,
            )
            assert failed_report.gate_passed is False
            assert failed_report.access_unlocked is False
    finally:
        reset_revoked_tokens()
        engine.dispose()


@pytest.mark.asyncio
async def test_sec_med01_fail_closed_without_redis_and_withdrawal_tombstones(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "sec_med01.sqlite3"
    backup_file = tmp_path / "sec_med01.dump"
    ledger_file = tmp_path / "sec_med01_ledger.json"
    _seed_db(db_path)
    backup_file.write_bytes(b"PGDMP")

    ledger = await _mutate_and_capture_ledger(db_path)
    ledger_file.write_text(ledger.model_dump_json(indent=2), encoding="utf-8")

    # 1. replay_protection_ledger with redis_client=None and allow_no_redis=False fails closed.
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            locked_report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                redis_client=None,
            )
            assert locked_report.cache_epoch_bumped is False
            assert locked_report.gate_passed is False
            assert locked_report.access_unlocked is False
    finally:
        engine.dispose()

    # 2. --mode postgres requires non-empty --redis-url and fails closed if missing/unreachable.
    with pytest.raises(ValueError, match="redis"):
        await ops07_cli.run_postgres_restore_replay(
            database_url="postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa",
            backup_file=backup_file,
            ledger_file=ledger_file,
            redis_url="",
        )

    cli_missing_redis = ops07_cli.main(
        [
            "--mode",
            "postgres",
            "--database-url",
            "postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa",
            "--backup-file",
            str(backup_file),
            "--ledger-file",
            str(ledger_file),
            "--redis-url",
            "   ",
        ]
    )
    assert cli_missing_redis == 1

    # Unreachable Redis during postgres replay fails closed (gate_passed=False, exit 1).
    failing_redis = _InMemoryRuntimeRedis(fail_on={"set", "incr", "zrange"})

    class _FakeAsyncEngine:
        def __init__(self, sync_engine: Any) -> None:
            self.sync_engine = sync_engine

        async def dispose(self) -> None:
            self.sync_engine.dispose()

    class _SessionCtx:
        def __init__(self, sync_engine: Any) -> None:
            self._session = Session(sync_engine)

        async def __aenter__(self) -> _AsyncSessionAdapter:
            return _AsyncSessionAdapter(self._session)

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            self._session.close()

    sync_engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    monkeypatch.setattr(ops07_cli.aioredis, "from_url", lambda url, **kwargs: failing_redis)
    monkeypatch.setattr(ops07_cli, "run_pg_restore", lambda url, bkp: None)
    monkeypatch.setattr(
        ops07_cli, "create_async_engine", lambda url, **kwargs: _FakeAsyncEngine(sync_engine)
    )
    monkeypatch.setattr(
        ops07_cli,
        "async_sessionmaker",
        lambda eng, **kwargs: (lambda: _SessionCtx(eng.sync_engine)),
    )

    _, unreachable_report = await ops07_cli.run_postgres_restore_replay(
        database_url="postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa",
        backup_file=backup_file,
        ledger_file=ledger_file,
        redis_url="redis://127.0.0.1:59999/0",
    )
    assert unreachable_report.gate_passed is False
    assert unreachable_report.access_unlocked is False
    assert unreachable_report.cache_epoch_bumped is False
    assert failing_redis.closed is True

    # 3. Replay tombstones invalidate PermissionScopedRetrievalCache hits immediately.
    live_redis = _InMemoryRuntimeRedis()
    cache = PermissionScopedRetrievalCache(redis_client=live_redis, use_redis=True)
    user = AuthenticatedUser(
        user_id="USR-ACTIVE",
        email="active@songnhat.vn",
        roles=frozenset({UserRole.READER}),
        allowed_audiences=frozenset({"reader"}),
    )
    spec = HybridQuerySpec(query="discount limit")
    cached_passage = PassageSummary(
        passage_id="PSG-1",
        document_id="DOC-1",
        document_version_id="DV-1",
        title="Clause 1",
        content="Discount limit 10%.",
        source_ref="doc1.md",
        page_number=1,
        clause_ref="1.1",
        language="vi",
        scope="company:SN",
        audience=["reader"],
        status=PolicyLifecycleStatus.EFFECTIVE,
        has_essential_attachments=True,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
        effective_to=None,
    )
    cache.put(user, spec, [cached_passage])
    assert cache.get(user, spec) is not None

    engine2 = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine2) as session:
            ok_report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                redis_client=live_redis,
            )
            assert ok_report.gate_passed is True
            assert "ckpa:withdrawn:pv:PV-1" in live_redis.kv
            assert "ckpa:withdrawn:dv:DV-1" in live_redis.kv
            assert live_redis.kv["ckpa:retrieval_cache:epoch"] == "1"
            assert cache.get(user, spec) is None
    finally:
        engine2.dispose()


@pytest.mark.asyncio
async def test_rev07_individual_withdrawn_rows_and_legacy_ledger_compat(tmp_path: Path) -> None:
    db_path = tmp_path / "rev07.sqlite3"
    backup_path = tmp_path / "rev07_backup.sqlite3"
    _seed_db(db_path)
    shutil.copy2(db_path, backup_path)

    withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
    eff = PolicyLifecycleStatus.EFFECTIVE.value

    # Withdraw PSG-2 and CF-2 individually while parent DV-2 and PV-2 remain effective.
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            psg2 = session.get(Passage, "PSG-2")
            cf2 = session.get(CriticalField, "CF-2")
            assert psg2 and cf2
            psg2.status = withdrawn
            psg2.is_tombstoned = False
            cf2.status = withdrawn
            cf2.is_tombstoned = False
            session.commit()
            ledger = await capture_protection_ledger(_AsyncSessionAdapter(session))  # type: ignore[arg-type]
    finally:
        engine.dispose()

    assert ledger.withdrawn_document_version_ids == []
    assert ledger.withdrawn_policy_version_ids == []
    assert ledger.tombstoned_passage_ids == ["PSG-2"]
    assert ledger.withdrawn_passage_ids == ["PSG-2"]
    assert ledger.tombstoned_critical_field_ids == ["CF-2"]
    assert ledger.withdrawn_critical_field_ids == ["CF-2"]

    # Restore backup where PSG-2 and CF-2 are effective and non-tombstoned.
    shutil.copy2(backup_path, db_path)
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                ledger,
                redis_client=_InMemoryRuntimeRedis(),
            )
            assert report.gate_passed is True
            assert report.access_unlocked is True
            assert report.resurrected_withdrawn_count == 0
            assert report.resurrected_tombstone_count == 0

            psg2 = session.get(Passage, "PSG-2")
            cf2 = session.get(CriticalField, "CF-2")
            dv2 = session.get(DocumentVersion, "DV-2")
            pv2 = session.get(PolicyVersion, "PV-2")
            assert dv2 and dv2.status == eff
            assert pv2 and pv2.status == eff
            assert psg2 and psg2.is_tombstoned is True and psg2.status == withdrawn
            assert cf2 and cf2.is_tombstoned is True and cf2.status == withdrawn
    finally:
        engine.dispose()

    # Backward compatibility: legacy v1.0 JSON without withdrawn_passage_ids/withdrawn_cf_ids.
    legacy_payload = {
        "schema_version": "1.0",
        "captured_at_vn": "2026-12-17T09:00:00+07:00",
        "rpo_max_hours": 24.0,
        "rto_max_covered_hours": 4.0,
        "withdrawn_policy_version_ids": [],
        "withdrawn_document_version_ids": [],
        "tombstoned_passage_ids": ["PSG-2"],
        "tombstoned_critical_field_ids": ["CF-2"],
        "revoked_user_ids": [],
    }
    canonical = json.dumps(
        legacy_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    legacy_payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    legacy_ledger = ProtectionLedger.model_validate_json(json.dumps(legacy_payload))
    assert verify_ledger_integrity(legacy_ledger) is True

    shutil.copy2(backup_path, db_path)
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            legacy_report = await replay_protection_ledger(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                legacy_ledger,
                redis_client=_InMemoryRuntimeRedis(),
            )
            assert legacy_report.gate_passed is True
            assert legacy_report.resurrected_withdrawn_count == 0
            psg2 = session.get(Passage, "PSG-2")
            cf2 = session.get(CriticalField, "CF-2")
            assert psg2 and psg2.is_tombstoned is True and psg2.status == withdrawn
            assert cf2 and cf2.is_tombstoned is True and cf2.status == withdrawn

            # Verification catches individual Passage/CriticalField stuck at status='effective'.
            class _SkipStatusUpdateAdapter(_AsyncSessionAdapter):
                async def execute(self, statement: Any) -> Any:
                    compiled = str(statement)
                    if (
                        "UPDATE passages SET" in compiled
                        or "UPDATE critical_fields SET" in compiled
                    ):
                        return None
                    return self.session.execute(statement)

            psg2.status = eff
            cf2.status = eff
            session.commit()
            resurrected_report = await replay_protection_ledger(
                _SkipStatusUpdateAdapter(session),  # type: ignore[arg-type]
                legacy_ledger,
                redis_client=_InMemoryRuntimeRedis(),
            )
            assert resurrected_report.resurrected_withdrawn_count == 2
            assert resurrected_report.gate_passed is False
            assert resurrected_report.access_unlocked is False
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_low03_ledger_hmac_mode_and_plain_sha256_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "low03.sqlite3"
    _seed_db(db_path)

    monkeypatch.delenv("DR_LEDGER_HMAC_KEY", raising=False)

    plain_ledger = await _mutate_and_capture_ledger(db_path)
    assert verify_ledger_integrity(plain_ledger) is True
    assert plain_ledger.sha256 == _compute_ledger_sha256(plain_ledger, hmac_key="")

    secret = "songnhat-dr-hmac-secret-2026"
    monkeypatch.setenv("DR_LEDGER_HMAC_KEY", secret)
    hmac_ledger = await _mutate_and_capture_ledger(db_path)
    assert hmac_ledger.sha256 != _compute_ledger_sha256(hmac_ledger, hmac_key="")
    assert verify_ledger_integrity(hmac_ledger) is True
    assert verify_ledger_integrity(hmac_ledger, hmac_key="wrong-key") is False

    # Plain SHA-256 ledger fails verification when HMAC key is enforced.
    assert verify_ledger_integrity(plain_ledger) is False

    # Replay rejects an HMAC-sealed ledger when the wrong key is configured.
    monkeypatch.setenv("DR_LEDGER_HMAC_KEY", "wrong-key")
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            with pytest.raises(ValueError, match="SHA-256"):
                await replay_protection_ledger(
                    _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                    hmac_ledger,
                    allow_no_redis=True,
                )
    finally:
        engine.dispose()

    # Also verify settings.DR_LEDGER_HMAC_KEY takes precedence when configured on settings.
    monkeypatch.delenv("DR_LEDGER_HMAC_KEY", raising=False)
    monkeypatch.setattr(
        dr_restore_module,
        "settings",
        SimpleNamespace(
            APP_TIMEZONE=settings.APP_TIMEZONE,
            JWT_ACCESS_TOKEN_EXPIRE_MINUTES=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES,
            DR_LEDGER_HMAC_KEY="settings-hmac-key",
        ),
    )
    settings_hmac_ledger = await _mutate_and_capture_ledger(db_path)
    assert verify_ledger_integrity(settings_hmac_ledger) is True
    expected_settings_hmac = hmac.new(
        b"settings-hmac-key",
        json.dumps(
            {
                "schema_version": settings_hmac_ledger.schema_version,
                "captured_at_vn": settings_hmac_ledger.captured_at_vn.isoformat(),
                "rpo_max_hours": float(settings_hmac_ledger.rpo_max_hours),
                "rto_max_covered_hours": float(settings_hmac_ledger.rto_max_covered_hours),
                "withdrawn_policy_version_ids": settings_hmac_ledger.withdrawn_policy_version_ids,
                "withdrawn_document_version_ids": (
                    settings_hmac_ledger.withdrawn_document_version_ids
                ),
                "tombstoned_passage_ids": settings_hmac_ledger.tombstoned_passage_ids,
                "tombstoned_critical_field_ids": settings_hmac_ledger.tombstoned_critical_field_ids,
                "revoked_user_ids": settings_hmac_ledger.revoked_user_ids,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert settings_hmac_ledger.sha256 == expected_settings_hmac


def test_backend_dockerfile_installs_postgresql_client_before_appuser() -> None:
    dockerfile_text = (_BACKEND_ROOT / "Dockerfile").read_text(encoding="utf-8")
    pg_idx = dockerfile_text.find("postgresql-client")
    user_match = re.search(r"(?m)^USER\s+appuser\s*$", dockerfile_text)
    assert pg_idx != -1
    assert user_match is not None
    assert pg_idx < user_match.start()
    assert "rm -rf /var/lib/apt/lists/*" in dockerfile_text


def test_g4_07_cli_postgres_rejects_default_or_db0_target_and_accepts_db14(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backup_file = tmp_path / "g4_07.dump"
    ledger_file = tmp_path / "g4_07_ledger.json"
    backup_file.write_bytes(b"PGDMP")
    ledger_file.write_text("{}", encoding="utf-8")

    called_kwargs: list[dict[str, Any]] = []

    async def _fake_pg_replay(**kwargs: Any) -> tuple[Any, Any]:
        called_kwargs.append(kwargs)
        return None, SimpleNamespace(
            gate_passed=True,
            access_unlocked=True,
            model_dump_json=lambda indent=2: '{"gate_passed": true, "access_unlocked": true}',
        )

    monkeypatch.setattr(ops07_cli, "run_postgres_restore_replay", _fake_pg_replay)

    # 1. Omitting --redis-url fails closed (no implicit fallback to prod settings.REDIS_URL).
    assert (
        ops07_cli.main(
            [
                "--mode",
                "postgres",
                "--database-url",
                "postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa_drill",
                "--backup-file",
                str(backup_file),
                "--ledger-file",
                str(ledger_file),
            ]
        )
        == 1
    )
    assert called_kwargs == []

    # 2. Passing Redis DB 0 without --allow-prod-target fails closed.
    assert (
        ops07_cli.main(
            [
                "--mode",
                "postgres",
                "--database-url",
                "postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa_drill",
                "--backup-file",
                str(backup_file),
                "--ledger-file",
                str(ledger_file),
                "--redis-url",
                "redis://localhost:6379/0",
            ]
        )
        == 1
    )
    assert called_kwargs == []

    # 3. DATABASE_URL matching settings.DATABASE_URL without --allow-prod-target fails closed.
    assert (
        ops07_cli.main(
            [
                "--mode",
                "postgres",
                "--database-url",
                settings.DATABASE_URL,
                "--backup-file",
                str(backup_file),
                "--ledger-file",
                str(ledger_file),
                "--redis-url",
                "redis://localhost:6379/14",
            ]
        )
        == 1
    )
    assert called_kwargs == []

    # 4. Isolated drill DB + Redis DB 14 succeeds cleanly.
    assert (
        ops07_cli.main(
            [
                "--mode",
                "postgres",
                "--database-url",
                "postgresql+asyncpg://ckpa:pass@localhost:5432/ckpa_drill",
                "--backup-file",
                str(backup_file),
                "--ledger-file",
                str(ledger_file),
                "--redis-url",
                "redis://localhost:6379/14",
            ]
        )
        == 0
    )
    assert len(called_kwargs) == 1
    assert called_kwargs[0]["redis_url"] == "redis://localhost:6379/14"

    # 5. Explicit --allow-prod-target permits DB 0 during authorized live disaster recovery.
    assert (
        ops07_cli.main(
            [
                "--mode",
                "postgres",
                "--database-url",
                settings.DATABASE_URL,
                "--backup-file",
                str(backup_file),
                "--ledger-file",
                str(ledger_file),
                "--redis-url",
                "redis://localhost:6379/0",
                "--allow-prod-target",
            ]
        )
        == 0
    )
    assert len(called_kwargs) == 2

