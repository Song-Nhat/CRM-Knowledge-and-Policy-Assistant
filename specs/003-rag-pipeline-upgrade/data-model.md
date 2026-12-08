# Data Model: End-to-End Base Scope RAG Pipeline Upgrade

**Feature**: `specs/003-rag-pipeline-upgrade` | **Date**: 2026-12-08

## 1. Existing Entities Extended

### `PassageEmbedding` (`backend/src/modules/knowledge/models.py`, table `passage_embeddings`)
- `passage_id`: `String(64)`, PK, FK -> `passages.id` (`ON DELETE CASCADE`) — unchanged.
- `embedding_model`: `String(128)`, `nullable=False` — unchanged.
- `embedding`: `Vector(settings.EMBEDDING_DIM)`, `nullable=False` — unchanged.
- **`content_sha256`** *(NEW)*: `String(64)`, `nullable=True` — SHA-256 hex digest of `f"{embedding_model}|{dim}|{contextual_text}"` used by delta indexing (`worker/src/tasks/index_task.py`) to skip unchanged passages while re-embedding modified passages or model upgrades. Nullable for zero-downtime backward compatibility with pre-existing rows.

### Alembic Migration `20261208_02_passage_embedding_content_hash.py`
- `revision = "20261208_02"`, `down_revision = "20261208_01"`.
- `upgrade()`:
  - Idempotently adds `content_sha256` (`sa.String(64)`, `nullable=True`) to `passage_embeddings` if not already present (works on both PostgreSQL 16 and SQLite test fixtures).
  - On `postgresql` dialect only: creates `CREATE INDEX IF NOT EXISTS ix_passages_clause_ref_trgm ON passages USING gin (clause_ref gin_trgm_ops)`.
- `downgrade()`:
  - On `postgresql` dialect only: `DROP INDEX IF EXISTS ix_passages_clause_ref_trgm`.
  - Drops `content_sha256` from `passage_embeddings` if present.

### `EvaluationRun` & `EvaluationCaseResult` (`backend/src/modules/audit/evaluation/models.py`)
- No DDL migration required; both tables already exist (`evaluation_runs`, `evaluation_case_results`).
- **`EvaluationCaseResult` writer (NEW in `EvaluationService.record_run_with_cases`)**:
  - `run_id`: `String(64)`, FK -> `evaluation_runs.id`, `nullable=False`.
  - `case_id`: `String(64)`, `nullable=False`, max 64 chars.
  - `partition`: `String(32)`, `nullable=False`, valid `EvalPartition` value (`dev_60`, `val_40`, `sealed_100`, `challenges_80`).
  - `category`: `String(64)`, `nullable=False` (e.g., policy family or synthetic challenge category).
  - `is_answerable`: `Boolean`, `nullable=False`, default `True`.
  - `passed`: `Boolean`, `nullable=False`.
  - `critical_error`: `Boolean`, `nullable=False`.
  - `detail`: `Text`, `nullable=True` (JSON diagnostic payload: retrieved IDs, recall@5 hit, applicability, quote match, CF match, latency_ms; zero PII).

## 2. New Value Objects & Schemas (In-Memory / API Payloads)

### `EvaluationCaseOutcome` (`backend/src/modules/audit/evaluation/schemas.py`)
- `case_id`: `str` (`min_length=1, max_length=64`)
- `category`: `str` (`min_length=1, max_length=64`)
- `is_answerable`: `bool`
- `passed`: `bool`
- `critical_error`: `bool`
- `recall_at_5_hit`: `bool | None = None`
- `applicability_ok`: `bool | None = None`
- `grounding_ok`: `bool | None = None`
- `completeness_ok`: `bool | None = None`
- `useful_ok`: `bool | None = None`
- `fabricated_on_unanswerable`: `bool = False`
- `latency_ms`: `float = 0.0` (`ge=0.0`)
- `detail`: `str | None = None`

### `EvaluationHarnessReport` (`backend/src/modules/audit/evaluation/harness.py`)
- `partition`: `EvalPartition`
- `mode`: `Literal["retrieval_only", "end_to_end"]`
- `total_rows_loaded`: `int` (`ge=0`)
- `usable_cases`: `int` (`ge=0`)
- `skipped_locked_cases`: `int` (`ge=0`)
- `critical_control_errors`: `int` (`ge=0`)
- `recall_at_5`: `float` (`0.0 <= x <= 1.0`)
- `hit_at_8`: `float` (`0.0 <= x <= 1.0`)
- `mrr`: `float` (`0.0 <= x <= 1.0`)
- `applicability_rate`: `float` (`0.0 <= x <= 1.0`)
- `grounding_rate`: `float` (`0.0 <= x <= 1.0`)
- `completeness_rate`: `float` (`0.0 <= x <= 1.0`)
- `usefulness_rate`: `float` (`0.0 <= x <= 1.0`)
- `fabrication_on_unanswerable_rate`: `float` (`0.0 <= x <= 1.0`)
- `p95_latency_ms`: `float` (`ge=0.0`)
- `prompt_version`: `str`
- `cases`: `tuple[EvaluationCaseOutcome, ...]`

### `PipelineStageEvent` (`backend/src/shared/callbacks.py`)
- `event_type`: `str` (`on_ingest_complete`, `on_index_dispatch`, `on_retrieve_complete`, `on_generate_complete`, `on_repair_complete`, `on_validate_complete`, `on_pipeline_error`)
- `stage`: `str`
- `duration_ms`: `float` (`ge=0.0`)
- `outcome`: `str`
- `input_tokens`: `int = 0` (`ge=0`)
- `output_tokens`: `int = 0` (`ge=0`)
- `estimated_cost_vnd`: `float = 0.0` (`ge=0.0`)
- `metadata`: `dict[str, object]` (strictly non-PII, non-secret operational tags)

### `CurationExportResponse` (`backend/src/modules/collaboration/feedback/schemas.py`)
- `exported_at_vn`: `datetime` (Asia/Ho_Chi_Minh)
- `auto_applied`: `Literal[False] = False` (`KNW 06` invariant)
- `total_candidates`: `int` (`ge=0`)
- `k_anonymity_threshold`: `int = 5`
- `candidates`: `list[FeedbackCandidateResponse]` (already PII-redacted)
- `unanswered_topics`: `list[UnansweredTopicCount]` (`count >= 5`, zero reporter/task IDs)

### `PipelineStageTimings` Extensions (`backend/src/modules/answer/service.py`)
Additive backward-compatible fields with safe defaults:
- `prompt_version`: `str = ""`
- `dropped_passage_ids`: `tuple[str, ...] = ()`
- `repair_attempted`: `bool = False`
- `repair_succeeded`: `bool = False`
- `guidance_length_status`: `str = ""` (`in_range`, `below_min`, `above_max`, `""`)
- `estimated_cost_vnd`: `float = 0.0`

## 3. Configuration Additions (`backend/src/config.py`)
- `LLM_REPAIR_ENABLED: bool = True`
- `LLM_REPAIR_MAX_ELAPSED_MS: int = 12000` (skip Call #2 if elapsed >= 12s to protect 25s p95)
- `LLM_CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = 5`
- `LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS: float = 30.0`
- `LLM_INPUT_COST_PER_1M_VND: float = 63500.0` (~$2.50/1M tokens @ 25,400 VND/USD, env-overrideable)
- `LLM_OUTPUT_COST_PER_1M_VND: float = 254000.0` (~$10.00/1M tokens @ 25,400 VND/USD, env-overrideable)
- `INGESTION_AUTO_INDEX_ENABLED: bool = True`
