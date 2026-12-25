#!/usr/bin/env python3
"""OPS 07 DR backup, restore & fail-closed post-restore withdrawal/tombstone replay CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import redis.asyncio as aioredis
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.config import settings  # noqa: E402
from src.db import Base, _build_engine_kwargs  # noqa: E402
from src.modules.answer.models import AnswerCitationRecord, AnswerPackageRecord  # noqa: E402
from src.modules.audit.dr_restore import (  # noqa: E402
    ProtectionLedger,
    RestoreReplayReport,
    capture_protection_ledger,
    replay_protection_ledger,
    verify_ledger_integrity,
)
from src.modules.identity.models import User  # noqa: E402
from src.modules.knowledge.models import Document, DocumentVersion, Passage  # noqa: E402
from src.modules.policy.models import CriticalField, Policy, PolicyVersion  # noqa: E402
from src.shared.enums import AnswerStatus, PolicyLifecycleStatus  # noqa: E402

_SQLITE_DRILL_TABLES: tuple[Any, ...] = (
    Document.__table__,
    DocumentVersion.__table__,
    Policy.__table__,
    PolicyVersion.__table__,
    Passage.__table__,
    CriticalField.__table__,
    User.__table__,
    AnswerPackageRecord.__table__,
    AnswerCitationRecord.__table__,
)


class _AsyncSessionAdapter:
    """Expose async session methods expected by dr_restore over a SQLite Session."""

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


def _to_libpq_dsn(database_url: str) -> str:
    """Convert SQLAlchemy async/driver DSN to libpq-compatible postgresql:// URL."""
    for driver in ("+asyncpg", "+psycopg", "+psycopg2"):
        if driver in database_url:
            return database_url.replace(driver, "", 1)
    return database_url


