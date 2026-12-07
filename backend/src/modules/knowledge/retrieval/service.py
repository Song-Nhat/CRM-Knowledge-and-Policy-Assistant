"""Pre-filtered hybrid Vietnamese retrieval service (ANS 02, VN 01, SEC 01, KNW 03)."""

import asyncio
import logging
import math
import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import select

from src.config import settings
from src.modules.knowledge.models import DocumentVersion, Passage, PassageEmbedding
from src.modules.knowledge.retrieval.cache import (
    PermissionScopedRetrievalCache,
    get_shared_retrieval_cache,
)
from src.modules.knowledge.retrieval.models import (
    VIETNAMESE_CRM_SYNONYMS,
    VIETNAMESE_NEGATIONS,
    VIETNAMESE_UNACCENT_MAPPINGS,
)
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import PolicyLifecycleStatus, UserRole
from src.shared.scope import scope_matches_filter

logger = logging.getLogger(__name__)

_PRIVILEGED_LIFECYCLE_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)

UNACCENT_NEGATIONS_MAP: dict[str, str] = {
    "khong duoc": "không được",
    "khong ap dung": "không áp dụng",
    "ngoai tru": "ngoại trừ",
    "loai tru": "loại trừ",
    "vang mat": "vắng mặt",
    "tu choi": "từ chối",
    "khong": "không",
    "chua": "chưa",
    "chang": "chẳng",
    "mien": "miễn",
    "ngoai": "ngoài",
    "cam": "cấm",
    "thieu": "thiếu",
    "huy": "hủy",
}

# Pre-compiled high-performance Regex patterns sorted by length descending (VN 01, ANS 02)
_SORTED_UNACCENT = sorted(VIETNAMESE_UNACCENT_MAPPINGS.keys(), key=len, reverse=True)
_PATTERN_UNACCENT = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_UNACCENT)})(?!\w)",
    re.IGNORECASE,
)

_SORTED_NEG = sorted(UNACCENT_NEGATIONS_MAP.keys(), key=len, reverse=True)
_PATTERN_NEG = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_NEG)})(?!\w)",
    re.IGNORECASE,
)

_SORTED_PRESERVED_NEG = sorted(VIETNAMESE_NEGATIONS, key=len, reverse=True)
_PATTERN_PRESERVED_NEG = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_PRESERVED_NEG)})(?!\w)",
    re.IGNORECASE,
)


@lru_cache(maxsize=4)
def _get_tz(tz_name: str) -> ZoneInfo:
    return ZoneInfo(tz_name)


def _to_vn_date(dt: datetime | date, tz: ZoneInfo) -> date:
    """Convert datetime/date to VN calendar date, localizing naive datetimes to VN TZ."""
    if isinstance(dt, datetime):
        localized = dt.astimezone(tz) if dt.tzinfo is not None else dt.replace(tzinfo=tz)
        return localized.date()
    return dt


def _effective_lifecycle_status(
    passage_status: str, version_status: str
) -> PolicyLifecycleStatus:
    """Fail closed to the stricter/non-effective DocumentVersion lifecycle state."""
    p_status = PolicyLifecycleStatus(passage_status)
    v_status = PolicyLifecycleStatus(version_status)
    if PolicyLifecycleStatus.WITHDRAWN in (p_status, v_status):
        return PolicyLifecycleStatus.WITHDRAWN
    if PolicyLifecycleStatus.QUARANTINED in (p_status, v_status):
        return PolicyLifecycleStatus.QUARANTINED
    unpublished = {
        PolicyLifecycleStatus.DRAFT,
        PolicyLifecycleStatus.OWNER_REVIEWED,
        PolicyLifecycleStatus.APPROVED,
        PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
    }
    if v_status in unpublished:
        return v_status
    if p_status in unpublished:
        return p_status
    if p_status == PolicyLifecycleStatus.EFFECTIVE and v_status != PolicyLifecycleStatus.EFFECTIVE:
        return v_status
    return p_status


