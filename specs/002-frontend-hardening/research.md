# Research & Technical Decisions: Frontend Gate G2/G3 Hardening & Contract Parity

**Feature**: `002-frontend-hardening`
**Date**: 2026-12-08
**Spec**: [spec.md](./spec.md)

## Decision 1: Active-View Withdrawal Containment Across `EvidenceDrawer` & `/evidence` (`INV-06`)

- **Decision**:
  1. In `frontend/src/app/chat/page.tsx`, both stale-verification branches (`!verification.is_valid || verification.stale` and `catch`) MUST call `setDrawerPassageId(null); setDrawerHighlightText(null)` and also clear secondary fields (`missing_facts: []`, `uncertainty_note: null`, `o1_record: null`, `critical_field_cap_warning: null`).
  2. In `frontend/src/components/EvidenceDrawer.tsx`, add an effect gated on `Boolean(isOpen && passageId)` that polls `getPassageById(passageId)` every `60_000ms` and on `window` `focus` + `document` `visibilitychange` (when `visibilityState === "visible"`). On `409`/`403` or `latest.status === "withdrawn" || latest.is_tombstoned`, wipe `passage` content (`setPassage(null)`), set an explicit withdrawn fail-closed notice, and stop polling; also guard the JSX body so `passage.content` is NEVER rendered if `passage.status === "withdrawn" || passage.is_tombstoned`.
  3. In `frontend/src/app/evidence/page.tsx`, strip `content: ""` and clear `selectedSummaryRef.current = null` whenever constructing a `409`/withdrawn fallback; immediately redact/remove matching `passage_id` and `document_version_id` entries in `searchResults` (setting `content: ""`, `status: "withdrawn"`, `is_tombstoned: true` or removing them); add a 60s + `focus` revalidation effect for active `searchResults` when `searchResults.length > 0`; and stop passage polling after terminal `403`/`404`/`409` responses by tracking `terminalError` / requiring `Boolean(passage)`.
- **Rationale**: Closes both CRITICAL `INV-06` active-view leakage paths in DOM and React memory state without introducing WebSocket/SSE infrastructure (staying aligned with `OPS 05` client-pull architecture).
- **Alternatives Considered**:
  - *Push-based SSE/WebSocket invalidation*: Rejected — out of Base Scope (`M`), breaks `OPS 05` client-pull specification, and adds unnecessary server state.

## Decision 2: Fail-Closed `/chat` Query Errors & Independent Renderer Guard (`INV-02`)

- **Decision**:
  1. In `frontend/src/app/chat/page.tsx` (`runQuery` `catch` block), whenever a non-aborted request fails (`503`, `403`, `401`, `429`, or network error), clear `setAnswer(null)`, `setDrawerPassageId(null)`, `setDrawerHighlightText(null)`, reset `effortTimer.resetCase()`, and set a structured `failClosedError` state rendered in the right-hand Answer pane with direct links to `/evidence` (manual search) and `/referrals` (owner escalation) plus manual CSV notice.
  2. In `frontend/src/components/AnswerPackageRenderer.tsx`, guard Layer 2 (`critical_fields`), Layer 3 (`citations`), `verbatim_quotes`, and Copy button behind `pkg.status !== "stale"` so even a misconstructed stale object can never render old policy details.
- **Rationale**: Prevents stale or unverified previous answers from lingering alongside an active authority outage (`503 AUTHORITY_UNAVAILABLE`) or permission failure.

## Decision 3: Live `Emergency Disable` Status in `AppShell`, `/admin` Tab 3 & Backend Metadata (`OPS 05`)

- **Decision**:
  1. In `backend/src/modules/policy/admin/service.py` (`set_emergency_disable` & `get_emergency_disable_state`), persist and return `updated_at_vn` (ISO UTC+7) and `actor_id` in the Redis JSON payload and `GET /api/v1/admin/emergency-disable` response (already exposed to all authenticated users via `get_current_user`).
  2. In `frontend/src/components/AppShell.tsx`, fetch `getEmergencyDisableStatus()` on authenticated mount and window `focus`. Replace the hardcoded `<StatusBadge tone="ok" label="Đã xác thực nguồn" />` with dynamic state:
     - `disabled === true`: `<StatusBadge tone="err" label="Đang tạm khóa khẩn cấp" />` + prominent top banner showing `reason` and links to `/evidence` and `/referrals`.
     - `fetchError`: `<StatusBadge tone="warn" label="Chưa xác minh trạng thái" />` (never falsely green!).
     - `disabled === false`: `<StatusBadge tone="ok" label="Đã xác thực nguồn" />`.
  3. In `frontend/src/app/admin/page.tsx` Tab 3, allow `steward` (`canManageOps`) to see read-only emergency status while keeping toggle controls restricted to `canManagePolicies` (`policy_owner`, `administrator`).
