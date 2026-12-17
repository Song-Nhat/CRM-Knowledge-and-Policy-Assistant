# Báo cáo Đánh giá Kiến trúc AI Doanh nghiệp 8 Lớp — Hệ thống CKPA

**Dự án:** SongNhat CRM Knowledge & Policy Assistant (CKPA)  
**Ngày lập báo cáo:** `2026-12-17` *(Cập nhật lần cuối: `2026-12-17` — Phiên bản `v2.1`)*  
**Cơ sở đối chiếu:** Mã nguồn nhánh `develop` (`commit 60eaf15`, đã hợp nhất đủ 6 PR hậu G2 `#110`–`#115` + fix `postgresql-client-16`, trên nền đóng băng `main @ 05afd7c` / `v0.3.7.8-g2-rc`, Spec 020, Spec 021 & gói hardening G4 `specs/014-g4-dr-restore-and-open-exit`), Báo cáo Kiểm toán QA toàn dự án (GitHub Issue `#108` / Jira `CKPA-183`) và kết quả nghiệm thu độc lập trên `Errata v2.2` (`REPO-SEALED @ 3d9f7066`).

---

## 1. Tóm tắt Điều hành (Executive Summary)

Mô hình xây dựng AI doanh nghiệp gồm **8 lớp kế tiếp nhau**, trong đó mỗi lớp tồn tại để chặn đứng một loại sự cố do lớp trước gây ra:

> **Model → System Prompt → RAG → Công cụ (MCP) → Phân quyền → Rào chắn → Cache + Router → Giám sát + Eval**

Đối chiếu thực tế trên codebase CKPA tại mốc `develop @ 60eaf15`, toàn bộ **6 PR ổn định hóa hậu G2 (`#111`, `#110`, `#112`, `#113`, `#114`, `#115`)** và bản vá DR PG16 (`60eaf15`) đã hợp nhất và pass CI `12/12`, đưa hệ thống vượt xa mức thử nghiệm (Lớp 1–3), hoàn chỉnh bảo mật doanh nghiệp (**Lớp 5–6**) và đóng xanh hầu hết hạng mục **Lớp 8** (Backend `875 passed / 0 skipped`, Worker tuần tự PG16 `46/46`, Frontend `tsc`/`lint`/`6` unit/`build` + Playwright `20/20`, diễn tập live `OPS 07 --mode postgres` & `OPS 08` ZIP v2.0 `PASS`). Mức hoàn thiện tổng thể đạt **~91% theo phạm vi RFP** (**7.0 / 8 lớp** nếu tính theo chuẩn AI Agent mở rộng).

> [!IMPORTANT]
> **Cập nhật trạng thái Cổng G2 & Hoàn tất Phase 1 hậu G2 trên `develop`:**  
> 1. **Về truy hồi độc lập (`Errata v2.2`):** Các bên đã thống nhất kết quả chạy độc lập trên bản chuẩn `REPO-SEALED @ 3d9f7066` đạt **`100 Sealed = 95.00%`**, **`80 Challenges = 95.31%`**, **`CC = 0`** (sai lệch `32%` trước đó ở `BUG-06` xuất phát từ bản repo niêm phong local cũ `33180db`).  
> 2. **Về đóng băng G2 & Hoàn tất 6 PR hậu G2 (`#110`–`#115`):** `main @ v0.3.7.8-g2-rc` (`05afd7c`) giữ nguyên để hoàn tất ký duyệt Gate G2 (`CKPA-119`, `QEI-01/02`). Trong khi đó trên `develop @ 60eaf15`, toàn bộ nhóm lỗi **`BUG-01`**, **`BUG-02`**, **`BUG-03`**, **`BUG-04`**, **`BUG-07` (`CKPA-93`)**, **`BUG-08`**, **`RET-01..04`**, **`SEC HIGH-01/02`**, **`SEC MED-01/02/03`** và **`NEW-01`** đã được vá, review và merge sạch.  
> 3. **Hạng mục duy nhất còn mở trước khi vào G3 Pilot (`BUG-05` / `OPS 02`):** Oracle `OPS 02` (`live_llm_exercised`, HTTP `429`/`CIRCUIT_OPEN`) đã hoàn tất ở PR `#110` + `#115`; chỉ còn chạy thực tế `benchmark_ops02_p95_5users.py --mode http` trên môi trường đủ **3 họ tài liệu**, đã `reindex-embeddings`, và có **LLM provider đủ TPM cho 5 P4 users đồng thời**.

| # | Lớp kiến trúc | Mức độ hoàn thiện | Trạng thái (`main` G2 / `develop`) | Tình trạng & Nút thắt còn lại |
| :---: | :--- | :---: | :---: | :--- |
| 1 | **Model** (LLM + Local ONNX) | **95%** | Đạt *(Đã vá trên `develop`)* | **Đã đóng `BUG-01`** (`tokenizers<0.24` + `jsonschema`), **`BUG-03`** (`models_cache/` fallback) & **`BUG-08`** (profile 8 GB RAM) qua PR `#111`, `#113`, `#114`. |
| 2 | **System Prompt** | **97%** | Đạt *(Đã vá trên `develop`)* | Ổn định JSON `AnswerPackage` & `ANS 03`; **đã đóng `UX-FIX-02`** (tăng trần output budget cho repair call & chuẩn hóa `01/02`) qua PR `#112`. |
| 3 | **RAG** (Hybrid + Policy Selection) | **94%** | **Đạt (`Errata v2.2` + `#114`)** | Đạt `95.00%` Sealed / `95.31%` Challenges (`CC = 0`); **đã hợp nhất `RET-01..04`** (`max_length=256`, numeric `CriticalField`, chuẩn hóa wildcard `'all'` 6D scope & bộ regression paraphrase) ở PR `#114`. |
| 4 | **Công cụ (Tools / MCP)** | **Khóa có chủ đích** | Đạt (theo RFP) | Không mở MCP tự do; chỉ dùng luồng tất định (`Referral`, `Feedback`, `Stale`); mở rộng `hold_reason` `512` ký tự ở PR `#112`. |
| 5 | **Phân quyền (RBAC & Scope 6D)** | **96%** | Đạt | Lọc trước RAG + `OPS 05` live purge + `OPS 07` DR replay (**đã diễn tập live PG16 + Redis DB 14 PASS**, pin `postgresql-client-16` ở `60eaf15`). |
| 6 | **Rào chắn (Guardrails & Validation)** | **96%** | Đạt | Injection/PII/Token guard + hậu kiểm Layer 5 + tách `shared/` + `AppShell` visible polling (`NEW-01` & `SEC MED-03` ở PR `#110` + `#112`). |
| 7 | **Cache + Router** | **55%** | Đạt phạm vi G2/G3 | Có Redis Retrieval Cache theo quyền & Circuit Breaker; Semantic Answer Cache & Dynamic Model Router giữ ở P2 sau Pilot. |
| 8 | **Giám sát + Eval** | **90%** | **Gần hoàn tất (`#110`–`#115`)** | **Đã vá `BUG-04`** (4 lỗi parser `harness.py` ở `#111`), **`BUG-02`** (Worker PG16 `46/46`), **`BUG-08`** (tài liệu `#113`), live **`OPS 07` & `OPS 08` ZIP v2.0 PASS** (`60eaf15`). Còn **`BUG-05` (`OPS 02` live LLM đủ TPM)**. |