def _within_effective_window(passage: PassageSummary, target_date: date, tz: ZoneInfo) -> bool:
    """Return True when target_date falls inside [effective_from, effective_to] in VN TZ."""
    if target_date < _to_vn_date(passage.effective_from, tz):
        return False
    if passage.effective_to is not None and target_date > _to_vn_date(passage.effective_to, tz):
        return False
    return True


class RetrievalService:
    """Filters by permission/lifecycle before ranking and preserves Vietnamese negations."""

    def __init__(self, cache: PermissionScopedRetrievalCache | None = None) -> None:
        self._cache = cache

    def detect_preserved_negations(self, text: str) -> list[str]:
        """Detect and isolate all approved Vietnamese negation markers (ANS 02, ANS 07)."""
        lowered = unicodedata.normalize("NFC", text).lower()
        # Map unaccented negations first using compiled O(1) pattern
        lowered = _PATTERN_NEG.sub(
            lambda m: UNACCENT_NEGATIONS_MAP[m.group(0).lower()],
            lowered,
        )

        found = [m.group(0).lower() for m in _PATTERN_PRESERVED_NEG.finditer(lowered)]
        return list(dict.fromkeys(found))

    def normalize_query_vi(self, query: str) -> tuple[str, list[str]]:
        """Normalize whitespace, map unaccented phrases, expand CRM synonyms, preserve negations."""
        cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", query).strip())
        normalized = cleaned.lower()

        # Step 1: Map common unaccented CRM terms to standard Vietnamese accented terms (VN 01)
        normalized = _PATTERN_UNACCENT.sub(
            lambda m: VIETNAMESE_UNACCENT_MAPPINGS[m.group(0).lower()],
            normalized,
        )

        # Step 1b: Map unaccented negation variants to preserved accented negations
        normalized = _PATTERN_NEG.sub(
            lambda m: UNACCENT_NEGATIONS_MAP[m.group(0).lower()],
            normalized,
        )

        # Step 2: Tokenize and expand approved CRM abbreviations (42 entries in glossary)
        tokens = re.findall(r"[\w]+", normalized)
        expanded: list[str] = []
        for token in tokens:
            if token in VIETNAMESE_CRM_SYNONYMS:
                expanded.extend(VIETNAMESE_CRM_SYNONYMS[token])

        # Step 3: Explicit preservation guarantee - negations are preserved and never stripped
        return normalized, list(dict.fromkeys(expanded))

    def normalize_query_vi_full(self, query: str) -> dict[str, object]:
        """Full audit normalization payload including detected negations (ANS 02)."""
        normalized_query, expanded = self.normalize_query_vi(query)
        negations = self.detect_preserved_negations(query)
        return {
            "original_query": query,
            "normalized_query": normalized_query,
            "expanded_terms": expanded,
            "preserved_negations": negations,
        }

    @classmethod
    def _scope_matches(cls, passage_scope: str, scope_filter: str) -> bool:
        return scope_matches_filter(passage_scope, scope_filter)

    def prefilter_passages(
        self,
        user: AuthenticatedUser,
        candidates: list[PassageSummary],
        *,
        governing_date: date | None = None,
        scope_filter: str | None = None,
        allow_historical: bool = False,
        allow_future_preview: bool = False,
        top_k: int | None = None,
        enforce_limit: bool = True,
        status_filter: set[PolicyLifecycleStatus] | None = None,
    ) -> list[PassageSummary]:
        """Enforce RBAC (SEC 01) and strict 7 lifecycle states (KNW 03) BEFORE ranking.

        Zero percent leakage guarantee:
        - 4 RBAC Roles: reader, policy_owner, steward, administrator
        - 7 KNW 03 States:
            * Effective: Only active valid version allowed
            * Scheduled: Blocked unless explicit future preview requested
            * Superseded: Blocked unless explicit historical query within validity window
            * Draft, Owner reviewed, Approved: 100% blocked (unpublished)
            * Withdrawn: 100% strictly blocked (fail-closed, emergency withdrawal)
            * Quarantined, Feedback candidate: 100% blocked
        """
        limit = min(top_k or settings.ANSWER_MAX_PASSAGES, settings.ANSWER_MAX_PASSAGES)
        filtered: list[PassageSummary] = []
        is_privileged = bool(user.roles & _PRIVILEGED_LIFECYCLE_ROLES)
        privileged_status_mode = bool(status_filter) and is_privileged

        tz = _get_tz(settings.APP_TIMEZONE)
        target_date = governing_date
        if target_date is None:
            target_date = datetime.now(tz).date()

        for p in candidates:
            # 1. RBAC & Audience Isolation (SEC 01)
            if not check_policy_audience(user, p.audience):
                continue

            # 2. Complete attachments check (DAT 08)
            if not p.has_essential_attachments:
                continue

            # 3. Maximum character bounding (SRS limit <= 6000 chars)
            if len(p.content) > settings.PASSAGE_MAX_CHARS:
                logger.warning(
                    "passage_exceeds_max_chars_excluded",
                    extra={
                        "passage_id": p.passage_id,
                        "document_version_id": p.document_version_id,
                        "content_length": len(p.content),
                        "max_chars": settings.PASSAGE_MAX_CHARS,
                    },
                )
                continue

            # 4. Scope matching (dimension-aware with 'all' wildcard for 6-dim scopes)
            if scope_filter and not self._scope_matches(p.scope, scope_filter):
                continue

            # 5. Strict 7-State Policy Lifecycle Filtering (KNW 03)
            # 5a. Tombstoned records are ALWAYS excluded
            if p.is_tombstoned:
                continue

            if privileged_status_mode and status_filter is not None:
                if p.status not in status_filter:
                    continue
                if governing_date is not None and p.status in {
                    PolicyLifecycleStatus.EFFECTIVE,
                    PolicyLifecycleStatus.SUPERSEDED,
                }:
                    if not _within_effective_window(p, target_date, tz):
                        continue
            else:
                # Withdrawn is STRICT FAIL-CLOSED for non-privileged / default retrieval
                if p.status == PolicyLifecycleStatus.WITHDRAWN:
                    continue

                # 5b. Ingestion / Governance / Pre-publication states are 100% rejected
                if p.status in {
                    PolicyLifecycleStatus.DRAFT,
                    PolicyLifecycleStatus.OWNER_REVIEWED,
                    PolicyLifecycleStatus.APPROVED,
                    PolicyLifecycleStatus.QUARANTINED,
                    PolicyLifecycleStatus.FEEDBACK_CANDIDATE,
                }:
                    continue

                # 5c. Scheduled policies (future)
                if p.status == PolicyLifecycleStatus.SCHEDULED:
                    if not allow_future_preview:
                        continue
                    eff_start = _to_vn_date(p.effective_from, tz)
                    if target_date < eff_start and not allow_future_preview:
                        continue

                # 5d. Superseded policies (historical)
                elif p.status == PolicyLifecycleStatus.SUPERSEDED:
                    if not allow_historical:
                        continue
                    if not _within_effective_window(p, target_date, tz):
                        continue

                # 5e. Effective policies (current active)
                elif p.status == PolicyLifecycleStatus.EFFECTIVE:
                    if not _within_effective_window(p, target_date, tz):
                        continue

                if status_filter and p.status not in status_filter:
                    continue

            filtered.append(p)
            if enforce_limit and len(filtered) >= limit:
                break

        return filtered

    def compute_rrf_score(
        self,
        vector_rank: int | None,
        fts_rank: int | None,
        trgm_rank: int | None = None,
        *,
        k: int = 60,
    ) -> float:
        """Compute deterministic Reciprocal Rank Fusion score across retrieval signals."""
        if k <= 0:
            raise ValueError("RRF smoothing constant k must be positive.")

        score = 0.0
        for rank in (vector_rank, fts_rank, trgm_rank):
            if rank is None:
                continue
            if rank < 1:
                raise ValueError("RRF rank must be >= 1 when provided.")
            score += 1.0 / (k + rank)
        return score

    async def search_hybrid(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        *,
        db: object | None = None,
        query_embedding: Sequence[float] | None = None,
        status_filter: set[PolicyLifecycleStatus] | None = None,
    ) -> list[PassageSummary]:
        """Run pre-filtered Vietnamese hybrid retrieval (RBAC & lifecycle BEFORE ranking)."""
        normalized, expanded = self.normalize_query_vi(spec.query)
        if db is None:
            return self.prefilter_passages(
                user,
                [],
                governing_date=spec.governing_date,
                scope_filter=spec.scope_filter,
                allow_historical=spec.allow_historical,
                allow_future_preview=spec.allow_future_preview,
                top_k=spec.top_k,
                status_filter=status_filter,
            )

        cache: PermissionScopedRetrievalCache | None = (
            None
            if status_filter
            else (self._cache if self._cache is not None else get_shared_retrieval_cache())
        )
        if cache is not None:
            cached = await asyncio.to_thread(cache.get, user, spec)
            if cached is not None:
                return cached

        is_privileged = bool(user.roles & _PRIVILEGED_LIFECYCLE_ROLES)
        include_withdrawn = (
            is_privileged
            and bool(status_filter)
            and PolicyLifecycleStatus.WITHDRAWN in (status_filter or set())
        )
        stmt = (
            select(Passage, DocumentVersion)
            .join(DocumentVersion, Passage.document_version_id == DocumentVersion.id)
            .where(Passage.is_tombstoned.is_(False))
        )
        if not include_withdrawn:
            if is_privileged and status_filter:
                allowed_statuses = {s.value for s in status_filter}
            else:
                allowed_set = {PolicyLifecycleStatus.EFFECTIVE}
                if spec.allow_historical:
                    allowed_set.add(PolicyLifecycleStatus.SUPERSEDED)
                if spec.allow_future_preview:
                    allowed_set.add(PolicyLifecycleStatus.SCHEDULED)
                if status_filter:
                    allowed_set &= status_filter
                allowed_statuses = {s.value for s in allowed_set}
            if not allowed_statuses:
                return []
            stmt = stmt.where(
                Passage.status != PolicyLifecycleStatus.WITHDRAWN.value,
                DocumentVersion.status != PolicyLifecycleStatus.WITHDRAWN.value,
                Passage.status.in_(allowed_statuses),
                DocumentVersion.status.in_(allowed_statuses),
            )
        if spec.applicable_version_ids:
            stmt = stmt.where(Passage.document_version_id.in_(spec.applicable_version_ids))
        else:
            stmt = stmt.order_by(
                DocumentVersion.effective_from.desc(), Passage.id.asc()
            ).limit(settings.CORPUS_MAX_PASSAGES)

        rows = (await db.execute(stmt)).all()  # type: ignore[attr-defined]
        raw_candidates: list[PassageSummary] = [
            PassageSummary(
                passage_id=passage.id,
                document_id=passage.document_id,
                document_version_id=passage.document_version_id,
                title=passage.title,
                content=passage.content,
                source_ref=passage.source_ref,
                page_number=passage.page_number,
                clause_ref=passage.clause_ref,
                language=passage.language,
                scope=passage.scope,
                audience=[a.strip() for a in passage.audience.split(",") if a.strip()],
                status=_effective_lifecycle_status(passage.status, version.status),
                has_essential_attachments=passage.has_essential_attachments,
                effective_from=version.effective_from,
                effective_to=version.effective_to,
                supersedes=version.supersedes_version_id,
                is_tombstoned=passage.is_tombstoned,
            )
            for passage, version in rows
        ]

        # Pre-filter RBAC, lifecycle, attachments & governing_date BEFORE ranking (INV-01 / SEC 01)
        prefiltered = self.prefilter_passages(
            user,
            raw_candidates,
            governing_date=spec.governing_date,
            scope_filter=spec.scope_filter,
            allow_historical=spec.allow_historical,
            allow_future_preview=spec.allow_future_preview,
            enforce_limit=False,
            status_filter=status_filter,
        )
        if not prefiltered:
            return []

        query_terms = {
            tok for tok in re.findall(r"[\w]+", normalized) if len(tok) >= 2
        } | {
            tok
            for term in expanded
            for tok in re.findall(r"[\w]+", term.lower())
            if len(tok) >= 2
        }

        def _trigrams(text: str) -> set[str]:
            compact = re.sub(r"\s+", " ", text.strip())
            if len(compact) < 3:
                return {compact} if compact else set()
            return {compact[i : i + 3] for i in range(len(compact) - 2)}

        query_trigrams = _trigrams(normalized)

        lexical_scores: dict[str, int] = {}
        trgm_scores: dict[str, float] = {}
        for p in prefiltered:
            haystack = unicodedata.normalize(
                "NFC", f"{p.title} {p.content} {p.clause_ref}"
            ).lower()
            lexical_scores[p.passage_id] = sum(1 for t in query_terms if t in haystack)
            if query_trigrams:
                haystack_trigrams = _trigrams(haystack)
                union_len = len(query_trigrams | haystack_trigrams)
                trgm_scores[p.passage_id] = (
                    len(query_trigrams & haystack_trigrams) / union_len if union_len else 0.0
                )
            else:
                trgm_scores[p.passage_id] = 0.0

        fts_ordered = sorted(
            (p.passage_id for p in prefiltered if lexical_scores[p.passage_id] > 0),
            key=lambda pid: (-lexical_scores[pid], pid),
        )
        fts_ranks = {pid: rank for rank, pid in enumerate(fts_ordered, start=1)}

        trgm_ordered = sorted(
            (p.passage_id for p in prefiltered if trgm_scores[p.passage_id] > 0.0),
            key=lambda pid: (-trgm_scores[pid], pid),
        )
        trgm_ranks = {pid: rank for rank, pid in enumerate(trgm_ordered, start=1)}

        vector_ranks: dict[str, int] = {}
        if query_embedding is not None:
            q_vec = [float(x) for x in query_embedding]
            q_norm = math.sqrt(sum(v * v for v in q_vec))
            if q_vec and q_norm > 0.0:
                try:
                    emb_stmt = select(
                        PassageEmbedding.passage_id, PassageEmbedding.embedding
                    ).where(
                        PassageEmbedding.passage_id.in_([p.passage_id for p in prefiltered])
                    )
                    if hasattr(db, "begin_nested"):
                        async with db.begin_nested():  # type: ignore[attr-defined]
                            emb_rows = (await db.execute(emb_stmt)).all()  # type: ignore[attr-defined]
                    else:
                        emb_rows = (await db.execute(emb_stmt)).all()  # type: ignore[attr-defined]
                    vec_scores: list[tuple[float, str]] = []
                    q_dim = len(q_vec)
                    for pid, raw_vec in emb_rows:
                        if raw_vec is None:
                            continue
                        vec = [float(x) for x in raw_vec]
                        if len(vec) != q_dim:
                            continue
                        norm = math.sqrt(sum(v * v for v in vec))
                        if norm <= 0.0:
                            continue
                        sim = sum(a * b for a, b in zip(vec, q_vec, strict=True)) / (norm * q_norm)
                        if sim > 0.0:
                            vec_scores.append((sim, str(pid)))
                    vec_scores.sort(key=lambda item: (-item[0], item[1]))
                    vector_ranks = {
                        pid: rank for rank, (_, pid) in enumerate(vec_scores, start=1)
                    }
                except Exception:
                    vector_ranks = {}

        if (
            status_filter is None
            and query_terms
            and all(score == 0 for score in lexical_scores.values())
            and not vector_ranks
        ):
            return []

        rrf_scores = {
            p.passage_id: self.compute_rrf_score(
                vector_ranks.get(p.passage_id),
                fts_ranks.get(p.passage_id),
                trgm_ranks.get(p.passage_id),
                k=60,
            )
            for p in prefiltered
        }
        ranked = sorted(
            prefiltered,
            key=lambda p: (-rrf_scores[p.passage_id], -lexical_scores[p.passage_id], p.passage_id),
        )
        limit = min(spec.top_k or settings.ANSWER_MAX_PASSAGES, settings.ANSWER_MAX_PASSAGES)
        result = ranked[:limit]
        if cache is not None:
            await asyncio.to_thread(cache.put, user, spec, result)
        return result

    def search_prefiltered_candidates(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        candidates: list[PassageSummary],
    ) -> list[PassageSummary]:
        """Pre-filter, rank deterministically via RRF, and optionally cache per-user hits."""
        if self._cache is not None:
            cached = self._cache.get(user, spec)
            if cached is not None:
                return cached

        normalized, expanded = self.normalize_query_vi(spec.query)
        version_set = set(spec.applicable_version_ids)
        scoped_pool = [
            p
            for p in candidates
            if not version_set or p.document_version_id in version_set
        ]
        # Pre-filter RBAC + 7 lifecycle states BEFORE ranking (never rank unauthorized text)
        eligible = self.prefilter_passages(
            user,
            scoped_pool,
            governing_date=spec.governing_date,
            scope_filter=spec.scope_filter,
            allow_historical=spec.allow_historical,
            allow_future_preview=spec.allow_future_preview,
            enforce_limit=False,
        )
        if not eligible:
            return []

        query_terms = set(re.findall(r"[\w]+", normalized)) | {
            t for term in expanded for t in re.findall(r"[\w]+", term.lower())
        }
        scored: list[tuple[float, PassageSummary]] = []
        for idx, passage in enumerate(eligible, start=1):
            haystack = unicodedata.normalize("NFC", f"{passage.title} {passage.content}").lower()
            overlap = sum(1 for tok in query_terms if tok in haystack)
            fts_rank = 1 if overlap > 0 else len(eligible)
            # Combine lexical signal with stable order via deterministic RRF
            rrf = self.compute_rrf_score(idx, fts_rank, None, k=60) + (overlap * 0.001)
            scored.append((rrf, passage))

        scored.sort(key=lambda item: item[0], reverse=True)
        limit = min(spec.top_k or settings.ANSWER_MAX_PASSAGES, settings.ANSWER_MAX_PASSAGES)
        ranked = [p for _, p in scored[:limit]]

        if self._cache is not None:
            self._cache.put(user, spec, ranked)
        return ranked

    async def fetch_authoritative_passages(
        self,
        user: AuthenticatedUser,
        passage_ids: list[str],
        db: object | None = None,
    ) -> dict[str, PassageSummary]:
        """Re-fetch live authoritative passage state for Layer 5 post-generation verification."""
        if db is None:
            return {}
        stmt = (
            select(Passage, DocumentVersion)
            .join(DocumentVersion, Passage.document_version_id == DocumentVersion.id)
            .where(Passage.id.in_(passage_ids))
        )
        rows = (await db.execute(stmt)).all()  # type: ignore[attr-defined]
        authoritative: dict[str, PassageSummary] = {}
        for passage, version in rows:
            audiences = [item.strip() for item in passage.audience.split(",") if item.strip()]
            if not check_policy_audience(user, audiences):
                continue
            authoritative[passage.id] = PassageSummary(
                passage_id=passage.id,
                document_id=passage.document_id,
                document_version_id=passage.document_version_id,
                title=passage.title,
                content=passage.content,
                source_ref=passage.source_ref,
                page_number=passage.page_number,
                clause_ref=passage.clause_ref,
                language=passage.language,
                scope=passage.scope,
                audience=audiences,
                status=_effective_lifecycle_status(passage.status, version.status),
                has_essential_attachments=passage.has_essential_attachments,
                effective_from=version.effective_from,
                effective_to=version.effective_to,
                supersedes=version.supersedes_version_id,
                is_tombstoned=passage.is_tombstoned,
            )
        return authoritative
