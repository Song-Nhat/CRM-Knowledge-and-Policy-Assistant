# Feature Specification: Frontend Gate G2/G3 Hardening & Contract Parity

**Feature Branch**: `fix/frontend-g2-hardening`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "Hãy lập kế hoạch chi tiết theo quy trình GitHub Spec-Kit (SDD)" (grounded in the Frontend audit on `develop` @ `9368a48` covering 2 CRITICAL active-view withdrawal leaks, 5 HIGH G2/G3 blockers, and core MEDIUM PII/schema/lifecycle/E2E contract fixes).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Zero-Leak Active-View Withdrawal Containment (Priority: P1)

Authorized staff viewing a policy answer or evidence passage must never continue seeing withdrawn policy text anywhere on the active screen once an administrator or policy owner withdraws that source (`INV-06`, `SEC 05`, `OPS 05`).

**Why this priority**: Retaining verbatim withdrawn policy text in an open evidence drawer or in visible search result previews violates mandatory active-view containment and blocks Gate G2 release.

**Independent Test**: Can be fully tested by opening an evidence drawer on the chat workspace and searching/opening a passage on the evidence workspace, triggering a simulated withdrawal (`409` or stale verification response) on the next active-view refresh or window focus, and confirming all withdrawn text and active badges disappear immediately from every visible panel and in-memory state.

**Acceptance Scenarios**:

1. **Given** a staff user has both a verified answer and its cited evidence side-drawer open on the chat workspace, **When** active-view verification reports the answer stale or withdrawn, **Then** the workspace immediately closes and clears the evidence side-drawer alongside wiping the answer guidance, quotes, citations, and critical fields.
2. **Given** a staff user leaves an evidence side-drawer open without triggering an answer refresh, **When** the 60-second refresh interval or window focus revalidation detects the viewed passage is withdrawn or inaccessible, **Then** the side-drawer wipes the passage text from memory and blocks rendering of withdrawn or tombstoned text.
3. **Given** a user searches passages on the evidence workspace and opens a passage detail, **When** active-view refresh detects that passage was withdrawn, **Then** both the detail panel and matching search result cards immediately purge the withdrawn text and `"effective"` status indicator, and active search results revalidate or clear on refresh without looping infinitely on direct terminal errors.

---

### User Story 2 - Fail-Closed Query Errors, Emergency Disable Visibility & RBAC Safeguards (Priority: P1)

Staff and operators need fail-closed behavior whenever authority verification or emergency controls block answering, accurate error explanations across authentication/permission/quota failures, and consistent two-step confirmation for destructive policy withdrawal (`INV-02`, `OPS 05`, `SEC 01`).

**Why this priority**: Showing a previously generated answer after a `503` authority outage, displaying a green verified badge during emergency disable, allowing one-click withdrawal without confirmation, or misreporting quota exhaustion as a concurrent-session error directly compromises operational safety for Gate G2.

**Independent Test**: Can be fully tested by simulating `503`/`403`/`401`/`429` responses, activating emergency disable, testing reader vs privileged role controls on chat and admin views, and verifying withdrawal transitions require explicit two-step confirmation.

**Acceptance Scenarios**:

1. **Given** a staff user already has a rendered answer on the chat workspace and submits a new query, follow-up, or regenerate request, **When** the server returns an authority-unavailable, access-denied, session-expired, or network error, **Then** the prior answer and any open evidence drawer are cleared immediately and replaced by a fail-closed notice directing the user to manual lookup and owner referral.
2. **Given** an administrator enables emergency disable, **When** any authenticated user opens or focuses the application shell, **Then** the top status indicator switches from verified to emergency-locked and displays direct links to manual evidence search and owner referrals; stewards viewing the operations tab see read-only emergency status including last-updated metadata.
3. **Given** a reader or independent evaluator opens the chat workspace, **When** query controls render, **Then** the future-effective preview option is hidden or unavailable for non-privileged roles; and on the administration workspace, transitioning a policy to withdrawn always requires explicit two-step confirmation.
4. **Given** an API request fails with HTTP `401`, `403`, or `429`, **When** the interface formats the error message, **Then** it preserves specific server explanations so monthly quota exhaustion is distinguished from concurrent-session limits, login credential failure is distinguished from session expiry, and specific permission denials remain visible.

---

### User Story 3 - Historical Superseded Search & Gate G3 Effort Completeness (Priority: P1)

Readers need to look up historical superseded policies by effective date on the evidence workspace, and pilot staff plus independent evaluators need full Gate G3 effort outcome recording and A/B arm visibility (`DAT 04`, Gate G3 RFP requirements).

