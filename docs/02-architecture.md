# 02 — Kiến trúc Tổng thể: Modular Monolith → Microservices (Commercial & RFP-Compliant)

> **Phạm vi tài liệu:** Tài liệu kiến trúc chuẩn & báo cáo đánh giá kiến trúc cho hệ thống **SongNhat CRM Knowledge & Policy Assistant (CKPA)**, đồng bộ trên mã nguồn thực tế tới mốc `v0.3.7.8-g2-rc` (Spec 020 & Spec 021) (**6 Bounded Contexts + 1 module `evaluation` độc lập** tại `backend/src/modules/` + **1 `ai_gateway`** tại `backend/src/ai_gateway/`, bảo toàn **5 tầng**, `13` nhóm route `/api/v1/*` với `56` endpoints + `3` probe routes `/health`, `/ready`, `/health/ready`, `backend/src/db.py` với `25` bảng ORM / `10` Alembic migrations, `3` module Worker gồm `7` Celery tasks & `3` Beat jobs tại `worker/src/`, `7` routes tại `frontend/src/app/`, và `10` Ports tại [backend/src/shared/contracts.py](../backend/src/shared/contracts.py)). Xem thêm báo cáo đánh giá theo mô hình 8 lớp tại [ai-8-layer-architecture-report.md](./ai-8-layer-architecture-report.md).
>
> **Nguyên tắc RFP & Thương mại:**
> - Giữ rạch ròi giữa **Mandatory Base Scope (`M`)** và **Optional (`O` / `O1`)**: Base Scope **không chứa dữ liệu khách hàng thật**, chỉ vận hành trên 2 schema CSV UTF-8 (`Passages` 21 cột & `Critical Fields` 23 cột). Tùy chọn `O1` (1 bản ghi CRM tối thiểu do nhân viên có quyền chọn) tách biệt về cấu hình (`ENABLE_O1_CONTEXT_IMPORT=False`), định giá, đánh giá pháp lý và kiểm thử riêng.
> - **Không khóa nhà cung cấp (Vendor-Neutral — RFP Mục 6 & Mục 13):** Không phụ thuộc cố định vào 1 nhà cung cấp LLM, cloud hay workflow engine ngoài; bảo đảm khả năng xuất dữ liệu mở (`OPS 08`).
> - **Lộ trình thương mại hóa (Evolutionary Architecture):** Bắt đầu bằng **Modular Monolith chặt ranh giới** (tối ưu TCO, transaction nguyên tử cho G1–G3 và 10 tuần triển khai), thiết kế sẵn **Ports & Adapters + Domain Events (Outbox)** để tách dần thành **6 Microservices thương mại** (hỗ trợ đa doanh nghiệp/multi-tenant, AI Gateway độc lập, scale ngang) mà không phải viết lại nghiệp vụ lõi.

---

## 1. Sáu Bất biến Kiến trúc Bắt buộc (`INV-01 .. INV-06`)

Mọi thay đổi hiện tại (Monolith) và khi tách Microservices về sau bắt buộc bảo toàn `6` bất biến sau (kiểm chứng bởi `test_srs_scaffold_contracts.py` & `test_architecture_contracts.py`):

| Mã | Tên bất biến | Quy tắc kỹ thuật bắt buộc | Ánh xạ RFP |
|---|---|---|---|
| **INV-01** | **Policy Control Outside Prompt** | RBAC (`audience`), trạng thái vòng đời (`7+2`), `governing_date` giờ Việt Nam (`Asia/Ho_Chi_Minh`), `6` chiều `scope`, phát hiện xung đột (`DAT 05`) và toán học ngưỡng `critical_fields` chạy bằng code Python/SQL xác định — **tuyệt đối không giao cho prompt LLM**. | `DAT 04–06`, `ANS 02`, `ANS 04`, `SEC 01` |
| **INV-02** | **Fail-Closed** | Nếu danh tính (`401`/`501`), quyền (`403`), DB thẩm quyền (`503 AUTHORITY_UNAVAILABLE`), quota (`429`) hoặc LLM Gateway lỗi/chưa cấu hình → dừng trả lời an toàn (`HOLD`), không suy đoán từ trí nhớ mô hình và hướng dẫn tra cứu thủ công / Local Referral. | `ANS 06`, `SEC 05`, `OPS 05` |
| **INV-03** | **No Pre-Verification Streaming** | Cấm stream câu trả lời ra UI trước khi hoàn tất Layer 5 (`ValidationGate`: đối chiếu trích dẫn nguyên văn, kiểm tra toàn vẹn `CriticalField`, re-fetch authoritative state từ DB). Luôn giữ `ENABLE_ANSWER_STREAMING = False`. | `ANS 03`, `KNW 04`, `Mục 5 (tr.7)`, `SEC 05` |
| **INV-04** | **Deterministic Critical Output** | Giá trị, toán tử (`<=, <, >=, >, ==, in, between, required`), đơn vị, tiền tệ (`VND/USD`), vai trò phê duyệt, thời hạn, ngoại lệ và hồ sơ bắt buộc lấy trực tiếp từ `critical_fields` và render thành phần UI cố định; văn xuôi LLM không được thay đổi. | `DAT 06`, `ANS 04`, `OPS 04` |
| **INV-05** | **Untrusted Data Isolation** | Câu hỏi người dùng và `<retrieved_passages>` là dữ liệu không đáng tin cậy (bọc XML escape, quét Prompt Injection `CKPA-97`, lọc PII `SEC 02`, kiểm tra không chứa secret). Cấm web search, cấm tool tùy ý, cấm huấn luyện trên dữ liệu khách hàng (`LLM_ALLOW_TRAINING=False`, `LLM_ZERO_DATA_RETENTION=True`). | `ANS 08`, `SEC 02`, `SEC 04` |
| **INV-06** | **Atomic Authoritative Withdrawal** | Thu hồi chính sách (`withdrawn`) commit DB trước khi phản hồi xác nhận, đánh dấu `is_stale = True` các `AnswerPackageRecord` bị ảnh hưởng, chặn generation đang chạy ở Layer 5 (*Worked Case 9*) và xóa vật lý cache Redis trong `<= 300s`. | `KNW 04`, `SEC 05`, `OPS 05` |

---

## 2. Đánh giá Kiến trúc Hiện tại (Architecture & Coupling Audit @ `v0.3.7.8-g2-rc` — Spec 020 & Spec 021)

Kiểm toán trực tiếp mã nguồn `backend/src/`, `worker/src/`, `frontend/src/` và `infra/` xác nhận kiến trúc **Modular Monolith 6 Bounded Contexts + module `evaluation` độc lập + `ai_gateway`** đáp ứng tốt **Base Scope (`M`)**, đạt đồ thị phụ thuộc **DAG 0 vòng lặp** và bảo toàn đủ 6 bất biến `INV-01..06`, trong khi vẫn quản lý minh bạch các nhánh đọc ORM 1 chiều còn lại và một số hạng mục kỹ thuật trước G3/G4.

### 2.1 Bốn lỗ hổng Runtime (Pre-RC / G2) & Hardening — Đã xử lý toàn bộ `G1–G4`

