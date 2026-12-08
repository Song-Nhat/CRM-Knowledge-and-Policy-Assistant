# Feature Specification: End-to-End Base Scope RAG Pipeline Upgrade

**Feature Branch**: `feat/003-rag-pipeline-upgrade`

**Created**: 2026-12-08

**Status**: Draft

**Input**: Approved RAG analysis and phased development plan (`rag_analysis_and_development_plan.md`), aligned with the Databricks End-to-End RAG Workflow, engineering patterns selectively adapted from `RAG-Anything v1.4.5`, and SongNhat CKPA Base Scope (`M`) RFP/Constitution invariants (`INV-01..INV-06`).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Two-Layer Automated RAG Evaluation & Baseline Measurement (Priority: P1)

Engineering and quality teams need an automated two-layer evaluation capability that measures retrieval accuracy independently from end-to-end answer grounding across development/validation question sets and synthetic control scenarios, recording both run summaries and per-case diagnostics while strictly preserving Chinese Wall partition isolation.

**Why this priority**: Optimizing retrieval or generation without automated, repeatable baseline metrics risks blind regressions and makes it impossible to verify readiness for independent Gate G2 acceptance (`Recall@5 >= 90%`, `Applicability >= 95%`, `Grounding >= 95%`, `Usefulness >= 80%`, `0` critical control errors).

**Independent Test**: Can be fully tested by executing the offline retrieval evaluator (zero model cost) and the end-to-end pipeline evaluator against unlocked development/validation questions plus synthetic edge-case fixtures covering all 11 G1 policy documents and control gates, confirming run-level and case-level outcomes are calculated and persisted without accessing or exposing sealed evaluation partitions.

**Acceptance Scenarios**:

1. **Given** a curated policy corpus and unlocked development/validation evaluation questions (even when part of a handoff file contains redacted placeholders), **When** an authorized user or scheduled job runs the retrieval-only evaluation layer, **Then** redacted rows are skipped transparently with a clear count, and the evaluator computes `Recall@5`, `Hit@8`, `MRR`, and zero-leak access/lifecycle verification across all usable cases without making external generation calls.
2. **Given** development/validation questions plus synthetic edge cases spanning all 11 documents, unanswerable queries, policy conflicts, access denials, withdrawn/scheduled versions, missing attachments, and unaccented Vietnamese abbreviations, **When** the end-to-end evaluation layer runs, **Then** each case is scored for applicability, verbatim citation match, deterministic critical-field preservation, unanswerable hold accuracy, and latency, persisting both per-case diagnostics and aggregate run pass/fail verdicts.
3. **Given** a build-team role attempts to evaluate or query the sealed evaluation partition, **When** evaluation access is checked, **Then** access is denied deterministically under Chinese Wall isolation.

---

### User Story 2 - Automated Delta Indexing & High-Precision Vietnamese Hybrid Retrieval (Priority: P1)

Authorized employees searching Vietnamese CRM policies—including queries with missing diacritics, CRM abbreviations, bilingual product terms, and negations—need newly ingested curated passages to be automatically indexed for semantic search and ranked accurately using word-boundary lexical relevance, title/clause fuzzy matching, and semantic similarity strictly after permission, lifecycle, governing-date, and 6-dimension scope pre-filtering.

**Why this priority**: Currently, ingested passages are not automatically sent for semantic indexing, semantic query lookup is disabled by default, and lexical scoring uses raw substring matching that causes short Vietnamese abbreviations (such as `kh`, `ck`, `hd`, `bh`) to match inside unrelated words while penalizing longer policy passages. Fixing ingestion-to-index continuity and hybrid ranking is essential to meet the `>= 90% Recall@5` target within the `<= 30 min` ingestion window.

**Independent Test**: Can be fully tested by ingesting curated policy passages (including updated and tombstoned rows), verifying Unicode normalization, content-fingerprinted delta indexing with per-item fault isolation, contextual document/clause/title enrichment, and improved Vietnamese hybrid retrieval rankings with automatic fallback to lexical + fuzzy matching when semantic lookup is unavailable.

**Acceptance Scenarios**:

