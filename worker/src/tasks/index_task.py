"""Celery indexing, scheduled VN activation, and <=5m withdrawal purge tasks (OPS 05)."""

import asyncio
import hashlib
import json
import math
import os
import re
import struct
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime
from datetime import time as dt_time
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import redis
import structlog
from celery import Task
from sqlalchemy import create_engine, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from src.celery_app import app

_eh_mod: Any
try:
    from src.tasks import _error_handling as _imported_eh

    _eh_mod = _imported_eh
except ModuleNotFoundError:
    # Loaded standalone by file path (backend tests) where `src` is the backend package.
    import importlib.util
    import sys
    from pathlib import Path

    _eh_spec = importlib.util.spec_from_file_location(
        "worker_tasks_error_handling", Path(__file__).with_name("_error_handling.py")
    )
    assert _eh_spec is not None and _eh_spec.loader is not None
    _eh_mod = importlib.util.module_from_spec(_eh_spec)
    sys.modules[_eh_spec.name] = _eh_mod
    _eh_spec.loader.exec_module(_eh_mod)

DEFAULT_MAX_RETRIES = _eh_mod.DEFAULT_MAX_RETRIES
WorkerPermanentError = _eh_mod.WorkerPermanentError
WorkerTransientError = _eh_mod.WorkerTransientError
handle_task_exception = _eh_mod.handle_task_exception


