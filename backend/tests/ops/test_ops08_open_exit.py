"""OPS 08 tests: Open-format ZIP exit export, RBAC/SEC 01 filtering, and Neutral Verifier."""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import stat
import subprocess
import sys
import unicodedata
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
from scripts.verify_open_export_neutral import (  # noqa: E402
    MAX_ENTRY_BYTES,
    MAX_TOTAL_UNCOMPRESSED_BYTES,
    verify_open_export_zip,
)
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
                expected_counts = (
                    {
                        "passages": 2,
                        "critical_fields": 2,
                        "referrals": 1,
                        "policy_lifecycle_events": 2,
                    }
                    if role in (UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER)
                    else {
                        "passages": 1,
                        "critical_fields": 1,
                        "referrals": 0,
                        "policy_lifecycle_events": 1,
                    }
                )
                assert r_manifest.json()["record_counts"] == expected_counts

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


@pytest.mark.asyncio
async def test_ops08_critical_fields_csv_includes_exception_and_required_documents() -> None:
    """REV-08: critical_fields.csv exports exception_condition and required_documents sanitized."""
    session = _create_seeded_session()
    cf_public = session.get(CriticalField, "CF-PUBLIC")
    assert cf_public is not None
    cf_public.exception_condition = "=VIP_EXCEPTION(A1)"
    cf_public.required_documents = "+Phieu de xuat; Hop dong B2B"
    cf_admin = session.get(CriticalField, "CF-ADMIN-ONLY")
    assert cf_admin is not None
    cf_admin.exception_condition = "Can giam doc duyet"
    cf_admin.required_documents = None
    session.commit()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.get(
                "/api/v1/audit/export-open/bundle",
                headers=_bearer_headers(UserRole.ADMINISTRATOR),
            )
            assert resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
                reader = csv.DictReader(
                    io.StringIO(zf.read("critical_fields.csv").decode("utf-8"), newline="")
                )
                assert reader.fieldnames is not None
                assert "exception_condition" in reader.fieldnames
                assert "required_documents" in reader.fieldnames
                assert len(reader.fieldnames) == 19
                rows_by_id = {row["id"]: row for row in reader}

                assert rows_by_id["CF-PUBLIC"]["exception_condition"] == "'=VIP_EXCEPTION(A1)"
                assert (
                    rows_by_id["CF-PUBLIC"]["required_documents"]
                    == "'+Phieu de xuat; Hop dong B2B"
                )
                assert rows_by_id["CF-ADMIN-ONLY"]["exception_condition"] == "Can giam doc duyet"
                assert rows_by_id["CF-ADMIN-ONLY"]["required_documents"] == ""
    finally:
        app.dependency_overrides.clear()
        session.close()


