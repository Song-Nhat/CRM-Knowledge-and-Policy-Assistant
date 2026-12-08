# Feature Specification: Live API Hardening, Critical-Field Prompt Deduplication & Observability

**Feature Branch**: `004-live-api-hardening-and-bugfixes`

**Created**: 2026-12-08

**Status**: Approved (Derived from Live Postman Verification & Server Log Analysis)

**Input**: User description: "Dùng postman kiểm thử, đọc log, lập kế hoạch sửa, phát triển theo quy trình GitHub Spec-Kit (SDD)"

## Context & Observed Live Defects

Live Postman verification against the running backend service and full server log inspection (both degraded-dependency fault mode and full 11-document G1 seeded corpus mode) surfaced five concrete operational defects:

1. **Duplicate & unbounded critical-field prompt overflow (`OPS 08`)**: When multiple policy versions share a document version, critical fields are duplicated and injected unbounded (75 entries observed across a 40-field corpus) into the generation prompt, exhausting the 6,000-token input budget before even one policy passage can fit and forcing live policy questions into `HOLD (OPS_08_TOKEN_BUDGET_EXCEEDED)` with zero generation calls.
2. **Missing security headers & unstructured 500 on authoritative store outage (`SEC 06`, `INV-02`)**: When the authoritative database is unreachable, unhandled connection errors bypass security-header injection and return raw plain-text `500 Internal Server Error` without `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, or `Cache-Control: no-store`, instead of a fail-closed structured `503 Service Unavailable` response.
3. **Uptime probe crashes with 500 instead of failing closed (`OPS 06`)**: Low-level network connection errors from the database driver bypass the probe's exception handler, causing the uptime probe to crash with `500` instead of returning a fail-closed unavailable status (`503`) when no persistent counter store is reachable.
4. **Slow sequential dependency probes & absent structured request/error logs (`OPS 02`, `SEC 08`)**: Health and readiness probes check database and cache sequentially without fast bounded connection timeouts (~3.5s degraded latency), and live server logs omit request correlation IDs and structured request/error summaries needed for incident diagnosis.
5. **Missing cost & telemetry fields on Admin/Audit inspection APIs (`OPS 06`, `SEC 08`)**: Monthly cost meter summaries omit total estimated VND cost despite per-package VND costs being persisted, and restricted audit log listings omit recorded metadata (prompt version, repair flag, dropped passage count, cost).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Live Policy Q&A Succeeds Without Duplicate Critical-Field Budget Overflow (Priority: P1)

A sales or support staff member asks a standard Vietnamese CRM policy question (for example, standard quotation validity or a follow-up question) against the live curated corpus. The assistant deduplicates applicable policy versions and critical fields, bounds the prompt's critical-field set cleanly to the most relevant entries within display and token limits, calls the grounded generation step within the 6,000-token ceiling, and returns a verified answer package with citations instead of falsely halting due to duplicated metadata.

**Why this priority**: This is a P0 live-path blocker — without deduplication and bounding, normal policy questions against the real G1 corpus fail closed with `OPS_08_TOKEN_BUDGET_EXCEEDED` and never reach grounded answer generation.

**Independent Test**: Submit a standard policy question and follow-up question against the full 11-document / 40-critical-field G1 corpus via Postman and automated tests; verify critical fields are deduplicated by identifier, bounded to at most 8 relevant items before prompt assembly, and the request completes grounded generation without false token-budget exhaustion.

**Acceptance Scenarios**:

1. **Given** multiple policy versions reference the same document version in the curated store, **When** applicability candidates and critical fields are resolved for a question, **Then** applicable version identifiers and critical fields are strictly deduplicated (each critical field appears at most once).
2. **Given** more than 8 critical fields exist across retrieved document versions, **When** the prompt context is assembled for grounded generation, **Then** only the bounded relevant critical fields (at most 8, prioritized by retrieved passages and scope match) are sent to generation while preserving deterministic rendering and explicit cap disclosure.
3. **Given** a staff user asks a clear, in-scope quotation validity question against the full G1 corpus with a configured generation provider, **When** the request runs end to end, **Then** the assistant invokes generation within the 6,000-token ceiling and returns a verified `answered` or `answered_with_conditions` package (never false `OPS_08_TOKEN_BUDGET_EXCEEDED`).

---

### User Story 2 - Fail-Closed Availability, Universal Security Headers & Safe Uptime Probing (Priority: P1)

When the authoritative database or cache experiences an outage, every HTTP response — including service-unavailable and unexpected error responses — retains mandatory security headers (`SEC 06`) and returns a structured, non-leaking JSON error payload (`503 AUTHORITY_UNAVAILABLE` for database outage), while the uptime probe catches driver-level network errors cleanly instead of crashing with an unhandled `500`.

**Why this priority**: Directly enforces `INV-02` (fail-closed authority) and `SEC 06` (hardened HTTP security headers on every response) verified by live Postman fault-injection testing.

**Independent Test**: Run Postman against the live server with the database offline; verify zero raw plain-text `500 Internal Server Error` responses on DB outage, 100% presence of security headers across all responses (including `503` and `500`), structured JSON error bodies, and clean fail-closed `503` on the uptime probe.

**Acceptance Scenarios**:

1. **Given** the authoritative database is unreachable, **When** any authenticated database-backed endpoint or the uptime probe is called, **Then** the service returns HTTP `503` with a structured JSON `AUTHORITY_UNAVAILABLE` error payload and zero raw stack traces in the response body.
2. **Given** any endpoint returns a `4xx`, `503`, or unexpected `500` error response, **When** the client inspects HTTP headers, **Then** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and (for `/api/*`) `Cache-Control: no-store` are always present.
3. **Given** the database driver raises a network-level connection refusal or timeout during an uptime probe, **When** Redis is healthy, **Then** the probe reports `components.database = false` and `healthy = false` with HTTP `200`; when both Redis and database are unavailable, it fails closed with HTTP `503` (`AUTHORITY_UNAVAILABLE`).

---

### User Story 3 - Concurrent Dependency Probing & Structured PII-Free Request Logging (Priority: P2)

Operators and engineers diagnosing live Postman runs or production incidents see a unique request correlation header (`X-Request-ID`) on every response and a single structured, PII-free log line per request (method, path, status, latency, error code), while health/readiness probes check database and cache concurrently with bounded timeouts so degraded health checks finish quickly instead of blocking probes.

**Why this priority**: Eliminates blind spots observed during live log analysis and prevents sequential probe timeouts from failing liveness/readiness checks under partial outages.

**Independent Test**: Call `/health`, `/ready`, and API routes under both healthy and degraded states; verify `X-Request-ID` header presence, structured single-line server log entries containing request ID and latency with zero raw secrets/PII, and concurrent health/readiness probe latency bounded below 2.5 seconds under degraded dependencies.

**Acceptance Scenarios**:

1. **Given** both database and cache are unreachable, **When** a client requests `/health` or `/ready`, **Then** both probes execute concurrently with bounded connection timeouts and complete significantly faster than sequential probing.
2. **Given** any HTTP request succeeds or fails, **When** an operator reads the application logs, **Then** each request produces a structured PII-free log entry containing `request_id`, HTTP method, path, status code, duration in milliseconds, and error code (when applicable), matching the response `X-Request-ID` header.

---

### User Story 4 - Complete Cost Meter & Audit Metadata Visibility + Reusable Postman Suite (Priority: P2)

Administrators and Privacy/Security Owners reviewing monthly usage and restricted audit logs can inspect aggregated estimated VND cost on the cost meter summary and non-sensitive pipeline metadata (prompt version, repair flag, dropped passages, cost) on audit entries, verified continuously through a Git-native, lint-clean Postman collection.

**Why this priority**: Closes the contract visibility gap caught directly by Postman (`GET /api/v1/audit/cost-meter`) and establishes a permanent, repeatable Postman verification suite alongside the codebase.

**Independent Test**: Run `postman collection lint`, `postman environment lint`, and `postman collection run` against the live seeded API; verify 100% collection assertions pass, `total_estimated_cost_vnd` reflects accumulated VND usage, and audit log items expose non-sensitive `metadata`.

**Acceptance Scenarios**:

1. **Given** one or more answer packages have recorded VND cost in the current month, **When** an Administrator or Policy Owner calls the monthly cost meter summary, **Then** the response includes `total_estimated_cost_vnd` equal to the monthly sum (defaulting to `0.0` when empty) alongside all existing fields.
2. **Given** audit events record non-sensitive pipeline metadata, **When** a Privacy/Security Owner or Administrator queries restricted audit logs, **Then** each returned entry exposes its non-sensitive `metadata` dictionary without breaking existing fields.
3. **Given** the repository's Postman v3 collection and local environment, **When** validated and executed against the live API, **Then** structural lint passes with zero errors/warnings and all functional, RBAC, Chinese Wall, and RAG contract assertions pass.

---

### Edge Cases

- What happens when a database outage occurs during a `POST /api/v1/answer` out-of-scope refusal or emergency-disable check? The service must fail closed cleanly with structured JSON `503` (or safe response) and full security headers, never plain-text `500`.
- What happens when a unit test supplies a 6-tuple mock row to monthly cost aggregation? Aggregation must remain backward-compatible and default `total_estimated_cost_vnd` to `0.0` when the 7th column is absent.
- What happens when a client supplies an `X-Request-ID` header containing control characters or excessive length? The server must sanitize or replace it with a safe generated UUID before echoing or logging to prevent log injection.
- What happens when a non-PostgreSQL local database URL (such as SQLite) is configured in local development/testing? Database engine initialization must avoid passing PostgreSQL-only pool arguments so startup does not fail with `TypeError`.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST deduplicate applicability candidates by `(version_id, policy_id)` and deduplicate resolved critical fields by `field_id` before selection and prompt construction.
- **FR-002**: System MUST bound critical fields included in the LLM prompt envelope to the deterministic ceiling (`<= 8` relevant fields, prioritized by matching retrieved passage document versions and query relevance) while preserving explicit cap warnings in `AnswerPackage`.
- **FR-003**: System MUST apply mandatory `SEC 06` HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store` on `/api/*`, and `HSTS` in hardened environments) on **every** HTTP response, including `4xx`, `503`, and unhandled `500` error responses.
- **FR-004**: System MUST catch authoritative database connectivity/driver failures (`SQLAlchemyError`, `ConnectionRefusedError`, `OSError`, `TimeoutError`) and return a structured JSON HTTP `503` response (`{"error_code": "AUTHORITY_UNAVAILABLE", "detail": ...}`) rather than plain-text `500`.
- **FR-005**: System MUST catch `(SQLAlchemyError, OSError, TimeoutError)` in the `OPS 06` uptime probe database check and database counter fallback, and skip redundant database counter queries when the database probe already failed.
- **FR-006**: System MUST execute `/health` and `/ready` dependency probes concurrently with bounded connection timeouts and support dialect-safe engine creation for non-PostgreSQL local test URLs.
- **FR-007**: System MUST attach a sanitized `X-Request-ID` correlation header to every response and emit one structured, PII-free log record per HTTP request including method, path, status code, duration in milliseconds, and error code when present.
- **FR-008**: System MUST expose additive `total_estimated_cost_vnd` on monthly cost meter responses and additive `metadata` on restricted audit log responses without breaking any existing fields or frozen `AnswerPackage` JSON schema.

### Key Entities

- **CostMeterSummary**: Monthly operational quota and cost aggregation extended with `total_estimated_cost_vnd` (`>= 0.0`).
- **AuditLogEntry**: Restricted audit trail item extended with non-sensitive `metadata` map (`prompt_version`, `repair_attempted`, `dropped_passage_ids`, `guidance_length_status`, `estimated_cost_vnd`).
- **ErrorEnvelope**: Structured JSON error response (`error_code`, `detail`, optional `request_id`) returned consistently on domain, authority-unavailable (`503`), and unexpected (`500`) errors.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Standard in-scope policy questions and follow-ups against the full 11-document / 40-critical-field G1 corpus complete grounded generation with **0%** false `OPS_08_TOKEN_BUDGET_EXCEEDED` failures and `<= 8` deduplicated critical fields in the prompt envelope.
- **SC-002**: **100%** of HTTP responses during live fault-injection testing (database offline) include all mandatory `SEC 06` security headers and return structured JSON (`503 AUTHORITY_UNAVAILABLE`) with **0** plain-text `500` responses.
- **SC-003**: Degraded `/health` and `/ready` dependency probes complete in **<= 2.5 seconds** (down from 3.5s sequential probing).
- **SC-004**: **100%** of live HTTP requests emit a correlated `X-Request-ID` header and structured PII-free server log line.
- **SC-005**: `postman collection lint` and `postman environment lint` pass with **0 errors and 0 warnings**, and **100%** of applicable assertions in the live Postman collection pass against the G1-seeded server (including real grounded LLM generation, cost meter `total_estimated_cost_vnd`, and audit metadata).

## Assumptions

- Base Scope boundaries remain unchanged (`ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`, `LLM_ALLOW_TRAINING = False`, `AnswerPackage` JSON contract strictly frozen).
- Existing 6 Bounded Contexts + `ai_gateway` modular monolith boundaries remain intact; no new top-level modules or external packages are added.
- Live PostgreSQL 16 + Redis container execution depends on Docker Desktop being started interactively by the host user; automated verification covers both degraded-PostgreSQL fault mode, full G1-seeded live FastAPI + real Groq LLM Postman verification, and full pytest/ruff/mypy/boundary gates.
