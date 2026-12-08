# Implementation Plan: Live API Hardening, Critical-Field Prompt Deduplication & Observability

**Branch**: `004-live-api-hardening-and-bugfixes` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/004-live-api-hardening-and-bugfixes/spec.md`

## Summary

Resolve five production defects uncovered by live Postman v3 API testing and Uvicorn server log analysis:
1. Deduplicate and bound `critical_fields` (`<= 8` relevant fields) prior to LLM prompt envelope assembly (`SelectionService` + `AnswerOrchestratorService`), eliminating false `OPS_08_TOKEN_BUDGET_EXCEEDED` holds on live G1 queries.
2. Guarantee universal `SEC 06` HTTP security headers, sanitized `X-Request-ID` correlation, structured PII-free request/error logging, and fail-closed JSON `503 AUTHORITY_UNAVAILABLE` handling for database connectivity failures (`backend/src/main.py`, `backend/src/db.py`).
3. Fix `asyncpg` bare `ConnectionRefusedError`/`OSError`/`TimeoutError` crashes in `AdminService.run_ops06_uptime_probe()` and run `/health` & `/ready` dependency probes concurrently with bounded timeouts.
4. Expose additive `total_estimated_cost_vnd` on `GET /api/v1/audit/cost-meter` and `metadata` on `GET /api/v1/audit/logs`.
5. Keep the Git-native Postman v3 collection (`postman/collections/ckpa-api/`) and environment (`postman/environments/local-dev.environment.yaml`) lint-clean and verified end-to-end against both fault-injection and full G1-seeded live API runs.

## Technical Context

**Language/Version**: Python 3.12+ (FastAPI, SQLAlchemy 2.0 async, Pydantic v2)
**Primary Dependencies**: Existing repo dependencies only (`fastapi`, `sqlalchemy`, `asyncpg`, `redis`, `httpx`, `pytest`, `ruff`, `mypy`) + Postman CLI `1.97.2` (external test runner)
**Storage**: PostgreSQL 16 (`pgvector` + `pg_trgm`) primary, SQLite unit/local-smoke compatibility (dialect-safe engine kwargs)
**Testing**: `pytest` (targeted + regression suites), `postman collection lint`, `postman environment lint`, `postman collection run` against live Uvicorn server (fault mode + G1-seeded live LLM mode)
**Target Platform**: Windows/Linux containerized Modular Monolith (6 Bounded Contexts + `ai_gateway`)
**Project Type**: Backend HTTP API + Git-native Postman v3 verification suite
**Performance Goals**: Degraded `/health` and `/ready` `<= 2.5s`; live grounded `/api/v1/answer` within `p95 <= 25s` and `<= 6,000` input tokens
**Constraints**: Zero changes to frozen `AnswerPackage` JSON schema (`extra="forbid"`), zero new dependencies, zero new top-level modules, `ENABLE_O1_CONTEXT_IMPORT=False`, `ENABLE_ANSWER_STREAMING=False`, `LLM_ALLOW_TRAINING=False`, zero PII in logs
**Scale/Scope**: Base Scope (`<= 30` docs, `<= 300` passages, `<= 50` critical fields, `<= 20` users / `<= 5` concurrent)

## Constitution Check

*GATE: Evaluated before and after design against `.specify/memory/constitution.md` (v1.0.0).*

- **Principle I (INV-01 — Policy Control Outside Prompt)**: PASS — Critical-field deduplication and deterministic bounding (`<= 8`) execute strictly in Python outside the prompt; client inputs remain untrusted.
- **Principle II (INV-02 & INV-03 — Fail-Closed Authority & No Streaming)**: PASS — Authoritative DB outages fail closed with structured JSON `503 AUTHORITY_UNAVAILABLE` instead of leaking 500s; `ENABLE_ANSWER_STREAMING` stays `False`.
- **Principle III (INV-04 & INV-05 — Deterministic Critical Output & Untrusted Data Isolation)**: PASS — Critical fields remain authoritative DB-fetched items rendered deterministically; `X-Request-ID` is sanitized against log injection and logs contain zero PII/secrets.
- **Principle IV (INV-06 — Bounded Context Hygiene)**: PASS — All edits remain strictly inside existing modules (`policy/selection`, `policy/admin`, `answer`, `audit`, `main.py`, `db.py`); zero circular imports or router bloat.
- **Principle V (Base Scope Discipline, Chinese Wall & Minimal Change)**: PASS — Smallest surgical diff, zero O1/O2 drift, zero sealed data touched, zero extra dependencies.

## Project Structure

### Documentation (this feature)

```text
specs/004-live-api-hardening-and-bugfixes/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── checklists/
│   └── requirements.md
├── contracts/
│   └── live-api-hardening-contracts.md
└── tasks.md
```

### Source Code & Postman Assets Touched

```text
backend/src/
├── db.py                                       # Dialect-safe pool_size & asyncpg connect timeout
├── main.py                                     # Universal SEC 06 headers, JSON 503/500 guard, X-Request-ID, structured request logs, concurrent /health & /ready
└── modules/
    ├── answer/
    │   └── service.py                          # Deduplicate & bound critical_fields (<= 8 relevant) before prompt envelope
    ├── audit/
    │   ├── schemas.py                          # Additive total_estimated_cost_vnd & AuditLogResponse.metadata
    │   └── service.py                          # Sum estimated_cost_vnd & populate AuditLogResponse.metadata
    └── policy/
        ├── admin/
        │   └── service.py                      # Catch (SQLAlchemyError, OSError, TimeoutError) in OPS 06 uptime probe & skip redundant DB fallback when db_ok=False
        └── selection/
            └── service.py                      # Deduplicate version_ids & field_id in lookup_critical_fields()

backend/tests/
└── core/
    └── test_live_api_hardening.py              # Targeted unit/ASGI regression tests for FR-001..FR-008

postman/
├── collections/ckpa-api/                       # Git-native Postman v3 API verification suite
└── environments/local-dev.environment.yaml     # Local dev environment (no committed secrets)
```

## Complexity Tracking

No Constitution violations or extra abstractions introduced.