1. **Given** an approved curated passage batch is accepted during ingestion, **When** the batch commits, **Then** passage text is normalized to canonical Unicode NFC and only newly created, content-modified, or model-changed passages are scheduled for semantic indexing (while tombstoned/withdrawn/quarantined passages are excluded and purged), with individual item fallback so one transient item error does not abort the entire batch.
2. **Given** an authorized employee submits a Vietnamese query containing short abbreviations (e.g., `ck`, `bg`, `bh`, `mst`), unaccented phrases, or negations (e.g., `không áp dụng`, `ngoại trừ`), **When** hybrid retrieval runs, **Then** hard permission, lifecycle, governing-date, attachment, and 6-dimension scope filters execute first; lexical matching respects word boundaries and weights title/clause matches above body text; negation polarity is preserved; and semantic similarity fuses with lexical and title/clause fuzzy ranks whenever semantic indexing is configured.
3. **Given** the semantic embedding provider is unconfigured, disabled, slow beyond its short timeout, or returns an error, **When** an authorized employee queries the system, **Then** retrieval gracefully degrades to word-boundary lexical + fuzzy hybrid ranking with zero request failure and zero unauthorized or withdrawn leakage.

---

### User Story 3 - Bounded Single-Step Repair, Transparent Token Budgeting & Resilient Grounded Generation (Priority: P1)

Authorized employees asking policy questions need reliable, concise Vietnamese guidance (`100–250` words) with verified citations and unaltered critical fields, where recoverable generation glitches are repaired automatically within the 2-call/package budget, token budgeting never drops context silently, transient provider errors fail gracefully without exhausting latency budgets, prompt revisions and estimated costs are audited accurately, and follow-up questions safely carry forward task scope without trusting stale answers.

**Why this priority**: Today, any minor formatting or verbatim-quote deviation immediately fails closed to a `HOLD` (reducing `Usefulness` below the `80%` target), token budgets rely on a rough character heuristic that can silently drop trailing passages, transient provider hiccups lack circuit-breaker protection, prompt changes lack version audit trails, guidance cost always records as `0.0`, and follow-ups discard prior task context.

**Independent Test**: Can be fully tested by simulating (a) a recoverable first-call formatting/citation error repaired cleanly on call #2 and re-verified against live authoritative passages; (b) a non-recoverable security/withdrawal error that fails closed immediately without repair; (c) an oversized passage set triggering explicit dropped-passage warning or hold with accurate token counting; (d) transient provider failures tripping bounded retry/circuit breaker within call and latency limits; and (e) task-owned follow-up questions inheriting safe scope/date context while re-checking live authority.

**Acceptance Scenarios**:

1. **Given** the first generation call produces a recoverable validation issue (malformed structured output, minor verbatim-quote mismatch, omitted mandatory critical field mention, or excessive length) while package call count is `1` (below the `2`-call cap) and elapsed request time remains safely within the latency budget, **When** post-generation validation flags only recoverable issues, **Then** the system executes at most one bounded repair call containing the specific validation feedback and re-runs full live authoritative verification before delivery.
2. **Given** post-generation validation detects a security, permission, prompt-leak, emergency-disable, policy-conflict, or mid-flight withdrawal violation, **When** failure handling runs, **Then** the system does NOT attempt repair and fails closed immediately to `HOLD` or `STALE`.
3. **Given** retrieved passages exceed the `6,000`-token input ceiling under accurate Vietnamese token counting, **When** the prompt context is assembled, **Then** the system never truncates silently: any dropped lower-ranked passage IDs are recorded explicitly in response warnings/headers, or the request fails closed to `HOLD` if even the minimum required evidence exceeds budget.
4. **Given** a user submits a follow-up question referencing an existing owned task, **When** the follow-up runs, **Then** it safely carries forward prior question context, effective scope, and governing date for disambiguation, while still executing fresh retrieval, deterministic policy gates, and live Layer 5 verification without reusing stale or withdrawn guidance.
5. **Given** any grounded answer completes, **When** audit and usage records are persisted, **Then** the active prompt version identifier, actual Vietnamese word-length assessment, citation excerpts, and calculated estimated VND cost from configured token pricing are recorded transparently.

---

### User Story 4 - Concurrency Verification, Modular Stage Telemetry & Human-Reviewed Feedback Loop (Priority: P2)

Operations leads, policy owners, and maintainers need proof that the upgraded RAG pipeline sustains concurrent pilot load within latency targets and blocks mid-flight policy withdrawals deterministically, while exposing clean stage-level observability hooks and structured feedback/unanswered-topic exports for manual Steward curation without automatic model training.