| # | Vị trí hiện tại | Hiện trạng thực tế (`v0.3.7.8-g2-rc` / Spec 020 & 021) | Tác động RFP / Thương mại |
|---|---|---|---|
| **G1** | [answer/router.py](../backend/src/modules/answer/router.py) & [answer/service.py](../backend/src/modules/answer/service.py) | **Đã xử lý:** Nối `POST /api/v1/answer`, `/follow-up`, `/regenerate` vào `execute_pipeline`, gắn telemetry headers `X-CKPA-*`, khóa RBAC `allow_future_preview`, giữ chỗ quota nguyên tử trước khi gọi LLM, chuẩn hóa thứ tự flush FK PostgreSQL (`AnswerPackageRecord` → `AnswerCitationRecord`). | Luồng E2E Layer 2–5 chạy thông; `/withdraw` đánh dấu `stale_answers_marked >= 1` (đóng Issue #48). |
| **G2** | [knowledge/retrieval/service.py](../backend/src/modules/knowledge/retrieval/service.py), [ai_gateway/local_onnx.py](../backend/src/ai_gateway/local_onnx.py) & [policy/selection/service.py](../backend/src/modules/policy/selection/service.py) | **Đã xử lý:** `search_hybrid(...)` thực thi pre-filter cứng (`audience`, `DocumentVersion.status`/`Passage.status` fail-closed, `has_essential_attachments`, `PASSAGE_MAX_CHARS`, `7+2` lifecycle & `governing_date`, `company`, `branch`, ranh giới `b2b <-> b2c`) + hybrid ranking hợp nhất **ONNX bi-encoder offline zero-egress** (`AITeamVN/Vietnamese_Embedding` INT8 `1024d`, `pooling_mode="cls"`, `max_length=512` kèm conditional sliding-window `360/180`, `min_cosine=0.28`, [model_manifest.json](../backend/models/model_manifest.json) schema `2.0`, `LOCAL_ONNX_RETRIEVAL_ENABLED=True`), **BM25+ tách biên từ theo trường**, **char-4gram TF-IDF** và **soft 6D scope** (kể cả soft `role` trong Layer 3), tùy chọn bật **Stage-2 cross-encoder GPU** (`BAAI/bge-reranker-v2-m3` FP16 qua `docker-compose.gpu.yml` + `GpuRerankerFifoGuard`, mặc định CPU-Only `LOCAL_RERANKER_ENABLED=False`) & **pgvector runtime** (`EMBEDDING_RUNTIME_ENABLED`), cùng Redis epoch cache & tombstone-before-delete. Đồng thời `DAT 05` nhóm xung đột đa phiên bản theo `(policy_id, authority_tier)` để tránh false conflict. | Trả `PassageSummary` xác thực với chất lượng ngữ nghĩa cao ngay trong môi trường offline zero-egress (`HF_HUB_OFFLINE=1`); tránh over-hold giả giữa các chính sách độc lập. |
| **G3** | [backend/src/ai_gateway/gateway.py](../backend/src/ai_gateway/gateway.py) & [answer/service.py](../backend/src/modules/answer/service.py) | **Đã xử lý:** Nối `OpenAICompatibleGateway` (`LLMGeneratorPort`, `LLM_BASE_URL` trong `config.py`, non-stream `INV-03`, `SEC 04`, ngân sách token `OPS 08`, pooled `httpx.AsyncClient` đóng sạch lúc shutdown). | Layer 4 chuẩn vendor-neutral (Cloud API trước, AI Local sau); fail-closed `HOLD` khi lỗi/thiếu key. |
| **G4** | [policy/admin/service.py](../backend/src/modules/policy/admin/service.py), [main.py](../backend/src/main.py) & [docker-compose.prod.yml](../docker-compose.prod.yml) | **Đã xử lý:** `emergency_disable` lưu trên Redis shared state (`ckpa:emergency_disable`), cho phép `POLICY_OWNER` & `ADMINISTRATOR`; hardening `SEC 06` (HTTP security headers, tắt OpenAPI ở `staging`/`production`, OIDC bắt buộc ở `prod`, `docker-compose.prod.yml` + `nginx.prod.conf`). | An toàn multi-replica; cô lập Test/Prod kiểm chứng lúc khởi động (`lifespan`). |

### 2.2 Kiểm toán Khớp nối Chéo Bounded Context (`0` Vòng lặp — DAG Sạch, `13` Nhánh Đọc ORM 1 Chiều trên `7` Tệp)

Sau các đợt tái cấu trúc & hardening kiến trúc, toàn bộ vòng phụ thuộc ở cả **cấp module lẫn cấp tệp** trong `backend/src/` đã được loại bỏ hoàn toàn (`0` cycles — được bảo vệ tự động bằng các AST DAG guard trong [backend/tests/core/test_architecture_hardening.py](../backend/tests/core/test_architecture_hardening.py)):
- **Tách `modules/evaluation/` độc lập khỏi `modules/audit/`:** `evaluation` là module cấp cao đứng riêng phía trên các domain module (`answer`, `knowledge`, `policy`), cắt hoàn toàn vòng phụ thuộc ngược vào `audit`.
- **Cắt vòng `shared ↔ modules`:** [backend/src/shared/contracts.py](../backend/src/shared/contracts.py) chỉ import DTO trực tiếp từ [backend/src/shared/dto.py](../backend/src/shared/dto.py) (riêng `AnswerPackage` chỉ import trong nhánh `TYPE_CHECKING`), đồng thời `VN 01` và `ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS` nằm tại `shared/vn_glossary.py` & `shared/constants.py`.
- **Xóa vòng tệp `answer/models.py ↔ answer/stale.py` & vòng `answer ↔ knowledge`:** Đăng ký mặc định các port tập trung tại [backend/src/bootstrap.py](../backend/src/bootstrap.py) (`register_default_ports()`) và `answer/__init__.py` (đăng ký `AnswerStalePort` không tạo import ngược).
- **Cắt nhánh `knowledge → policy`:** Thay thế import ORM trực tiếp bằng `CriticalFieldReadPort` và `PolicyIngestionPort` (triển khai tại [backend/src/modules/policy/knowledge_adapter.py](../backend/src/modules/policy/knowledge_adapter.py)).
- **Tách `identity`, `policy/admin` và `answer` khỏi `audit`:** Ghi nhật ký kiểm toán và kiểm tra/đo hạn mức đi qua `AuditMeterPort` (không còn domain module nào import `modules/audit/`).

Đồ thị phụ thuộc module hiện là **DAG 1 chiều nghiêm ngặt** (`{identity, collaboration, knowledge} ← policy ← answer ← {audit, evaluation}`). Kiểm toán AST thực tế ghi nhận còn **13 import ORM 1 chiều trên 7 tệp** (trong tổng `39` cross-module imports) — tất cả đều là phụ thuộc đọc/vận hành **1 chiều** theo đúng hướng DAG, không tạo vòng lặp:

| # | Tệp nguồn (Module gọi) | Import ORM 1 chiều từ Module khác | Bản chất DAG & Hướng gỡ tiếp (G3/G4) |
|---:|---|---|---|
| 1 | `answer/service.py` (`answer`) | `policy.models`: `PolicyVersion` | Phụ thuộc 1 chiều `answer → policy`; giai đoạn sau đi qua `PolicyGatePort` / DTO. |
| 2 | `answer/validation/service.py` (`answer`) | `policy.models`: `CriticalField`, `PolicyVersion` | Đã tách khỏi HTTP router (`validation/router.py` chỉ còn adapter mỏng); phụ thuộc 1 chiều, sau chuyển qua Policy Read Port. |
| 3 | `policy/admin/service.py` (`policy`) | `knowledge.models`: `ChangeImpactReport`, `DocumentVersion`, `Passage`, `PassageEmbedding` | Đã cắt `audit.models` qua `AuditMeterPort`; nhánh 1 chiều `policy → knowledge` giai đoạn sau chuyển sang Domain Event `PolicyWithdrawn`/`PolicyLifecycleChanged`. |
| 4 | `policy/service.py` (`policy`) | `knowledge.models`: `Document`, `DocumentVersion`, `Passage` | Đọc 1 chiều metadata nguồn `policy → knowledge`; giai đoạn sau đi qua Knowledge Read Port. |
| 5 | `policy/selection/router.py` (`policy`) | `knowledge.models`: `Passage` | Đọc 1 chiều `scope-options` (`policy → knowledge`); sau chuyển qua Knowledge Read Port. |
| 6 | `audit/service.py` (`audit`) | `collaboration.feedback.models`: `FeedbackCandidate`; `collaboration.referral.models`: `LocalReferral`; `knowledge.models`: `Passage`; `policy.models`: `CriticalField`, `PolicyLifecycleEvent`, `PolicyVersion` | Đọc 1 chiều phục vụ xuất mở `OPS 08` & thống kê; sau chuyển sang Read Port xuất dữ liệu. |
| 7 | `audit/dr_restore.py` (`audit`) | `answer.models`: `AnswerCitationRecord`, `AnswerPackageRecord`; `identity.models`: `User`; `knowledge.models`: `DocumentVersion`, `Passage`, `PassageEmbedding`; `policy.models`: `CriticalField`, `PolicyVersion` | Đọc/replay 1 chiều phục vụ diễn tập khôi phục DR `OPS 07` (`audit` đứng tầng trên, không tạo cycle). |

### 2.3 Khoảng trống Kiến trúc & Nợ Kỹ thuật Hiện hữu (Đánh giá Sau Hardening)

| Mức độ | Hạng mục phát hiện trên mã nguồn | Trạng thái & Hướng xử lý đề xuất |
|---|---|---|
| **Đã xử lý (RAG)** | **Nâng cấp lõi RAG Base Scope (tới Spec 020 & Spec 021):** | 1) **Eval Harness Rubric V2.2 (`evaluation/harness.py` + `worker/src/tasks/eval_task.py` + `GET /api/v1/evaluation/runs/{run_id}/cases` + `docker-compose.eval.yml`):** xuất bản chứng cứ chuẩn 20+1 (`RubricV22CaseRecord`) kèm `runtime_attestation` đã làm sạch, tách rạch ròi Layer A (Retrieval `Recall@5`/`Hit@8`/`MRR`/0-leak, 0 LLM calls trong mạng nội bộ `ckpa-strict-internal`) & Layer B (E2E `in_process`/`http`), hỗ trợ 24 cột CSV & JSON benchmark (`hard_enterprise_benchmark.json`, `sibling_disambiguation_benchmark.json` tại `backend/tests/fixtures/`), đếm mẫu số Recall@5 theo bằng chứng được duyệt (`applicability_subset` / non-answered withheld -> `null`) và bảo vệ Chinese Wall `sealed_100`. 2) **Delta Indexing & Offline ONNX Hybrid Retrieval:** chuẩn hóa Unicode NFC khi nạp CSV, `IndexingDispatchPort` tự kích hoạt `index_passages` sau commit, migration `20261208_02` thêm `passage_embeddings.content_sha256` & `ix_passages_clause_ref_trgm`, hợp nhất **ONNX bi-encoder offline (`AITeamVN/Vietnamese_Embedding` INT8 `1024d` `cls` tại `ai_gateway/local_onnx.py` với `model_manifest.json` schema `2.0`, `SlidingWindowConfig` `360/180` cho văn bản `> 512` token tới `PASSAGE_MAX_CHARS=6000` & `min_cosine=0.28`) + BM25+ tách biên từ theo trường + char-4gram TF-IDF + soft 6D scope (gồm soft `role` trong `shared/scope.py`)**, fallback mixed-diacritic, tùy chọn Stage-2 GPU (`BAAI/bge-reranker-v2-m3` FP16 qua `docker-compose.gpu.yml` + `GpuRerankerFifoGuard`) và ngưỡng fail-closed truy vấn rỗng/vô nghĩa. 3) **Bounded Repair Call #2, Token Budget, Resilience & UX:** `ai_gateway/token_budget.py` (đếm token hiệu chuẩn tiếng Việt, công bố rõ `X-CKPA-Dropped-Passages` & `uncertainty_note` — không cắt cụt âm thầm), `ai_gateway/resilience.py` (`CircuitBreaker`), `ai_gateway/prompts.py` (`PromptRegistry` + `X-CKPA-Prompt-Version`), Repair Call #2 giới hạn `<= 2` calls/package & `< 12s` (`LLM_REPAIR_ENABLED=True`, chỉ sửa lỗi định dạng/trích dẫn hồi phục được), tính `estimated_cost_vnd` thật, nối `citation_ux.py`, follow-up kế thừa an toàn `scope`/`governing_date`/`<previous_question>` (không tái dùng hướng dẫn cũ), stage callbacks (`shared/callbacks.py`), và `GET /api/v1/feedback/curation-export` (`auto_applied=False`, `k >= 5`). |
| **Đã xử lý (Kiến trúc)** | **Đồ thị phụ thuộc DAG `0` vòng lặp (`modules/evaluation/`, `shared/dto.py`, `bootstrap.py`, `CriticalFieldReadPort`/`PolicyIngestionPort`, `AuditMeterPort`), `RetrievalPort` leak, `validation/router.py` SQL, `direct_redis_purge_fallback` epoch, runtime `query_embedding` & migration GIN/HNSW:** | Đã tách `modules/evaluation/` độc lập khỏi `modules/audit/`, gom DTO vào `shared/dto.py`, chuyển đăng ký port tập trung vào `bootstrap.register_default_ports()` + `answer/__init__.py`, cắt `knowledge → policy` bằng `policy/knowledge_adapter.py` và tách `identity`/`policy/admin`/`answer` khỏi `audit` qua `AuditMeterPort` (`0` cycles ở cấp module & tệp, kiểm chứng bởi AST DAG guard trong `test_architecture_hardening.py`). Đồng thời xử lý xong `AnswerStalePort`, `shared/vn_glossary.py`, `shared/constants.py`, signature-aware `_invoke_retrieval_search` (`0` `isinstance(..., RetrievalService)`), tăng `ckpa:retrieval_cache:epoch` trong fallback Redis thu hồi, `ai_gateway/embeddings.py` (`embed_query_safe` fail-safe opt-in qua `EMBEDDING_RUNTIME_ENABLED`), migration `20261208_01` (`unaccent`/`pg_trgm`/GIN/HNSW), `ValidationService.verify_stored_answer_state`, và đánh dấu `SelectionRequest.gate_decision` là `deprecated=True` (`INV-01`). |
| **Trung bình** | **Tệp lớn tập trung nhiều trách nhiệm (God-files):** `admin/page.tsx` (1.972 dòng), `ingestion/service.py` (1.946 dòng), `answer/service.py` (1.877 dòng), `evidence/page.tsx` (1.209 dòng), `referrals/page.tsx` (1.060 dòng), `AnswerPackageRenderer.tsx` (1.010 dòng). | Không phá vỡ G2; lên kế hoạch tách module nội bộ (validator/upserter, tab components) sau khi chốt G2/G3 để tránh churn lớn. |
| **Thấp / Hoãn có chủ đích** | **Các nhánh hạ tầng Giai đoạn 2 / Post-G3:** `POST /api/v1/ingestion/o1/context/import` trả `403` khi `O1=False` và `501` nếu bật; chưa có bảng `outbox_events` và chưa bật PostgreSQL RLS (hiện đồng bộ trực tiếp trong transaction Monolith + RBAC SQL tầng ứng dụng); công cụ offline tiền biên tập PDF/bảng (`O`) để sau G3. | Phù hợp Base Scope (`M`) hiện tại; triển khai `outbox_events`, RLS, `O1` hoặc công cụ tiền biên tập offline khi có quyết định mở rộng sau G3. |
| **Vận hành (Trước Staging/Prod)** | **`infra/nginx/nginx.prod.conf`:** `server_name ckpa.songnhat.local` là placeholder và CSP còn `'unsafe-inline'`; khi **cả Celery lẫn Redis cùng sập** trong `/withdraw`, `admin/service.py` chỉ bật `_emergency_disabled` cục bộ trên process và trả `503`. | Bắt buộc thay `server_name` thật trước khi dựng staging/prod, rà bỏ `'unsafe-inline'` bằng nonce khi lên prod, và chạy Redis HA/AOF kèm cảnh báo giám sát `503`. |

