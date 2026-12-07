---
description: "Dependency-ordered task list for Architecture Hardening & Boundary Cleanup"
---

# Tasks: Architecture Hardening & Boundary Cleanup

**Input**: Design documents from `specs/001-architecture-hardening/`
**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/ports-and-apis.md`, `quickstart.md`

**Tests**: Included per Constitution Quality Gates and `spec.md` independent testability requirements (`FR-001..FR-011`, `SC-001..SC-006`).

**Organization**: Tasks are grouped by user story (`US1`–`US4`) in priority order (`P1` -> `P2`) so each increment is independently testable.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: User story label (`US1`, `US2`, `US3`, `US4`) — omitted for Setup, Foundational, and Polish phases
- Every task includes exact repository-relative file paths and explicit `data-model.md` `Entity.field` citations where applicable.

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Establish baseline verification environment and shared constant/glossary module files with zero behavioral disruption.

- [X] T001 Verify baseline backend test/lint runner works on current working tree via `dev.ps1` (`ruff`, `mypy`, `pytest tests/core/test_architecture_contracts.py`)
- [X] T002 [P] Create shared constants module defining `SharedConstants.ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS` per `data-model.md` in `backend/src/shared/constants.py`
- [X] T003 [P] Create canonical Vietnamese domain glossary defining `SharedVietnameseGlossary.VIETNAMESE_CRM_SYNONYMS`, `SharedVietnameseGlossary.VIETNAMESE_NEGATIONS`, `SharedVietnameseGlossary.VIETNAMESE_UNACCENT_MAPPINGS`, and `SharedVietnameseGlossary.VIETNAMESE_TECHNICAL_TERMS` per `data-model.md` in `backend/src/shared/vn_glossary.py`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Update shared port contracts and runtime embedding configuration settings needed by multiple stories before domain implementations begin.

**⚠️ CRITICAL**: Complete before starting Phase 3+.

- [X] T004 Update `backend/src/shared/contracts.py` to define `AnswerStalePort` (accepting `AnswerStalePort.document_version_id` and `AnswerStalePort.policy_version_id` per `data-model.md`) with default port registry helpers (`register_default_answer_stale_port`, `get_default_answer_stale_port`), and extend `RetrievalPort.search_hybrid` with optional `db` and `query_embedding` keyword arguments per `contracts/ports-and-apis.md`
- [X] T005 [P] Add runtime embedding settings `QueryEmbeddingConfig.EMBEDDING_RUNTIME_ENABLED`, `QueryEmbeddingConfig.EMBEDDING_API_KEY`, `QueryEmbeddingConfig.EMBEDDING_BASE_URL`, and `QueryEmbeddingConfig.EMBEDDING_TIMEOUT_SECONDS` (preserving existing `QueryEmbeddingConfig.EMBEDDING_DIM` and `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`) per `data-model.md` in `backend/src/config.py`

**Checkpoint**: Shared constants, Vietnamese glossary, port contracts, and bounded embedding configuration are ready.

---

## Phase 3: User Story 1 - Decoupled Domain Boundaries & Clean Port Contracts (Priority: P1) 🎯 MVP

**Goal**: Eliminate the `knowledge ↔ answer` bidirectional ORM import cycle, remove `policy -> knowledge.retrieval.models` coupling, and eliminate `isinstance(..., RetrievalService)` from `AnswerService`.

**Independent Test**: Static AST/import checks confirm `0` `src.modules.answer` imports inside `backend/src/modules/knowledge/`, `0` `knowledge.retrieval.models` imports inside `backend/src/modules/policy/`, `0` `isinstance(..., RetrievalService)` checks inside `backend/src/modules/answer/`, and existing/new unit tests for `ChangeImpactService` and `RetrievalPort` pass.

### Implementation for User Story 1

- [X] T006 [P] [US1] Create `AnswerStaleService` implementing `AnswerStalePort` (`AnswerStalePort.document_version_id`, `AnswerStalePort.policy_version_id` per `data-model.md`) and register it as default stale-answer port in `backend/src/modules/answer/stale.py`
- [X] T007 [US1] Wire default `AnswerStalePort` registration when Answer persistence models load in `backend/src/modules/answer/models.py` (depends on T006)
- [X] T008 [US1] Refactor `ChangeImpactService` in `backend/src/modules/knowledge/change_impact.py` to remove `src.modules.answer.models` imports, re-export `SharedConstants.ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS` from `backend/src/shared/constants.py`, and delegate stale-marking to injected or registered `AnswerStalePort` (depends on T002, T004, T007)
- [X] T009 [P] [US1] Update `backend/src/modules/knowledge/retrieval/models.py` to re-export `SharedVietnameseGlossary.VIETNAMESE_CRM_SYNONYMS`, `SharedVietnameseGlossary.VIETNAMESE_NEGATIONS`, `SharedVietnameseGlossary.VIETNAMESE_UNACCENT_MAPPINGS`, and `SharedVietnameseGlossary.VIETNAMESE_TECHNICAL_TERMS` from `backend/src/shared/vn_glossary.py` (depends on T003)
- [X] T010 [P] [US1] Update `backend/src/modules/knowledge/retrieval/service.py` and `backend/src/modules/policy/selection/service.py` to import Vietnamese CRM glossaries directly from `backend/src/shared/vn_glossary.py` (depends on T003)
- [X] T011 [US1] Replace `isinstance(self._retrieval_port, RetrievalService)` in `backend/src/modules/answer/service.py` with signature-aware `_invoke_retrieval_search` helper supporting both full `RetrievalPort` implementations (`db`, `query_embedding`) and legacy 2-arg test stubs (depends on T004)
- [X] T012 [US1] Add US1 boundary acyclicity, zero-arg `ChangeImpactService`, and `RetrievalPort` dispatch regression tests in `backend/tests/core/test_architecture_hardening.py` (depends on T008, T010, T011)

**Checkpoint**: User Story 1 is independently functional and verifiable (`SC-001`, `SC-002`).

---

## Phase 4: User Story 2 - Fail-Closed Cache Epoch Invalidation During Degraded Withdrawal (Priority: P1)

**Goal**: Ensure `AdminService._direct_redis_purge_fallback` writes tombstones first, deletes reverse-index sets, and atomically increments `ckpa:retrieval_cache:epoch` when Celery broker is down.

**Independent Test**: Simulate Celery failure during withdrawal and assert tombstone `SET` precedes reverse-index `DEL` and `INCR ckpa:retrieval_cache:epoch`, causing `PermissionScopedRetrievalCache` reads to miss immediately.

### Implementation for User Story 2

- [X] T013 [US2] Update `AdminService._direct_redis_purge_fallback` in `backend/src/modules/policy/admin/service.py` to enforce tombstone-before-delete (`WithdrawalFallbackTelemetry.tombstones_written`), atomically increment `ckpa:retrieval_cache:epoch` (`WithdrawalFallbackTelemetry.cache_epoch`), and return `WithdrawalFallbackTelemetry.source` (`"direct_redis_fallback"`) per `data-model.md`
- [X] T014 [US2] Add degraded direct-Redis fallback order & cache-epoch invalidation regression tests in `backend/tests/core/test_architecture_hardening.py` (depends on T013)

**Checkpoint**: User Stories 1 and 2 pass independently (`SC-003`).

---

## Phase 5: User Story 3 - Runtime Semantic Hybrid Search & Deployment Index Readiness (Priority: P2)

**Goal**: Provide opt-in fail-safe runtime query embedding wired into Answer and Retrieval workflows, plus a reversible PostgreSQL-dialect-guarded Alembic migration for `unaccent`, `pg_trgm`, GIN trigram indexes, and pgvector HNSW index.

**Independent Test**: Verify `embed_query_safe` validates vector dimensions/finiteness and falls back to `None` cleanly on disabled/timeout/error states, verify `AnswerService` & `retrieval/router.py` pass runtime query vectors into hybrid retrieval, and verify migration `20261208_01` upgrade/downgrade DDL safety.

### Implementation for User Story 3

- [X] T015 [P] [US3] Create bounded-timeout fail-safe `embed_query_safe` helper validating `QueryEmbeddingVector.values` against `QueryEmbeddingConfig.EMBEDDING_DIM`, `QueryEmbeddingConfig.EMBEDDING_RUNTIME_ENABLED`, `QueryEmbeddingConfig.EMBEDDING_API_KEY`, `QueryEmbeddingConfig.EMBEDDING_BASE_URL`, and `QueryEmbeddingConfig.EMBEDDING_TIMEOUT_SECONDS` per `data-model.md` in `backend/src/ai_gateway/embeddings.py` (depends on T005)
- [X] T016 [US3] Wire optional runtime `query_embedding` via `embed_query_safe` (or injected `query_embedder`) into `AnswerService` in `backend/src/modules/answer/service.py` and `search_curated_knowledge` in `backend/src/modules/knowledge/retrieval/router.py` without relaxing RBAC/scope/lifecycle pre-filters (depends on T011, T015)
- [X] T017 [P] [US3] Create reversible, PostgreSQL-dialect-guarded Alembic migration provisioning `vector`, `unaccent`, `pg_trgm` extensions and `RetrievalSearchIndexes.ix_passages_title_trgm`, `RetrievalSearchIndexes.ix_passages_content_trgm`, and `RetrievalSearchIndexes.ix_passage_embeddings_embedding_hnsw` per `data-model.md` in `backend/migrations/versions/20261208_01_retrieval_extensions_and_indexes.py`
- [X] T018 [US3] Add fail-safe embedding validation/fallback, runtime hybrid vector boost, and migration upgrade/downgrade dialect-guard tests in `backend/tests/core/test_architecture_hardening.py` (depends on T016, T017)

**Checkpoint**: User Story 3 is independently functional and verifiable (`SC-004`).

---

## Phase 6: User Story 4 - Thin Verification Adapter, Explicit Gate Contract & Documentation Parity (Priority: P2)

**Goal**: Move stored-answer DB verification logic from `validation/router.py` into `ValidationService.verify_stored_answer_state`, deprecate/document `SelectionRequest.gate_decision` as ignored server-side, and synchronize `README.md` and `docs/`.

**Independent Test**: Invoke `ValidationService.verify_stored_answer_state` directly without FastAPI HTTP layer, confirm `validation/router.py` has 0 SQLAlchemy imports and `< 50` lines, confirm `test_selection_router_ignores_client_supplied_gate_decision` passes, and run doc link + consistency checks.

### Implementation for User Story 4

- [X] T019 [US4] Implement `ValidationService.verify_stored_answer_state` (using `SharedConstants.ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS` per `data-model.md`) in `backend/src/modules/answer/validation/service.py`
- [X] T020 [US4] Refactor `backend/src/modules/answer/validation/router.py` into a thin FastAPI adapter (`< 50` lines, 0 SQLAlchemy imports) delegating `/verify` to `ValidationService.verify_stored_answer_state` (depends on T019)
- [X] T021 [P] [US4] Mark `SelectionRequest.gate_decision` as `deprecated=True` with explicit `INV-01` server-side-ignored description per `data-model.md` in `backend/src/modules/policy/selection/router.py`
- [X] T022 [US4] Add direct `ValidationService.verify_stored_answer_state` tests, thin-router static check (`0` SQLAlchemy imports, `< 50` lines), and `SelectionRequest.gate_decision` OpenAPI schema check in `backend/tests/core/test_architecture_hardening.py` (depends on T020, T021)

**Checkpoint**: User Story 4 is independently functional and verifiable (`SC-005`).

---

## Phase 7: Polish, Documentation Parity & Cross-Cutting Verification

**Purpose**: Synchronize repository docs with implemented changes and execute full quality/CI/convergence gates (`FR-010`, `FR-011`, `SC-006`).

- [X] T023 [P] Synchronize root `README.md` (25 ORM tables, 8 Alembic migrations, `docker-compose.prod.yml` / `infra/nginx/nginx.prod.conf` pointers, `docs/` list)
- [X] T024 [P] Update `docs/02-architecture.md`, `docs/03-database-and-contracts.md`, `docs/04-setup-and-operations.md`, and `docs/rfp-compliance-matrix.md` to reflect eliminated `answer ↔ knowledge` cycle, updated `RetrievalPort` & `AnswerStalePort`, migration `20261208_01` (8 migrations, GIN/HNSW), runtime `embed_query_safe`, thin `validation/router.py`, and direct fallback Redis epoch bump
- [X] T025 Run full quality & verification suite from `specs/001-architecture-hardening/quickstart.md`: `dev.ps1 lint` (`ruff`, `mypy`, `compileall`), `dev.ps1 check-csv`, full backend `pytest`, `worker/tests`, documentation link check, and Chinese Wall guard (depends on T012, T014, T018, T022, T023, T024)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: Immediate start (`T001`–`T003`).
- **Phase 2 (Foundational)**: Depends on Phase 1 (`T004`–`T005`); blocks US1–US4.
- **Phase 3 (US1 - P1)** & **Phase 4 (US2 - P1)**: Both start after Phase 2; independent files except shared test file `test_architecture_hardening.py`.
- **Phase 5 (US3 - P2)**: `T015`, `T017` start right after Phase 2; `T016` depends on `T011` (`answer/service.py` edit ordering).
- **Phase 6 (US4 - P2)**: Independent of US2/US3 after Phase 1/2 (`T002`).
- **Phase 7 (Polish)**: Depends on all US1–US4 tasks completing.

### Parallel Opportunities

- `T002` + `T003` (new shared files)
- `T004` + `T005` (`contracts.py` + `config.py`)
- `T006` + `T009` + `T010` + `T013` + `T015` + `T017` + `T021` (all disjoint files!)
- `T023` + `T024` (root `README.md` + `docs/`)

### Implementation Strategy

1. **MVP First**: Complete Phases 1–4 (`US1` + `US2`, both `P1`) and validate core boundary acyclicity + degraded withdrawal epoch safety.
2. **Incremental P2**: Complete Phase 5 (`US3` semantic embedding + PostgreSQL index migration) and Phase 6 (`US4` thin validation adapter + selection schema clarity).
3. **Final Gate**: Execute Phase 7 documentation sync, full verification suite (`quickstart.md`), and Spec-Kit convergence check (`/speckit-converge`).