def _load_embedding_config_module() -> Any:
    """Lazy-load canonical embedding config helper so beat startup never requires backend/."""
    try:
        from src.shared import embedding_config

        return embedding_config
    except ModuleNotFoundError as exc:
        if exc.name not in {"src.shared", "src.shared.embedding_config"}:
            raise
        import importlib.util
        import sys
        from pathlib import Path

        cached = sys.modules.get("shared_embedding_config")
        if cached is not None:
            return cached

        resolved = Path(__file__).resolve()
        default_backend = (
            resolved.parents[3] / "backend" if len(resolved.parents) > 3 else Path("/backend")
        )
        backend_root = Path(os.getenv("CKPA_BACKEND_ROOT") or str(default_backend))
        cfg_path = backend_root / "src" / "shared" / "embedding_config.py"
        if not cfg_path.is_file():
            raise RuntimeError(
                "The backend shared embedding_config module is unavailable in this worker. "
                "Set CKPA_BACKEND_ROOT to a mounted backend checkout."
            ) from exc
        spec = importlib.util.spec_from_file_location("shared_embedding_config", cfg_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
logger = structlog.get_logger(__name__)

POLICY_CACHE_INDEX_PREFIX = "policy_cache_keys:"
DOC_CACHE_INDEX_PREFIX = "doc_cache_keys:"
SEARCH_INDEX_CACHE_PREFIX = "search_index_keys:"
WITHDRAWN_TOMBSTONE_PREFIX = "ckpa:withdrawn:"
RETRIEVAL_CACHE_EPOCH_KEY = "ckpa:retrieval_cache:epoch"
_REDIS_RETENTION_TTL_SECONDS = 40 * 86400


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("invalid_int_env_var", env_var=name, default=default)
        return default


def _parse_hhmm(raw: str, default: tuple[int, int]) -> dt_time:
    cleaned = raw.strip()
    if not cleaned:
        return dt_time(*default)
    parts = cleaned.split(":")
    if len(parts) != 2:
        return dt_time(*default)
    try:
        return dt_time(int(parts[0].strip()), int(parts[1].strip()))
    except ValueError:
        return dt_time(*default)


def _set_redis_with_ttl(client: Any, key: str, value: str, ttl_seconds: int) -> None:
    """Write a Redis key with TTL while staying compatible with minimal test fakes."""
    try:
        client.set(key, value, ex=ttl_seconds)
    except TypeError:
        client.set(key, value)
        expire_fn = getattr(client, "expire", None)
        if callable(expire_fn):
            expire_fn(key, ttl_seconds)


def _bump_retrieval_cache_epoch() -> int | None:
    """Increment shared Redis retrieval cache epoch after lifecycle changes (OPS 05)."""
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    try:
        client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            return int(client.incr(RETRIEVAL_CACHE_EPOCH_KEY))
        finally:
            client.close()
    except (redis.RedisError, OSError) as exc:
        logger.warning(
            "retrieval_cache_epoch_bump_failed",
            key=RETRIEVAL_CACHE_EPOCH_KEY,
            error_type=type(exc).__name__,
        )
        return None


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


def _local_embedding(text_value: str, *, dim: int) -> list[float]:
    normalized = " ".join(text_value.strip().lower().split())
    seed = normalized.encode("utf-8")
    digest = hashlib.sha256(seed).digest()
    values: list[float] = []
    while len(values) < dim:
        for chunk in struct.unpack(">8I", digest):
            values.append((chunk / 2147483647.5) - 1.0)
            if len(values) == dim:
                break
        digest = hashlib.sha256(digest + seed).digest()

    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0.0:
        values[0] = 1.0
        norm = 1.0
    return [v / norm for v in values]


def _generate_embeddings(
    text_values: list[str], *, dim: int = 1536
) -> tuple[list[list[float]], str]:
    """Generate semantic embeddings in bounded batches; local vectors require explicit opt-in."""
    embedding_config_mod = _load_embedding_config_module()
    emb_cfg = embedding_config_mod.resolve_embedding_config()
    if emb_cfg.provider == "local":
        if not emb_cfg.local_allowed:
            app_env = os.getenv("APP_ENV", "development").strip().lower()
            allowed_envs = ", ".join(sorted(embedding_config_mod.ALLOWED_LOCAL_EMBEDDING_ENVS))
            raise RuntimeError(
                "The deterministic local embedding provider is allowed only in "
                f"{allowed_envs}; APP_ENV={app_env!r}."
            )
        return (
            [_local_embedding(text_value, dim=dim) for text_value in text_values],
            f"local-deterministic-sha256-{dim}",
        )

    if not emb_cfg.api_key:
        raise WorkerPermanentError(
            "Embedding indexing requires EMBEDDING_API_KEY, OPENAI_API_KEY, or LLM_API_KEY "
            "with an OpenAI-compatible EMBEDDING_BASE_URL (or explicit EMBEDDING_PROVIDER=local "
            "in non-production)."
        )

    api_key = emb_cfg.api_key
    api_base = emb_cfg.base_url
    model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
    batch_size = _env_int("EMBEDDING_BATCH_SIZE", 64)
    if batch_size < 1:
        raise ValueError("EMBEDDING_BATCH_SIZE must be greater than zero.")

    vectors: list[list[float]] = []
    for offset in range(0, len(text_values), batch_size):
        batch = text_values[offset : offset + batch_size]
        payload = json.dumps({"model": model, "input": batch}).encode("utf-8")
        request = urllib.request.Request(
            f"{api_base}/embeddings",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in {408, 429} or exc.code >= 500:
                raise WorkerTransientError(
                    f"Embedding provider transient HTTP {exc.code} for model {model}.",
                    status_code=exc.code,
                ) from exc
            raise WorkerPermanentError(
                f"Embedding provider rejected request with HTTP {exc.code} for model {model}.",
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise WorkerTransientError(
                f"Embedding provider network/timeout error for model {model}: {type(exc).__name__}."
            ) from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Embedding provider returned malformed JSON for model {model}."
            ) from exc
        raw_data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(raw_data, list) or len(raw_data) != len(batch):
            raise ValueError(f"Embedding provider returned an invalid batch for model {model}.")

        indexed_vectors: list[list[float] | None] = [None] * len(batch)
        for item in raw_data:
            if not isinstance(item, dict):
                raise TypeError("Embedding provider returned an invalid vector entry.")
            index = item.get("index")
            raw_vector = item.get("embedding")
            if (
                not isinstance(index, int)
                or isinstance(index, bool)
                or index < 0
                or index >= len(batch)
                or not isinstance(raw_vector, list)
                or len(raw_vector) != dim
            ):
                raise ValueError(
                    f"Expected indexed {dim}-dim embeddings from {model}; "
                    "provider response shape was invalid."
                )
            vector = [float(value) for value in raw_vector]
            if not all(math.isfinite(value) for value in vector):
                raise ValueError(f"Embedding provider returned a non-finite value from {model}.")
            indexed_vectors[index] = vector
        if any(vector is None for vector in indexed_vectors):
            raise ValueError(f"Embedding provider omitted an input vector for model {model}.")
        vectors.extend([vector for vector in indexed_vectors if vector is not None])

    return vectors, model


def _generate_embedding(text_value: str, *, dim: int = 1536) -> tuple[list[float], str]:
    """Generate one embedding while preserving the original helper contract."""
    vectors, model = _generate_embeddings([text_value], dim=dim)
    return vectors[0], model


def _format_pgvector(vector: list[float]) -> str:
    """Format float vector as pgvector text literal."""
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def _normalize_text_nfc(text_value: str | None) -> str:
    if not text_value:
        return ""
    return unicodedata.normalize("NFC", _ZERO_WIDTH_RE.sub("", text_value))


def _build_contextual_passage_text(
    *,
    document_title: str | None,
    clause_ref: str | None,
    title: str | None,
    content: str | None,
) -> str:
    """Build deterministic contextual text combining document/clause/title + body (0 LLM calls)."""
    header_parts = [
        _normalize_text_nfc(part).strip()
        for part in (document_title, clause_ref, title)
        if part and _normalize_text_nfc(part).strip()
    ]
    body = _normalize_text_nfc(content).strip()
    if header_parts and body:
        return f"{' | '.join(header_parts)}\n{body}"
    if header_parts:
        return " | ".join(header_parts)
    return body


def _compute_content_sha256(contextual_text: str, *, model_name: str, dim: int) -> str:
    canonical = f"{model_name.strip()}|{int(dim)}|{_normalize_text_nfc(contextual_text)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_target_embedding_model(*, dim: int) -> str:
    if _load_embedding_config_module().resolve_embedding_config().provider == "local":
        return f"local-deterministic-sha256-{dim}"
    return os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")


def _embed_passages_with_fallback(
    passage_texts: list[str],
    *,
    dim: int,
    embed_fn: Callable[[str], tuple[list[float], str]] | None = None,
    embed_batch_fn: Callable[[list[str]], tuple[list[list[float]], str]] | None = None,
) -> tuple[list[list[float] | None], str, int]:
    """Embed texts in batch, falling back per item so one transient error cannot abort all rows."""
    if not passage_texts:
        return [], "", 0

    if embed_batch_fn is not None:
        try:
            vectors, model_name = embed_batch_fn(passage_texts)
            if len(vectors) != len(passage_texts):
                raise ValueError(
                    f"Embedding provider returned {len(vectors)} vectors for "
                    f"{len(passage_texts)} passages."
                )
            return list(vectors), model_name, 0
        except Exception as exc:
            if len(passage_texts) == 1:
                raise
            logger.warning(
                "embedding_batch_fallback_to_individual",
                batch_size=len(passage_texts),
                error=str(exc),
            )
            results: list[list[float] | None] = []
            resolved_model = ""
            failed = 0
            for text_value in passage_texts:
                try:
                    single_vecs, single_model = embed_batch_fn([text_value])
                    if len(single_vecs) != 1:
                        raise ValueError("Expected 1 vector in single-item fallback.")
                    results.append(single_vecs[0])
                    resolved_model = resolved_model or single_model
                except Exception as item_exc:
                    failed += 1
                    logger.warning("embedding_item_failed", error=str(item_exc))
                    results.append(None)
            if failed == len(passage_texts):
                raise
            return results, resolved_model, failed

    if embed_fn is not None:
        embedded = [embed_fn(text_value) for text_value in passage_texts]
        vectors = [vector for vector, _ in embedded]
        model_name = embedded[0][1] if embedded else f"unconfigured-{dim}"
        if any(model != model_name for _, model in embedded):
            raise ValueError("Embedding provider model changed within one indexing batch.")
        return list(vectors), model_name, 0

    try:
        vectors, model_name = _generate_embeddings(passage_texts, dim=dim)
        return list(vectors), model_name, 0
    except WorkerPermanentError:
        raise
    except Exception as exc:
        if len(passage_texts) == 1:
            raise
        logger.warning(
            "embedding_api_batch_fallback_to_individual",
            batch_size=len(passage_texts),
            error_type=type(exc).__name__,
        )
        results = []
        resolved_model = _resolve_target_embedding_model(dim=dim)
        failed = 0
        for text_value in passage_texts:
            try:
                vec, item_model = _generate_embedding(text_value, dim=dim)
                results.append(vec)
                resolved_model = item_model
            except Exception as item_exc:
                failed += 1
                logger.warning("embedding_api_item_failed", error=str(item_exc))
                results.append(None)
        if failed == len(passage_texts):
            raise
        return results, resolved_model, failed


async def _index_passages_async(
    document_version_id: str,
    database_url: str,
    *,
    embed_fn: Callable[[str], tuple[list[float], str]] | None = None,
    embed_batch_fn: Callable[[list[str]], tuple[list[list[float]], str]] | None = None,
) -> dict[str, object]:
    """Upsert current pgvector embeddings for passages in one document version (SHA-256 delta)."""
    dim = _env_int("EMBEDDING_DIM", 1536)
    max_concurrency = max(1, _env_int("EMBEDDING_MAX_CONCURRENCY", 2))
    engine = create_async_engine(database_url)
    indexed_count = 0
    deleted_count = 0
    skipped_unchanged_count = 0
    failed_count = 0
    model_name = ""
    try:
        async with engine.begin() as connection:
            deleted = await connection.execute(
                text(
                    """
                    DELETE FROM passage_embeddings AS pe
                    USING passages AS p
                    WHERE pe.passage_id = p.id
                      AND p.document_version_id = :dv_id
                      AND (
                          p.is_tombstoned = TRUE
                          OR p.status IN ('withdrawn', 'quarantined')
                      )
                    """
                ),
                {"dv_id": document_version_id},
            )
            deleted_count = max(0, int(deleted.rowcount or 0))
            passages = list(
                (
                    await connection.execute(
                        text(
                            """
                            SELECT id, title, content, clause_ref, document_id
                            FROM passages
                            WHERE document_version_id = :dv_id
                              AND is_tombstoned = FALSE
                              AND status NOT IN ('withdrawn', 'quarantined')
                            """
                        ),
                        {"dv_id": document_version_id},
                    )
                )
                .mappings()
                .all()
            )
            doc_titles: dict[str, str] = {}
            existing_fingerprints: dict[str, tuple[str, str | None]] = {}
            if passages:
                try:
                    doc_rows = (
                        await connection.execute(
                            text(
                                """
                                SELECT d.id, d.title
                                FROM documents AS d
                                JOIN passages AS p ON p.document_id = d.id
                                WHERE p.document_version_id = :dv_id
                                """
                            ),
                            {"dv_id": document_version_id},
                        )
                    ).mappings().all()
                    for row in doc_rows:
                        if row.get("id") and row.get("title"):
                            doc_titles[str(row["id"])] = str(row["title"])
                except Exception:
                    doc_titles = {}
                try:
                    emb_rows = (
                        await connection.execute(
                            text(
                                """
                                SELECT pe.passage_id, pe.embedding_model, pe.content_sha256
                                FROM passage_embeddings AS pe
                                JOIN passages AS p ON p.id = pe.passage_id
                                WHERE p.document_version_id = :dv_id
                                """
                            ),
                            {"dv_id": document_version_id},
                        )
                    ).mappings().all()
                    for row in emb_rows:
                        pid_val = row.get("passage_id")
                        if pid_val:
                            existing_fingerprints[str(pid_val)] = (
                                str(row.get("embedding_model") or ""),
                                str(row["content_sha256"]) if row.get("content_sha256") else None,
                            )
                except Exception:
                    existing_fingerprints = {}

        target_model = _resolve_target_embedding_model(dim=dim)
        dirty_passages: list[tuple[dict[str, Any], str, str]] = []
        for row in passages:
            pid = str(row["id"])
            doc_id = str(row.get("document_id") or "")
            contextual_text = _build_contextual_passage_text(
                document_title=doc_titles.get(doc_id),
                clause_ref=str(row.get("clause_ref") or "") or None,
                title=str(row.get("title") or ""),
                content=str(row.get("content") or ""),
            )
            expected_sha = _compute_content_sha256(
                contextual_text,
                model_name=target_model,
                dim=dim,
            )
            existing = existing_fingerprints.get(pid)
            if (
                existing is not None
                and existing[1] is not None
                and existing[0] == target_model
                and existing[1] == expected_sha
                and embed_fn is None
                and embed_batch_fn is None
            ):
                skipped_unchanged_count += 1
                continue
            dirty_passages.append((dict(row), contextual_text, expected_sha))

        if dirty_passages:
            batch_size = max(1, _env_int("EMBEDDING_BATCH_SIZE", 64))
            sem = asyncio.Semaphore(max_concurrency)

            async def _embed_chunk(
                chunk: list[tuple[dict[str, Any], str, str]],
            ) -> tuple[list[list[float] | None], str, int]:
                async with sem:
                    return await asyncio.to_thread(
                        _embed_passages_with_fallback,
                        [item[1] for item in chunk],
                        dim=dim,
                        embed_fn=embed_fn,
                        embed_batch_fn=embed_batch_fn,
                    )

            chunks = [
                dirty_passages[i : i + batch_size]
                for i in range(0, len(dirty_passages), batch_size)
            ]
            chunk_results = await asyncio.gather(*(_embed_chunk(c) for c in chunks))

            vectors: list[list[float] | None] = []
            for chunk_vecs, chunk_model, chunk_failed in chunk_results:
                vectors.extend(chunk_vecs)
                failed_count += chunk_failed
                if chunk_model:
                    if model_name and model_name != chunk_model:
                        raise ValueError("Embedding provider model changed within one batch.")
                    model_name = chunk_model
        else:
            vectors = []
            model_name = target_model if passages else ""

        if len(vectors) != len(dirty_passages):
            raise ValueError(
                f"Embedding provider returned {len(vectors)} vectors for "
                f"{len(dirty_passages)} passages."
            )

        prepared: list[dict[str, str]] = []
        for (passage, contextual_text, _), vector in zip(dirty_passages, vectors, strict=True):
            if vector is None:
                continue
            if len(vector) != dim:
                raise ValueError(
                    f"Expected {dim}-dim embedding for passage {passage['id']}, got {len(vector)}."
                )
            if not all(math.isfinite(value) for value in vector):
                raise ValueError(
                    f"Embedding for passage {passage['id']} contains non-finite values."
                )
            final_sha = _compute_content_sha256(
                contextual_text,
                model_name=model_name or target_model,
                dim=dim,
            )
            prepared.append(
                {
                    "pid": str(passage["id"]),
                    "dv_id": document_version_id,
                    "model": model_name or target_model,
                    "sha": final_sha,
                    "vec": _format_pgvector(vector),
                }
            )

        if prepared:
            upsert_stmt = text(
                """
                INSERT INTO passage_embeddings (
                    passage_id,
                    embedding_model,
                    content_sha256,
                    embedding,
                    created_at,
                    updated_at
                )
                SELECT p.id, :model, :sha, CAST(:vec AS vector), now(), now()
                FROM passages AS p
                WHERE p.id = :pid
                  AND p.document_version_id = :dv_id
                  AND p.is_tombstoned = FALSE
                  AND p.status NOT IN ('withdrawn', 'quarantined')
                ON CONFLICT (passage_id) DO UPDATE
                SET embedding_model = EXCLUDED.embedding_model,
                    content_sha256 = EXCLUDED.content_sha256,
                    embedding = EXCLUDED.embedding,
                    updated_at = now()
                """
            )
            async with engine.begin() as connection:
                for param_row in prepared:
                    result = await connection.execute(upsert_stmt, param_row)
                    indexed_count += max(0, int(result.rowcount or 0))
    finally:
        await engine.dispose()

    return {
        "document_version_id": document_version_id,
        "status": "indexed",
        "indexed_count": indexed_count,
        "skipped_unchanged_count": skipped_unchanged_count,
        "failed_count": failed_count,
        "deleted_count": deleted_count,
        "embedding_model": model_name if passages else None,
        "embedding_dim": dim,
        "indexed_at": datetime.now(VN_TZ).isoformat(),
    }


@app.task(
    bind=True,
    max_retries=DEFAULT_MAX_RETRIES,
    name="src.tasks.index_task.index_passages",
)
def index_passages(self: Task, document_version_id: str) -> dict[str, object]:
    """Recompute pgvector embeddings for curated passages belonging to a document version."""
    database_url = os.getenv(
        "DATABASE_URL", "postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db"
    )
    try:
        return asyncio.run(_index_passages_async(document_version_id, database_url))
    except Exception as exc:
        handle_task_exception(
            self,
            exc,
            logger=logger,
            event="index_passages",
            context={"document_version_id": document_version_id},
        )
        raise  # pragma: no cover - unreachable, keeps mypy return check satisfied


@app.task(
    bind=True,
    max_retries=DEFAULT_MAX_RETRIES,
    name="src.tasks.index_task.activate_scheduled_policies",
)
def activate_scheduled_policies(self: Task) -> dict[str, object]:
    """Promote due scheduled policies and record change impact in one DB transaction."""
    database_url = os.getenv(
        "DATABASE_URL", "postgresql+asyncpg://ckpa:ckpa_pass@localhost:5432/ckpa_db"
    )
    try:
        return asyncio.run(_activate_scheduled_policies(database_url))
    except Exception as exc:
        handle_task_exception(
            self,
            exc,
            logger=logger,
            event="activate_scheduled_policies",
        )
        raise  # pragma: no cover - unreachable, keeps mypy return check satisfied


async def _activate_scheduled_policies(database_url: str) -> dict[str, object]:
    now_vn = datetime.now(VN_TZ)
    engine = create_async_engine(database_url)
    activated_count = 0
    try:
        async with engine.begin() as connection:
            due_versions = (
                await connection.execute(
                    text(
                        """
                        SELECT pv.id, pv.document_version_id, pv.policy_id,
                               pv.supersedes_version_id,
                               dv.supersedes_version_id AS source_supersedes_version_id
                        FROM policy_versions AS pv
                        JOIN document_versions AS dv
                          ON dv.id = pv.document_version_id
                        WHERE pv.status = 'scheduled' AND pv.effective_from <= :now_vn
                        FOR UPDATE OF pv
                        """
                    ),
                    {"now_vn": now_vn},
                )
            ).mappings().all()

            for version in due_versions:
                policy_version_id = str(version["id"])
                document_version_id = str(version["document_version_id"])
                policy_id = str(version["policy_id"])
                transition = await connection.execute(
                    text(
                        """
                        UPDATE policy_versions
                        SET status = 'effective', updated_at = now()
                        WHERE id = :policy_version_id AND status = 'scheduled'
                        """
                    ),
                    {"policy_version_id": policy_version_id},
                )
                if transition.rowcount != 1:
                    continue

                supersedes_id = (
                    version["supersedes_version_id"]
                    or version["source_supersedes_version_id"]
                )
                previous_versions: Sequence[RowMapping] = ()
                if supersedes_id:
                    previous_versions = (
                        await connection.execute(
                            text(
                                """
                                UPDATE policy_versions
                                SET status = 'superseded', updated_at = now()
                                WHERE policy_id = :policy_id
                                  AND (
                                      document_version_id = :supersedes_id
                                      OR id = :supersedes_id
                                  )
                                  AND status = 'effective'
                                RETURNING id, document_version_id
                                """
                            ),
                            {"policy_id": policy_id, "supersedes_id": supersedes_id},
                        )
                    ).mappings().all()

                await connection.execute(
                    text(
                        """
                        UPDATE document_versions
                        SET status = 'effective', updated_at = now()
                        WHERE id = :document_version_id
                          AND status = 'scheduled'
                        """
                    ),
                    {"document_version_id": document_version_id},
                )
                await connection.execute(
                    text(
                        """
                        UPDATE passages
                        SET status = 'effective', updated_at = now()
                        WHERE document_version_id = :document_version_id
                          AND is_tombstoned = FALSE
                          AND status = 'scheduled'
                        """
                    ),
                    {"document_version_id": document_version_id},
                )
                await connection.execute(
                    text(
                        """
                        UPDATE critical_fields
                        SET status = 'effective', updated_at = now()
                        WHERE policy_version_id = :policy_version_id
                          AND is_tombstoned = FALSE
                          AND status = 'scheduled'
                        """
                    ),
                    {"policy_version_id": policy_version_id},
                )

                answer_ids = (
                    await connection.execute(
                        text(
                            """
                            SELECT DISTINCT answer_package_id
                            FROM answer_citations
                            WHERE document_version_id = :document_version_id
                               OR policy_version_id = :policy_version_id
                            """
                        ),
                        {
                            "document_version_id": document_version_id,
                            "policy_version_id": policy_version_id,
                        },
                    )
                ).scalars().all()
                if answer_ids:
                    await connection.execute(
                        text(
                            """
                            UPDATE answer_packages
                            SET is_stale = true, status = 'stale', updated_at = now()
                            WHERE id IN (
                                SELECT answer_package_id
                                FROM answer_citations
                                WHERE document_version_id = :document_version_id
                                   OR policy_version_id = :policy_version_id
                            )
                            """
                        ),
                        {
                            "document_version_id": document_version_id,
                            "policy_version_id": policy_version_id,
                        },
                    )

                await connection.execute(
                    text(
                        """
                        INSERT INTO policy_lifecycle_events
                            (
                                policy_version_id, from_status, to_status,
                                actor_id, actor_role, reason
                            )
                        VALUES
                            (:policy_version_id, 'scheduled', 'effective',
                             'system:scheduled-activation', 'system',
                             'Scheduled activation reached effective_from in Asia/Ho_Chi_Minh.')
                        """
                    ),
                    {"policy_version_id": policy_version_id},
                )
                await connection.execute(
                    text(
                        """
                        INSERT INTO change_impact_reports
                            (id, event_type, source_type, source_id, policy_version_id,
                             document_version_id, actor_id, reason, stale_answers_marked,
                             active_view_refresh_interval_seconds, created_at, updated_at)
                        VALUES
                            (:id, 'scheduled_activated', 'policy_lifecycle', :source_id,
                             :policy_version_id, :document_version_id,
                             'system:scheduled-activation',
                             'Scheduled policy became effective at its VN effective_from time.',
                             :stale_answers_marked, 60, now(), now())
                        """
                    ),
                    {
                        "id": f"IMP-{uuid4().hex[:16].upper()}",
                        "source_id": policy_version_id,
                        "policy_version_id": policy_version_id,
                        "document_version_id": document_version_id,
                        "stale_answers_marked": len(answer_ids),
                    },
                )

                for previous in previous_versions:
                    previous_id = str(previous["id"])
                    previous_document_version_id = str(previous["document_version_id"])
                    await connection.execute(
                        text(
                            """
                            UPDATE document_versions
                            SET status = 'superseded', updated_at = now()
                            WHERE id = :document_version_id
                              AND status = 'effective'
                            """
                        ),
                        {"document_version_id": previous_document_version_id},
                    )
                    await connection.execute(
                        text(
                            """
                            UPDATE passages
                            SET status = 'superseded', updated_at = now()
                            WHERE document_version_id = :document_version_id
                              AND is_tombstoned = FALSE
                              AND status = 'effective'
                            """
                        ),
                        {"document_version_id": previous_document_version_id},
                    )
                    await connection.execute(
                        text(
                            """
                            UPDATE critical_fields
                            SET status = 'superseded', updated_at = now()
                            WHERE policy_version_id = :policy_version_id
                              AND is_tombstoned = FALSE
                              AND status = 'effective'
                            """
                        ),
                        {"policy_version_id": previous_id},
                    )
                    previous_answer_ids = (
                        await connection.execute(
                            text(
                                """
                                SELECT DISTINCT answer_package_id
                                FROM answer_citations
                                WHERE document_version_id = :document_version_id
                                   OR policy_version_id = :policy_version_id
                                """
                            ),
                            {
                                "document_version_id": previous_document_version_id,
                                "policy_version_id": previous_id,
                            },
                        )
                    ).scalars().all()
                    if previous_answer_ids:
                        await connection.execute(
                            text(
                                """
                                UPDATE answer_packages
                                SET is_stale = true, status = 'stale', updated_at = now()
                                WHERE id IN (
                                    SELECT answer_package_id
                                    FROM answer_citations
                                    WHERE document_version_id = :document_version_id
                                       OR policy_version_id = :policy_version_id
                                )
                                """
                            ),
                            {
                                "document_version_id": previous_document_version_id,
                                "policy_version_id": previous_id,
                            },
                        )
                    await connection.execute(
                        text(
                            """
                            INSERT INTO policy_lifecycle_events
                                (policy_version_id, from_status, to_status, actor_id,
                                 actor_role, reason)
                            VALUES
                                (:policy_version_id, 'effective', 'superseded',
                                 'system:scheduled-activation', 'system',
                                 'Superseded by newly effective scheduled policy.')
                            """
                        ),
                        {"policy_version_id": previous_id},
                    )
                    await connection.execute(
                        text(
                            """
                            INSERT INTO change_impact_reports
                                (id, event_type, source_type, source_id, policy_version_id,
                                 document_version_id, actor_id, reason, stale_answers_marked,
                                 active_view_refresh_interval_seconds, created_at, updated_at)
                            VALUES
                                (:id, 'lifecycle_superseded', 'policy_lifecycle', :source_id,
                                 :policy_version_id, :document_version_id,
                                 'system:scheduled-activation',
                                 'Prior policy version superseded on scheduled activation.',
                                 :stale_answers_marked, 60, now(), now())
                            """
                        ),
                        {
                            "id": f"IMP-{uuid4().hex[:16].upper()}",
                            "source_id": previous_id,
                            "policy_version_id": previous_id,
                            "document_version_id": previous_document_version_id,
                            "stale_answers_marked": len(previous_answer_ids),
                        },
                    )
                activated_count += 1
    finally:
        await engine.dispose()

    if activated_count > 0:
        _bump_retrieval_cache_epoch()

    return {
        "checked_at_vn": now_vn.isoformat(),
        "activated_count": activated_count,
        "timezone": "Asia/Ho_Chi_Minh",
        "status": "completed",
    }


@app.task(
    bind=True,
    max_retries=3,
    soft_time_limit=60,
    time_limit=90,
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
    sla_max_seconds = _env_int("CACHE_WITHDRAWAL_MAX_SECONDS", 300)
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
            now_vn_iso = datetime.now(VN_TZ).isoformat()
            _set_redis_with_ttl(
                client,
                f"{WITHDRAWN_TOMBSTONE_PREFIX}pv:{policy_version_id}",
                now_vn_iso,
                _REDIS_RETENTION_TTL_SECONDS,
            )
            if document_version_id:
                _set_redis_with_ttl(
                    client,
                    f"{WITHDRAWN_TOMBSTONE_PREFIX}dv:{document_version_id}",
                    now_vn_iso,
                    _REDIS_RETENTION_TTL_SECONDS,
                )

            keys_to_delete: set[str | bytes] = set()
            for set_key in dict.fromkeys(index_sets):
                members = client.smembers(set_key)
                if members:
                    keys_to_delete.update(members)
            if keys_to_delete:
                purged_keys = int(client.delete(*keys_to_delete))
            cleared_sets = int(client.delete(*dict.fromkeys(index_sets)))
            client.incr(RETRIEVAL_CACHE_EPOCH_KEY)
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
    start_time = _parse_hhmm(os.getenv("SUPPORT_HOURS_START", "08:00"), (8, 0))
    end_time = _parse_hhmm(os.getenv("SUPPORT_HOURS_END", "17:00"), (17, 0))
    return start_time <= now_vn.time().replace(tzinfo=None) <= end_time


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
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning("ops06_uptime_db_probe_failed", error_type=type(exc).__name__)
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
                expire_fn = getattr(client, "expire", None)
                if callable(expire_fn):
                    expire_fn(day_key, _REDIS_RETENTION_TTL_SECONDS)
                if healthy:
                    healthy_probes = int(client.hincrby(day_key, "healthy", 1))
                else:
                    healthy_probes = int(client.hget(day_key, "healthy") or 0)
            elif redis_ok:
                total_probes = int(client.hget(day_key, "total") or 0)
                healthy_probes = int(client.hget(day_key, "healthy") or 0)
        finally:
            client.close()
    except (redis.RedisError, OSError, TimeoutError) as exc:
        logger.warning("ops06_uptime_redis_probe_failed", error_type=type(exc).__name__)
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