---

## 3. Kiến trúc Hiện tại (Phase 1: Hardened Modular Monolith — Base Scope `M`)

Ở giai đoạn G1–G3 (1 công ty, `<= 20` named users, `<= 5` concurrent, `<= 30` tài liệu / `300` passages / `50` critical fields), hệ thống vận hành tối ưu bằng **Modular Monolith 6 Bounded Contexts + module `evaluation` độc lập + 1 `ai_gateway`** (bảo toàn **5 tầng** và `13` nhóm route `/api/v1/*`) + **PostgreSQL 16 (`pgvector` + `unaccent` + `pg_trgm`)** + **Redis 7** + **Celery Worker/Beat**.

```mermaid
flowchart TD
    subgraph sg_clients ["Người dùng Nội bộ (<= 20 Named / <= 5 Concurrent)"]
        U_STAFF["Sales / CSKH / Bảo hành (reader)"]
        U_OWNER["Policy Owner / Knowledge Steward"]
        U_ADMIN["Admin / Privacy / Independent Evaluator"]
    end

    subgraph sg_edge ["Edge & API Gateway"]
        NGINX["Nginx / API Gateway (TLS, Rate Limit, Request-ID)"]
        FE["Next.js 15 + Astryx Frontend (7 routes: /login, /, /chat, /evidence, /referrals, /admin, /admin/users)"]
    end

    subgraph sg_be ["FastAPI Modular Monolith (:8000 /api/v1 — 6 Bounded Contexts + evaluation + ai_gateway · 13 Routes / 56 Endpoints)"]
        T1["Tầng 1: Identity (DB IAM), RBAC, PII Guard, Injection Guard, Quota (identity, audit)"]
        T2["Tầng 2: Deterministic Policy & Selection Gate (policy [policy+selection+admin], knowledge [knowledge+ingestion])"]
        T3["Tầng 3: Pre-filtered Hybrid Retrieval (ONNX Vietnamese_Embedding 1024d + BM25+ + char-4gram + soft 6D scope + Redis Cache)"]
        T4["Tầng 4: Bounded Non-Streaming LLM Gateway (answer + ai_gateway/OpenAICompatibleGateway)"]
        T5["Tầng 5: Final Validation, Change Impact, Governance (answer/validation, collaboration [referral+feedback], policy/admin, audit, evaluation)"]
    end

    subgraph sg_data ["Data, Cache & Async Workers (Asia/Ho_Chi_Minh)"]
        PG["PostgreSQL 16 (25 bảng ORM + pgvector/unaccent/pg_trgm)"]
        REDIS["Redis 7 (Emergency Flag, Cache Epoch & Tombstones <= 300s, Session Lua ZSET, Celery Broker)"]
        WORKER["Celery Worker & Beat (3 modules / 7 tasks / 3 Beat schedules)"]
    end

    subgraph sg_ext ["Controlled External Boundary"]
        LLM["Vendor-Neutral LLM & Embedding Gateway (Zero Retention, No Training, <= 2 calls/pkg)"]
    end

    U_STAFF & U_OWNER & U_ADMIN --> NGINX
    NGINX --> FE
    NGINX --> T1
    FE --> T1
    T1 --> T2 --> T3 --> T4 --> T5
    T2 & T3 & T5 --> PG
    T1 & T3 & T5 --> REDIS
    T4 -->|"HTTPS (XML Isolated, Non-Stream, No PII)"| LLM
    T2 & T5 -->|"Async Jobs"| REDIS --> WORKER
    WORKER --> PG & REDIS
    WORKER -->|"Embedding Only"| LLM
```

