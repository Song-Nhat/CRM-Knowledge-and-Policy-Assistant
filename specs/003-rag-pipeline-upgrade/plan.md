# Implementation Plan: End-to-End Base Scope RAG Pipeline Upgrade

**Branch**: `feat/003-rag-pipeline-upgrade` (spec dir: `specs/003-rag-pipeline-upgrade`) | **Date**: 2026-12-08 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/003-rag-pipeline-upgrade/spec.md` grounded in the approved RAG analysis & development plan (`rag_analysis_and_development_plan.md`).

## Summary

Upgrade CKPA's Base Scope (`M`) RAG execution core across four incremental phases while strictly preserving `INV-01..INV-06`, Base Scope locks (`ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`), and Chinese Wall isolation:
1. **Phase 0 (US1 — Eval-First Baseline)**: Build a two-layer automated RAG evaluator (`Layer A` retrieval-only + `Layer B` end-to-end) with `EvaluationCaseResult` persistence, locked-row handling for `ckpa-dev-val-eval`, zero-PII 11-doc synthetic edge fixtures, and executable `worker/src/tasks/eval_task.py`.
2. **Phase 1 (US2 — Delta Indexing & Hybrid Retrieval)**: Add Unicode NFC normalization at CSV ingest, `IndexingDispatchPort` auto-enqueue after commit, `passage_embeddings.content_sha256` migration (`20261208_02`) + contextual indexing text + semaphore/fallback delta indexing in `worker/src/tasks/index_task.py`, and upgrade `RetrievalService.search_hybrid()` from substring/full-passage Jaccard to word-boundary field-weighted BM25 + clause/title trigram + dialect-safe `pgvector` cosine + synchronized `vn_glossary.py`.
3. **Phase 2 (US3 — Repair Call #2, Token Budget, Resilience & UX)**: Introduce Vietnamese-calibrated token budgeting (`ai_gateway/token_budget.py`) with explicit dropped-passage disclosure, transient-only retry + `CircuitBreaker` (`ai_gateway/resilience.py`), validated versioned prompts (`ai_gateway/prompts.py`), bounded single-step Layer 5 repair call (`<= 2` calls/package, never repairing security/withdrawal/conflict), real `estimated_cost_vnd` calculation, runtime `citation_ux.py` wiring, and safe owned-task follow-up context carryover.
4. **Phase 3 (US4 — Concurrency Safety, Stage Hooks, Feedback Loop & Docs)**: Add decoupled PII-free stage callbacks (`shared/callbacks.py`), manual Steward curation export (`GET /api/v1/feedback/curation-export`), 5-user concurrent + mid-flight withdrawal race test suite, and full documentation parity (`README.md`, `docs/`).

## Technical Context

**Language/Version**: Python 3.12+ (Backend & Worker)
**Primary Dependencies**: FastAPI, SQLAlchemy 2.0 (async), Pydantic v2, Alembic, pgvector, Redis, Celery 5.4+, httpx, structlog (zero new third-party dependencies required)
**Storage**: PostgreSQL 16 (`pgvector`, `unaccent`, `pg_trgm`) + Redis 7 (cache, tombstones, epoch, Celery broker/backend)
**Testing**: `pytest`, `pytest-asyncio`, `ruff`, `mypy`, `compileall`, architecture boundary & doc-link checks
**Target Platform**: Linux Docker containers (`docker-compose.yml` / `docker-compose.prod.yml`) & Windows dev environment
**Project Type**: Web service Modular Monolith (6 Bounded Contexts + `ai_gateway`, 5 layers, 13 `/api/v1/*` route groups)
**Performance Goals**: Preserve `OPS 02` proposed target `p95 <= 25s` at `5` concurrent users (`<= 3.0s` embedding timeout, repair skipped if `elapsed >= 12s`); `OPS 01` ingest+delta index `<= 30 min` (target `< 5 min`); `OPS 05` cache purge `<= 300s`
**Constraints**: Zero breaking changes to frozen `AnswerPackage` JSON schema (`extra="forbid"`), `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`, `LLM_ALLOW_TRAINING = False`, `<= 2` LLM calls/package, `<= 6,000` input / `<= 900` output tokens, zero sealed eval assets or real PII in `main-app-repo`
**Scale/Scope**: Base Scope Pilot (`<= 30` documents, `<= 300` passages, `<= 50` critical fields, `<= 20` named users, `<= 5` concurrent sessions)

## Constitution Check

*GATE: Evaluated before Phase 0 research and re-checked after Phase 1 design.*

| Principle | Pre-Design Status | Post-Design Status | Verification Evidence |
|---|---|---|---|
| **I. Policy Control Outside Prompt (INV-01)** | PASS | PASS | Upgraded BM25/trigram/pgvector hybrid search runs strictly after `prefilter_passages()`; deterministic `PolicyService` / `SelectionService` gates remain 100% outside LLM prompt. |
| **II. Fail-Closed & No Streaming (INV-02/03)** | PASS | PASS | `ENABLE_ANSWER_STREAMING` stays `False`; Call #2 repair runs ONLY on recoverable formatting/citation/field-omission errors and ALWAYS re-runs live Layer 5 authoritative verification; circuit breaker fails closed to `HOLD`. |
| **III. Deterministic Critical Fields & Untrusted Isolation (INV-04/05)** | PASS | PASS | Critical fields remain DB-fetched and code-rendered; follow-up carries only sanitized `<previous_question>` + scope/date (never prior guidance); prompt version validation & secret checks remain active. |
| **IV. Atomic Withdrawal & BC Hygiene (INV-06)** | PASS | PASS | `IndexingDispatchPort` in `shared/contracts.py` prevents `knowledge -> worker` coupling; mid-flight withdrawal race test verifies Layer 5 blocking and `<= 300s` purge; 6 Bounded Contexts unchanged. |
| **V. Base Scope, Chinese Wall & Minimal Change** | PASS | PASS | Zero MinerU/OCR/LightRAG/O1/streaming added; zero new pip dependencies; `sealed_100` blocked by `ensure_partition_access`; synthetic fixtures have 0% PII; `AnswerPackage` schema untouched. |

## Project Structure

### Documentation (this feature)

```text
specs/003-rag-pipeline-upgrade/
├── spec.md
├── checklists/
│   └── requirements.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── rag-upgrade-contracts.md
└── tasks.md
```

### Source Code (repository root — touched paths only)

```text
backend/
├── migrations/versions/
│   └── 20261208_02_passage_embedding_content_hash.py       # NEW: content_sha256 + clause_ref trgm index
├── src/
│   ├── config.py                                            # EDIT: repair, circuit breaker, cost & auto-index settings
│   ├── shared/
│   │   ├── callbacks.py                                     # NEW: lightweight PII-free PipelineCallback / CallbackManager
│   │   ├── contracts.py                                     # EDIT: IndexingDispatchPort + additive LLMGenerationResult fields
│   │   ├── text_utils.py                                    # NEW: contextual passage text & SHA-256 fingerprint helper
│   │   └── vn_glossary.py                                   # EDIT: full sync with vn01_crm_dictionary.json
│   ├── ai_gateway/
│   │   ├── __init__.py                                      # EDIT: export PromptRegistry, CircuitBreaker, token_budget helpers
│   │   ├── embeddings.py                                    # EDIT: circuit-breaker + bounded transient retry protection
│   │   ├── gateway.py                                       # EDIT: exact token budget, dropped_passage_ids, resilience, prompt_version
│   │   ├── prompts.py                                       # NEW: PromptRegistry with placeholder validation & SHA-256 versioning
│   │   ├── resilience.py                                    # NEW: CircuitBreaker & bounded transient retry
│   │   └── token_budget.py                                  # NEW: Vietnamese-calibrated token counter & transparent passage pruning
│   └── modules/
│       ├── knowledge/
│       │   ├── models.py                                    # EDIT: PassageEmbedding.content_sha256
│       │   ├── ingestion/
│       │   │   ├── service.py                               # EDIT: NFC normalize + IndexingDispatchPort + stage callback
│       │   │   └── router.py                                # EDIT: wire Celery IndexingDispatchPort adapter
│       │   └── retrieval/
│       │       └── service.py                               # EDIT: word-boundary BM25 + clause/title trigram + pgvector cosine
│       ├── answer/
│       │   ├── service.py                                   # EDIT: Repair Call #2, cost calc, citation_ux, safe follow-up, callbacks
│       │   └── router.py                                    # EDIT: additive telemetry headers + follow-up flag
│       ├── audit/
│       │   └── evaluation/
│       │       ├── schemas.py                               # EDIT: EvaluationCaseOutcome + case list response
│       │       ├── service.py                               # EDIT: record_run_with_cases + list_run_cases (Chinese Wall)
│       │       ├── router.py                                # EDIT: GET /runs/{run_id}/cases
│       │       └── harness.py                               # NEW: Two-layer RAG evaluator (Retrieval-Only + End-to-End)
│       └── collaboration/
│           └── feedback/
│               ├── schemas.py                               # EDIT: CurationExportResponse
│               ├── service.py                               # EDIT: build_curation_export
│               └── router.py                                # EDIT: GET /curation-export
└── tests/
    ├── eval/
    │   ├── fixtures/synthetic_edge_cases.json               # NEW: 0% PII all-11-doc & control-gate eval fixtures
    │   └── test_rag_eval_harness.py                         # NEW: US1 two-layer eval & Chinese Wall tests
    ├── domain/
    │   └── test_retrieval_hybrid_upgrade.py                 # NEW: US2 BM25/word-boundary/NFC/delta-dispatch/glossary tests
    ├── answer/
    │   └── test_rag_repair_and_budget.py                    # NEW: US3 repair, budget, resilience, prompt, cost, UX, follow-up tests
    └── ops/
        └── test_rag_concurrency_and_withdrawal_race.py      # NEW: US4 5-user concurrent load, mid-flight withdrawal, hooks, export tests

worker/
├── src/tasks/
│   ├── index_task.py                                        # EDIT: contextual text, content_sha256 delta skip, semaphore + fallback
│   └── eval_task.py                                         # EDIT: wire two-layer evaluation harness execution
└── tests/
    └── test_delta_indexing.py                               # NEW: US2 delta skip, batch fallback & eval_task tests

docs/
├── 02-architecture.md                                       # EDIT: document upgraded RAG core, ports, migration, repair, telemetry
├── 04-setup-and-operations.md                               # EDIT: document eval harness, delta indexing, cost/repair env vars
├── rfp-compliance-matrix.md                                 # EDIT: update traceability evidence for RAG upgrade
└── README.md (repo root)                                    # EDIT: sync migration/port/RAG status
```

**Structure Decision**: Preserve the exact 6 Bounded Contexts (`identity`, `policy`, `knowledge`, `answer`, `collaboration`, `audit`) + `ai_gateway` + `shared/` modular monolith structure enforced by `.github/workflows/ci.yml`. No new top-level modules or external packages are introduced.

## Complexity Tracking

No Constitution violations require exceptions. All upgrades fit inside existing Bounded Contexts with typed ports and zero new third-party dependencies.
