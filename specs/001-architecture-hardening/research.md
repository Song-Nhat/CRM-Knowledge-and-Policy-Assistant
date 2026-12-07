# Research & Architecture Decisions: Architecture Hardening & Boundary Cleanup

**Feature**: `001-architecture-hardening`
**Date**: 2026-12-08
**Spec**: [spec.md](./spec.md)

## Decision 1: Breaking the `knowledge ↔ answer` Bidirectional Dependency Cycle

- **Decision**: Define `AnswerStalePort` in `backend/src/shared/contracts.py` (`async def mark_answers_stale(self, db: AsyncSession, *, document_version_id: str | None, policy_version_id: str | None) -> int`), add a tiny registry hook (`register_default_answer_stale_port` / `get_default_answer_stale_port`) in `backend/src/shared/contracts.py` (or a dedicated `backend/src/modules/answer/stale.py` registered when `answer.models` / `answer` initializes), and move `ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS = 60` to `backend/src/shared/constants.py` (re-exported in `knowledge/change_impact.py`). `ChangeImpactService` accepts an optional `answer_stale_port: AnswerStalePort | None = None` and delegates stale-marking to it with zero imports from `src.modules.answer`.
- **Rationale**: Existing tests (`test_change_impact_and_feedback.py`, `test_answer_integration.py`, `test_architecture_contracts.py`) instantiate `ChangeImpactService()` with zero arguments after importing `AnswerPackageRecord` / `AnswerCitationRecord`. Registering the `AnswerStaleService` implementation from `src.modules.answer.models` (or `src.modules.answer`) guarantees 100% zero-argument backward compatibility while making `knowledge` completely acyclic and statically free of `src.modules.answer` imports.
- **Alternatives Considered**:
  - *Require explicit DI on every `ChangeImpactService(stale_port)` call*: Rejected because it breaks multiple existing unit/integration tests unnecessarily and widens the diff.
  - *Raw SQL string inside `change_impact.py` targeting `answer_packages`*: Rejected because it hides the table coupling instead of respecting Bounded Context ownership.

## Decision 2: Shared Vietnamese Domain Glossary (`VN 01`)

- **Decision**: Move `VIETNAMESE_CRM_SYNONYMS`, `VIETNAMESE_NEGATIONS`, `VIETNAMESE_UNACCENT_MAPPINGS`, and `VIETNAMESE_TECHNICAL_TERMS` into `backend/src/shared/vn_glossary.py`. Update `backend/src/modules/policy/selection/service.py` and `backend/src/modules/knowledge/retrieval/service.py` to import from `src.shared.vn_glossary`. Re-export the four constants from `backend/src/modules/knowledge/retrieval/models.py` for backward compatibility.
- **Rationale**: Eliminates the cross-context `policy -> knowledge.retrieval.models` import cleanly while preserving every existing import path in external tests or scripts.
- **Alternatives Considered**:
  - *Duplicate dictionaries inside `policy/selection`*: Rejected due to drift risk on Vietnamese negations and CRM abbreviations (`VN 01`).

## Decision 3: Fixing `RetrievalPort.search_hybrid` Contract Leak

- **Decision**: Extend `RetrievalPort.search_hybrid` in `backend/src/shared/contracts.py` to accept optional keyword parameters `*, db: object | None = None, query_embedding: Sequence[float] | None = None` (mirroring `RetrievalPort.fetch_authoritative_passages` and `RetrievalService.search_hybrid`). In `backend/src/modules/answer/service.py`, replace `isinstance(self._retrieval_port, RetrievalService)` with a small signature-aware dispatch helper (`_invoke_retrieval_search`) using `inspect.signature` that passes `db` and `query_embedding` whenever the port accepts them (or `**kwargs`), falling back to `(user, spec)` for minimal 2-arg test stubs.
- **Rationale**: Five existing test files define minimal 2-arg stubs `async def search_hybrid(self, user, spec)`. Signature-aware dispatch removes concrete class coupling completely without breaking a single existing test stub.
- **Alternatives Considered**:
  - *Force all test doubles across 6 test files to accept `db` and `query_embedding`*: Rejected as needless churn outside the boundary fix.

## Decision 4: Direct Redis Fallback Cache Epoch Bump (`INV-06` / `OPS 05`)

- **Decision**: Update `AdminService._direct_redis_purge_fallback` in `backend/src/modules/policy/admin/service.py` to call `client.incr("ckpa:retrieval_cache:epoch")` immediately after setting `ckpa:withdrawn:pv:{pv}` and `ckpa:withdrawn:dv:{dv}` tombstones and purging reverse-index sets, and return `"cache_epoch"` in the telemetry dict.
- **Rationale**: `worker/src/tasks/index_task.py` bumps `ckpa:retrieval_cache:epoch` on normal Celery purge, and `PermissionScopedRetrievalCache` keys entries by epoch. Previously, degraded direct Redis fallback omitted the epoch increment, leaving a subtle cross-process stale-cache gap if Celery failed.
- **Alternatives Considered**:
  - *Flush the entire Redis database (`FLUSHDB`)*: Rejected because Redis DB 0 also holds active session caps, tombstones, and rate-limit state.

## Decision 5: Fail-Safe Runtime Query Embedding (`ANS 02` / `VN 01`)