---

## 2. Sơ đồ Kiến trúc 8 Lớp Thực tế của CKPA

```mermaid
flowchart TD
    U["Người dùng nội bộ (20 Named Users / 5 CCU)"] --> FE["Frontend Next.js 15 + Astryx (AppShell Emergency-Disable Guard)"]
    FE --> L5["Lớp 5: Phân quyền (JWT/OIDC, RBAC, Scope 6D)"]
    L5 --> L6A["Lớp 6a: Rào chắn đầu vào (Injection Guard, PII Guard, Shared Token Budget Guard)"]
    L6A --> L7A["Lớp 7a: PermissionScopedRetrievalCache (Redis TTL 120s, Tombstone Purge)"]
    L7A -- "Cache Miss" --> L3["Lớp 3: RAG Hybrid (BM25+ / Trigram / ONNX 1024d / Sliding Window >512)"]
    L3 --> L7B["Lớp 7b: Resilience (CircuitBreaker, Retry, 1-Endpoint Gateway)"]
    L7A -- "Cache Hit" --> L2["Lớp 2: System Prompt (answer_system_vi.txt, JSON Contract, ANS 03)"]
    L7B --> L2
    L2 --> L1["Lớp 1: Model (OpenAI-Compatible LLM Non-Streaming, Max 2 calls/pkg)"]
    L1 --> L6B["Lớp 6b: Rào chắn đầu ra (Authoritative Re-fetch, Citation & Critical Field Validation)"]
    L6B -- "Đạt kiểm định" --> ANS["AnswerPackage (Trả lời có trích dẫn)"]
    L6B -- "Thiếu/Xung đột/Không chắc" --> L4["Lớp 4: Luồng nghiệp vụ cố định (HOLD / REFUSE / Annex B Referral / Feedback)"]
    ANS --> L8["Lớp 8: Giám sát, Eval & DR/Exit (AuditLog Hash-Chain, CostMeter, Layer A/B Harness, OPS 02 Fail-Closed, OPS 07 DR Replay, OPS 08 Open Exit ZIP)"]
    L4 --> L8
```

---

## 3. Phân tích Chi tiết Từng Lớp (Lớp 1 → Lớp 8)

### Lớp 1: Model (LLM + Local ONNX Embedding & Reranker) — **95%**
- **Sự cố lớp này giải quyết:** Cần năng lực suy luận ngôn ngữ tự nhiên tiếng Việt và biểu diễn ngữ nghĩa để hiểu câu hỏi chính sách không trùng khớp từ khóa.
- **Hiện trạng triển khai (`develop`):**
  - **LLM Gateway:** [gateway.py](../backend/src/ai_gateway/gateway.py) (`OpenAICompatibleGateway`), cấu hình trong [config.py](../backend/src/config.py): non-streaming bắt buộc (`ENABLE_ANSWER_STREAMING = False`, chống trả lời trước khi hậu kiểm), tối đa `6000` input tokens, `900` output tokens, `2` LLM calls/package (1 chính + 1 repair), timeout `20s`, khóa cứng `LLM_ALLOW_TRAINING = False` và `LLM_ZERO_DATA_RETENTION = True` (`SEC 04`).
  - **Kiến trúc tách lớp sạch & Hygiene (`PR #110`):** `ai_gateway` đã tách hoàn toàn khỏi domain modules qua `backend/src/shared/dto.py`, `backend/src/shared/citation_text.py`, `backend/src/shared/token_budget_guard.py`, và loại bỏ nguy cơ rò `LLM_API_KEY` khi tách `EMBEDDING_BASE_URL` (`backend/src/shared/embedding_config.py`).
  - **Local ONNX Bi-Encoder (Option A CPU-Only mặc định — Spec 021):** `AITeamVN/Vietnamese_Embedding` INT8 (`1024d`, `cls` pooling, `max_length = 512`, `min_cosine = 0.28`) quản lý bằng [model_manifest.json](../backend/models/model_manifest.json) schema `v2.0` kèm kiểm tra SHA-256 lúc khởi động trong [local_onnx.py](../backend/src/ai_gateway/local_onnx.py). Đã gỡ bỏ hoàn toàn `multilingual-e5-small` và `mmarco-mMiniLMv2`, chuẩn hóa cấu hình embedding tại [embeddings.py](../backend/src/ai_gateway/embeddings.py).
  - **Optional GPU Reranker (Stage-2):** Đã đóng gói [Dockerfile.gpu](../backend/Dockerfile.gpu) (CUDA 12/13) và [docker-compose.gpu.yml](../docker-compose.gpu.yml) cho `BAAI/bge-reranker-v2-m3` FP16 kèm hàng đợi FIFO toàn truy vấn `GpuRerankerFifoGuard`, và cấu hình an toàn `LOCAL_RERANKER_MAX_LENGTH = 256` cho profile CPU/8 GB RAM (`PR #113`, `#114`).
- **Đã đóng trên `develop` (trước đây defer từ `#108`):**
  - **`BUG-01` (`PR #111`):** Đã ghim `"tokenizers>=0.20,<0.24"` và bổ sung `jsonschema` trong [pyproject.toml](../backend/pyproject.toml).
  - **`BUG-03` (`PR #111`):** [config.py](../backend/src/config.py) đã tự fallback sang `models_cache/` khi `models/` chưa chứa model weights; full Backend pytest chạy với `models_cache/` đạt `875 passed, 0 skipped`.
  - **`BUG-08` (`PR #113`, `#114`):** Đã chuẩn hóa tài liệu cấu hình RAM 8 GB (`LOCAL_RERANKER_ENABLED=false` cho Option A CPU-only / `max_length=256`).

