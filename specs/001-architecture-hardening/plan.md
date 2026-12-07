# Implementation Plan: Architecture Hardening & Boundary Cleanup

**Branch**: `feat/g2-architecture-hardening-and-docs` (spec dir: `specs/001-architecture-hardening`) | **Date**: 2026-12-08 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-architecture-hardening/spec.md`

## Summary

Eliminate the highest-signal architectural gaps identified in the CKPA `v0.3.6-g2-rc` architecture evaluation while preserving full Base Scope (`M`) compliance, `INV-01..INV-06` invariants, and Gate G2/G3 stability:
1. Decouple the bidirectional `knowledge ↔ answer` cycle via a new `AnswerStalePort` in `shared/contracts.py` and move shared Vietnamese CRM glossaries + `ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS` into `shared/`.
2. Fix the `RetrievalPort.search_hybrid` contract leak (`db`, `query_embedding`) and remove the concrete `isinstance(..., RetrievalService)` check from `AnswerService`.
3. Close the degraded withdrawal `INV-06` edge case by incrementing `ckpa:retrieval_cache:epoch` in `AdminService._direct_redis_purge_fallback`.
4. Wire bounded-timeout, opt-in fail-safe runtime query embedding (`ai_gateway/embeddings.py`) into `AnswerService` and `retrieval/router.py`, accompanied by a reversible PostgreSQL-dialect-guarded Alembic migration (`20261208_01`) for `unaccent`, `pg_trgm`, GIN trigram indexes, and pgvector HNSW index.
5. Move stateful DB validation logic out of `validation/router.py` into `ValidationService.verify_stored_answer_state`, mark `SelectionRequest.gate_decision` deprecated/ignored for `INV-01` clarity, and sync `README.md` + `docs/`.

## Technical Context

**Language/Version**: Python 3.12+ (Backend & Worker)
**Primary Dependencies**: FastAPI, SQLAlchemy 2.0 (async), Pydantic v2, Alembic, pgvector, Redis, Celery 5.4+, httpx
**Storage**: PostgreSQL 16 (`pgvector`, `unaccent`, `pg_trgm`) + Redis 7 (cache, tombstones, epoch, sessions)
**Testing**: `pytest`, `ruff`, `mypy`, `compileall`, CSV & doc-link checks
**Target Platform**: Linux Docker containers (`docker-compose.yml` / `docker-compose.prod.yml`) & Windows dev environment
**Project Type**: Web service Modular Monolith (6 Bounded Contexts + `ai_gateway`, 5 layers, 13 `/api/v1/*` route groups)
**Performance Goals**: Preserve `OPS 02` proposed target `p95 <= 25s` (embedding lookup strictly bounded `<= 3.0s` and `0ms` when disabled); `OPS 05` cache purge `<= 300s`
**Constraints**: Zero breaking API changes, `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`, `LLM_ALLOW_TRAINING = False`, zero PII / Chinese Wall preserved, dialect-safe migrations
**Scale/Scope**: Base Scope Pilot (`<= 30` documents, `<= 300` passages, `<= 50` critical fields, `<= 20` named users, `<= 5` concurrent sessions)

## Constitution Check

*GATE: Evaluated before Phase 0 research and re-checked after Phase 1 design.*

| Principle | Pre-Design Status | Post-Design Status | Verification Evidence |
|---|---|---|---|
| **I. Policy Control Outside Prompt (INV-01)** | PASS | PASS | `SelectionRequest.gate_decision` remains ignored server-side; runtime `query_embedding` only ranks after RBAC/scope/lifecycle pre-filtering. |
| **II. Fail-Closed & No Streaming (INV-02/03)** | PASS | PASS | `ENABLE_ANSWER_STREAMING` untouched (`False`); embedding failures safely fall back to lexical+trigram; `ValidationService` retains all fail-closed checks. |
| **III. Deterministic Critical Fields & Untrusted Isolation (INV-04/05)** | PASS | PASS | Critical fields and XML/PII/injection guards untouched; runtime embedding uses normalized query only and enforces finite dimension validation. |
| **IV. Atomic Withdrawal & BC Hygiene (INV-06)** | PASS | PASS | Direct fallback withdrawal now increments `ckpa:retrieval_cache:epoch`; `knowledge -> answer` cycle eliminated; `validation/router.py` thinned to adapter. |
| **V. Base Scope, Chinese Wall & Minimal Change** | PASS | PASS | `ENABLE_O1_CONTEXT_IMPORT = False` preserved; zero God-file churn, zero RLS/Outbox scope creep, zero sealed/PII data touched; docs & `README.md` synced. |

## Project Structure

### Documentation (this feature)

```text
specs/001-architecture-hardening/
├── spec.md              # Feature specification (/speckit-specify)
├── checklists/
│   └── requirements.md  # Spec quality checklist
├── plan.md              # This file (/speckit-plan)
├── research.md          # Phase 0 architecture decisions
├── data-model.md        # Phase 1 entities, fields, constraints
├── quickstart.md        # Phase 1 validation guide
├── contracts/
│   └── ports-and-apis.md # Phase 1 port and HTTP contract specs
└── tasks.md             # Phase 2 executable task list (/speckit-tasks)
```

### Source Code (repository root — touched paths only)

```text
backend/
├── migrations/versions/
│   └── 20261208_01_retrieval_extensions_and_indexes.py   # NEW: unaccent, pg_trgm, GIN, HNSW
├── src/
│   ├── config.py                                          # EDIT: EMBEDDING_RUNTIME_* bounded settings
│   ├── ai_gateway/
│   │   └── embeddings.py                                  # NEW: fail-safe embed_query_safe helper
│   ├── shared/
│   │   ├── constants.py                                   # NEW: ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS
│   │   ├── vn_glossary.py                                 # NEW: canonical VN 01 CRM dictionaries
│   │   └── contracts.py                                   # EDIT: AnswerStalePort + RetrievalPort.search_hybrid
│   └── modules/
│       ├── answer/
│       │   ├── stale.py                                   # NEW: AnswerStaleService implementing AnswerStalePort
│       │   ├── models.py                                  # EDIT: register default AnswerStalePort cleanly
│       │   ├── service.py                                 # EDIT: remove isinstance hack + wire optional query_embedding
│       │   └── validation/
│       │       ├── service.py                             # EDIT: verify_stored_answer_state
│       │       └── router.py                              # EDIT: thin adapter (<40 LOC, 0 SQLAlchemy)
│       ├── knowledge/
│       │   ├── change_impact.py                           # EDIT: use AnswerStalePort + shared constant
│       │   └── retrieval/
│       │       ├── models.py                              # EDIT: re-export from shared.vn_glossary
│       │       ├── service.py                             # EDIT: import from shared.vn_glossary
│       │       └── router.py                              # EDIT: wire optional query_embedding
│       └── policy/
│           ├── admin/service.py                           # EDIT: bump ckpa:retrieval_cache:epoch in fallback
│           └── selection/
│               ├── service.py                             # EDIT: import from shared.vn_glossary
│               └── router.py                              # EDIT: mark gate_decision deprecated/ignored
└── tests/
    └── core/
        └── test_architecture_hardening.py                 # NEW: regression & boundary contract tests

README.md                                                  # EDIT: sync 25 ORM tables, 8 migrations, prod overlay
docs/
├── 02-architecture.md                                     # EDIT: update coupling table & resolved gaps
├── 03-database-and-contracts.md                           # EDIT: sync 8 migrations, GIN/HNSW, ports
├── 04-setup-and-operations.md                             # EDIT: sync runtime embedding & fallback epoch
└── rfp-compliance-matrix.md                               # EDIT: sync migration & hardening status
```

**Structure Decision**: Preserve the existing FastAPI Modular Monolith (`6 Bounded Contexts + ai_gateway`, `shared/` layer, `migrations/versions/`, `tests/core/`) without introducing any new top-level packages or architectural layers.

## Complexity Tracking

No Constitution violations — table intentionally empty.
