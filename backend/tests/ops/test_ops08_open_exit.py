"""OPS 08 tests: Open-format ZIP exit export, RBAC/SEC 01 filtering, and Neutral Verifier."""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.ops08_open_exit_export import _EXPORT_TABLES, _AsyncSessionAdapter  # noqa: E402
from src.db import Base, get_db  # noqa: E402
from src.main import app  # noqa: E402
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
from src.shared.auth import DEV_ROLE_USERS_DIRECTORY, create_access_token  # noqa: E402
from src.shared.enums import UserRole  # noqa: E402
from src.shared.exceptions import QuotaExceeded  # noqa: E402


def _create_seeded_session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=_EXPORT_TABLES)
    session = Session(engine)
    now = datetime.now(UTC)

    session.add(
        AuthorityEntry(
            id="AUTH-01",
            authority_tier="policy",
            policy_family="commercial_quoting_approval",
            owner_name="Lan Anh",
            owner_role="policy_owner",
            escalation_sla_hours=24,
        )
    )
    session.add(
        Document(
            id="DOC-01",
            title="Chinh sach chiet khau",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="policy_owner",
            source_ref="docs/POL-01.pdf",
        )
    )
    session.add(
        DocumentVersion(
            id="DV-01",
            document_id="DOC-01",
            approver="director",
            recorded_at=now - timedelta(days=2),
            published_at=now - timedelta(days=1),
            effective_from=now - timedelta(days=1),
            status="effective",
        )
    )
    session.add(
        Policy(
            id="POL-01",
            title="Chinh sach B2B",
            policy_family="commercial_quoting_approval",
            authority_entry_id="AUTH-01",
        )
    )
    session.add_all(
        [
            PolicyVersion(
                id="PV-01",
                policy_id="POL-01",
                document_version_id="DV-01",
                scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
                audience="all",
                status="effective",
                effective_from=now - timedelta(days=1),
                recorded_at=now - timedelta(days=2),
                owner="policy_owner",
                approver="director",
            ),
            PolicyVersion(
                id="PV-ADMIN-ONLY",
                policy_id="POL-01",
                document_version_id="DV-01",
                scope="company:SN;branch:all;role:administrator;customer_group:all;product:all;transaction_scope:all",
                audience="administrator",
                status="effective",
                effective_from=now - timedelta(days=1),
                recorded_at=now - timedelta(days=2),
                owner="administrator",
                approver="director",
            ),
        ]
    )
    session.add_all(
        [
            PolicyLifecycleEvent(
                policy_version_id="PV-01",
                from_status="approved",
                to_status="effective",
                actor_id="policy_owner",
                actor_role="policy_owner",
                reason="Activate baseline",
            ),
            PolicyLifecycleEvent(
                policy_version_id="PV-ADMIN-ONLY",
                from_status="approved",
                to_status="effective",
                actor_id="administrator",
                actor_role="administrator",
                reason="Activate restricted admin policy version",
            ),
        ]
    )
    session.add_all(
        [
            Passage(
                id="PSG-PUBLIC",
                document_id="DOC-01",
                document_version_id="DV-01",
                title="=cmd|'/C calc'!A0",
                content="+1+1 Chiet khau chuan",
                source_ref="docs/POL-01.pdf",
                page_number=1,
                clause_ref="-2+3",
                language="vi",
                scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
                audience="all",
                status="effective",
                has_essential_attachments=True,
                is_tombstoned=False,
            ),
            Passage(
                id="PSG-ADMIN-ONLY",
                document_id="DOC-01",
                document_version_id="DV-01",
                title="@SUM(1,2) Restricted",
                content="Noi bo chi danh cho quan tri vien.",
                source_ref="docs/POL-01.pdf",
                page_number=2,
                clause_ref="Dieu 9",
                language="vi",
                scope="company:SN;branch:all;role:administrator;customer_group:all;product:all;transaction_scope:all",
                audience="administrator",
                status="effective",
                has_essential_attachments=True,
                is_tombstoned=False,
            ),
        ]
    )
    session.add_all(
        [
            CriticalField(
                id="CF-PUBLIC",
                policy_id="POL-01",
                policy_version_id="PV-01",
                document_version_id="DV-01",
                field_name="=DANGER_FIELD",
                field_type="percent",
                operator="<=",
                value="5",
                unit="%",
                approval_role="sales_director",
                source_clause="Dieu 2",
                scope="company:SN;branch:all;role:all;customer_group:all;product:all;transaction_scope:all",
                audience="all",
                status="effective",
                is_tombstoned=False,
            ),
            CriticalField(
                id="CF-ADMIN-ONLY",
                policy_id="POL-01",
                policy_version_id="PV-01",
                document_version_id="DV-01",
                field_name="internal_margin_floor",
                field_type="percent",
                operator=">=",
                value="15",
                unit="%",
                approval_role="administrator",
                source_clause="Dieu 9",
                scope="company:SN;branch:all;role:administrator;customer_group:all;product:all;transaction_scope:all",
                audience="administrator",
                status="effective",
                is_tombstoned=False,
            ),
        ]
    )
    session.add(
        LocalReferral(
            id="REF-01",
            task_id="TASK-01",
            requester_id="reader",
            owner_role="policy_owner",
            target_owner="policy_owner@songnhat.vn",
            policy_family="commercial_quoting_approval",
            question_summary="Can xac nhan muc chiet khau.",
            minimal_context={"scope": "company:SN"},
            status="referred",
        )
    )
    session.add(
        FeedbackCandidate(
            id="FB-01",
            task_id="TASK-01",
            reporter_id="reader",
            reason="missing_source",
            unanswered_topic="Ngoai le B2B",
            comment="Can bo sung phu luc.",
        )
    )
    session.add(
        AuditLog(
            actor_id="administrator",
            actor_role="administrator",
            action="seed",
            resource_type="system",
            resource_id="init",
            outcome="success",
            detail="Initial seed",
            metadata_json={},
        )
    )
    session.commit()
    return session


