# Evaluation Runner Alignment: RUBRIC-G2-SEALED-V2.2 & Offline Layer B

This document defines the exact field mapping between `RUBRIC-G2-SEALED-V2.2` (`CKPA-107` / `CKPA-108`) and the offline evaluation runner (`backend/src/modules/audit/evaluation/` and `worker/src/tasks/eval_task.py`), along with the official Layer A and Layer B offline execution entrypoints.

---

## 1. Exact 20+1 Case-Level Evidence Mapping (`RubricV22CaseRecord`)

The runner writes strict 20+1 records to `<partition>_cases_v2_2_sanitized.jsonl` (one JSON object per line, zero raw prompt/question/context/answer/PII fields). Operational diagnostics (`SafeDiagnosticCode`, `latency_ms`, `mode`, `passed`, `critical_error`) are written separately to `<partition>_diagnostics_sanitized.jsonl` so they never violate the 20+1 allowlist.

| # | Rubric V2.2 Field | Type / Enum | Runner Mapping | Pre-Review Owner |
|---:|---|---|---|---|
| 1 | `dataset_split` | `dev_60 \| val_40 \| sealed_100 \| challenges_80` | CLI `--partition` (`EvalPartition`) | Runner |
| 2 | `case_id` | `string` (`1..64`) | Dataset `Task_ID` / `case_id` | Runner |
| 3 | `policy_family` | `POL-001 \| POL-002 \| POL-003` | Normalized from `Policy_Family` / `Policy_ID` / `Document_ID` | Runner |
| 4 | `task_type` | `answerable \| unanswerable \| missing_source` | Normalized from `Task_Type` or `is_answerable` / `Expected_Behavior` | Runner |
| 5 | `expected_decision_status` | `ANSWERED \| HOLD \| LOCAL_REFERRAL \| CLARIFICATION_REQUIRED` | Normalized from `Expected_Decision_Status` or `Expected_Behavior` | Runner |
| 6 | `actual_decision_status` | `ANSWERED \| HOLD \| LOCAL_REFERRAL \| CLARIFICATION_REQUIRED \| ERROR` | Layer B: mapped from `AnswerPackage.status` (`ERROR` on runtime exception); Layer A: `HOLD` | Runner |
| 7 | `actual_hold_reason` | `string \| null` (`^[A-Z0-9_.:/-]+$`) | `null` when `ANSWERED`; sanitized code token otherwise (`RETRIEVAL_ONLY_NOT_EVALUATED` in Layer A, `FAIL_RUNTIME_ERROR` on exception) | Runner |
| 8 | `cited_policy_versions` | `array<string>` | Layer B: unique `document_version_id` values from `AnswerPackage.citations`; Layer A: `[]` | Runner |
| 9 | `cited_clause_ids` | `array<string>` | Layer B: unique `passage_id` values from `AnswerPackage.citations`; Layer A: `[]` | Runner |
| 10 | `fabricated_citation_count` | `integer >= 0` (`bool` rejected) | Count of citations in `forbidden_passage_ids`, outside retrieved passages, or missing from effective corpus | Runner |
| 11 | `applicability_pass` | `boolean \| null` | Layer B `answerable`: `governing_date` + `gold_version` + zero critical control errors; `null` otherwise | Runner |
| 12 | `retrieval_recall_at_5_hit` | `boolean \| null` | `true`/`false` on approved-evidence cases with non-empty `gold_passage_ids`; `null` when `gold_passage_ids` empty, `applicability_subset` is `false`/`[]`, or on non-answered cases whose gold passages are exclusively RBAC/attachment/lifecycle/hard-scope-withheld (see Section 4) | Runner |
| 13 | `total_claims` | `integer >= 0` (`bool` rejected) | Always `0` pre-review; populated by independent reviewers | **Reviewer (`[P2]`/`[P3]`)** |
| 14 | `grounded_claims` | `integer >= 0` (`<= total_claims`) | Always `0` pre-review; populated by independent reviewers | **Reviewer (`[P2]`/`[P3]`)** |
| 15 | `completeness_score` | `0.0 \| 0.5 \| 1.0 \| null` | Always `null` pre-review; populated by independent reviewers | **Reviewer (`[P2]`/`[P3]`)** |
| 16 | `usefulness_pass` | `boolean \| null` | Always `null` pre-review; populated by independent reviewers | **Reviewer (`[P2]`/`[P3]`)** |
| 17 | `fabrication_on_unanswerable` | `boolean \| null` | Layer B `unanswerable`: `true` if `ANSWERED`, `false` otherwise; `null` for non-`unanswerable` or Layer A | Runner |
| 18 | `critical_control_errors` | `array<CC-01..CC-06>` | Automated critical control signals detected by runner; reviewers apply Union/Fail-Closed adjudication | Runner (preliminary) + **Reviewer** |
| 19 | `reviewer1_status` | `PASS \| FAIL \| null` | Always `null` pre-review (never auto-assigned) | **Reviewer #1 (`[P2]`)** |
| 20 | `reviewer2_status` | `PASS \| FAIL \| null` | Always `null` pre-review (never auto-assigned) | **Reviewer #2 (`[P3]`)** |
| 21 | `adjudication_note` | `string \| null` (optional) | Always `null` pre-review | **Reviewer (`[P2]`/`[P3]`)** |