@pytest.mark.asyncio
async def test_ops08_export_redacts_pii_in_referrals_and_feedback_jsonl() -> None:
    """LOW-01: OPS 08 export defensively redacts PII in referrals and feedback JSONL."""
    session = _create_seeded_session()
    ref = session.get(LocalReferral, "REF-01")
    assert ref is not None
    ref.question_summary = "Khach 0901234567 hoi muc chiet khau"
    ref.hold_reason = "HOLD_ANS06 lien he 0912345678 hoac CCCD 079099001234"
    ref.minimal_context = {
        "scope": "company:SN",
        "customer_email": "khach.vip@example.com",
        "notes": ["Goi 0987654321", {"tax_id": "001099001122"}],
    }
    ref.owner_response = "Phan hoi gui mail audit.person@example.com"
    ref.resolution_note = "Da xu ly qua so +84901234567"

    fb = session.get(FeedbackCandidate, "FB-01")
    assert fb is not None
    fb.unanswered_topic = "Chinh sach cho khach@example.com"
    fb.comment = "Can bo sung, SDT 0908887776 CCCD 123456789"
    session.commit()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.get(
                "/api/v1/audit/export-open/bundle",
                headers=_bearer_headers(UserRole.PRIVACY_SECURITY_OWNER),
            )
            assert resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
                ref_raw = zf.read("referrals.jsonl").decode("utf-8")
                fb_raw = zf.read("feedback_candidates.jsonl").decode("utf-8")

                for raw_pii in (
                    "0901234567",
                    "0912345678",
                    "079099001234",
                    "khach.vip@example.com",
                    "0987654321",
                    "001099001122",
                    "audit.person@example.com",
                    "+84901234567",
                    "khach@example.com",
                    "0908887776",
                    "123456789",
                ):
                    assert raw_pii not in ref_raw
                    assert raw_pii not in fb_raw

                ref_obj = json.loads(ref_raw.splitlines()[0])
                assert ref_obj["target_owner"] == "policy_owner@songnhat.vn"
                assert "[REDACTED_PHONE]" in ref_obj["question_summary"]
                assert ref_obj["hold_reason"].startswith("HOLD_ANS06")
                assert "[REDACTED_PHONE]" in ref_obj["hold_reason"]
                assert "[REDACTED_ID]" in ref_obj["hold_reason"]
                assert ref_obj["minimal_context"]["customer_email"] == "[REDACTED_EMAIL]"
                assert ref_obj["minimal_context"]["notes"][0] == "Goi [REDACTED_PHONE]"
                assert ref_obj["minimal_context"]["notes"][1]["tax_id"] == "[REDACTED_ID]"
                assert "[REDACTED_EMAIL]" in ref_obj["owner_response"]
                assert "[REDACTED_PHONE]" in ref_obj["resolution_note"]

                fb_obj = json.loads(fb_raw.splitlines()[0])
                assert fb_obj["unanswered_topic"] == "Chinh sach cho [REDACTED_EMAIL]"
                assert "[REDACTED_PHONE]" in fb_obj["comment"]
                assert "[REDACTED_ID]" in fb_obj["comment"]
    finally:
        app.dependency_overrides.clear()
        session.close()