**Why this priority**: Gate G2/G3 readiness requires verifiable concurrency (`5` concurrent users, `p95 <= 25s`), race-safe mid-flight withdrawal containment (`<= 5` minutes cache purge), maintainable orchestration code, and a closed manual feedback loop (`KNW 06`) to continuously improve the corpus and Vietnamese dictionary during the 20-day supervised pilot.

**Independent Test**: Can be fully tested by executing concurrent request load tests and mid-flight withdrawal race simulations, verifying stage telemetry callbacks fire consistently without altering business outcomes, and exporting prioritized feedback candidates and k-anonymous (`k >= 5`) unanswered topics for manual review.

**Acceptance Scenarios**:

1. **Given** `5` concurrent authorized users submit policy queries simultaneously, including a mid-flight policy withdrawal triggered during active answer generation, **When** the concurrent test suite executes, **Then** in-flight answers citing the withdrawn policy are blocked at final verification (`STALE`/`HOLD`), non-withdrawn queries complete cleanly within latency budgets, and stage timings are captured consistently.
2. **Given** observers subscribe to pipeline stage events (ingestion, indexing, retrieval, generation, validation), **When** requests execute, **Then** structured timing, token, cost, and error telemetry are emitted cleanly without leaking PII or secrets and without bloating core orchestration services.
3. **Given** staff submit feedback candidates and unanswered queries accumulate (`>= 5` distinct reports per topic), **When** a Steward or Policy Owner exports the curation review queue, **Then** the export provides structured, PII-redacted candidate recommendations for manual CSV and glossary updates with `auto_applied = False` enforced throughout.

---

### Edge Cases

