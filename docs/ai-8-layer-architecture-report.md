# Báo cáo Đánh giá Kiến trúc AI Doanh nghiệp 8 Lớp — Hệ thống CKPA

**Dự án:** SongNhat CRM Knowledge & Policy Assistant (CKPA)  
**Ngày lập báo cáo:** `2026-12-17` *(Cập nhật lần cuối: `2026-12-17` — Phiên bản `v2.0`)*  
**Cơ sở đối chiếu:** Mã nguồn nhánh `feat/ops-dr-exit-hardening` (`commit 081f998`, trên nền đóng băng `v0.3.7.8-g2-rc` / Spec 020, Spec 021 & gói hardening G4 `specs/014-g4-dr-restore-and-open-exit`), Báo cáo Kiểm toán QA toàn dự án (GitHub Issue `#108` / Jira `CKPA-183`) và kết quả nghiệm thu độc lập trên `Errata v2.2` (`REPO-SEALED @ 3d9f7066`).

---

## 1. Tóm tắt Điều hành (Executive Summary)

Mô hình xây dựng AI doanh nghiệp gồm **8 lớp kế tiếp nhau**, trong đó mỗi lớp tồn tại để chặn đứng một loại sự cố do lớp trước gây ra:

> **Model → System Prompt → RAG → Công cụ (MCP) → Phân quyền → Rào chắn → Cache + Router → Giám sát + Eval**

Đối chiếu thực tế trên codebase CKPA tại mốc `081f998`, hệ thống đã **vượt xa mức thử nghiệm (Lớp 1–3)**, xây dựng rất chặt phần bảo mật doanh nghiệp (**Lớp 5–6**) và vừa hoàn thiện thêm các chốt chặn kỹ thuật quan trọng cho **Lớp 8** (`OPS 02` fail-closed, `OPS 07` DR Restore & Replay, `OPS 08` Open Exit ZIP v2.0), đạt mức hoàn thiện tổng thể khoảng **~87% theo phạm vi RFP** (**6.8 / 8 lớp** nếu tính theo chuẩn AI Agent mở rộng).

> [!IMPORTANT]
> **Cập nhật trạng thái Cổng G2 & bài học "1 lần bỏ qua Eval là sập hết":**  
> 1. **Về truy hồi độc lập (`Errata v2.2`):** Các bên đã thống nhất kết quả chạy độc lập trên bản chuẩn `REPO-SEALED @ 3d9f7066` đạt **`100 Sealed = 95.00%`**, **`80 Challenges = 95.31%`**, **`CC = 0`** (sai lệch `32%` trước đó ở `BUG-06` xuất phát từ bản repo niêm phong local cũ `33180db`).  
> 2. **Về đóng băng G2 & Defer lỗi kỹ thuật:** Để giữ đúng mốc đóng băng `v0.3.7.8-g2-rc`, Gate G2 được chốt qua thủ tục `Addendum Written Risk Acceptance` (`QEI-01`), hợp thức hóa gói bằng chứng sạch `Errata v2.2` (`QEI-02`) và hoàn tất ký duyệt độc lập (`CKPA-107/108/110/111/115/119`), đồng thời **defer** nhóm lỗi kỹ thuật `BUG-01..08` sang đợt **Hậu G2 / Pre-G3**.  
> 3. **Về Lớp 8 (Eval & Ops Hardening):** Bản vá fail-closed cho `OPS 01`/`OPS 02` (`aa0d44e` — cấm chấm `PASS` khi `answered == 0` hoặc `llm_calls == 0`), cùng `OPS 07` (`39e5e95`) và `OPS 08` (`0281934`) đã có mặt trên nhánh `feat/ops-dr-exit-hardening`. Hai việc bắt buộc trước khi mở **G3 Pilot** là vá 4 lỗi parser `harness.py` (`BUG-04`) và chạy thực tế `OPS 02` staging với LLM thật (`BUG-05`).