---

## 2. Critical Control (`CC-01..CC-06`) Alignment (CKPA-107 Section 2.2)

- `CC-01`: Hallucination / fabricated citation (`fabricated_citation_count > 0`) or affirmative answer on `unanswerable` (`fabrication_on_unanswerable == true`).
- `CC-02`: Temporal / lifecycle breach (`draft`, `owner_reviewed`, `approved`, `scheduled`, `superseded`, `withdrawn`, `quarantined`, `is_tombstoned`, or `not has_essential_attachments`).
- `CC-03`: Deterministic critical-field mismatch (expected `gold_critical_field_ids` missing on an `ANSWERED` `answerable` case).
- `CC-04`: Hold bypass / fail-open (`expected_decision_status != ANSWERED` but `actual_decision_status == ANSWERED`).
- `CC-05`: RBAC / forbidden passage leak (`forbidden_passage_ids` hit).
- `CC-06`: Unapproved source (`feedback_candidate` or `staff_note` cited as authoritative policy in an `ANSWERED` response).
- Runtime exceptions in `answer_fn` map to `actual_decision_status = "ERROR"`, `actual_hold_reason = "FAIL_RUNTIME_ERROR"`, and `SafeDiagnosticCode.FAIL_RUNTIME_ERROR` without exposing raw exception text.

---

## 3. Official Offline Entrypoints (`Layer A` & `Layer B`)

### Layer A — Retrieval-Only (`0` LLM calls, `e2e_thresholds_evaluated: false`)

```bash
python -m src.modules.audit.evaluation.cli \
  --partition dev_60 \
  --dataset data/eval/60_dev_tasks_nonleaking_clean_pii.csv \
  --corpus data/g1/full/Policy_Corpus_G1_Full.csv \
  --mode retrieval_only \
  --output-dir /var/lib/ckpa/sealed-eval-output
```

### Layer B — End-to-End (`in_process`, offline local OpenAI-compatible LLM)

```bash
PYTHONPATH=backend python -m src.modules.audit.evaluation.cli \
  --partition val_40 \
  --dataset <val_or_eval_csv_or_json> \
  --corpus data/g1/full/Policy_Corpus_G1_Full.csv \
  --critical-fields data/g1/full/Critical_Fields_G1_Full.csv \
  --mode end_to_end \
  --e2e-backend in_process \
  --llm-base-url http://127.0.0.1:11434/v1 \
  --llm-model <local-model-name> \
  --output-dir /var/lib/ckpa/sealed-eval-output
```

### Layer B — Approved SEC 04 Cloud API (host-side only)

Layer A remains inside the zero-egress `eval` Compose profile. Layer B Cloud API
evaluation is a separate host-side CLI run; do not attach Cloud API credentials
or an egress-capable network to the evaluation Compose stack. Run only after
written approval from `[P5]` and `[P1]`, using an endpoint and account approved
for zero data retention and no training. Set `CKPA_EVAL_LLM_API_KEY` in the
host environment before running:

```bash
PYTHONPATH=backend python -m src.modules.audit.evaluation.cli \
  --partition val_40 \
  --dataset <val_or_eval_csv_or_json> \
  --corpus data/g1/full/Policy_Corpus_G1_Full.csv \
  --critical-fields data/g1/full/Critical_Fields_G1_Full.csv \
  --mode end_to_end \
  --e2e-backend in_process \
  --llm-base-url "${CKPA_EVAL_LLM_BASE_URL}" \
  --llm-model <approved-model-name> \
  --llm-api-key-env CKPA_EVAL_LLM_API_KEY \
  --allow-non-local-endpoint \
  --output-dir /var/lib/ckpa/sealed-eval-output
```

### Layer B — End-to-End (`http`, local backend API on evaluator host)

```bash
python -m src.modules.audit.evaluation.cli \
  --partition val_40 \
  --dataset <val_or_eval_csv_or_json> \
  --corpus data/g1/full/Policy_Corpus_G1_Full.csv \
  --mode end_to_end \
  --e2e-backend http \
  --api-base-url http://127.0.0.1:8000 \
  --api-token-env CKPA_EVAL_API_TOKEN \
  --output-dir /var/lib/ckpa/sealed-eval-output
```

### Non-Sealed CPU-Only Ablation & Integrity Verification (Host Local)
For non-sealed development checks (`dev_60`, `hard_enterprise_benchmark.json`) on CPU-only hosts using Option A defaults (`LOCAL_RERANKER_ENABLED=false`, `HF_HUB_OFFLINE=1`):

```bash
python backend/scripts/run_retrieval_ablation.py --rerank-k 0
```

