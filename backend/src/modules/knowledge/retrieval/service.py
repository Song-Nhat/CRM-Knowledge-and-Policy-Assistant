"""Pre-filtered hybrid Vietnamese retrieval service (ANS 02, VN 01, SEC 01, KNW 03)."""

import asyncio
import logging
import math
import re
import statistics
import time
import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from src.ai_gateway.local_onnx import (
    effective_min_cosine,
    effective_min_logit,
    get_local_onnx_embedder,
    get_local_onnx_reranker,
    get_runtime_manifest_status,
)
from src.config import settings
from src.modules.knowledge.models import DocumentVersion, Passage, PassageEmbedding
from src.modules.knowledge.retrieval.cache import (
    PermissionScopedRetrievalCache,
    get_shared_retrieval_cache,
)
from src.modules.knowledge.schemas import PassageSummary
from src.shared.auth import AuthenticatedUser, check_policy_audience
from src.shared.contracts import HybridQuerySpec
from src.shared.enums import PolicyLifecycleStatus, UserRole
from src.shared.scope import (
    SCOPE_LABELS_VI,
    compute_soft_scope_overlap,
    parse_scope_6dim,
    scope_matches_filter,
)
from src.shared.vn_glossary import (
    VIETNAMESE_CRM_SYNONYMS,
    VIETNAMESE_DOMAIN_PARAPHRASES,
    VIETNAMESE_NEGATIONS,
    VIETNAMESE_TECHNICAL_TERMS,
    VIETNAMESE_UNACCENT_MAPPINGS,
)

logger = logging.getLogger(__name__)

_PRIVILEGED_LIFECYCLE_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)
_RETRIEVAL_SOFT_SCOPE_DIMS: frozenset[str] = frozenset(
    {"transaction_scope", "product", "customer_group", "role"}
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

_SORTED_TECH_TERMS = sorted(VIETNAMESE_TECHNICAL_TERMS.keys(), key=len, reverse=True)
_PATTERN_TECH_TERMS = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_TECH_TERMS)})(?!\w)",
    re.IGNORECASE,
)

_SORTED_PARAPHRASES = sorted(VIETNAMESE_DOMAIN_PARAPHRASES.keys(), key=len, reverse=True)
_PATTERN_PARAPHRASES = re.compile(
    rf"(?<!\w)({'|'.join(re.escape(k) for k in _SORTED_PARAPHRASES)})(?!\w)",
    re.IGNORECASE,
)

_SHORTHAND_TR_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*tr\b", re.IGNORECASE)
_SHORTHAND_KW_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*kw\b", re.IGNORECASE)
_SHORTHAND_HOUR_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*h\b", re.IGNORECASE)

_WORD_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STRUCTURED_CODE_RE = re.compile(
    r"\b(?:[a-z]{2,8}-\d{1,3}(?:-[a-z0-9]{1,6})?|ex-d)\b",
    re.IGNORECASE,
)
_EXACT_PAS_ID_RE = re.compile(r"\bpas-\d+\b", re.IGNORECASE)
_EXACT_CODE_TOKEN_RE = re.compile(
    r"\b(?:pas-\d+|cf-\d+|[a-z]{2,8}-\d{1,3}(?:-[a-z0-9]{1,6})?|ex-d)\b",
    re.IGNORECASE,
)
_SYNTHETIC_BOILERPLATE_RE = re.compile(
    r"\s*\[Dữ liệu giả lập phục vụ đồ án\]\s*",
    re.IGNORECASE,
)


def _strip_synthetic_boilerplate(text: str) -> str:
    """Strip corpus benchmark marker from indexed/neural text without mutating source objects."""
    return _SYNTHETIC_BOILERPLATE_RE.sub(" ", text).strip()


_VN_STOPWORDS: frozenset[str] = frozenset(
    {
        "là",
        "của",
        "và",
        "các",
        "những",
        "cho",
        "với",
        "trong",
        "khi",
        "thì",
        "có",
        "tại",
        "nào",
        "như",
        "thế",
        "sao",
        "về",
        "một",
        "này",
        "đó",
        "để",
        "hay",
        "hoặc",
        "bao",
        "nhiêu",
        "mấy",
        "cần",
        "phải",
        "theo",
        "gì",
        "ra",
        "la",
        "cua",
        "va",
        "cac",
        "nhung",
        "voi",
        "thi",
        "co",
        "tai",
        "nao",
        "nhu",
        "the",
        "ve",
        "mot",
        "nay",
        "do",
        "de",
        "hoac",
        "nhieu",
        "may",
        "can",
        "phai",
        "gi",
    }
)


def _strip_vietnamese_diacritics(text: str) -> str:
    """Fold Vietnamese text to ASCII-safe lowercase while mapping đ/Đ -> d."""
    if not text:
        return ""
    replaced = unicodedata.normalize("NFC", text).replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).lower()


def _tokenize_words(text: str, *, drop_stopwords: bool = False) -> list[str]:
    """Extract Unicode word-boundary tokens plus intact structured policy/clause codes."""
    lowered = unicodedata.normalize("NFC", text).lower()
    tokens = [
        tok
        for tok in _WORD_TOKEN_RE.findall(lowered)
        if len(tok) >= 2 or tok.isdigit()
    ]
    codes = [m.group(0).lower() for m in _STRUCTURED_CODE_RE.finditer(lowered)]
    if codes:
        tokens.extend(codes)
    if not drop_stopwords:
        return tokens
    filtered = [tok for tok in tokens if tok not in _VN_STOPWORDS]
    return filtered or tokens


def _is_predominantly_unaccented_query(text: str) -> bool:
    """Return True when <20% of alphabetic query tokens carry Vietnamese diacritics."""
    alpha_tokens = [
        tok
        for tok in _WORD_TOKEN_RE.findall(unicodedata.normalize("NFC", text).lower())
        if len(tok) >= 2 and any(ch.isalpha() for ch in tok)
    ]
    if not alpha_tokens:
        return False
    accented = sum(1 for tok in alpha_tokens if not tok.isascii())
    return (accented / len(alpha_tokens)) < 0.20


def _tfidf_features(tokens: Sequence[str]) -> Counter[str]:
    """Build word + boundary-padded char-4gram term frequency vector for sublinear TF-IDF."""
    counts: Counter[str] = Counter()
    for tok in tokens:
        counts[f"w:{tok}"] += 1
        if len(tok) >= 4 and not tok.isdigit():
            padded = f"^{tok}$"
            for idx in range(len(padded) - 3):
                counts[f"c:{padded[idx : idx + 4]}"] += 1
    return counts