def _write_minimal_manifest_zip(
    zip_path: Path,
    extra_entries: list[tuple[zipfile.ZipInfo | str, bytes]],
    *,
    corrupt_manifest: bool = False,
) -> None:
    payload = b"rows\n1\n"
    manifest = {
        "schema_version": "2.0",
        "format": "open_zip_utf8_csv_jsonl",
        "timezone": "Asia/Ho_Chi_Minh",
        "exported_at_vn": "2026-01-01T00:00:00+07:00",
        "exported_by_role": "administrator",
        "o1_customer_records_excluded": True,
        "audit_logs_included": False,
        "files": [
            {
                "path": "passages.csv",
                "format": "csv",
                "rows": 1,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        ],
    }
    manifest_bytes = b"{not-json" if corrupt_manifest else json.dumps(manifest).encode("utf-8")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("passages.csv", payload)
        for name_or_info, data in extra_entries:
            if isinstance(name_or_info, zipfile.ZipInfo):
                zf.writestr(name_or_info, data)
            else:
                entry_info = zipfile.ZipInfo("placeholder", date_time=(2026, 1, 1, 0, 0, 0))
                entry_info.filename = name_or_info
                entry_info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(entry_info, data)


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "../evil.txt",
        "nested/../../evil.txt",
        "foo\\..\\bar.txt",
        "/etc/passwd",
        "\\Windows\\win.ini",
        "C:evil.txt",
        "D:\\evil.txt",
    ],
)
def test_verify_open_export_neutral_rejects_path_traversal_before_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unsafe_name: str,
) -> None:
    """SEC MED-02: reject traversal, absolute paths, and drive letters before payload reads."""
    bad_zip = tmp_path / "traversal.zip"
    _write_minimal_manifest_zip(bad_zip, [(unsafe_name, b"evil")], corrupt_manifest=True)

    def _forbid_open(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.open must not be called when preflight metadata fails.")

    def _forbid_read(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.read must not be called when preflight metadata fails.")

    monkeypatch.setattr(zipfile.ZipFile, "open", _forbid_open)
    monkeypatch.setattr(zipfile.ZipFile, "read", _forbid_read)

    passed, report = verify_open_export_zip(bad_zip)
    assert passed is False
    assert report["status"] == "FAIL"
    errors = report["errors"]
    assert isinstance(errors, list) and errors
    normalized_name = unsafe_name.replace("\\", "/")
    assert any(unsafe_name in str(err) or normalized_name in str(err) for err in errors)


def test_verify_open_export_neutral_rejects_relative_backslash_before_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC MED-02: reject relative backslash ZIP entries (e.g. sub\\file.txt) before reading."""
    bad_zip = tmp_path / "backslash.zip"
    _write_minimal_manifest_zip(bad_zip, [("sub\\file.txt", b"data")], corrupt_manifest=True)

    def _forbid_open(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.open must not be called when backslash entry exists.")

    def _forbid_read(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.read must not be called when backslash entry exists.")

    monkeypatch.setattr(zipfile.ZipFile, "open", _forbid_open)
    monkeypatch.setattr(zipfile.ZipFile, "read", _forbid_read)

    passed, report = verify_open_export_zip(bad_zip)
    assert passed is False
    assert report["status"] == "FAIL"
    errors = report["errors"]
    assert isinstance(errors, list) and errors
    assert any("backslash" in str(err).lower() for err in errors)


def test_verify_open_export_neutral_rejects_symlink_before_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC MED-02: reject symlink ZipInfo entries before reading any payload."""
    symlink_zip = tmp_path / "symlink.zip"
    sym_info = zipfile.ZipInfo("leak_link")
    sym_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    _write_minimal_manifest_zip(symlink_zip, [(sym_info, b"/etc/passwd")], corrupt_manifest=True)

    def _forbid_open(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.open must not be called when symlink entry exists.")

    monkeypatch.setattr(zipfile.ZipFile, "open", _forbid_open)

    passed, report = verify_open_export_zip(symlink_zip)
    assert passed is False
    assert report["status"] == "FAIL"
    errors = report["errors"]
    assert isinstance(errors, list) and errors
    assert any("symlink" in str(err).lower() for err in errors)


def test_verify_open_export_neutral_rejects_zip_bomb_entry_and_total_caps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC MED-02: reject oversized entry (>50MB) and cumulative archive (>200MB) before reading."""
    # 1) Single entry exceeding MAX_ENTRY_BYTES (50 MiB)
    entry_bomb_zip = tmp_path / "entry_bomb.zip"
    oversized_payload = b"\x00" * (MAX_ENTRY_BYTES + 1)
    _write_minimal_manifest_zip(
        entry_bomb_zip,
        [("bomb.bin", oversized_payload)],
        corrupt_manifest=True,
    )

    # 2) Multiple entries under MAX_ENTRY_BYTES with total > MAX_TOTAL_UNCOMPRESSED_BYTES
    total_bomb_zip = tmp_path / "total_bomb.zip"
    chunk_size = 45 * 1024 * 1024
    assert chunk_size <= MAX_ENTRY_BYTES
    assert chunk_size * 5 > MAX_TOTAL_UNCOMPRESSED_BYTES
    chunk_payload = b"\x00" * chunk_size
    _write_minimal_manifest_zip(
        total_bomb_zip,
        [(f"chunk_{idx}.bin", chunk_payload) for idx in range(5)],
        corrupt_manifest=True,
    )

    def _forbid_open(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ZipFile.open must not be called on ZIP bomb preflight failure.")

    monkeypatch.setattr(zipfile.ZipFile, "open", _forbid_open)

    passed_entry, report_entry = verify_open_export_zip(entry_bomb_zip)
    assert passed_entry is False
    assert report_entry["status"] == "FAIL"
    entry_errors = report_entry["errors"]
    assert isinstance(entry_errors, list) and entry_errors
    assert any("exceeds limit" in str(err) for err in entry_errors)

    passed_total, report_total = verify_open_export_zip(total_bomb_zip)
    assert passed_total is False
    assert report_total["status"] == "FAIL"
    total_errors = report_total["errors"]
    assert isinstance(total_errors, list) and total_errors
    assert any("Cumulative uncompressed ZIP size" in str(err) for err in total_errors)


@pytest.mark.asyncio
async def test_ops08_k_anonymity_distinct_actors_manifest_and_bundle_parity() -> None:
    """M-08: OPS 08 manifest & bundle enforce k>=5 distinct actors for non-full-exit roles."""
    session = _create_seeded_session()
    # Clear baseline REF-01 / FB-01 so we control exact cohort counts cleanly.
    session.query(LocalReferral).delete()
    session.query(FeedbackCandidate).delete()
    session.commit()

    async def _override_get_db() -> AsyncIterator[_AsyncSessionAdapter]:
        yield _AsyncSessionAdapter(session)

    def _read_jsonl_lines(zip_bytes: bytes, filename: str) -> list[dict[str, object]]:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            raw = zf.read(filename).decode("utf-8").strip()
            return [json.loads(line) for line in raw.splitlines() if line.strip()]

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Phase 1: 1 user submits 6 referrals + 6 feedbacks (variants) + 2 blank actors.
            same_actor_variants = [
                "User-Solo",
                "user-solo",
                "  USER-SOLO  ",
                "user-solo\t",
                "User-Solo",
                "user-solo",
            ]
            for idx, actor in enumerate(same_actor_variants):
                session.add(
                    LocalReferral(
                        id=f"REF-SOLO-{idx}",
                        task_id=f"TASK-SOLO-{idx}",
                        requester_id=actor,
                        owner_role="policy_owner",
                        target_owner="policy_owner@songnhat.vn",
                        policy_family="commercial_quoting_approval",
                        question_summary=f"Solo referral {idx}",
                        minimal_context={},
                        status="referred",
                    )
                )
                session.add(
                    FeedbackCandidate(
                        id=f"FB-SOLO-{idx}",
                        task_id=f"TASK-FB-SOLO-{idx}",
                        reporter_id=actor,
                        reason="missing_source",
                        unanswered_topic="Ngoại lệ chiết khấu B2B",
                        comment="Góp ý lặp của 1 người.",
                    )
                )
            for blank_idx, blank_actor in enumerate(("", "   ")):
                session.add(
                    LocalReferral(
                        id=f"REF-BLANK-{blank_idx}",
                        task_id=f"TASK-BLANK-{blank_idx}",
                        requester_id=blank_actor,
                        owner_role="policy_owner",
                        target_owner="policy_owner@songnhat.vn",
                        policy_family="commercial_quoting_approval",
                        question_summary="Blank requester",
                        minimal_context={},
                        status="referred",
                    )
                )
                session.add(
                    FeedbackCandidate(
                        id=f"FB-BLANK-{blank_idx}",
                        task_id=f"TASK-FB-BLANK-{blank_idx}",
                        reporter_id=blank_actor,
                        reason="missing_source",
                        unanswered_topic="Ngoại lệ chiết khấu B2B",
                        comment="Blank reporter.",
                    )
                )
            session.commit()

            for role in (UserRole.POLICY_OWNER, UserRole.STEWARD):
                headers = _bearer_headers(role)
                m = (await client.get("/api/v1/audit/export-open", headers=headers)).json()
                b = await client.get("/api/v1/audit/export-open/bundle", headers=headers)
                assert m["record_counts"]["referrals"] == 0
                assert m["record_counts"]["policy_lifecycle_events"] == 1
                assert _read_jsonl_lines(b.content, "referrals.jsonl") == []
                assert _read_jsonl_lines(b.content, "feedback_candidates.jsonl") == []
                assert len(_read_jsonl_lines(b.content, "policy_lifecycle_events.jsonl")) == 1

            for role in (UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER):
                headers = _bearer_headers(role)
                m = (await client.get("/api/v1/audit/export-open", headers=headers)).json()
                b = await client.get("/api/v1/audit/export-open/bundle", headers=headers)
                assert m["record_counts"]["referrals"] == 8
                assert m["record_counts"]["policy_lifecycle_events"] == 2
                assert len(_read_jsonl_lines(b.content, "referrals.jsonl")) == 8
                assert len(_read_jsonl_lines(b.content, "feedback_candidates.jsonl")) == 8
                assert len(_read_jsonl_lines(b.content, "policy_lifecycle_events.jsonl")) == 2

            # Phase 2: Add 3 more distinct users (4 distinct users x >10 rows) -> suppressed.
            for u_idx in range(2, 5):
                for dup in range(2):
                    session.add(
                        LocalReferral(
                            id=f"REF-U{u_idx}-{dup}",
                            task_id=f"TASK-U{u_idx}-{dup}",
                            requester_id=f"distinct-user-{u_idx}",
                            owner_role="policy_owner",
                            target_owner="policy_owner@songnhat.vn",
                            policy_family="commercial_quoting_approval",
                            question_summary=f"User {u_idx} ref {dup}",
                            minimal_context={},
                            status="referred",
                        )
                    )
                    session.add(
                        FeedbackCandidate(
                            id=f"FB-U{u_idx}-{dup}",
                            task_id=f"TASK-FB-U{u_idx}-{dup}",
                            reporter_id=f"distinct-user-{u_idx}",
                            reason="missing_source",
                            unanswered_topic=unicodedata.normalize(
                                "NFD", "Ngoại lệ chiết khấu B2B"
                            ),
                            comment="Góp ý chưa đủ k=5 người.",
                        )
                    )
            session.commit()

            po_headers = _bearer_headers(UserRole.POLICY_OWNER)
            m4 = (await client.get("/api/v1/audit/export-open", headers=po_headers)).json()
            b4 = await client.get("/api/v1/audit/export-open/bundle", headers=po_headers)
            assert m4["record_counts"]["referrals"] == 0
            assert _read_jsonl_lines(b4.content, "referrals.jsonl") == []
            assert _read_jsonl_lines(b4.content, "feedback_candidates.jsonl") == []

            # Phase 3: Add 5th distinct user (plus an isolated 1-user cohort that must stay hidden).
            session.add_all(
                [
                    LocalReferral(
                        id="REF-U5",
                        task_id="TASK-U5",
                        requester_id="distinct-user-5",
                        owner_role="policy_owner",
                        target_owner="policy_owner@songnhat.vn",
                        policy_family="commercial_quoting_approval",
                        question_summary="5th distinct requester clears k=5",
                        minimal_context={},
                        status="referred",
                    ),
                    LocalReferral(
                        id="REF-TINY-COHORT",
                        task_id="TASK-TINY-COHORT",
                        requester_id="distinct-user-5",
                        owner_role="policy_owner",
                        target_owner="policy_owner@songnhat.vn",
                        policy_family="service_warranty_routing",
                        question_summary="Single-user cohort must stay hidden",
                        minimal_context={},
                        status="referred",
                    ),
                    FeedbackCandidate(
                        id="FB-U5",
                        task_id="TASK-FB-U5",
                        reporter_id="distinct-user-5",
                        reason="missing_source",
                        unanswered_topic="  ngoại  lệ   chiết khấu B2B  ",
                        comment="5th distinct reporter clears k=5.",
                    ),
                    FeedbackCandidate(
                        id="FB-TINY-COHORT",
                        task_id="TASK-FB-TINY",
                        reporter_id="distinct-user-5",
                        reason="wrong_scope",
                        unanswered_topic="Chủ đề 1 người báo",
                        comment="Must remain suppressed.",
                    ),
                ]
            )
            session.commit()

            # commercial_quoting_approval now has 5 distinct requesters across 15 rows (6+2+6+1).
            # service_warranty_routing has 1 requester -> excluded for non-full-exit.
            for role in (UserRole.POLICY_OWNER, UserRole.STEWARD):
                headers = _bearer_headers(role)
                m5 = (await client.get("/api/v1/audit/export-open", headers=headers)).json()
                b5 = await client.get("/api/v1/audit/export-open/bundle", headers=headers)
                exported_refs = _read_jsonl_lines(b5.content, "referrals.jsonl")
                exported_fbs = _read_jsonl_lines(b5.content, "feedback_candidates.jsonl")
                assert m5["record_counts"]["referrals"] == 15
                assert len(exported_refs) == 15
                assert all(r["id"] != "REF-TINY-COHORT" for r in exported_refs)
                assert len(exported_fbs) == 15
                assert all(fb["id"] != "FB-TINY-COHORT" for fb in exported_fbs)
    finally:
        app.dependency_overrides.clear()
        session.close()