### 3.1 Bản đồ 6 Bounded Contexts + `evaluation` + `ai_gateway` thực tế (`backend/src/`)

Cấu trúc thư mục vật lý trong `backend/src/` gồm **6 Bounded Contexts + 1 module `evaluation` độc lập** (`backend/src/modules/*`) + **1 `ai_gateway`** (`backend/src/ai_gateway/`), được nối port tập trung tại [backend/src/bootstrap.py](../backend/src/bootstrap.py) (`register_default_ports()`) qua `10` Ports ở `shared/contracts.py` (`shared/dto.py` giữ DTO dùng chung). Toàn bộ phụ thuộc tạo thành **DAG 0 vòng lặp** (`{identity, collaboration, knowledge} ← policy ← answer ← {audit, evaluation}`), bảo toàn nguyên vẹn **5 tầng kiến trúc** và **`13` nhóm route `/api/v1/*`** để không phá vỡ Frontend hay bộ kiểm thử:

| # | Bounded Context / Package | Thành phần con (13 route groups `/api/v1/*`) | Tầng (5 Layers) | Trách nhiệm lõi | Trạng thái hiện tại |
|---:|---|---|---|---|---|
| 1 | `modules/identity/` | `identity` | Layer 1 | OIDC/JWT, danh bạ user DB (`20` user mẫu từ `20261211_01`), `/admin/users`, thu hồi token Redis tức thời, `least privilege` & `audience` (`SEC 01`) | Đã triển khai (DB-backed IAM + `/admin/users`); ghi sự kiện IAM qua `AuditMeterPort` (không import `audit`) |
| 2 | `modules/policy/` | `policy` + `selection` + `admin` | Layer 2 & 5 | `AuthorityEntry` (5 lớp), `PolicyVersion`, `CriticalField`, `governing_date` VN, `DAT 05` Conflict Hold; phân giải 6 chiều `scope` (`DAT 04`) & cô lập `O1`; vòng đời `7+2`, **Instant Withdrawal (`<= 300s`)**, `Emergency Disable` (`OPS 05`) | Đã gom về `policy`, cấp adapter `policy/knowledge_adapter.py` (`CriticalFieldReadPort`, `PolicyIngestionPort`), tách `audit` qua `AuditMeterPort` và chuyển `emergency_disable` sang Redis (`ckpa:emergency_disable`) |
| 3 | `modules/knowledge/` | `knowledge` + `ingestion` + `retrieval` | Layer 2 & 3 | `Document`, `DocumentVersion`, `Passage`, lineage, `SnapshotAge`; validate/import 2 CSV UTF-8 (`21`/`23` cột), Manifest, Quarantine (`DAT 02, 08`), `IndexingDispatchPort`; chuẩn hóa NFC/VN + hybrid **ONNX `Vietnamese_Embedding` (`1024d` INT8) offline + BM25+ + char-4gram + soft 6D scope** & optional GPU `bge-reranker-v2-m3` / `pgvector` (`ANS 02, VN 01`) | Đã triển khai: pre-filter cứng RBAC/trạng thái/ngày + offline ONNX `local_onnx.py` (`HF_HUB_OFFLINE=1`, `model_manifest.json` v2.0) + BM25+/char-4gram + soft `role` scope + `IndexingDispatchPort`; đã cắt `knowledge → policy` qua `CriticalFieldReadPort` & `PolicyIngestionPort` |
| 4 | `modules/answer/` | `answer` + `validation` | Layer 4 & 5 | Điều phối Pipeline 5 tầng, `AnswerPackage` 7 phần, giữ `task_id` khi `follow-up`/`regenerate`; kiểm định trích dẫn nguyên văn, toàn vẹn `CriticalField`, live re-check DB (*Worked Case 9*) | Đã nối router → `execute_pipeline` & flush FK PostgreSQL; xóa vòng tệp `models.py ↔ stale.py` (`bootstrap.py` + `answer/__init__.py`) và tách `audit` qua `AuditMeterPort` |
| 5 | `modules/collaboration/` | `referral` + `feedback` | Layer 5 | `LocalReferral` (`referred` → `owner_responded` → `closed`, không ghi ngược CRM `KNW 05`); 5 nhãn phản hồi (`KNW 07`), ẩn danh chủ đề `k >= 5`, hàng đợi `feedback_candidate` (`KNW 06`) | Đã gom về Bounded Context `collaboration` (không phụ thuộc chéo lên các module khác) |
| 6 | `modules/audit/` | `audit` | Layer 1 & 5 | `AuditLog` hạn chế quyền đọc (`SEC 01`), `UsageCostMeter` (`Mục 2`, `OPS 08`), `PilotEffortLog` (Gate G3 Telemetry), Open Export (`OPS 08`), diễn tập DR Restore (`audit/dr_restore.py`, `OPS 07`) | Thực thi `AuditMeterPort`; tách riêng `evaluation`; chỉ giữ nhánh đọc ORM 1 chiều cho `OPS 07`/`OPS 08` |
| 7 | `modules/evaluation/` | `evaluation` | Layer 5 (Độc lập trên domain) | Phân vùng `dev_60`, `val_40`, `sealed_100`, `challenges_80` (Chinese Wall `ensure_partition_access`), `RagEvaluationHarness` Rubric V2.2 (`20+1`) & CLI `src.modules.evaluation.cli` | Đã tách thành module cấp cao độc lập ngoài `modules/audit/`; đứng phía trên và gọi 1 chiều `answer`, `knowledge`, `policy` |
| 8 | `ai_gateway/` | `OpenAICompatibleGateway` (`LLMGeneratorPort`) | Layer 4 | Cổng AI trung lập nhà cung cấp (Cloud API trước, AI Local `vLLM`/`Ollama` sau qua cùng `base_url`), cưỡng chế `stream=False` (`INV-03`), `SEC 04`, giới hạn `<= 6000`/`<= 900` tokens & `<= 20s` (`Mục 2`, `OPS 08`), fail-closed `HOLD` khi thiếu `LLM_API_KEY` | Đã triển khai tại `backend/src/ai_gateway/gateway.py` |

