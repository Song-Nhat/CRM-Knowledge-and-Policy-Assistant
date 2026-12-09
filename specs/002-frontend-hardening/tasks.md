---
description: "Dependency-ordered task list for Frontend Gate G2/G3 Hardening & Contract Parity"
---

# Tasks: Frontend Gate G2/G3 Hardening & Contract Parity

**Input**: Design documents from `specs/002-frontend-hardening/`
**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/frontend-backend-contracts.md`, `quickstart.md`

**Tests**: Included per Constitution Quality Gates and `spec.md` (`US5`, `FR-015`, `SC-001..SC-006`).

**Organization**: Tasks are grouped by user story (`US1`–`US5`) in priority order (`P1` -> `P2`) so each increment can be verified independently.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: User story label (`US1`–`US5`) — omitted for Setup, Foundational, and Polish phases
- Every task includes exact repository-relative file paths and explicit `data-model.md` `Entity.field` citations where applicable.

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Establish clean baseline verification and shared type/API contract foundations.

- [X] T001 Verify clean Frontend baseline (`npx tsc --noEmit`, `npm run lint`, `npm run build`, `npm run test:e2e`) on branch `fix/frontend-g2-hardening` in `frontend/`
- [X] T002 [P] Tighten TypeScript unions and complete schema fields for `CriticalFieldContract.field_type`, `CriticalFieldContract.operator`, `ReferralContract.auditFields`, and `EmergencyDisableStatus.updated_at_vn` / `EmergencyDisableStatus.actor_id` / `EmergencyDisableStatus.disabled` / `EmergencyDisableStatus.reason` per `data-model.md` in `frontend/src/types/answer.ts`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Align Backend parity metadata, Backend referral PII redaction, and Frontend API client / PII helpers before UI story updates begin.

**⚠️ CRITICAL**: Complete before starting Phase 3+.

- [X] T003 [P] Persist and return `EmergencyDisableStatus.updated_at_vn` and `EmergencyDisableStatus.actor_id` (alongside `EmergencyDisableStatus.disabled` and `EmergencyDisableStatus.reason`) per `data-model.md` in `backend/src/modules/policy/admin/service.py`
- [X] T004 [P] Enforce `SEC 02` PII screening/redaction for `ReferralContract.redactedNotes` (`owner_response`, `resolution_note`) via `scan_query_for_pii` per `data-model.md` in `backend/src/modules/collaboration/referral/service.py`
- [X] T005 [P] Align `VietnamesePiiPatternProfile.VN_PHONE_REGEX` and `VietnamesePiiPatternProfile.VN_ID_REGEX` per `data-model.md` (matching `backend/src/shared/pii_guard.py`) and preserve currency alongside unit in `buildInternalCopyText` in `frontend/src/lib/format.ts`
- [X] T006 Update `frontend/src/lib/api.ts` to parse FastAPI JSON `detail`/`error_code` before formatting `401`/`403`/`409`/`429`/`503` per `contracts/frontend-backend-contracts.md`, forward `EvidenceHistoricalQuery.governingDate` per `data-model.md` in `searchPassages`, return typed `FeedbackCandidateItem` from `submitKNW01Flag`, and pass `?reason=expired` on `401` redirects (depends on T002)

**Checkpoint**: Shared TypeScript contracts, Backend metadata/PII parity, aligned VN PII regexes, and detail-preserving API client are ready.

---

## Phase 3: User Story 1 - Zero-Leak Active-View Withdrawal Containment (Priority: P1) 🎯 MVP

**Goal**: Eliminate both CRITICAL `INV-06`/`SEC 05` active-view withdrawal leaks across `EvidenceDrawer`, `/chat`, and `/evidence`.

**Independent Test**: Open `EvidenceDrawer` on `/chat` and search/open a passage on `/evidence`, simulate `stale=true` / `409 POLICY_WITHDRAWN`, and confirm all withdrawn text and active badges disappear immediately from every DOM panel and React state without infinite polling loops.

### Implementation for User Story 1

- [X] T007 [P] [US1] Harden `frontend/src/components/EvidenceDrawer.tsx` with independent 60s + `focus` + `visibilitychange` revalidation, fail-closed `409`/`403` clearing, and strict non-rendering guard on `ActiveViewContainmentState.drawerPassageContent` per `data-model.md`
- [X] T008 [P] [US1] Harden `frontend/src/app/chat/page.tsx` stale-verification branches to immediately reset `ActiveViewContainmentState.drawerPassageId` to `null` and clear all fields of `ActiveViewContainmentState.staleAnswerPayload` per `data-model.md`
- [X] T009 [P] [US1] Guard `frontend/src/components/AnswerPackageRenderer.tsx` so Layer 2 (`critical_fields`), Layer 3 (`citations`), `verbatim_quotes`, and Copy action never render when `pkg.status === "stale"` (`ActiveViewContainmentState.staleAnswerPayload` per `data-model.md`)
- [X] T010 [P] [US1] Harden `frontend/src/app/evidence/page.tsx` to strip `content` on `409`/withdrawn fallback, immediately redact/purge matching cards in `ActiveViewContainmentState.evidenceSearchResults`, revalidate/clear active search results on 60s/`focus`, and halt background polling when `ActiveViewContainmentState.terminalLoadError` is true per `data-model.md`

**Checkpoint**: Both CRITICAL `INV-06` active-view withdrawal leaks are closed and independently verifiable (`SC-001`).

---

## Phase 4: User Story 2 - Fail-Closed Query Errors, Emergency Disable Visibility & RBAC Safeguards (Priority: P1)

**Goal**: Enforce `INV-02` fail-closed error clearing on `/chat`, live `OPS 05` Emergency Disable status visibility in `AppShell` and `/admin` Tab 3, `SEC 01` RBAC gating on future preview, and 2-step confirmation for all `withdrawn` actions.

**Independent Test**: Simulate `503`/`403`/`401`/`429` query failures, toggle Emergency Disable, test `reader` vs `steward` vs `policy_owner` permissions on `/chat` and `/admin`, and trigger `withdrawn` transition on `/admin` Tab 1.

### Implementation for User Story 2

- [X] T011 [P] [US2] Add optional inline `errorMessage` display inside `frontend/src/components/ui/ConfirmDialog.tsx` per `contracts/frontend-backend-contracts.md`
- [X] T012 [P] [US2] Update `frontend/src/components/AppShell.tsx` to fetch live `EmergencyDisableStatus.disabled`, `EmergencyDisableStatus.reason`, `EmergencyDisableStatus.updated_at_vn`, and `EmergencyDisableStatus.actor_id` per `data-model.md` on authenticated mount/focus, render dynamic Topbar badge (`ok`/`warn`/`err`) + manual fallback banner when locked, and bootstrap session state cleanly (depends on T003, T006)
- [X] T013 [US2] Update `frontend/src/app/chat/page.tsx` `runQuery` error path to clear prior `answer` and `ActiveViewContainmentState.drawerPassageId` per `data-model.md` on `503`/`403`/`401`/network failure with fail-closed manual lookup/referral CTA panel, and hide/reset `allow_future_preview` for non-privileged roles (depends on T006, T008)
- [X] T014 [US2] Update `frontend/src/app/admin/page.tsx` to require 2-step `ConfirmDialog` (with inline `errorMessage`) whenever Tab 1 lifecycle transition targets `withdrawn` or instant withdraw/emergency toggle fails, allow `steward` read-only emergency status view on Tab 3 displaying `EmergencyDisableStatus.updated_at_vn` and `EmergencyDisableStatus.actor_id`, and enforce `InputLengthBounds.adminAndLoginMaxLengths` per `data-model.md` (depends on T006, T011)

**Checkpoint**: User Stories 1 and 2 pass independently (`SC-002`, `SC-003`).

---

## Phase 5: User Story 3 - Historical Superseded Search & Gate G3 Effort Completeness (Priority: P1)

**Goal**: Enable `reader` historical superseded search via `governing_date` on `/evidence` and complete Gate G3 4-outcome `EffortBar` + `pilot_arm` auditing on `/admin` Tab 4.

**Independent Test**: Select `"Đã thay thế"` + historical date on `/evidence`, log all 4 outcomes including `"Chưa sử dụng"` on `/chat` while verifying `"Giải quyết được"` is disabled on `STALE`, and filter/view `pilot_arm` on `/admin` Tab 4.

### Implementation for User Story 3

- [X] T015 [US3] Add optional historical date selector (`EvidenceHistoricalQuery.governingDate` per `data-model.md`) for `"superseded"`/`"all"` filters and switch `passage_id` reading to `useSearchParams()` (wrapped in `<Suspense>`) in `frontend/src/app/evidence/page.tsx` (depends on T006, T010)
- [X] T016 [P] [US3] Update `frontend/src/components/EffortBar.tsx` to render all four `PilotEffortBarState.outcome` actions (adding `"Chưa sử dụng"` / `unused_or_abandoned`), disable `"resolved"` when `isStale` is true, and validate `PilotEffortBarState.manualReworkMinutes` inline within `[0, 120]` per `data-model.md`
- [X] T017 [US3] Pass `isStale={answer.status === "stale"}` into `EffortBar` in `frontend/src/app/chat/page.tsx` (depends on T013, T016)
- [X] T018 [US3] Add `PilotEffortFilter.pilot_arm` filter dropdown (forwarded to `listPilotEffortLogs` and `exportPilotEffortCsv`) and `"Nhánh Pilot"` column per `data-model.md` to Tab 4 in `frontend/src/app/admin/page.tsx` (depends on T014)

**Checkpoint**: Historical reader lookup and full Gate G3 effort recording/auditing are functional (`SC-004`).

---

## Phase 6: User Story 4 - Data Minimization Parity, Contract Alignment & Route Lifecycle Stability (Priority: P2)

**Goal**: Eliminate PII gaps on referral/feedback forms, fix referral payload/audit display & minimum lengths, stabilize `useEffortTimer` and `/login`, and eliminate spurious `403` fetches and races on `/referrals`.

**Independent Test**: Test PII warnings on referral/feedback forms, escalate a 3-char question from `/chat`, inspect responder/closer audit timestamps on `/referrals`, switch tabs as `reader` with zero `403` calls, and verify `/login` reflects auth changes and expired-session banner.

### Implementation for User Story 4

- [X] T019 [P] [US4] Stabilize action references and memoize return value in `frontend/src/hooks/useEffortTimer.ts` to eliminate 1Hz full-page re-renders on `/chat`
- [X] T020 [P] [US4] Add client-side `detectSuspectedPii` warning to KNW-01 Flag comment input, align mobile tablist ARIA (`aria-controls`, `role="tabpanel"`, roving `tabIndex`), and hide word-count chip on `hold_and_refer`/`stale`/`refused_out_of_scope` in `frontend/src/components/AnswerPackageRenderer.tsx` (depends on T005, T009)
- [X] T021 [US4] Update `frontend/src/app/chat/page.tsx` to enforce `InputLengthBounds.chatQuestionMinLength` (`>= 2`), send `hold_reason`/`owner_role`/`minimal_context` with safe `>= 5`-char `ReferralContract.question_summary` per `data-model.md` in `handleReferral`, and preserve unrecognized custom values when switching from raw scope to dropdowns (depends on T017, T019)
- [X] T022 [P] [US4] Update `frontend/src/app/referrals/page.tsx` to surface `detectSuspectedPii` warnings on create/respond/close/feedback forms, render full `ReferralContract.auditFields` (`responded_by`, `owner_responded_at`, `closed_by`, `closed_at`) per `data-model.md`, role-gate admin Feedback fetches (`steward`/`policy_owner`/`administrator`), and guard `loadTab` with `requestSeqRef` (depends on T002, T005, T006)
- [X] T023 [P] [US4] Update `frontend/src/app/login/page.tsx` to subscribe to `subscribeAuthChange`, show session-expired banner when `?reason=expired`, enforce `InputLengthBounds.adminAndLoginMaxLengths` (`maxLength={4096}`) per `data-model.md`, and fix production placeholder + global concurrent-session copy

**Checkpoint**: PII parity, referral contract completeness, and route lifecycle stability pass (`SC-005`).

---

## Phase 7: User Story 5 - End-to-End Test Contract Fidelity & Documentation Parity (Priority: P2)

**Goal**: Align all E2E mocks with live Backend rules, add unit & E2E regression tests covering every CRITICAL/HIGH/G3 fix, add Backend parity unit tests, and sync documentation.

**Independent Test**: Run `tsc`, `lint`, `build`, `npm test`, `npm run test:e2e`, and Backend `pytest` + `ruff` + `mypy` with `0` errors.

### Implementation for User Story 5

- [X] T024 [P] [US5] Add Backend regression tests asserting `updated_at_vn`/`actor_id` in `GET /api/v1/admin/emergency-disable` (`backend/tests/ops/test_emergency_fallback.py`) and `SEC 02` PII redaction in `PATCH /api/v1/referral/{id}` (`backend/tests/domain/test_referrals_workflow.py`) (depends on T003, T004)
- [X] T025 [P] [US5] Replace broken `"test": "jest"` script in `frontend/package.json` with a zero-dependency Node unit test runner (`node --test`) and add unit tests covering `detectSuspectedPii` (mobile, `024`/`028` landline, 9/12-digit ID, 10-digit VND non-match) and `formatApiError` (`401`/`403`/`409`/`429`/`503`) in `frontend/tests/unit/format-and-api.test.mjs` (depends on T005, T006)
- [X] T026 [US5] Sync all mocks in `frontend/tests/e2e/ckpa-ui.spec.ts` to live Backend rules (`RULE-11-04` valid roles, `CriticalFieldType` enum, `20`/`5`/`300` caps, `governing_date`-aware superseded search) and add Playwright regression specs covering `INV-06` `EvidenceDrawer`/searchResults withdrawal, `INV-02` `503` fail-closed clearing, Emergency Disable Topbar badge, `reader` future-preview hiding & historical date lookup, 2-step `withdrawn` `ConfirmDialog`, `EffortBar` `unused_or_abandoned` & stale lock, and `/admin` Tab 4 `pilot_arm` filtering (depends on T007–T023)

---

## Phase 8: Polish & Cross-Cutting Verification

**Purpose**: Synchronize docs and run full verification gates from `quickstart.md`.

- [X] T027 [P] Update `docs/frontend-arch.md` and `docs/04-setup-and-operations.md` to document `EvidenceDrawer` & `searchResults` active-view containment, live Emergency Disable shell status, `/evidence` historical date selector, 4-outcome `EffortBar` + `pilot_arm` auditing, and aligned FE/BE PII screening
- [X] T028 Run full verification suite from `specs/002-frontend-hardening/quickstart.md`: Frontend `tsc --noEmit`, `npm run lint`, static safety check, `npm run build`, `npm test`, `npm run test:e2e`; Backend `dev.ps1 lint`, `ruff check backend worker`, targeted & regression `pytest`; and Markdown link + Chinese Wall check (depends on T024, T025, T026, T027)

---

## Phase 9: Live Docker & Postman Contract Remediation (`C1`, `C2`, `I1`, `S1`, `D1`, `O1`)

**Purpose**: Close all live-runtime gaps uncovered by Postman CLI (`29/34` -> `34/34`), Docker logs, and `/speckit-analyze`.

- [X] T029 [P] Close `C1` empty-guidance HOLD defect: populate non-empty deterministic Vietnamese HOLD guidance when `gen_res.guidance_text` is blank in `backend/src/modules/answer/service.py` and add empty-guidance defense-in-depth fallback inside `ai-guidance-box` in `frontend/src/components/AnswerPackageRenderer.tsx`
- [X] T030 [P] Close `C2` null `snapshot_age_hours` defect: forward `snapshot_age_hours` from `KnowledgeService.get_latest_snapshot_age(db)` in `backend/src/modules/answer/router.py` through `execute_pipeline_with_timings` into `evaluate_policy_gate` in `backend/src/modules/answer/service.py`
- [X] T031 [P] Close `S1` HTTP security & `INV-06` cache header defects: create `frontend/next.config.mjs` (`poweredByHeader: false`, HTML `Cache-Control: no-store`, optional `BACKEND_INTERNAL_URL` `/api/:path*` rewrite), set `export const dynamic = "force-dynamic"` in `frontend/src/app/layout.tsx` (preventing Next.js 14 static HTML `s-maxage=31536000` override), and enforce CSP + `location /` `Cache-Control: no-store` (preserving `/_next/static/`) in `infra/nginx/nginx.conf` and `infra/nginx/nginx.prod.conf`
- [X] T032 [P] Close `D1` Docker dev proxy & build-arg parity: default `NEXT_PUBLIC_API_URL` to same-origin `""` with `BACKEND_INTERNAL_URL=http://backend:8000` (runtime + build arg) in `docker-compose.yml` and declare `ARG NEXT_PUBLIC_ENABLE_DEV_LOGIN=false` & `ARG BACKEND_INTERNAL_URL=http://backend:8000` in `frontend/Dockerfile`
- [X] T033 [P] Close `O1` observability & CI gaps: add explicit `SQL_ECHO: bool = False` in `backend/src/config.py` / `backend/src/db.py`, add `npm test` step to `.github/workflows/ci.yml`, and terminate leftover host Playwright `test-server` process if running
- [X] T034 Add regression tests covering empty-guidance HOLD & `snapshot_age_hours` in `backend/tests/core/test_architecture_hardening.py` and `frontend/tests/e2e/ckpa-ui.spec.ts`, and sync `docs/frontend-arch.md` & `docs/04-setup-and-operations.md` (depends on T029–T033)
- [X] T035 Rebuild & restart live Docker `backend`, `frontend`, `nginx` containers (`docker compose --profile app up -d --build backend frontend nginx`) and verify clean Docker logs & rebuilt bundle markers (depends on T029–T033)
- [X] T036 Re-run full local verification gates (`tsc`, `lint`, `npm test`, `npm run build`, `test:e2e`, `dev.ps1 lint`, `ruff check backend worker`, Backend `pytest` including `test_sec06_hardening.py` & `test_architecture_hardening.py`, Markdown links) AND re-run live Postman CLI collection asserting `34/34` PASS (exit code `0`) (depends on T034, T035)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: Immediate (`T001`–`T002`).
- **Phase 2 (Foundational)**: `T003`, `T004`, `T005` parallel immediately; `T006` after `T002`. Blocks US1–US5.
- **Phase 3 (US1 — P1 CRITICAL)**: `T007`, `T008`, `T009`, `T010` all target disjoint files — fully parallel!
- **Phase 4 (US2 — P1 HIGH)**: `T011`, `T012` parallel; `T013` after `T008` (`chat/page.tsx`); `T014` after `T011`.
- **Phase 5 (US3 — P1 HIGH/G3)**: `T015` after `T010` (`evidence/page.tsx`); `T016` parallel; `T017` after `T013`+`T016`; `T018` after `T014`.
- **Phase 6 (US4 — P2 MEDIUM)**: `T019`, `T020`, `T022`, `T023` parallel; `T021` after `T017`+`T019`.
- **Phase 7 (US5 — P2 Tests)**: `T024`, `T025` parallel; `T026` after UI edits complete.
- **Phase 8 (Polish)**: `T027` then `T028`.

### Implementation Strategy

1. **MVP Gate G2 Safety Slice**: Complete Phases 1–4 (`US1` + `US2`) to resolve both CRITICAL `INV-06` leaks and all `INV-02` / `OPS 05` / `SEC 01` G2 blockers.
2. **Gate G3 Readiness Slice**: Complete Phase 5 (`US3`) to enable historical superseded reader search and full 4-outcome / 2-arm Gate G3 effort tracking.
3. **Contract Parity & Verification**: Complete Phases 6–8 (`US4`, `US5`, Polish) for aligned PII/schemas, E2E mock fidelity, docs parity, and Spec-Kit convergence.
