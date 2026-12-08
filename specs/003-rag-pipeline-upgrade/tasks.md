---

description: "Executable task breakdown for End-to-End Base Scope RAG Pipeline Upgrade"
---

# Tasks: End-to-End Base Scope RAG Pipeline Upgrade

**Input**: Design documents from `specs/003-rag-pipeline-upgrade/`
**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/rag-upgrade-contracts.md`, `quickstart.md`

**Tests**: Included per Constitution Verification Before Completion gate and explicit acceptance criteria in `spec.md`.

**Organization**: Tasks are grouped by Foundational infrastructure and User Story (`US1`–`US4`) so each story can be implemented and validated independently.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story label (`[US1]`, `[US2]`, `[US3]`, `[US4]`)
- Every task includes exact file paths and cites constrained `data-model.md` fields where implemented.

---

## Phase 1: Setup & Foundational Prerequisites

**Purpose**: Shared configuration, ports, value objects, database migration, and cross-cutting helpers required across user stories.

- [x] T001 Add RAG upgrade configuration defaults (`LLM_REPAIR_ENABLED`, `LLM_REPAIR_MAX_ELAPSED_MS`, `LLM_CIRCUIT_BREAKER_*`, `LLM_INPUT_COST_PER_1M_VND`, `LLM_OUTPUT_COST_PER_1M_VND`, `INGESTION_AUTO_INDEX_ENABLED`) in `backend/src/config.py`
- [x] T002 [P] Add `IndexingDispatchPort` and backward-compatible `LLMGenerationResult` fields (`dropped_passage_ids`, `prompt_version`, `estimated_input_tokens`) per `contracts/rag-upgrade-contracts.md` in `backend/src/shared/contracts.py`
- [x] T003 [P] Create contextual passage text and SHA-256 fingerprint helper (`build_contextual_passage_text`, `compute_embedding_content_sha256`) in `backend/src/shared/text_utils.py`
- [x] T004 [P] Create lightweight PII-free stage telemetry observer (`PipelineStageEvent` implementing `data-model.md` `PipelineStageEvent.duration_ms`, `PipelineStageEvent.input_tokens`, `PipelineStageEvent.output_tokens`, `PipelineStageEvent.estimated_cost_vnd`, plus `PipelineCallback` and `CallbackManager`) in `backend/src/shared/callbacks.py`
- [x] T005 [P] Add nullable `content_sha256` column (`data-model.md` `PassageEmbedding.content_sha256`) to `PassageEmbedding` ORM model in `backend/src/modules/knowledge/models.py`
- [x] T006 Create reversible, idempotent Alembic migration (`20261208_02`, revising `20261208_01`) adding `PassageEmbedding.content_sha256` (`data-model.md`) and PostgreSQL-guarded `ix_passages_clause_ref_trgm` GIN index in `backend/migrations/versions/20261208_02_passage_embedding_content_hash.py`

**Checkpoint**: Foundation ready — user story work (`US1`–`US4`) can proceed.

---

## Phase 2: User Story 1 - Two-Layer Automated RAG Evaluation & Baseline Measurement (Priority: P1) 🎯 MVP

**Goal**: Enable repeatable, zero-LLM-cost retrieval evaluation and end-to-end grounded evaluation over DEV/VAL + all-11-doc synthetic fixtures with per-case persistence and strict Chinese Wall enforcement.

**Independent Test**: Run `backend/.venv/Scripts/pytest.exe tests/eval/test_rag_eval_harness.py -v` and confirm locked rows are skipped transparently, both Layer A and Layer B compute all metrics, `EvaluationCaseResult` rows persist cleanly, and build roles are blocked from `sealed_100`.

### Implementation for User Story 1

- [x] T007 [P] [US1] Create zero-PII synthetic evaluation fixtures covering all 11 G1 docs, unanswerable queries, `DAT 05` conflicts, `SEC 01` RBAC denials, `KNW 04` withdrawals, `DAT 08` missing attachments, and `VN 01` unaccented/abbreviated queries in `backend/tests/eval/fixtures/synthetic_edge_cases.json`
- [x] T008 [P] [US1] Extend evaluation Pydantic schemas with `EvaluationCaseOutcome` (`data-model.md` `EvaluationCaseOutcome.case_id`, `EvaluationCaseOutcome.category`, `EvaluationCaseOutcome.latency_ms`) and `EvaluationCaseResultResponse` in `backend/src/modules/audit/evaluation/schemas.py`
- [x] T009 [US1] Implement `EvaluationService.record_run_with_cases()` and `list_run_cases()` persisting `EvaluationCaseResult` (`data-model.md` `EvaluationCaseResult.run_id`, `EvaluationCaseResult.case_id`, `EvaluationCaseResult.partition`, `EvaluationCaseResult.category`, `EvaluationCaseResult.is_answerable`, `EvaluationCaseResult.passed`, `EvaluationCaseResult.critical_error`, `EvaluationCaseResult.detail`) with Chinese Wall enforcement in `backend/src/modules/audit/evaluation/service.py`
- [x] T010 [US1] Add `GET /api/v1/evaluation/runs/{run_id}/cases` route with `ensure_partition_access` guard in `backend/src/modules/audit/evaluation/router.py`
- [x] T011 [US1] Implement two-layer `RagEvaluationHarness` (`run_retrieval_only`, `run_end_to_end`, locked-row `[LOCKED]` filtering, and `EvaluationHarnessReport` enforcing `data-model.md` `EvaluationHarnessReport.total_rows_loaded`, `EvaluationHarnessReport.usable_cases`, `EvaluationHarnessReport.skipped_locked_cases`, `EvaluationHarnessReport.critical_control_errors`, `EvaluationHarnessReport.recall_at_5`, `EvaluationHarnessReport.hit_at_8`, `EvaluationHarnessReport.mrr`, `EvaluationHarnessReport.applicability_rate`, `EvaluationHarnessReport.grounding_rate`, `EvaluationHarnessReport.completeness_rate`, `EvaluationHarnessReport.usefulness_rate`, `EvaluationHarnessReport.fabrication_on_unanswerable_rate`, `EvaluationHarnessReport.p95_latency_ms`) in `backend/src/modules/audit/evaluation/harness.py`
- [x] T012 [US1] Replace scaffold in `worker/src/tasks/eval_task.py` with executable two-layer evaluation runner enforcing Chinese Wall partition isolation
- [x] T013 [US1] Add comprehensive US1 tests (Layer A retrieval baseline, Layer B E2E, `[LOCKED]` row skipping, per-case persistence, Chinese Wall `403` on `sealed_100`) in `backend/tests/eval/test_rag_eval_harness.py`

**Checkpoint**: User Story 1 independently functional and verified — automated baseline metrics established.

---

## Phase 3: User Story 2 - Automated Delta Indexing & High-Precision Vietnamese Hybrid Retrieval (Priority: P1)

**Goal**: Connect curated ingestion to content-fingerprinted delta indexing and upgrade Vietnamese hybrid retrieval to word-boundary field-weighted BM25 + clause/title trigram + dialect-safe `pgvector` cosine + synchronized `VN 01` glossary.

**Independent Test**: Run `tests/domain/test_retrieval_hybrid_upgrade.py`, `tests/domain/test_ingestion.py`, and `worker/tests/test_delta_indexing.py` confirming NFC ingest, delta skip, word-boundary precision, `Recall@5 >= 92%`, and graceful semantic fallback.

### Implementation for User Story 2

- [x] T014 [P] [US2] Synchronize `backend/src/shared/vn_glossary.py` with all owner-approved terms and abbreviations in `data/eval/vn01_crm_dictionary.json` while preserving all existing exports and `VIETNAMESE_NEGATIONS`
- [x] T015 [US2] Add Unicode NFC normalization in `_normalize_row()`, optional `IndexingDispatchPort` post-commit auto-enqueue for accepted `passages` batches, and `CallbackManager` ingest hooks in `backend/src/modules/knowledge/ingestion/service.py`
- [x] T016 [US2] Wire best-effort Celery `IndexingDispatchPort` adapter for `index_passages` in `backend/src/modules/knowledge/ingestion/router.py`
- [x] T017 [US2] Upgrade `_index_passages_async()` to join `documents.title`, build contextual text, skip unchanged rows matching `(content_sha256, embedding_model)` (`data-model.md` `PassageEmbedding.content_sha256`), and process batches with bounded concurrency + individual fallback in `worker/src/tasks/index_task.py`
- [x] T018 [US2] Upgrade `RetrievalService.search_hybrid()` to replace raw substring counting and full-passage Jaccard with word-boundary field-weighted BM25 (`clause_ref`/`title` boost + phrase match), clause/title trigram similarity (PostgreSQL `word_similarity` when on PG + Python fallback), and dialect-safe `pgvector` cosine ordering strictly after `prefilter_passages()` in `backend/src/modules/knowledge/retrieval/service.py`
- [x] T019 [P] [US2] Add US2 backend tests (word-boundary abbreviation isolation, negation preservation, NFC ingest, `IndexingDispatchPort` dispatch, `pgvector` fallback, `>= 92% Recall@5` on G1 corpus) in `backend/tests/domain/test_retrieval_hybrid_upgrade.py`
- [x] T020 [P] [US2] Add US2 worker tests (delta `content_sha256` skip, contextual text formatting, batch-then-individual fault isolation, and `eval_task` execution) in `worker/tests/test_delta_indexing.py`

**Checkpoint**: User Story 2 independently verified — offline-to-online indexing wired and `Recall@5 >= 92%` confirmed.

---

## Phase 4: User Story 3 - Bounded Single-Step Repair, Transparent Token Budgeting & Resilient Grounded Generation (Priority: P1)

**Goal**: Maximize grounded `Usefulness >= 80%` while enforcing strict `OPS 08`, `SEC 08`, and `INV-02..INV-05` controls via exact Vietnamese token budgeting, transient resilience, prompt versioning, bounded Repair Call #2, real VND cost metering, runtime `citation_ux.py`, and safe owned follow-ups.

**Independent Test**: Run `tests/answer/test_rag_repair_and_budget.py`, `tests/core/test_ai_gateway_json_contract.py`, and `tests/answer/test_citation_ux_and_cache.py`.

### Implementation for User Story 3

- [x] T021 [P] [US3] Implement Vietnamese-calibrated token counter and transparent passage budget pruner (`count_tokens_vi`, `prune_passages_to_budget`) in `backend/src/ai_gateway/token_budget.py`
- [x] T022 [P] [US3] Implement thread/async-safe `CircuitBreaker` and bounded transient-only retry helper (`CircuitOpenError`, `is_transient_http_error`) in `backend/src/ai_gateway/resilience.py`
- [x] T023 [P] [US3] Implement `PromptRegistry` with atomic reload, required placeholder validation, and deterministic SHA-256 `prompt_version` computation in `backend/src/ai_gateway/prompts.py`
- [x] T024 [US3] Integrate `CircuitBreaker` and bounded transient retry into `embed_query_safe()` in `backend/src/ai_gateway/embeddings.py`
- [x] T025 [US3] Integrate `token_budget`, `resilience` (`CircuitBreaker` + bounded transient retry sharing `<= 2` call budget), `PromptRegistry` (`prompt_version`), and explicit `dropped_passage_ids` reporting into `OpenAICompatibleGateway` in `backend/src/ai_gateway/gateway.py` and re-export helpers in `backend/src/ai_gateway/__init__.py`
- [x] T026 [US3] Upgrade `AnswerOrchestratorService` with: (a) recoverable vs non-recoverable failure classification + bounded Repair Call #2 (`llm_calls_used < 2` and `elapsed_ms < LLM_REPAIR_MAX_ELAPSED_MS`, always re-running live Layer 5 verification); (b) transparent dropped-passage warning in `uncertainty_note` & `PipelineStageTimings` (`data-model.md` `PipelineStageTimings.prompt_version`, `PipelineStageTimings.dropped_passage_ids`, `PipelineStageTimings.repair_attempted`, `PipelineStageTimings.repair_succeeded`, `PipelineStageTimings.guidance_length_status`, `PipelineStageTimings.estimated_cost_vnd`); (c) real VND cost calculation; (d) runtime `assess_guidance_length()` and `extract_citation_excerpt()` wiring; (e) safe owned-task follow-up context carryover (`<previous_question>` + scope/date only, never stale guidance); and (f) `CallbackManager` stage hooks in `backend/src/modules/answer/service.py`
- [x] T027 [US3] Emit additive telemetry headers (`X-CKPA-Prompt-Version`, `X-CKPA-Dropped-Passages`, `X-CKPA-Guidance-Length-Status`, `X-CKPA-Repair-Attempted`, `X-CKPA-Estimated-Cost-Vnd`) and pass `is_follow_up=True` on `/follow-up` in `backend/src/modules/answer/router.py`
- [x] T028 [US3] Add comprehensive US3 tests (Call #2 recoverable repair + Layer 5 re-verify, non-recoverable security/withdrawal fail-closed, latency-budget skip, transparent dropped-passage disclosure, `CircuitBreaker` open/recovery, `prompt_version` & VND cost audit, `citation_ux` wiring, safe owned follow-up vs `403` cross-user) in `backend/tests/answer/test_rag_repair_and_budget.py`

**Checkpoint**: User Story 3 independently verified — Call #2 repair, transparent budgets, resilience, cost & follow-up live.

---

## Phase 5: User Story 4 - Concurrency Verification, Modular Stage Telemetry & Human-Reviewed Feedback Loop (Priority: P2)

**Goal**: Prove concurrent 5-user readiness and mid-flight withdrawal containment, provide manual Steward curation export (`KNW 06`), and update all repository documentation in parity.

**Independent Test**: Run `tests/ops/test_rag_concurrency_and_withdrawal_race.py` and `tests/domain/test_change_impact_and_feedback.py`.

### Implementation for User Story 4

- [x] T029 [P] [US4] Add `CurationExportResponse` (`data-model.md` `CurationExportResponse.auto_applied`, `CurationExportResponse.total_candidates`, `CurationExportResponse.k_anonymity_threshold`) in `backend/src/modules/collaboration/feedback/schemas.py`
- [x] T030 [US4] Implement `FeedbackService.build_curation_export()` ensuring PII redaction, `auto_applied=False`, and `k >= 5` anonymous unanswered topics in `backend/src/modules/collaboration/feedback/service.py`
- [x] T031 [US4] Add `GET /api/v1/feedback/curation-export` (Steward/Policy Owner/Admin only) in `backend/src/modules/collaboration/feedback/router.py`
- [x] T032 [US4] Add 5-concurrent-user load, mid-flight withdrawal race containment (`Worked Case 9`), stage callback PII-free verification, and curation export tests in `backend/tests/ops/test_rag_concurrency_and_withdrawal_race.py`

**Checkpoint**: User Story 4 independently verified — concurrency, withdrawal race, telemetry hooks, and curation export complete.

---

## Phase 6: Polish, Documentation Parity & Convergence Verification

**Purpose**: Synchronize documentation, run full quality/lint/type/security/boundary gates, and verify spec-to-code convergence.

- [x] T033 [P] Update architecture docs (`docs/02-architecture.md`), operations guide (`docs/04-setup-and-operations.md`), RFP compliance matrix (`docs/rfp-compliance-matrix.md`), and root `README.md` with upgraded RAG architecture, migration `20261208_02`, `IndexingDispatchPort`, eval harness, repair/resilience settings, and curation export
- [x] T034 Run full verification gates: `ruff check .`, `mypy src`, `python -m compileall -q src` (backend + worker), architecture boundary check, Chinese Wall check, and full pytest verification (`tests/eval/`, `tests/domain/`, `tests/answer/`, `tests/core/`, `tests/ops/`, `worker/tests/`)

---

## Dependencies & Execution Order

- **Phase 1 (T001–T006)** blocks all user stories.
- **US1 (T007–T013)** runs first to establish automated baseline metrics (Eval-First).
- **US2 (T014–T020)** upgrades indexing & hybrid retrieval, validated directly against US1's harness (`Recall@5 >= 92%`).
- **US3 (T021–T028)** upgrades gateway/orchestration (`Repair Call #2`, budget, resilience, prompt/cost, follow-up), validated against US1 + US3 tests.
- **US4 (T029–T032)** verifies concurrency/withdrawal race, hooks, and curation export.
- **Phase 6 (T033–T034)** completes documentation parity and runs full CI-equivalent verification.

## Parallel Opportunities

- Phase 1: `T002`, `T003`, `T004`, `T005` touch disjoint files and can execute in parallel.
- US1: `T007` and `T008` in parallel; then `T009` -> `T010` + `T011` -> `T012` + `T013`.
- US2: `T014` in parallel with `T015`–`T018`; `T019` and `T020` in parallel.
- US3: `T021`, `T022`, `T023` in parallel; then `T024` + `T025` -> `T026` -> `T027` -> `T028`.
- US4: `T029` -> `T030` -> `T031` -> `T032`.
