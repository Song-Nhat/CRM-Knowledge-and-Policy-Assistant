# Quickstart Validation Guide: Frontend Gate G2/G3 Hardening & Contract Parity

**Feature**: `002-frontend-hardening`
**Date**: 2026-12-08
**Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/frontend-backend-contracts.md](./contracts/frontend-backend-contracts.md)

## Prerequisites

- Working directory: repository root (`c:\Users\N07\Documents\GitHub\CRM-Knowledge-and-Policy-Assistant`)
- Branch: `fix/frontend-g2-hardening`
- Node.js 20+ (with `frontend/node_modules` installed) and Python 3.12+ (with `pytest`, `ruff`, `mypy`).

## 1. Frontend Typecheck, Lint, Static Safety & Production Build

```powershell
Push-Location frontend
npx tsc --noEmit
if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
npm run lint
if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
npm run build
Pop-Location
```

**Expected Outcome**: Exit code `0`, `0` TypeScript errors, `0` ESLint warnings/errors, all Next.js routes build cleanly.

## 2. Frontend Unit & Playwright E2E Suites

```powershell
Push-Location frontend
npm test
if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
npm run test:e2e
Pop-Location
```

**Expected Outcome**:
- `npm test` verifies `detectSuspectedPii` parity (VN mobile/landline/email/9-&12-digit IDs/non-ID VND figures) and `formatApiError` (`401`/`403`/`409`/`429`/`503` differentiation) with `0` failures.
- `npm run test:e2e` passes all existing + new regression specs (`EvidenceDrawer` stale close, `/evidence` `409` searchResults redaction & polling stop, `/chat` `503` fail-closed clear, Emergency Disable shell badge, `EffortBar` 4 outcomes & stale lock, `/admin` `pilot_arm` & 2-step `withdrawn` confirmation, `reader` historical superseded date search).

## 3. Backend Parity & Regression Verification

```powershell
.\dev.ps1 lint
python -m ruff check backend worker
Push-Location backend
python -m pytest tests/ops/test_emergency_fallback.py tests/domain/test_referrals_workflow.py tests/core/test_architecture_hardening.py -q
Pop-Location
```

**Expected Outcome**: Exit code `0`; `GET /api/v1/admin/emergency-disable` returns `updated_at_vn` & `actor_id`, `PATCH /api/v1/referral/{id}` redacts suspected PII on `owner_response`/`resolution_note`, and zero regressions across existing suites.
