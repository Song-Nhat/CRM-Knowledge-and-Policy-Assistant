# Quickstart Validation Guide: End-to-End Base Scope RAG Pipeline Upgrade

**Feature**: `specs/003-rag-pipeline-upgrade` | **Date**: 2026-12-08

## Prerequisites

- Python 3.12 virtualenv at `backend/.venv` with dev dependencies (`pytest`, `ruff`, `mypy`)
- Approved G1 corpus in `data/g1/full/` and non-leaking DEV dataset in `data/eval/60_dev_tasks_nonleaking_clean_pii.csv`
- Optional external handoff directory `../ckpa-dev-val-eval` (`dev_60.csv`, `val_40.csv`)

## 1. Static Quality, Architecture Boundary & Migration Checks

Run from repository root:

```powershell
cd backend
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src
.\.venv\Scripts\python.exe -m compileall -q src
cd ..\worker
..\backend\.venv\Scripts\ruff.exe check .
..\backend\.venv\Scripts\python.exe -m compileall -q src
```

Expected: `0` ruff errors, `0` mypy errors, `0` compileall errors.

## 2. Two-Layer Offline RAG Evaluation Baseline & Verification (US1)

Run retrieval-only and end-to-end harness tests (zero external API keys required; Chinese Wall enforced):

```powershell
cd backend
.\.venv\Scripts\pytest.exe tests/eval/test_rag_eval_harness.py -v
```

Expected:
- Skips `[LOCKED]` placeholder rows transparently if pointed at `ckpa-dev-val-eval`, reporting `usable_cases` and `skipped_locked_cases`.
- Achieves `Recall@5 >= 92%` on unlocked DEV/VAL + all-11-doc synthetic corpus fixtures with `0` RBAC/withdrawn/future/attachment leaks.
- Persists `EvaluationRun` and `EvaluationCaseResult` rows and blocks build roles from `sealed_100`.

## 3. Delta Indexing & Vietnamese Hybrid Retrieval Tests (US2)

```powershell
cd backend
.\.venv\Scripts\pytest.exe tests/domain/test_retrieval_hybrid_upgrade.py tests/domain/test_ingestion.py -v
cd ..\worker
..\backend\.venv\Scripts\pytest.exe tests/test_worker_tasks_real.py tests/test_delta_indexing.py -v
```

Expected:
- Unicode NFC normalization applied on CSV ingest; `IndexingDispatchPort` receives changed `document_version_id`s after commit.
- Unchanged passages skipped via `content_sha256`; individual fallback isolates single-item embedding errors.
- Short CRM abbreviations (`kh`, `ck`, `hd`, `bh`) match on word boundaries only; negations preserved; graceful fallback when query embeddings are unavailable.

## 4. Bounded Repair, Token Budget, Resilience, Cost & Follow-Up Tests (US3)

```powershell
cd backend
.\.venv\Scripts\pytest.exe tests/answer/test_rag_repair_and_budget.py tests/core/test_ai_gateway_json_contract.py tests/answer/test_citation_ux_and_cache.py -v
```

Expected:
- Recoverable Call #1 citation/format/CF-omission errors repaired cleanly on Call #2 and re-verified at Layer 5 (`llm_calls_used == 2`).
- Security, RBAC, prompt-leak, conflict, and withdrawal failures fail closed immediately with `llm_calls_used <= 1` (never repaired).
- Oversized passage sets surface explicit `X-CKPA-Dropped-Passages` and `uncertainty_note` (`X-CKPA-Silent-Truncation: false`).
- `X-CKPA-Prompt-Version`, `X-CKPA-Estimated-Cost-Vnd`, `X-CKPA-Guidance-Length-Status` populated accurately; follow-up carries forward owned scope/date safely without reusing stale answers.

## 5. Concurrency, Mid-Flight Withdrawal Race & Curation Export Tests (US4)

```powershell
cd backend
.\.venv\Scripts\pytest.exe tests/ops/test_rag_concurrency_and_withdrawal_race.py tests/domain/test_change_impact_and_feedback.py -v
```

Expected:
- 5 concurrent users complete within `p95 <= 25s`; mid-flight withdrawal blocks `100%` of in-flight answers citing the withdrawn policy.
- Stage callback hooks capture timings/cost with zero PII; `GET /api/v1/feedback/curation-export` returns PII-redacted candidates (`auto_applied: false`) and `k >= 5` unanswered topics.
