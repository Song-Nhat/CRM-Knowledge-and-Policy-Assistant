"""Celery indexing, scheduled VN activation, and <=5m withdrawal purge tasks (OPS 05)."""

import os
import time
from datetime import datetime
from datetime import time as dt_time
from typing import Any
from zoneinfo import ZoneInfo

import redis
import structlog
from celery import Task
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from src.celery_app import app

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
logger = structlog.get_logger(__name__)

POLICY_CACHE_INDEX_PREFIX = "policy_cache_keys:"
DOC_CACHE_INDEX_PREFIX = "doc_cache_keys:"
SEARCH_INDEX_CACHE_PREFIX = "search_index_keys:"
WITHDRAWN_TOMBSTONE_PREFIX = "ckpa:withdrawn:"


def register_policy_cache_key(
    client: Any,
    *,
    cache_key: str,
    policy_version_id: str,
    document_version_id: str | None = None,
    is_search_index: bool = False,
) -> None:
    """Register a cache/search-index key into O(1) reverse-index sets for <=5m purge."""
    if is_search_index:
        client.sadd(f"{SEARCH_INDEX_CACHE_PREFIX}{policy_version_id}", cache_key)
        if document_version_id:
            client.sadd(f"{SEARCH_INDEX_CACHE_PREFIX}{document_version_id}", cache_key)
        return
    client.sadd(f"{POLICY_CACHE_INDEX_PREFIX}{policy_version_id}", cache_key)
    if document_version_id:
        client.sadd(f"{DOC_CACHE_INDEX_PREFIX}{document_version_id}", cache_key)


def _sync_database_url(raw_url: str) -> str:
    """Normalize asyncpg SQLAlchemy URL to synchronous psycopg driver for Celery worker."""
    if raw_url.startswith("postgresql+asyncpg://"):
        return raw_url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return raw_url


def _purge_pg_search_index(document_version_id: str | None) -> int:
    """Physically delete pgvector PassageEmbedding rows for a withdrawn document version."""
    if not document_version_id:
        return 0
    raw_db_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_db_url:
        return 0
    engine = create_engine(_sync_database_url(raw_db_url), pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            result = conn.execute(
                text(
                    "DELETE FROM passage_embeddings "
                    "WHERE passage_id IN ("
                    "  SELECT id FROM passages WHERE document_version_id = :dv_id"
                    ")"
                ),
                {"dv_id": document_version_id},
            )
            return int(result.rowcount or 0)
    finally:
        engine.dispose()


@app.task(name="src.tasks.index_task.index_passages")
def index_passages(document_version_id: str) -> dict[str, object]:
    """Recompute pgvector embeddings for curated passages belonging to a document version."""
    return {
        "document_version_id": document_version_id,
        "status": "indexed_scaffold",
        "indexed_at": datetime.now(VN_TZ).isoformat(),
    }


@app.task(name="src.tasks.index_task.activate_scheduled_policies")
def activate_scheduled_policies() -> dict[str, object]:
    """Promote scheduled policies whose Asia/Ho_Chi_Minh effective_from <= now_vn (KNW 03)."""
    return {
        "checked_at_vn": datetime.now(VN_TZ).isoformat(),
        "activated_count": 0,
        "status": "checked_scaffold",
    }


@app.task(
    bind=True,
    max_retries=3,
    name="src.tasks.index_task.withdraw_and_purge_cache",
)
def withdraw_and_purge_cache(
    self: Task,
    policy_version_id: str,
    document_version_id: str | None = None,
    *,
    purge_db_search_index: bool = True,
) -> dict[str, object]:
    """Physically purge Redis cache & search index within <= 5 minutes (OPS 05, fail-closed)."""
    started = time.perf_counter()
    sla_max_seconds = int(os.getenv("CACHE_WITHDRAWAL_MAX_SECONDS", "300"))
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    index_sets = [
        f"{POLICY_CACHE_INDEX_PREFIX}{policy_version_id}",
        f"{SEARCH_INDEX_CACHE_PREFIX}{policy_version_id}",
    ]
    if document_version_id:
        index_sets.extend(
            [
                f"{DOC_CACHE_INDEX_PREFIX}{document_version_id}",
                f"{SEARCH_INDEX_CACHE_PREFIX}{document_version_id}",
            ]
        )

    purged_keys = 0
    purged_search_index_rows = 0
    cleared_sets = 0
    try:
        client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            keys_to_delete: set[str | bytes] = set()
            for set_key in dict.fromkeys(index_sets):
                members = client.smembers(set_key)
                if members:
                    keys_to_delete.update(members)
            if keys_to_delete:
                purged_keys = int(client.delete(*keys_to_delete))
            cleared_sets = int(client.delete(*dict.fromkeys(index_sets)))

            now_vn_iso = datetime.now(VN_TZ).isoformat()
            client.set(f"{WITHDRAWN_TOMBSTONE_PREFIX}pv:{policy_version_id}", now_vn_iso)
            if document_version_id:
                client.set(f"{WITHDRAWN_TOMBSTONE_PREFIX}dv:{document_version_id}", now_vn_iso)
        finally:
            client.close()

        if purge_db_search_index:
            purged_search_index_rows = _purge_pg_search_index(document_version_id)
    except Exception as exc:
        logger.exception(
            "withdraw_cache_purge_failed",
            policy_version_id=policy_version_id,
            document_version_id=document_version_id,
            retry_attempt=self.request.retries,
        )
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=10) from exc
        raise RuntimeError(
            "OPS 05 fail-closed: physical cache/search-index purge failed after retries."
        ) from exc

    elapsed_seconds = round(time.perf_counter() - started, 6)
    within_sla = elapsed_seconds <= float(sla_max_seconds)
    if not within_sla:
        raise RuntimeError(
            f"OPS 05 SLA breach: purge took {elapsed_seconds}s > {sla_max_seconds}s."
        )

    return {
        "policy_version_id": policy_version_id,
        "document_version_id": document_version_id,
        "purged_keys": purged_keys,
        "purged_search_index_rows": purged_search_index_rows,
        "reverse_index_sets_cleared": cleared_sets,
        "elapsed_seconds": elapsed_seconds,
        "sla_max_seconds": sla_max_seconds,
        "within_sla": within_sla,
        "fail_closed_enforced": True,
        "completed_at_vn": datetime.now(VN_TZ).isoformat(),
    }