def _normalize_numeric_shorthand(text: str) -> str:
    """Expand Vietnamese numeric/unit shorthand (500tr, 20kW, 8h) without losing tokens."""
    out = _SHORTHAND_TR_RE.sub(r"\1 triệu", text)
    out = _SHORTHAND_KW_RE.sub(r"\1 kw", out)
    out = _SHORTHAND_HOUR_RE.sub(r"\1 giờ", out)
    return out


@lru_cache(maxsize=512)
def _index_passage_lexical(
    clause_ref: str,
    source_ref: str,
    title: str,
    content: str,
) -> tuple[dict[str, float], dict[str, float], float, str, str]:
    """Cache pure text-derived lexical structures per immutable passage text."""
    clean_content = _strip_synthetic_boilerplate(content)
    clause_toks = _tokenize_words(clause_ref)
    source_codes = [
        m.group(0).lower()
        for m in _STRUCTURED_CODE_RE.finditer(unicodedata.normalize("NFC", source_ref).lower())
    ]
    title_parts = title.rsplit(" - ", maxsplit=1)
    if len(title_parts) == 2:
        prefix_toks = _tokenize_words(title_parts[0])
        subtitle_toks = _tokenize_words(title_parts[1])
    else:
        prefix_toks = []
        subtitle_toks = _tokenize_words(title)
    body_toks = _tokenize_words(clean_content)

    exact_tf: dict[str, float] = {}
    for field_toks, field_w in (
        (clause_toks, 3.0),
        (source_codes, 2.5),
        (prefix_toks, 1.0),
        (subtitle_toks, 3.0),
        (body_toks, 1.0),
    ):
        for tok in field_toks:
            exact_tf[tok] = exact_tf.get(tok, 0.0) + field_w

    unaccent_tf: dict[str, float] = {}
    for tok, weight in exact_tf.items():
        folded = _strip_vietnamese_diacritics(tok)
        if folded:
            unaccent_tf[folded] = unaccent_tf.get(folded, 0.0) + weight

    doc_length = max(
        1.0, float(len(clause_toks) + len(prefix_toks) + len(subtitle_toks) + len(body_toks))
    )
    combined_exact = unicodedata.normalize("NFC", f"{clause_ref} {title} {clean_content}").lower()
    combined_folded = _strip_vietnamese_diacritics(combined_exact)
    return exact_tf, unaccent_tf, doc_length, combined_exact, combined_folded


@lru_cache(maxsize=1024)
def _index_passage_tfidf(combined_text: str) -> dict[str, float]:
    """Lazily cache sublinear word + boundary-padded char-4gram term frequencies."""
    counts = _tfidf_features(_tokenize_words(combined_text, drop_stopwords=True))
    return {feat: 1.0 + math.log(cnt) for feat, cnt in counts.items()}


@lru_cache(maxsize=128)
def _build_pool_index(
    pool_keys: tuple[tuple[str, str, str, str], ...],
    use_unaccent: bool,
) -> tuple[
    dict[str, int],
    dict[str, int],
    float,
    dict[str, float],
    tuple[float, ...],
    tuple[dict[str, float], ...],
    tuple[tuple[dict[str, float], dict[str, float], float, str, str], ...],
]:
    """Cache pool-level DF, IDF, and L2 TF-IDF norms over immutable text tuples only."""
    doc_lex = tuple(_index_passage_lexical(*key) for key in pool_keys)
    df_exact: Counter[str] = Counter()
    df_unaccent: Counter[str] = Counter()
    df_tfidf: Counter[str] = Counter()
    total_dl = 0.0
    doc_tfidf_list: list[dict[str, float]] = []

    for exact_tf, unaccent_tf, doc_len, combined_exact, combined_folded in doc_lex:
        total_dl += doc_len
        for tok in exact_tf:
            df_exact[tok] += 1
        for tok in unaccent_tf:
            df_unaccent[tok] += 1
        tfidf_src = combined_folded if use_unaccent else combined_exact
        doc_feat = _index_passage_tfidf(tfidf_src)
        doc_tfidf_list.append(doc_feat)
        for feat in doc_feat:
            df_tfidf[feat] += 1

    n_docs = max(1, len(pool_keys))
    avg_dl = total_dl / n_docs
    idf_map = {feat: math.log(1.0 + (n_docs / (df_f + 1.0))) for feat, df_f in df_tfidf.items()}
    doc_norms = tuple(
        math.sqrt(sum((sub_tf * idf_map[feat]) ** 2 for feat, sub_tf in doc_feat.items()))
        for doc_feat in doc_tfidf_list
    )
    return (
        dict(df_exact),
        dict(df_unaccent),
        avg_dl,
        idf_map,
        doc_norms,
        tuple(doc_tfidf_list),
        doc_lex,
    )


def _is_postgresql_session(db: object | None) -> bool:
    if db is None:
        return False
    bind = getattr(db, "bind", None)
    if bind is None:
        get_bind = getattr(db, "get_bind", None)
        if callable(get_bind):
            try:
                bind = get_bind()
            except Exception:
                bind = None
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", None) == "postgresql"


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


@lru_cache(maxsize=512)
def _normalize_query_vi_cached(query: str) -> tuple[str, tuple[str, ...]]:
    """Normalize whitespace, shorthand, unaccented phrases, synonyms & preserve negations."""
    cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", query).strip())
    normalized = _normalize_numeric_shorthand(cleaned.lower())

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

    # Step 2: Tokenize and expand approved CRM abbreviations, technical terms & paraphrases
    tokens = _tokenize_words(normalized)
    expanded: list[str] = []
    for token in tokens:
        if token in VIETNAMESE_CRM_SYNONYMS:
            expanded.extend(VIETNAMESE_CRM_SYNONYMS[token])
    for match in _PATTERN_TECH_TERMS.finditer(normalized):
        mapped = VIETNAMESE_TECHNICAL_TERMS.get(match.group(0).lower())
        if mapped:
            expanded.append(mapped)
    for match in _PATTERN_PARAPHRASES.finditer(normalized):
        paraphrases = VIETNAMESE_DOMAIN_PARAPHRASES.get(match.group(0).lower())
        if paraphrases:
            expanded.extend(paraphrases)

    # Step 3: Explicit preservation guarantee - negations are preserved and never stripped
    return normalized, tuple(dict.fromkeys(expanded))


