"""PostgreSQL integration tests for CSV worker imports and pgvector indexing."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.config import settings
from src.modules.knowledge.ingestion.models import (
    ImportBatch,
    ImportManifest,
    ImportRecord,
    QuarantineRow,
)
from src.modules.knowledge.models import (
    Document,
    DocumentVersion,
    Passage,
    PassageEmbedding,
)
from src.shared.enums import BatchType, PolicyLifecycleStatus
from src.tasks import import_task, index_task

pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL worker integration tests require DATABASE_URL.",
)

SCOPE = (
    "company:SN;branch:all;role:all;customer_category:all;"
    "product:all;transaction_scope:all"
)
AUDIENCE = "reader,policy_owner,steward,administrator"
def _passage_payload(suffix: str, document_id: str) -> dict[str, str | None]:
    now = datetime.now(UTC).isoformat()
    return {
        "passage_id": f"PAS-{suffix}",
        "document_id": document_id,
        "document_version_id": "VER-001",
        "title": f"Non-sealed test passage {suffix}",
        "content": "Synthetic non-sealed policy passage for worker integration testing.",
        "source_ref": "synthetic://worker-test",
        "page_number": "1",
        "clause_ref": "1.1",
        "language": "en",
        "owner": "worker-test",
        "approver": None,
        "recorded_at": now,
        "published_at": None,
        "effective_from": now,
        "effective_to": None,
        "scope": SCOPE,
        "audience": AUDIENCE,
        "status": PolicyLifecycleStatus.EFFECTIVE.value,
        "supersedes": None,
        "has_essential_attachments": "true",
        "record_action": "upsert",
    }


async def _delete_synthetic_policies_for_document(
    connection: AsyncConnection,
    document_id: str,
) -> None:
    """Remove Spec 032 M-07 synthesized policies/versions before deleting documents."""
    policy_id = f"POL-DOC:{document_id}"
    await connection.execute(
        text(
            """
            DELETE FROM policy_versions
            WHERE document_version_id IN (
                SELECT id FROM document_versions WHERE document_id = :document_id
            )
               OR policy_id = :policy_id
            """
        ),
        {"document_id": document_id, "policy_id": policy_id},
    )
    await connection.execute(
        text("DELETE FROM policies WHERE id = :policy_id"),
        {"policy_id": policy_id},
    )


async def _next_batch_timestamp(session: AsyncSession, source_type: str = "passages") -> datetime:
    """Return a UTC batch_timestamp strictly newer than any pre-existing batch."""
    now = datetime.now(UTC)
    latest_batch_ts = await session.scalar(
        select(func.max(ImportBatch.batch_timestamp)).where(
            ImportBatch.source_type == source_type,
        )
    )
    if latest_batch_ts is None:
        return now
    latest_utc = (
        latest_batch_ts.replace(tzinfo=UTC)
        if latest_batch_ts.tzinfo is None
        else latest_batch_ts.astimezone(UTC)
    )
    return max(now, latest_utc + timedelta(seconds=1))


@pytest.mark.asyncio
async def test_worker_import_processes_500_row_batch_with_quarantine_within_30_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = os.environ["DATABASE_URL"]
    suffix = uuid4().hex[:12].upper()
    batch_id = f"BATCH-{suffix}"
    document_id = f"DOC-{suffix}"
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    started_at = time.monotonic()
    try:
        async with session_factory() as session:
            # Isolate against pre-existing batches/passages left by sequential backend runs
            # without deleting external rows or bypassing real staleness/ceiling checks.
            batch_timestamp = await _next_batch_timestamp(session, "passages")
            existing_active_passages = (
                await session.scalar(
                    select(func.count())
                    .select_from(Passage)
                    .where(Passage.is_tombstoned.is_(False))
                )
            ) or 0
            existing_active_docs = (
                await session.scalar(
                    select(func.count(func.distinct(Passage.document_id))).where(
                        Passage.is_tombstoned.is_(False)
                    )
                )
            ) or 0
            monkeypatch.setattr(
                settings,
                "CORPUS_MAX_PASSAGES",
                max(settings.CORPUS_MAX_PASSAGES, existing_active_passages + 300),
            )
            monkeypatch.setattr(
                settings,
                "CORPUS_MAX_DOCUMENTS",
                max(settings.CORPUS_MAX_DOCUMENTS, existing_active_docs + 1),
            )
            session.add(
                ImportBatch(
                    id=batch_id,
                    source_type="passages",
                    batch_type=BatchType.DELTA.value,
                    batch_timestamp=batch_timestamp,
                    idempotency_key=f"worker-{suffix}",
                    submitted_by="worker-integration-test",
                    status="validated",
                )
            )
            session.add(
                ImportManifest(
                    batch_id=batch_id,
                    expected_rows=500,
                    received_rows=500,
                    accepted_rows=300,
                    rejected_rows=0,
                    quarantined_rows=200,
                    summary_json={},
                )
            )
            session.add_all(
                [
                    ImportRecord(
                        batch_id=batch_id,
                        source_type="passages",
                        record_id=f"PAS-{suffix}-{index:03d}",
                        row_number=index + 2,
                        raw_payload=_passage_payload(f"{suffix}-{index:03d}", document_id),
                    )
                    for index in range(300)
                ]
            )
            session.add_all(
                [
                    QuarantineRow(
                        batch_id=batch_id,
                        row_number=index + 302,
                        record_id=f"Q-PAS-{suffix}-{index:03d}",
                        reason_code="MISSING_ESSENTIAL_ATTACHMENTS",
                        reason_detail="Synthetic test quarantine row.",
                        raw_payload={"record_id": f"Q-PAS-{suffix}-{index:03d}"},
                    )
                    for index in range(200)
                ]
            )
            await session.commit()

        result = await import_task._run_batch_import_async(
            batch_id,
            "passages",
            BatchType.DELTA.value,
            database_url,
            max_rows=500,
        )
        elapsed_seconds = time.monotonic() - started_at

        assert result["status"] == "completed"
        assert result["processed_rows"] == 300
        assert result["quarantined_rows"] == 200
        assert elapsed_seconds < 30 * 60

        async with session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count()).select_from(Passage).where(
                        Passage.document_id == document_id
                    )
                )
            ) == 300
            batch = await session.get(ImportBatch, batch_id)
            assert batch is not None and batch.status == "completed"
            replay = await import_task._run_batch_import_async(
                batch_id,
                "passages",
                BatchType.DELTA.value,
                database_url,
                max_rows=500,
            )
            assert replay["status"] == "already_completed"
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM import_batches WHERE id = :batch_id"),
                {"batch_id": batch_id},
            )
            await _delete_synthetic_policies_for_document(connection, document_id)
            await connection.execute(
                text("DELETE FROM documents WHERE id = :document_id"),
                {"document_id": document_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_worker_import_rejects_stale_batch_against_newer_completed_batch() -> None:
    database_url = os.environ["DATABASE_URL"]
    suffix = uuid4().hex[:12].upper()
    stale_batch_id = f"BATCH-STALE-{suffix}"
    newer_batch_id = f"BATCH-NEWER-{suffix}"
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            base_ts = await _next_batch_timestamp(session, "passages")
            session.add_all(
                [
                    ImportBatch(
                        id=newer_batch_id,
                        source_type="passages",
                        batch_type=BatchType.DELTA.value,
                        batch_timestamp=base_ts + timedelta(minutes=1),
                        idempotency_key=f"worker-newer-{suffix}",
                        submitted_by="worker-integration-test",
                        status="completed",
                    ),
                    ImportBatch(
                        id=stale_batch_id,
                        source_type="passages",
                        batch_type=BatchType.DELTA.value,
                        batch_timestamp=base_ts,
                        idempotency_key=f"worker-stale-{suffix}",
                        submitted_by="worker-integration-test",
                        status="validated",
                    ),
                ]
            )
            session.add(
                ImportManifest(
                    batch_id=stale_batch_id,
                    expected_rows=0,
                    received_rows=0,
                    accepted_rows=0,
                    rejected_rows=0,
                    quarantined_rows=0,
                    summary_json={},
                )
            )
            await session.commit()

        result = await import_task._run_batch_import_async(
            stale_batch_id,
            "passages",
            BatchType.DELTA.value,
            database_url,
            max_rows=500,
        )
        assert result["status"] == "rejected_stale"

        async with session_factory() as session:
            stale_batch = await session.get(ImportBatch, stale_batch_id)
            assert stale_batch is not None and stale_batch.status == "rejected"
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM import_batches WHERE id IN (:stale_id, :newer_id)"),
                {"stale_id": stale_batch_id, "newer_id": newer_batch_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_worker_indexes_96_vectors_and_removes_embeddings_for_withdrawn_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    database_url = os.environ["DATABASE_URL"]
    suffix = uuid4().hex[:12].upper()
    document_id = f"DOC-{suffix}"
    version_id = f"DVER-{suffix}"
    passage_ids = [f"PAS-{suffix}-{index:03d}" for index in range(96)]
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            session.add(
                Document(
                    id=document_id,
                    title="Synthetic non-sealed worker index test",
                    policy_family="service_warranty_routing",
                    owner="worker-integration-test",
                    source_ref="synthetic://worker-test",
                )
            )
            session.add(
                DocumentVersion(
                    id=version_id,
                    document_id=document_id,
                    recorded_at=datetime.now(UTC),
                    effective_from=datetime.now(UTC),
                    status=PolicyLifecycleStatus.EFFECTIVE.value,
                )
            )
            session.add_all(
                [
                    Passage(
                        id=passage_id,
                        document_id=document_id,
                        document_version_id=version_id,
                        title=f"Synthetic non-sealed title {index}",
                        content=f"Synthetic policy content with distinct token {index}.",
                        source_ref="synthetic://worker-test",
                        page_number=1,
                        clause_ref=f"1.{index}",
                        scope=SCOPE,
                        audience=AUDIENCE,
                        status=PolicyLifecycleStatus.EFFECTIVE.value,
                        has_essential_attachments=True,
                        is_tombstoned=False,
                    )
                    for index, passage_id in enumerate(passage_ids)
                ]
            )
            await session.commit()

        first = await index_task._index_passages_async(version_id, database_url)
        assert first["status"] == "indexed"
        assert first["indexed_count"] == 96
        assert first["embedding_dim"] == 1536

        async with session_factory() as session:
            embeddings = (
                await session.execute(
                    select(PassageEmbedding).where(
                        PassageEmbedding.passage_id.in_(passage_ids)
                    )
                )
            ).scalars().all()
            assert len(embeddings) == 96
            assert all(len(embedding.embedding) == 1536 for embedding in embeddings)
            assert all(
                embedding.embedding_model == "local-deterministic-sha256-1536"
                for embedding in embeddings
            )
            withdrawn = await session.get(Passage, passage_ids[0])
            assert withdrawn is not None
            withdrawn.status = PolicyLifecycleStatus.WITHDRAWN.value
            await session.commit()

        second = await index_task._index_passages_async(version_id, database_url)
        assert second["indexed_count"] == 0
        assert second["skipped_unchanged_count"] == 95
        assert second["deleted_count"] == 1

        async with session_factory() as session:
            remaining = await session.scalar(
                select(func.count())
                .select_from(PassageEmbedding)
                .where(PassageEmbedding.passage_id.in_(passage_ids))
            )
            assert remaining == 95
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """
                    DELETE FROM passage_embeddings
                    WHERE passage_id IN (
                        SELECT id FROM passages WHERE document_version_id = :version_id
                    )
                    """
                ),
                {"version_id": version_id},
            )
            await connection.execute(
                text("DELETE FROM passages WHERE document_version_id = :version_id"),
                {"version_id": version_id},
            )
            await _delete_synthetic_policies_for_document(connection, document_id)
            await connection.execute(
                text("DELETE FROM document_versions WHERE id = :version_id"),
                {"version_id": version_id},
            )
            await connection.execute(
                text("DELETE FROM documents WHERE id = :document_id"),
                {"document_id": document_id},
            )
        await engine.dispose()