---

### Lớp 2: System Prompt — **97%**
- **Sự cố lớp trước gây ra:** LLM thô dễ bịa quy định, trả lời lan man, đổi văn phong hoặc bỏ quên ngày hiệu lực/phạm vi áp dụng.
- **Hiện trạng triển khai (`develop`):**
  - Quản lý tập trung tại [prompts.py](../backend/src/ai_gateway/prompts.py) và file prompt tiếng Việt (`prompts/answer_system_vi.txt`).
  - Ép đầu ra theo hợp đồng JSON nghiêm ngặt (`AnswerPackage`), bắt buộc gắn trích dẫn theo từng đoạn nguồn, tuân thủ luật làm rõ khi thiếu thông tin (`ANS 03`), và có cơ chế repair call giới hạn trong `LLM_REPAIR_MAX_ELAPSED_MS = 12000ms`.
- **Đã đóng trên `develop`:**
  - **`UX-FIX-01/02` (`PR #112`, `CKPA-93`):** Đã chuẩn hóa kiểm tra số có số 0 dẫn đầu (`01`/`02`) trong quote validation và điều chỉnh ngân sách output tokens phối hợp giữa Call 1 và repair Call 2.

---

### Lớp 3: RAG (Hybrid Retrieval + Policy Selection) — **94%**
- **Sự cố lớp trước gây ra:** System prompt chỉ khóa định dạng chứ không có tri thức chính sách nội bộ luôn biến động theo phiên bản và ngày hiệu lực.
- **Hiện trạng triển khai:**
  - **Truy hồi lai (Hybrid Stage-1):** [retrieval/service.py](../backend/src/modules/knowledge/retrieval/service.py) kết hợp Dense ONNX (`1.45/(16+r) + 0.035*rel_sim`), BM25+ (`1.15/(18+r) + 0.035*bm25_norm`), Trigram (`0.30/(20+r)`), điểm Scope (`0.025`), và boost mã cấu trúc chính xác (`PAS-*`, `QBG-*`, `KH-*`, `BH-*`, `CF-*`, `Ex-d`).
  - **Chống cắt cụt & Đồng bộ chỉ mục (`OPS 08` + `25157e2`):** Sliding-window có điều kiện (`window = 360`, `stride = 180`, giữ nguyên header `<= 128` tokens) cho văn bản vượt `512` tokens lên đến `PASSAGE_MAX_CHARS = 6000`; bổ sung cơ chế theo dõi phiên bản tài liệu đã lập chỉ mục (`indexed doc versions`) tại [ingestion/service.py](../backend/src/modules/knowledge/ingestion/service.py) và [index_task.py](../worker/src/tasks/index_task.py).
  - **Chọn phiên bản hiệu lực:** [policy/selection](../backend/src/modules/policy/selection) lọc phiên bản đang có hiệu lực theo ngày (`Asia/Ho_Chi_Minh`) và 6 chiều phạm vi.
  - **Kết quả benchmark nội bộ & độc lập (`v0.3.7.8-g2-rc`):**
    - `dev_60`: `Recall@5 = 100%`, `MRR = 0.9617` (`stage1_dense.max = 198.60ms` dưới `--network none`).
    - `val_40`: `Recall@5 = 100%`, `MRR = 0.9762`.
    - `hard_bench`: `Recall@5 = 98.18%`, `MRR = 0.9076`.
    - `sibling_28`: `Recall@5 = 100%`, `MRR = 0.9821` (`0 same_doc_miss`), `CC = 0`.
    - **Chạy độc lập trên `Errata v2.2` (`REPO-SEALED @ 3d9f7066`, đã thống nhất chốt G2):** **`100 Sealed = 95.00%`**, **`80 Challenges = 95.31%`**, **`CC = 0`**.
- **Ghi chú về `BUG-06` & Nâng cấp Hậu G2 đã hợp nhất (`PR #114`):**
  - Kết quả `sealed_100 = 32.00%` / `challenges_80 = 38.89%` ghi nhận ban đầu trong Issue `#108` phát sinh do bản `sealed-eval-repo` local cũ (`33180db`) lệch nhãn với bản chuẩn `Errata v2.2` (`3d9f7066`).
  - Gói nâng cấp truy hồi **`RET-01..04`** đã hoàn tất và merge vào `develop` qua **PR #114** (`4da94b4`): tinh chỉnh Cross-Encoder `max_length = 256` + manifest, khớp ngưỡng số trực tiếp với `CriticalField`, chuẩn hóa mẫu số wildcard `'all'` trong 6D scope (`scope.py`), và bổ sung bộ hồi quy paraphrase không niêm phong (`test_retrieval_hybrid_upgrade.py`, `test_manifest_integrity.py`).

---

### Lớp 4: Công cụ (Tools / MCP) — **Khóa có chủ đích (Theo thiết kế RFP)**
- **Sự cố lớp trước gây ra:** AI chỉ đọc tài liệu không thể tự tạo yêu cầu hỗ trợ, ghi nhận khoảng trống tri thức hay tương tác với quy trình nghiệp vụ.
- **Hiện trạng triển khai:**
  - Theo RFP, CKPA là **Bounded Policy Assistant** — **chủ động không mở MCP hoặc autonomous tool-calling** để triệt tiêu nguy cơ prompt injection kích hoạt hành động ngoài kiểm soát.
  - Thay vào đó, các hành động nghiệp vụ được đóng khung thành quy trình tất định qua API nội bộ:
    - Chuyển tiếp trường hợp ngoại lệ (`Annex B`): [collaboration/referral](../backend/src/modules/collaboration/referral).
    - Ghi nhận câu hỏi chưa có lời giải / phản hồi: [collaboration/feedback](../backend/src/modules/collaboration/feedback).
    - Đánh dấu câu trả lời cũ khi chính sách thay đổi: [answer/stale.py](../backend/src/modules/answer/stale.py).
- **Đánh giá:** Đúng kiến trúc cho phạm vi Pilot/G2–G4. Chỉ xem xét mở MCP (chế độ read-only có duyệt quyền) ở giai đoạn mở rộng sau Pilot nếu cần tra cứu trực tiếp trạng thái hợp đồng/CRM sống.

