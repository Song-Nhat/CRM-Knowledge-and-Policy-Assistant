"""Permission-scoped, withdrawal-invalidated retrieval cache (SEC 01, KNW 04, OPS 02) [CKPA-105]."""

from __future__ import annotations

import hashlib
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass

from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import PolicyLifecycleStatus


@dataclass(slots=True)
class _CacheEntry:
    passages: tuple[PassageSummary, ...]
    expires_at: float
    document_version_ids: frozenset[str]
    allowed_audiences: frozenset[str]
    user_id: str


class PermissionScopedRetrievalCache:
    """In-memory TTL cache strictly partitioned by user/audience and purged on withdrawal.

    Implements CachePurgePort (`purge_policy_caches`). Never shares cached entries across
    different user_id/allowed_audiences sets, and Layer 5 authoritative re-fetch remains
    mandatory before releasing any AnswerPackage.

    Note: This cache is process-local (in-memory). Before enabling it in a multi-worker
    production deployment, wire `AdminService` withdrawal/RBAC events to Redis pub-sub or
    a shared distributed purge mechanism so all workers invalidate concurrently.
    """

    def __init__(self, *, ttl_seconds: float = 120.0, max_entries: int = 512) -> None:
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("ttl_seconds must be > 0 and max_entries >= 1.")
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._doc_version_index: dict[str, set[str]] = {}
        self._withdrawn_doc_versions: set[str] = set()
        self._epoch: int = 0

    def _build_key(self, user: AuthenticatedUser, spec: HybridQuerySpec) -> str:
        norm_query = " ".join(unicodedata.normalize("NFC", spec.query).strip().lower().split())
        roles_part = ",".join(sorted(r.value for r in user.roles))
        aud_part = ",".join(sorted(user.allowed_audiences))
        versions_part = ",".join(sorted(spec.applicable_version_ids))
        raw = "|".join(
            [
                f"epoch={self._epoch}",
                f"uid={user.user_id}",
                f"roles={roles_part}",
                f"aud={aud_part}",
                f"q={norm_query}",
                f"gd={spec.governing_date.isoformat() if spec.governing_date else ''}",
                f"scope={spec.scope_filter or ''}",
                f"vers={versions_part}",
                f"hist={int(spec.allow_historical)}",
                f"fut={int(spec.allow_future_preview)}",
                f"k={spec.top_k}",
            ]
        )
        return "ret:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, user: AuthenticatedUser, spec: HybridQuerySpec) -> list[PassageSummary] | None:
        """Return cached passages only for the matching user/audience and non-withdrawn versions."""
        key = self._build_key(user, spec)
        entry = self._entries.get(key)
        if entry is None:
            return None

        now = time.monotonic()
        if now >= entry.expires_at:
            self._evict_key(key)
            return None

        if entry.user_id != user.user_id or entry.allowed_audiences != user.allowed_audiences:
            return None

        if entry.document_version_ids & self._withdrawn_doc_versions:
            self._evict_key(key)
            return None

        # Defensive per-passage RBAC and lifecycle re-check prior to returning cache hit.
        for passage in entry.passages:
            if (
                passage.is_tombstoned
                or passage.status == PolicyLifecycleStatus.WITHDRAWN
                or passage.document_version_id in self._withdrawn_doc_versions
                or not check_policy_audience(user, passage.audience)
            ):
                self._evict_key(key)
                return None

        self._entries.move_to_end(key)
        return list(entry.passages)

    def put(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        passages: list[PassageSummary],
    ) -> str:
        """Store filtered passages in cache and index by document_version_id for instant purge."""
        key = self._build_key(user, spec)
        doc_versions = frozenset(p.document_version_id for p in passages)
        if doc_versions & self._withdrawn_doc_versions:
            return key

        if key in self._entries:
            self._evict_key(key)
        elif len(self._entries) >= self._max_entries:
            oldest_key, _ = self._entries.popitem(last=False)
            self._remove_from_indexes(oldest_key)

        self._entries[key] = _CacheEntry(
            passages=tuple(passages),
            expires_at=time.monotonic() + self._ttl_seconds,
            document_version_ids=doc_versions,
            allowed_audiences=user.allowed_audiences,
            user_id=user.user_id,
        )
        for dv in doc_versions:
            self._doc_version_index.setdefault(dv, set()).add(key)
        return key

    async def purge_policy_caches(
        self,
        policy_version_id: str,
        document_version_id: str,
    ) -> int:
        """Immediately purge cached entries linked to withdrawn/superseded versions (KNW 04)."""
        _ = policy_version_id
        self._withdrawn_doc_versions.add(document_version_id)
        keys = list(self._doc_version_index.get(document_version_id, ()))
        for key in keys:
            self._evict_key(key)
        return len(keys)

    def invalidate_all(self) -> int:
        """Clear all cached entries (e.g., on RBAC policy change or bulk snapshot import)."""
        count = len(self._entries)
        self._entries.clear()
        self._doc_version_index.clear()
        self._epoch += 1
        return count

    def _evict_key(self, key: str) -> None:
        self._entries.pop(key, None)
        self._remove_from_indexes(key)

    def _remove_from_indexes(self, key: str) -> None:
        empty_dvs: list[str] = []
        for dv, keys in self._doc_version_index.items():
            keys.discard(key)
            if not keys:
                empty_dvs.append(dv)
        for dv in empty_dvs:
            self._doc_version_index.pop(dv, None)


_SHARED_RETRIEVAL_CACHE: PermissionScopedRetrievalCache | None = None


def get_shared_retrieval_cache() -> PermissionScopedRetrievalCache:
    """Return the process-local singleton retrieval cache shared across DB-backed searches."""
    global _SHARED_RETRIEVAL_CACHE
    if _SHARED_RETRIEVAL_CACHE is None:
        _SHARED_RETRIEVAL_CACHE = PermissionScopedRetrievalCache()
    return _SHARED_RETRIEVAL_CACHE
