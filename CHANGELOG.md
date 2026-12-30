# Changelog

All notable changes to the **SongNhat CRM Knowledge & Policy Assistant (CKPA)** Build Repository are documented in this file.

---

## [1.0.0] - 2026-12-28 (Gate G4 Pre-Handover Release Candidate)

### Added
- **LF Manifest Integrity & Git Hygiene (`G4-08`, `G4-09`)**: Integrated `.gitattributes` (`ops/evidence/**` and `**/SHA256SUMS.txt` pinned to `eol=lf`) and `.graphifyignore`, ensuring 100% raw SHA-256 verification across Windows and Linux checkouts without mutating historical evidence blobs.
- **OPS 07 Isolated Drill Target Guard (`G4-07`)**: Added fail-closed target validation and `--allow-prod-target` override to `backend/scripts/ops07_backup_restore_replay.py` so `--mode postgres` refuses implicit/default production `DATABASE_URL` or `Redis DB 0` targets unless explicitly authorized; documented isolated PostgreSQL 16 + `Redis DB 14` DR drill procedure in `docs/04-setup-and-operations.md`.
- **Celery Worker Reliability & Dead-Letter Hook (`G4-14`)**: Enabled `task_acks_late=True`, `task_reject_on_worker_lost=True`, bounded global task timeouts (`180s` soft / `240s` hard), strict `60s`/`90s` purge timeouts on `withdraw_and_purge_cache`, and a PII/secret-safe `task_failure` dead-letter logging hook in `worker/src/celery_app.py`.
- **Shared Active-View & Admin IAM Race Guards (`G4-15`)**: Added `useActiveViewGuard` (`inFlight` lock + monotonic `seqRef` + `searchRequestSeqRef` verification) across `/evidence`, `/chat`, and `EvidenceDrawer`, plus a `250ms` debounced monotonic loader (`createLatestDebouncedLoader`) on `/admin/users`.
- **Gate G4 Guardrail Regression Suite**: Added AST boundary, secret-redaction, `k >= 5` open-exit privacy, malformed 6D scope, `pv:` withdrawal tombstone, `LOCAL_ONNX_STRICT_STARTUP`, and Celery config tests in `backend/tests/core/test_g4_pr3_guardrails.py`.
- **Option D v2 Frontend Redesign (`Spec 024`)**: Delivered `vi-VN` Astryx UI primitives and self-hosted fonts, unified API auth/`AbortSignal` transport, asymmetric `/chat` workspace with `INV-03` cancel and side-by-side `EvidenceDrawer`, `Ctrl+K` `CommandPalette` + leaf `1Hz` `EffortBar`, Master-Detail `/evidence`, modal PII-locked `/referrals`, and lazy 4-tab `/admin` SoD console with zero-CLS `/admin/users` and error boundaries.
- **Worker Mypy CI & Backend JSON Logging (`F-03`, `F-14`)**: Added `mypy --ignore-missing-imports worker/src` to the `worker-syntax-check` workflow in `.github/workflows/ci.yml` and wired backend stdlib and `structlog` JSON logging in `staging` and `production` environments.
- **Streaming Open-Exit Export & ONNX Dev Extra (`Spec 029`)**: Added streaming open-exit export hardening (`Spec 029`), optional ONNX export dev extra, and updated `.graphifyignore` hygiene guards.

### Changed
- **Release Packaging Parity (`G4-02`)**: Unified application version strings to `1.0.0` across `backend/pyproject.toml`, `backend/src/main.py` (`FastAPI` metadata & `/health`), `frontend/package.json`, and `frontend/package-lock.json` (final `v1.0.0` Git tag deferred until human/S4 sign-off).
- **Production Compose ONNX Volume & Nginx Domain Templating (`G4-01`, `G4-16`)**: Restored `${CKPA_MODELS_HOST_DIR:-./models_cache}:/opt/ckpa/models:ro` under `volumes: !override` for `backend` and `worker` in `docker-compose.prod.yml`; templated `NGINX_SERVER_NAME` via `envsubst` in `infra/nginx/nginx.prod.conf`; synchronized `.env.example` and `README.md` with `AITeamVN/Vietnamese_Embedding` (`vietnamese-embedding`) and `backend/scripts/export_onnx_models.py`.
- **Modular Monolith Inward-Only `shared/` Boundary (`G4-10`)**: Moved `CriticalFieldItem` and `ApplicabilityCandidate` to `backend/src/shared/dto.py` (with backward-compatible re-exports in `src/modules/policy/schemas.py`) and guarded protocol-only `AnswerPackage` typing under `TYPE_CHECKING` in `backend/src/shared/contracts.py`.
- **Strict Production ONNX Startup Attestation (`G4-13`)**: Updated `Settings.verify_sec06_test_prod_isolation()` in `backend/src/config.py` to require `LOCAL_ONNX_STRICT_STARTUP=True` in `staging` and `production` whenever `LOCAL_ONNX_RETRIEVAL_ENABLED=True`, and documented Option A `1024d` in-memory LRU (`<= 300` pilot passages, `1,024` hard cap) vs Wave-2 `VECTOR(1024)` migration in `docs/02-architecture.md` and `docs/04-setup-and-operations.md`.
- **RAG, Worker, Frontend Stability & Docker ONNX Mounts (`Spec 026`, `Spec 027`, `Spec 031`)**: Remediated retrieval/ONNX performance and edge-case findings (`Spec 026`), frontend stability, race conditions, PII parity, and bundle performance (`Spec 027`), and post-Spec-030 audit findings including Docker ONNX volume mounts (`Spec 031`).
- **Production Infrastructure Hardening (`Spec 028`)**: Pinned production Docker Compose images/settings, applied container `cap_drop`, and tightened Nginx rate limits.
- **Extended Vietnamese Unicode NFC Normalization (`F-16`)**: Expanded Unicode NFC normalization across Vietnamese text processing paths, normalizing to NFC before PII redaction for consistent matching and validation.