---

### Lớp 5: Phân quyền (RBAC & Scope 6D) — **96%**
- **Sự cố lớp trước gây ra:** RAG kéo cả tài liệu mật/nội bộ hoặc tài liệu đã thu hồi vào ngữ cảnh LLM và trả ra cho nhân viên không đủ quyền.
- **Hiện trạng triển khai (`develop`):**
  - Xác thực JWT/OIDC và phân vai (`READER`, `STEWARD`, `POLICY_OWNER`, `REFERRAL_HANDLER`, `ADMINISTRATOR`, `PRIVACY_SECURITY_OWNER`, `INDEPENDENT_EVALUATOR`) tại [auth.py](../backend/src/shared/auth.py) và [identity](../backend/src/modules/identity).
  - Lọc phân quyền và phạm vi 6 chiều ([scope.py](../backend/src/shared/scope.py)) **trước khi truy hồi và trước khi đưa vào prompt** (fail-closed), kèm chuẩn hóa wildcard `'all'` ở PR `#114`.
  - Cơ chế thu hồi/xóa sạch trực tiếp (`OPS 05` live purge) bảo đảm tài liệu bị `WITHDRAWN` biến mất khỏi kết quả truy hồi trong hạn mức `CACHE_WITHDRAWAL_MAX_SECONDS = 300s`.
  - **Bảo toàn phân quyền sau phục hồi sự cố (`OPS 07` — `PR #110` + `60eaf15`):** `backend/src/modules/audit/dr_restore.py` thực thi replay toàn bộ trạng thái thu hồi văn bản (gồm thu hồi đơn lẻ `status='withdrawn'`), tombstone, user bị thu hồi quyền trên Redis (`ckpa:iam:user_revoked_after:*`) và đánh dấu `is_stale` từ `ProtectionLedger` **trước khi mở khóa truy cập** sau `pg_restore`. Commit `60eaf15` đã ghim `postgresql-client-16` trong [Dockerfile](../backend/Dockerfile) để khớp server `pgvector/pgvector:pg16`, vượt qua diễn tập `OPS 07 --mode postgres` live `PASS` (`resurrected_* = 0`).
  - Cô lập môi trường Dev/Test vs Production (`SEC 06`) kiểm tra ngay khi khởi động tại `Settings.verify_sec06_test_prod_isolation()`.

---

### Lớp 6: Rào chắn (Guardrails & Deterministic Validation) — **96%**
- **Sự cố lớp trước gây ra:** Người dùng cố tình tấn công prompt injection, gửi kèm dữ liệu cá nhân (PII), hoặc LLM diễn giải sai con số trọng yếu (hạn mức tiền, tỷ lệ chiết khấu, thời hạn bảo hành) dù có đúng đoạn trích.
- **Hiện trạng triển khai (`develop`):**
  - **Rào chắn đầu vào & giao diện:**
    - Chống prompt injection: [injection_guard.py](../backend/src/shared/injection_guard.py).
    - Chặn/che PII (không báo giả VND 10–11 chữ số): [pii_guard.py](../backend/src/shared/pii_guard.py).
    - Khóa ngân sách token tách chuẩn tại `backend/src/shared/token_budget_guard.py`.
    - Ngắt khẩn cấp trên giao diện: [AppShell.tsx](../frontend/src/components/AppShell.tsx) đồng bộ ngay trên `visibilitychange` + poll mỗi `15s` khi tab hiển thị (`NEW-01` & `SEC MED-03` ở PR `#110`/`#112`).
  - **Rào chắn đầu ra (Layer 5 Authoritative Validation):**
    - [answer/validation/service.py](../backend/src/modules/answer/validation/service.py) thực hiện **re-fetch trạng thái thẩm quyền từ DB** trước khi phát hành `AnswerPackage` (không bao giờ tin dữ liệu cache cũ).
    - Xác minh mọi trích dẫn tồn tại, đang hiệu lực, đúng quyền xem (`verify_citations_and_state`, `verify_final_delivery`); đối chiếu tất định các trường trọng yếu (`verify_critical_fields_integrity`, ghép nối từ `bound_deterministic_critical_fields` trong [answer/service.py](../backend/src/modules/answer/service.py), gồm chuẩn hóa `01`/`02` và ngân sách repair Call 2). Nếu vi phạm bất kỳ điều kiện nào → chặn phát hành và chuyển sang `HOLD` / `REFUSE`.

---

### Lớp 7: Cache + Router — **55%**
- **Sự cố lớp trước gây ra:** Khi mở rộng số lượng truy vấn, độ trễ tăng cao, chi phí API đội lên và lỗi mạng/provider làm sập toàn hệ thống.
- **Hiện trạng triển khai (Đã có):**
  - **Retrieval Cache theo quyền (Rất chặt về bảo mật):** [retrieval/cache.py](../backend/src/modules/knowledge/retrieval/cache.py) (`PermissionScopedRetrievalCache`) lưu Redis với TTL `120s`, `max_entries = 512`, phân vùng nghiêm ngặt theo `(user_id, allowed_audiences)`, kiểm tra tombstone thu hồi (`ckpa:withdrawn:dv:{dv}`) và epoch toàn cục (`ckpa:retrieval_cache:epoch`), fail-closed khi Redis lỗi ở `staging/production`, và có công tắc ngắt khẩn cấp (`ckpa:emergency_disable`).
  - **Embedding Cache + Pre-warm:** Lưu vector passage trong RAM và làm ấm sẵn trước khi `/ready` mở lưu lượng (`LOCAL_EMBEDDING_PREWARM_ENABLED = True`).
  - **Resilience, Cost Cap & Worker Hygiene:** [resilience.py](../backend/src/ai_gateway/resilience.py) (`CircuitBreaker` ngưỡng 5 lỗi / phục hồi `30s`) + [token_budget.py](../backend/src/ai_gateway/token_budget.py) khóa trần `LLM_MAX_CALLS_PER_MONTH = 2000` và `ANSWER_MAX_PACKAGES_PER_MONTH = 1000`; [docker-compose.yml](../docker-compose.yml) cho phép cấu hình `CELERY_WORKER_CONCURRENCY` (`067992d`).
