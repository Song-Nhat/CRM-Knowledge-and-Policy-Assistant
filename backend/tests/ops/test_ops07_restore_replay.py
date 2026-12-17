"""Tests for OPS 07 DR backup, restore & fail-closed post-restore replay gate."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.db import Base
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord
from src.modules.audit.dr_restore import (
    capture_protection_ledger,
    replay_protection_ledger,
    verify_ledger_integrity,
)
from src.modules.identity.models import User
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.modules.policy.models import CriticalField, Policy, PolicyVersion
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus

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
            assert psg2 and psg2.is_tombstoned is True
            assert cf2 and cf2.is_tombstoned is True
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

        def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    class _AsyncRedisStub:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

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

            report2 = await replay_protection_ledger(
                adapter, ledger, redis_client=async_redis  # type: ignore[arg-type]
            )
            assert report2.cache_epoch_bumped is True
            assert report2.gate_passed is True
            assert async_redis.counts["ckpa:retrieval_cache:epoch"] == 1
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
            self.closed = False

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
    assert fake_redis.closed is True
    assert report.cache_epoch_bumped is True
    assert report.gate_passed is True
    assert report.access_unlocked is True
    # 101.75 (post-replay) - 100.0 (pre-restore) = 1.75s, proving replay duration is included.
    assert report.rto_elapsed_seconds == pytest.approx(1.75)