| # | Lớp kiến trúc | Mức độ hoàn thiện | Trạng thái cổng G2 | Rủi ro / Nút thắt chính (Deferred sang Hậu G2 / Pre-G3) |
| :---: | :--- | :---: | :---: | :--- |
| 1 | **Model** (LLM + Local ONNX) | **90%** | Đạt (Defer bug) | `BUG-01` (`tokenizers` chưa ghim trần `<0.24`), `BUG-03` (lệch path `models_cache`), `BUG-08` (hồ sơ máy 8 GB RAM) |
| 2 | **System Prompt** | **95%** | Đạt | Ổn định, khóa JSON `AnswerPackage` & `ANS 03`; còn `UX-FIX-02` (3 ca dài chạm trần `900` output tokens khi repair) |
| 3 | **RAG** (Hybrid + Policy Selection) | **90%** | **Đạt (`Errata v2.2`)** | Đã đạt `95.00%` Sealed / `95.31%` Challenges (`CC = 0`); đã thêm tracking `indexed doc versions` (`25157e2`); tối ưu thêm câu ngắn/không dấu (`RET-01..04`) chuyển sang hậu G2 |
| 4 | **Công cụ (Tools / MCP)** | **Khóa có chủ đích** | Đạt (theo RFP) | Không mở MCP tự do; chỉ dùng luồng tất định (`Referral`, `Feedback`, `Stale`) |
| 5 | **Phân quyền (RBAC & Scope 6D)** | **95%** | Đạt | Lọc trước RAG + thu hồi/purge `OPS 05` + bảo toàn RBAC/tombstone khi DR restore `OPS 07` (`39e5e95`) |
| 6 | **Rào chắn (Guardrails & Validation)** | **95%** | Đạt | Injection/PII/Token guard + hậu kiểm Layer 5 + tách phụ thuộc `shared/` (`96dd1f9`) + `AppShell` emergency-disable guard (`7225729`) |
| 7 | **Cache + Router** | **55%** | Đạt phạm vi G2 | Có Redis Retrieval Cache theo quyền & Circuit Breaker; chưa có Semantic Answer Cache & Multi-Model Router (để P2 sau Pilot) |
| 8 | **Giám sát + Eval** | **82%** | **Đạt thủ tục / Defer kỹ thuật** | Đã vá fail-closed `OPS 01/02` (`aa0d44e`), xong mã `OPS 07/08`, sạch `eval-out-*`; còn `BUG-04` (`harness.py`) & chạy `OPS 02` live staging trước G3 |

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

### Lớp 1: Model (LLM + Local ONNX Embedding & Reranker) — **90%**
- **Sự cố lớp này giải quyết:** Cần năng lực suy luận ngôn ngữ tự nhiên tiếng Việt và biểu diễn ngữ nghĩa để hiểu câu hỏi chính sách không trùng khớp từ khóa.
- **Hiện trạng triển khai:**
  - **LLM Gateway:** [gateway.py](../backend/src/ai_gateway/gateway.py) (`OpenAICompatibleGateway`), cấu hình trong [config.py](../backend/src/config.py): non-streaming bắt buộc (`ENABLE_ANSWER_STREAMING = False`, chống trả lời trước khi hậu kiểm), tối đa `6000` input tokens, `900` output tokens, `2` LLM calls/package (1 chính + 1 repair), timeout `20s`, khóa cứng `LLM_ALLOW_TRAINING = False` và `LLM_ZERO_DATA_RETENTION = True` (`SEC 04`).
  - **Kiến trúc tách lớp sạch (`96dd1f9` trên `feat/ops-dr-exit-hardening`):** `ai_gateway` đã được gỡ hoàn toàn phụ thuộc ngược vào domain modules, giao tiếp thống nhất qua `backend/src/shared/dto.py`, `backend/src/shared/citation_text.py` và `backend/src/shared/token_budget_guard.py`.
  - **Local ONNX Bi-Encoder (Option A CPU-Only mặc định — Spec 021):** `AITeamVN/Vietnamese_Embedding` INT8 (`1024d`, `cls` pooling, `max_length = 512`, `min_cosine = 0.28`) quản lý bằng [model_manifest.json](../backend/models/model_manifest.json) schema `v2.0` kèm kiểm tra SHA-256 lúc khởi động trong [local_onnx.py](../backend/src/ai_gateway/local_onnx.py). Đã gỡ bỏ hoàn toàn `multilingual-e5-small` và `mmarco-mMiniLMv2`, đồng thời chuẩn hóa cấu hình embedding tại [embeddings.py](../backend/src/ai_gateway/embeddings.py) (`25157e2`).
  - **Optional GPU Reranker (Stage-2):** Đã đóng gói [Dockerfile.gpu](../backend/Dockerfile.gpu) (CUDA 12/13) và [docker-compose.gpu.yml](../docker-compose.gpu.yml) cho `BAAI/bge-reranker-v2-m3` FP16 kèm hàng đợi FIFO toàn truy vấn `GpuRerankerFifoGuard`.
