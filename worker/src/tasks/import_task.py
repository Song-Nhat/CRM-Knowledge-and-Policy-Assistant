"""Celery ingestion & snapshot staleness check tasks (DAT 01, DAT 02, OPS 01)."""

import asyncio
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.celery_app import app

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
DEFAULT_DATABASE_URL = "postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db"


async def _run_batch_import_async(
    batch_id: str,
    source_type: str,
    batch_type: str,
    database_url: str,
    *,
    max_rows: int | None = None,
) -> dict[str, object]:
    """Process staged import_records for batch_id idempotently within Base Scope row limits."""
    row_cap = (
        max_rows
        if max_rows is not None
        else int(os.getenv("IMPORT_MAX_ROWS_PER_BATCH", "500"))
    )
    executed_at = datetime.now(VN_TZ).isoformat()
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            batch = (
                await connection.execute(
                    text(
                        """
                        SELECT id, source_type, batch_type, status
                        FROM import_batches
                        WHERE id = :batch_id
                        FOR UPDATE
                        """
                    ),
                    {"batch_id": batch_id},
                )
            ).mappings().first()

            if batch is None:
                return {
                    "batch_id": batch_id,
                    "source_type": source_type,
                    "batch_type": batch_type,
                    "status": "not_found",
                    "processed_rows": 0,
                    "quarantined_rows": 0,
                    "executed_at": executed_at,
                }

            manifest = (
                await connection.execute(
                    text(
                        """
                        SELECT expected_rows, received_rows, accepted_rows,
                               rejected_rows, quarantined_rows
                        FROM import_manifests
                        WHERE batch_id = :batch_id
                        """
                    ),
                    {"batch_id": batch_id},
                )
            ).mappings().first()

            resolved_source_type = str(batch["source_type"] or source_type)
            resolved_batch_type = str(batch["batch_type"] or batch_type)
            quarantined_rows = int(manifest["quarantined_rows"]) if manifest else 0

            if batch["status"] == "completed":
                return {
                    "batch_id": batch_id,
                    "source_type": resolved_source_type,
                    "batch_type": resolved_batch_type,
                    "status": "already_completed",
                    "processed_rows": int(manifest["accepted_rows"]) if manifest else 0,
                    "quarantined_rows": quarantined_rows,
                    "executed_at": executed_at,
                }

            if batch["status"] == "rejected":
                return {
                    "batch_id": batch_id,
                    "source_type": resolved_source_type,
                    "batch_type": resolved_batch_type,
                    "status": "already_rejected",
                    "processed_rows": 0,
                    "quarantined_rows": quarantined_rows,
                    "executed_at": executed_at,
                }

            records = (
                await connection.execute(
                    text(
                        """
                        SELECT id, record_id, row_number
                        FROM import_records
                        WHERE batch_id = :batch_id
                        ORDER BY row_number ASC
                        """
                    ),
                    {"batch_id": batch_id},
                )
            ).mappings().all()

            staged_count = len(records)
            received_rows = int(manifest["received_rows"]) if manifest else staged_count
            if staged_count > row_cap or received_rows > row_cap:
                await connection.execute(
                    text(
                        """
                        UPDATE import_batches
                        SET status = 'rejected', updated_at = now()
                        WHERE id = :batch_id
                        """
                    ),
                    {"batch_id": batch_id},
                )
                return {
                    "batch_id": batch_id,
                    "source_type": resolved_source_type,
                    "batch_type": resolved_batch_type,
                    "status": "rejected_cap_exceeded",
                    "processed_rows": 0,
                    "quarantined_rows": quarantined_rows,
                    "executed_at": executed_at,
                }

            await connection.execute(
                text(
                    """
                    UPDATE import_batches
                    SET status = 'completed', updated_at = now()
                    WHERE id = :batch_id
                    """
                ),
                {"batch_id": batch_id},
            )
            return {
                "batch_id": batch_id,
                "source_type": resolved_source_type,
                "batch_type": resolved_batch_type,
                "status": "completed",
                "processed_rows": staged_count,
                "quarantined_rows": quarantined_rows,
                "executed_at": executed_at,
            }
    finally:
        await engine.dispose()


async def _check_staleness_async(
    database_url: str,
    threshold_hours: int,
) -> dict[str, object]:
    """Check age of latest non-rejected import batch against staleness threshold in VN time."""
    now_vn = datetime.now(VN_TZ)
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        """
                        SELECT MAX(batch_timestamp) AS latest_ts
                        FROM import_batches
                        WHERE status <> 'rejected'
                        """
                    )
                )
            ).mappings().first()
    finally:
        await engine.dispose()

    latest_ts = row["latest_ts"] if row else None
    if latest_ts is None:
        last_successful_import_at: str | None = None
        snapshot_age_hours: float | None = None
        is_stale = True
    else:
        latest_vn = (
            latest_ts.replace(tzinfo=VN_TZ)
            if latest_ts.tzinfo is None
            else latest_ts.astimezone(VN_TZ)
        )
        last_successful_import_at = latest_vn.isoformat()
        age_hours = round((now_vn - latest_vn).total_seconds() / 3600.0, 2)
        snapshot_age_hours = max(0.0, age_hours)
        is_stale = snapshot_age_hours > float(threshold_hours)

    return {
        "checked_at": now_vn.isoformat(),
        "last_successful_import_at": last_successful_import_at,
        "snapshot_age_hours": snapshot_age_hours,
        "staleness_threshold_hours": threshold_hours,
        "is_stale": is_stale,
        "status": "stale" if is_stale else "fresh",
    }


@app.task(name="src.tasks.import_task.run_batch_import")
def run_batch_import(batch_id: str, source_type: str, batch_type: str) -> dict[str, object]:
    """Process a validated UTF-8 CSV batch idempotently inside Base Scope limits."""
    database_url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    return asyncio.run(
        _run_batch_import_async(batch_id, source_type, batch_type, database_url)
    )


@app.task(name="src.tasks.import_task.check_staleness")
def check_staleness() -> dict[str, object]:
    """Monitor corpus Snapshot Age against IMPORT_SNAPSHOT_STALENESS_HOURS (default 25h)."""
    threshold_hours = int(os.getenv("IMPORT_SNAPSHOT_STALENESS_HOURS", "25"))
    database_url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    return asyncio.run(_check_staleness_async(database_url, threshold_hours))