def _bearer_headers(role: UserRole) -> dict[str, str]:
    token = create_access_token(DEV_ROLE_USERS_DIRECTORY[role.value])
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_ops08_rbac_for_export_open_and_bundle() -> None:
    """Authorized 4 roles get 200 (incl. privacy_security_owner); 3 other roles get 403."""
    session = _create_seeded_session()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            for role in (
                UserRole.ADMINISTRATOR,
                UserRole.POLICY_OWNER,
                UserRole.STEWARD,
                UserRole.PRIVACY_SECURITY_OWNER,
            ):
                headers = _bearer_headers(role)
                r_manifest = await client.get("/api/v1/audit/export-open", headers=headers)
                assert r_manifest.status_code == 200, role
                assert r_manifest.json()["record_counts"] == {
                    "passages": 2,
                    "critical_fields": 2,
                    "referrals": 1,
                }

                r_bundle = await client.get("/api/v1/audit/export-open/bundle", headers=headers)
                assert r_bundle.status_code == 200, role
                assert r_bundle.headers["content-type"] == "application/zip"
                assert "ckpa-open-exit-bundle.zip" in r_bundle.headers["content-disposition"]
                assert r_bundle.headers["x-ckpa-export-sha256"] == hashlib.sha256(
                    r_bundle.content
                ).hexdigest()

            for denied_role in (
                UserRole.READER,
                UserRole.REFERRAL_HANDLER,
                UserRole.INDEPENDENT_EVALUATOR,
            ):
                headers = _bearer_headers(denied_role)
                assert (
                    await client.get("/api/v1/audit/export-open", headers=headers)
                ).status_code == 403
                assert (
                    await client.get("/api/v1/audit/export-open/bundle", headers=headers)
                ).status_code == 403
    finally:
        app.dependency_overrides.clear()
        session.close()


