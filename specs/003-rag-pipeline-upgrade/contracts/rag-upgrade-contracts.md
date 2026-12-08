# Interface Contracts: End-to-End Base Scope RAG Pipeline Upgrade

**Feature**: `specs/003-rag-pipeline-upgrade` | **Date**: 2026-12-08

## 1. Shared Module Ports (`backend/src/shared/contracts.py`)

### New Port: `IndexingDispatchPort`
Decouples `IngestionService` (Knowledge BC) from Celery worker transport so unit tests and production deployments inject cleanly without circular imports:

```python
@runtime_checkable
class IndexingDispatchPort(Protocol):
    def enqueue_document_versions(self, document_version_ids: Sequence[str]) -> int: ...
```

### Extended Value Object: `LLMGenerationResult` (backward-compatible defaults)
Existing fields remain unchanged. Additive optional fields:
- `dropped_passage_ids: tuple[str, ...] = ()`
- `prompt_version: str = ""`
- `estimated_input_tokens: int = 0`

### Frozen Schema Guarantee: `AnswerPackage` (`backend/src/modules/answer/schemas.py`)
`AnswerPackage` (`model_config = ConfigDict(extra="forbid")`) is **NOT** altered in JSON shape. All new operational telemetry is surfaced via HTTP response headers and `AuditLog.metadata_json`; dropped-passage warnings also append clearly to `AnswerPackage.uncertainty_note` when non-empty.

## 2. HTTP Response Headers (`/api/v1/answer`, `/follow-up`, `/regenerate`)

Existing headers (preserved):
- `X-CKPA-Input-Tokens`
- `X-CKPA-Output-Tokens`
- `X-CKPA-Stage-Timings-Ms`
- `X-CKPA-Silent-Truncation`: `"false"` (always false — pruned passages are explicitly listed in `X-CKPA-Dropped-Passages` and `uncertainty_note`)

Additive headers:
- `X-CKPA-Prompt-Version`: deterministic prompt hash (e.g., `v1-a1b2c3d4e5f6`)
- `X-CKPA-Dropped-Passages`: comma-separated dropped passage IDs (empty string when none)
- `X-CKPA-Guidance-Length-Status`: `in_range` | `below_min` | `above_max` | `na`
- `X-CKPA-Repair-Attempted`: `"true"` | `"false"`
- `X-CKPA-Estimated-Cost-Vnd`: numeric string rounded to 2 decimals

## 3. HTTP Endpoints

### Existing Evaluation Endpoints Extended (`backend/src/modules/audit/evaluation/router.py`)
- `POST /api/v1/evaluation/runs` — unchanged contract; `EvaluationService.record_run_with_cases()` additionally persists `EvaluationCaseResult` rows when case outcomes are provided.
- `GET /api/v1/evaluation/runs/{run_id}/cases` *(NEW)* — returns per-case `EvaluationCaseResult` list for a run after enforcing `ensure_partition_access(current_user, run_partition)` (Chinese Wall).

### New Manual Curation Export Endpoint (`backend/src/modules/collaboration/feedback/router.py`)
- `GET /api/v1/feedback/curation-export` *(NEW)*
  - Roles: `STEWARD`, `POLICY_OWNER`, `ADMINISTRATOR` (`403` for `READER`).
  - Response (`200`): `CurationExportResponse` with `auto_applied: false`, PII-redacted `candidates`, and k-anonymous (`k >= 5`) `unanswered_topics`.

### Follow-Up Context Carryover Contract (`POST /api/v1/answer/follow-up`)
- Caller passes `AnswerQueryRequest` with `task_id` of an existing owned task.
- Ownership mismatch -> `403 TASK_OWNERSHIP_FORBIDDEN` (existing guard preserved).
- If caller omits custom `scope` (leaves default all-wildcard scope) or `governing_date` (`None`), server carries forward `scope` and `governing_date` from the most recent owned `AnswerPackageRecord` under `task_id`, and includes the sanitized prior `original_question` inside `<previous_question>` in the untrusted XML envelope.
- Server **NEVER** copies prior `guidance_text`, `citations`, or `critical_fields` into the new turn; Layer 2/3/5 execute fresh against live authoritative DB state.

## 4. Worker Task Contracts

### `worker/src/tasks/index_task.py:index_passages(document_version_id: str)`
- Return payload retains all existing keys (`document_version_id`, `status`, `indexed_count`, `deleted_count`, `embedding_model`, `embedding_dim`, `indexed_at`) and adds:
  - `skipped_unchanged_count: int`
  - `failed_count: int`

### `worker/src/tasks/eval_task.py:run_evaluation(run_id: str, partition: str, dataset_path: str | None = None, mode: str = "retrieval_only")`
- Rejects `sealed_100` unless explicitly authorized via independent evaluator context.
- Executes the two-layer harness (`retrieval_only` or `end_to_end`) and returns structured metrics (`usable_cases`, `skipped_locked_cases`, `recall_at_5`, `hit_at_8`, `mrr`, `critical_control_errors`, `passed_thresholds`, `completed_at_vn`).
