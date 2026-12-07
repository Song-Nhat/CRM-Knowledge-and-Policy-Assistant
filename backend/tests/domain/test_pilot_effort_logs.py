"""TDD tests for Gate G3 Pilot Effort Logs API and privileged 7-state retrieval status filter."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from src.db import Base, get_db
from src.main import app
from src.modules.audit.models import PilotEffortLog
from src.modules.knowledge.models import Document, DocumentVersion, Passage
from src.shared.auth import AuthenticatedUser, create_access_token, get_current_user
from src.shared.enums import PolicyLifecycleStatus, UserRole

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class _AsyncSessionAdapter:
    """Wrap synchronous in-memory SQLite session for FastAPI AsyncSession dependency injection."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: Any) -> Any:
        return self.session.execute(statement)

    async def get(self, entity: Any, identity: Any) -> Any:
        return self.session.get(entity, identity)

    def add(self, entity: Any) -> None:
        self.session.add(entity)

    async def commit(self) -> None:
        self.session.commit()

    async def refresh(self, entity: Any) -> None:
        self.session.refresh(entity)


@contextmanager
def _override_sqlite_db(tables: list[Any]) -> Iterator[Session]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=tables)
    session = Session(engine)
    adapter = _AsyncSessionAdapter(session)

    async def _get_test_db():
        yield adapter

    app.dependency_overrides[get_db] = _get_test_db
    try:
        yield session
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()
        engine.dispose()


def _auth_headers(
    user_id: str,
    role: UserRole,
    *,
    audiences: frozenset[str] | None = None,
) -> dict[str, str]:
    user = AuthenticatedUser(
        user_id=user_id,
        email=f"{user_id}@songnhat.vn",
        roles=frozenset({role}),
        allowed_audiences=audiences or frozenset({role.value}),
    )
    return {"Authorization": f"Bearer {create_access_token(user)}"}


