"""Celery ingestion & snapshot staleness check tasks (DAT 01, DAT 02, OPS 01)."""

import asyncio
import inspect
import os
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import structlog
from celery import Task
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.celery_app import app
from src.tasks._error_handling import DEFAULT_MAX_RETRIES, handle_task_exception
from src.tasks.index_task import _bump_retrieval_cache_epoch

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
DEFAULT_DATABASE_URL = "postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db"
logger = structlog.get_logger(__name__)


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("invalid_int_env_var", env_var=name, default=default)
        return default


def _load_ingestion_service():
    try:
        from src.modules.knowledge.ingestion.service import IngestionService
    except ModuleNotFoundError as exc:
        if exc.name is None or not exc.name.startswith("src.modules"):
            raise
        raise RuntimeError(
            "The backend ingestion package is unavailable in this worker. "
            "Set CKPA_BACKEND_ROOT to a mounted backend checkout."
        ) from exc
    return IngestionService


def _session_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


async def _run_batch_import_async(
    batch_id: str,
    source_type: str,
    batch_type: str,
    database_url: str,
    *,
    max_rows: int | None = None,
) -> dict[str, object]:
    """Apply one validated staged CSV batch through the shared IngestionService."""
    row_cap = (
        max_rows
        if max_rows is not None
        else _env_int("IMPORT_MAX_ROWS_PER_BATCH", 500)
    )
    executed_at = datetime.now(VN_TZ).isoformat()
    ingestion_service = _load_ingestion_service()()
    engine = create_async_engine(database_url)
    try:
        async with _session_factory(engine)() as session, session.begin():
            result = await ingestion_service.process_staged_batch(
                session,
                batch_id,
                max_rows=row_cap,
                expected_source_type=source_type,
                expected_batch_type=batch_type,
            )
        _bump_retrieval_cache_epoch()
        if result.get("status") == "completed":
            try:
                from src.modules.knowledge.retrieval.cache import (
                    get_shared_retrieval_cache,
                )
            except ModuleNotFoundError as exc:
                if exc.name is None or not exc.name.startswith("src.modules"):
                    raise
            else:
                invalidate_all = get_shared_retrieval_cache().invalidate_all
                if inspect.iscoroutinefunction(invalidate_all):
                    await invalidate_all()
                else:
                    maybe_awaitable = await asyncio.to_thread(invalidate_all)
                    if inspect.isawaitable(maybe_awaitable):
                        await maybe_awaitable
        raw_evicted = result.get("evicted_passage_ids")
        evicted_ids = (
            [item for item in raw_evicted if isinstance(item, str) and item]
            if isinstance(raw_evicted, (list, set, tuple))
            else []
        )
        if evicted_ids:
            try:
                from src.ai_gateway.local_onnx import (
                    evict_loaded_embedder_passages,
                )
            except ModuleNotFoundError as exc:
                if exc.name is None or not exc.name.startswith("src.ai_gateway"):
                    raise
            else:
                evict_loaded_embedder_passages(evicted_ids)
        result["executed_at"] = executed_at
        return result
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
        if isinstance(latest_ts, str):
            latest_ts = datetime.fromisoformat(latest_ts.replace("Z", "+00:00"))
        aware = (
            latest_ts.replace(tzinfo=UTC)
            if latest_ts.tzinfo is None
            else latest_ts
        )
        latest_vn = aware.astimezone(VN_TZ)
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


@app.task(
    bind=True,
    max_retries=DEFAULT_MAX_RETRIES,
    name="src.tasks.import_task.run_batch_import",
)
def run_batch_import(
    self: Task, batch_id: str, source_type: str, batch_type: str
) -> dict[str, object]:
    """Process a validated UTF-8 CSV batch idempotently inside Base Scope limits."""
    database_url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    try:
        return asyncio.run(
            _run_batch_import_async(batch_id, source_type, batch_type, database_url)
        )
    except Exception as exc:
        handle_task_exception(
            self,
            exc,
            logger=logger,
            event="run_batch_import",
            context={"batch_id": batch_id, "source_type": source_type, "batch_type": batch_type},
        )
        raise  # pragma: no cover - unreachable


@app.task(
    bind=True,
    max_retries=DEFAULT_MAX_RETRIES,
    name="src.tasks.import_task.check_staleness",
)
def check_staleness(self: Task) -> dict[str, object]:
    """Monitor corpus Snapshot Age against IMPORT_SNAPSHOT_STALENESS_HOURS (default 25h)."""
    threshold_hours = _env_int("IMPORT_SNAPSHOT_STALENESS_HOURS", 25)
    database_url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    try:
        return asyncio.run(_check_staleness_async(database_url, threshold_hours))
    except Exception as exc:
        handle_task_exception(
            self,
            exc,
            logger=logger,
            event="check_staleness",
            context={"threshold_hours": threshold_hours},
        )
        raise  # pragma: no cover - unreachable