### Security & Privacy
- **Leak-Log Secret Redaction (`G4-05`)**: Removed raw `output_preview` (`output_text[:300]`) from `ERROR` logs in `scan_llm_output_for_leaks()` (`backend/src/shared/injection_guard.py`), logging only `leak_signals`, `output_length`, and `output_sha256`.
- **OPS 08 Open-Exit Data Minimization (`G4-06`)**: Enforced `k >= 5` cohort suppression and stripped `requester_id` / `reporter_id` on `referrals.jsonl` and `feedback_candidates.jsonl` for non-full-exit roles (`steward`, `policy_owner`) in `export_open_handover_bundle_async()`, while applying `_redact_pii_text` / `_redact_pii_value` to `policy_lifecycle_events.reason` and `audit_logs.jsonl`.
- **Fail-Closed 6D Scope Parsing (`G4-11`)**: Hardened `scope_matches_filter()` in `backend/src/shared/scope.py` to return `False` on malformed delimited scope tokens (e.g., `"company:"`, `"role="`, `"company:SN;branch:"`), matching Layer-2 `SelectionService` fail-closed semantics.
- **Policy-Version Withdrawal Tombstone & Epoch Sync (`G4-12`)**: Indexed `policy_version_ids` in `PermissionScopedRetrievalCache`, checked `ckpa:withdrawn:pv:{id}` alongside `dv:` in `_has_redis_tombstone()`, and incremented `ckpa:retrieval_cache:epoch` inside `worker/src/tasks/index_task.py:withdraw_and_purge_cache`.
- **Audit Security, RBAC & Per-Request CSP Nonce (`Spec 025`, `Spec 029`, `Spec 030`)**: Remediated critical RBAC and defense-in-depth audit findings (`Spec 025`, `Spec 029`), introduced per-request Content-Security-Policy nonce middleware, and patched `postcss` (`Spec 030`).
- **Pre-Handover Security Hardening (`F-05`, `F-06`, `F-08`, `F-11`, `F-15`)**: Enforced `O1` optional CRM-context config hard-lock (`F-05`); hardened prompt-injection detection with NFKC and zero-width character stripping (`F-06`); added `PolicyVersion` `SELECT ... FOR UPDATE` row locking with `KNW-03` self-approve SoD enforcement across `APPROVED`/`SCHEDULED`/`EFFECTIVE` transitions plus prior `owner_reviewed` actor verification (`F-08`); enforced Zero-Data-Retention `store=false`, full IPv4/IPv6/private/Azure WireServer `LLM_BASE_URL` anti-SSRF validation, and `follow_redirects=False` (`F-11`); and pinned all GitHub Actions in `.github/workflows/ci.yml` to verified commit SHAs with `persist-credentials: false` (`F-15`).

---

## [0.3.8-g3-rc] - 2026-12-19 (`8b4ac34`)

- Gate G3 Supervised Pilot Release Candidate: Live Azure VM hardening (`OPS 06` uptime probes, `OPS 07` 35-day backup retention & `ProtectionLedger` replay, `OPS 08` Open-Exit ZIP v2.0 + stdlib neutral verifier, `SEC 07` Redis-persisted `emergency-disable`), PostgreSQL IAM (`20` named users / `5` CCU), and `AITeamVN/Vietnamese_Embedding` INT8 zero-egress ONNX hybrid retrieval (`Spec 021`).

## [0.3.7.8-g2-rc] - 2026-12-15 (`62619a9`)

- Gate G2 Independent Acceptance Release Candidate (`Option B PASS`, `0` Critical Control defects, Rubric V2.2 `20+1` evaluation harness, 5-layer deterministic policy & post-generation `ValidationGate`).