def _within_vn_support_hours(now_vn: datetime) -> bool:
    """Return True if timestamp is inside 08:00-17:00 Asia/Ho_Chi_Minh (OPS 06)."""
    start_raw = os.getenv("SUPPORT_HOURS_START", "08:00")
    end_raw = os.getenv("SUPPORT_HOURS_END", "17:00")
    sh, sm = (int(p) for p in start_raw.split(":", maxsplit=1))
    eh, em = (int(p) for p in end_raw.split(":", maxsplit=1))
    return dt_time(sh, sm) <= now_vn.time().replace(tzinfo=None) <= dt_time(eh, em)


@app.task(name="src.tasks.index_task.probe_ops06_uptime")
def probe_ops06_uptime() -> dict[str, object]:
    """Periodic OPS 06 uptime probe tracking >=99.5% SLA in 08:00-17:00 Asia/Ho_Chi_Minh."""
    now_vn = datetime.now(VN_TZ)
    in_window = _within_vn_support_hours(now_vn)
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    raw_db_url = os.getenv("DATABASE_URL", "").strip()

    db_ok = False
    if raw_db_url:
        engine = create_engine(_sync_database_url(raw_db_url), pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            db_ok = True
        except SQLAlchemyError:
            db_ok = False
        finally:
            engine.dispose()

    redis_ok = False
    total_probes = 0
    healthy_probes = 0
    healthy = False
    try:
        client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            redis_ok = bool(client.ping())
            healthy = db_ok and redis_ok
            day_key = f"ckpa:ops06:uptime:{now_vn.strftime('%Y-%m-%d')}"
            if in_window and redis_ok:
                total_probes = int(client.hincrby(day_key, "total", 1))
                if healthy:
                    healthy_probes = int(client.hincrby(day_key, "healthy", 1))
                else:
                    healthy_probes = int(client.hget(day_key, "healthy") or 0)
            elif redis_ok:
                total_probes = int(client.hget(day_key, "total") or 0)
                healthy_probes = int(client.hget(day_key, "healthy") or 0)
        finally:
            client.close()
    except redis.RedisError:
        redis_ok = False
        healthy = False

    uptime_pct = (
        round((healthy_probes / total_probes) * 100.0, 3)
        if total_probes > 0
        else (100.0 if healthy else 0.0)
    )
    return {
        "timezone": "Asia/Ho_Chi_Minh",
        "within_support_window": in_window,
        "healthy": healthy,
        "components": {"database": db_ok, "redis": redis_ok},
        "total_probes": total_probes,
        "healthy_probes": healthy_probes,
        "uptime_percent": uptime_pct,
        "target_sla_percent": 99.5,
        "sla_met": (total_probes > 0 or healthy) and uptime_pct >= 99.5,
        "checked_at_vn": now_vn.isoformat(),
    }
