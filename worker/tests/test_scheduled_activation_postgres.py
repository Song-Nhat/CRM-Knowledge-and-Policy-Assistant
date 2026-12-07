"""PostgreSQL integration coverage for worker activation SQL and policy supersession."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.tasks import index_task

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL integration test requires DATABASE_URL.",
)


@pytest.mark.asyncio
async def test_worker_activation_postgresql_boundaries_and_supersession(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now_vn = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)
    suffix = uuid4().hex[:10].upper()
    ids = {
        key: f"{key}-{suffix}"
        for key in ("DOC", "POL", "DVER_OLD", "DVER_AT", "DVER_PAST", "DVER_FUTURE",
                    "PVER_OLD", "PVER_AT", "PVER_PAST", "PVER_FUTURE", "ANS_OLD", "ANS_AT")
    }

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            assert tz == VN_TZ
            return now_vn

    monkeypatch.setattr(index_task, "datetime", FrozenDateTime)
    database_url = os.environ["DATABASE_URL"]
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            for key, document_id in (
                ("old", ids["DOC"] + "-OLD"),
                ("at", ids["DOC"] + "-AT"),
                ("past", ids["DOC"] + "-PAST"),
                ("future", ids["DOC"] + "-FUTURE"),
            ):
                await connection.execute(
                    text(
                        """
                        INSERT INTO documents (id, title, policy_family, authority_tier, owner,
                                               source_ref, created_at, updated_at)
                        VALUES (:id, 'Policy', 'commercial_quoting_approval', 'policy',
                                'owner', 'source', now(), now())
                        """
                    ),
                    {"id": document_id},
                )

            for key, document_id, effective_from, supersedes in (
                ("old", ids["DOC"] + "-OLD", now_vn - timedelta(days=2), None),
                ("at", ids["DOC"] + "-AT", now_vn, ids["DVER_OLD"]),
                ("past", ids["DOC"] + "-PAST", now_vn - timedelta(microseconds=1), None),
                ("future", ids["DOC"] + "-FUTURE", now_vn + timedelta(microseconds=1), None),
            ):
                document_version_id = ids[f"DVER_{key.upper()}"]
                await connection.execute(
                    text(
                        """
                        INSERT INTO document_versions
                            (id, document_id, recorded_at, effective_from, status,
                             supersedes_version_id, created_at, updated_at)
                        VALUES (:id, :document_id, :recorded_at, :effective_from, :status,
                                :supersedes, now(), now())
                        """
                    ),
                    {
                        "id": document_version_id,
                        "document_id": document_id,
                        "recorded_at": now_vn - timedelta(days=3),
                        "effective_from": effective_from,
                        "status": "effective" if key == "old" else "scheduled",
                        "supersedes": supersedes,
                    },
                )

            for key, policy_id, document_version_id, effective_from, status in (
                ("old", ids["POL"], ids["DVER_OLD"], now_vn - timedelta(days=2), "effective"),
                ("at", ids["POL"], ids["DVER_AT"], now_vn, "scheduled"),
                ("past", ids["POL"] + "-PAST", ids["DVER_PAST"],
                 now_vn - timedelta(microseconds=1), "scheduled"),
                ("future", ids["POL"] + "-FUTURE", ids["DVER_FUTURE"],
                 now_vn + timedelta(microseconds=1), "scheduled"),
            ):
                policy_version_id = ids[f"PVER_{key.upper()}"]
                if key != "at":
                    await connection.execute(
                        text(
                            """
                            INSERT INTO policies (id, title, policy_family, created_at, updated_at)
                            VALUES (:id, 'Policy', 'commercial_quoting_approval', now(), now())
                            """
                        ),
                        {"id": policy_id},
                    )
                await connection.execute(
                    text(
                        """
                        INSERT INTO policy_versions
                            (id, policy_id, document_version_id, scope, audience, status,
                             effective_from, recorded_at, owner, created_at, updated_at)
                        VALUES (:id, :policy_id, :document_version_id, 'company:SN', 'reader',
                                :status, :effective_from, :recorded_at, 'owner', now(), now())
                        """
                    ),
                    {
                        "id": policy_version_id,
                        "policy_id": policy_id,
                        "document_version_id": document_version_id,
                        "status": status,
                        "effective_from": effective_from,
                        "recorded_at": now_vn - timedelta(days=3),
                    },
                )

            for answer_key, policy_version_id, document_version_id in (
                ("old", ids["PVER_OLD"], ids["DVER_OLD"]),
                ("at", ids["PVER_AT"], ids["DVER_AT"]),
            ):
                answer_id = ids[f"ANS_{answer_key.upper()}"]
                await connection.execute(
                    text(
                        """
                        INSERT INTO answer_packages
                            (id, task_id, user_id, original_question, governing_date, scope,
                             status, guidance_text, is_stale, llm_calls_used, package_payload,
                             created_at, updated_at)
                        VALUES (:id, :task_id, 'user', 'question', '2026-12-28', 'company:SN',
                                'answered', 'answer', false, 0, '{}', now(), now())
                        """
                    ),
                    {"id": answer_id, "task_id": answer_id},
                )
                await connection.execute(
                    text(
                        """
                        INSERT INTO answer_citations
                            (answer_package_id, passage_id, document_version_id,
                             policy_version_id, page_number, clause_ref, created_at, updated_at)
                        VALUES (:answer_id, :passage_id, :document_version_id,
                                :policy_version_id, 1, '1.1', now(), now())
                        """
                    ),
                    {
                        "answer_id": answer_id,
                        "passage_id": f"PAS-{answer_id}",
                        "document_version_id": document_version_id,
                        "policy_version_id": policy_version_id,
                    },
                )

        result = await index_task._activate_scheduled_policies(database_url)

        async with engine.connect() as connection:
            statuses = (
                await connection.execute(
                    text("SELECT id, status FROM policy_versions WHERE id LIKE :prefix"),
                    {"prefix": f"%{suffix}"},
                )
            ).all()
            status_by_id = {row.id: row.status for row in statuses}
            old_answer_stale = (
                await connection.execute(
                    text("SELECT is_stale FROM answer_packages WHERE id = :id"),
                    {"id": ids["ANS_OLD"]},
                )
            ).scalar_one()
            new_answer_stale = (
                await connection.execute(
                    text("SELECT is_stale FROM answer_packages WHERE id = :id"),
                    {"id": ids["ANS_AT"]},
                )
            ).scalar_one()

        assert status_by_id[ids["PVER_OLD"]] == "superseded"
        assert status_by_id[ids["PVER_AT"]] == "effective"
        assert status_by_id[ids["PVER_PAST"]] == "effective"
        assert status_by_id[ids["PVER_FUTURE"]] == "scheduled"
        assert old_answer_stale is True
        assert new_answer_stale is True
        assert result["activated_count"] == 2
    finally:
        async with engine.begin() as connection:
            for table, column in (
                ("change_impact_reports", "source_id"),
                ("policy_lifecycle_events", "policy_version_id"),
            ):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE {column} LIKE :prefix"),
                    {"prefix": f"%{suffix}"},
                )
            for table, column in (
                ("answer_citations", "answer_package_id"),
                ("answer_packages", "id"),
                ("critical_fields", "policy_version_id"),
                ("passages", "document_version_id"),
                ("policy_versions", "id"),
                ("document_versions", "id"),
                ("policies", "id"),
                ("documents", "id"),
            ):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE {column} LIKE :prefix"),
                    {"prefix": f"%{suffix}"},
                )
        await engine.dispose()