**Why this priority**: Without a historical date selector, readers receive zero results for superseded policies on the live service; without recording unused/abandoned answers or viewing pilot arm assignments, Gate G3 effort reduction measurements are incomplete.

**Independent Test**: Can be fully tested by selecting the superseded filter with a historical date on the evidence workspace, logging all four effort outcomes (including unused/abandoned) on the chat workspace while blocking `resolved` on stale answers, and filtering/viewing pilot arms in the pilot effort audit table.

**Acceptance Scenarios**:

1. **Given** a reader selects the superseded or all-status filter on the evidence workspace and chooses a historical date, **When** they search, **Then** the chosen historical date is forwarded with historical mode enabled so applicable superseded versions are returned.
2. **Given** a pilot staff member completes or abandons a lookup on the chat workspace, **When** they record effort in the effort bar, **Then** all four Gate G3 outcomes (`resolved`, `needs_referral`, `manual_lookup_needed`, `unused_or_abandoned`) are selectable, `resolved` is disabled when the answer is stale, and manual rework minutes outside `[0, 120]` display inline validation feedback rather than being silently altered.
3. **Given** an independent evaluator or administrator reviews pilot effort logs on the administration workspace, **When** they inspect or filter the log table, **Then** they can view and filter by pilot arm (`arm_a_manual` vs `arm_b_ckpa`).

---

### User Story 4 - Data Minimization Parity, Contract Alignment & Route Lifecycle Stability (Priority: P2)

Staff and policy owners need consistent Vietnamese personal-data screening across every free-text submission form, accurate display of referral audit trails and critical field types, and responsive, race-free navigation across all workspace tabs (`SEC 02`, `KNW 05`).

**Why this priority**: Unscreened referral/feedback text boxes risk storing customer personal identifiers, misaligned regexes trigger unexpected rejections or false blocks on VND amounts, and stale fetches or 1Hz re-renders degrade usability during the 20-day pilot.

**Independent Test**: Can be fully tested by entering Vietnamese mobile/landline numbers, emails, IDs, and 10-digit VND amounts across chat, referral, and feedback forms, creating/updating referrals with full audit metadata, and navigating tabs as non-privileged and privileged users without spurious `403` errors or stale UI state.

**Acceptance Scenarios**:

1. **Given** a user enters Vietnamese landline/mobile numbers, email addresses, or 9-/12-digit national IDs in chat, referral, or feedback forms, **When** client-side screening runs, **Then** personal identifiers trigger consistent warnings while 10–11 digit monetary figures are not falsely flagged as national IDs, and referral update operations also screen/warn against personal data server-side.
2. **Given** a user escalates an answer from the chat workspace or inspects tickets on the referrals workspace, **When** a referral is created or viewed, **Then** hold reason, owner role, minimal context, and a valid summary meeting minimum length rules are transmitted, and responder/closer actor and timestamps are displayed accurately.
3. **Given** a non-privileged user opens the feedback tab or an operator submits a confirmation dialog that returns an error, **When** the UI updates, **Then** non-privileged users do not trigger unauthorized admin-only fetches, out-of-order tab responses are ignored, confirmation errors remain visible inside the dialog, and expired sessions redirect with a clear explanation.

---

### User Story 5 - End-to-End Test Contract Fidelity & Documentation Parity (Priority: P2)

Engineering and QA reviewers need automated end-to-end tests whose mocked identities, schemas, and Base Scope caps match live server rules, plus regression coverage for all critical safety fixes and synchronized frontend documentation.

**Why this priority**: Inaccurate E2E mocks (forbidden dual roles, invalid critical-field types, inflated Base Scope caps) previously hid real live-backend contract mismatches.

**Independent Test**: Can be fully tested by running the full automated type-check, lint, static safety, production build, and expanded Playwright end-to-end suite with zero failures and verifying frontend documentation matches the updated behavior.

**Acceptance Scenarios**:

1. **Given** the automated E2E suite executes, **When** mocked profiles, critical fields, retrieval responses, and quota summaries are verified against live Base Scope rules, **Then** all mocks obey role separation rules, valid field enums, and `20` users / `5` sessions / `300` passages caps, and new E2E tests verify active-view withdrawal drawer/list cleanup, `503` fail-closed behavior, emergency-disable status display, unused effort logging, and distinct `401`/`429` error messages.
2. **Given** all hardening changes are complete, **When** reviewers inspect frontend architecture and operations documentation, **Then** active-view containment, emergency-disable visibility, historical date search, and Gate G3 effort controls are accurately documented.

---

### Edge Cases