@pytest.mark.asyncio
async def test_create_effort_log_and_summary_metrics() -> None:
    """POST /effort-logs computes total_seconds, is_lost_effort, and GET summary aggregates all."""
    with _override_sqlite_db([PilotEffortLog.__table__]):
        reader_headers = _auth_headers("reader-1", UserRole.READER)
        admin_headers = _auth_headers("admin-1", UserRole.ADMINISTRATOR)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Resolved with zero rework -> is_lost_effort=False
            r1 = await client.post(
                "/api/v1/audit/effort-logs",
                headers=reader_headers,
                json={
                    "task_id": "TASK-001",
                    "answer_package_id": "ANS-001",
                    "pilot_arm": "arm_b_ckpa",
                    "outcome": "resolved",
                    "lookup_seconds": 25,
                    "verify_seconds": 15,
                    "manual_rework_seconds": 0,
                    "note": "Tra cứu nhanh, đúng điều khoản.",
                },
            )
            assert r1.status_code == 201, r1.text
            d1 = r1.json()
            assert d1["id"].startswith("EFF-")
            assert d1["actor_id"] == "reader-1"
            assert d1["total_seconds"] == 40
            assert d1["is_lost_effort"] is False
            assert d1["created_at"].endswith("+07:00")

            # 2. Same task_id retried, resolved with manual rework -> is_lost_effort=True
            r2 = await client.post(
                "/api/v1/audit/effort-logs",
                headers=reader_headers,
                json={
                    "task_id": "TASK-001",
                    "pilot_arm": "arm_b_ckpa",
                    "outcome": "resolved",
                    "lookup_seconds": 20,
                    "verify_seconds": 10,
                    "manual_rework_seconds": 30,
                },
            )
            assert r2.status_code == 201
            assert r2.json()["total_seconds"] == 60
            assert r2.json()["is_lost_effort"] is True

            # 3. Second distinct task, manual fallback (Arm A) -> is_lost_effort=True
            r3 = await client.post(
                "/api/v1/audit/effort-logs",
                headers=reader_headers,
                json={
                    "task_id": "TASK-002",
                    "pilot_arm": "arm_a_manual",
                    "outcome": "manual_lookup_needed",
                    "lookup_seconds": 120,
                    "verify_seconds": 40,
                    "manual_rework_seconds": 20,
                },
            )
            assert r3.status_code == 201
            assert r3.json()["total_seconds"] == 180
            assert r3.json()["is_lost_effort"] is True

            # Reject unknown extra fields (extra="forbid")
            r_extra = await client.post(
                "/api/v1/audit/effort-logs",
                headers=reader_headers,
                json={
                    "task_id": "TASK-003",
                    "outcome": "resolved",
                    "lookup_seconds": 10,
                    "unexpected_field": "nope",
                },
            )
            assert r_extra.status_code == 422

            # Summary covers all 3 rows even when limit=1
            res = await client.get(
                "/api/v1/audit/effort-logs",
                headers=admin_headers,
                params={"limit": 1},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["timezone"] == "Asia/Ho_Chi_Minh"
            assert len(body["items"]) == 1
            summary = body["summary"]
            assert summary["distinct_tasks"] == 2
            assert summary["total_logs"] == 3
            assert summary["avg_total_seconds"] == round((40 + 60 + 180) / 3, 2)
            assert summary["resolved_count"] == 2
            assert summary["resolved_rate"] == round(2 / 3, 4)
            assert summary["lost_effort_count"] == 2
            assert summary["total_lost_seconds"] == 30 + 180
            assert summary["by_outcome"] == {
                "resolved": 2,
                "needs_referral": 0,
                "manual_lookup_needed": 1,
                "unused_or_abandoned": 0,
            }

            # Filter by pilot_arm & outcome & date range
            today_vn = datetime.now(VN_TZ).date()
            filtered = await client.get(
                "/api/v1/audit/effort-logs",
                headers=admin_headers,
                params={
                    "pilot_arm": "arm_a_manual",
                    "outcome": "manual_lookup_needed",
                    "date_from": today_vn.isoformat(),
                    "date_to": today_vn.isoformat(),
                },
            )
            assert filtered.status_code == 200
            assert filtered.json()["summary"]["total_logs"] == 1
            assert filtered.json()["items"][0]["task_id"] == "TASK-002"

            tomorrow_vn = today_vn + timedelta(days=1)
            empty_date = await client.get(
                "/api/v1/audit/effort-logs",
                headers=admin_headers,
                params={"date_from": tomorrow_vn.isoformat()},
            )
            assert empty_date.status_code == 200
            assert empty_date.json()["summary"]["total_logs"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pii_note",
    [
        "Khách hàng gọi số 0912345678 hỏi chiết khấu",
        "Liên hệ email nguyen.van.a@example.vn để xác nhận",
        "CCCD khách hàng 079095001234 cần đối chiếu",
    ],
)
async def test_reject_pii_in_effort_note_persists_zero_rows(pii_note: str) -> None:
    """SEC 02: PII (phone, email, CCCD/MST) in effort note returns 422 and persists 0 rows."""
    with _override_sqlite_db([PilotEffortLog.__table__]) as session:
        headers = _auth_headers("reader-pii", UserRole.READER)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/audit/effort-logs",
                headers=headers,
                json={
                    "task_id": "TASK-PII",
                    "outcome": "resolved",
                    "lookup_seconds": 30,
                    "note": pii_note,
                },
            )
            assert resp.status_code == 422
            assert "SEC 02" in resp.json()["detail"]

        rows = session.execute(select(PilotEffortLog)).scalars().all()
        assert rows == []


@pytest.mark.asyncio
async def test_effort_logs_rbac_and_sod_isolation() -> None:
    """Readers see own rows only & 403 on CSV; privileged see all; evaluator gets 403 on POST."""
    with _override_sqlite_db([PilotEffortLog.__table__]):
        reader_a = _auth_headers("reader-a", UserRole.READER)
        reader_b = _auth_headers("reader-b", UserRole.READER)
        handler = _auth_headers("handler-1", UserRole.REFERRAL_HANDLER)
        admin = _auth_headers("admin-1", UserRole.ADMINISTRATOR)
        owner = _auth_headers("owner-1", UserRole.POLICY_OWNER)
        steward = _auth_headers("steward-1", UserRole.STEWARD)
        sec_owner = _auth_headers("sec-1", UserRole.PRIVACY_SECURITY_OWNER)
        evaluator = _auth_headers("eval-s4", UserRole.INDEPENDENT_EVALUATOR)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for hdr, tid in ((reader_a, "TASK-A"), (reader_b, "TASK-B"), (handler, "TASK-H")):
                r = await client.post(
                    "/api/v1/audit/effort-logs",
                    headers=hdr,
                    json={"task_id": tid, "outcome": "resolved", "lookup_seconds": 15},
                )
                assert r.status_code == 201

            # SoD: independent_evaluator MUST be denied POST (403)
            r_sod = await client.post(
                "/api/v1/audit/effort-logs",
                headers=evaluator,
                json={"task_id": "TASK-EVAL", "outcome": "resolved", "lookup_seconds": 10},
            )
            assert r_sod.status_code == 403

            # Non-privileged see only own rows & 403 on export.csv
            for hdr, expected_task in (
                (reader_a, "TASK-A"),
                (reader_b, "TASK-B"),
                (handler, "TASK-H"),
            ):
                listed = await client.get("/api/v1/audit/effort-logs", headers=hdr)
                assert listed.status_code == 200
                items = listed.json()["items"]
                assert [item["task_id"] for item in items] == [expected_task]

                csv_denied = await client.get("/api/v1/audit/effort-logs/export.csv", headers=hdr)
                assert csv_denied.status_code == 403

            # All 5 privileged roles see all 3 rows and can export CSV
            for priv_hdr in (admin, owner, steward, sec_owner, evaluator):
                listed = await client.get("/api/v1/audit/effort-logs", headers=priv_hdr)
                assert listed.status_code == 200
                assert listed.json()["summary"]["total_logs"] == 3

                csv_ok = await client.get("/api/v1/audit/effort-logs/export.csv", headers=priv_hdr)
                assert csv_ok.status_code == 200