### 3.2 Hai Sequence Diagrams Cốt lõi

#### (a) Luồng Hỏi–Đáp Xác minh 5 Tầng (`POST /api/v1/answer` — `INV-01..05`)
```mermaid
sequenceDiagram
    autonumber
    actor Staff as Nhân viên (/chat)
    participant API as Layer 1: AnswerRouter + Guards
    participant Gate as Layer 2: Selection & PolicyGate
    participant Ret as Layer 3: Retrieval + Redis Cache
    participant AI as Layer 4: OpenAICompatibleGateway
    participant Val as Layer 5: ValidationGate + DB
    participant Aud as Audit & Quota Meter

    Staff->>API: POST /api/v1/answer (Bearer JWT, question, scope, governing_date)
    API->>API: RBAC (chặn allow_future_preview nếu reader) + PII redaction + Injection scan + Emergency check
    API->>Aud: Giữ chỗ hạn mức tháng nguyên tử (<=1.000 pkg / <=2.000 calls)
    API->>Gate: Giải ngày Asia/Ho_Chi_Minh + lọc 6 chiều scope + DAT 05 conflict + CriticalFields từ DB
    alt Xung đột / Thiếu ngày / Ngoài phạm vi
        Gate-->>API: PolicyGateDecision(can_proceed=False, hold_reason)
        API-->>Staff: AnswerPackage(status=hold / hold_and_refer, critical_fields, referral_target)
    else Đủ điều kiện tiếp tục
        API->>Ret: search_hybrid(epoch, user_id, audiences, scope, date, top_k<=8)
        Ret-->>API: <= 8 PassageSummary (đã pre-filter RBAC & DocumentVersion.status)
        API->>AI: generate(XML-escaped envelope, stream=False, <=6000 in / <=900 out, <=20s)
        AI-->>API: Structured JSON (guidance_text, verbatim_quotes, citations)
        API->>Val: Live DB re-fetch authoritative passages + đối chiếu nguyên văn & CriticalField + kiểm tra emergency_disable
        Val->>Aud: Flush AnswerPackageRecord -> AnswerCitationRecord -> UsageCostMeter -> AuditLog
        API-->>Staff: 200 OK AnswerPackage 7 phần + headers X-CKPA-*
    end
```

#### (b) Worked Case 9 — Thu hồi Giữa chừng & Dọn Cache Tombstone-before-Delete (`INV-06`, `OPS 05`)
```mermaid
sequenceDiagram
    autonumber
    actor Owner as Policy Owner / Admin
    participant Admin as policy/admin Service
    participant DB as PostgreSQL 16
    participant Redis as Redis 7 (Epoch & Tombstones)
    participant Worker as Celery index_task
    participant InFlight as Layer 5 ValidationGate (In-Flight)

    Owner->>Admin: POST /api/v1/admin/policies/{pv_id}/withdraw
    Admin->>DB: Transaction: status=withdrawn + đồng bộ Passage/CriticalField + mark AnswerPackageRecord.is_stale=True + ChangeImpactReport
    DB-->>Admin: COMMIT OK (commit trước khi ack)
    Admin->>Redis: SET ckpa:withdrawn:pv:{pv_id} & dv:{dv_id} (Tombstone TRƯỚC khi xóa)
    Admin->>Redis: DEL reverse-index keys + INCR ckpa:retrieval_cache:epoch
    Admin-->>Worker: Enqueue withdraw_and_purge_cache (SLA <= 300s)
    Admin-->>Owner: 200 OK (stale_answers_marked, cache_purge_deadline_seconds=300)
    Worker->>Redis: Đảm bảo Tombstone + xóa mọi key còn lại (<= 300s)
    Worker->>DB: Xóa vật lý hàng passage_embeddings tương ứng
    InFlight->>DB: Re-fetch authoritative state trước khi trả client
    DB-->>InFlight: status=withdrawn
    InFlight-->>InFlight: Chặn phát sinh, chuyển status=stale/hold (0 byte nội dung cũ lọt ra)
```

### 3.3 Vòng đời Chính sách `7+2` Trạng thái (`KNW 03`, `KNW 06`, `DAT 08`)
```mermaid
stateDiagram-v2
    [*] --> draft: Steward tạo / biên tập
    [*] --> quarantined: Lỗi schema / thiếu phụ lục (DAT 08 — nhánh riêng)
    [*] --> feedback_candidate: Phản hồi nhân viên (KNW 06, auto_applied=False)
    quarantined --> draft: Steward sửa lỗi & duyệt lại
    feedback_candidate --> draft: Owner duyệt làm ứng viên phiên bản mới
    draft --> owner_reviewed: Owner rà soát bản gốc
    owner_reviewed --> approved: Policy Owner ký duyệt
    approved --> scheduled: Gán effective_from tương lai (Asia/Ho_Chi_Minh)
    approved --> effective: Kích hoạt ngay (effective_from <= now_vn)
    scheduled --> effective: Celery Beat (60s) khi effective_from <= now_vn
    effective --> superseded: Có phiên bản thay thế mới
    effective --> withdrawn: Thu hồi tức thời (INV-06, commit trước ack)
    scheduled --> withdrawn: Thu hồi trước ngày hiệu lực
    approved --> withdrawn: Thu hồi trước phát hành
```

