# Quickstart Validation Guide: Architecture Hardening & Boundary Cleanup

**Feature**: `001-architecture-hardening`
**Date**: 2026-12-08
**Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/ports-and-apis.md](./contracts/ports-and-apis.md)

## Prerequisites

- Working directory: repository root (`c:\Users\N07\Documents\GitHub\CRM-Knowledge-and-Policy-Assistant`)
- Shell: Windows PowerShell 5.1
- Python environment with `pytest`, `ruff`, `mypy`, `alembic` available (`python` on `PATH` or active environment).

## 1. Targeted Architecture Hardening Tests

Run the new architecture hardening verification suite (boundary acyclicity, `RetrievalPort` signature dispatch, fallback Redis cache epoch bump, fail-safe runtime embedding, migration DDL guard, and direct `ValidationService.verify_stored_answer_state`):

```powershell
Set-Location backend
python -m pytest tests/core/test_architecture_hardening.py tests/core/test_architecture_contracts.py tests/domain/test_change_impact_and_feedback.py tests/domain/test_domain_services_hardening.py tests/core/test_sec06_hardening.py -q
```

**Expected Outcome**: 100% PASS with zero skipped critical assertions.

## 2. Full Backend, Worker, Lint & Typecheck Suite

```powershell
# Backend lint + mypy + worker syntax compile
.\dev.ps1 lint

# CSV template contract validation
.\dev.ps1 check-csv

# Full backend pytest suite
.\dev.ps1 test

# Worker unit tests
python -m pytest worker/tests -q
```

**Expected Outcome**: Exit code `0` on all commands; zero Ruff errors, zero Mypy errors, zero test regressions.

## 3. Static Boundary & Documentation Parity Check

Verify:
1. `0` imports from `src.modules.answer` inside `backend/src/modules/knowledge/`.
2. `0` imports from `src.modules.knowledge.retrieval.models` inside `backend/src/modules/policy/`.
3. `0` `isinstance(..., RetrievalService)` checks inside `backend/src/modules/answer/`.
4. `0` `sqlalchemy` imports inside `backend/src/modules/answer/validation/router.py`.
5. `0` broken Markdown links across `README.md` and `docs/*.md`, and Chinese Wall CI guard passes.
