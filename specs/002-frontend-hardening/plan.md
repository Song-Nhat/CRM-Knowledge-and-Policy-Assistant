# Implementation Plan: Frontend Gate G2/G3 Hardening & Contract Parity

**Branch**: `fix/frontend-g2-hardening` (spec dir: `specs/002-frontend-hardening`) | **Date**: 2026-12-08 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/002-frontend-hardening/spec.md`

## Summary

Close all `2` CRITICAL, `5` HIGH, and core MEDIUM Frontend defects identified during the `develop` @ `9368a48` audit so the web workspace achieves Gate G2 and Gate G3 readiness:
1. **US1 (CRITICAL — `INV-06` / `SEC 05` / `OPS 05`)**: Close/clear `EvidenceDrawer` when `/chat` goes `STALE`, add independent 60s + `focus`/`visibilitychange` revalidation and withdrawn-content guards in `EvidenceDrawer`, purge withdrawn text from `/evidence` memory & `searchResults` on `409`/`403`, revalidate active search results, and stop polling after terminal direct-URL errors.
2. **US2 (HIGH — `INV-02`, `OPS 05`, `SEC 01`)**: Clear prior `/chat` answers on `503`/`403`/`401`/network errors with manual fallback actions; add live `GET /api/v1/admin/emergency-disable` polling (plus `updated_at_vn`/`actor_id` from Backend) into `AppShell` and read-only `steward` visibility in Admin Tab 3; hide `allow_future_preview` for non-privileged roles on `/chat`; enforce 2-step `ConfirmDialog` (with inline error display) on `withdrawn` lifecycle transitions; parse FastAPI error details before formatting `401`/`403`/`409`/`429`.
3. **US3 (HIGH — `DAT 04`, Gate G3)**: Add historical `governing_date` selector on `/evidence` for `superseded`/`all` queries; add the `"Chưa sử dụng"` (`unused_or_abandoned`) button and stale-answer lock to `EffortBar` with inline `[0, 120]` rework validation; add `pilot_arm` filter & column to Admin Tab 4.
4. **US4 (MEDIUM — `SEC 02`, Schema & Lifecycle)**: Align FE/BE Vietnamese PII regexes (`format.ts` ↔ `pii_guard.py`), wire PII warnings into `/referrals` & KNW-01 Flag, redact PII in Backend `update_referral`; tighten TypeScript types & referral escalation/audit fields; gate non-privileged Feedback fetches with `requestSeqRef`; stabilize `useEffortTimer` and `/login` auth sync.
5. **US5 (MEDIUM — Tests & Docs)**: Align E2E mocks 1:1 with live Backend rules (`RULE-11-04`, valid enums, `20`/`5`/`300` caps), add Playwright E2E regression tests + lightweight unit test runner (replacing broken `jest` script with zero new dependencies), and sync `docs/frontend-arch.md` & `docs/04-setup-and-operations.md`.

## Technical Context

**Language/Version**: TypeScript 5 / Next.js 14.2.3 / React 18 (Frontend) + Python 3.12+ / FastAPI (2 minimal Backend parity edits)
**Primary Dependencies**: Next.js 14 App Router, Vanilla CSS / CSS Modules, Playwright `@playwright/test` 1.65.1, ESLint `eslint-config-next` (zero new npm or pip dependencies)
**Storage**: Ephemeral React state + `sessionStorage` auth token only (`0` `localStorage` / `indexedDB` policy persistence); existing Redis/PostgreSQL on Backend (0 new DB tables/migrations)
**Testing**: `tsc --noEmit`, `next lint`, `next build`, Playwright E2E (`npm run test:e2e`), Node built-in unit test script (`npm test`), Backend `pytest` + `ruff` + `mypy`
**Target Platform**: Desktop & mobile modern browsers (390px–1440px) behind Nginx reverse proxy
**Project Type**: Web application (Next.js Frontend + FastAPI Modular Monolith Backend)
**Performance Goals**: Zero 1Hz full-page re-renders on `/chat`; `<= 60s` active-view stale detection; lean bundle (`<= 125 kB` First Load JS)
**Constraints**: Preserve `INV-01..INV-06`, `O1=False`, `ENABLE_ANSWER_STREAMING=False`, `0` `dangerouslySetInnerHTML`/`eval`, `0` new dependencies, `0` God-file rewrite churn
**Scale/Scope**: Base Scope Pilot (`<= 20` named users, `<= 5` concurrent sessions, `<= 30` docs / `300` passages / `50` critical fields)

## Constitution Check

*GATE: Evaluated before Phase 0 research and re-checked after Phase 1 design.*

| Principle | Pre-Design Status | Post-Design Status | Verification Evidence |
|---|---|---|---|
| **I. Policy Control Outside Prompt (INV-01)** | PASS | PASS | Non-privileged roles cannot toggle `allow_future_preview` in UI; `reader` historical date passes explicitly to server-side `prefilter_passages`. |
| **II. Fail-Closed & No Streaming (INV-02/03)** | PASS | PASS | `/chat` clears prior answers on `503`/`403`/`401`/network errors; `AnswerPackageRenderer` guards stale payloads; `ENABLE_ANSWER_STREAMING` remains `False`. |
| **III. Deterministic Critical Fields & Untrusted Isolation (INV-04/05)** | PASS | PASS | `CriticalFieldItem` unions tightened; `0` unsafe DOM APIs; FE/BE PII regexes aligned and `update_referral` screens/redacts PII (`SEC 02`). |
| **IV. Atomic Withdrawal & BC Hygiene (INV-06)** | PASS | PASS | Active-view withdrawal purges `EvidenceDrawer`, `/chat` state, and `/evidence` `searchResults` within `<= 60s` / focus; 1-click `withdrawn` transition gated by 2-step `ConfirmDialog`. |
| **V. Base Scope, Chinese Wall & Minimal Change** | PASS | PASS | `O1` untouched (`False`); `0` new dependencies; `0` God-file churn; E2E mocks obey `RULE-11-04` and `20/5/300` caps; docs synced. |

## Project Structure

### Documentation (this feature)

```text
specs/002-frontend-hardening/
├── spec.md                               # Feature specification (/speckit-specify)
├── checklists/
│   └── requirements.md                   # Spec quality checklist
├── plan.md                               # This file (/speckit-plan)
├── research.md                           # Phase 0 technical decisions
├── data-model.md                         # Phase 1 entities & field constraints
├── quickstart.md                         # Phase 1 validation guide
├── contracts/
│   └── frontend-backend-contracts.md     # Phase 1 API, error & UI component contracts
└── tasks.md                              # Phase 2 executable tasks (/speckit-tasks)
```

### Source Code (repository root — touched paths only)

```text
backend/
├── src/modules/
│   ├── policy/admin/service.py                  # EDIT: include updated_at_vn & actor_id in emergency-disable payload
│   └── collaboration/referral/service.py        # EDIT: scan_query_for_pii redaction on owner_response/resolution_note
└── tests/
    ├── ops/test_emergency_fallback.py           # EDIT: assert updated_at_vn & actor_id in GET emergency-disable
    └── domain/test_referrals_workflow.py        # EDIT: assert SEC 02 PII redaction on PATCH referral