@pytest.mark.asyncio
async def test_effort_logs_csv_export_format_formula_neutralization_and_vn_tz() -> None:
    """CSV export is UTF-8 RFC 4180 with exact headers, formula neutralization, and +07:00 TS."""
    with _override_sqlite_db([PilotEffortLog.__table__]):
        reader_headers = _auth_headers("reader-csv", UserRole.READER)
        owner_headers = _auth_headers("owner-csv", UserRole.POLICY_OWNER)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            notes = (
                "=SUM(A1:A5)",
                "+cmd|' /C calc'!A0",
                "-2+3",
                "@HYPERLINK(1)",
                "Bình thường, có dấu",
            )
            for idx, formula_note in enumerate(notes, start=1):
                r = await client.post(
                    "/api/v1/audit/effort-logs",
                    headers=reader_headers,
                    json={
                        "task_id": f"TASK-CSV-{idx}",
                        "outcome": "needs_referral" if idx == 1 else "resolved",
                        "lookup_seconds": 10 * idx,
                        "note": formula_note,
                    },
                )
                assert r.status_code == 201

            resp = await client.get(
                "/api/v1/audit/effort-logs/export.csv",
                headers=owner_headers,
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/csv")
            assert "utf-8" in resp.headers["content-type"].lower()
            raw_text = resp.content.decode("utf-8")
            assert "\r\n" not in raw_text

            parsed = list(csv.reader(io.StringIO(raw_text)))
            assert parsed[0] == [
                "id",
                "task_id",
                "answer_package_id",
                "actor_id",
                "pilot_arm",
                "outcome",
                "lookup_seconds",
                "verify_seconds",
                "manual_rework_seconds",
                "total_seconds",
                "is_lost_effort",
                "note",
                "created_at_vn",
            ]
            assert len(parsed) == 6
            notes_by_task = {row[1]: row[11] for row in parsed[1:]}
            assert notes_by_task["TASK-CSV-1"] == "'=SUM(A1:A5)"
            assert notes_by_task["TASK-CSV-2"] == "'+cmd|' /C calc'!A0"
            assert notes_by_task["TASK-CSV-3"] == "'-2+3"
            assert notes_by_task["TASK-CSV-4"] == "'@HYPERLINK(1)"
            assert notes_by_task["TASK-CSV-5"] == "Bình thường, có dấu"
            for row in parsed[1:]:
                assert row[12].endswith("+07:00")


@pytest.mark.asyncio
async def test_retrieval_search_privileged_7_state_filter_and_reader_fail_closed() -> None:
    """Privileged roles can filter draft/withdrawn; reader always gets [] (SEC 01 fail-closed)."""
    tables = [Document.__table__, DocumentVersion.__table__, Passage.__table__]
    with _override_sqlite_db(tables) as session:
        now_utc = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
        doc = Document(
            id="DOC-G3",
            title="Quy chế chiết khấu thương mại",
            policy_family="commercial_quoting_approval",
            authority_tier="policy",
            owner="policy-owner",
            source_ref="QC-G3-2026",
        )
        session.add(doc)

        versions_and_passages = [
            ("VER-EFF", "PAS-EFF", PolicyLifecycleStatus.EFFECTIVE, "reader,policy_owner"),
            ("VER-DFT", "PAS-DFT", PolicyLifecycleStatus.DRAFT, "reader,policy_owner"),
            ("VER-DFT-ADM", "PAS-DFT-ADM", PolicyLifecycleStatus.DRAFT, "administrator"),
            ("VER-WTD", "PAS-WTD", PolicyLifecycleStatus.WITHDRAWN, "reader,policy_owner"),
        ]
        for ver_id, pas_id, status_enum, audience in versions_and_passages:
            session.add(
                DocumentVersion(
                    id=ver_id,
                    document_id="DOC-G3",
                    recorded_at=now_utc,
                    effective_from=now_utc - timedelta(days=5),
                    effective_to=None,
                    status=status_enum.value,
                )
            )
            session.add(
                Passage(
                    id=pas_id,
                    document_id="DOC-G3",
                    document_version_id=ver_id,
                    title=f"Chính sách chiết khấu {status_enum.value}",
                    content="Quy định chiết khấu thương mại cho đơn hàng B2B.",
                    source_ref="QC-G3-2026",
                    page_number=1,
                    clause_ref="Điều 2",
                    language="vi",
                    scope="all",
                    audience=audience,
                    status=status_enum.value,
                    has_essential_attachments=True,
                    is_tombstoned=False,
                )
            )
        session.commit()

        owner_headers = _auth_headers("p2-owner", UserRole.POLICY_OWNER)
        reader_headers = _auth_headers("p4-reader", UserRole.READER)
        gov_date = date(2026, 12, 5).isoformat()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Policy owner can filter draft (respects RBAC: excludes administrator-only draft)
            owner_draft = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={
                    "query": "chiết khấu thương mại",
                    "governing_date": gov_date,
                    "statuses": ["draft"],
                },
            )
            assert owner_draft.status_code == 200
            assert [p["passage_id"] for p in owner_draft.json()["passages"]] == ["PAS-DFT"]

            # 2. Policy owner can filter withdrawn
            owner_withdrawn = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={
                    "query": "chiết khấu thương mại",
                    "governing_date": gov_date,
                    "statuses": ["withdrawn"],
                },
            )
            assert owner_withdrawn.status_code == 200
            assert [p["passage_id"] for p in owner_withdrawn.json()["passages"]] == ["PAS-WTD"]

            # 3. Default search (no statuses) for policy_owner still returns ONLY effective
            #    (and verifies privileged status queries never polluted retrieval cache!)
            owner_default = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={"query": "chiết khấu thương mại", "governing_date": gov_date},
            )
            assert owner_default.status_code == 200
            assert [p["passage_id"] for p in owner_default.json()["passages"]] == ["PAS-EFF"]

            # 4. Reader requesting draft or withdrawn ALWAYS gets [] (SEC 01 fail-closed)
            for forbidden_status in ("draft", "withdrawn"):
                reader_forbidden = await client.post(
                    "/api/v1/retrieval/search",
                    headers=reader_headers,
                    json={
                        "query": "chiết khấu thương mại",
                        "governing_date": gov_date,
                        "statuses": [forbidden_status],
                    },
                )
                assert reader_forbidden.status_code == 200
                assert reader_forbidden.json()["passages"] == []

            # 5. Reader requesting effective gets only effective passage
            reader_effective = await client.post(
                "/api/v1/retrieval/search",
                headers=reader_headers,
                json={
                    "query": "chiết khấu thương mại",
                    "governing_date": gov_date,
                    "statuses": ["effective"],
                },
            )
            assert reader_effective.status_code == 200
            assert [p["passage_id"] for p in reader_effective.json()["passages"]] == ["PAS-EFF"]


