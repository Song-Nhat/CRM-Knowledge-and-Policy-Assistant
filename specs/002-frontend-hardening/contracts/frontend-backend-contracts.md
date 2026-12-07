# Frontend & Backend Interface Contracts: Frontend Gate G2/G3 Hardening

**Feature**: `002-frontend-hardening`
**Date**: 2026-12-08

## 1. Backend API Parity Deltas (Minimal, Backward-Compatible)

### 1.1 `GET /api/v1/admin/emergency-disable`

- **Existing Fields**: `disabled`, `reason`, `fallback_mode`, `manual_search_endpoint`, `referral_endpoint`, `source`.
- **Added Optional Fields** (populated from Redis JSON written by `set_emergency_disable` / in-memory fallback):
  ```json
  {
    "disabled": true,
    "reason": "Bảo trì khẩn cấp dữ liệu chính sách",
    "fallback_mode": "manual_search_and_referral",
    "manual_search_endpoint": "/api/v1/retrieval/search",
    "referral_endpoint": "/api/v1/referral",
    "source": "redis",
    "updated_at_vn": "2026-12-08T02:45:00+07:00",
    "actor_id": "s5-ngoc-duy"
  }
  ```

### 1.2 `PATCH /api/v1/referral/{referral_id}` (`SEC 02` PII Redaction)

- `ReferralService.update_referral` runs `scan_query_for_pii` on non-empty `payload.owner_response` and `payload.resolution_note`, storing `scan.redacted_preview` whenever `scan.has_suspected_pii` is `True` so customer phone/email/CCCD cannot be persisted via owner responses.

## 2. Frontend API Client & Error Formatting Contract (`frontend/src/lib/api.ts`)

### 2.1 `formatApiError(err, fallback)` Priority Rules

1. Parse JSON body (`detail`, `error_code`, `message`, `reason`, `error`) **first** before status-based fallbacks.
2. Status-specific formatting:
   - **`401`**: If `parsedDetail` exists (e.g. invalid credentials or OIDC failure on `/login`), return clear message preserving `parsedDetail`; otherwise return `"Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."`.
   - **`403`**: If `parsedDetail` exists (e.g., `FUTURE_PREVIEW_FORBIDDEN`, `Self-approval is prohibited`, `O1_OPTION_DISABLED_IN_BASE_SCOPE`, superseded historical mode), map/preserve the specific Vietnamese reason instead of a generic denial.
   - **`409`**: If `error_code === "POLICY_WITHDRAWN"` or detail mentions withdrawn/tombstoned/thu hồi, show withdrawal message; otherwise show `parsedDetail` cleanly (for CSV `IdempotencyKeyConflict`, `StaleBatchRejected`, illegal lifecycle transition).
   - **`429`**: If `error_code === "QUOTA_EXCEEDED"` or detail mentions `quota` / `package` / `llm` / `token` / `ngân sách` / `tháng`, return monthly budget message preserving `parsedDetail`; otherwise return concurrent-session cap message.
   - **`503`**: Surface fail-closed authority-unavailable guidance directing staff to manual lookup (`/evidence`) and `/referrals`.

### 2.2 Typed Return Contracts

- `submitKNW01Flag(...) -> Promise<FeedbackCandidateItem>` (replaces `Promise<unknown>`).
- `getEmergencyDisableStatus() -> Promise<EmergencyDisableStatus>` (includes `updated_at_vn?: string | null`, `actor_id?: string | null`).
- `searchPassages(query, options)` accepts `governingDate?: string` mapped to `governing_date` in `POST /api/v1/retrieval/search`.

## 3. Component UI Contracts

### 3.1 `EvidenceDrawer` (`frontend/src/components/EvidenceDrawer.tsx`)

- Props unchanged (`passageId`, `highlightText`, `allowHistorical`, `onClose`).
- Behavior contract:
  - Runs 60s interval + `focus` + `visibilitychange` revalidation while `isOpen && passageId` and not yet in terminal withdrawn/error state.
  - On `409`/`403` or `status === "withdrawn" || is_tombstoned`, clears `passage` (`null`) and shows fail-closed withdrawn notice; NEVER renders `passage.content` for withdrawn/tombstoned passages.

### 3.2 `EffortBar` (`frontend/src/components/EffortBar.tsx`)

- New optional prop: `isStale?: boolean` (defaults `false`).
- Renders 4 outcome buttons:
  1. `"Giải quyết được"` (`resolved`) — disabled when `isStale === true`.
  2. `"Cần chuyển Referral"` (`needs_referral`).
  3. `"Phải tra tay thêm"` (`manual_lookup_needed`).
  4. `"Chưa sử dụng"` (`unused_or_abandoned`).
- Validates `reworkMinutes` strictly in `[0, 120]`; displays inline `role="alert"` validation error when invalid.

### 3.3 `ConfirmDialog` (`frontend/src/components/ui/ConfirmDialog.tsx`)

- New optional prop: `errorMessage?: string | null` — rendered visibly inside the dialog body (`role="alert"`) so confirmation failures are never hidden behind the modal backdrop.

## 4. Live Docker & Postman Runtime Contract Parity (Phase 9 Remediation)

### 4.1 Non-Empty HOLD Guidance & Snapshot Freshness on `POST /api/v1/answer*`

- **Backend `AnswerOrchestratorService` (`backend/src/modules/answer/service.py`)**: When `resolved_status == AnswerStatus.HOLD` and `gen_res.guidance_text` is empty/whitespace, populate a clear deterministic Vietnamese HOLD guidance string instead of `""`.
- **Frontend `AnswerPackageRenderer` (`frontend/src/components/AnswerPackageRenderer.tsx`)**: Defense-in-depth fallback inside `ai-guidance-box` whenever `pkg.guidance_text.trim() === ""` so no blank yellow box is ever rendered.
- **Snapshot Freshness Propagation (`backend/src/modules/answer/router.py` + `service.py`)**: Query `KnowledgeService.get_latest_snapshot_age(db)` best-effort and forward `snapshot_age_hours` into `PolicyGatePort.evaluate_policy_gate` so `AnswerPackage.snapshot_age_hours` reflects live corpus freshness (enabling the `>25h` badge on `/chat`).

### 4.2 Frontend HTTP Security, `INV-06` No-Store Cache Headers & Same-Origin Proxy

- `frontend/next.config.mjs`: Set `poweredByHeader: false`, attach `Cache-Control: no-store, max-age=0` on HTML app routes (`/`, `/login`, `/chat`, `/evidence`, `/referrals`, `/admin`), and proxy `/api/:path*` when `BACKEND_INTERNAL_URL` is configured (supporting direct `:3000` dev access when `NEXT_PUBLIC_API_URL=""`).
- `infra/nginx/nginx.conf` & `infra/nginx/nginx.prod.conf`: Enforce `Content-Security-Policy` on dev Nginx, keep `/_next/static/` hashed assets fast, and enforce `Cache-Control: no-store` on HTML `location /`.
- `docker-compose.yml` & `frontend/Dockerfile`: Default `NEXT_PUBLIC_API_URL=""` (same-origin via Nginx `:80` + server rewrite fallback on `:3000`), expose `ARG NEXT_PUBLIC_ENABLE_DEV_LOGIN=false`, and gate SQLAlchemy query echo behind explicit `SQL_ECHO: bool = False` (`backend/src/config.py`, `backend/src/db.py`).