### 3.4 Bảo vệ Runtime `SEC 06`, Fail-Closed `503` & Quan sát Log (`main.py` & `docker-compose.prod.yml`)
- **HTTP Security Headers & Tương quan Yêu cầu (`backend/src/main.py`):** Mọi response — bao gồm `4xx`, `503` và ngoại lệ bất ngờ `500` — luôn gắn `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` và `X-Request-ID` đã sanitize (`^[A-Za-z0-9._-]{1,64}$`); mọi đường dẫn `/api/*` gắn `Cache-Control: no-store`; ở `staging`/`production` bổ sung `Strict-Transport-Security` và tắt hoàn toàn `/docs`, `/redoc`, `/openapi.json`.
- **Fail-Closed Availability, Exception Classification & Structured Logging (`INV-02`, `SEC 08`, Spec `005`):** Toàn bộ domain exception kế thừa thống nhất từ `CKPAError` (`backend/src/shared/exceptions.py`), và `backend/src/main.py` trả chung `StandardErrorEnvelope` (`error_code`, `detail`, `request_id`) trên mọi lỗi `4xx`/`5xx` (gồm `CKPAError`, `RequestValidationError` `422 VALIDATION_ERROR`, `StarletteHTTPException`, `PermissionError` `403`, `IntegrityError` `409 DATA_CONFLICT`, `DataError` `422 INVALID_INPUT`, lỗi mất kết nối CSDL thật sự `OperationalError`/`InterfaceError`/`DisconnectionError`/`TimeoutError`/dual-stack `OSError` -> `503 AUTHORITY_UNAVAILABLE`, và lỗi bất ngờ `500 INTERNAL_SERVER_ERROR`). Phiên CSDL `get_db()` chủ động `rollback()` khi phát sinh ngoại lệ chưa xử lý; mỗi request ghi 1 dòng log `http_request` PII-free kèm `error_code` thực; các đường fallback không nghiêm trọng ghi warning PII-free (`error_type`). Phía Celery worker (`worker/src/tasks/_error_handling.py`), các tác vụ nền phân loại rạch ròi lỗi tạm thời (`OperationalError`, `RedisError`, `TimeoutError`, HTTP `408`/`429`/`5xx` → retry có chặn `max_retries=3` với exponential backoff `5s..60s`) với lỗi vĩnh viễn (`4xx`, `ValueError`, Chinese Wall `PermissionError` → dừng ngay không retry), đồng thời `probe_ops06_uptime()` bắt đầy đủ `OSError`/`TimeoutError` fail-closed. `/health` & `/ready` kiểm tra DB/Redis song song (`asyncio.gather`) với timeout giới hạn; `AnswerOrchestratorService` + `PolicyService`/`SelectionService` khử trùng lặp `ApplicabilityCandidate` & `CriticalFieldItem` và giới hạn `<= 8` trường trọng yếu phù hợp nhất vào prompt (`OPS 08`).
- **Production Hardening Overlay (`docker-compose.prod.yml` + `infra/nginx/nginx.prod.conf`):** Reset port host của `db`/`redis`/`backend`/`frontend`, bắt buộc mật khẩu Redis (`--requirepass` + AOF `everysec` + `256mb` `noeviction`), buộc OIDC & non-wildcard CORS, chuyển hướng HTTP→HTTPS (TLS 1.2/1.3) và giới hạn tốc độ `10r/m` (`burst=10`) trên `/api/v1/identity/token`.

---

## 4. Kiến trúc Mục tiêu Thương mại (Phase 2–3: 6 Microservices & AI Gateway)

Khi sản phẩm bước vào giai đoạn **thương mại hóa mở rộng** (nhiều doanh nghiệp/chi nhánh, tăng lưu lượng vượt `5` concurrent / `1.000` packages/tháng, bật thêm họ chính sách hoặc tùy chọn `O1` được duyệt riêng), kiến trúc tách sạch từ 13 module thành **6 Bounded-Context Microservices** + **1 AI Gateway độc lập**, giao tiếp đồng bộ qua **HTTP/gRPC (Ports)** và bất đồng bộ qua **Event Bus + Transactional Outbox**:

```mermaid
flowchart LR
    GW["API Gateway / BFF (OIDC, Tenant Context, Rate Limit, WAF)"]

    subgraph sg_core ["Core Domain Microservices (Database-per-Service)"]
        S_ID["1. Identity & Tenant Service (identity, RBAC, tenant_id)"]
        S_POL["2. Policy & Governance Service (policy, selection, admin lifecycle)"]
        S_KNW["3. Knowledge & Retrieval Service (ingestion, knowledge, retrieval, pgvector)"]
        S_ANS["4. Answer & Validation Service (answer orchestrator, validation gate)"]
        S_COL["5. Collaboration Service (referral, feedback)"]
        S_AUD["6. Audit, Metering & Eval Service (audit, cost meter, open export, evaluation)"]
    end

    subgraph sg_ai ["Dedicated AI Boundary"]
        AIGW["AI Gateway Service (Multi-Provider: OpenAI/Gemini/Claude/On-Prem, Non-Stream, ZDR, Token Budget, Circuit Breaker)"]
    end

    BUS["Event Bus (Redis Streams → Kafka/NATS) + Transactional Outbox"]

    GW --> S_ID & S_POL & S_KNW & S_ANS & S_COL & S_AUD
    S_ANS -->|"gRPC/HTTP (PolicyGatePort)"| S_POL
    S_ANS -->|"gRPC/HTTP (RetrievalPort)"| S_KNW
    S_ANS -->|"gRPC/HTTP (LLMGeneratorPort)"| AIGW
    S_ANS -->|"gRPC/HTTP (AuditMeterPort)"| S_AUD

    S_POL -->|"PolicyWithdrawn / PolicyActivated"| BUS
    S_KNW -->|"CorpusImported / PassageUpdated"| BUS
    S_ANS -->|"AnswerCreated / QuotaConsumed"| BUS
    BUS -->|"Mark is_stale + Purge Redis <= 300s"| S_ANS
    BUS -->|"Purge Retrieval Cache + Reindex"| S_KNW
    BUS -->|"Immutable Audit & Cost Ledger"| S_AUD
```

### 4.1 Hợp đồng giao tiếp & Event-Driven cho `INV-06` (Instant Withdrawal)
Để bảo đảm bất biến `INV-06` (**không mất sự kiện thu hồi** ngay cả khi mạng chập chờn giữa các microservice):
1. `Policy & Governance Service` cập nhật `status = withdrawn` + chèn sự kiện `PolicyWithdrawn(tenant_id, policy_version_id, document_version_id, withdrawn_at, actor_id)` vào bảng **`outbox_events` trong cùng 1 transaction PostgreSQL**.
2. Outbox Relay đẩy sự kiện lên Event Bus (Redis Streams / Kafka).
3. `Answer & Validation Service` tiêu thụ sự kiện (idempotent theo `event_id`) → cập nhật `AnswerPackageRecord.is_stale = True` trên DB riêng của mình + xóa Redis cache `ans:*` (`<= 300s`).
4. **Chốt chặn đồng bộ cuối cùng (*Worked Case 9*):** Trước khi trả kết quả cho client, Tầng 5 (`ValidationGate`) vẫn thực hiện **live check** trạng thái mới nhất (via `Knowledge & Retrieval` / `Policy` read-through cache đã bị purge hoặc direct check), đảm bảo `0%` cửa sổ rò rỉ kể cả khi sự kiện async đang trên đường truyền.

### 4.2 Thiết kế AI Gateway thương mại (`LLMGeneratorPort`) — Chiến lược AI 2 Pha
Tách hoàn toàn 6 domain module khỏi nhà cung cấp mô hình bằng 1 cổng duy nhất tại `backend/src/ai_gateway/` implement `LLMGeneratorPort` ([backend/src/shared/contracts.py](../backend/src/shared/contracts.py)):

