"""OPS 08 CLI exporter generating the open-format ZIP handover bundle (DEL 04, OPS 08)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from src.db import Base  # noqa: E402
from src.modules.audit.models import AuditLog  # noqa: E402
from src.modules.audit.service import AuditService  # noqa: E402
from src.modules.collaboration.feedback.models import FeedbackCandidate  # noqa: E402
from src.modules.collaboration.referral.models import LocalReferral  # noqa: E402
from src.modules.knowledge.models import Document, DocumentVersion, Passage  # noqa: E402
from src.modules.policy.models import (  # noqa: E402
    AuthorityEntry,
    CriticalField,
    Policy,
    PolicyLifecycleEvent,
    PolicyVersion,
)
from src.shared.auth import AuthenticatedUser  # noqa: E402
from src.shared.enums import UserRole  # noqa: E402

_EXPORT_TABLES: list[Any] = [
    AuthorityEntry.__table__,
    Document.__table__,
    DocumentVersion.__table__,
    Policy.__table__,
    PolicyVersion.__table__,
    PolicyLifecycleEvent.__table__,
    Passage.__table__,
    CriticalField.__table__,
    LocalReferral.__table__,
    FeedbackCandidate.__table__,
    AuditLog.__table__,
]


class _AsyncSessionAdapter:
    """Minimal async session adapter over a synchronous SQLAlchemy Session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self.session.execute(statement, params)
        return self.session.execute(statement)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()


def _seed_demo_exit_db(session: Session) -> None:
    """Populate an isolated SQLite DB with representative non-O1 CRM policy records."""
    now = datetime.now(UTC)
    session.add(
        AuthorityEntry(
            id="AUTH-DEMO-01",
            authority_tier="policy",
            policy_family="commercial_quoting_approval",
            owner_name="Lan Anh",
            owner_role="policy_owner",
            escalation_sla_hours=24,
        )
    )
    session.add(
        Document(
            id="DOC-OPS08-01",
            title="Chinh sach chiet khau thuong mai CRM",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="policy_owner@songnhat.vn",
            source_ref="docs/POL-CRM-01.pdf",
        )
    )
    session.add(
        DocumentVersion(
            id="DV-OPS08-01",
            document_id="DOC-OPS08-01",
            approver="director@songnhat.vn",
            recorded_at=now - timedelta(days=2),
            published_at=now - timedelta(days=1),
            effective_from=now - timedelta(days=1),
            status="effective",
        )
    )
    session.add(
        Policy(
            id="POL-OPS08-01",
            title="Chinh sach chiet khau don hang B2B",
            policy_family="commercial_quoting_approval",
            authority_entry_id="AUTH-DEMO-01",
        )
    )
    session.add(
        PolicyVersion(
            id="PV-OPS08-01",
            policy_id="POL-OPS08-01",
            document_version_id="DV-OPS08-01",
            scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
            audience="all",
            status="effective",
            effective_from=now - timedelta(days=1),
            recorded_at=now - timedelta(days=2),
            owner="policy_owner@songnhat.vn",
            approver="director@songnhat.vn",
        )
    )
    session.add(
        PolicyLifecycleEvent(
            policy_version_id="PV-OPS08-01",
            from_status="approved",
            to_status="effective",
            actor_id="U-PO-01",
            actor_role="policy_owner",
            reason="Gate G4 handover baseline activation",
        )
    )
    session.add(
        Passage(
            id="PSG-OPS08-01",
            document_id="DOC-OPS08-01",
            document_version_id="DV-OPS08-01",
            title="Muc chiet khau chuan",
            content="Chiet khau chuan toi da 5% cho don hang B2B duoc Giam doc kinh doanh duyet.",
            source_ref="docs/POL-CRM-01.pdf",
            page_number=1,
            clause_ref="Dieu 2.1",
            language="vi",
            scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
            audience="all",
            status="effective",
            has_essential_attachments=True,
            is_tombstoned=False,
        )
    )
    session.add(
        CriticalField(
            id="CF-OPS08-01",
            policy_id="POL-OPS08-01",
            policy_version_id="PV-OPS08-01",
            document_version_id="DV-OPS08-01",
            field_name="max_standard_discount_pct",
            field_type="percent",
            operator="<=",
            value="5",
            unit="%",
            approval_role="sales_director",
            source_clause="Dieu 2.1",
            scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
            audience="all",
            status="effective",
            is_tombstoned=False,
        )
    )
    session.add(
        LocalReferral(
            id="REF-OPS08-01",
            task_id="TASK-OPS08-01",
            requester_id="U-READER-01",
            owner_role="policy_owner",
            target_owner="policy_owner@songnhat.vn",
            policy_family="commercial_quoting_approval",
            question_summary="Xac nhan ngoai le chiet khau don hang dac thu.",
            minimal_context={"scope": "company:SN", "case_id": "CASE-01"},
            status="referred",
        )
    )
    session.add(
        FeedbackCandidate(
            id="FB-OPS08-01",
            task_id="TASK-OPS08-01",
            reporter_id="U-READER-01",
            reason="missing_exception",
            unanswered_topic="Ngoai le chiet khau mua vu",
            comment="De nghi bo sung huong dan muc chiet khau mua vu.",
        )
    )
    session.add(
        AuditLog(
            actor_id="U-ADMIN-01",
            actor_role="administrator",
            action="seed_ops08_demo",
            resource_type="open_exit_bundle",
            resource_id="ops08-demo",
            outcome="success",
            detail="Baseline OPS 08 seed record",
            metadata_json={"o1_customer_records_excluded": True},
        )
    )
    session.commit()