- **Decision**: Add `EMBEDDING_RUNTIME_TIMEOUT_SECONDS: float = 3.0` (bounded short timeout) and an optional `EMBEDDING_API_KEY: str = ""` / `EMBEDDING_BASE_URL: str = ""` resolution path in `backend/src/config.py` (falling back cleanly to `OPENAI_API_KEY` / `LLM_API_KEY` and `LLM_BASE_URL` only when explicitly enabled or when an embedding key is configured, while respecting `APP_ENV` / zero-network test safety). Implement a lightweight `backend/src/ai_gateway/embeddings.py` helper `embed_query_safe(query: str, *, client: httpx.AsyncClient | None = None) -> list[float] | None` that:
  1. Returns `None` immediately when disabled (`not settings.EMBEDDING_RUNTIME_ENABLED`), when no embedding/OpenAI API key is configured, or on blank text — guaranteeing `0ms` overhead and zero network calls in offline/unit tests.
  2. Uses `httpx.AsyncClient` with strict timeout (`<= 3.0s`), validates vector length equals `settings.EMBEDDING_DIM` and every component is finite (`math.isfinite`), and returns `None` on any HTTP/timeout/validation error.
  3. Wire `embed_query_safe(normalized_query)` into `AnswerService` (Layer 3) and `POST /api/v1/retrieval/search` so `RetrievalService.search_hybrid(..., query_embedding=...)` combines cosine similarity with lexical + trigram RRF when configured.
- **Rationale**: `RetrievalService.search_hybrid` already computes cosine similarity and RRF when `query_embedding` is supplied. Keeping `EMBEDDING_RUNTIME_ENABLED: bool = False` by default (opt-in via env or injected embedder) or auto-enabled only when `EMBEDDING_API_KEY` is explicitly configured guarantees existing benchmarks, offline tests, and `LLM_API_KEY`-only setups never suffer surprise external calls or latency regressions while allowing staging/prod to activate semantic search with a single env var!
  - Specifically: let `EMBEDDING_API_KEY: str = ""` and `EMBEDDING_RUNTIME_ENABLED: bool = False` (or automatically active when `EMBEDDING_RUNTIME_ENABLED=True` AND key available). Wait — let's make it even cleaner: `EMBEDDING_API_KEY: str = ""`, `EMBEDDING_BASE_URL: str = ""`, `EMBEDDING_RUNTIME_ENABLED: bool = False`, `EMBEDDING_TIMEOUT_SECONDS: float = 3.0`. When `EMBEDDING_RUNTIME_ENABLED` is `True` (or an explicit `query_embedder` callable is injected into `AnswerService` / `RetrievalService`), runtime query embedding runs and degrades silently to `None` on any error!
- **Alternatives Considered**:
  - *Always call `LLM_API_KEY` `/embeddings` on every query*: Rejected because some OpenAI-compatible LLM endpoints (e.g., certain Gemini/custom chat proxies) do not expose `text-embedding-3-small`, which would add avoidable timeout latency on every query.

## Decision 6: Reversible PostgreSQL Search Extensions & Indexes Migration

- **Decision**: Create Alembic migration `backend/migrations/versions/20261208_01_retrieval_extensions_and_indexes.py` (`revision = "20261208_01"`, `down_revision = "20261207_01"`). Guard DDL with `if op.get_bind().dialect.name == "postgresql":`:
  - `upgrade()`: `CREATE EXTENSION IF NOT EXISTS vector`, `CREATE EXTENSION IF NOT EXISTS unaccent`, `CREATE EXTENSION IF NOT EXISTS pg_trgm`; `CREATE INDEX IF NOT EXISTS ix_passages_title_trgm ON passages USING gin (title gin_trgm_ops)`; `CREATE INDEX IF NOT EXISTS ix_passages_content_trgm ON passages USING gin (content gin_trgm_ops)`; `CREATE INDEX IF NOT EXISTS ix_passage_embeddings_embedding_hnsw ON passage_embeddings USING hnsw (embedding vector_cosine_ops)`.
  - `downgrade()`: `DROP INDEX IF EXISTS ix_passage_embeddings_embedding_hnsw`, `DROP INDEX IF EXISTS ix_passages_content_trgm`, `DROP INDEX IF EXISTS ix_passages_title_trgm`.
- **Rationale**: Matches `b01d4334f030` dialect guard convention, guarantees fresh PostgreSQL deployments provisioned purely via `alembic upgrade head` (without `infra/db/init.sql`) have all required extensions and indexes, and never breaks SQLite unit tests.
- **Alternatives Considered**:
  - *Add IVFFlat index*: Rejected because IVFFlat performs poorly / requires `lists` tuning on small dynamic corpora (`<= 300` passages), whereas HNSW works reliably even on empty/small tables.

## Decision 7: Thin Validation HTTP Adapter & Explicit Selection Request Contract

- **Decision**:
  1. Move stored-answer DB revalidation logic from `backend/src/modules/answer/validation/router.py` into `ValidationService.verify_stored_answer_state(self, db: AsyncSession, current_user: AuthenticatedUser, payload: FinalValidationRequest, *, knowledge_service: KnowledgeService | None = None) -> FinalValidationResponse` in `backend/src/modules/answer/validation/service.py`. Keep `validation/router.py` a thin HTTP adapter (`< 40` lines, 0 SQLAlchemy queries).
  2. In `backend/src/modules/policy/selection/router.py`, preserve `SelectionRequest.gate_decision` for backward compatibility (verified by `test_selection_router_ignores_client_supplied_gate_decision`) while marking `deprecated=True` and updating its description to state explicitly that client-supplied values are ignored server-side per `INV-01`.
- **Rationale**: Preserves 100% API and test compatibility while removing business/ORM queries from FastAPI route handlers and eliminating misleading API docs.