- **Rationale**: Eliminates the false green badge during `OPS 05` emergency disable and preserves `updated_at_vn`/`actor_id` across page reloads.

## Decision 4: `SEC 01` RBAC Controls, 2-Step Withdrawal Confirmation & Structured Error Formatting

- **Decision**:
  1. In `frontend/src/app/chat/page.tsx`, compute `canPreviewFuture = Boolean(profile?.roles?.some(r => r === "policy_owner" || r === "steward" || r === "administrator"))`. Render the `"Xem trước sắp hiệu lực"` checkbox ONLY when `canPreviewFuture` is true, and reset `setAllowFuture(false)` when `canPreviewFuture` becomes false.
  2. In `frontend/src/app/admin/page.tsx` Tab 1, remove `"withdrawn"` from the 1-click lifecycle transition dropdown (or route `lifecycleTargetStatus === "withdrawn"` through a mandatory 2-step `ConfirmDialog` identical to Instant Withdrawal). Routing `withdrawn` through `ConfirmDialog` (while recommending Danger Zone) preserves KNW 03 API completeness while closing the 1-click bypass! Also pass `errorMessage` into `ConfirmDialog` so submission failures appear visibly inside the modal instead of behind the backdrop.
  3. In `frontend/src/lib/api.ts` (`formatApiError`), parse JSON `detail` / `error_code` FIRST before branching on HTTP status:
     - `429`: if `error_code === "QUOTA_EXCEEDED"` or detail mentions quota/package/token/LLM/ngân sách, display the quota message (`parsedDetail`); only use the concurrent-session message when detail mentions session/phiên or is empty.
     - `401`: if detail is present (e.g., invalid credentials / SSO token on `/login`), surface it instead of unconditionally claiming *"Phiên đăng nhập đã hết hạn"*.
     - `403`: preserve actionable Backend detail (`FUTURE_PREVIEW_FORBIDDEN`, `Self-approval is prohibited`, `O1_OPTION_DISABLED_IN_BASE_SCOPE`, superseded historical requirement) wrapped in concise Vietnamese framing.
     - `409`: distinguish CSV `IdempotencyKeyConflict` / `StaleBatchRejected` / `SourceConflict` from `POLICY_WITHDRAWN` instead of hardcoding a withdrawal prefix on every `409`.
- **Rationale**: Removes silent error misattribution and prevents accidental 1-click policy withdrawal.

## Decision 5: Historical `governing_date` on `/evidence` & Gate G3 `EffortBar` + `/admin` Tab 4

- **Decision**:
  1. In `frontend/src/app/evidence/page.tsx`, when `activeFilter === "superseded" || activeFilter === "all"`, render an optional `<input type="date">` (`Ngày tra cứu lịch sử`, default empty; helper hint explaining that choosing an effective historical date enables `reader` lookup of superseded policies) and pass `governingDate: historyDate || undefined` to `searchPassages(...)`. Also read `passage_id` reactively via `useSearchParams()` (wrapped in `<Suspense>` for Next.js 14 static prerender compatibility!).
  2. In `frontend/src/components/EffortBar.tsx`, add the 4th outcome button `"Chưa sử dụng"` (`unused_or_abandoned`, styled neutral/muted), accept `isStale?: boolean` prop (passed as `answer.status === "stale"` from `chat/page.tsx`) to disable `"Giải quyết được"` (`resolved`) on stale answers, and validate `reworkMinutes` strictly inside `[0, 120]` with inline error message instead of silently clamping/zeroing.
  3. In `frontend/src/app/admin/page.tsx` Tab 4, add a `pilot_arm` `<select>` filter (`"" | "arm_a_manual" | "arm_b_ckpa"`) passed to `listPilotEffortLogs` & `exportPilotEffortCsv`, and add a `"Nhánh Pilot"` column rendering human-readable badges (`Nhánh A · Thủ công` vs `Nhánh B · CKPA`).
- **Rationale**: Directly unlocks live `reader` superseded retrieval and full RFP Gate G3 A/B + unused-answer effort accounting.

## Decision 6: `SEC 02` PII Alignment (FE + BE), Schema Parity & Route Stability