def _caller_user(include_audit_logs: bool) -> AuthenticatedUser:
    if include_audit_logs:
        return AuthenticatedUser(
            user_id="CLI-OPS08-ADMIN",
            email="ops08-admin@songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR}),
            allowed_audiences=frozenset({"all", "administrator", "reader"}),
        )
    return AuthenticatedUser(
        user_id="CLI-OPS08-OWNER",
        email="ops08-owner@songnhat.vn",
        roles=frozenset({UserRole.POLICY_OWNER}),
        allowed_audiences=frozenset({"all", "policy_owner", "reader"}),
    )


async def export_open_exit_bundle(
    *,
    out_zip: Path,
    database_url: str | None = None,
    include_audit_logs: bool = False,
) -> dict[str, Any]:
    """Export the OPS 08 open-format ZIP bundle to ``out_zip`` and return metadata."""
    svc = AuditService()
    caller = _caller_user(include_audit_logs)

    if database_url is None:
        engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(engine, tables=_EXPORT_TABLES)
        with Session(engine) as session:
            _seed_demo_exit_db(session)
            zip_bytes, manifest = await svc.export_open_handover_bundle_async(
                _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                caller,
            )
    elif database_url.strip().lower().startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
        async_engine = create_async_engine(database_url)
        session_maker = async_sessionmaker(
            async_engine, class_=AsyncSession, expire_on_commit=False
        )
        try:
            async with session_maker() as db:
                zip_bytes, manifest = await svc.export_open_handover_bundle_async(db, caller)
        finally:
            await async_engine.dispose()
    else:
        sync_engine = create_engine(database_url)
        try:
            with Session(sync_engine) as session:
                zip_bytes, manifest = await svc.export_open_handover_bundle_async(
                    _AsyncSessionAdapter(session),  # type: ignore[arg-type]
                    caller,
                )
        finally:
            sync_engine.dispose()

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    out_zip.write_bytes(zip_bytes)
    return {
        "out_zip": str(out_zip),
        "sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "bytes": len(zip_bytes),
        "audit_logs_included": manifest.audit_logs_included,
        "o1_customer_records_excluded": manifest.o1_customer_records_excluded,
        "files": [entry.model_dump(mode="json") for entry in manifest.files],
    }


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for OPS 08 open exit exporter."""
    parser = argparse.ArgumentParser(
        description="Export CKPA open-format UTF-8 CSV/JSONL ZIP exit bundle (OPS 08)."
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Optional SQLAlchemy database URL; defaults to isolated seeded SQLite DB.",
    )
    parser.add_argument(
        "--out-zip",
        type=Path,
        default=Path("ckpa-open-exit-bundle.zip"),
        help="Output path for the generated ZIP archive.",
    )
    parser.add_argument(
        "--include-audit-logs",
        action="store_true",
        help="Export as administrator so audit_logs.jsonl is included in the bundle.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on success."""
    args = build_parser().parse_args(argv)
    result = asyncio.run(
        export_open_exit_bundle(
            out_zip=args.out_zip,
            database_url=args.database_url,
            include_audit_logs=args.include_audit_logs,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