- **Chưa có (Khoảng trống của Lớp 7 — để P2 sau Pilot):**
  - **Chưa có Semantic Answer Cache:** Chỉ mới cache kết quả *truy hồi đoạn văn*, chưa cache *câu trả lời LLM* cho các câu hỏi đồng nghĩa (cần cẩn trọng vì phụ thuộc quyền và ngày hiệu lực).
  - **Chưa có Dynamic Model Router:** Hiện chạy 1 `LLM_MODEL` cố định (`gpt-4o`) và bật/tắt Stage-2 reranker tĩnh theo biến môi trường; chưa có bộ định tuyến tự chọn model nhỏ/rẻ cho câu đơn giản và model lớn cho câu phức tạp.

---

### Lớp 8: Giám sát + Eval (Observability, Evaluation, DR & Exit) — **90%**
- **Sự cố lớp trước gây ra:** Thay đổi nhỏ ở prompt, trọng số fusion hay dữ liệu đầu vào âm thầm làm sụt chất lượng toàn hệ thống mà không ai hay biết — *"1 lần bỏ qua eval là sập hết"*.
- **Hiện trạng triển khai (`develop @ 60eaf15`, sau 6 PR `#110`–`#115`):**
  - **Giám sát, Kiểm toán & Log Hygiene:** `AuditLog`, `UsageCostMeter` (tính chi phí VND/tháng), `PilotEffortLog` tại [audit/service.py](../backend/src/modules/audit/service.py); lọc nhiễu log `GET /health 200` tại [main.py](../backend/src/main.py).
  - **Khung Eval 2 lớp (`BUG-04` đã đóng ở `PR #111`):** [audit/evaluation/harness.py](../backend/src/modules/audit/evaluation/harness.py), [cli.py](../backend/src/modules/audit/evaluation/cli.py) đã sửa dứt điểm `DEV-BUG-01..04` (ưu tiên `expected_action` trước `Expected_Behavior`, bắt nhãn làm rõ `ANS 03` tiếng Việt, bổ sung alias `gold_critical_fields`, fallback `6_scopes.role`) kèm unit tests trong `backend/tests/eval/test_rag_eval_harness.py`.
  - **Khóa cứng Fail-Closed cho `OPS 01` & `OPS 02` (`PR #110` + `PR #115`):** [benchmark_ops02_p95_5users.py](../backend/scripts/benchmark_ops02_p95_5users.py) khóa cứng `live_llm_exercised`, phân loại HTTP `200` hold do `429`/`CIRCUIT_OPEN` thành `provider_throttling`, và kiểm tra telemetry headers `X-CKPA-*` (kèm `19` unit test PASS trong [test_benchmark_p95_5users.py](../backend/tests/ops/test_benchmark_p95_5users.py)).
  - **G4 DR & Open Exit đã kiểm chứng live (`PR #110`, `PR #112`, `60eaf15`):**
    - `OPS 07`: `backend/src/modules/audit/dr_restore.py` + `backend/scripts/ops07_backup_restore_replay.py` + pin `postgresql-client-16` (`60eaf15`), đã diễn tập `--mode postgres` live `PASS` (`resurrected_* = 0`).
    - `OPS 08`: `/admin` đã nối trực tiếp sang `GET /api/v1/audit/export-open/bundle` ZIP v2.0 (`PR #112`), vượt qua `verify_open_export_neutral.py` live `PASS` với `critical_fields.csv` đủ `19` cột (`exception_condition`, `required_documents`).
  - **Tài liệu & Kiểm thử tuần tự (`PR #111`, `PR #113`):** Đồng bộ [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md), [rfp-compliance-matrix.md](./rfp-compliance-matrix.md) (`0` broken links) và cô lập Worker PG16 `46/46 PASS` chạy ngay sau Backend `875/875 PASS`.
- **Hạng mục duy nhất còn mở (`BUG-05` — chờ cấu hình LLM đủ TPM):**
  - **`BUG-05` (High — Đã vá script/oracle, chờ chạy Live Staging/Local đủ TPM):** Script `OPS 02` đã fail-closed (`#110` + `#115`), chỉ còn chạy thực tế `benchmark_ops02_p95_5users.py --mode http` trên DB đủ 3 họ đã `reindex-embeddings` cùng LLM provider đủ TPM cho `5` P4 users đồng thời (`answered > 0`, `llm_calls > 0`, `provider_throttling == 0`, `p95 <= 25s`).

---

## 4. Vì sao bài học "1 lần bỏ qua Eval là sập hết" đúng tuyệt đối ở CKPA?

Chuỗi sự cố phát hiện trong đợt QA Audit ngày `2026-12-17` (`#108`) minh họa rõ vai trò sống còn của Lớp 8 trong việc chống **tín hiệu xanh giả (false green)**:

```mermaid
flowchart LR
    B4["BUG-04: Harness parse sai nhãn & mù CC-03 (Đã vá PR #111)"] --> M1["Mẫu số Recall@5 sai + Layer B mù lỗi số liệu"]
    B5["BUG-05: OPS 02 cũ chạy 0 LLM calls (Đã vá oracle PR #110/#115)"] --> M2["Báo cáo cũ tưởng p95 = 0.18s đã đạt — chờ chạy LLM thật đủ TPM"]
    B1["BUG-01 + BUG-03: tokenizers==1.0.0 & lệch path model (Đã vá PR #111)"] --> M3["Test ONNX gãy hoặc bị SKIP âm thầm"]
    M1 --> G3["Đã đóng xanh trên develop (#111/#114/#112)"]
    M2 --> OPS02["Chạy lại OPS 02 live đủ 3 họ + reindex + LLM TPM"]
    M3 --> G3
```

Nhờ đợt QA Audit độc lập và 6 PR hậu G2 trên `develop` (`#110`–`#115` + `60eaf15`), nhóm dự án đã đóng sạch `BUG-01/02/03/04/07/08`, `RET-01..04` và chứng minh `OPS 07`/`OPS 08` trên PG16 live; điều kiện kỹ thuật cuối cùng trước khi mở **G3 Pilot** chỉ còn chạy pass `OPS 02` live với LLM thật đủ TPM (sau khi ký xong Gate G2 `CKPA-119`).

---

## 5. Lộ trình Hành động Đề xuất (Theo Thứ tự Ưu tiên)