@pytest.mark.asyncio
async def test_ops08_sec01_audit_gating_audience_filter_and_csv_sanitization() -> None:
    """Verify audit_logs.jsonl gating, audience filtering, CSV formula guard, and AuditLog write."""
    session = _create_seeded_session()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1) Policy owner: NO audit_logs.jsonl, administrator-only passages/CFs filtered out
            po_resp = await client.get(
                "/api/v1/audit/export-open/bundle",
                headers=_bearer_headers(UserRole.POLICY_OWNER),
            )
            assert po_resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(po_resp.content), "r") as zf:
                names = set(zf.namelist())
                assert "audit_logs.jsonl" not in names
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                assert manifest["o1_customer_records_excluded"] is True
                assert manifest["audit_logs_included"] is False

                passage_rows = list(
                    csv.DictReader(io.StringIO(zf.read("passages.csv").decode("utf-8"), newline=""))
                )
                assert [r["id"] for r in passage_rows] == ["PSG-PUBLIC"]
                assert passage_rows[0]["title"].startswith("'=")
                assert passage_rows[0]["content"].startswith("'+")
                assert passage_rows[0]["clause_ref"].startswith("'-")

                cf_rows = list(
                    csv.DictReader(
                        io.StringIO(zf.read("critical_fields.csv").decode("utf-8"), newline="")
                    )
                )
                assert [r["id"] for r in cf_rows] == ["CF-PUBLIC"]
                assert cf_rows[0]["field_name"].startswith("'=")

                pv_rows = [
                    json.loads(line)
                    for line in zf.read("policy_versions.jsonl").decode("utf-8").splitlines()
                ]
                assert [r["id"] for r in pv_rows] == ["PV-01"]
                ple_raw = zf.read("policy_lifecycle_events.jsonl").decode("utf-8")
                ple_rows = [json.loads(line) for line in ple_raw.splitlines()]
                assert [r["policy_version_id"] for r in ple_rows] == ["PV-01"]

            # 2) Privacy & Security Owner: includes audit_logs.jsonl and all audience rows
            sec_resp = await client.get(
                "/api/v1/audit/export-open/bundle",
                headers=_bearer_headers(UserRole.PRIVACY_SECURITY_OWNER),
            )
            assert sec_resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(sec_resp.content), "r") as zf:
                names = set(zf.namelist())
                assert "audit_logs.jsonl" in names
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                assert manifest["audit_logs_included"] is True

                passage_rows = list(
                    csv.DictReader(io.StringIO(zf.read("passages.csv").decode("utf-8"), newline=""))
                )
                assert {r["id"] for r in passage_rows} == {"PSG-PUBLIC", "PSG-ADMIN-ONLY"}
                admin_row = next(r for r in passage_rows if r["id"] == "PSG-ADMIN-ONLY")
                assert admin_row["title"].startswith("'@")

                cf_rows = list(
                    csv.DictReader(
                        io.StringIO(zf.read("critical_fields.csv").decode("utf-8"), newline="")
                    )
                )
                assert {r["id"] for r in cf_rows} == {"CF-PUBLIC", "CF-ADMIN-ONLY"}

                pv_rows = [
                    json.loads(line)
                    for line in zf.read("policy_versions.jsonl").decode("utf-8").splitlines()
                ]
                assert {r["id"] for r in pv_rows} == {"PV-01", "PV-ADMIN-ONLY"}
                ple_raw = zf.read("policy_lifecycle_events.jsonl").decode("utf-8")
                ple_rows = [json.loads(line) for line in ple_raw.splitlines()]
                assert {r["policy_version_id"] for r in ple_rows} == {"PV-01", "PV-ADMIN-ONLY"}

            # 3) AuditLog recorded export_open_bundle entries
            export_audits = (
                session.execute(
                    select(AuditLog).where(AuditLog.action == "export_open_bundle")
                )
                .scalars()
                .all()
            )
            assert len(export_audits) == 2
            assert {a.actor_role for a in export_audits} == {
                "policy_owner",
                "privacy_security_owner",
            }
    finally:
        app.dependency_overrides.clear()
        session.close()


def test_verify_open_export_neutral_uses_stdlib_only_ast() -> None:
    """AST check confirming verify_open_export_neutral.py uses 100% Python stdlib only."""
    verifier_path = _BACKEND_DIR / "scripts" / "verify_open_export_neutral.py"
    tree = ast.parse(verifier_path.read_text(encoding="utf-8"), filename=str(verifier_path))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden in standalone verifier."
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    assert "src" not in imported_roots
    non_stdlib = imported_roots - sys.stdlib_module_names
    assert non_stdlib == set(), f"Non-stdlib imports found: {sorted(non_stdlib)}"


