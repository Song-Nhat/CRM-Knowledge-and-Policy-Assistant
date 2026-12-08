# Research & Root-Cause Evidence: Live API Hardening (`004`)

## Evidence Sources

- **Live Fault-Injection Run (Pass 1)**: Uvicorn on `127.0.0.1:8000` with PostgreSQL/Redis stopped; Postman CLI `1.97.2` ran 36 requests (`uvicorn_run2.stderr.log`: 12 unhandled `ConnectionRefusedError` ASGI tracebacks).
- **Live G1-Seeded + Real Groq LLM Run (Pass 2)**: Uvicorn on `127.0.0.1:8000` seeded with all 11 documents, 96 passages, and 40 critical fields from `data/g1/full/` and live `openai/gpt-oss-120b` via `.env`; Postman CLI ran 36 requests (81/84 assertions passed; DB audit inspection revealed 75 duplicated critical fields causing `OPS_08_TOKEN_BUDGET_EXCEEDED`).

## Root-Cause Decisions

### Decision 1: Deduplicate & Prioritize Critical Fields Before Prompt Envelope Construction
- **Root Cause**: `PolicyService.load_gate_inputs_for_versions()` creates one `ApplicabilityCandidate` per `PolicyVersion` using `version_id = pv.document_version_id`. When multiple `PolicyVersion` rows share `VER-001`, `SelectionService.lookup_critical_fields()` iterates duplicate `version_ids` and appends the same `CriticalFieldItem` multiple times (producing 75 entries across a 40-field DB). `AnswerOrchestratorService` then serialized all 75 fields (~5,250 tokens) into `<critical_fields>` before `OpenAICompatibleGateway` checked the 6,000-token ceiling.
- **Decision**:
  1. Deduplicate `request.version_ids` and `field_id` in `SelectionService.lookup_critical_fields()`.
  2. In `AnswerOrchestratorService.execute_pipeline_with_timings()`, deduplicate `effective_critical_fields` by `field_id`, rank fields linked to the top retrieved passages first (with lightweight query-keyword overlap tie-breaker), and pass `bound_deterministic_critical_fields(prioritized)[0]` (`<= 8` fields) into `build_untrusted_prompt_envelope()` and `LLMGenerationRequest.critical_fields`. Preserve full deduplicated `effective_critical_fields` for `_build_answer_package()` so `critical_field_cap_warning` remains accurate.
- **Alternatives Considered**: Pruning `<critical_field>` XML blocks inside `OpenAICompatibleGateway`. Rejected because deduplication and relevance prioritization belong deterministically in Layer 2/3 (`SelectionService` & `AnswerOrchestratorService`), not regex string surgery in the LLM gateway.

### Decision 2: Outermost Exception-Safe Security Headers + Structured JSON 503/500 & Request Logging
- **Root Cause**: Starlette's `ServerErrorMiddleware` wraps `@application.middleware("http")` (`BaseHTTPMiddleware`). Any unhandled exception skips lines after `await call_next(request)`, returning plain text `Internal Server Error` without `SEC 06` headers. Furthermore, `asyncpg` raises bare `ConnectionRefusedError` (an `OSError`, not `SQLAlchemyError`) when PostgreSQL refuses connections.
- **Decision**: Catch `(SQLAlchemyError, ConnectionRefusedError)` inside the HTTP security/observability middleware to return structured JSON `503 AUTHORITY_UNAVAILABLE`, catch remaining unexpected exceptions to return structured JSON `500 INTERNAL_SERVER_ERROR` (logging the traceback server-side), unconditionally attach all `SEC 06` headers + sanitized `X-Request-ID`, and emit one single structured PII-free request log line (`request_id`, `method`, `path`, `status`, `duration_ms`, `error_code`).
- **Alternatives Considered**: Adding a second custom ASGI wrapper class around `FastAPI`. Handling inside the existing security middleware keeps the diff minimal, avoids Starlette middleware ordering surprises, and guarantees header coverage for every response.

### Decision 3: Catch `OSError`/`TimeoutError` in OPS 06 Uptime Probe & Concurrent Health Probes
- **Root Cause**: `AdminService.run_ops06_uptime_probe()` caught only `SQLAlchemyError`, letting `asyncpg`'s `ConnectionRefusedError` crash `/api/v1/admin/uptime-probe` with HTTP 500. `_probe_runtime_dependencies()` probed DB and Redis sequentially (~3.5s on Windows dual-stack `localhost`).
- **Decision**: Catch `(SQLAlchemyError, OSError, TimeoutError)` in both DB probe and `_read_database_uptime_counts()`, skip `_read_database_uptime_counts()` when `db_ok` is already `False` (raising `AuthorityUnavailable` directly), tighten Redis connect timeout to `0.5s`, run `/health` & `/ready` probes concurrently via `asyncio.gather()`, and set `connect_args={"timeout": 2}` on `asyncpg` (while omitting `pool_size` for SQLite URLs).

### Decision 4: Additive Cost Meter & Audit Log Metadata Fields
- **Root Cause**: `UsageCostMeter.estimated_cost_vnd` and `AuditLog.metadata_json` are persisted, but `CostMeterSummaryResponse` and `AuditLogResponse` omitted them.
- **Decision**: Add `total_estimated_cost_vnd: float = 0.0` to `CostMeterSummaryResponse` (with safe fallback when mocked rows have 6 columns) and `metadata: dict[str, Any] = Field(default_factory=dict)` to `AuditLogResponse`.