- **Decision**:
  1. Align `frontend/src/lib/format.ts` regexes with `backend/src/shared/pii_guard.py`:
     - `VN_PHONE_REGEX = /(?<!\d)(?:\+?84|0)(?:\d[\s.-]?){8,10}(?!\d)/` (catches `024`/`028` landlines and `84...` without `+`).
     - `VN_ID_REGEX = /\b\d{9}\b|\b\d{12}\b/` (exact 9-digit CMND or 12-digit CCCD; stops false-blocking 10–11 digit VND numbers like `1000000000`).
  2. Add client-side `detectSuspectedPii` warning banners on `/referrals` (create/respond/close & feedback forms) and `AnswerPackageRenderer` KNW-01 Flag comment box.
  3. In `backend/src/modules/collaboration/referral/service.py` (`update_referral`), apply `scan_query_for_pii` to `owner_response` and `resolution_note` (redacting suspected PII with `redacted_preview`, consistent with `SEC 02` data minimization without breaking existing referral workflow).
  4. Tighten `frontend/src/types/answer.ts`: narrow `CriticalFieldItem.field_type` (`CriticalFieldType`) & `operator` (`ComparisonOperator`), add missing `ReferralItem` audit fields (`owner_role`, `minimal_context`, `hold_reason`, `owner_responded_at`, `responded_by`, `closed_at`, `closed_by`), add `updated_at_vn`/`actor_id` to `EmergencyDisableStatus`, and type `submitKNW01Flag` as `Promise<FeedbackCandidateItem>`.
  5. In `frontend/src/app/chat/page.tsx`: pass `hold_reason`, `owner_role`, `minimal_context`, and safe `question_summary` (`>= 5` chars fallback `"[Ca ${task_id}] ${question}"`) in `handleReferral`; require `question.trim().length >= 2` before submitting; inject unrecognized custom values into 6-dim `<select>` options so raw-to-dropdown never desyncs; stabilize `useEffortTimer` return object / callbacks to eliminate 1Hz full-page re-renders.
  6. In `frontend/src/app/referrals/page.tsx`: render responder/closer audit metadata; gate `listFeedbackCandidates` and `listUnansweredTopics` on privileged role (`steward`, `policy_owner`, `administrator`); guard `loadTab` with `requestSeqRef` against out-of-order responses.
  7. In `frontend/src/components/AppShell.tsx` & `frontend/src/app/login/page.tsx`: subscribe `/login` to `subscribeAuthChange`, pass `?reason=expired` when redirecting after `401`, display session-expired notice on `/login`, fix `/login` prod placeholder & concurrent-session copy, and add Backend-matching `maxLength` attributes on `/admin` and `/login` inputs.
- **Rationale**: Eliminates FE/BE contract drift, live PII persistence gap on referral updates, spurious `403` console noise, and timer render thrash.

## Decision 7: E2E Mock Fidelity, Unit Utility Tests & Package Script Cleanup

- **Decision**:
  1. In `frontend/tests/e2e/ckpa-ui.spec.ts`: replace invalid dual role on `p5-anh-khoa` with compliant `["administrator", "privacy_security_owner"]` (and use `p2-huu-tai` / `s5-ngoc-duy` for policy owner / admin scenarios per `RULE-11-04`), fix `field_type: "threshold"` → `"number"`, fix caps (`20`/`5`/`300`), make `/retrieval/search` mock respect `governing_date`/`effective_to`, and add E2E tests for:
     - `INV-06`: open `EvidenceDrawer` closes on `STALE`; `/evidence` `409` redacts `searchResults` and halts polling.
     - `INV-02` & `OPS 05`: `503` clears previous `/chat` answer with fallback links; Emergency Disable switches `AppShell` Topbar badge to red.
     - `SEC 01` & Error formatting: `reader` does not see `allow_future_preview`; `/admin` `withdrawn` transition triggers `ConfirmDialog`; `429 QuotaExceeded` vs session cap shows distinct messages.
     - Gate G3: `EffortBar` logs `unused_or_abandoned`, disables `resolved` on `STALE`, `/admin` Tab 4 filters by `pilot_arm`.
  2. Replace broken `"test": "jest"` in `frontend/package.json` with a clean Node built-in test runner (`node --test` via TypeScript check or `npx tsx --test` — zero new heavy dependencies, Ponytail rule: test `format.ts` & `api.ts` error/PII helpers cleanly or run via Playwright/Node script!). Wait — check Node version in repo (`node -v`, Node 20+ supports `node --test` and we already have `typescript` installed; we can compile tiny unit tests or run a focused Playwright/Node test without adding ANY new npm dependency!).
- **Rationale**: Keeps `package.json` zero-bloat (`0` new dependencies added!) while closing every high-risk test gap.
