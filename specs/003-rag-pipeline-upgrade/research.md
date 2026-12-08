# Phase 0 Research & Architecture Decisions: RAG Pipeline Upgrade

**Feature**: `specs/003-rag-pipeline-upgrade` | **Date**: 2026-12-08

## D1. Evaluation Architecture (Two-Layer Independent Harness)

- **Decision**: Build an executable two-layer evaluation engine (`backend/src/modules/audit/evaluation/harness.py` + CLI/worker wiring in `worker/src/tasks/eval_task.py`) separating **Layer A (Retrieval-only, 0 LLM cost)** from **Layer B (End-to-end grounded pipeline)**, persisting case-level rows to `evaluation_case_results` and aggregate verdicts to `evaluation_runs` via `EvaluationService`.
- **Rationale**: Directly implements the Databricks End-to-End RAG Workflow principle of evaluating retrieval precision independently of generation faithfulness, closes the `EvaluationCaseResult` writer gap and `eval_task.py` scaffold, and gracefully skips `[LOCKED]` placeholder rows in `ckpa-dev-val-eval` while adding zero-PII synthetic regression fixtures covering all 11 G1 docs, unanswerable queries, `DAT 05` conflicts, `SEC 01` denials, `KNW 04` withdrawals, `DAT 08` missing attachments, and `VN 01` unaccented/abbreviated queries.
- **Alternatives Considered**:
  - Using external RAGAS/MLflow SDKs -> Rejected under Ponytail / Base Scope minimal-dependency discipline (adds heavy transitive dependencies and LLM-judge costs that risk breaching `OPS 08` budgets). Deterministic verifiable metrics (`Recall@5`, `Hit@8`, `MRR`, exact verbatim quote check, deterministic critical-field match, expected-behavior match) require zero external judge calls and zero extra dependencies.

## D2. Ingestion NFC Normalization & Delta Semantic Indexing

