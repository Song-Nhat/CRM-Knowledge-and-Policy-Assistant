"""Permission-scoped, withdrawal-invalidated retrieval cache (SEC 01, KNW 04, OPS 02/05)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import redis

from src.config import settings
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import PolicyLifecycleStatus

logger = logging.getLogger(__name__)

_DOC_CACHE_INDEX_PREFIX = "doc_cache_keys:"
_POLICY_CACHE_INDEX_PREFIX = "policy_cache_keys:"
_SEARCH_INDEX_CACHE_PREFIX = "search_index_keys:"
_WITHDRAWN_DV_TOMBSTONE_PREFIX = "ckpa:withdrawn:dv:"
_WITHDRAWN_PV_TOMBSTONE_PREFIX = "ckpa:withdrawn:pv:"
_WITHDRAWN_TOMBSTONE_TTL_SECONDS = 40 * 86400
_REDIS_EPOCH_KEY = "ckpa:retrieval_cache:epoch"
_REDIS_BACKOFF_SECONDS = 5.0


def _set_redis_with_ttl(client: Any, key: str, value: str, ttl_seconds: int) -> None:
    """Write a Redis key with TTL while staying compatible with minimal test fakes."""
    try:
        client.set(key, value, ex=ttl_seconds)
    except TypeError:
        client.set(key, value)
        expire_fn = getattr(client, "expire", None)
        if callable(expire_fn):
            expire_fn(key, ttl_seconds)


@dataclass(slots=True)
class _CacheEntry:
    passages: tuple[PassageSummary, ...]
    expires_at: float
    document_version_ids: frozenset[str]
    policy_version_ids: frozenset[str]
    allowed_audiences: frozenset[str]
    user_id: str


class PermissionScopedRetrievalCache:
    """Redis-backed TTL cache strictly partitioned by user/audience and purged on withdrawal.

    Implements CachePurgePort (`purge_policy_caches`). Never shares cached entries across
    different user_id/allowed_audiences sets, checks shared Redis withdrawal tombstones
    (`ckpa:withdrawn:dv:{dv}`) before caching or serving hits, and fails closed on Redis
    errors in staging/production (never serving process-local RAM). Layer 5 authoritative
    re-fetch remains mandatory before releasing any AnswerPackage.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 120.0,
        max_entries: int = 512,
        redis_client: Any | None = None,
        use_redis: bool = True,
    ) -> None:
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("ttl_seconds must be > 0 and max_entries >= 1.")
        self._lock = threading.Lock()
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._doc_version_index: dict[str, set[str]] = {}
        self._policy_version_index: dict[str, set[str]] = {}
        self._withdrawn_doc_versions: set[str] = set()
        self._withdrawn_policy_versions: set[str] = set()
        self._epoch: int = 0
        self._redis_client: Any | None = redis_client
        self._explicit_redis_client: bool = redis_client is not None
        self._use_redis: bool = use_redis
        self._redis_backoff_until: float = 0.0

    @staticmethod
    def _is_strict_distributed_env() -> bool:
        return settings.APP_ENV.strip().lower() in {"staging", "production"}

    @staticmethod
    def _today_vn() -> date:
        return datetime.now(ZoneInfo(settings.APP_TIMEZONE)).date()

    def _get_redis_client(self, *, bypass_backoff: bool = False) -> Any | None:
        if not self._use_redis:
            return None
        with self._lock:
            if not bypass_backoff and time.monotonic() < self._redis_backoff_until:
                return None
            if self._redis_client is not None:
                return self._redis_client
        try:
            new_client = redis.Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=0.3,
                socket_timeout=0.3,
            )
        except Exception:
            self._note_redis_failure()
            return None
        with self._lock:
            if self._redis_client is None:
                self._redis_client = new_client
                return new_client
            return self._redis_client

    def _note_redis_failure(self, failed_client: Any | None = None) -> None:
        with self._lock:
            self._redis_backoff_until = time.monotonic() + _REDIS_BACKOFF_SECONDS
            if not self._explicit_redis_client and (
                failed_client is None or self._redis_client is failed_client
            ):
                # Drop reference without .close() so sibling threads' in-flight ops are not aborted.
                self._redis_client = None

    def _clear_redis_backoff(self) -> None:
        with self._lock:
            self._redis_backoff_until = 0.0

    @staticmethod
    def _has_redis_tombstone(
        client: Any,
        doc_version_ids: Iterable[str],
        policy_version_ids: Iterable[str] = (),
    ) -> bool:
        dvs = sorted({dv for dv in doc_version_ids if dv})
        pvs = sorted({pv for pv in policy_version_ids if pv})
        tombstone_keys = [f"{_WITHDRAWN_DV_TOMBSTONE_PREFIX}{dv}" for dv in dvs] + [
            f"{_WITHDRAWN_PV_TOMBSTONE_PREFIX}{pv}" for pv in pvs
        ]
        if not tombstone_keys:
            return False
        values = client.mget(tombstone_keys)
        return any(val is not None for val in values)

    @staticmethod
    def _evict_redis_key(client: Any, key: str) -> None:
        try:
            client.delete(key)
        except (redis.RedisError, OSError):
            pass

    @staticmethod
    def _passages_allowed(
        user: AuthenticatedUser,
        passages: Iterable[PassageSummary],
        withdrawn_doc_versions: set[str] | frozenset[str],
    ) -> bool:
        for passage in passages:
            if (
                passage.is_tombstoned
                or passage.status == PolicyLifecycleStatus.WITHDRAWN
                or passage.document_version_id in withdrawn_doc_versions
                or not check_policy_audience(user, passage.audience)
            ):
                return False
        return True

    @staticmethod
    def _read_redis_epoch(client: Any) -> int:
        raw = client.get(_REDIS_EPOCH_KEY)
        if raw is None:
            return 0
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            return int(raw)
        except (ValueError, TypeError):
            return 0

    def _build_key_with_epoch(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        epoch_part: str,
    ) -> str:
        norm_query = " ".join(unicodedata.normalize("NFC", spec.query).strip().lower().split())
        roles_part = ",".join(sorted(r.value for r in user.roles))
        aud_part = ",".join(sorted(user.allowed_audiences))
        versions_part = ",".join(sorted(spec.applicable_version_ids))
        effective_date = spec.governing_date or self._today_vn()
        raw = "|".join(
            [
                epoch_part,
                f"uid={user.user_id}",
                f"roles={roles_part}",
                f"aud={aud_part}",
                f"q={norm_query}",
                f"gd={effective_date.isoformat()}",
                f"scope={spec.scope_filter or ''}",
                f"vers={versions_part}",
                f"hist={int(spec.allow_historical)}",
                f"fut={int(spec.allow_future_preview)}",
                f"k={spec.top_k}",
            ]
        )
        return "ret:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _build_key(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        redis_epoch: int | None = None,
    ) -> str:
        if redis_epoch is not None:
            return self._build_key_with_epoch(user, spec, epoch_part=f"repoch={redis_epoch}")
        with self._lock:
            local_epoch = self._epoch
        return self._build_key_with_epoch(user, spec, epoch_part=f"epoch={local_epoch}")

    def _evict_local_keys(
        self,
        key: str,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
    ) -> None:
        with self._lock:
            self._evict_key_unlocked(key)
            local_key = self._build_key_with_epoch(user, spec, epoch_part=f"epoch={self._epoch}")
            self._evict_key_unlocked(local_key)

    def get(self, user: AuthenticatedUser, spec: HybridQuerySpec) -> list[PassageSummary] | None:
        """Return cached passages only for the matching user/audience and non-withdrawn versions."""
        strict_distributed = self._is_strict_distributed_env()
        client = self._get_redis_client()

        if client is not None:
            try:
                redis_epoch = self._read_redis_epoch(client)
                key = self._build_key(user, spec, redis_epoch=redis_epoch)
                raw_payload = client.get(key)
            except (redis.RedisError, OSError):
                self._note_redis_failure(client)
                client = None
                if strict_distributed:
                    return None
            else:
                if raw_payload is None:
                    return None
                if isinstance(raw_payload, bytes):
                    raw_payload = raw_payload.decode("utf-8")
                try:
                    data = json.loads(raw_payload)
                    cached_user_id = str(data["user_id"])
                    cached_audiences = frozenset(data["allowed_audiences"])
                    cached_dvs = frozenset(data["document_version_ids"])
                    raw_pvs = data.get("policy_version_ids", ())
                    if not isinstance(raw_pvs, list | tuple):
                        raise TypeError("policy_version_ids must be a sequence")
                    cached_pvs = frozenset(str(pv) for pv in raw_pvs if pv)
                    passages = [
                        PassageSummary.model_validate(item) for item in data["passages"]
                    ]
                except (ValueError, TypeError, KeyError):
                    self._evict_redis_key(client, key)
                    self._evict_local_keys(key, user, spec)
                    return None

                if cached_user_id != user.user_id or cached_audiences != user.allowed_audiences:
                    return None

                all_dvs = cached_dvs | {p.document_version_id for p in passages}
                all_pvs = cached_pvs | frozenset(
                    pv for pv in spec.applicable_version_ids if pv
                )
                with self._lock:
                    withdrawn_snapshot = frozenset(self._withdrawn_doc_versions)
                    withdrawn_pv_snapshot = frozenset(self._withdrawn_policy_versions)
                if (all_dvs & withdrawn_snapshot) or (all_pvs & withdrawn_pv_snapshot):
                    self._evict_redis_key(client, key)
                    self._evict_local_keys(key, user, spec)
                    return None

                try:
                    tombstoned = self._has_redis_tombstone(client, all_dvs, all_pvs)
                except (redis.RedisError, OSError):
                    self._note_redis_failure(client)
                    return None
                if tombstoned or not self._passages_allowed(user, passages, withdrawn_snapshot):
                    self._evict_redis_key(client, key)
                    self._evict_local_keys(key, user, spec)
                    return None
                return passages

        if strict_distributed:
            return None

        with self._lock:
            key = self._build_key_with_epoch(user, spec, epoch_part=f"epoch={self._epoch}")
            entry = self._entries.get(key)
            if entry is None:
                return None

            now = time.monotonic()
            if now >= entry.expires_at:
                self._evict_key_unlocked(key)
                return None

            if entry.user_id != user.user_id or entry.allowed_audiences != user.allowed_audiences:
                return None

            if (entry.document_version_ids & self._withdrawn_doc_versions) or (
                entry.policy_version_ids & self._withdrawn_policy_versions
            ):
                self._evict_key_unlocked(key)
                return None

            # Defensive per-passage RBAC and lifecycle re-check prior to returning cache hit.
            if not self._passages_allowed(user, entry.passages, self._withdrawn_doc_versions):
                self._evict_key_unlocked(key)
                return None

            self._entries.move_to_end(key)
            return list(entry.passages)

    def put(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        passages: list[PassageSummary],
        *,
        policy_version_ids: Iterable[str] | None = None,
    ) -> str:
        """Store filtered passages in cache and index by document/policy version for purge."""
        doc_versions = frozenset(p.document_version_id for p in passages if p.document_version_id)
        pol_versions = frozenset(
            pv
            for pv in (
                policy_version_ids
                if policy_version_ids is not None
                else spec.applicable_version_ids
            )
            if pv
        )
        with self._lock:
            local_key = self._build_key_with_epoch(user, spec, epoch_part=f"epoch={self._epoch}")
            if (doc_versions & self._withdrawn_doc_versions) or (
                pol_versions & self._withdrawn_policy_versions
            ):
                return local_key

        key = local_key
        client = self._get_redis_client()
        if client is not None:
            try:
                redis_epoch = self._read_redis_epoch(client)
                key = self._build_key(user, spec, redis_epoch=redis_epoch)
                if self._has_redis_tombstone(client, doc_versions, pol_versions):
                    return key
                ttl_int = max(1, int(self._ttl_seconds))
                index_ttl = ttl_int + 60
                payload = json.dumps(
                    {
                        "user_id": user.user_id,
                        "allowed_audiences": sorted(user.allowed_audiences),
                        "document_version_ids": sorted(doc_versions),
                        "policy_version_ids": sorted(pol_versions),
                        "passages": [p.model_dump(mode="json") for p in passages],
                    },
                    ensure_ascii=False,
                )
                pipeline_fn = getattr(client, "pipeline", None)
                if callable(pipeline_fn):
                    pipe = pipeline_fn(transaction=False)
                    pipe.setex(key, ttl_int, payload)
                    for dv in sorted(doc_versions):
                        doc_set = f"{_DOC_CACHE_INDEX_PREFIX}{dv}"
                        search_set = f"{_SEARCH_INDEX_CACHE_PREFIX}{dv}"
                        pipe.sadd(doc_set, key)
                        pipe.expire(doc_set, index_ttl)
                        pipe.sadd(search_set, key)
                        pipe.expire(search_set, index_ttl)
                    for pv in sorted(pol_versions):
                        pol_set = f"{_POLICY_CACHE_INDEX_PREFIX}{pv}"
                        pv_search_set = f"{_SEARCH_INDEX_CACHE_PREFIX}{pv}"
                        pipe.sadd(pol_set, key)
                        pipe.expire(pol_set, index_ttl)
                        pipe.sadd(pv_search_set, key)
                        pipe.expire(pv_search_set, index_ttl)
                    pipe.execute()
                else:
                    client.setex(key, ttl_int, payload)
                    for dv in sorted(doc_versions):
                        doc_set = f"{_DOC_CACHE_INDEX_PREFIX}{dv}"
                        search_set = f"{_SEARCH_INDEX_CACHE_PREFIX}{dv}"
                        client.sadd(doc_set, key)
                        client.expire(doc_set, index_ttl)
                        client.sadd(search_set, key)
                        client.expire(search_set, index_ttl)
                    for pv in sorted(pol_versions):
                        pol_set = f"{_POLICY_CACHE_INDEX_PREFIX}{pv}"
                        pv_search_set = f"{_SEARCH_INDEX_CACHE_PREFIX}{pv}"
                        client.sadd(pol_set, key)
                        client.expire(pol_set, index_ttl)
                        client.sadd(pv_search_set, key)
                        client.expire(pv_search_set, index_ttl)
            except (redis.RedisError, OSError):
                self._note_redis_failure(client)
                key = local_key

        if self._is_strict_distributed_env():
            return key

        with self._lock:
            if (doc_versions & self._withdrawn_doc_versions) or (
                pol_versions & self._withdrawn_policy_versions
            ):
                return key
            local_key = self._build_key_with_epoch(user, spec, epoch_part=f"epoch={self._epoch}")
            if local_key in self._entries:
                self._evict_key_unlocked(local_key)
            elif len(self._entries) >= self._max_entries:
                oldest_key, _ = self._entries.popitem(last=False)
                self._remove_from_indexes_unlocked(oldest_key)

            self._entries[local_key] = _CacheEntry(
                passages=tuple(passages),
                expires_at=time.monotonic() + self._ttl_seconds,
                document_version_ids=doc_versions,
                policy_version_ids=pol_versions,
                allowed_audiences=user.allowed_audiences,
                user_id=user.user_id,
            )
            for dv in doc_versions:
                self._doc_version_index.setdefault(dv, set()).add(local_key)
            for pv in pol_versions:
                self._policy_version_index.setdefault(pv, set()).add(local_key)
        return key

    def _purge_redis_sync(
        self,
        policy_version_id: str,
        document_version_id: str,
    ) -> int:
        """Write shared withdrawal tombstones FIRST, then evict reverse-indexed Redis keys."""
        client = self._get_redis_client(bypass_backoff=True)
        if client is None:
            return 0
        now_vn_iso = datetime.now(ZoneInfo(settings.APP_TIMEZONE)).isoformat()
        index_sets = [
            f"{_DOC_CACHE_INDEX_PREFIX}{document_version_id}",
            f"{_SEARCH_INDEX_CACHE_PREFIX}{document_version_id}",
            f"{_POLICY_CACHE_INDEX_PREFIX}{policy_version_id}",
            f"{_SEARCH_INDEX_CACHE_PREFIX}{policy_version_id}",
        ]
        try:
            # Write shared tombstones BEFORE key deletion so sibling workers cannot re-cache.
            _set_redis_with_ttl(
                client,
                f"{_WITHDRAWN_DV_TOMBSTONE_PREFIX}{document_version_id}",
                now_vn_iso,
                _WITHDRAWN_TOMBSTONE_TTL_SECONDS,
            )
            if policy_version_id:
                _set_redis_with_ttl(
                    client,
                    f"{_WITHDRAWN_PV_TOMBSTONE_PREFIX}{policy_version_id}",
                    now_vn_iso,
                    _WITHDRAWN_TOMBSTONE_TTL_SECONDS,
                )
            redis_keys: set[str] = set()
            for set_key in index_sets:
                members = client.smembers(set_key) or ()
                for member in members:
                    redis_keys.add(
                        member.decode("utf-8") if isinstance(member, bytes) else str(member)
                    )
            deleted = int(client.delete(*redis_keys)) if redis_keys else 0
            client.delete(*index_sets)
            self._clear_redis_backoff()
            return deleted
        except (redis.RedisError, OSError):
            self._note_redis_failure(client)
            return 0

    async def purge_policy_caches(
        self,
        policy_version_id: str,
        document_version_id: str,
    ) -> int:
        """Immediately purge cached entries linked to withdrawn/superseded versions (KNW 04)."""
        with self._lock:
            if document_version_id:
                self._withdrawn_doc_versions.add(document_version_id)
            if policy_version_id:
                self._withdrawn_policy_versions.add(policy_version_id)
            keys_set = set(self._doc_version_index.get(document_version_id, ())) | set(
                self._policy_version_index.get(policy_version_id, ())
            )
            for key in keys_set:
                self._evict_key_unlocked(key)
            purged = len(keys_set)
        redis_deleted = await asyncio.to_thread(
            self._purge_redis_sync, policy_version_id, document_version_id
        )
        return max(purged, redis_deleted)

    def invalidate_all(self) -> int:
        """Clear all cached entries (e.g., on RBAC policy change or bulk snapshot import)."""
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            self._doc_version_index.clear()
            self._policy_version_index.clear()
            self._epoch += 1
        client = self._get_redis_client(bypass_backoff=True)
        if client is not None:
            try:
                client.incr(_REDIS_EPOCH_KEY)
                self._clear_redis_backoff()
            except (redis.RedisError, OSError, TimeoutError) as exc:
                logger.warning(
                    "retrieval_cache_redis_epoch_bump_failed epoch_key=%s error_type=%s",
                    _REDIS_EPOCH_KEY,
                    type(exc).__name__,
                )
                self._note_redis_failure(client)
        return count

    def reset_for_tests(self) -> None:
        """Reset in-memory cache state and backoff timers for deterministic test isolation."""
        with self._lock:
            self._entries.clear()
            self._doc_version_index.clear()
            self._policy_version_index.clear()
            self._withdrawn_doc_versions.clear()
            self._withdrawn_policy_versions.clear()
            self._epoch = 0
            self._redis_backoff_until = 0.0

    def _evict_key(self, key: str) -> None:
        with self._lock:
            self._evict_key_unlocked(key)

    def _evict_key_unlocked(self, key: str) -> None:
        self._entries.pop(key, None)
        self._remove_from_indexes_unlocked(key)

    def _remove_from_indexes_unlocked(self, key: str) -> None:
        empty_dvs: list[str] = []
        for dv, keys in self._doc_version_index.items():
            keys.discard(key)
            if not keys:
                empty_dvs.append(dv)
        for dv in empty_dvs:
            self._doc_version_index.pop(dv, None)
        empty_pvs: list[str] = []
        for pv, keys in self._policy_version_index.items():
            keys.discard(key)
            if not keys:
                empty_pvs.append(pv)
        for pv in empty_pvs:
            self._policy_version_index.pop(pv, None)


_SHARED_RETRIEVAL_CACHE: PermissionScopedRetrievalCache | None = None
_SHARED_CACHE_LOCK = threading.Lock()


def get_shared_retrieval_cache() -> PermissionScopedRetrievalCache:
    """Return the shared retrieval cache (Redis-backed across workers in staging/production)."""
    global _SHARED_RETRIEVAL_CACHE
    with _SHARED_CACHE_LOCK:
        if _SHARED_RETRIEVAL_CACHE is None:
            _SHARED_RETRIEVAL_CACHE = PermissionScopedRetrievalCache()
        return _SHARED_RETRIEVAL_CACHE