- What happens when `dev_60.csv` or `val_40.csv` contains `[LOCKED]` redacted rows? The evaluator MUST skip redacted rows cleanly, report `usable_cases` vs `skipped_locked_cases` explicitly, and refuse to compute misleading denominators that treat locked placeholders as passed or failed cases.
- What happens when an updated CSV batch re-imports an unchanged passage alongside modified passages? Only passages whose normalized contextual content hash or configured embedding model changed MUST be re-embedded, preventing redundant embedding API calls.
- What happens when a user query consists solely of stop-words, punctuation, or an unknown abbreviation? Hybrid retrieval MUST return no fabricated matches (triggering a safe clarification/hold) rather than matching arbitrary substrings inside unrelated words.
- What happens when transient provider rate limits (`429`) or `5xx` errors happen during Call #1? Bounded retries MUST share the hard `<= 2` calls/package cap and `20s` per-call timeout ceiling, and repeated consecutive outages MUST trip a short-lived circuit breaker that fails closed immediately to `HOLD` so concurrent users do not pile up past `p95 <= 25s`.
- What happens when Call #1 succeeds in `14s` and fails a recoverable citation check? Because remaining latency budget is below the safe repair threshold, the system MUST skip Call #2 and fail closed to `HOLD` to protect the `25s` p95 latency target.
- What happens when a follow-up references a `task_id` owned by another user or whose prior answer cited a now-withdrawn policy? Unauthorized `task_id` access MUST be rejected (`403`), and prior withdrawn answers MUST never inject stale policy conclusions into the new turn.
- What happens when `ENABLE_O1_CONTEXT_IMPORT` or `ENABLE_ANSWER_STREAMING` is checked after all upgrades? Both MUST remain strictly `False` in Base Scope, and zero automated PDF/OCR/audio/video parsing or external CRM writeback may be introduced.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001 (Two-Layer Automated Evaluator)**: The system MUST provide an executable two-layer evaluation workflow capable of running (a) retrieval-only evaluation (`Recall@5`, `Hit@8`, `MRR`, zero access/lifecycle leakage) at zero generation cost and (b) end-to-end grounded answer evaluation (`Applicability`, `Grounding`, `Completeness`, `Citation Verbatim Integrity`, `Critical Field Integrity`, `Unanswerable Hold Accuracy`, `Latency p95`) against unlocked DEV/VAL datasets and synthetic Base Scope edge-case fixtures.
- **FR-002 (Per-Case Evaluation Diagnostics & Chinese Wall)**: Evaluation execution MUST record both aggregate run metrics and individual case outcomes while enforcing Chinese Wall partition isolation so build-team roles cannot read or execute against the sealed partition.
- **FR-003 (Ingest NFC Normalization & Delta Indexing Trigger)**: Curated CSV ingestion MUST normalize text fields (`title`, `content`, `clause_ref`) to Unicode NFC and trigger asynchronous delta semantic indexing for newly accepted document versions, computing a content-and-model fingerprint so only changed or unindexed active passages are re-embedded while tombstoned/withdrawn/quarantined embeddings are purged.
- **FR-004 (Contextual Indexing Enrichment & Batch Resilience)**: Semantic indexing MUST embed contextual passage text combining document title, clause reference, passage title, and passage content (zero additional generation calls), using bounded concurrency and batch-then-individual fallback so a single item failure does not abort an entire valid batch.
- **FR-005 (Word-Boundary Lexical, Clause/Title Fuzzy & Semantic Hybrid Retrieval)**: Hybrid retrieval MUST execute strictly after hard RBAC, 7-state lifecycle, `Asia/Ho_Chi_Minh` governing-date, 6-dimension scope, and essential-attachment pre-filtering; it MUST replace raw substring counting with word-boundary BM25/FTS-grade lexical scoring weighted toward title and clause matches, use title/clause fuzzy similarity instead of full-passage 3-gram Jaccard, execute database-backed vector similarity when semantic embeddings are enabled (with dialect-safe fallback for non-PostgreSQL tests), preserve Vietnamese negations, and synchronize the owner-approved Vietnamese CRM abbreviation/synonym glossary.
- **FR-006 (Graceful Semantic Fallback)**: Whenever runtime query embeddings are disabled, unconfigured, slow past their short timeout, or invalid, retrieval MUST degrade seamlessly to lexical + fuzzy hybrid ranking without failing the request or weakening any security/lifecycle pre-filter.
- **FR-007 (Bounded Single-Step Self-Repair)**: Within the mandatory `<= 2` generation/repair calls per package budget, the orchestration pipeline MUST support at most one targeted repair call when Call #1 produces recoverable output/citation/length/critical-field-omission validation failures and sufficient latency budget remains, always followed by full live Layer 5 authoritative verification; non-recoverable security, access, conflict, leak, or withdrawal failures MUST fail closed immediately without repair.
- **FR-008 (Accurate Token Budgeting & Transparent Passage Pruning)**: Prompt token budgeting MUST use accurate token counting calibrated for Vietnamese UTF-8 text instead of a crude character-division heuristic; if passages must be dropped to stay within the `6,000`-token input ceiling, the system MUST explicitly surface dropped passage identifiers and warning metadata (zero silent truncation) or fail closed to `HOLD`.
- **FR-009 (Gateway Resilience & Prompt/Cost Governance)**: Outbound generation and embedding clients MUST include transient-only bounded retry and circuit-breaker protection strictly bounded by the `<= 2` calls/package cap and request timeout limits; the system MUST validate required prompt template placeholders, record a deterministic `prompt_version` identifier in audit logs, and compute non-zero `estimated_cost_vnd` from configurable per-token pricing rates.
- **FR-010 (Vietnamese Citation UX & Safe Task-Scoped Follow-Up)**: Runtime answer construction MUST apply Vietnamese guidance word-count assessment (`100–250` word guidance range) and structured citation excerpt extraction; follow-up requests MUST validate task ownership and safely carry forward prior question/scope/governing-date disambiguation context while executing fresh retrieval and live authoritative checks without trusting stale conclusions.
- **FR-011 (Stage Observability Hooks & Concurrency/Withdrawal Verification)**: The pipeline MUST emit structured stage telemetry events via lightweight decoupled callbacks without exposing PII or secrets, and MUST be verified under 5-user concurrent load and mid-flight withdrawal race conditions confirming fail-closed containment and `<= 300s` cache purge compliance.
- **FR-012 (Manual Curation Feedback Export & Base Scope Boundaries)**: The system MUST provide a PII-redacted export of feedback candidates and k-anonymous (`k >= 5`) unanswered topics for manual Steward/Policy Owner curation (`auto_applied = False`), MUST preserve `ENABLE_O1_CONTEXT_IMPORT = False` and `ENABLE_ANSWER_STREAMING = False`, and MUST update architecture, operations, compliance, and README documentation in parity.