@pytest.mark.asyncio
async def test_privileged_status_filter_enforces_governing_date_window() -> None:
    """Privileged statuses=['effective'/'superseded'] still enforce governing_date window."""
    tables = [Document.__table__, DocumentVersion.__table__, Passage.__table__]
    with _override_sqlite_db(tables) as session:
        session.add(
            Document(
                id="DOC-WIN",
                title="Quy chế cửa sổ hiệu lực",
                policy_family="commercial_quoting_approval",
                authority_tier="policy",
                owner="policy-owner",
                source_ref="QC-WIN-2026",
            )
        )
        session.add(
            DocumentVersion(
                id="VER-EFF-WIN",
                document_id="DOC-WIN",
                recorded_at=datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
                effective_from=datetime(2026, 12, 1, 0, 0, tzinfo=VN_TZ),
                effective_to=datetime(2026, 12, 31, 23, 59, tzinfo=VN_TZ),
                status=PolicyLifecycleStatus.EFFECTIVE.value,
            )
        )
        session.add(
            Passage(
                id="PAS-EFF-WIN",
                document_id="DOC-WIN",
                document_version_id="VER-EFF-WIN",
                title="Chính sách chiết khấu tháng 12",
                content="Quy định chiết khấu áp dụng trong tháng 12/2026.",
                source_ref="QC-WIN-2026",
                page_number=1,
                clause_ref="Điều 3",
                language="vi",
                scope="all",
                audience="reader,policy_owner",
                status=PolicyLifecycleStatus.EFFECTIVE.value,
                has_essential_attachments=True,
                is_tombstoned=False,
            )
        )
        session.commit()

        owner_headers = _auth_headers("owner-win", UserRole.POLICY_OWNER)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Out-of-range governing_date before effective_from -> []
            before_resp = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={
                    "query": "chiết khấu tháng 12",
                    "governing_date": date(2026, 11, 15).isoformat(),
                    "statuses": ["effective"],
                },
            )
            assert before_resp.status_code == 200
            assert before_resp.json()["passages"] == []

            # Out-of-range governing_date after effective_to -> []
            after_resp = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={
                    "query": "chiết khấu tháng 12",
                    "governing_date": date(2027, 1, 5).isoformat(),
                    "statuses": ["effective"],
                },
            )
            assert after_resp.status_code == 200
            assert after_resp.json()["passages"] == []

            # Matching governing_date inside window -> returns PAS-EFF-WIN
            in_range_resp = await client.post(
                "/api/v1/retrieval/search",
                headers=owner_headers,
                json={
                    "query": "chiết khấu tháng 12",
                    "governing_date": date(2026, 12, 10).isoformat(),
                    "statuses": ["effective"],
                },
            )
            assert in_range_resp.status_code == 200
            assert [p["passage_id"] for p in in_range_resp.json()["passages"]] == ["PAS-EFF-WIN"]