- **Pha 1 — Cloud API AI trước (`backend/src/ai_gateway/`):**
  - **1 Adapter chuẩn OpenAI-compatible duy nhất:** `OpenAICompatibleGateway` sử dụng `httpx.AsyncClient`, cấu hình qua `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `EMBEDDING_BASE_URL` (hỗ trợ OpenAI, Gemini OpenAI-compat, hoặc gateway tương thích mà không sửa nghiệp vụ).
  - **Ràng buộc cứng về chi phí & an toàn:** `stream = False` (`INV-03`), `timeout = 20s`, tối đa `<= 2` calls/package (`Mục 2`, `OPS 08`), `6.000` input / `900` output tokens, bắt buộc **Structured JSON output**, `LLM_ALLOW_TRAINING = False` & `LLM_ZERO_DATA_RETENTION = True` (`SEC 04`).
  - **Circuit Breaker & Fail-Closed Fallback:** Khi provider lỗi, timeout hoặc chưa cấu hình `LLM_API_KEY` → fail-closed trả `HOLD` kèm `citations` (Tầng 3) và `critical_fields` (Tầng 2) để nhân viên vẫn tra cứu được nguyên văn chính sách mà không sập dịch vụ.
  - **Ngân sách `<= 2 calls/package` & hiện trạng thực thi Call 1 + Bounded Repair Call #2:**
    1. *Call 1 (Primary RAG JSON):* Phân tích xác định 0-call (`selection` / `retrieval`) → **Call 1** sinh RAG JSON có cấu trúc qua `OpenAICompatibleGateway`, sau đó Layer 5 kiểm định đối chiếu trích dẫn nguyên văn và re-fetch trạng thái thực tế từ DB.
    2. *Call 2 (Bounded Repair & Hoãn Query Rewrite):* Khi Layer 5 phát hiện lỗi định dạng/trích dẫn hồi phục được (không phải lỗi bảo mật/thu hồi/xung đột), pipeline chạy **Bounded Repair Call #2** (`LLM_REPAIR_ENABLED=True`, giới hạn `LLM_REPAIR_MAX_ELAPSED_MS=12000` và tổng `LLM_MAX_CALLS_PER_PACKAGE=2`). Riêng nhánh **query rewrite** ngoài ngữ cảnh vẫn cố ý không bật để bảo toàn độ trễ `p95 <= 25s` và chi phí Pilot.
- **Pha 2 — AI Local sau (`vLLM` / `Ollama` / `llama.cpp`):**
  - **Tái sử dụng 100% `ai_gateway`:** Chuyển sang mô hình self-hosted chỉ bằng cách đổi `LLM_BASE_URL` (cùng giao thức OpenAI-compatible), **0 thay đổi** ở 6 domain module.
  - **Cổng kiểm soát chuyển đổi (`SEC 08` Change Control):** Khóa cấu hình phiên bản model, chạy lại bộ `dev_60/val_40` và kiểm định độc lập `S4`, có kế hoạch rollback tức thời, đáp ứng hiệu năng **`p95 <= 25s` ở `5` phiên đồng thời** (`OPS 02`), và đồng bộ `EMBEDDING_DIM` (kèm re-index) nếu thay mô hình embedding.

---

## 5. Yêu cầu Kiến trúc Thương mại (Production-Grade Readiness)

| Trụ cột thương mại | Thiết kế bắt buộc trong hệ thống | Liên kết RFP |
|---|---|---|
| **Multi-Tenancy sẵn sàng** | Bổ sung `tenant_id` (mặc định `songnhat` ở Base Scope 1 công ty) vào JWT claim, mọi bảng dữ liệu chính, khóa Redis (`{tenant_id}:ans:...`) và PostgreSQL Row-Level Security (RLS) khi lên đa khách hàng. | `SEC 01`, `SEC 06` |
| **Bảo mật & Tuân thủ Pháp lý** | Tách biệt 100% Test/Prod (`verify_sec06_test_prod_isolation`), mã hóa TLS 1.2/1.3 + AES-256 at-rest, secret manager (Vault/KMS thay `.env`), kiểm toán ACL 3 kho Git (`CKPA-67/68`), rà soát tuân thủ Phụ lục F (Luật BVDLCN `91/2025/QH15` & NĐ `356/2025`, Luật AI `134/2025/QH15` & NĐ `142/2026`, Luật ANM `116/2025/QH15`, QĐ `33/2026/QĐ-TTg`). | `SEC 01–08`, `VN 05`, `Annex F` |
| **Khả năng quan sát (Observability)** | `structlog` JSON chuẩn có `trace_id`, `tenant_id`, `task_id`, `answer_id` (không log PII/câu hỏi thô khi `eval_audit_mode=true`); OpenTelemetry tracing xuyên 5 tầng; Prometheus metrics (`p95 <= 25s`, hold rate, token cost, stale purge latency `<= 300s`). | `OPS 02`, `OPS 05–06`, `SEC 07` |
| **Độ tin cậy, DR & SLA** | Độ sẵn sàng đề xuất `>= 99.5%` trong giờ hỗ trợ `08:00–17:00` VN; Backup PostgreSQL tự động (`35` ngày đề xuất) + kiểm thử Restore định kỳ đạt `RTO <= 4 giờ hỗ trợ (covered hours) / RPO <= 24h` (bảo toàn cờ `withdrawn`, replay xóa/thu hồi/quyền trước khi mở truy cập). | `OPS 05–07`, `Annex C` |
| **Đo lường Giá trị & Thoát không khóa** | Ghi nhận đủ `UsageCostMeter` (tính cả retry, hold, fail) + `PilotEffortLog` (Gate G3) để đối chiếu TCO 3 năm & mục tiêu hoàn vốn đề xuất `<= 24` tháng; API `GET /api/v1/audit/export-open` xuất toàn bộ corpus, metadata, lineage, critical fields, audit ở định dạng mở JSON/CSV. | `Mục 2`, `OPS 08`, `VN 06` |

---

## 6. Lộ trình Tiến hóa Kiến trúc (Strangler Fig — Không đập đi viết lại)

| Giai đoạn | Mục tiêu | Công việc kỹ thuật trọng tâm | Tiêu chí hoàn thành |
|---|---|---|---|
| **Giai đoạn 1: Hoàn thiện G2-RC & Chuẩn bị Pilot (Hiện tại — `v0.3.7.8-g2-rc`)** | Hoàn thiện Modular Monolith chuẩn Base Scope `M` | **Đã xong:** Nối `POST /api/v1/answer` (`/follow-up`, `/regenerate`) vào `execute_pipeline` (Call 1 + Bounded Repair Call #2), chuẩn hóa thứ tự flush FK PostgreSQL, nối DB thật + pre-filter (`DocumentVersion.status` fail-closed) + **offline ONNX hybrid retrieval (`ai_gateway/local_onnx.py` `AITeamVN/Vietnamese_Embedding` `1024d` INT8 + `SlidingWindowConfig` + BM25+ + char-4gram + soft 6D scope gồm `role`)** + optional GPU profile (`docker-compose.gpu.yml` + `BAAI/bge-reranker-v2-m3`) + opt-in `EMBEDDING_RUNTIME_ENABLED`, hoàn tất wiring `OpenAICompatibleGateway` + Circuit Breaker + Token Budget, chuyển `emergency_disabled` & IAM users sang DB/Redis shared state, dựng `docker-compose.eval.yml` zero-egress & Rubric V2.2 ([eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md)), và hoàn thiện hạ tầng đo nỗ lực G3 (`PilotEffortLog`).<br>**Cố ý hoãn / Theo dõi tiếp:** Query rewrite ngoài ngữ cảnh, diễn tập `OPS 07` backup/restore & replay + gói ZIP v2.0 `OPS 08` (đang tích hợp trên nhánh hardening G4 — xem [ai-8-layer-architecture-report.md](./ai-8-layer-architecture-report.md)), và mở rộng `outbox_events` / PostgreSQL RLS (Phase 2). | `POST /answer` → `/withdraw` đạt `stale_answers_marked >= 1` E2E; pipeline `ai_gateway` (`<= 2 calls/package`) hoạt động ổn định; pass 100% Critical Gates G2 (`0` lỗi rò rỉ/bịa đặt/rút chậm) và sẵn sàng chuyển G3 Pilot sau khi đóng các mục defer Pre-G3. |
| **Giai đoạn 2: Tổ chức 6 Bounded Contexts + `evaluation` + `ai_gateway` & Cắt coupling ORM** | Xóa phân mảnh, đạt DAG `0` vòng lặp & cắt khớp nối ORM chéo | **Đã triển khai:** Tái cấu trúc `backend/src/` thành **6 Bounded Contexts** (`identity`, `policy` [`policy`+`selection`+`admin`], `knowledge` [`knowledge`+`ingestion`+`retrieval`], `answer` [`answer`+`validation`], `collaboration` [`referral`+`feedback`], `audit`) + module **`evaluation` độc lập** + **1 `ai_gateway`**, bảo toàn 100% **5 tầng kiến trúc** và `13` nhóm route `/api/v1/...`; đạt **DAG `0` vòng lặp** (cắt `shared ↔ modules` qua `shared/dto.py`, xóa cycle `answer/models.py ↔ stale.py` qua `bootstrap.py`, cắt `knowledge → policy` qua `CriticalFieldReadPort`/`PolicyIngestionPort`, tách `identity`/`policy/admin`/`answer` khỏi `audit` qua `AuditMeterPort`, khóa bằng AST DAG guards trong `test_architecture_hardening.py`).<br>**Tiếp theo (G3):**<br>1. Cắt các nhánh đọc ORM 1 chiều còn lại (`answer → policy`, `policy → knowledge`, `audit` OPS 07/08) qua Read Ports & bảng `outbox_events` (`PolicyWithdrawn`, `CorpusImported`).<br>2. Tách logical schema PostgreSQL theo Bounded Context và mở rộng rule CI cấm import `models.py` chéo context. | 0 vòng lặp (đã đạt) & tiến tới 0 import ORM chéo giữa các context; ánh xạ 1-1 sang 6 Microservices + `evaluation` + 1 AI Gateway; giữ nguyên 100% contract API `/api/v1/...`. |
| **Giai đoạn 3: Tách Microservices có chọn lọc (Thương mại hóa mở rộng)** | Scale độc lập theo tải & đa khách hàng | 1. Tách **AI Gateway Service** đầu tiên (dễ nhất, lợi ích lớn nhất về quota/đa model/bảo mật).<br>2. Tách **Knowledge & Retrieval Service** (tách tải embedding/vector search).<br>3. Bổ sung `tenant_id` + RLS; chỉ tách các service còn lại khi tải hoặc quy mô đội ngũ thực sự yêu cầu. | Đổi Adapter in-process → HTTP/gRPC không sửa nghiệp vụ `execute_pipeline`; giữ nguyên `p95 <= 25s` và `INV-01..06`. |

---

## 7. Các Quyết định Kiến trúc Trọng yếu (`ADRs`)

| Mã ADR | Quyết định | Lý do theo RFP & Thương mại | Ràng buộc / Đánh đổi |
|---|---|---|---|
| **ADR-001** | **Modular Monolith chặt Port → tiến hóa Strangler Fig lên 6 Microservices** | Đáp ứng 10 tuần triển khai G0–G3, TCO thấp và transaction nguyên tử cho thu hồi tức thời; đồng thời không khóa chết kiến trúc khi thương mại hóa đa khách hàng. | Bắt buộc giữ kỷ luật không query chéo ORM giữa các Bounded Context. |
| **ADR-002** | **Deterministic Policy Gate ngoài LLM Prompt (`INV-01`, `INV-04`)** | Ngưỡng lỗi bằng `0` đối với quyền, ngày hiệu lực giờ VN, xung đột `DAT 05` và số liệu `CriticalField`. | LLM chỉ diễn giải tiếng Việt `100–250` từ; UI render `critical_fields` xác định. |
| **ADR-003** | **Cấm Pre-Verification Streaming (`INV-03`)** | Ngăn tuyệt đối việc hiển thị trích dẫn sai hoặc văn bản vừa bị `withdrawn` giữa chừng (*Worked Case 9*). | Phản hồi đồng bộ trong mục tiêu `p95 <= 25s` (`OPS 02`). |
| **ADR-004** | **PostgreSQL 16 hợp nhất (`pgvector` + `unaccent` + `pg_trgm`) ở Phase 1–2** | Tối ưu chi phí vận hành cho corpus `<= 300` passages, pre-filter RBAC/trạng thái nguyên tử bằng SQL và đơn giản hóa Backup/Restore (`RTO 4 giờ hỗ trợ / RPO 24h`). | Khi scale hàng triệu đoạn ở Phase 3, `RetrievalPort` cho phép thay bằng cụm search chuyên dụng mà không sửa `answer`. |
| **ADR-005** | **2 CSV UTF-8 cho Base Scope (`M`), cô lập hoàn toàn `O1` (`O`) & Open Export (`OPS 08`)** | Bảo vệ 0% PII khách hàng ở Base Scope (`SEC 02`), tránh chi phí tích hợp CRM sống ngoài phạm vi và bảo đảm exit không khóa vendor. | `O1` chỉ bật sau khi có phê duyệt thương mại, pháp lý và kiểm thử riêng. |
| **ADR-006** | **Vendor-Neutral `ai_gateway` (`OpenAICompatibleGateway`) — Cloud API AI trước, AI Local sau (`vLLM`/`Ollama`/`llama.cpp`)** | Không khóa 1 nhà cung cấp AI (RFP Mục 6 & 13); kiểm soát trần `<= 2 calls/package` & token (`Mục 2`, `OPS 08`), Zero Data Retention (`SEC 04`), và chuyển sang AI Local chỉ bằng đổi `LLM_BASE_URL` không sửa 6 domain module. | Khi không có key hoặc provider sập → fail-closed `HOLD` kèm `citations` + `critical_fields`; chuyển AI Local bắt buộc qua `SEC 08` Change Control (`dev_60/val_40` + `S4`, `p95 <= 25s`, khớp `EMBEDDING_DIM`). |
| **ADR-007** | **Transactional Outbox cho `INV-06` khi tách Microservices** | Đảm bảo không bao giờ mất sự kiện thu hồi chính sách giữa `Policy` và `Answer/Retrieval` khi tách DB riêng. | Kết hợp với live re-check ở Tầng 5 để loại bỏ hoàn toàn cửa sổ eventual consistency. |

---

## 8. Phân tách Kho Mã nguồn (Chinese Wall `CKPA-67/68`) & Môi trường (`SEC 06`)

Tuân thủ yêu cầu kiểm thử độc lập (RFP Mục 8 & Mục 11) và tách biệt môi trường Test/Prod (`SEC 06`):

| Không gian | Loại | Nội dung được phép | Nội dung cấm tuyệt đối |
|---|---|---|---|
| **1. `main-app-repo`** *(repo hiện tại)* | Public Build Repo | Mã nguồn sản xuất (`backend/`, `worker/`, `frontend/`, `infra/`, `prompts/`), template CSV & corpus G1, tài liệu kiến trúc & đặc tả G0/G1. | `sealed_100` (`VG-19..VG-43`), `80 Challenges`, PII thật, secrets/API keys, hồ sơ giá `DEL 05`. |
| **2. `ckpa-dev-val-eval`** *(org `ckpa-dev-val-eval`)* | Private Dev/Val Repo | `60 DEV + 40 VAL` (`0%` PII, `VG-01..VG-18`) + `partition_manifest` SHA-256 (`READ-ONLY` cho `S2/S3`). | Bất kỳ ca nào của `100 Sealed` / `80 Challenges`, PII thật, secrets. |
| **3. `sealed-eval-repo`** *(org `ckpa-dev-val-eval`)* | Private Niêm phong (`Chinese Wall`) | `100 SEALED` (`VG-19..VG-43`) + `80 Challenges` (`40` System + `40 VN 02`), bản chuẩn `Errata v2.2` tại commit `3d9f7066` *(bản cũ `33180db`)* (`S2/S3/S5 = DENY 0%`). | Mã nguồn sản xuất; truy cập từ đội Build/Ops. |
| **4. Hạ tầng `Test` vs `Production`** (`SEC 06`) | Tách VPC / DB / Storage / Keys | **Test:** `0%` PII cho benchmark & chấm điểm.<br>**Prod:** Corpus chính thức, Audit Logs hạn chế quyền đọc, Backup mã hóa (`RTO 4 giờ hỗ trợ / RPO 24h`). | Dùng chung DB, secret, VPC hoặc mang PII thật sang Test. |