def test_cli_export_and_neutral_verifier_pass_and_tamper_fails(tmp_path: Path) -> None:
    """CLI exporter produces a valid ZIP passing neutral verifier, and tampering exits non-zero."""
    export_script = _BACKEND_DIR / "scripts" / "ops08_open_exit_export.py"
    verify_script = _BACKEND_DIR / "scripts" / "verify_open_export_neutral.py"
    zip_path = tmp_path / "open_exit_bundle.zip"

    export_proc = subprocess.run(
        [
            sys.executable,
            str(export_script),
            "--out-zip",
            str(zip_path),
            "--include-audit-logs",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert export_proc.returncode == 0, export_proc.stderr
    assert zip_path.is_file()

    verify_proc = subprocess.run(
        [sys.executable, str(verify_script), "--zip-path", str(zip_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_proc.returncode == 0, verify_proc.stdout + verify_proc.stderr
    verify_report = json.loads(verify_proc.stdout)
    assert verify_report["status"] == "PASS"
    assert verify_report["o1_customer_records_excluded"] is True
    assert verify_report["audit_logs_included"] is True

    # Tamper 1: modify passages.csv content (SHA-256 mismatch)
    tampered_sha_zip = tmp_path / "tampered_sha.zip"
    with (
        zipfile.ZipFile(zip_path, "r") as src_zf,
        zipfile.ZipFile(tampered_sha_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst_zf,
    ):
        for info in src_zf.infolist():
            data = src_zf.read(info.filename)
            if info.filename == "passages.csv":
                data = data + b"tampered\n"
            dst_zf.writestr(info, data)

    tamper_proc = subprocess.run(
        [sys.executable, str(verify_script), "--zip-path", str(tampered_sha_zip)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tamper_proc.returncode == 1
    assert json.loads(tamper_proc.stdout)["status"] == "FAIL"

    # Tamper 2: set o1_customer_records_excluded to false
    tampered_o1_zip = tmp_path / "tampered_o1.zip"
    with (
        zipfile.ZipFile(zip_path, "r") as src_zf,
        zipfile.ZipFile(tampered_o1_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst_zf,
    ):
        for info in src_zf.infolist():
            data = src_zf.read(info.filename)
            if info.filename == "manifest.json":
                manifest = json.loads(data.decode("utf-8"))
                manifest["o1_customer_records_excluded"] = False
                data = json.dumps(manifest).encode("utf-8")
            dst_zf.writestr(info, data)

    tamper_o1_proc = subprocess.run(
        [sys.executable, str(verify_script), "--zip-path", str(tampered_o1_zip)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tamper_o1_proc.returncode == 1
    assert json.loads(tamper_o1_proc.stdout)["status"] == "FAIL"

    # Tamper 3: inject an unmanifested extra file (e.g. o1_leak.csv) into the ZIP
    tampered_extra_zip = tmp_path / "tampered_extra.zip"
    with (
        zipfile.ZipFile(zip_path, "r") as src_zf,
        zipfile.ZipFile(tampered_extra_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst_zf,
    ):
        for info in src_zf.infolist():
            dst_zf.writestr(info, src_zf.read(info.filename))
        dst_zf.writestr("o1_leak.csv", b"customer_id,phone\nCUST-1,0901234567\n")

    tamper_extra_proc = subprocess.run(
        [sys.executable, str(verify_script), "--zip-path", str(tampered_extra_zip)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tamper_extra_proc.returncode == 1
    extra_report = json.loads(tamper_extra_proc.stdout)
    assert extra_report["status"] == "FAIL"
    assert any("o1_leak.csv" in err for err in extra_report["errors"])


def test_audit_service_validate_token_budget_delegates_to_shared_guard() -> None:
    """AuditService.validate_token_budget delegates to shared guard and preserves contract."""
    svc = AuditService()
    ok = svc.validate_token_budget(input_tokens=5000, instruction_tokens=1000, output_tokens=900)
    assert ok.allowed is True
    assert ok.total_input_tokens == 6000
    assert ok.silent_truncation_permitted is False

    denied = svc.validate_token_budget(
        input_tokens=5500,
        instruction_tokens=600,
        output_tokens=100,
        raise_on_exceed=False,
    )
    assert denied.allowed is False
    assert denied.reason is not None

    with pytest.raises(QuotaExceeded, match="input token cap exceeded"):
        svc.validate_token_budget(input_tokens=5500, instruction_tokens=600, output_tokens=100)