### Key Entities *(include if feature involves data)*

- **Passage Index Record**: Associates each curated passage with its semantic vector, active embedding model identifier, and normalized contextual content fingerprint (`content_sha256`) so delta re-indexing skips unchanged passages and purges tombstoned/withdrawn vectors cleanly.
- **Evaluation Run & Evaluation Case Result**: Represents a partitioned evaluation execution (DEV, VAL, or independently run SEALED/CHALLENGES) linked to per-case diagnostic records capturing question usability, retrieved passage hits, applicability match, grounding/citation integrity, critical-field accuracy, latency, and critical-control error flags.
- **Prompt Version Snapshot**: Represents the validated system prompt template identified by a deterministic version hash, audited on every generated answer package and evaluation run to support change control and rollback.
- **Pipeline Stage Event**: Represents an immutable, PII-free telemetry observation for an ingestion, indexing, retrieval, generation, repair, or validation stage containing stage name, duration, token/cost counts, and outcome code.
- **Curation Review Export Item**: Represents a human-reviewable aggregation of staff feedback candidates and k-anonymous (`k >= 5`) unanswered topics destined for manual CSV or Vietnamese glossary updates.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Automated two-layer evaluation runs end-to-end with a single command, transparently reporting usable vs locked handoff rows and recording both run-level and per-case outcomes with `0` Chinese Wall partition violations.
- **SC-002**: Retrieval-only evaluation achieves `>= 92% Recall@5` on unlocked validation questions and synthetic all-11-doc Vietnamese test fixtures (exceeding the proposed `>= 90%` RFP Gate G2 target) with `0` unauthorized, withdrawn, future, or missing-attachment passages surfaced.
- **SC-003**: Re-ingesting a 500-row batch where 90% of passages are unchanged skips re-embedding unchanged rows via content fingerprinting and completes ingestion + delta indexing well within the `30`-minute (`OPS 01`) ceiling (target `< 5` minutes under normal API latency).
- **SC-004**: Recoverable first-call generation/citation formatting defects are repaired automatically on Call #2 within the `<= 2` calls/package cap, passing live Layer 5 verification and reducing avoidable formatting `HOLD`s without ever repairing security, permission, conflict, or withdrawal failures (`0` critical control errors).
- **SC-005**: Oversized retrieval contexts never drop passages silently (`100%` of pruned requests surface explicit dropped-passage metadata or fail closed to `HOLD`), and `100%` of completed LLM answers persist accurate `prompt_version` and configured VND cost estimates.
- **SC-006**: Simulated `5`-concurrent-user load tests complete within the proposed `p95 <= 25s` latency target, and simulated mid-flight policy withdrawals block `100%` of in-flight answers citing the withdrawn version at final verification while purging caches within `<= 300s`.
- **SC-007**: All existing and newly added backend, worker, static typing, linting, Chinese Wall, and documentation parity checks pass with zero regressions and zero out-of-scope (`O`/`O1`) runtime features enabled.

## Assumptions

- **DEV/VAL Handoff Reality**: `ckpa-dev-val-eval` is a read-only external handoff repository currently containing `50` unlocked rows (`29` DEV + `21` VAL) and `50` `[LOCKED]` placeholder rows. The evaluation harness will run cleanly on any unlocked rows present (automatically scaling to all `100` rows once Purchaser/Quality replaces the handoff CSVs) while supplementing local regression coverage with zero-PII synthetic fixtures grounded in the approved G1 11-document corpus.
- **OpenAI-Compatible Provider Defaults**: Runtime defaults remain `text-embedding-3-small` (`1536` dims) and `gpt-4o` (configurable via environment variables for any OpenAI-compatible endpoint); token counting and VND cost rates remain configurable without locking the system to a single vendor.
- **Conditional Reranker (YAGNI)**: A separate neural cross-encoder reranker is NOT added in Base Scope unless Phase 1 validation measurements fall below `92% Recall@5`.
- **Post-G3 Exclusion**: Multimodal PDF/DOCX/table pre-curation tooling (inspired by `RAG-Anything`'s Docling/table-merging utilities), Option `O1` CRM context import, and graph-based multi-hop indexing remain explicitly out of scope for this Base Scope delivery and deferred to Post-G3 expansion.