_STAGE1_DENSE_RANK_WEIGHT = 1.45
_STAGE1_DENSE_RANK_K = 16
_STAGE1_DENSE_REL_SIM_WEIGHT = 0.035
_STAGE1_BM25_RANK_WEIGHT = 1.15
_STAGE1_BM25_RANK_K = 18
_STAGE1_BM25_NORM_WEIGHT = 0.035
_STAGE1_TRGM_RANK_WEIGHT = 0.30
_STAGE1_TRGM_RANK_K = 20
_STAGE1_SCOPE_WEIGHT = 0.025
_STAGE1_EXACT_PID_BOOST = 0.35
_STAGE1_EXACT_CODE_BOOST = 0.18


def _find_exact_code_hits(
    raw_query: str,
    neural_query: str,
    candidates: Sequence[PassageSummary],
) -> tuple[set[str], set[str]]:
    """Locate explicit PAS-NNN IDs and clause/CF/Ex-d structured codes in candidates."""
    code_tokens = {
        m.group(0).lower()
        for m in _EXACT_CODE_TOKEN_RE.finditer(f"{raw_query} {neural_query}")
    }
    if not code_tokens:
        return set(), set()
    exact_pid_hits = {p.passage_id for p in candidates if p.passage_id.lower() in code_tokens}
    exact_code_hits = set(exact_pid_hits)
    code_patterns = [
        re.compile(rf"(?<!\w){re.escape(tok)}(?!\w)", re.IGNORECASE) for tok in code_tokens
    ]
    for p in candidates:
        if p.passage_id in exact_code_hits:
            continue
        haystack = f"{p.clause_ref} {p.source_ref} {p.title} {p.content}"
        if any(pat.search(haystack) for pat in code_patterns):
            exact_code_hits.add(p.passage_id)
    return exact_pid_hits, exact_code_hits


def _populate_empty_trace(
    trace_sink: dict[str, Any] | None,
    *,
    eligible_pool_size: int = 0,
) -> None:
    """Populate default numeric/boolean trace keys for early-return retrieval paths."""
    if trace_sink is None:
        return
    trace_sink.setdefault("stage1_lexical_ms", 0.0)
    trace_sink.setdefault("stage1_dense_ms", 0.0)
    trace_sink.update(
        {
            "eligible_pool_size": eligible_pool_size,
            "rerank_n": 0,
            "reranker_active": False,
            "reranker_fallback": False,
            "stage2_cross_encoder_ms": 0.0,
            "bm25_ranks": {},
            "trgm_ranks": {},
            "dense_ranks": {},
            "stage1_ranks": {},
            "rerank_ranks": {},
            "final_ranks": {},
            "dense_sims": {},
            "rerank_logits": {},
            "exact_id_bonus_triggered": False,
            "stage1_consensus_bonus_triggered": False,
        }
    )


