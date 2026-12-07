<!--
Sync Impact Report
- Version change: initial -> 1.0.0
- Modified principles: none (initial ratification)
- Added sections: Core Principles (I-V), Technical & Compliance Constraints, Development Workflow & Quality Gates, Governance
- Removed sections: none
- Follow-up TODOs: none
-->
# SongNhat CRM Knowledge & Policy Assistant (CKPA) Constitution

## Core Principles

### I. Policy Control Outside Prompt (INV-01 — NON-NEGOTIABLE)

All access control (RBAC & audience filtering), `7+2` policy lifecycle enforcement, `governing_date` resolution in `Asia/Ho_Chi_Minh`, 6-dimension scope matching, conflict detection (`DAT 05`), and `critical_fields` threshold lookup MUST execute in deterministic Python and SQL code outside the LLM prompt. Client-supplied policy gate decisions MUST NEVER be trusted over HTTP boundaries.

### II. Fail-Closed Authority & Zero Pre-Verification Streaming (INV-02 & INV-03 — NON-NEGOTIABLE)

Whenever identity, permissions, authoritative database state, monthly package/LLM quota, or LLM Gateway health is missing or degraded, the system MUST stop safely (`HOLD`) and direct the user to manual lookup or Owner Referral without guessing from model memory. `ENABLE_ANSWER_STREAMING` MUST remain `False`; an `AnswerPackage` MUST only be returned after Layer 5 (`ValidationGate`) verifies live citations, permissions, and withdrawal state.

### III. Deterministic Critical Output & Untrusted Data Isolation (INV-04 & INV-05 — NON-NEGOTIABLE)

`critical_fields` MUST be fetched directly from authoritative database records and rendered deterministically without alteration by LLM prose. Untrusted inputs (user queries, retrieved policy chunks, optional context) MUST pass XML isolation, Prompt Injection screening (`CKPA-97`), and PII filtering (`SEC 02`); free-form web search, arbitrary tool execution, and training on customer data (`LLM_ALLOW_TRAINING = False`) are strictly prohibited.

### IV. Atomic Authoritative Withdrawal & Bounded Context Hygiene (INV-06)

Immediate withdrawal (`withdrawn`) MUST commit authoritative state changes and mark cited answers `is_stale = True` before acknowledging the caller, block mid-flight generation at Layer 5, write withdrawal tombstones, bump the distributed retrieval cache epoch, and purge Redis caches within `<= 300s`. Modules MUST respect the **6 Bounded Contexts + `ai_gateway`** modular monolith boundaries: circular cross-context ORM imports are prohibited, HTTP routers MUST stay thin adapters over domain services, and inter-context dependencies MUST go through typed Ports in `backend/src/shared/contracts.py` or shared pure constants/glossaries in `backend/src/shared/`.

### V. Base Scope Discipline, Chinese Wall & Minimal Change (RFP M vs O/O1)

Only Base Scope Mandatory (`M`) functionality MUST be enabled in `main-app-repo`; `ENABLE_O1_CONTEXT_IMPORT` MUST remain `False` by default, and RFP distinctions between Mandatory (`M`), Optional (`O`/`O1`), Proposed acceptance targets, and Common Bid Assumptions MUST be preserved accurately. The Chinese Wall (RFP Sections 8 & 11) is absolute: `0%` real customer PII and zero sealed evaluation assets (`100 Sealed`, `80 Challenges`) may enter `main-app-repo`. Implementations MUST prefer the smallest complete, testable diff that preserves existing contracts and passing security/compliance tests.

## Technical & Compliance Constraints

- **Runtime Stack**: FastAPI (Python 3.12+, Modular Monolith 6 Bounded Contexts + `ai_gateway`, 5 layers, 13 `/api/v1/*` route groups, 6+ Ports in `backend/src/shared/contracts.py`), Next.js 14 + TypeScript 5 (`frontend/src/app/`), PostgreSQL 16 (`pgvector` + `unaccent` + `pg_trgm`), Redis 7, Celery 5.4+ (`worker/src/tasks/`), Nginx.
- **Timezone & Vietnamese Support**: All effective dates, scheduled activations, audit timestamps, and support-hour windows (`08:00-17:00`) MUST use `Asia/Ho_Chi_Minh`. Vietnamese query normalization MUST preserve approved negation terms (`ANS 02`, `ANS 07`, `VN 01`).
- **Database Evolution**: Every schema, extension, or index change MUST be shipped via reversible, idempotent Alembic migrations (`upgrade()` + `downgrade()`) that remain safe across PostgreSQL 16 production environments and non-PostgreSQL unit test fixtures.
- **Staging/Production Isolation (`SEC 06`)**: Production security headers, fail-closed Redis caching in `staging`/`production`, and Docker Compose prod hardening assertions MUST remain intact.

## Development Workflow & Quality Gates

- **Spec-Driven Delivery**: Multi-file architecture or feature changes MUST follow GitHub Spec-Kit (`constitution -> specify -> plan -> tasks -> analyze -> implement -> converge`) with traceable requirements and tasks.
- **Verification Before Completion**: Every code change MUST pass targeted unit/contract/regression tests, full `pytest` suite (or affected suites + architecture/security contracts), `ruff`, `mypy`, worker syntax/tests, documentation link validation, and Chinese Wall guard checks before completion.
- **Documentation Parity**: Architecture, database/contract, operations, compliance matrix, and root `README.md` documentation MUST be updated in the same delivery whenever module boundaries, ports, migrations, or runtime behaviors change.

## Governance

This Constitution supersedes ad-hoc implementation shortcuts and MUST be checked at planning (`plan.md`), analysis (`speckit-analyze`), and convergence (`speckit-converge`). Amendments require an explicit update to `.specify/memory/constitution.md` following semantic versioning: MAJOR for removing or redefining a non-negotiable invariant, MINOR for adding a principle or material constraint, and PATCH for wording clarifications. Any exception to Bounded Context hygiene or test coverage MUST be explicitly justified and documented.

**Version**: 1.0.0 | **Ratified**: 2026-12-08 | **Last Amended**: 2026-12-08