def _to_async_pg_dsn(database_url: str) -> str:
    """Ensure PostgreSQL URL uses +asyncpg for SQLAlchemy AsyncSession."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+asyncpg://", 1)
    return database_url


def _prepare_pg_cli_dsn_and_env(database_url: str) -> tuple[str, dict[str, str]]:
    """Strip password from PostgreSQL DSN for argv safety and pass it via PGPASSWORD."""
    libpq_dsn = _to_libpq_dsn(database_url)
    parsed = urlsplit(libpq_dsn)
    env = os.environ.copy()
    if parsed.password is None:
        return libpq_dsn, env

    env["PGPASSWORD"] = unquote(parsed.password)
    auth, sep, hostinfo = parsed.netloc.rpartition("@")
    if sep and ":" in auth:
        user_part = auth.split(":", 1)[0]
        sanitized_netloc = f"{user_part}@{hostinfo}" if user_part else hostinfo
    else:
        sanitized_netloc = parsed.netloc
    sanitized_dsn = urlunsplit(
        (parsed.scheme, sanitized_netloc, parsed.path, parsed.query, parsed.fragment)
    )
    return sanitized_dsn, env


def run_pg_dump(database_url: str, backup_file: Path) -> None:
    """Create a PostgreSQL custom-format backup without invoking a shell."""
    dsn, env = _prepare_pg_cli_dsn_and_env(database_url)
    subprocess.run(
        ["pg_dump", "--format=custom", "--no-owner", f"--file={backup_file}", dsn],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def run_pg_restore(database_url: str, backup_file: Path) -> None:
    """Restore a PostgreSQL custom-format backup without invoking a shell."""
    dsn, env = _prepare_pg_cli_dsn_and_env(database_url)
    subprocess.run(
        [
            "pg_restore",
            "--clean",
            "--if-exists",
            "--no-owner",
            "--dbname",
            dsn,
            str(backup_file),
        ],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def _render_markdown_report(
    report: RestoreReplayReport, *, mode: str, ledger: ProtectionLedger
) -> str:
    lines = [
        "# OPS 07 DR Backup, Restore & Post-Restore Replay Report",
        "",
        f"- **Mode**: `{mode}`",
        f"- **Executed At (VN)**: `{report.executed_at_vn.isoformat()}`",
        f"- **Ledger Captured At (VN)**: `{ledger.captured_at_vn.isoformat()}`",
        f"- **Ledger SHA-256**: `{ledger.sha256}`",
        f"- **RPO**: `{report.rpo_hours:.2f}h` <= `{ledger.rpo_max_hours:.2f}h` "
        f"(met=`{report.rpo_met}`)",
        f"- **RTO**: `{report.rto_elapsed_seconds:.4f}s` <= "
        f"`{ledger.rto_max_covered_hours * 3600:.0f}s` (met=`{report.rto_met}`)",
        f"- **Gate Passed**: `{report.gate_passed}`",
        f"- **Access Unlocked**: `{report.access_unlocked}`",
        "",
        "## Replay Counts",
        "",
        f"- Reapplied withdrawn policy versions: `{report.reapplied_policy_versions}`",
        f"- Reapplied withdrawn document versions: `{report.reapplied_document_versions}`",
        f"- Reapplied passages (withdrawn/tombstoned): `{report.reapplied_passages}`",
        f"- Reapplied critical fields (withdrawn/tombstoned): `{report.reapplied_critical_fields}`",
        f"- Reapplied revoked users: `{report.reapplied_revoked_users}`",
        f"- Marked stale answer packages: `{report.marked_stale_answers}`",
        f"- Retrieval cache epoch bumped: `{report.cache_epoch_bumped}`",
        "",
        "## Post-Replay Resurrection Verification (All Must Be 0)",
        "",
        f"- Resurrected withdrawn count: `{report.resurrected_withdrawn_count}`",
        f"- Resurrected tombstone count: `{report.resurrected_tombstone_count}`",
        f"- Resurrected revoked users count: `{report.resurrected_revoked_users_count}`",
        f"- Unmarked stale answers count: `{report.unmarked_stale_answers_count}`",
        "",
    ]
    return "\n".join(lines)


def _write_reports(
    report: RestoreReplayReport,
    *,
    mode: str,
    ledger: ProtectionLedger,
    json_out: Path | None,
    md_out: Path | None,
) -> None:
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mode": mode,
            "ledger": ledger.model_dump(mode="json"),
            "report": report.model_dump(mode="json"),
        }
        json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(
            _render_markdown_report(report, mode=mode, ledger=ledger), encoding="utf-8"
        )


def _seed_sqlite_baseline(db_path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        Base.metadata.create_all(engine, tables=list(_SQLITE_DRILL_TABLES))
        now = datetime.now(UTC)
        eff = PolicyLifecycleStatus.EFFECTIVE.value
        with Session(engine) as session:
            session.add_all(
                [
                    Document(
                        id="DOC-OPS07-01",
                        title="Chinh sach Bao hanh CRM",
                        policy_family="service_warranty_routing",
                        authority_tier="policy",
                        owner="P2",
                        source_ref="data/g1/doc1.md",
                    ),
                    Document(
                        id="DOC-OPS07-02",
                        title="Chinh sach Chiet khau CRM",
                        policy_family="commercial_quoting_approval",
                        authority_tier="policy",
                        owner="P2",
                        source_ref="data/g1/doc2.md",
                    ),
                    DocumentVersion(
                        id="DV-OPS07-01",
                        document_id="DOC-OPS07-01",
                        approver="P1",
                        recorded_at=now - timedelta(hours=6),
                        effective_from=now - timedelta(hours=5),
                        status=eff,
                    ),
                    DocumentVersion(
                        id="DV-OPS07-02",
                        document_id="DOC-OPS07-02",
                        approver="P1",
                        recorded_at=now - timedelta(hours=6),
                        effective_from=now - timedelta(hours=5),
                        status=eff,
                    ),
                    Policy(
                        id="POL-OPS07-01",
                        title="Quy dinh Bao hanh",
                        policy_family="service_warranty_routing",
                    ),
                    Policy(
                        id="POL-OPS07-02",
                        title="Quy dinh Chiet khau",
                        policy_family="commercial_quoting_approval",
                    ),
                    PolicyVersion(
                        id="PV-OPS07-01",
                        policy_id="POL-OPS07-01",
                        document_version_id="DV-OPS07-01",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        effective_from=now - timedelta(hours=5),
                        recorded_at=now - timedelta(hours=6),
                        owner="P2",
                        approver="P1",
                    ),
                    PolicyVersion(
                        id="PV-OPS07-02",
                        policy_id="POL-OPS07-02",
                        document_version_id="DV-OPS07-02",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        effective_from=now - timedelta(hours=5),
                        recorded_at=now - timedelta(hours=6),
                        owner="P2",
                        approver="P1",
                    ),
                    Passage(
                        id="PSG-OPS07-01",
                        document_id="DOC-OPS07-01",
                        document_version_id="DV-OPS07-01",
                        title="Dieu 1 Bao hanh",
                        content="Noi dung bao hanh se bi thu hoi.",
                        source_ref="data/g1/doc1.md",
                        page_number=1,
                        clause_ref="Dieu 1",
                        language="vi",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    Passage(
                        id="PSG-OPS07-02",
                        document_id="DOC-OPS07-02",
                        document_version_id="DV-OPS07-02",
                        title="Dieu 2 Chiet khau",
                        content="Doan van ban se bi tombstone.",
                        source_ref="data/g1/doc2.md",
                        page_number=2,
                        clause_ref="Dieu 2",
                        language="vi",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    CriticalField(
                        id="CF-OPS07-01",
                        policy_id="POL-OPS07-01",
                        policy_version_id="PV-OPS07-01",
                        document_version_id="DV-OPS07-01",
                        field_name="warranty_days",
                        field_type="duration",
                        operator="<=",
                        value="30",
                        unit="days",
                        approval_role="policy_owner",
                        source_clause="Dieu 1",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    CriticalField(
                        id="CF-OPS07-02",
                        policy_id="POL-OPS07-02",
                        policy_version_id="PV-OPS07-02",
                        document_version_id="DV-OPS07-02",
                        field_name="discount_cap",
                        field_type="number",
                        operator="<=",
                        value="10",
                        unit="%",
                        approval_role="policy_owner",
                        source_clause="Dieu 2",
                        scope="company:SN",
                        audience="reader",
                        status=eff,
                        is_tombstoned=False,
                    ),
                    User(
                        id="USR-OPS07-REVOKED",
                        email="revoked.user@songnhat.vn",
                        full_name="Revoked Staff",
                        is_active=True,
                    ),
                    User(
                        id="USR-OPS07-ACTIVE",
                        email="active.user@songnhat.vn",
                        full_name="Active Staff",
                        is_active=True,
                    ),
                    AnswerPackageRecord(
                        id="ANS-OPS07-01",
                        task_id="TASK-OPS07-01",
                        user_id="USR-OPS07-ACTIVE",
                        original_question="Thoi han bao hanh toi da?",
                        governing_date=date(2026, 12, 13),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="Thoi han bao hanh 30 ngay.",
                        is_stale=False,
                    ),
                    AnswerPackageRecord(
                        id="ANS-OPS07-02",
                        task_id="TASK-OPS07-02",
                        user_id="USR-OPS07-ACTIVE",
                        original_question="Muc chiet khau toi da?",
                        governing_date=date(2026, 12, 13),
                        scope="company:SN",
                        status=AnswerStatus.ANSWERED.value,
                        guidance_text="Muc chiet khau 10%.",
                        is_stale=False,
                    ),
                    AnswerCitationRecord(
                        answer_package_id="ANS-OPS07-01",
                        passage_id="PSG-OPS07-01",
                        document_version_id="DV-OPS07-01",
                        policy_version_id="PV-OPS07-01",
                        page_number=1,
                        clause_ref="Dieu 1",
                    ),
                    AnswerCitationRecord(
                        answer_package_id="ANS-OPS07-02",
                        passage_id="PSG-OPS07-02",
                        document_version_id="DV-OPS07-02",
                        policy_version_id="PV-OPS07-02",
                        page_number=2,
                        clause_ref="Dieu 2",
                    ),
                ]
            )
            session.commit()
    finally:
        engine.dispose()


async def _apply_post_backup_mutations_and_capture(db_path: Path) -> ProtectionLedger:
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            withdrawn = PolicyLifecycleStatus.WITHDRAWN.value
            pv1 = session.get(PolicyVersion, "PV-OPS07-01")
            dv1 = session.get(DocumentVersion, "DV-OPS07-01")
            psg1 = session.get(Passage, "PSG-OPS07-01")
            psg2 = session.get(Passage, "PSG-OPS07-02")
            cf1 = session.get(CriticalField, "CF-OPS07-01")
            cf2 = session.get(CriticalField, "CF-OPS07-02")
            revoked_user = session.get(User, "USR-OPS07-REVOKED")
            assert pv1 and dv1 and psg1 and psg2 and cf1 and cf2 and revoked_user

            pv1.status = withdrawn
            dv1.status = withdrawn
            psg1.status = withdrawn
            psg1.withdrawn_at = now
            cf1.status = withdrawn
            cf1.withdrawn_at = now
            psg2.is_tombstoned = True
            psg2.tombstoned_at = now
            cf2.is_tombstoned = True
            cf2.tombstoned_at = now
            revoked_user.is_active = False
            session.commit()

            adapter = _AsyncSessionAdapter(session)
            return await capture_protection_ledger(adapter)  # type: ignore[arg-type]
    finally:
        engine.dispose()


async def run_drill_sqlite(
    *,
    work_dir: Path | None = None,
    rpo_hours: float = 0.0,
    json_out: Path | None = None,
    md_out: Path | None = None,
) -> tuple[ProtectionLedger, RestoreReplayReport]:
    """Run an isolated SQLite backup-before-withdrawal -> restore -> replay drill."""
    with ExitStack() as stack:
        if work_dir is None:
            resolved_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ops07_")))
        else:
            work_dir.mkdir(parents=True, exist_ok=True)
            resolved_dir = work_dir

        db_path = resolved_dir / "ops07_drill.sqlite3"
        backup_path = resolved_dir / "ops07_pre_withdrawal_backup.sqlite3"
        ledger_path = resolved_dir / "protection_ledger.json"

        if db_path.exists():
            db_path.unlink()

        _seed_sqlite_baseline(db_path)
        shutil.copy2(db_path, backup_path)

        ledger = await _apply_post_backup_mutations_and_capture(db_path)
        ledger_path.write_text(ledger.model_dump_json(indent=2), encoding="utf-8")

        started = time.monotonic()
        shutil.copy2(backup_path, db_path)

        engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
        try:
            with Session(engine) as session:
                # Confirm the pre-withdrawal backup genuinely resurrected rows prior to replay.
                resurrected_pv = session.scalar(
                    select(PolicyVersion.status).where(PolicyVersion.id == "PV-OPS07-01")
                )
                if resurrected_pv != PolicyLifecycleStatus.EFFECTIVE.value:
                    raise RuntimeError("Backup restore did not reproduce pre-withdrawal state.")

                adapter = _AsyncSessionAdapter(session)
                report = await replay_protection_ledger(
                    adapter,  # type: ignore[arg-type]
                    ledger,
                    allow_no_redis=True,
                    rpo_hours=rpo_hours,
                    rto_started_monotonic=started,
                )
        finally:
            engine.dispose()

        effective_json = json_out or (resolved_dir / "ops07_restore_replay_report.json")
        effective_md = md_out or (resolved_dir / "ops07_restore_replay_report.md")
        _write_reports(
            report,
            mode="drill-sqlite",
            ledger=ledger,
            json_out=effective_json,
            md_out=effective_md,
        )
        return ledger, report


async def run_postgres_restore_replay(
    *,
    database_url: str,
    backup_file: Path,
    ledger_file: Path,
    rpo_hours: float = 0.0,
    redis_url: str | None = settings.REDIS_URL,
    redis_client: Any | None = None,
    json_out: Path | None = None,
    md_out: Path | None = None,
) -> tuple[ProtectionLedger, RestoreReplayReport]:
    """Verify ledger, restore PostgreSQL backup via pg_restore, and run fail-closed replay."""
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")
    if not ledger_file.exists():
        raise FileNotFoundError(f"ProtectionLedger file not found: {ledger_file}")

    ledger = ProtectionLedger.model_validate_json(ledger_file.read_text(encoding="utf-8"))
    if not verify_ledger_integrity(ledger):
        raise ValueError("ProtectionLedger SHA-256 verification failed before pg_restore.")

    cleaned_redis_url = (redis_url or "").strip()
    if redis_client is None and not cleaned_redis_url:
        raise ValueError(
            "--mode postgres requires a non-empty --redis-url (fail-closed SEC MED-01)."
        )

    started = time.monotonic()
    run_pg_restore(database_url, backup_file)

    async_url = _to_async_pg_dsn(database_url)
    engine = create_async_engine(async_url, **_build_engine_kwargs(async_url))
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    owned_redis_client: Any | None = None
    active_redis_client = redis_client
    try:
        if active_redis_client is None:
            owned_redis_client = aioredis.from_url(
                cleaned_redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=5,
            )
            active_redis_client = owned_redis_client

        async with session_factory() as db:
            report = await replay_protection_ledger(
                db,
                ledger,
                redis_client=active_redis_client,
                allow_no_redis=False,
                rpo_hours=rpo_hours,
                rto_started_monotonic=started,
            )
    finally:
        if owned_redis_client is not None:
            await owned_redis_client.aclose()
        await engine.dispose()

    _write_reports(
        report,
        mode="postgres",
        ledger=ledger,
        json_out=json_out,
        md_out=md_out,
    )
    return ledger, report


def _extract_redis_db_index(redis_url: str) -> int:
    parsed = urlsplit(redis_url.strip())
    path_seg = parsed.path.lstrip("/").split("/", 1)[0].strip()
    if not path_seg:
        return 0
    try:
        return int(path_seg)
    except ValueError as exc:
        raise ValueError(f"Invalid Redis DB index in --redis-url: {path_seg!r}") from exc


def _normalize_pg_target(dsn: str) -> tuple[str, int, str]:
    parsed = urlsplit(dsn.strip())
    host = (parsed.hostname or "localhost").lower()
    port = int(parsed.port or 5432)
    dbname = parsed.path.lstrip("/").strip()
    return host, port, dbname


def _validate_isolated_postgres_drill_targets(
    *,
    database_url: str,
    redis_url: str,
    allow_prod_target: bool,
) -> None:
    redis_db = _extract_redis_db_index(redis_url)
    if allow_prod_target:
        return
    if redis_db == 0 or redis_url.strip() == (settings.REDIS_URL or "").strip():
        raise ValueError(
            "Refusing --mode postgres against Redis DB 0 / configured REDIS_URL without "
            "--allow-prod-target. Use an isolated drill Redis DB (recommended: DB 14)."
        )
    if settings.DATABASE_URL and (
        _normalize_pg_target(database_url) == _normalize_pg_target(settings.DATABASE_URL)
    ):
        raise ValueError(
            "Refusing --mode postgres against configured DATABASE_URL without "
            "--allow-prod-target. Use an isolated drill PostgreSQL database."
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OPS 07 DR backup, restore, and fail-closed post-restore replay gate."
    )
    parser.add_argument("--mode", choices=("drill-sqlite", "postgres"), required=True)
    parser.add_argument("--work-dir", type=Path, default=None)
    parser.add_argument("--database-url", type=str, default=None)
    parser.add_argument("--backup-file", type=Path, default=None)
    parser.add_argument("--ledger-file", type=Path, default=None)
    parser.add_argument("--rpo-hours", type=float, default=0.0)
    parser.add_argument("--redis-url", type=str, default=None)
    parser.add_argument(
        "--allow-prod-target",
        action="store_true",
        help="Explicitly authorize live production DB / Redis DB 0 target during real DR.",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.mode == "drill-sqlite":
            _, report = asyncio.run(
                run_drill_sqlite(
                    work_dir=args.work_dir,
                    rpo_hours=args.rpo_hours,
                    json_out=args.json_out,
                    md_out=args.md_out,
                )
            )
        else:
            if (
                not args.database_url
                or not args.database_url.strip()
                or not args.backup_file
                or not args.ledger_file
                or not args.redis_url
                or not args.redis_url.strip()
            ):
                raise ValueError(
                    "--mode postgres requires --database-url, --backup-file, "
                    "--ledger-file, and explicit non-empty --redis-url."
                )
            _validate_isolated_postgres_drill_targets(
                database_url=args.database_url,
                redis_url=args.redis_url,
                allow_prod_target=bool(args.allow_prod_target),
            )
            _, report = asyncio.run(
                run_postgres_restore_replay(
                    database_url=args.database_url,
                    backup_file=args.backup_file,
                    ledger_file=args.ledger_file,
                    rpo_hours=args.rpo_hours,
                    redis_url=args.redis_url.strip(),
                    json_out=args.json_out,
                    md_out=args.md_out,
                )
            )
    except Exception as exc:
        print(json.dumps({"gate_passed": False, "access_unlocked": False, "error": str(exc)}))
        return 1

    print(report.model_dump_json(indent=2))
    return 0 if (report.gate_passed and report.access_unlocked) else 1


if __name__ == "__main__":
    raise SystemExit(main())
