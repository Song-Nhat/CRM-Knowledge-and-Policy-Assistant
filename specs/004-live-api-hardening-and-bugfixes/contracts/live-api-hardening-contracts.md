# Contracts: Live API Hardening & Observability (`004`)

## 1. Universal HTTP Response Headers (`backend/src/main.py`)

Applied to **every** HTTP response (`2xx`, `3xx`, `4xx`, `503`, `500`):
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
- `X-Request-ID: <sanitized 1..64 char [A-Za-z0-9._-] correlation ID>`
- `Cache-Control: no-store` (for all paths under `/api/`)
- `Strict-Transport-Security: max-age=31536000; includeSubDomains` (when `APP_ENV` is `staging` or `production`)

## 2. Fail-Closed Availability & Unexpected Error Contract

- Database connectivity/driver failure (`SQLAlchemyError`, `ConnectionRefusedError`):
  - HTTP `503 Service Unavailable`
  - JSON body: `{"error_code": "AUTHORITY_UNAVAILABLE", "detail": "...", "request_id": "..."}`
- Unexpected unhandled exception:
  - HTTP `500 Internal Server Error`
  - JSON body: `{"error_code": "INTERNAL_SERVER_ERROR", "detail": "...", "request_id": "..."}`
  - Full traceback logged server-side with `request_id`, never exposed in response body.

## 3. Additive Audit API Contracts

- `GET /api/v1/audit/cost-meter`:
  - Adds `"total_estimated_cost_vnd": 0.0` (float `>= 0.0`) alongside all existing fields.
- `GET /api/v1/audit/logs`:
  - Adds `"metadata": {...}` (dict, default `{}`) alongside all existing fields.

## 4. Postman v3 Verification Contract (`postman/`)

- Collection: `postman/collections/ckpa-api/` (`postman collection lint --fail-severity warning` → 0 errors, 0 warnings).
- Environment: `postman/environments/local-dev.environment.yaml` (`postman environment lint --fail-severity warning` → 0 errors, 0 warnings; zero hardcoded secrets).
- Live run validates:
  - Security headers + `X-Request-ID` on every response (including 403/503).
  - Live G1 grounded answer generation (`POST /api/v1/answer` & `/follow-up` return `answered` or `answered_with_conditions` with `1 <= llm_calls_used <= 2` and non-empty verified citations when LLM is configured, never false `OPS_08_TOKEN_BUDGET_EXCEEDED`).
  - `GET /api/v1/audit/cost-meter` returns `total_estimated_cost_vnd >= 0`.
  - `GET /api/v1/audit/logs` returns `metadata` objects.
  - Chinese Wall (`403` on `sealed_100`), Option O1 lock (`403`), RBAC denials (`403`), and clean session logout.