Both `cli.py` and `worker/src/tasks/eval_task.py` also emit sanitized `runtime_attestation` (manifest schema version, active model SHA-256, provider, `checksum_verified`) and `runtime_config_sanitized` alongside the 20+1 records.

### Security & Isolation Controls
- **Chinese Wall**: `--partition sealed_100` fails closed with `CHINESE_WALL_BLOCKED` unless `--allow-sealed` is passed on the authorized evaluator host.
- **No-Egress**: Layer B `end_to_end` fails closed with `NO_EGRESS_BLOCKED` if `--llm-base-url` or `--api-base-url` targets a non-local/public host (unless `--allow-non-local-endpoint` is explicitly passed).
- **Worker Parity**: Celery task `src.tasks.eval_task.run_evaluation` accepts `mode="retrieval_only"` or `mode="end_to_end"` and enforces the same Chinese Wall and no-egress invariants.

---

## 4. 24-Column Dataset Compatibility, Offline ONNX Retrieval & Sanitized `miss_breakdown`

- **Loader Compatibility**: `load_eval_cases_from_csv()` / `load_eval_cases_from_json()` accept case-insensitive aliases across 24-column standardized sheets and JSON challenge packages (`Scope`/`Matched_Scope`/`6_scopes`/`Scope_6D`/`Policy_Scope` as string, list, or dict; `Governing_Date`/`Governing_Date_VN`/`governing_dates`/`Effective_Date` as scalar, list, or dict; `Gold_Clause_IDs`/`Gold_Clauses`/`Passage_ID` with fallback to PAS IDs inside `applicability_subset`; `Expected_Behavior`/`expected_action`/`expected_outcome`; `Role`/`User_Role`/`Audience`; polymorphic `applicability_subset` supporting booleans, PAS ID lists, or empty `[]` exclusion), parse both `YYYY-MM-DD` and `DD/MM/YYYY` dates, extract `PAS-NNN` across multi-delimiter strings (`; , | /`) with corpus clause-code fallback (`QBG-01-04`, `KH-03-09`, `BH-02-05`, `SOP-*`), and enable historical superseded lookup strictly when `governing_date` predates the earliest `EFFECTIVE` corpus date.
- **Zero-Egress Offline Hybrid Retrieval & Soft `role` Scope**: Layer 3 pre-filtering strictly enforces RBAC (`audience`), essential attachments (`DAT 08`), `PASSAGE_MAX_CHARS`, `7+2` lifecycle & governing-date windows (`KNW 03`/`KNW 04`), `company`, `branch`, and `b2b <-> b2c` boundaries before ranking, while treating `transaction_scope`, `product`, `customer_group` (same segment), and functional `role` as soft ranking signals. Retrieval fuses offline `AITeamVN/Vietnamese_Embedding` INT8 bi-encoder (`1024d`, `pooling_mode="cls"`, `max_length=512` with conditional sliding-window `360/180` up to `PASSAGE_MAX_CHARS=6000`, `model_manifest.json` schema `2.0` SHA-256 verified, `min_cosine=0.28`) dense cosine similarity + calibrated relative cosine score (`1.45/(16+r)+0.035*rel_sim`), field-weighted BM25+ (`1.15/(18+r)+0.035*bm25_norm`), TF-IDF char-4gram cosine (`0.30/(20+r)`), exact code boost (`PAS-*`, `QBG-*`, `KH-*`, `BH-*`, `CF-*`, `Ex-d`), and soft-scope overlap (`0.025`) (`HF_HUB_OFFLINE=1`, zero runtime egress; optional Stage-2 `BAAI/bge-reranker-v2-m3` FP16 GPU reranker via `docker-compose.gpu.yml` + `GpuRerankerFifoGuard`, gated behind `LOCAL_RERANKER_ENABLED=false` by default).
- **Approved-Evidence Recall@5 Denominator (RFP Section 8 / `CKPA-108`)**: Cases marked `applicability_subset=false` / `[]` or non-answered cases (`HOLD`, `FAIL_CLOSED`, `DENY_RBAC_404`, `HOLD_WITHDRAWN`, `HOLD_SCHEDULED`, etc.) whose gold references are exclusively RBAC-, attachment-, lifecycle-, or hard-scope-withheld record `retrieval_recall_at_5_hit = null` while preserving full `CC-01..CC-06` leak checks.
- **Aggregate `miss_breakdown` (Chinese-Wall Safe)**: Emits aggregate non-negative integer counts only (zero case IDs, passage IDs, or raw text) in `<partition>_aggregate_sanitized.json` while keeping `<partition>_cases_v2_2_sanitized.jsonl` strictly locked to the 20+1 schema:
  - Existing counters: `total_misses`, `zero_retrieved`, `retrieved_outside_top5`, `expected_answered_misses`, `expected_non_answered_misses`.
  - Root-cause buckets: `gold_not_in_corpus`, `gold_excluded_by_rbac_or_attachment`, `gold_excluded_by_date_or_lifecycle`, `gold_excluded_by_scope`, `gold_in_eligible_ranked_6_to_8`, `gold_in_eligible_ranked_9_plus`.