- What happens when an answer on the chat workspace becomes stale while the user has already opened the evidence side-drawer and typed partial notes in the effort bar? The drawer MUST close and wipe its content, the answer MUST blank all guidance/quotes/citations/critical fields/secondary warnings, and the `"resolved"` effort outcome MUST be disabled while still permitting `"manual_lookup_needed"` or `"unused_or_abandoned"`.
- What happens when an authenticated user opens a direct evidence link to a passage that returns `403`, `404`, or `409` on initial load? The interface MUST show the fail-closed state once and MUST NOT continue polling every 60 seconds or on every window focus.
- What happens when a user switches from raw scope text containing a non-standard branch value back to the dropdown scope editor? The dropdown MUST preserve and display the custom value rather than silently showing `"All"` while submitting a different value.
- What happens when an answer's original question is 2–4 characters long and the user clicks Escalate to Owner Referral? The interface MUST build a compliant summary of at least 5 characters (including task/question context) instead of failing with a validation error.
- What happens when the emergency-disable status check fails transiently on shell mount? The workspace MUST avoid showing a misleading verified badge (showing degraded/unverified status instead) without locking users out of manual fallback links.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: When active-view revalidation marks an answer stale or withdrawn on the chat workspace, the system MUST immediately close and clear any open evidence side-drawer and wipe all answer guidance, verbatim quotes, citations, critical fields, missing facts, uncertainty notes, cap warnings, and optional context records from state.
- **FR-002**: The evidence side-drawer MUST run independent 60-second and window-focus/visibility revalidation while open, clear passage text on `409`/`403` or withdrawn/tombstoned status, and never render passage text when status is withdrawn or tombstoned.
- **FR-003**: On the evidence workspace, detecting a withdrawn or inaccessible passage MUST strip passage content from in-memory state, immediately redact or purge matching items from visible search results, revalidate or clear active search results on 60-second/focus refresh, and halt background polling after terminal `403`/`404`/`409` errors on direct passage loads.
- **FR-004**: On the chat workspace, when a query, follow-up, or regenerate request fails with `503`, `403`, `401`, or a network error, the system MUST clear any previously displayed answer and open evidence drawer and display a fail-closed guidance panel linking to manual evidence lookup and owner referral.
- **FR-005**: The answer renderer MUST independently refuse to render critical fields, citations, or verbatim quotes whenever an answer package has status `stale`.
- **FR-006**: The application shell MUST query emergency-disable status on authenticated load and focus, update the top status indicator to reflect emergency-locked or degraded state accurately, show a manual-fallback banner when locked, allow stewards read-only access to emergency status on the administration operations tab, and receive last-updated timestamp and actor metadata from the backend emergency-disable status endpoint.
- **FR-007**: The chat workspace MUST restrict the future-effective preview option exclusively to privileged roles (`policy_owner`, `steward`, `administrator`) and reset it when switching profiles.
- **FR-008**: Transitioning a policy version to `withdrawn` from the administration lifecycle control MUST require explicit two-step confirmation (or direct operators to the adjacent two-step instant withdrawal dialog), and confirmation dialogs MUST display request errors visibly without being obscured behind modal backdrops.
- **FR-009**: Client error formatting MUST parse server error details before generating `401`, `403`, and `429` messages so monthly quota exhaustion is distinguished from concurrent-session limits, invalid login credentials are distinguished from expired sessions, and specific permission denial reasons remain intact.
- **FR-010**: The evidence workspace MUST provide an optional historical effective-date selector when filtering superseded or all-status policies and forward the selected date to search requests so readers can retrieve historical superseded versions.
- **FR-011**: The pilot effort bar MUST support all four Gate G3 outcomes (`resolved`, `needs_referral`, `manual_lookup_needed`, `unused_or_abandoned`), disable `resolved` when the answer is stale, and validate manual rework minutes inline within `[0, 120]`; the administration pilot effort audit view MUST display and filter by `pilot_arm` (`arm_a_manual`, `arm_b_ckpa`).
- **FR-012**: Client-side Vietnamese personal-data detection MUST match server-side phone (including `024`/`028` landlines and `84...`), email, and 9-/12-digit ID rules without false-flagging 10–11 digit currency values; referral and feedback forms MUST surface client-side personal-data warnings, and backend referral update operations MUST screen/redact personal data on `owner_response` and `resolution_note`.
- **FR-013**: Frontend data contracts MUST align strictly with backend schemas for critical field enums (`CriticalFieldType`, `ComparisonOperator`), full referral audit metadata (`owner_role`, `minimal_context`, `hold_reason`, `owner_responded_at`, `responded_by`, `closed_at`, `closed_by`), escalation payload completeness/minimum lengths, and input character limits matching backend constraints.
- **FR-014**: The referrals workspace MUST gate admin-only feedback candidate/topic fetches by role and discard stale out-of-order tab responses; the login and shell auth lifecycle MUST synchronize auth-state changes and explain expired-session redirects; the effort timer hook MUST avoid re-rendering unrelated chat controls every second, and raw-to-dropdown scope switching MUST preserve unrecognized custom scope values.
- **FR-015**: Automated end-to-end test mocks MUST conform strictly to live role separation (`RULE-11-04`), valid field enums, Base Scope caps (`20`/`5`/`300`), and date-aware superseded filtering, and include regression coverage for active-view withdrawal drawer/list containment, `503` fail-closed clearing, emergency-disable display, `unused_or_abandoned` effort logging, and distinct `401`/`429` error messages.
- **FR-016**: All six mandatory invariants (`INV-01..INV-06`), Base Scope boundaries (optional context import disabled, pre-verification streaming disabled), zero unsafe DOM rendering patterns, and valid automated test script configuration MUST remain strictly satisfied.
- **FR-017**: Frontend architecture and operations documentation MUST be updated to reflect the hardened active-view containment, emergency-disable shell indicator, historical date filter, and Gate G3 effort controls.

