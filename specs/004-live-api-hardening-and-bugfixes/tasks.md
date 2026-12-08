---

description: "Executable task list for Live API Hardening, Critical-Field Prompt Deduplication & Observability"
---

# Tasks: Live API Hardening, Critical-Field Prompt Deduplication & Observability

**Input**: Design documents from `specs/004-live-api-hardening-and-bugfixes/`
**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/live-api-hardening-contracts.md`, `quickstart.md`

**Tests**: Included per Constitution Verification Before Completion gate and live Postman validation requirements.

**Organization**: Grouped by Foundational and User Story (`US1`–`US4`) for independent delivery and verification.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Parallelizable across disjoint files
- **[Story]**: Maps directly to user stories in `spec.md` (`[US1]`–`[US4]`)
- Every constrained entity/field cites `data-model.md` explicitly.

---

## Phase 1: Foundational Prerequisites

**Purpose**: Ensure database engine configuration is dialect-safe and fails fast on unreachable PostgreSQL hosts.

- [X] T001 Make `create_async_engine` dialect-safe (omit `pool_size` for SQLite URLs) and configure `connect_args={"timeout": 2}` for `postgresql+asyncpg` in `backend/src/db.py`

**Checkpoint**: Database engine initializes cleanly across PostgreSQL and local SQLite test URLs with bounded connect timeout.

---

## Phase 2: User Story 1 - Live Policy Q&A Without Duplicate Critical-Field Budget Overflow (Priority: P1) 🎯 MVP

**Goal**: Deduplicate applicable version lookups and critical fields (`data-model.md` `CriticalFieldItem.field_id`) and bound prompt-envelope critical fields to `<= 8` prioritized relevant items so live G1 queries succeed within the 6,000-token `OPS 08` ceiling.

**Independent Test**: Run targeted deduplication/prompt-budget unit tests and live Postman `POST /api/v1/answer` + `/follow-up` against full 11-doc G1 corpus; verify 0 false `OPS_08_TOKEN_BUDGET_EXCEEDED` holds and `<= 8` unique critical fields in the prompt envelope.

- [X] T002 [P] [US1] Deduplicate `request.version_ids` and track unique `CriticalFieldItem.field_id` (`data-model.md` `CriticalFieldItem.field_id`) in `SelectionService.lookup_critical_fields()` in `backend/src/modules/policy/selection/service.py`
- [X] T003 [US1] Deduplicate `effective_critical_fields` by `CriticalFieldItem.field_id` (`data-model.md`), prioritize by retrieved passage `document_version_id` and query keyword overlap, and pass bounded `<= 8` prompt critical fields into `build_untrusted_prompt_envelope()` and `LLMGenerationRequest` while preserving full `critical_field_cap_warning` in `backend/src/modules/answer/service.py`

**Checkpoint**: Live G1 Q&A and follow-ups complete grounded generation without duplicate critical-field overflow.

---

## Phase 3: User Story 2 - Fail-Closed Availability, Universal Security Headers & Safe Uptime Probing (Priority: P1)

**Goal**: Ensure every HTTP response (including `4xx`, `503`, and unexpected `500`) carries `SEC 06` security headers and structured `ErrorEnvelope` (`data-model.md` `ErrorEnvelope.error_code`, `ErrorEnvelope.detail`, `ErrorEnvelope.request_id`), and fix `asyncpg` `ConnectionRefusedError` crashes in `AdminService.run_ops06_uptime_probe()`.

**Independent Test**: Run live Postman fault-injection test (DB offline) and unit tests; confirm zero plain-text 500s on DB outage, 100% security headers across all statuses, and fail-closed `503 AUTHORITY_UNAVAILABLE` on `/api/v1/admin/uptime-probe`.

- [X] T004 [P] [US2] Catch `(SQLAlchemyError, OSError, TimeoutError)` in `run_ops06_uptime_probe()` and `_read_database_uptime_counts()`, short-circuit DB counter fallback with `AuthorityUnavailable` when `db_ok` is already `False`, and tighten Redis uptime connect timeout to `0.5s` in `backend/src/modules/policy/admin/service.py`
- [X] T005 [US2] Refactor HTTP security middleware and exception handlers to guarantee `SEC 06` headers on every response (including `503` and unhandled `500`), map `(SQLAlchemyError, ConnectionRefusedError)` to structured JSON `503` `ErrorEnvelope` (`data-model.md` `ErrorEnvelope.error_code`, `ErrorEnvelope.detail`, `ErrorEnvelope.request_id`), and map unexpected errors to non-leaking JSON `500` in `backend/src/main.py`

**Checkpoint**: Fault-injection testing yields 0 plain-text 500s and 100% `SEC 06` header compliance.

---

## Phase 4: User Story 3 - Concurrent Dependency Probing & Structured PII-Free Request Logging (Priority: P2)

**Goal**: Run `/health` and `/ready` dependency probes concurrently with bounded timeouts and emit sanitized `X-Request-ID` headers (`data-model.md` `ErrorEnvelope.request_id`) plus structured single-line PII-free request logs.

**Independent Test**: Call `/health`, `/ready`, and API routes under degraded dependencies; confirm latency `<= 2.5s`, sanitized `X-Request-ID` echoed on every response, and structured `http_request` entries in server logs.

- [X] T006 [US3] Run database and Redis health checks concurrently via `asyncio.gather()` with bounded `1.0s`/`0.5s` timeouts, add `X-Request-ID` sanitization (`^[A-Za-z0-9._-]{1,64}$`), and emit one structured PII-free `http_request` log line (`request_id`, `method`, `path`, `status`, `duration_ms`, `error_code`) per request in `backend/src/main.py`

**Checkpoint**: Degraded health probes complete within `<= 2.5s` and every HTTP request has a correlated log entry.

---

## Phase 5: User Story 4 - Complete Cost Meter & Audit Metadata Visibility + Reusable Postman Suite (Priority: P2)

**Goal**: Expose additive `total_estimated_cost_vnd` and `metadata` on audit endpoints and align the Git-native Postman v3 suite to assert grounded answers, VND cost, `X-Request-ID`, and security headers end-to-end.

**Independent Test**: Run `postman collection lint`, `postman environment lint`, and `postman collection run` against the live G1-seeded server; verify 100% pass on applicable assertions.

- [X] T007 [P] [US4] Add `CostMeterSummaryResponse.total_estimated_cost_vnd` (`data-model.md`, default `0.0`, `ge=0.0`) and `AuditLogResponse.metadata` (`data-model.md`, default `{}`) in `backend/src/modules/audit/schemas.py`
- [X] T008 [US4] Aggregate `UsageCostMeter.estimated_cost_vnd` in `summarize_month_usage()` (backward-compatible with 6-tuple mocks) and populate `AuditLogResponse.metadata` from `AuditLog.metadata_json` in `list_audit_logs()` in `backend/src/modules/audit/service.py`
- [X] T009 [P] [US4] Update Postman v3 collection assertions (`X-Request-ID` check in `.resources/definition.yaml`, live grounded status check in `04-answer-rag/01-answer-ask.request.yaml`, `total_estimated_cost_vnd` check in `05-governance-eval-ops/08-audit-cost-meter.request.yaml`, `metadata` check in `05-governance-eval-ops/09-audit-logs-admin.request.yaml`) and lint via Postman CLI in `postman/collections/ckpa-api/`

**Checkpoint**: Audit endpoints expose complete cost/telemetry fields and Postman v3 suite lints cleanly with 0 errors/warnings.

---

## Phase 6: Automated Regression Tests, Live Postman Re-Verification & Quality Gates

**Purpose**: Lock every fix with automated pytest coverage and prove all fixes live with Postman + log inspection + static/boundary gates.

- [X] T010 [P] Add unit and ASGI regression tests covering critical-field deduplication/bounding, universal `SEC 06` headers on `503`/`500`, `ConnectionRefusedError` -> `503` mapping, `X-Request-ID` sanitization & structured request logging, `asyncpg` uptime probe handling, and `total_estimated_cost_vnd`/`metadata` responses in `backend/tests/core/test_live_api_hardening.py`
- [X] T011 Run `ruff check .`, `mypy src`, `compileall -q src`, `postman collection lint`, `postman environment lint`, and pytest suites (`test_live_api_hardening.py`, `test_uptime_probes.py`, `test_monthly_caps.py`, `test_rag_repair_and_budget.py`, `test_architecture_contracts.py`, `test_sec06_hardening.py`)
- [X] T012 Execute live Postman re-verification in both fault-injection mode (DB offline) and G1-seeded live LLM mode, inspect resulting server logs, verify zero unhandled 500s and grounded G1 answers, and mark all tasks complete

---

## Dependencies & Execution Order

- **Phase 1 (T001)** is standalone foundational DB engine hardening.
- **US1 (T002 → T003)** fixes the P0 live critical-field prompt overflow.
- **US2 (T004 [P], T005)** fixes fail-closed availability, uptime probe crash, and universal `SEC 06` headers.
- **US3 (T006)** builds directly on `backend/src/main.py` from `T005`.
- **US4 (T007 → T008, T009 [P])** exposes additive audit cost/metadata fields and updates Postman assertions.
- **Phase 6 (T010 → T011 → T012)** locks fixes with automated tests and proves live end-to-end verification via Postman + logs.

---

## Phase 7: Convergence

- [X] T013 CRITICAL: Update `README.md`, `docs/02-architecture.md`, `docs/04-setup-and-operations.md`, and `docs/rfp-compliance-matrix.md` to document universal `SEC 06` error headers, `X-Request-ID` structured logging, `503 AUTHORITY_UNAVAILABLE` DB outage handling, `total_estimated_cost_vnd` / `AuditLogResponse.metadata`, critical-field prompt deduplication, and the Git-native Postman v3 suite (`postman/collections/ckpa-api/`) per Constitution Documentation Parity (missing)
- [X] T014 Deduplicate `(version_id, policy_id)` applicability candidates and `field_id` critical fields in `PolicyService.load_gate_inputs_for_versions()` in `backend/src/modules/policy/service.py` per FR-001 (partial)
- [X] T015 Handle dual-stack network `OSError` (`errno` / `Multiple exceptions`) as `503 AUTHORITY_UNAVAILABLE` and propagate domain exception `error_code` (`request.state.error_code`) into structured `http_request` logs in `backend/src/main.py` per FR-004 and FR-007 (partial)
- [X] T016 Add regression tests covering `PolicyService.load_gate_inputs_for_versions()` deduplication, dual-stack network `OSError` -> `503`, and domain `error_code` structured request logging in `backend/tests/core/test_live_api_hardening.py` and re-run full verification gates (ruff, mypy, compileall, doc links, Postman lint & live suite, pytest) per SC-001..SC-005 (partial)