### P0 — Bắt buộc để chốt đóng Cổng G2 (`main @ 05afd7c`)
1. **Phát hành Addendum `Written Risk Acceptance` (`QEI-01`):** Bổ sung Addendum cho bản `v2.4` trong `REPO-PURCHASER` xác nhận `v0.3.7.8-g2-rc` chạy trên `Errata v2.2 @ 3d9f7066` và liệt kê rõ các mục defer sang `develop` hậu G2 (`BUG-01..08`).
2. **Hợp thức hóa gói bằng chứng sạch `Errata v2.2` (`QEI-02`):** `[S4]` đồng bộ `REPO-SEALED @ 3d9f7066`, xuất gói aggregate đã làm sạch (`95.00%` / `95.31%` / `CC = 0`) kèm `SHA256SUMS.txt` và `runtime_attestation`.
3. **Hoàn tất chấm độc lập & ký duyệt Gate G2:** Đóng `CKPA-107`/`108` (Reviewer #1/#2), `CKPA-110`/`111` (UAT), `CKPA-115`/`117` (`DEL 03`) và ký nghiệm thu `CKPA-119` trước khi mở PR release `develop -> main` (`v0.3.8-g3-rc`).

### P1 — Vá lỗi Hậu G2 & Chuẩn bị Vận hành G3 Pilot (`develop @ 60eaf15`)
4. **Đã xong trên `develop` (`PR #111`):** Vá đủ `DEV-BUG-01..04` (`BUG-04`) trong [harness.py](../backend/src/modules/audit/evaluation/harness.py) kèm unit tests.
5. **Đã xong trên `develop` (`PR #111`, `#113`, `#114`):** Ghim `"tokenizers>=0.20,<0.24"` + `jsonschema` (`BUG-01`), chuẩn hóa fallback `models_cache/` (`BUG-03`, `0 skipped` ở full PG16 pytest), nâng cấp `RET-01..04` và đồng bộ tài liệu 8 GB RAM (`BUG-08`).
6. **Còn mở — Chạy lại Benchmark `OPS 02` với LLM thật đủ TPM (`BUG-05` / `CKPA-99`):** Nạp đủ 3 họ G1 (`11` docs), chạy `reindex-embeddings` (`indexed == active > 0`), và dùng LLM provider đủ TPM cho `5` CCU với script đã vá fail-closed (`#110` + `#115`), bảo đảm `answered > 0`, `llm_calls > 0`, `provider_throttling == 0` và `p95 <= 25s`.
7. **Đã xong trên `develop` (`PR #111`, `#112`):** Đóng đủ 5 lỗi UX `CKPA-93` (`BUG-07`), nối `/admin` ZIP v2.0 export, và cô lập Worker PG16 (`BUG-02` — `46/46 PASS` chạy tuần tự sau Backend).
8. **Đã xong trên `develop` (`PR #113`):** Đồng bộ [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md), [rfp-compliance-matrix.md](./rfp-compliance-matrix.md) và báo cáo này (`0` broken links).

### P2 — Vận hành G4, Nâng cấp Lớp 7 & Chiến lược Huấn luyện / Fine-tune
9. **Diễn tập & Bàn giao G4 (`OPS 07` & `OPS 08` — đã diễn tập live Docker PG16 `PASS` ở `60eaf15`):** Thực hiện diễn tập có chứng kiến `[S5]`/`[P5]` trên backup thật hậu G3 cho `ops07_backup_restore_replay.py --mode postgres`, kiểm chứng ZIP `ops08_open_exit_export.py` bằng `verify_open_export_neutral.py`, và hoàn thiện hồ sơ bàn giao `DEL 04` (`CKPA-152..182`).
10. **Nâng cấp Lớp 7 (chỉ làm khi lưu lượng vượt Pilot 20 user):** Xem xét bổ sung **Dynamic Model Router** (tách câu đơn giản sang model nhẹ, câu phức tạp/repair sang model mạnh) và **Permission-Scoped Semantic Answer Cache** nếu chi phí/độ trễ LLM vượt ngưỡng.
11. **Chiến lược Huấn luyện / Fine-tune mô hình (Phát triển sau Pilot — không triển khai ở G2/G3):**
    - **Hiện trạng hiện tại (Không Training):** CKPA **không huấn luyện hay fine-tune** mô hình từ đầu; toàn bộ hệ thống dùng mô hình pre-trained (`OpenAICompatibleGateway` + `AITeamVN/Vietnamese_Embedding` / `BAAI/bge-reranker-v2-m3`), khóa cứng `LLM_ALLOW_TRAINING = False` (`SEC 04` tại [config.py](../backend/src/config.py#L33-L35)), và chỉ thực hiện **Export/Quantize ONNX** ([export_onnx_models.py](../backend/scripts/export_onnx_models.py)) kết hợp **Calibration** ngưỡng truy hồi. Việc không nhồi tri thức chính sách vào trọng số LLM giúp bảo toàn phân quyền RBAC, hỗ trợ thu hồi văn bản tức thì (`OPS 05`) và ép trích dẫn chính xác qua RAG + Validation.
    - **Hướng phát triển sau Pilot (khi đã có dữ liệu vận hành thực tế & Eval Lớp 8 ổn định):**
      - **Ưu tiên 1 — Fine-tune Embedding / Reranker nội bộ (Contrastive Learning):** Gom vài trăm đến vài nghìn cặp `(câu hỏi thực tế đã ẩn danh, đoạn chính sách đúng)` từ log G3 Pilot và `FeedbackCandidate` để fine-tune riêng bi-encoder/reranker tiếng Việt, giải quyết triệt để biệt ngữ, viết tắt nội bộ (`VN 01`) và phân biệt điều khoản anh em.
      - **Ưu tiên 2 — Fine-tune / Distillation LLM nhỏ (tối ưu chi phí):** Chỉ triển khai khi lưu lượng lớn; dùng các `AnswerPackage` đã qua kiểm định Layer 5 để dạy một model nhỏ/local tuân thủ chặt định dạng JSON `AnswerPackage` và giảm chi phí API.
      - **Điều kiện tiên quyết:** Mọi bản mô hình fine-tune mới bắt buộc phải đi qua cùng quy trình đóng gói ONNX + SHA-256 `model_manifest.json` và vượt qua toàn bộ bộ kiểm định Layer A + Layer B (Lớp 8) trước khi thay thế bản sản xuất.

---

## 6. Bảng Phân công Chốt Gate G2 & Vá lỗi Defer (Sau G2 / Pre-G3)

> **Cập nhật thống nhất nghiệm thu & Quy tắc SoD:** Các bên đã thống nhất kết quả chạy độc lập trên bản `Errata v2.2` (`REPO-SEALED @ 3d9f7066`: `100 Sealed = 95.00%`, `80 Challenges = 95.31%`, `CC = 0`) và đồng ý defer nhóm lỗi kỹ thuật tồn đọng sang giai đoạn Sau G2 / Pre-G3. Bảng phân công dưới đây bám sát vai trò đội **Supplier (`S1`–`S5`)**, **Bên Mua (`P1`–`P5`)** và nguyên tắc tách vai **SoD** (độc quyền `REPO-SEALED` cho `[S4]` Phạm Quý Hải; `[S4]` không sửa mã nguồn sản phẩm). Đã đồng bộ lên Jira **[CKPA-183](https://crm-knowledge-and-policy-assistant.atlassian.net/browse/CKPA-183)** (Comment ID `10664`).

### 6.1. Công việc BẮT BUỘC làm ngay để chốt đóng Gate G2 (Thủ tục & Bằng chứng)

| STT | Hạng mục | Người phụ trách | Nội dung công việc cụ thể | Trạng thái | Kết quả yêu cầu (DoD) |
| :---: | :--- | :--- | :--- | :---: | :--- |
| **1** | **Addendum `Written Risk Acceptance` cho `v0.3.7.8-g2-rc`** (`QEI-01`) | `[S1]` Hoàng Tiến *(soạn)*; `[P1]` / `[P5]` *(duyệt)* | Bổ sung Addendum cho bản `v2.4` (hiện mới ủy quyền `v0.3.7.5`) trong `REPO-PURCHASER`: xác nhận chấp thuận chạy trên `Errata v2.2 @ 3d9f7066` và liệt kê rõ các lỗi kỹ thuật được defer sang sau G2 (`BUG-01..08`). | Chờ thực hiện | PR Addendum được merge vào `REPO-PURCHASER` (`origin/develop` -> `main`), có xác nhận đồng ý của `[P1]` / `[P5]`. |
| **2** | **Đồng bộ & Hợp thức hóa bằng chứng `Errata v2.2`** (`QEI-02`) | `[S4]` Phạm Quý Hải *(độc quyền `REPO-SEALED`)* | Đồng bộ `REPO-SEALED` local lên đúng commit `3d9f7066` (`Errata v2.2`); đóng gói bản kết quả aggregate đã làm sạch (`100 Sealed = 95.00%`, `80 Challenges = 95.31%`, `CC = 0`) kèm `SHA256SUMS.txt` và `runtime_attestation` (không chứa câu hỏi thô / ID niêm phong). | Chờ thực hiện | Gói bằng chứng sạch được lưu đúng kho Purchaser/Jira, khớp commit `3d9f7066`, gỡ trạng thái `RECORDED_ONLY`. |
| **3** | **Vệ sinh Chinese Wall tại Build repo** (`BUG-08`) | `[S1]` Hoàng Tiến *(phối hợp `[S4]`)* | Di dời/xóa toàn bộ 27 tệp/thư mục untracked (`eval-out-*`) ra khỏi `REPO-BUILD` và đồng bộ `REPO-PURCHASER` local lên `origin/develop`. | **Đã xong Build repo** | `git status` trong `REPO-BUILD` đã sạch `0` thư mục `eval-out-*`; xác nhận nốt đồng bộ `REPO-PURCHASER` local. |
| **4** | **Chốt hồ sơ Jira & Ký duyệt Gate G2** | `[S1]` Hoàng Tiến *(tổng hợp)*; `[P1]`, `[P2]`, `[P3]`, `[P5]` *(ký Gate)* | Cập nhật bình luận chốt trên GitHub Issue `#108` và Jira `CKPA-183`, `CKPA-100`, `CKPA-106` (đính kèm link Addendum + gói bằng chứng sạch `Errata v2.2` + danh sách ticket defer sang Pre-G3). | Chờ ký duyệt | `CKPA-100`, `CKPA-106`, `CKPA-183` đủ bằng chứng truy vết; các bên `[P1]/[P2]/[P3]/[P5]` xác nhận đóng Gate G2. |

### 6.2. Công việc vá lỗi kỹ thuật Sau G2 / Pre-G3 (Các mục Defer từ Issue `#108` trên `develop`)

| STT | Hạng mục (Mã lỗi) | Người phụ trách | Nội dung công việc cụ thể | Trạng thái | Kết quả xác minh trên `develop` |
| :---: | :--- | :--- | :--- | :---: | :--- |
| **5** | **Vá 4 lỗi parser Eval Harness** (`BUG-04`: `DEV-BUG-01..04`) | `[S3]` Phạm Lương Yến Nhi *(hoặc `[S1]` hỗ trợ)* | Sửa [harness.py](../backend/src/modules/audit/evaluation/harness.py): ưu tiên `expected_action` trước `Expected_Behavior`, bắt nhãn làm rõ tiếng Việt (`ANS 03`), thêm alias `gold_critical_fields` (mở lại `CC-03`), fallback `role` trong `6_scopes`. | **Đã xong trên `develop` (`#111`)** | Hợp nhất ở PR `#111` (`642fd84`); `test_rag_eval_harness.py` + full Backend pytest PG16 `875 passed, 0 skipped` (`3ffe726`). |
| **6** | **Ghim trần `tokenizers` & chuẩn hóa path test ONNX** (`BUG-01`, `BUG-03`) | `[S5]` Nguyễn Ngọc Duy *(phối hợp `[S3]`)* | Ghim `"tokenizers>=0.20,<0.24"` + `jsonschema` trong [pyproject.toml](../backend/pyproject.toml); fallback `models_cache/` tại [config.py](../backend/src/config.py); tài liệu profile 8 GB RAM (`BUG-08`) + nâng cấp `RET-01..04`. | **Đã xong trên `develop` (`#111`, `#113`, `#114`)** | Hợp nhất ở PR `#111`, `#113`, `#114`; ONNX `models_cache/` chạy thực `875 passed, 0 failed, 0 skipped`. |
| **7** | **Chạy lại Benchmark `OPS 02` với LLM thật** (`BUG-05` / `CKPA-99`) | `[S5]` Nguyễn Ngọc Duy *(chạy)*; `[S4]` Phạm Quý Hải *(chứng kiến)* | Chạy tải 5 CCU × 100 request nối với nhà cung cấp LLM thật bằng script đã khóa fail-closed (`#110` + `#115`: bắt buộc `live_llm_exercised`, HTTP `429`/`CIRCUIT_OPEN` = `provider_throttling`). | **Đã vá oracle (`#110`, `#115`) / Chờ LLM đủ TPM chạy Live** | Script & `19` unit tests PASS (`3ffe726`); bản chạy live chỉ thực hiện khi staging/local đủ `3` họ (`11` docs), `indexed == active` và LLM provider đủ TPM `5` CCU. |
| **8** | **Vá 5 lỗi UX Pre-G3, nối `/admin` ZIP v2.0 & Cô lập Worker test** (`BUG-07` / `CKPA-93`, `BUG-02`) | `[S3]` Phạm Lương Yến Nhi *(FE + repair)*; `[S2]` Trần Quốc Hưng *(Worker PG)* | Đóng `UX-BUG-01`, `UX-FIX-01/02`, `UX-POLISH-01/02`, nối nút `/admin` sang `/api/v1/audit/export-open/bundle`, thêm `AppShell` guard (`NEW-01`), và cô lập `import_batches` trong `worker/tests/test_worker_pipeline_postgres.py`. | **Đã xong trên `develop` (`#111`, `#112`)** | Hợp nhất ở PR `#111`, `#112`; Playwright **`20/20 passed`** (`21.2s`); Worker chạy tuần tự sau Backend trên cùng PG16 đạt **`46/46 passed`**. |
| **9** | **Đồng bộ tài liệu kiến trúc & `OPS 07`/`08` DR/Exit** (`BUG-08`, `CKPA-152`) | `[S1]` Hoàng Tiến | Cập nhật [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md), [rfp-compliance-matrix.md](./rfp-compliance-matrix.md); pin `postgresql-client-16` (`60eaf15`). | **Đã xong trên `develop` (`#110`, `#113`, `60eaf15`)** | `0` broken local links; diễn tập live PG16 `OPS 07 --mode postgres` (`gate_passed: true`) & `OPS 08` ZIP v2.0 (`19` cols `PASS`). |

---

## 7. Nhật ký Cập nhật Tài liệu & Đối soát Tiến độ Mã nguồn (Document Changelog)

| Phiên bản | Ngày | Mốc mã nguồn / Nguồn đối chiếu | Nội dung cập nhật chính |
| :---: | :---: | :--- | :--- |
| **`v2.1`** | `2026-12-17` | Nhánh `develop` (`60eaf15`: đã merge PR `#110`–`#115` + pin `postgresql-client-16`) | Đồng bộ trạng thái sau Phase 1 hậu G2: đánh dấu hoàn tất `BUG-01..04`, `BUG-07` (`CKPA-93`), `BUG-08`, `RET-01..04`, `SEC*`, `NEW-01`, `OPS 07`/`08` live drills (`12/12` CI `develop` `success`); giữ mở P0 Gate G2 (`CKPA-119`, `QEI-01/02`) và P1 `BUG-05` (`OPS 02` live LLM đủ TPM). |
| **`v2.0`** | `2026-12-17` | Nhánh `feat/ops-dr-exit-hardening` (`commit 081f998`, +9 commits sau `b1fe7ae`) | Đồng bộ toàn bộ Mục 1–6 theo thống nhất nghiệm thu `Errata v2.2` (`95.00%` / `95.31%` / `CC = 0`) và phản ánh đầy đủ 9 commit hardening mới nhất (xem bảng chi tiết dưới đây). |

### Đối soát 9 Commit Mới nhất (`067992d` → `081f998`) theo 8 Lớp Kiến trúc

| Commit | Lớp ảnh hưởng | Thay đổi kỹ thuật đã hợp nhất trên `feat/ops-dr-exit-hardening` |
| :---: | :---: | :--- |
| `067992d` | Lớp 7 & Vận hành | Cập nhật `.gitignore` (`graphify-out/`) và thêm tham số `CELERY_WORKER_CONCURRENCY` trong [docker-compose.yml](../docker-compose.yml). |
| `96dd1f9` | Lớp 1 & Lớp 6 | Tách hoàn toàn phụ thuộc ngược của `ai_gateway` khỏi domain modules qua `backend/src/shared/dto.py`, `backend/src/shared/citation_text.py` và `backend/src/shared/token_budget_guard.py`. |
| `f638191` | Lớp 8 | Lọc nhiễu log `GET /health 200` trong [main.py](../backend/src/main.py) kèm bộ test `backend/tests/core/test_logging_hygiene.py`. |
| `25157e2` | Lớp 1 & Lớp 3 | Theo dõi phiên bản tài liệu đã lập chỉ mục trong [ingestion/service.py](../backend/src/modules/knowledge/ingestion/service.py) & [index_task.py](../worker/src/tasks/index_task.py); chuẩn hóa cấu hình [embeddings.py](../backend/src/ai_gateway/embeddings.py). |
| `39e5e95` | Lớp 5 & Lớp 8 | Hoàn thiện mã nguồn **`OPS 07` (G4 DR)**: `backend/src/modules/audit/dr_restore.py` + `backend/scripts/ops07_backup_restore_replay.py` với `ProtectionLedger` SHA-256 (`verify_ledger_integrity`) & replay thu hồi/RBAC trước khi mở khóa. |
| `0281934` | Lớp 8 | Hoàn thiện mã nguồn **`OPS 08` (G4 Open Exit)**: API ZIP v2.0 `GET /api/v1/audit/export-open/bundle`, CLI `backend/scripts/ops08_open_exit_export.py` và trình kiểm chứng trung lập `backend/scripts/verify_open_export_neutral.py`. |
| `aa0d44e` | Lớp 8 | Vá fail-closed cho **`OPS 01` & `OPS 02`**: [benchmark_ops02_p95_5users.py](../backend/scripts/benchmark_ops02_p95_5users.py) khóa cứng `live_llm_exercised` & telemetry headers `X-CKPA-*` (chặn `false green` `0 LLM calls`). |
| `7225729` | Lớp 6 (Frontend) | Thêm `emergency-disable` refresh guard trong [AppShell.tsx](../frontend/src/components/AppShell.tsx). |
| `081f998` | Lớp 8 (Docs) | Cập nhật [rfp-compliance-matrix.md](./rfp-compliance-matrix.md) đồng bộ `v0.3.7.8-g2-rc`, `OPS 07`, `OPS 08` và vệ sinh repo. |
