# Data Model: Live API Hardening & Observability (`004`)

No database schema migrations are required; all persisted columns (`usage_cost_meters.estimated_cost_vnd` and `audit_logs.metadata_json`) already exist. Changes are strictly additive response/DTO contracts and in-memory deduplication invariants.

## Updated Response Entities

### `CostMeterSummaryResponse` (`backend/src/modules/audit/schemas.py`)
Existing fields preserved unchanged. Additive field:
- `CostMeterSummaryResponse.total_estimated_cost_vnd`: `float`, default `0.0`, constrained `ge=0.0` (rounded to 4 decimal places from `SUM(usage_cost_meters.estimated_cost_vnd)` for `month_key`).

### `AuditLogResponse` (`backend/src/modules/audit/schemas.py`)
Existing fields preserved unchanged. Additive field:
- `AuditLogResponse.metadata`: `dict[str, Any]`, default empty dict (`default_factory=dict`), populated from `AuditLog.metadata_json` (strictly PII-free operational fields such as `prompt_version`, `repair_attempted`, `dropped_passage_ids`, `guidance_length_status`, `estimated_cost_vnd`).

### `ErrorEnvelope` (`backend/src/main.py`)
Structured JSON error response returned on domain exceptions, `503 AUTHORITY_UNAVAILABLE`, and unexpected `500 INTERNAL_SERVER_ERROR`:
- `ErrorEnvelope.error_code`: `str`, non-empty uppercase machine code (`AUTHORITY_UNAVAILABLE`, `INTERNAL_SERVER_ERROR`, etc.).
- `ErrorEnvelope.detail`: `str`, human-readable non-leaking message (never raw stack traces or credentials).
- `ErrorEnvelope.request_id`: `str`, sanitized correlation identifier matching HTTP header `X-Request-ID` (`^[A-Za-z0-9._-]{1,64}$`).

## In-Memory Selection & Prompt Invariants

### `CriticalFieldItem` Prompt Set (`SelectionService` & `AnswerOrchestratorService`)
- Unique by `CriticalFieldItem.field_id` across all `CriticalFieldLookupResult` items.
- Prompt envelope input bounded to `<= settings.ANSWER_MAX_PASSAGES` (`<= 8` items), prioritized by retrieved `document_version_id` order and query token overlap.
- Frozen `AnswerPackage` JSON schema (`extra="forbid"`) remains completely untouched.