### Key Entities *(include if feature involves data)*

- **Active-View Containment State**: Synchronized client state across chat answers, open evidence side-drawer, and evidence search results guaranteeing withdrawn/tombstoned content is purged from both DOM and memory within one refresh cycle (`<= 60s`) or window focus.
- **Emergency Disable Status Payload**: Live operational lock snapshot (`disabled`, `reason`, `fallback_mode`, `updated_at_vn`, `actor_id`) exposed to all authenticated users for top-bar status rendering and read-only steward inspection.
- **Pilot Effort Record (Gate G3 UI)**: Structured time and outcome telemetry (`lookup_seconds`, `verify_seconds`, `manual_rework_seconds`, `outcome` in 4 allowed values, `pilot_arm` in 2 arms, PII-free `note`) captured via EffortBar and audited in Admin Tab 4.
- **Referral Escalation & Audit Record**: Internal escalation payload and response view combining escalation context (`hold_reason`, `owner_role`, `minimal_context`, `question_summary`) with audit trail fields (`responded_by`, `owner_responded_at`, `closed_by`, `closed_at`).
- **Vietnamese PII Pattern Profile**: Canonical regex set aligned between frontend and backend detecting VN mobile/landline numbers, email addresses, and exact 9-digit or 12-digit national IDs without colliding with 10–11 digit VND figures.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: `100%` of simulated active-view withdrawal events (`409` / `stale=true`) purge withdrawn text and active status badges from chat answers, open evidence drawers, and evidence search result cards immediately with `0` residual withdrawn content rendered.
- **SC-002**: `100%` of simulated `503`/`403`/`401` failures during chat query/follow-up/regenerate clear prior answers and display manual fallback actions, and `100%` of emergency-disable activations switch the workspace status indicator to emergency-locked.
- **SC-003**: `0` unauthorized UI controls (`allow_future_preview` for non-privileged roles, 1-click `withdrawn` transition without confirmation, unguarded Feedback admin fetches for readers) remain exposed across workspace routes.
- **SC-004**: Readers searching superseded policies with a historical date retrieve matching historical versions against live semantics, and pilot staff can record all `4` Gate G3 outcomes (`including unused_or_abandoned`) while evaluators filter by both pilot arms.
- **SC-005**: Client and server PII regex profiles produce `100%` matching detection outcomes across Vietnamese mobile, landline (`024`/`028`), email, 9-/12-digit ID, and 10–11 digit VND currency test cases.
- **SC-006**: `100%` of automated Frontend and Backend quality gates (type-checking, linting, static safety contract, production build, expanded Playwright E2E suite, backend regression tests, and documentation link check) pass with `0` errors or warnings.

## Assumptions

- Scope focuses on closing all `2` CRITICAL, `5` HIGH, and core MEDIUM security/contract/UX defects identified in the Frontend audit, plus minimal server-side contract parity fixes (returning emergency-disable timestamp/actor metadata and screening personal identifiers on referral updates).
- Decomposition of the four largest Frontend page/renderer files into smaller sub-components remains deferred post-G2 to minimize diff churn and keep changes targeted to verified defects.
- Base Scope (`M`) boundaries remain unchanged (optional context import stays disabled, no pre-verification streaming, no persistent browser storage of sensitive policy content or authentication tokens).
