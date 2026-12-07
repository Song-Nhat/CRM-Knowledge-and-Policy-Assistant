# Data Model & State Entities: Frontend Gate G2/G3 Hardening & Contract Parity

**Feature**: `002-frontend-hardening`
**Date**: 2026-12-08
**Spec**: [spec.md](./spec.md)

> **Database Table / Migration Impact**: **0 new DB tables**, **0 new Alembic migrations** (stays at 25 ORM tables / 8 migrations). Minor backward-compatible payload additions on existing Backend endpoints (`GET /api/v1/admin/emergency-disable` adds optional `updated_at_vn` & `actor_id`; `PATCH /api/v1/referral/{id}` redacts PII on free-text notes).

## 1. Frontend & Shared Contract Entities

### 1.1 `ActiveViewContainmentState` (`/chat`, `EvidenceDrawer`, `/evidence`)

- **Locations**: `frontend/src/app/chat/page.tsx`, `frontend/src/components/EvidenceDrawer.tsx`, `frontend/src/app/evidence/page.tsx`, `frontend/src/components/AnswerPackageRenderer.tsx`.
- **Fields & Constraints**:
  - `ActiveViewContainmentState.drawerPassageId`: `string | null` — MUST be reset to `null` immediately when `/chat` transitions `answer.status` to `"stale"` or `runQuery` enters fail-closed error state.
  - `ActiveViewContainmentState.drawerPassageContent`: `string` — MUST NOT be rendered when `status === "withdrawn" || is_tombstoned === true`; MUST be cleared from state on `409`/`403` during 60s/`focus`/`visibilitychange` refresh.
  - `ActiveViewContainmentState.evidenceSearchResults`: `PassageSummary[]` — matching `passage_id` or `document_version_id` MUST have `content: ""`, `status: "withdrawn"`, `is_tombstoned: true` (or be removed) immediately when detail refresh hits `409`/`403`; active results revalidate/clear on 60s/`focus`.
  - `ActiveViewContainmentState.staleAnswerPayload`: When `status === "stale"`, MUST clear `guidance_text` (to safe stale notice), `citations: []`, `verbatim_quotes: []`, `critical_fields: []`, `missing_facts: []`, `uncertainty_note: null`, `o1_record: null`, and `critical_field_cap_warning: null`.
  - `ActiveViewContainmentState.terminalLoadError`: `boolean` — when direct `/evidence?passage_id=...` load receives terminal `403`/`404`/`409`, MUST halt 60s/focus polling immediately.

### 1.2 `EmergencyDisableStatus` (`AppShell`, `/admin`, Backend `AdminService`)

- **Locations**: `backend/src/modules/policy/admin/service.py`, `frontend/src/types/answer.ts`, `frontend/src/components/AppShell.tsx`, `frontend/src/app/admin/page.tsx`.
- **Fields & Constraints**:
  - `EmergencyDisableStatus.disabled`: `boolean` — drives Topbar badge (`err` when `true`, `ok` when `false`, `warn` when check failed).
  - `EmergencyDisableStatus.reason`: `string | null` — displayed in fallback banner and Admin Tab 3 when `disabled === true`.
  - `EmergencyDisableStatus.updated_at_vn`: `string | null` — ISO-8601 `Asia/Ho_Chi_Minh` timestamp persisted in Redis payload and returned by `GET /api/v1/admin/emergency-disable`.
  - `EmergencyDisableStatus.actor_id`: `string | null` — user ID who last toggled emergency disable, returned by `GET /api/v1/admin/emergency-disable`.

### 1.3 `PilotEffortBarState` & `PilotEffortFilter` (Gate G3)

- **Locations**: `frontend/src/components/EffortBar.tsx`, `frontend/src/app/admin/page.tsx`, `frontend/src/hooks/useEffortTimer.ts`.
- **Fields & Constraints**:
  - `PilotEffortBarState.outcome`: Union `"resolved" | "needs_referral" | "manual_lookup_needed" | "unused_or_abandoned"` — all `4` values MUST be triggerable from `EffortBar`; `"resolved"` MUST be disabled when `isStale === true`.
  - `PilotEffortBarState.manualReworkMinutes`: `number` in range `[0, 120]` — invalid out-of-range or non-numeric input MUST display inline validation error and block submission rather than silently clamping/zeroing.
  - `PilotEffortFilter.pilot_arm`: `"" | "arm_a_manual" | "arm_b_ckpa"` — exposed as filter dropdown and rendered column in Admin Tab 4, forwarded to both `listPilotEffortLogs` and `exportPilotEffortCsv`.

### 1.4 `EvidenceHistoricalQuery` (`/evidence`)

- **Locations**: `frontend/src/app/evidence/page.tsx`, `frontend/src/lib/api.ts`.
- **Fields & Constraints**:
  - `EvidenceHistoricalQuery.governingDate`: `string` (`YYYY-MM-DD` or `""`) — optional historical date input shown when lifecycle filter is `"superseded"` or `"all"`, forwarded as `governing_date` to `POST /api/v1/retrieval/search`.

### 1.5 `ReferralContract` & `CriticalFieldContract` (FE/BE Schema Parity)

- **Locations**: `frontend/src/types/answer.ts`, `frontend/src/app/chat/page.tsx`, `frontend/src/app/referrals/page.tsx`, `backend/src/modules/collaboration/referral/service.py`.
- **Fields & Constraints**:
  - `CriticalFieldContract.field_type`: Union `"number" | "currency" | "duration" | "role" | "document_list" | "boolean" | "text_rule"` (matches `backend/src/shared/enums.py:CriticalFieldType`).
  - `CriticalFieldContract.operator`: Union `"<=" | "<" | ">=" | ">" | "==" | "in" | "between" | "required"` (matches `backend/src/shared/enums.py:ComparisonOperator`).
  - `ReferralContract.question_summary`: `string`, length `5..200` (chat escalation MUST pad/format short `2..4`-char questions to `>= 5` chars before submitting).
  - `ReferralContract.auditFields`: `owner_role: string | null`, `minimal_context: Record<string, string>`, `hold_reason: string | null`, `owner_responded_at: string | null`, `responded_by: string | null`, `closed_at: string | null`, `closed_by: string | null`.
  - `ReferralContract.redactedNotes`: `owner_response` and `resolution_note` in Backend `update_referral` MUST pass `scan_query_for_pii` and persist `redacted_preview` when suspected PII is detected (`SEC 02`).

### 1.6 `VietnamesePiiPatternProfile` & `InputLengthBounds`

- **Locations**: `frontend/src/lib/format.ts`, `frontend/src/app/chat/page.tsx`, `frontend/src/app/admin/page.tsx`, `frontend/src/app/login/page.tsx`.
- **Fields & Constraints**:
  - `VietnamesePiiPatternProfile.VN_PHONE_REGEX`: matches Vietnamese mobile, landlines (`024`/`028`), and `84...` without `+` (aligned with `backend/src/shared/pii_guard.py:_PHONE_PATTERN`).
  - `VietnamesePiiPatternProfile.VN_ID_REGEX`: matches exact 9-digit or 12-digit numbers (`\b\d{9}\b|\b\d{12}\b`), NOT 10–11 digit monetary amounts.
  - `InputLengthBounds.chatQuestionMinLength`: `2` (matches `AnswerQueryRequest.question` `min_length=2`).
  - `InputLengthBounds.adminAndLoginMaxLengths`: `idempotencyKey <= 128`, `lifecycleReason <= 1000`, `withdrawReason <= 1000`, `emergencyReason <= 500`, `loginToken <= 4096`.
