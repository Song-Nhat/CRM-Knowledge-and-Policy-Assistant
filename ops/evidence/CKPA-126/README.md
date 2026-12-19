# CKPA-126 - Operational Evidence

**Session:** P02, 2026-12-18 (UTC+7)  
**Deadline:** 2026-12-18 23:30 UTC+7  
**Evidence generated:** 2026-12-18 19:28 UTC+7  
**Review corrections recorded:** 2026-12-19 07:19 UTC+7
**Evidence branch / commit:** `ops/CKPA-126-p02-batch-csv-purge-verify` / `02f90a8a365c3a0ef17ad2d7f0909475b389504e`
**Source data commit:** `86d3457880eb35f6eaeece83a7f5059cb3077a3a`
**Scope:** non-Sealed G1 corpus only. No Sealed content was accessed and no S4 evaluation telemetry was emitted.

## Result

The CSV reconciliation, withdrawn-answer stale block, scheduled-policy block, and <=5-minute purge checks passed against the live PostgreSQL, Redis, backend API, and Celery worker. Actual RAG answer generation is **UNVERIFIED** because ONNX retrieval/prewarm was disabled in the running backend; this limitation is recorded below and in `runtime-verification.json`.

## CSV import reconciliation

| Source | Batch ID | Schema | Expected | Accepted | Quarantined | Rejected | Mismatch |
|---|---|---:|---:|---:|---:|---:|---:|
| Passages | `cd9380e0aebd44298b1c85cff94cf00f` | 21 columns | 96 | 93 | 3 | 0 | 0 |
| Critical fields | `7f8948edf9034a6abea7f4a79ea6e6f5` | 23 columns | 40 | 40 | 0 | 0 | 0 |
| **Total** | | | **136** | **133** | **3** | **0** | **0** |

Both batches are `completed`, and each satisfies `Expected = Accepted + Quarantined`. The observed end-to-end import operation for both batches completed in **1.531 seconds** (OPS 01 limit: 1,800 seconds). The importer did not persist separate per-batch start/completion durations, so the recorded timing is explicitly for the combined two-batch operation. The three quarantined passage IDs are `PAS-040`, `PAS-066`, and `PAS-082`, as confirmed in the PR review's database cross-check. Input file hashes and schema widths are in `source-inputs.csv`; those hashes are computed from the source commit's LF Git-blob bytes. All evidence files are LF, and detailed reconciliation, timing scope, and quarantine IDs are in `batch-reconciliation.csv`.

## KNW 04 / OPS 05 runtime checks

- An isolated synthetic policy was withdrawn through the authenticated admin API (HTTP 200). Its Change Impact record is `IMP-267073C8B8864307`; it reports one stale answer and a 60-second active-view refresh interval.
- `/api/v1/validation/verify` rejected the withdrawn answer: `is_valid=false`, `stale=true`, and 0 verified citations.
- The real Celery task succeeded. Its measured purge duration was **0.096442 seconds** against a 300-second SLA (`within_sla=true`, `fail_closed_enforced=true`). The worker log is preserved in `celery-purge.log`.
- The test seeded two synthetic Redis cache keys and reverse-index memberships before withdrawal. The backend performs an immediate shared-cache purge before queuing Celery; accordingly, the worker result reported 0 remaining keys/sets to delete. A post-call Redis probe returned 0 for all eight test cache, index, and tombstone keys.
- Synthetic source, answer packages, and citations were removed after verification. The Change Impact record remains as the operational audit evidence and references the deleted synthetic fixture.

## Future-policy gate

The scheduled source `PV-002-V2` / `PAS-068` is effective at `2027-01-01 00:00:00+07:00`. Validation rejected its synthetic answer (`is_valid=false`, 0 verified citations) with an authoritative `scheduled` status reason.

## Final environment and data state

- Backend health and readiness returned HTTP 200; PostgreSQL and Redis dependencies were healthy. Celery worker was running.
- Runtime configuration reference: `docker-compose.yml`; only effective non-secret settings are recorded in this bundle.
- Alembic revision: `20261217_01 (head)`.
- Final corpus: 11 documents, 26 document versions, 93 passages, 40 critical fields, 2 import batches, and 3 quarantine rows.
- Final answer state: 0 answer packages, 0 answer citations, and 0 citations referencing withdrawn, scheduled, or future-effective policies.
- `ENABLE_O1_CONTEXT_IMPORT=false`, `LLM_ALLOW_TRAINING=false`, and `LLM_TELEMETRY_ENABLED=false`.
- ONNX retrieval and strict startup were disabled in the running backend; `/ready` reported `onnx_prewarm=disabled`. Consequently, this run proves the final validation gates, not semantic retrieval or user-facing answer generation.
- No tracked source files were changed. Pre-existing untracked worktree items were left untouched.

`runtime-verification.json` contains machine-readable results. `database-snapshot.csv` records the final measured counts. `SHA256SUMS.txt` contains hashes for the evidence files (excluding itself).