@pytest.mark.asyncio
async def test_effort_logs_date_filter_uses_vn_timezone_midnight_boundary() -> None:
    """UTC 2026-12-06T18:00:00Z == VN 2026-12-07T01:00:00+07:00 matches date_from=2026-12-07."""
    with _override_sqlite_db([PilotEffortLog.__table__]) as session:
        session.add(
            PilotEffortLog(
                id="EFF-VN-MIDNIGHT",
                task_id="TASK-VN-TZ",
                answer_package_id=None,
                actor_id="reader-tz",
                pilot_arm="arm_b_ckpa",
                outcome="resolved",
                lookup_seconds=20,
                verify_seconds=10,
                manual_rework_seconds=0,
                total_seconds=30,
                is_lost_effort=False,
                note=None,
                created_at=datetime(2026, 12, 6, 18, 0, 0, tzinfo=UTC),
            )
        )
        session.commit()

        admin_headers = _auth_headers("admin-tz", UserRole.ADMINISTRATOR)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            matched = await client.get(
                "/api/v1/audit/effort-logs",
                headers=admin_headers,
                params={"date_from": date(2026, 12, 7).isoformat()},
            )
            assert matched.status_code == 200
            assert [item["id"] for item in matched.json()["items"]] == ["EFF-VN-MIDNIGHT"]
            assert matched.json()["items"][0]["created_at"].startswith("2026-12-07T01:00:00+07:00")

            excluded = await client.get(
                "/api/v1/audit/effort-logs",
                headers=admin_headers,
                params={"date_to": date(2026, 12, 6).isoformat()},
            )
            assert excluded.status_code == 200
            assert excluded.json()["items"] == []


@pytest.mark.asyncio
async def test_multi_role_independent_evaluator_denied_effort_log_post() -> None:
    """SoD RULE-11-05: multi-role user carrying INDEPENDENT_EVALUATOR gets 403 on POST."""
    multi_role_user = AuthenticatedUser(
        user_id="eval-multi",
        email="eval-multi@songnhat.vn",
        roles=frozenset({UserRole.READER, UserRole.INDEPENDENT_EVALUATOR}),
        allowed_audiences=frozenset({"reader", "independent_evaluator"}),
    )

    async def _override_current_user() -> AuthenticatedUser:
        return multi_role_user

    with _override_sqlite_db([PilotEffortLog.__table__]):
        app.dependency_overrides[get_current_user] = _override_current_user
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/v1/audit/effort-logs",
                    json={
                        "task_id": "TASK-SOD-MULTI",
                        "outcome": "resolved",
                        "lookup_seconds": 15,
                    },
                )
                assert resp.status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_user, None)