class RetrievalService:
    """Filters by permission/lifecycle before ranking and preserves Vietnamese negations."""

    def __init__(self, cache: PermissionScopedRetrievalCache | None = None) -> None:
        self._cache = cache

    @staticmethod
    def get_runtime_attestation() -> dict[str, Any]:
        """Return sanitized RetrievalRuntimeAttestation telemetry (Spec 021)."""
        return get_runtime_manifest_status()

    @staticmethod
    def prewarm_passages(passages: Sequence[PassageSummary]) -> int:
        """Pre-encode contextual passages into bi-encoder RAM cache prior to queries."""
        if (
            not settings.LOCAL_ONNX_RETRIEVAL_ENABLED
            or not settings.LOCAL_EMBEDDING_PREWARM_ENABLED
        ):
            return 0
        embedder = get_local_onnx_embedder()
        if embedder is None or not passages:
            return 0
        items = [
            (p.passage_id, RetrievalService._contextual_passage_text(p)) for p in passages
        ]
        embedder.encode_passages(items)
        return len(items)

    async def prewarm_corpus_embeddings(self, db: object | None = None) -> dict[str, object]:
        """Load active DB passages during startup lifespan and pre-warm ONNX caches."""
        if not settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
            return {"status": "disabled", "prewarmed": 0}
        embedder = await asyncio.to_thread(get_local_onnx_embedder)
        if settings.LOCAL_RERANKER_ENABLED:
            await asyncio.to_thread(get_local_onnx_reranker)
        if embedder is None:
            return {"status": "skipped_no_weights", "prewarmed": 0}
        if not settings.LOCAL_EMBEDDING_PREWARM_ENABLED or db is None:
            return {"status": "ok", "prewarmed": 0}

        stmt = (
            select(Passage, DocumentVersion)
            .join(DocumentVersion, Passage.document_version_id == DocumentVersion.id)
            .where(Passage.is_tombstoned.is_(False))
            .order_by(DocumentVersion.effective_from.desc(), Passage.id.asc())
            .limit(settings.CORPUS_MAX_PASSAGES)
        )
        rows = (await db.execute(stmt)).all()  # type: ignore[attr-defined]
        summaries = [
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
        count = await asyncio.to_thread(self.prewarm_passages, summaries)
        return {"status": "ok", "prewarmed": count}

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
        """Normalize whitespace, shorthand, unaccented phrases, synonyms & preserve negations."""
        normalized, expanded = _normalize_query_vi_cached(query)
        return normalized, list(expanded)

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
        return scope_matches_filter(
            passage_scope,
            scope_filter,
            soft_dimensions=_RETRIEVAL_SOFT_SCOPE_DIMS,
        )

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
        trace_sink: dict[str, Any] | None = None,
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
        if cache is not None and trace_sink is None:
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
            _populate_empty_trace(trace_sink, eligible_pool_size=0)
            return []

        t_lex0 = time.perf_counter()
        bm25_scores, trgm_scores, soft_scope_scores, query_terms = (
            self._compute_bm25_and_header_trgm(
                normalized_query=normalized,
                expanded_terms=expanded,
                prefiltered=prefiltered,
                scope_filter=spec.scope_filter,
                allow_unaccent_folding=_is_predominantly_unaccented_query(spec.query),
            )
        )
        lex_ms = (time.perf_counter() - t_lex0) * 1000.0
        neural_query = self._neural_query_text(spec.query, normalized, expanded)
        dense_sims: dict[str, float] = {}
        t_dense0 = time.perf_counter()
        if query_embedding is not None:
            vector_ranks = await self._compute_vector_ranks(db, prefiltered, query_embedding)
        else:
            vector_ranks, dense_sims = await asyncio.to_thread(
                self._compute_local_dense_scores, neural_query, prefiltered
            )
        dense_ms = (time.perf_counter() - t_dense0) * 1000.0
        pg_trgm_ranks = await self._compute_pg_trgm_ranks(db, prefiltered, normalized)

        if trace_sink is not None:
            trace_sink["stage1_lexical_ms"] = lex_ms
            trace_sink["stage1_dense_ms"] = dense_ms

        result = await asyncio.to_thread(
            self._fuse_and_sort_ranked,
            prefiltered=prefiltered,
            bm25_scores=bm25_scores,
            trgm_scores=trgm_scores,
            vector_ranks=vector_ranks,
            dense_sims=dense_sims,
            soft_scope_scores=soft_scope_scores,
            trgm_ranks_override=pg_trgm_ranks or None,
            neural_query=neural_query,
            raw_query=spec.query,
            query_terms=query_terms,
            has_status_filter=status_filter is not None,
            top_k=spec.top_k,
            trace_sink=trace_sink,
        )
        if cache is not None:
            await asyncio.to_thread(cache.put, user, spec, result)
        return result

    @staticmethod
    def _contextual_passage_text(passage: PassageSummary) -> str:
        clean_content = _strip_synthetic_boilerplate(passage.content)
        scope_dims = parse_scope_6dim(passage.scope)
        scope_tags: list[str] = []
        for dim in ("role", "customer_group", "product", "transaction_scope"):
            for val in sorted(scope_dims.get(dim, ())):
                label = SCOPE_LABELS_VI.get(val)
                if label and label not in scope_tags:
                    scope_tags.append(label)
        header = f"{passage.title} | {passage.clause_ref}"
        if scope_tags:
            header = f"{header} | {', '.join(scope_tags[:4])}"
        return f"{header}\n{clean_content}"

    @staticmethod
    def _neural_query_text(
        raw_query: str,
        normalized_query: str,
        expanded_terms: Sequence[str] = (),
    ) -> str:
        base = (
            normalized_query
            if _is_predominantly_unaccented_query(raw_query)
            else re.sub(r"\s+", " ", unicodedata.normalize("NFC", raw_query).strip())
        )
        alpha_toks = [
            tok
            for tok in _WORD_TOKEN_RE.findall(raw_query)
            if any(ch.isalpha() for ch in tok)
        ]
        if (
            len(alpha_toks) == 1
            and alpha_toks[0].lower() in VIETNAMESE_CRM_SYNONYMS
            and expanded_terms
        ):
            return expanded_terms[0].strip()
        if len(alpha_toks) <= 2 and expanded_terms:
            primary_exp = expanded_terms[0].strip()
            if primary_exp and primary_exp.lower() not in base.lower():
                return f"{base} {primary_exp}"
        return base

    @staticmethod
    def _compute_local_dense_scores(
        neural_query: str,
        eligible: Sequence[PassageSummary],
    ) -> tuple[dict[str, int], dict[str, float]]:
        embedder = get_local_onnx_embedder()
        if embedder is None or not eligible or not neural_query.strip():
            return {}, {}
        items = [
            (p.passage_id, RetrievalService._contextual_passage_text(p)) for p in eligible
        ]
        sims = embedder.score_passages(neural_query, items)
        ordered = sorted(
            (pid for pid, sim in sims.items() if sim > 0.0),
            key=lambda pid: (-sims[pid], pid),
        )
        ranks = {pid: rank for rank, pid in enumerate(ordered, start=1)}
        return ranks, sims

    @staticmethod
    def _rerank_with_cross_encoder(
        neural_query: str,
        candidates: Sequence[PassageSummary],
    ) -> tuple[dict[str, int], dict[str, float]]:
        reranker = get_local_onnx_reranker()
        if reranker is None or not candidates or not neural_query.strip():
            return {}, {}
        texts = [RetrievalService._contextual_passage_text(p) for p in candidates]
        raw_logits = reranker.score_pairs(neural_query, texts)
        if raw_logits is None or len(raw_logits) != len(candidates):
            return {}, {}
        logits = {
            p.passage_id: float(score) for p, score in zip(candidates, raw_logits, strict=True)
        }
        ordered = sorted(logits.keys(), key=lambda pid: (-logits[pid], pid))
        ranks = {pid: rank for rank, pid in enumerate(ordered, start=1)}
        return ranks, logits

    def _compute_bm25_and_header_trgm(
        self,
        *,
        normalized_query: str,
        expanded_terms: Sequence[str],
        prefiltered: Sequence[PassageSummary],
        scope_filter: str | None = None,
        allow_unaccent_folding: bool | None = None,
    ) -> tuple[dict[str, float], dict[str, float], dict[str, float], set[str]]:
        """Score prefiltered passages with field-weighted BM25+ (IDF phrases) & TF-IDF cosine."""
        use_unaccent = (
            _is_predominantly_unaccented_query(normalized_query)
            if allow_unaccent_folding is None
            else allow_unaccent_folding
        )
        base_tokens = _tokenize_words(normalized_query, drop_stopwords=True)
        expanded_tokens = [
            tok
            for phrase in expanded_terms
            for tok in _tokenize_words(phrase, drop_stopwords=True)
        ]
        query_term_weights: dict[str, float] = {}
        for tok in base_tokens:
            query_term_weights[tok] = max(query_term_weights.get(tok, 0.0), 1.0)
        for tok in expanded_tokens:
            query_term_weights[tok] = max(query_term_weights.get(tok, 0.0), 0.55)

        unaccent_query_weights: dict[str, float] = {}
        if use_unaccent:
            # Apply accent-folded matching ONLY for predominantly unaccented queries so accented
            # Vietnamese queries never suffer cross-diacritic collisions (e.g. "chung" vs "chứng").
            for tok, weight in query_term_weights.items():
                folded = _strip_vietnamese_diacritics(tok)
                if folded:
                    unaccent_query_weights[folded] = max(
                        unaccent_query_weights.get(folded, 0.0), weight
                    )

        # Build deduplicated 2-word and 3-word compound phrases with base vs expanded weights
        bigram_weights: dict[str, float] = {}
        if len(base_tokens) >= 2:
            for i in range(len(base_tokens) - 1):
                ph = f"{base_tokens[i]} {base_tokens[i + 1]}"
                bigram_weights[ph] = max(bigram_weights.get(ph, 0.0), 1.0)
        for phrase in expanded_terms:
            clean_p = unicodedata.normalize("NFC", phrase).strip().lower()
            p_toks = _tokenize_words(clean_p, drop_stopwords=True)
            if len(p_toks) >= 2:
                for i in range(len(p_toks) - 1):
                    ph = f"{p_toks[i]} {p_toks[i + 1]}"
                    bigram_weights[ph] = max(bigram_weights.get(ph, 0.0), 0.65)

        trigram_phrases: list[str] = []
        if len(base_tokens) >= 3:
            for i in range(len(base_tokens) - 2):
                trigram_phrases.append(
                    f"{base_tokens[i]} {base_tokens[i + 1]} {base_tokens[i + 2]}"
                )
        unique_trigram_phrases = list(dict.fromkeys(trigram_phrases))

        unaccent_bigrams: dict[str, float] = {}
        if use_unaccent:
            for ph, ph_w in bigram_weights.items():
                folded_ph = _strip_vietnamese_diacritics(ph)
                if folded_ph:
                    unaccent_bigrams[folded_ph] = max(unaccent_bigrams.get(folded_ph, 0.0), ph_w)

        pool_keys = tuple((p.clause_ref, p.source_ref, p.title, p.content) for p in prefiltered)
        (
            df_exact,
            df_unaccent,
            avg_dl,
            idf_map,
            doc_norms,
            doc_tfidf_dicts,
            doc_lex,
        ) = _build_pool_index(pool_keys, use_unaccent)

        n_docs = max(1, len(prefiltered))
        k1 = 1.5
        b = 0.75

        # Document frequencies for compound phrases so rare domain phrases outweigh boilerplate
        df_bigram: Counter[str] = Counter()
        df_trigram: Counter[str] = Counter()
        df_unaccent_bigram: Counter[str] = Counter()
        for _, _, _, hay_exact, hay_folded in doc_lex:
            for ph in bigram_weights:
                if ph in hay_exact:
                    df_bigram[ph] += 1
            for ph in unique_trigram_phrases:
                if ph in hay_exact:
                    df_trigram[ph] += 1
            for ph in unaccent_bigrams:
                if ph in hay_folded:
                    df_unaccent_bigram[ph] += 1

        # Build query TF-IDF vector
        query_tfidf_tokens = list(base_tokens) + expanded_tokens
        if use_unaccent:
            query_tfidf_tokens = [
                f for tok in query_tfidf_tokens if (f := _strip_vietnamese_diacritics(tok))
            ]
        query_feat_counts = _tfidf_features(query_tfidf_tokens)
        query_tfidf_vec: dict[str, float] = {}
        for feat, cnt in query_feat_counts.items():
            idf_f = idf_map.get(feat)
            if idf_f is None:
                continue
            query_tfidf_vec[feat] = (1.0 + math.log(cnt)) * idf_f
        query_tfidf_norm = math.sqrt(sum(v * v for v in query_tfidf_vec.values()))

        bm25_scores: dict[str, float] = {}
        trgm_scores: dict[str, float] = {}
        soft_scope_scores: dict[str, float] = {}

        # For mixed accented+unaccented Vietnamese queries, fold only ASCII tokens that
        # have zero exact DF in the pool so accented words never suffer diacritic collisions.
        mixed_ascii_weights: dict[str, float] = {}
        if not use_unaccent:
            mixed_ascii_weights = {
                tok: q_w * 0.45
                for tok, q_w in query_term_weights.items()
                if tok.isascii() and tok.isalpha() and len(tok) >= 3 and df_exact.get(tok, 0) == 0
            }

        pas_query_ids = {
            m.group(0).lower() for m in _EXACT_PAS_ID_RE.finditer(normalized_query)
        }

        for idx, p in enumerate(prefiltered):
            pid = p.passage_id
            exact_tf, unaccent_tf, dl, hay_exact, hay_folded = doc_lex[idx]
            norm_denom = k1 * (1.0 - b + b * (dl / avg_dl))

            exact_score = 0.0
            for term, q_w in query_term_weights.items():
                tf = exact_tf.get(term, 0.0)
                if tf <= 0.0:
                    continue
                df = df_exact.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                exact_score += q_w * idf * ((tf * (k1 + 1.0)) / (tf + norm_denom))

            unaccent_score = 0.0
            active_unaccent_weights = (
                unaccent_query_weights if use_unaccent else mixed_ascii_weights
            )
            for term, q_w in active_unaccent_weights.items():
                tf = unaccent_tf.get(term, 0.0)
                if tf <= 0.0:
                    continue
                df = df_unaccent.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                unaccent_score += q_w * idf * ((tf * (k1 + 1.0)) / (tf + norm_denom))

            phrase_boost = 0.0
            for ph, ph_w in bigram_weights.items():
                if ph in hay_exact:
                    df_p = df_bigram[ph]
                    idf_p = math.log(1.0 + (n_docs - df_p + 0.5) / (df_p + 0.5))
                    phrase_boost += ph_w * idf_p * 0.55
            for ph in unique_trigram_phrases:
                if ph in hay_exact:
                    df_p = df_trigram[ph]
                    idf_p = math.log(1.0 + (n_docs - df_p + 0.5) / (df_p + 0.5))
                    phrase_boost += idf_p * 0.45
            for ph, ph_w in unaccent_bigrams.items():
                if ph in hay_folded:
                    df_p = df_unaccent_bigram[ph]
                    idf_p = math.log(1.0 + (n_docs - df_p + 0.5) / (df_p + 0.5))
                    phrase_boost += ph_w * idf_p * 0.35

            unaccent_weight = 0.70 if use_unaccent else 1.0
            exact_pid_boost = 25.0 if pid.lower() in pas_query_ids else 0.0
            raw_bm25 = (
                exact_score
                + (unaccent_weight * unaccent_score)
                + phrase_boost
                + exact_pid_boost
            )
            bm25_scores[pid] = raw_bm25
            soft_scope_scores[pid] = (
                compute_soft_scope_overlap(
                    p.scope,
                    scope_filter,
                    dimensions=_RETRIEVAL_SOFT_SCOPE_DIMS,
                )
                if scope_filter
                else 0.0
            )

            doc_norm = doc_norms[idx]
            if query_tfidf_norm > 0.0 and doc_norm > 0.0:
                doc_feat = doc_tfidf_dicts[idx]
                dot = 0.0
                for feat, w_q in query_tfidf_vec.items():
                    sub_tf = doc_feat.get(feat)
                    if sub_tf is not None:
                        dot += w_q * sub_tf * idf_map[feat]
                trgm_scores[pid] = dot / (query_tfidf_norm * doc_norm)
            else:
                trgm_scores[pid] = 0.0

        return bm25_scores, trgm_scores, soft_scope_scores, set(query_term_weights.keys())

    async def _compute_vector_ranks(
        self,
        db: object,
        prefiltered: Sequence[PassageSummary],
        query_embedding: Sequence[float],
    ) -> dict[str, int]:
        """Compute semantic vector ranks via pgvector cosine distance (PG) or Python fallback."""
        q_vec = [float(x) for x in query_embedding]
        q_norm = math.sqrt(sum(v * v for v in q_vec))
        if not q_vec or q_norm <= 0.0:
            return {}

        prefiltered_ids = [p.passage_id for p in prefiltered]

        if _is_postgresql_session(db):
            try:
                dist_expr = PassageEmbedding.embedding.cosine_distance(q_vec)
                pg_stmt = (
                    select(PassageEmbedding.passage_id, dist_expr.label("dist"))
                    .where(PassageEmbedding.passage_id.in_(prefiltered_ids))
                    .order_by(dist_expr.asc(), PassageEmbedding.passage_id.asc())
                )
                if hasattr(db, "begin_nested"):
                    async with db.begin_nested():  # type: ignore[attr-defined]
                        pg_rows = (await db.execute(pg_stmt)).all()  # type: ignore[attr-defined]
                else:
                    pg_rows = (await db.execute(pg_stmt)).all()  # type: ignore[attr-defined]
                return {
                    str(pid): rank
                    for rank, (pid, dist) in enumerate(pg_rows, start=1)
                    if dist is not None and (1.0 - float(dist)) > 0.0
                }
            except Exception as exc:
                logger.warning(
                    "retrieval_auxiliary_rank_fallback mode=pgvector error_type=%s",
                    type(exc).__name__,
                )

        try:
            emb_stmt = select(
                PassageEmbedding.passage_id, PassageEmbedding.embedding
            ).where(PassageEmbedding.passage_id.in_(prefiltered_ids))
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
            return {pid: rank for rank, (_, pid) in enumerate(vec_scores, start=1)}
        except Exception as exc:
            logger.warning(
                "retrieval_auxiliary_rank_fallback mode=cosine_fallback error_type=%s",
                type(exc).__name__,
            )
            return {}

    async def _compute_pg_trgm_ranks(
        self,
        db: object,
        prefiltered: Sequence[PassageSummary],
        normalized_query: str,
    ) -> dict[str, int]:
        """Use PostgreSQL pg_trgm word_similarity on title/clause_ref when running on PG."""
        if not _is_postgresql_session(db) or not normalized_query.strip():
            return {}
        try:
            prefiltered_ids = [p.passage_id for p in prefiltered]
            sim_expr = func.greatest(
                func.word_similarity(normalized_query, Passage.title),
                func.word_similarity(normalized_query, Passage.clause_ref),
            )
            stmt = (
                select(Passage.id, sim_expr.label("sim"))
                .where(Passage.id.in_(prefiltered_ids))
                .order_by(sim_expr.desc(), Passage.id.asc())
            )
            if hasattr(db, "begin_nested"):
                async with db.begin_nested():  # type: ignore[attr-defined]
                    rows = (await db.execute(stmt)).all()  # type: ignore[attr-defined]
            else:
                rows = (await db.execute(stmt)).all()  # type: ignore[attr-defined]
            return {
                str(pid): rank
                for rank, (pid, sim) in enumerate(rows, start=1)
                if sim is not None and float(sim) > 0.0
            }
        except Exception as exc:
            logger.warning(
                "retrieval_auxiliary_rank_fallback mode=pg_trgm error_type=%s",
                type(exc).__name__,
            )
            return {}

    def _fuse_and_sort_ranked(
        self,
        *,
        prefiltered: Sequence[PassageSummary],
        bm25_scores: dict[str, float],
        trgm_scores: dict[str, float],
        vector_ranks: dict[str, int],
        dense_sims: dict[str, float] | None = None,
        soft_scope_scores: dict[str, float] | None = None,
        trgm_ranks_override: dict[str, int] | None = None,
        neural_query: str = "",
        raw_query: str = "",
        query_terms: set[str] | None = None,
        allow_rerank: bool = True,
        has_status_filter: bool = False,
        top_k: int | None = None,
        trace_sink: dict[str, Any] | None = None,
    ) -> list[PassageSummary]:
        pool = list(prefiltered)
        if not pool:
            _populate_empty_trace(trace_sink, eligible_pool_size=0)
            return []
        if not has_status_filter and not query_terms:
            _populate_empty_trace(trace_sink, eligible_pool_size=len(pool))
            return []

        min_cosine_floor = effective_min_cosine()
        min_logit_floor = effective_min_logit()
        all_bm25_zero = (
            not has_status_filter
            and bool(query_terms)
            and all(score <= 0.0 for score in bm25_scores.values())
        )
        reranker_active = bool(settings.LOCAL_RERANKER_ENABLED and allow_rerank and neural_query)
        if all_bm25_zero:
            if not vector_ranks and not reranker_active:
                _populate_empty_trace(trace_sink, eligible_pool_size=len(pool))
                return []
            raw_toks = _tokenize_words(raw_query or neural_query, drop_stopwords=True)
            if len(raw_toks) <= 1 and (not raw_toks or len(raw_toks[0]) <= 3):
                _populate_empty_trace(trace_sink, eligible_pool_size=len(pool))
                return []
            if (
                not reranker_active
                and dense_sims
                and max(dense_sims.values(), default=0.0) < min_cosine_floor
            ):
                _populate_empty_trace(trace_sink, eligible_pool_size=len(pool))
                return []

        scope_map = soft_scope_scores or {}
        sim_map = dense_sims or {}
        if sim_map:
            vec_ordered = sorted(
                (p.passage_id for p in pool if sim_map.get(p.passage_id, 0.0) > 0.0),
                key=lambda pid: (-round(sim_map[pid], 6), -scope_map.get(pid, 0.0), pid),
            )
            eff_vector_ranks = {pid: rank for rank, pid in enumerate(vec_ordered, start=1)}
        else:
            eff_vector_ranks = vector_ranks

        fts_ordered = sorted(
            (p.passage_id for p in pool if bm25_scores.get(p.passage_id, 0.0) > 0.0),
            key=lambda pid: (-round(bm25_scores[pid], 9), -scope_map.get(pid, 0.0), pid),
        )
        fts_ranks = {pid: rank for rank, pid in enumerate(fts_ordered, start=1)}

        if trgm_ranks_override:
            trgm_ranks = trgm_ranks_override
        else:
            trgm_ordered = sorted(
                (p.passage_id for p in pool if trgm_scores.get(p.passage_id, 0.0) >= 0.03),
                key=lambda pid: (-round(trgm_scores[pid], 9), -scope_map.get(pid, 0.0), pid),
            )
            if not trgm_ordered:
                trgm_ordered = sorted(
                    (p.passage_id for p in pool if trgm_scores.get(p.passage_id, 0.0) > 0.0),
                    key=lambda pid: (-round(trgm_scores[pid], 9), -scope_map.get(pid, 0.0), pid),
                )
            trgm_ranks = {pid: rank for rank, pid in enumerate(trgm_ordered, start=1)}

        max_bm25 = max(bm25_scores.values(), default=0.0)
        bm_strength = (
            min(1.0, max_bm25 / 8.0)
            if (eff_vector_ranks and max_bm25 > 0.0)
            else (1.0 if max_bm25 > 0.0 else 0.0)
        )
        bm_scale = max(max_bm25, 10.0)
        if sim_map:
            sim_vals = list(sim_map.values())
            med_sim = statistics.median(sim_vals)
            max_sim = max(sim_vals)
            sim_span = max(0.015, max_sim - med_sim)
        else:
            med_sim = 0.0
            sim_span = 1.0
        exact_pid_hits_pool, exact_code_hits_pool = _find_exact_code_hits(
            raw_query, neural_query, pool
        )
        stage1_exact_triggered = False
        stage1_scores: dict[str, float] = {}
        for p in pool:
            pid = p.passage_id
            score = 0.0
            v_rank = eff_vector_ranks.get(pid)
            f_rank = fts_ranks.get(pid)
            t_rank = trgm_ranks.get(pid)
            has_signal = (v_rank is not None) or (f_rank is not None) or (t_rank is not None)
            if v_rank is not None:
                rel_sim = (
                    max(0.0, (sim_map.get(pid, 0.0) - med_sim) / sim_span) if sim_map else 0.0
                )
                score += (_STAGE1_DENSE_RANK_WEIGHT / (_STAGE1_DENSE_RANK_K + v_rank)) + (
                    _STAGE1_DENSE_REL_SIM_WEIGHT * rel_sim
                )
            if f_rank is not None:
                bm25_norm = bm25_scores.get(pid, 0.0) / bm_scale
                score += bm_strength * (
                    (_STAGE1_BM25_RANK_WEIGHT / (_STAGE1_BM25_RANK_K + f_rank))
                    + (_STAGE1_BM25_NORM_WEIGHT * bm25_norm)
                )
            if t_rank is not None:
                score += (bm_strength if max_bm25 > 0.0 else 1.0) * (
                    _STAGE1_TRGM_RANK_WEIGHT / (_STAGE1_TRGM_RANK_K + t_rank)
                )
            if has_signal:
                score += _STAGE1_SCOPE_WEIGHT * scope_map.get(pid, 0.0)
            if pid in exact_pid_hits_pool:
                score += _STAGE1_EXACT_PID_BOOST
                stage1_exact_triggered = True
            elif pid in exact_code_hits_pool and len(exact_code_hits_pool) <= 5:
                score += _STAGE1_EXACT_CODE_BOOST
                stage1_exact_triggered = True
            stage1_scores[pid] = score

        stage1_ranked = sorted(
            pool,
            key=lambda p: (
                -stage1_scores[p.passage_id],
                -round(sim_map.get(p.passage_id, 0.0), 6),
                -round(bm25_scores.get(p.passage_id, 0.0), 9),
                -round(trgm_scores.get(p.passage_id, 0.0), 9),
                -scope_map.get(p.passage_id, 0.0),
                p.passage_id,
            ),
        )
        limit = min(top_k or settings.ANSWER_MAX_PASSAGES, settings.ANSWER_MAX_PASSAGES)
        rerank_n = min(len(stage1_ranked), max(limit, int(settings.RETRIEVAL_RERANK_CANDIDATES)))
        stage1_top = stage1_ranked[:rerank_n]
        stage1_ranks = (
            {p.passage_id: idx for idx, p in enumerate(stage1_ranked, start=1)}
            if trace_sink is not None
            else {}
        )

        def _populate_trace(
            *,
            rerank_ranks: dict[str, int],
            rerank_logits: dict[str, float],
            final_ranks: dict[str, int],
            reranker_fallback: bool,
            stage2_ms: float,
            exact_id_triggered: bool,
            consensus_triggered: bool,
        ) -> None:
            if trace_sink is None:
                return
            reranker_succeeded = bool(rerank_logits) and not reranker_fallback
            trace_sink.update(
                {
                    "eligible_pool_size": len(pool),
                    "rerank_n": len(stage1_top) if reranker_succeeded else 0,
                    "reranker_active": reranker_succeeded,
                    "reranker_fallback": reranker_fallback,
                    "stage2_cross_encoder_ms": stage2_ms,
                    "bm25_ranks": fts_ranks,
                    "trgm_ranks": trgm_ranks,
                    "dense_ranks": eff_vector_ranks,
                    "stage1_ranks": stage1_ranks,
                    "rerank_ranks": rerank_ranks,
                    "final_ranks": final_ranks,
                    "dense_sims": sim_map,
                    "rerank_logits": rerank_logits,
                    "exact_id_bonus_triggered": exact_id_triggered,
                    "stage1_consensus_bonus_triggered": consensus_triggered,
                }
            )

        if reranker_active and stage1_top:
            t_ce0 = time.perf_counter()
            rerank_ranks, rerank_logits = self._rerank_with_cross_encoder(neural_query, stage1_top)
            ce_ms = (time.perf_counter() - t_ce0) * 1000.0
            if rerank_ranks and rerank_logits:
                exact_pid_hits, exact_code_hits = _find_exact_code_hits(
                    raw_query, neural_query, stage1_top
                )
                has_exact_code_hit = bool(exact_code_hits)
                max_rerank_logit = max(rerank_logits.values())
                max_dense_sim = max(sim_map.values(), default=0.0)
                dense_confirms_relevance = (
                    not all_bm25_zero
                    and bool(sim_map)
                    and max_dense_sim >= min_cosine_floor
                )
                lexical_confirms_relevance = (
                    (_is_predominantly_unaccented_query(raw_query) and max_bm25 >= 15.0)
                    or (max_bm25 >= 22.0)
                )
                zero_lexical_weak_neural = (
                    all_bm25_zero
                    and max_rerank_logit < 0.0
                    and (not sim_map or max_dense_sim < min_cosine_floor)
                )
                if (
                    not has_status_filter
                    and not has_exact_code_hit
                    and (
                        zero_lexical_weak_neural
                        or (
                            max_rerank_logit < min_logit_floor
                            and not dense_confirms_relevance
                            and not lexical_confirms_relevance
                        )
                    )
                ):
                    _populate_trace(
                        rerank_ranks=rerank_ranks,
                        rerank_logits=rerank_logits,
                        final_ranks={},
                        reranker_fallback=False,
                        stage2_ms=ce_ms,
                        exact_id_triggered=False,
                        consensus_triggered=False,
                    )
                    return []

                fusion_mode = str(
                    getattr(settings, "RETRIEVAL_RERANK_FUSION_MODE", "pure_rerank")
                ).strip().lower()
                logit_temp = max(0.5, float(getattr(settings, "RETRIEVAL_RERANK_LOGIT_TEMP", 2.0)))
                max_stage1 = max((stage1_scores[p.passage_id] for p in stage1_top), default=0.0)
                stage1_denom = max(max_stage1, 1e-6)
                final_scores: dict[str, float] = {}
                exact_id_triggered = False
                for p in stage1_top:
                    pid = p.passage_id
                    logit = rerank_logits[pid]
                    is_rare_code = pid in exact_code_hits and len(exact_code_hits) <= 5
                    if pid in exact_pid_hits or is_rare_code:
                        exact_id_triggered = True
                    if fusion_mode == "hybrid_calibrated":
                        scaled = max(-20.0, min(20.0, logit / logit_temp))
                        rerank_prob = 1.0 / (1.0 + math.exp(-scaled))
                        r_rank = max(1, int(rerank_ranks[pid]))
                        rerank_rrf = 13.0 / (12.0 + r_rank)
                        stage1_norm = stage1_scores[pid] / stage1_denom
                        soft_scope = scope_map.get(pid, 0.0)
                        exact_bonus = 0.50 if (pid in exact_pid_hits or is_rare_code) else 0.0
                        final_scores[pid] = (
                            exact_bonus
                            + (0.72 * rerank_prob)
                            + (0.14 * rerank_rrf)
                            + (0.10 * stage1_norm)
                            + (0.04 * soft_scope)
                        )
                    else:
                        exact_bonus = (
                            20.0
                            if pid in exact_pid_hits
                            else (4.0 if is_rare_code else 0.0)
                        )
                        final_scores[pid] = exact_bonus + logit

                reranked = sorted(
                    stage1_top,
                    key=lambda p: (
                        -final_scores[p.passage_id],
                        -rerank_logits[p.passage_id],
                        -stage1_scores[p.passage_id],
                        -sim_map.get(p.passage_id, 0.0),
                        -bm25_scores.get(p.passage_id, 0.0),
                        p.passage_id,
                    ),
                )
                final_ranks = (
                    {p.passage_id: idx for idx, p in enumerate(reranked, start=1)}
                    if trace_sink is not None
                    else {}
                )
                _populate_trace(
                    rerank_ranks=rerank_ranks,
                    rerank_logits=rerank_logits,
                    final_ranks=final_ranks,
                    reranker_fallback=False,
                    stage2_ms=ce_ms,
                    exact_id_triggered=exact_id_triggered,
                    consensus_triggered=False,
                )
                return reranked[:limit]
            if all_bm25_zero and (
                not eff_vector_ranks
                or (
                    dense_sims
                    and max(dense_sims.values(), default=0.0) < min_cosine_floor
                )
            ):
                _populate_trace(
                    rerank_ranks={},
                    rerank_logits={},
                    final_ranks={},
                    reranker_fallback=True,
                    stage2_ms=ce_ms,
                    exact_id_triggered=False,
                    consensus_triggered=False,
                )
                return []
            _populate_trace(
                rerank_ranks={},
                rerank_logits={},
                final_ranks=stage1_ranks,
                reranker_fallback=True,
                stage2_ms=ce_ms,
                exact_id_triggered=stage1_exact_triggered,
                consensus_triggered=False,
            )
            return stage1_ranked[:limit]

        _populate_trace(
            rerank_ranks={},
            rerank_logits={},
            final_ranks=stage1_ranks,
            reranker_fallback=False,
            stage2_ms=0.0,
            exact_id_triggered=stage1_exact_triggered,
            consensus_triggered=False,
        )
        return stage1_ranked[:limit]

    def search_prefiltered_candidates(
        self,
        user: AuthenticatedUser,
        spec: HybridQuerySpec,
        candidates: list[PassageSummary],
        *,
        trace_sink: dict[str, Any] | None = None,
    ) -> list[PassageSummary]:
        """Pre-filter, rank via hybrid dense+BM25+trgm RRF, and cross-encoder rerank."""
        if self._cache is not None and trace_sink is None:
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
            _populate_empty_trace(trace_sink, eligible_pool_size=0)
            return []

        t_lex0 = time.perf_counter()
        bm25_scores, trgm_scores, soft_scope_scores, query_terms = (
            self._compute_bm25_and_header_trgm(
                normalized_query=normalized,
                expanded_terms=expanded,
                prefiltered=eligible,
                scope_filter=spec.scope_filter,
                allow_unaccent_folding=_is_predominantly_unaccented_query(spec.query),
            )
        )
        lex_ms = (time.perf_counter() - t_lex0) * 1000.0
        neural_query = self._neural_query_text(spec.query, normalized, expanded)
        t_dense0 = time.perf_counter()
        vector_ranks, dense_sims = self._compute_local_dense_scores(neural_query, eligible)
        dense_ms = (time.perf_counter() - t_dense0) * 1000.0

        if trace_sink is not None:
            trace_sink["stage1_lexical_ms"] = lex_ms
            trace_sink["stage1_dense_ms"] = dense_ms

        ranked = self._fuse_and_sort_ranked(
            prefiltered=eligible,
            bm25_scores=bm25_scores,
            trgm_scores=trgm_scores,
            vector_ranks=vector_ranks,
            dense_sims=dense_sims,
            soft_scope_scores=soft_scope_scores,
            neural_query=neural_query,
            raw_query=spec.query,
            query_terms=query_terms,
            top_k=spec.top_k,
            trace_sink=trace_sink,
        )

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