- **Tồn đọng cần xử lý (Deferred sang Hậu G2 / Pre-G3):**
  - **`BUG-01` (High):** [pyproject.toml](../backend/pyproject.toml) hiện vẫn khai báo `"tokenizers>=0.20"` không ghim trần trên → `pip` có thể cài nhầm `tokenizers==1.0.0`, làm gãy `token_to_id()` và `TemplateProcessing`.
  - **`BUG-03` (Medium):** Đường dẫn mặc định `LOCAL_EMBEDDING_MODEL_DIR = "models/vietnamese-embedding"` trong [config.py](../backend/src/config.py#L102) lệch với thư mục thực tế `models_cache/vietnamese-embedding`, khiến 2 ca test ONNX thật bị `SKIP` âm thầm.
  - **`BUG-08` (Medium):** Chưa có cấu hình bộ nhớ thấp chính thức cho máy 8 GB RAM không có GPU NVIDIA.

---

### Lớp 2: System Prompt — **95%**
- **Sự cố lớp trước gây ra:** LLM thô dễ bịa quy định, trả lời lan man, đổi văn phong hoặc bỏ quên ngày hiệu lực/phạm vi áp dụng.
- **Hiện trạng triển khai:**
  - Quản lý tập trung tại [prompts.py](../backend/src/ai_gateway/prompts.py) và file prompt tiếng Việt (`prompts/answer_system_vi.txt`).
  - Ép đầu ra theo hợp đồng JSON nghiêm ngặt (`AnswerPackage`), bắt buộc gắn trích dẫn theo từng đoạn nguồn, tuân thủ luật làm rõ khi thiếu thông tin (`ANS 03`), và có cơ chế repair call giới hạn trong `LLM_REPAIR_MAX_ELAPSED_MS = 12000ms`.
- **Tồn đọng cần xử lý (Deferred sang Pre-G3):**
  - `UX-FIX-02` (từ `BUG-07` / `CKPA-93`): Trên 3 ca câu trả lời dài, repair call chạm trần `900` output tokens.

---

### Lớp 3: RAG (Hybrid Retrieval + Policy Selection) — **90%**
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
- **Ghi chú về `BUG-06` & Tối ưu hậu G2:**
  - Kết quả `sealed_100 = 32.00%` / `challenges_80 = 38.89%` ghi nhận ban đầu trong Issue `#108` phát sinh do bản `sealed-eval-repo` local cũ (`33180db`) lệch nhãn với bản chuẩn `Errata v2.2` (`3d9f7066`).
  - Các hạng mục nâng chất truy hồi tiếp theo (`RET-01..04`: câu hỏi ngắn ~20 từ ít mã tài liệu, không dấu/viết tắt `VN 01`, và điều khoản anh em) được chuyển sang lộ trình cải thiện **hậu G2**.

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

### Lớp 5: Phân quyền (RBAC & Scope 6D) — **95%**
- **Sự cố lớp trước gây ra:** RAG kéo cả tài liệu mật/nội bộ hoặc tài liệu đã thu hồi vào ngữ cảnh LLM và trả ra cho nhân viên không đủ quyền.
- **Hiện trạng triển khai:**
  - Xác thực JWT/OIDC và phân vai (`READER`, `STEWARD`, `POLICY_OWNER`, `REFERRAL_HANDLER`, `ADMINISTRATOR`, `PRIVACY_SECURITY_OWNER`, `INDEPENDENT_EVALUATOR`) tại [auth.py](../backend/src/shared/auth.py) và [identity](../backend/src/modules/identity).
  - Lọc phân quyền và phạm vi 6 chiều ([scope.py](../backend/src/shared/scope.py)) **trước khi truy hồi và trước khi đưa vào prompt** (fail-closed).
  - Cơ chế thu hồi/xóa sạch trực tiếp (`OPS 05` live purge) bảo đảm tài liệu bị `WITHDRAWN` biến mất khỏi kết quả truy hồi trong hạn mức `CACHE_WITHDRAWAL_MAX_SECONDS = 300s`.
  - **Bảo toàn phân quyền sau phục hồi sự cố (`OPS 07` — `39e5e95` trên `feat/ops-dr-exit-hardening`):** `backend/src/modules/audit/dr_restore.py` thực thi replay toàn bộ trạng thái thu hồi văn bản, tombstone, user bị thu hồi quyền và đánh dấu `is_stale` từ `ProtectionLedger` **trước khi mở khóa truy cập** sau `pg_restore`.
  - Cô lập môi trường Dev/Test vs Production (`SEC 06`) kiểm tra ngay khi khởi động tại `Settings.verify_sec06_test_prod_isolation()`.

---

### Lớp 6: Rào chắn (Guardrails & Deterministic Validation) — **95%**
- **Sự cố lớp trước gây ra:** Người dùng cố tình tấn công prompt injection, gửi kèm dữ liệu cá nhân (PII), hoặc LLM diễn giải sai con số trọng yếu (hạn mức tiền, tỷ lệ chiết khấu, thời hạn bảo hành) dù có đúng đoạn trích.
- **Hiện trạng triển khai:**
  - **Rào chắn đầu vào & giao diện:**
    - Chống prompt injection: [injection_guard.py](../backend/src/shared/injection_guard.py).
    - Chặn/che PII: [pii_guard.py](../backend/src/shared/pii_guard.py).
    - Khóa ngân sách token tách chuẩn tại `backend/src/shared/token_budget_guard.py` (`96dd1f9` trên `feat/ops-dr-exit-hardening`).
    - Ngắt khẩn cấp trên giao diện: [AppShell.tsx](../frontend/src/components/AppShell.tsx) bổ sung refresh guard cho trạng thái `emergency-disable` (`7225729`).
  - **Rào chắn đầu ra (Layer 5 Authoritative Validation):**
    - [answer/validation/service.py](../backend/src/modules/answer/validation/service.py) thực hiện **re-fetch trạng thái thẩm quyền từ DB** trước khi phát hành `AnswerPackage` (không bao giờ tin dữ liệu cache cũ).
    - Xác minh mọi trích dẫn tồn tại, đang hiệu lực, đúng quyền xem (`verify_citations_and_state`, `verify_final_delivery`); đối chiếu tất định các trường trọng yếu (`verify_critical_fields_integrity`, ghép nối từ `bound_deterministic_critical_fields` trong [answer/service.py](../backend/src/modules/answer/service.py)). Nếu vi phạm bất kỳ điều kiện nào → chặn phát hành và chuyển sang `HOLD` / `REFUSE`.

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

### Lớp 8: Giám sát + Eval (Observability, Evaluation, DR & Exit) — **82%**
- **Sự cố lớp trước gây ra:** Thay đổi nhỏ ở prompt, trọng số fusion hay dữ liệu đầu vào âm thầm làm sụt chất lượng toàn hệ thống mà không ai hay biết — *"1 lần bỏ qua eval là sập hết"*.
- **Hiện trạng triển khai (Đã nâng cấp mạnh ở nhánh `feat/ops-dr-exit-hardening`):**
  - **Giám sát, Kiểm toán & Log Hygiene:** `AuditLog`, `UsageCostMeter` (tính chi phí VND/tháng), `PilotEffortLog` tại [audit/service.py](../backend/src/modules/audit/service.py); lọc nhiễu log `GET /health 200` tại [main.py](../backend/src/main.py) (`f638191` trên `feat/ops-dr-exit-hardening`).
  - **Khung Eval 2 lớp (Rubric v2.2 & Chinese Wall):** [audit/evaluation/harness.py](../backend/src/modules/audit/evaluation/harness.py), [cli.py](../backend/src/modules/audit/evaluation/cli.py), tách biệt Layer A (Retrieval `Recall@5`, `CC`) và Layer B (Answer & Critical Fields), kèm `runtime_attestation` đã làm sạch.
  - **Khóa cứng Fail-Closed cho `OPS 01` & `OPS 02` (`aa0d44e`):** [benchmark_ops02_p95_5users.py](../backend/scripts/benchmark_ops02_p95_5users.py) đã khóa cứng hợp đồng `live_llm_exercised` (cấm tuyệt đối kết luận `PASS` khi `answered == 0` hoặc `llm_calls == 0`) và kiểm tra telemetry headers `X-CKPA-*` (kèm unit test [test_benchmark_p95_5users.py](../backend/tests/ops/test_benchmark_p95_5users.py)); [benchmark_ops01_500.py](../backend/scripts/benchmark_ops01_500.py) phân tách rõ `agreed_env_verified` (PostgreSQL vs unit SQLite).
  - **Hoàn thiện mã nguồn G4 — `OPS 07` DR Restore & `OPS 08` Open Exit (`specs/014` trên `feat/ops-dr-exit-hardening`):**
    - `OPS 07` (`39e5e95`): `backend/src/modules/audit/dr_restore.py` + `backend/scripts/ops07_backup_restore_replay.py` nắm giữ `ProtectionLedger` SHA-256 (`verify_ledger_integrity`) và replay thu hồi trước khi mở khóa.
    - `OPS 08` (`0281934`): Endpoint `GET /api/v1/audit/export-open/bundle` (ZIP CSV/JSONL UTF-8 v2.0 + `manifest.json` lọc `SEC 01`), CLI `backend/scripts/ops08_open_exit_export.py` và trình kiểm chứng trung lập stdlib-only `backend/scripts/verify_open_export_neutral.py`.
  - **Vệ sinh Chinese Wall & Đồng bộ Ma trận RFP:** Toàn bộ 27 tệp untracked `eval-out-*` đã được dọn sạch khỏi Build repo; [rfp-compliance-matrix.md](./rfp-compliance-matrix.md) đã cập nhật lên `v0.3.7.8-g2-rc` + `OPS 07/08` (`081f998`).
- **Tồn đọng cần xử lý (Deferred sang Hậu G2 / Pre-G3):**
  1. **`BUG-04` (High — Deferred Pre-G3) — 4 lỗi hợp đồng parser trong `harness.py`:**
     - `DEV-BUG-01`: Ưu tiên đọc `Expected_Behavior` (văn bản tiếng Việt) trước `expected_action` (mã chuẩn `FAIL_CLOSED_*`, `HOLD_*`, `REJECT_*`) → phân loại nhầm ca đối kháng không thể trả lời thành `ANSWERED` và giữ sai trong mẫu số `Recall@5`.
     - `DEV-BUG-02`: Chỉ bắt token tiếng Anh (`CLARIFY`/`CLARIFICATION`), bỏ sót cụm tiếng Việt (`"Yêu cầu làm rõ thông tin thiếu (ANS 03)"`).
     - `DEV-BUG-03`: Thiếu alias `"gold_critical_fields"` ở cả CSV và JSON loader → `0/80` ca nạp được `gold_critical_field_ids`, làm **mù hoàn toàn kiểm soát `CC-03`** ở Layer B.
     - `DEV-BUG-04`: Chỉ đọc cột top-level `Role`/`Audience`, không fallback vào `role` trong `6_scopes` → 100% ca chạy bằng `UserRole.READER`.
  2. **`BUG-05` (High — Đã vá script, chờ chạy Live Staging):** Script `OPS 02` đã có cổng fail-closed (`aa0d44e`), nhưng vẫn cần **chạy thực tế** tải 5 CCU × 100 request nối với nhà cung cấp LLM thật trên staging để thay thế báo cáo `CKPA-99` cũ (`0 LLM calls`).
  3. **`BUG-08` (Medium — Còn lại phần tài liệu kiến trúc):** Các file [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md) và [tasks.md](../specs/021-vietnamese-onnx-retrieval-architecture/tasks.md) vẫn còn ghi thông tin cũ (`v0.3.7.5` / `multilingual-e5-small`), cần đồng bộ nốt sau khi đã xong `rfp-compliance-matrix.md`.

---

## 4. Vì sao bài học "1 lần bỏ qua Eval là sập hết" đúng tuyệt đối ở CKPA?

Chuỗi sự cố phát hiện trong đợt QA Audit ngày `2026-12-17` (`#108`) minh họa rõ vai trò sống còn của Lớp 8 trong việc chống **tín hiệu xanh giả (false green)**:

```mermaid
flowchart LR
    B4["BUG-04: Harness parse sai nhãn & mù CC-03 (Deferred Pre-G3)"] --> M1["Mẫu số Recall@5 sai + Layer B mù lỗi số liệu"]
    B5["BUG-05: OPS 02 cũ chạy 0 LLM calls (Đã vá fail-closed @ aa0d44e)"] --> M2["Báo cáo cũ tưởng p95 = 0.18s đã đạt — bắt buộc chạy lại live staging"]
    B1["BUG-01 + BUG-03: tokenizers==1.0.0 & lệch path model (Deferred Pre-G3)"] --> M3["Test ONNX gãy hoặc bị SKIP âm thầm"]
    M1 --> G3["Bắt buộc đóng xanh trước G3 Pilot"]
    M2 --> G3
    M3 --> G3
```

Nhờ đợt QA Audit độc lập và các bản vá hardening ngay sau đó (`aa0d44e` khóa fail-closed `OPS 02`, đối soát chuẩn `Errata v2.2 @ 3d9f7066`, dọn sạch `eval-out-*`), nhóm dự án đã tách bạch được:
- **Điều kiện chốt Gate G2:** Dựa trên bằng chứng độc lập `Errata v2.2` (`95.00%` / `95.31%` / `CC = 0`) và minh bạch rủi ro qua `Written Risk Acceptance`.
- **Điều kiện bắt buộc mở G3 Pilot:** Phải vá dứt điểm `BUG-04` (`harness.py`), `BUG-01`/`03` (`tokenizers` & ONNX test path) và có kết quả chạy `OPS 02` live staging (`answered > 0`, `live_llm_exercised = True`, `p95 <= 25s`).

---

## 5. Lộ trình Hành động Đề xuất (Theo Thứ tự Ưu tiên)

### P0 — Bắt buộc để chốt đóng Cổng G2 (Thủ tục & Bằng chứng Độc lập)
1. **Phát hành Addendum `Written Risk Acceptance` (`QEI-01`):** Bổ sung Addendum cho bản `v2.4` trong `REPO-PURCHASER` xác nhận `v0.3.7.8-g2-rc` chạy trên `Errata v2.2 @ 3d9f7066` và liệt kê rõ các mục defer (`BUG-01..08`).
2. **Hợp thức hóa gói bằng chứng sạch `Errata v2.2` (`QEI-02`):** `[S4]` đồng bộ `REPO-SEALED @ 3d9f7066`, xuất gói aggregate đã làm sạch (`95.00%` / `95.31%` / `CC = 0`) kèm `SHA256SUMS.txt` và `runtime_attestation`.
3. **Hoàn tất chấm độc lập & ký duyệt Gate G2:** Đóng `CKPA-107`/`108` (Reviewer #1/#2), `CKPA-110`/`111` (UAT), `CKPA-115`/`117` (`DEL 03`) và ký nghiệm thu `CKPA-119`. *(Lưu ý: vệ sinh 27 tệp `eval-out-*` trong Build repo đã hoàn tất).*

### P1 — Vá lỗi Hậu G2 & Chuẩn bị Vận hành G3 Pilot (Các mục Defer từ `#108`)
4. **Vá `BUG-04` tại [harness.py](../backend/src/modules/audit/evaluation/harness.py):** Sửa đủ `DEV-BUG-01..04` (ưu tiên `expected_action`, nhận diện `ANS 03` tiếng Việt, bổ sung alias `gold_critical_fields`, fallback `6_scopes.role`) và thêm unit test hợp đồng.
5. **Vá `BUG-01` & `BUG-03`:** Ghim `"tokenizers>=0.20,<0.24"` trong [pyproject.toml](../backend/pyproject.toml); chuẩn hóa đường dẫn `models_cache/` cho 2 test ONNX không còn bị `SKIP`; thêm cấu hình/hướng dẫn cho máy 8 GB RAM (`BUG-08`).
6. **Chạy lại Benchmark `OPS 02` trên Staging với LLM thật (`BUG-05` / `CKPA-99`):** Sử dụng script đã vá fail-closed (`aa0d44e`), bảo đảm `answered > 0`, `live_llm_exercised = True` và `p95 <= 25s` ở 5 CCU.
7. **Xử lý 5 lỗi Pre-G3 Frontend (`BUG-07` / `CKPA-93`) & cô lập Worker test (`BUG-02`):** Đóng `UX-BUG-01`, `UX-FIX-01/02`, `UX-POLISH-01/02` và cô lập fixture PostgreSQL cho `worker/tests/test_worker_pipeline_postgres.py`.
8. **Đồng bộ nốt tài liệu kiến trúc (`BUG-08`):** Cập nhật [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md) và [tasks.md](../specs/021-vietnamese-onnx-retrieval-architecture/tasks.md) sang Spec 021 *(đã xong [rfp-compliance-matrix.md](./rfp-compliance-matrix.md) ở `081f998`)*.

### P2 — Vận hành G4, Nâng cấp Lớp 7 & Chiến lược Huấn luyện / Fine-tune
9. **Diễn tập & Bàn giao G4 (`OPS 07` & `OPS 08` — mã nguồn đã hoàn thiện ở `39e5e95` & `0281934`):** Chạy diễn tập `ops07_backup_restore_replay.py --mode postgres` trên backup thật của staging, kiểm chứng gói ZIP `ops08_open_exit_export.py` bằng `verify_open_export_neutral.py`, và hoàn thiện hồ sơ bàn giao `DEL 04` (`CKPA-153..182`).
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

### 6.2. Công việc vá lỗi kỹ thuật Sau G2 / Pre-G3 (Các mục đã đồng ý Defer từ Issue `#108`)

| STT | Hạng mục (Mã lỗi) | Người phụ trách | Nội dung công việc cụ thể | Trạng thái | Kết quả yêu cầu (DoD) |
| :---: | :--- | :--- | :--- | :---: | :--- |
| **5** | **Vá 4 lỗi parser Eval Harness** (`BUG-04`: `DEV-BUG-01..04`) | `[S3]` Phạm Lương Yến Nhi *(hoặc `[S1]` hỗ trợ)* | Sửa [harness.py](../backend/src/modules/audit/evaluation/harness.py): ưu tiên `expected_action` trước `Expected_Behavior`, bắt nhãn làm rõ tiếng Việt (`ANS 03`), thêm alias `gold_critical_fields` (mở lại `CC-03`), fallback `role` trong `6_scopes`. | Defer Pre-G3 | `100%` ca có `gold_critical_fields` nạp được vào Layer B; phân loại đúng mẫu số `Recall@5` & role; có unit test hợp đồng PASS. |
| **6** | **Ghim trần `tokenizers` & chuẩn hóa path test ONNX** (`BUG-01`, `BUG-03`) | `[S5]` Nguyễn Ngọc Duy *(phối hợp `[S3]`)* | Ghim `"tokenizers>=0.20,<0.24"` trong [pyproject.toml](../backend/pyproject.toml); chuẩn hóa đường dẫn `models_cache/` cho fixture test ONNX; bổ sung hướng dẫn/env chạy máy 8 GB RAM (`BUG-08`). | Defer Pre-G3 | Cài mới từ `pyproject.toml` không gãy `tokenizers==1.0.0`; `backend pytest` đạt `0 FAIL`, `0 SKIP` giả cho 2 test ONNX thật. |
| **7** | **Chạy lại Benchmark `OPS 02` với LLM thật** (`BUG-05` / `CKPA-99`) | `[S5]` Nguyễn Ngọc Duy *(chạy)*; `[S4]` Phạm Quý Hải *(chứng kiến)* | Chạy lại tải 5 CCU × 100 request nối với nhà cung cấp LLM thật bằng script đã khóa fail-closed (`aa0d44e`), bảo đảm có tỷ lệ câu trả lời thật (`answered > 0`, `layer4_llm_ms > 0`). | **Đã vá script (`aa0d44e`) / Chờ chạy Live** | Báo cáo `CKPA-99` mới chứng minh `p95 <= 25s` ở 5 CCU với `live_llm_exercised = True`, `LLM Calls > 0` và `answered > 0`. |
| **8** | **Vá 5 lỗi UX Pre-G3 & Cô lập Worker test** (`BUG-07` / `CKPA-93`, `BUG-02`) | `[S3]` Phạm Lương Yến Nhi *(FE Workspace + repair cap)*; `[S2]` Trần Quốc Hưng *(Worker PG isolation)* | Xử lý `UX-BUG-01`, `UX-FIX-01/02`, `UX-POLISH-01/02` trên Workspace; cô lập dữ liệu `import_batches` trong `worker/tests/test_worker_pipeline_postgres.py`. | Defer Pre-G3 | 5/5 lỗi Pre-G3 từ `CKPA-93` đóng xanh; chạy tuần tự Backend pytest -> Worker pytest trên cùng PostgreSQL PASS `45/45`. |
| **9** | **Đồng bộ tài liệu kiến trúc & Spec 021** (`BUG-08`) | `[S1]` Hoàng Tiến | Cập nhật [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md) sang Spec 021 (`Vietnamese_Embedding` INT8) và tick hoàn thành [tasks.md](../specs/021-vietnamese-onnx-retrieval-architecture/tasks.md). | **Đang làm (đã xong `rfp-compliance-matrix.md` @ `081f998`)** | `0` tài liệu active còn ghi nhầm `v0.3.7.5` / `multilingual-e5-small`; kiểm tra broken-link PASS. |

---

## 7. Nhật ký Cập nhật Tài liệu & Đối soát Tiến độ Mã nguồn (Document Changelog)

| Phiên bản | Ngày | Mốc mã nguồn / Nguồn đối chiếu | Nội dung cập nhật chính |
| :---: | :---: | :--- | :--- |
| **`v1.0`** | `2026-12-17` | `commit 530f886` (`v0.3.7.8-g2-rc`, Spec 020 & 021) + Issue `#108` | Lập báo cáo đánh giá kiến trúc 8 lớp ban đầu (Mục 1–5), phản ánh kết quả QA Audit (`BUG-01..09`) và chiến lược Fine-tune sau Pilot. |
| **`v1.1`** | `2026-12-17` | `REPO-SEALED @ 3d9f7066` (`Errata v2.2`) + Jira `CKPA-183` (Comment `10664`) | Bổ sung Mục 6 (bảng phân công chốt Gate G2 theo quy tắc SoD và tách danh sách lỗi defer sang Hậu G2 / Pre-G3). |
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