frontend/
├── package.json                                 # EDIT: replace broken jest script with zero-dep unit test command
├── src/
│   ├── types/answer.ts                          # EDIT: tighten CriticalField unions, complete ReferralItem & EmergencyDisableStatus
│   ├── lib/
│   │   ├── format.ts                            # EDIT: align VN_PHONE_REGEX & VN_ID_REGEX with Backend pii_guard.py
│   │   └── api.ts                               # EDIT: detail-first formatApiError (401/403/409/429/503), governingDate, typed KNW01Flag
│   ├── hooks/
│   │   └── useEffortTimer.ts                    # EDIT: memoize actions/return to eliminate 1Hz /chat re-renders
│   ├── components/
│   │   ├── AppShell.tsx                         # EDIT: live emergency-disable fetch + dynamic badge/banner + expired-session redirect
│   │   ├── EvidenceDrawer.tsx                   # EDIT: 60s/focus/visibility revalidation + fail-closed withdrawn content guard
│   │   ├── AnswerPackageRenderer.tsx            # EDIT: stale render guard, KNW-01 PII warning, word-count/mobile tab ARIA fixes
│   │   ├── EffortBar.tsx                        # EDIT: add unused_or_abandoned button, isStale lock on resolved, inline [0,120] validation
│   │   └── ui/ConfirmDialog.tsx                 # EDIT: optional inline errorMessage prop
│   └── app/
│       ├── login/page.tsx                       # EDIT: subscribeAuthChange, expired-session notice, prod placeholder & maxLength
│       ├── chat/page.tsx                        # EDIT: close drawer & clear fields on stale/error, hide future preview for non-priv, referral payload, minLength=2, custom scope preservation
│       ├── evidence/page.tsx                    # EDIT: strip content & redact searchResults on 409, active search refresh, stop polling on terminal error, historical governingDate input, useSearchParams
│       ├── referrals/page.tsx                   # EDIT: PII warnings, responder/closer audit display, role-gate Feedback fetches + requestSeqRef
│       └── admin/page.tsx                       # EDIT: 2-step ConfirmDialog for withdrawn transition + inline dialog errors, steward read-only Tab 3, pilot_arm filter/col Tab 4, maxLength bounds
└── tests/
    ├── unit/format-and-api.test.mjs             # NEW: lightweight zero-dep unit tests for PII regexes & formatApiError
    └── e2e/ckpa-ui.spec.ts                      # EDIT: sync mocks to live Backend rules + add CRITICAL/HIGH/G3 regression tests

docs/
├── frontend-arch.md                             # EDIT: sync active-view containment, emergency badge, historical date, 4-outcome EffortBar
└── 04-setup-and-operations.md                   # EDIT: sync active-view EvidenceDrawer & searchResults containment note
```

**Structure Decision**: Keep all edits strictly inside the existing Next.js App Router (`frontend/src/`) and FastAPI Modular Monolith (`backend/src/modules/`) structures with zero new architectural layers or third-party dependencies.

## Complexity Tracking

No Constitution violations — table intentionally empty.