- **Decision**:
  1. Normalize `title`, `content`, and `clause_ref` to Unicode NFC during `IngestionService._normalize_row()`.
  2. Add nullable `content_sha256` (`String(64)`) to `passage_embeddings` via reversible Alembic migration `20261208_02_passage_embedding_content_hash.py` (plus dialect-guarded `ix_passages_clause_ref_trgm` GIN index on PostgreSQL).
  3. Build contextual indexing text `build_contextual_passage_text(doc_title, clause_ref, title, content)` (shared helper in `backend/src/shared/text_utils.py` or `knowledge/retrieval/indexing.py` — 0 LLM calls) and compute `SHA-256(f"{model}|{dim}|{contextual_text}")`.
  4. Dispatch indexing via a new `IndexingDispatchPort` (optional best-effort Celery `index_passages.delay` adapter wired in `ingestion/router.py`, no hard Celery coupling in unit tests) after `db.commit()` on accepted `passages` batches.
  5. Upgrade `worker/src/tasks/index_task.py` (`_index_passages_async`) to join `documents.title`, skip passages whose `(content_sha256, embedding_model)` already matches, process batches with bounded concurrency (`asyncio.Semaphore`) and batch-then-individual fallback (adapted from `RAG-Anything`'s `processor_cache.py`, `batch.py`, `processor_multimodal.py`).
- **Rationale**: Closes the offline-to-online vector indexing disconnect while avoiding redundant re-embedding on unchanged passages (guaranteeing `OPS 01 <= 30 min` for 500-row batches) and respecting Constitution Principle IV (clean port boundary, no circular imports).
- **Alternatives Considered**:
  - Synchronous embedding inside `POST /api/v1/ingestion/import` -> Rejected because network timeouts or slow embedding APIs would block HTTP uploads and couple transactional DB commits to external API availability.
  - Adopting `RAG-Anything`'s MinerU/Docling parser + LightRAG KG -> Rejected as explicit Base Scope violation (`SCP-O02`, `SCP-O03`, `DAT 05`, `OPS 08`).

## D3. Vietnamese Hybrid Retrieval Upgrade (Word-Boundary BM25 + Clause/Title Trigram + Dialect-Safe pgvector)

- **Decision**:
  1. Keep `RetrievalService.prefilter_passages()` 100% intact BEFORE ranking (`INV-01`).
  2. Replace raw substring counting (`sum(1 for t in query_terms if t in haystack)`) with a deterministic **BM25 (`k1=1.5, b=0.75`)** scorer operating on word-boundary tokenized NFC + unaccented Vietnamese text (`\b`-safe token list, never matching `kh` inside `không`), with explicit field weights (`clause_ref`: `3.0x`, `title`: `2.5x`, `content`: `1.0x`), exact normalized phrase boost, and preserved `VIETNAMESE_NEGATIONS`.
  3. Replace full-passage 3-gram Jaccard (`title + content + clause_ref` up to 6,000 chars) with **title + clause_ref fuzzy trigram similarity** (and on PostgreSQL dialects, leverage SQL `word_similarity` / `pg_trgm` GIN indexes when available, falling back seamlessly to deterministic Python title/clause trigram on SQLite/in-memory unit tests).
  4. For Dense Vector ranking when `query_embedding is not None`: execute PostgreSQL `pgvector` cosine distance (`PassageEmbedding.embedding.cosine_distance(query_embedding)`) restricted to `PassageEmbedding.passage_id.in_(prefiltered_ids)` when running on PostgreSQL dialect, and keep the exact pure-Python cosine path as automatic fallback for non-PostgreSQL async sessions / unit tests.
  5. Synchronize `backend/src/shared/vn_glossary.py` with all entries from `data/eval/vn01_crm_dictionary.json` (preserving backward-compatible symbol exports).
  6. Keep a separate cross-encoder reranker **out** unless Phase 1 validation shows `Recall@5 < 92%` (YAGNI gate).
- **Rationale**: Eliminates the short-abbreviation false-positive bug and long-passage Jaccard penalty while staying fast (`< 5ms` on `<= 300` Base Scope passages), deterministic, zero-extra-dependency, and dialect-safe across both PostgreSQL 16 and non-PG tests.
- **Alternatives Considered**:
  - Adding `rank-bm25` or `sentence-transformers` cross-encoder -> Rejected under Ponytail rule #4 ("Never add a dependency for a few lines" — pure BM25 over `<= 300` passages is ~40 lines of stdlib Python with full Vietnamese field-weighting control).

## D4. Bounded Single-Step Repair Call #2, Token Budget, Resilience, Prompt Governance & Cost

- **Decision**:
  1. **Token Budget (`backend/src/ai_gateway/token_budget.py`)**: Zero-dependency Vietnamese-calibrated token estimator (uses `tiktoken` if installed, otherwise conservative UTF-8 diacritic-aware subword/punctuation counter that accurately bounds OpenAI BPE tokens for Vietnamese prose and XML tags). Move passage pruning to an explicit `prune_passages_to_budget(...)` helper returning `(kept_passages, dropped_passage_ids, estimated_input_tokens)` so `AnswerOrchestratorService` records `dropped_passage_ids` in `PipelineStageTimings`, HTTP header `X-CKPA-Dropped-Passages`, and `AnswerPackage.uncertainty_note` (zero silent truncation; fail-closed `HOLD` if even 1 passage exceeds `6,000` tokens).
  2. **Resilience (`backend/src/ai_gateway/resilience.py`)**: Lightweight `CircuitBreaker` (closed/open/half-open, thread/async safe) + transient-only bounded retry (HTTP `429`/`502`/`503`/`504`, `httpx.ConnectError`/`TimeoutException`) adapted from `RAG-Anything`'s `resilience.py`. Every retry attempt increments `llm_calls_used` and strictly respects `<= 2 calls/package` and remaining timeout budget.
  3. **Bounded Repair Call #2 (`AnswerOrchestratorService`)**: Classify Layer 4/Layer 5 failures into **recoverable** (JSON parse/schema glitch, verbatim quote punctuation/whitespace drift, missing mandatory critical-field mention in prose, guidance length `> 250` words) vs **non-recoverable** (RBAC/audience denied, withdrawn/tombstoned/quarantined/superseded passage, emergency disable, prompt secret/output leak SC-09, missing API key, token budget exceeded, `DAT 05` conflict). If failure is recoverable AND `llm_calls_used < settings.LLM_MAX_CALLS_PER_PACKAGE` (2) AND `elapsed_ms < settings.LLM_REPAIR_MAX_ELAPSED_MS` (`12000` default) AND monthly quota allows call #2, execute 1 repair call passing explicit repair instructions, then run full Layer 5 live DB re-fetch & verification again.
  4. **Prompt Registry & Cost Metering**: Add `PromptRegistry` (`backend/src/ai_gateway/prompts.py`, adapted from `RAG-Anything`'s `prompt_manager.py`) validating required markers (`json`, `verbatim_quotes`, `guidance_text`) and computing deterministic `prompt_version` (`v1-<sha256[:12]>`); add configurable `LLM_INPUT_COST_PER_1M_VND` and `LLM_OUTPUT_COST_PER_1M_VND` to `Settings` (defaulting to representative GPT-4o VND rates, configurable to `0.0` or any model pricing) and wire real `estimated_cost_vnd` into `record_usage_meter` and telemetry headers.
  5. **Citation UX & Safe Follow-Up**: Wire `assess_guidance_length()` and `extract_citation_excerpt()` (`answer/citation_ux.py`) into `_build_answer_package()` + `_build_grounded_citations()` without changing `AnswerPackage` frozen JSON fields (`extra="forbid"` preserved!). On `/api/v1/answer/follow-up`, fetch the latest owned `AnswerPackageRecord` for `task_id` (403 if owned by another user), inherit prior non-default scope/governing_date when caller leaves defaults, and pass sanitized prior `original_question` as `<previous_question>` disambiguation context only (NEVER injecting stale `guidance_text`).

## D5. Stage Observability Hooks, Concurrency Verification & Manual Curation Export

- **Decision**:
  1. Add lightweight `PipelineCallback` / `CallbackManager` (`backend/src/shared/callbacks.py`, adapted from `RAG-Anything`'s `callbacks.py`) emitting `PipelineStageEvent` records (`stage`, `duration_ms`, `tokens`, `cost_vnd`, `outcome`, `metadata` — zero PII/secrets) and wire optional callback registration into `AnswerOrchestratorService` and `IngestionService`.
  2. Add `GET /api/v1/feedback/curation-export` (roles: `steward`, `policy_owner`, `administrator`) exporting a structured, PII-redacted manual curation queue combining prioritized `FeedbackCandidate` items (`auto_applied = False`) and k-anonymous (`k >= 5`) `UnansweredTopicCount` entries for manual CSV & glossary maintenance (`KNW 06`).
  3. Add concurrent 5-user async load + mid-flight withdrawal race regression suite (`backend/tests/ops/test_rag_concurrency_and_withdrawal_race.py`) verifying `p95 <= 25s`, `100%` in-flight withdrawal blocking at Layer 5, and `<= 300s` cache purge ordering.
- **Rationale**: Completes Phase 3 cleanly with minimal diff while keeping all `AnswerPackage` / HTTP contracts backward-compatible and `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`.
