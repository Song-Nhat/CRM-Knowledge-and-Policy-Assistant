# Data Model & Contract Entities: Architecture Hardening & Boundary Cleanup

**Feature**: `001-architecture-hardening`
**Date**: 2026-12-08
**Spec**: [spec.md](./spec.md)

> **Database Table Count Impact**: **0 new tables** (total remains **25** ORM tables). **1 new Alembic migration** (`20261208_01_retrieval_extensions_and_indexes.py`, advancing migrations from **7** to **8**).

## 1. Domain & Boundary Entities

### 1.1 `AnswerStalePort` (Shared Port Contract)

- **Location**: `backend/src/shared/contracts.py` (Protocol + default resolver hook) and `backend/src/modules/answer/stale.py` (SQLAlchemy implementation).
- **Fields / Inputs**:
  - `AnswerStalePort.document_version_id`: `str | None` — optional authoritative `document_versions.id` filter; at least one of `document_version_id` or `policy_version_id` must be non-empty to trigger DB updates, otherwise returns `0`.
  - `AnswerStalePort.policy_version_id`: `str | None` — optional authoritative `policy_versions.id` filter.
- **Return Value**:
  - `stale_answers_marked`: `int` (`>= 0`) — count of distinct `answer_packages.id` rows updated to `is_stale = True` inside the caller's active `AsyncSession` transaction (no intermediate commit).

### 1.2 `SharedVietnameseGlossary` & `ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS`

- **Locations**:
  - `backend/src/shared/vn_glossary.py` (canonical owner; re-exported by `backend/src/modules/knowledge/retrieval/models.py`).
  - `backend/src/shared/constants.py` (canonical owner; re-exported by `backend/src/modules/knowledge/change_impact.py`).
- **Fields & Constraints**:
  - `SharedVietnameseGlossary.VIETNAMESE_CRM_SYNONYMS`: `dict[str, tuple[str, ...]]` — non-empty owner-approved CRM abbreviation dictionary (`VN 01`).
  - `SharedVietnameseGlossary.VIETNAMESE_NEGATIONS`: `tuple[str, ...]` — non-empty protected Vietnamese negation markers (`ANS 02`, `ANS 07`); MUST NOT be stripped.
  - `SharedVietnameseGlossary.VIETNAMESE_UNACCENT_MAPPINGS`: `dict[str, str]` — non-empty unaccented-to-accented Vietnamese phrase mapping.
  - `SharedVietnameseGlossary.VIETNAMESE_TECHNICAL_TERMS`: `dict[str, str]` — bilingual CRM technical terms.
  - `SharedConstants.ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS`: `int = 60` (`> 0`, `<= 300`, matching `OPS 05` / `KNW 04` active view refresh window).

### 1.3 `QueryEmbeddingConfig` & `QueryEmbeddingVector`

- **Locations**: `backend/src/config.py` and `backend/src/ai_gateway/embeddings.py`.
- **Fields & Constraints**:
  - `QueryEmbeddingConfig.EMBEDDING_RUNTIME_ENABLED`: `bool = False` — opt-in flag preventing unplanned external HTTP calls in offline/unit-test environments.
  - `QueryEmbeddingConfig.EMBEDDING_API_KEY`: `str = ""` — dedicated embedding provider key (falls back to `LLM_API_KEY` only when `EMBEDDING_RUNTIME_ENABLED` is `True` and `EMBEDDING_API_KEY` is blank).
  - `QueryEmbeddingConfig.EMBEDDING_BASE_URL`: `str = ""` — optional OpenAI-compatible embeddings base URL (falls back to `LLM_BASE_URL` / OpenAI default).
  - `QueryEmbeddingConfig.EMBEDDING_TIMEOUT_SECONDS`: `float = 3.0` (`> 0.0`, `<= 10.0`) — strict latency ceiling to preserve `OPS 02` (`p95 <= 25s`).
  - `QueryEmbeddingConfig.EMBEDDING_DIM`: `int = 1536` (existing setting) — required exact dimension of returned query vectors.
  - `QueryEmbeddingVector.values`: `list[float] | None` — when non-`None`, `len(values) == settings.EMBEDDING_DIM` and every element MUST satisfy `math.isfinite(x)` with L2 norm `> 0.0`; invalid vectors MUST degrade to `None`.

### 1.4 `WithdrawalFallbackTelemetry`

- **Location**: `backend/src/modules/policy/admin/service.py` (`AdminService._direct_redis_purge_fallback`).
- **Fields & Constraints**:
  - `WithdrawalFallbackTelemetry.tombstones_written`: Redis keys `ckpa:withdrawn:pv:{policy_version_id}` and `ckpa:withdrawn:dv:{document_version_id}` MUST be `SET` before deleting reverse-index keys and before incrementing epoch.
  - `WithdrawalFallbackTelemetry.cache_epoch`: `int` (`>= 1`) — result of atomic `INCR ckpa:retrieval_cache:epoch`.
  - `WithdrawalFallbackTelemetry.source`: Literal `"direct_redis_fallback"`.

### 1.5 `RetrievalSearchIndexes` (Alembic Migration `20261208_01`)

- **Location**: `backend/migrations/versions/20261208_01_retrieval_extensions_and_indexes.py` (`down_revision = "20261207_01"`).
- **PostgreSQL Extensions (idempotent `IF NOT EXISTS`)**:
  - `vector` (pgvector)
  - `unaccent` (Vietnamese accentless matching)
  - `pg_trgm` (trigram similarity)
- **PostgreSQL Indexes (idempotent `IF NOT EXISTS`, reversible via `DROP INDEX IF EXISTS`)**:
  - `RetrievalSearchIndexes.ix_passages_title_trgm`: `GIN (title gin_trgm_ops)` on table `passages`.
  - `RetrievalSearchIndexes.ix_passages_content_trgm`: `GIN (content gin_trgm_ops)` on table `passages`.
  - `RetrievalSearchIndexes.ix_passage_embeddings_embedding_hnsw`: `HNSW (embedding vector_cosine_ops)` on table `passage_embeddings`.

### 1.6 `SelectionRequest.gate_decision` (Contract Clarification)

- **Location**: `backend/src/modules/policy/selection/router.py`.
- **Constraint**:
  - `SelectionRequest.gate_decision`: `PolicyGateDecision | None = Field(default=None, deprecated=True, ...)` — accepted for wire backward compatibility only; MUST ALWAYS be ignored server-side in favor of `_synthesise_gate(...)` (`INV-01`).
