# BÁO CÁO & SWARMING LOG — CKPA-105 (UX Trích dẫn & Tối ưu Độ trễ Workspace)

- **Mã Jira:** `CKPA-105` | **Giai đoạn:** `G2` | **Acceptance Criteria:** `G2-AC01`, `G2-AC03`
- **Truy vết RFP:** `WP 04`, `ANS 03`, `OPS 02`, `VN 01`
- **Git Branch:** `feat/CKPA-105-swarm-workspace-latency-ux` (tạo từ `develop`)
- **Assignee:** `[S3]` Yến Nhi – Retrieval and Application Engineer
- **Collaborators:** `[S5]` Ngọc Duy, `[P4]` Trà My | **PR Review bắt buộc:** `[S1]` + `[S2]` (*không có `[S4]`*)
- **Ngày ghi nhận:** `2026-12-03` (giờ `Asia/Ho_Chi_Minh`)

> **Xác nhận hàng rào Chinese Wall:** Task `CKPA-105` **TUYỆT ĐỐI KHÔNG đọc, mở, sử dụng hay suy luận từ 100 ca Sealed** (hoặc `80 Challenges`). Toàn bộ kiểm thử và benchmark chỉ dùng dữ liệu được phép (`data/eval/60_dev_tasks_nonleaking_clean_pii.csv` với `Partition == DEV`, `data/g1/full/Policy_Corpus_G1_Full.csv`, `Critical_Fields_G1_Full.csv`, và dữ liệu tổng hợp trong unit test).

---

## 1. Phân loại Góp ý UX & Vấn đề Xác minh (Bước 1)

### 1.1 Tình trạng đầu vào từ SUB03 (40 ca Validation)
- **Danh sách góp ý UX chính thức từ 40 ca Validation SUB03 (`CKPA-93` / `[P4]` Trà My):** **`CẦN XÁC NHẬN`** — chưa có file feedback của `CKPA-93` hoặc tập `val_40` trong repository ứng dụng chính (`main-app-repo`). Không tự tạo góp ý giả.

### 1.2 Bảng phân loại các vấn đề UX / Citation / Latency xác minh trực tiếp trong mã nguồn

| ID | Vấn đề xác minh trong code | Nguyên nhân gốc | Thay đổi đã thực hiện | Ưu tiên | Chạm kiểm soát? |
|---|---|---|---|---|---|
| `UX-01` | Khi `uncertainty_note` là `null` ở trạng thái `HOLD` / `STALE` / `REFUSED_OUT_OF_SCOPE`, UI hiển thị `"Thấp — đã đối soát nguồn hiệu lực..."` | `AnswerPackageRenderer.tsx` fallback cứng một chuỗi cho mọi trạng thái | Thêm `resolveDefaultConfidenceNote(pkg)` phân biệt rõ `HOLD`, `STALE`, `REFUSED`, `ANSWERED_WITH_CONDITIONS`, `ANSWERED` | Cao (`G2-AC01`) | **Không** (Chỉ UX/hiển thị) |
| `UX-02` | Khi `citations` rỗng, UI chỉ hiển thị `"Chưa có trích dẫn được xác minh."`, chưa rõ trạng thái không tìm thấy căn cứ / bị thu hồi | `Part4Citations` không đọc `pkg.status` | Thêm `getEmptyCitationMessage(status)` thông báo rõ trường hợp `HOLD` (không tạo trích dẫn/link giả), `STALE`, `REFUSED` | Cao (`G2-AC01`) | **Không** (Chỉ UX/hiển thị) |
| `UX-03` | Mở Evidence Viewer từ câu trả lời lịch sử bị thiếu cờ `allow_historical=true` | `CitationCard` chỉ truyền `?passage_id=...` dù `evidence/page.tsx` hỗ trợ `allow_historical=true` | Bổ sung `&allow_historical=true` vào link khi `pkg.is_historical === true` | Cao (`G2-AC01`) | **Không** (Chỉ UX/hiển thị) |
| `UX-04` | Trộn nhãn tiếng Anh (`Snapshot Age`, `Missing Facts`, `Referral Route`, `Uncertainty`, `policy_owner`) và thiếu tách nhãn rõ `Diễn giải của AI` vs `Trích dẫn nguyên văn` | Bản `CKPA-91` giữ nguyên một số khóa/nhãn kỹ thuật | Việt hóa tự nhiên nhãn hiển thị, map `formatReferralTarget`, gắn tiêu đề rõ `Nội dung giải thích của AI` và `Trích dẫn nguyên văn từ nguồn` | Trung bình (`VN 01`) | **Không** (Chỉ UX/hiển thị) |
| `UX-05` | Đếm từ tiếng Việt chưa chuẩn hóa Unicode NFC; chưa có helper cắt/kiểm tra đoạn 100–250 từ theo ranh giới câu/đoạn giữ nguyên văn | `count_vietnamese_words` dùng `.split()` thô; thiếu module xử lý biên `<100` / `>250` / bảng / danh sách | Thêm `backend/src/modules/answer/citation_ux.py` (NFC, `extract_citation_excerpt`, `assess_guidance_length`, `trim_guidance_at_sentence_boundary`), đồng bộ `.normalize("NFC")` ở Frontend | Cao (`G2-AC01`, `VN 01`) | **Không** (Helper hiển thị; không sửa `ValidationService`) |
| `UX-06` | Trang `/chat` chưa báo thời gian xử lý; nhập liệu ô câu hỏi gây re-render toàn bộ cây `AnswerPackageRenderer` | Thiếu đo `performance.now()` và thiếu `React.memo` / `useCallback` | Thêm badge `Thời gian xử lý: X.XXs (ngưỡng OPS 02 ≤ 25s)` và bọc `React.memo` + `useCallback` | Trung bình (`G2-AC03`) | **Không** (Chỉ UX/render) |
| `LAT-01` | Chưa có số liệu tách stage time (`Layer 1..5`); `load_system_prompt()` đọc đĩa mỗi request; `ZoneInfo` khởi tạo lặp | Thiếu instrumentation và chưa cache prompt/tzdata | Thêm `PipelineStageTimings`, cache `load_system_prompt()` theo `(path, mtime_ns, size)`, `@lru_cache` cho `ZoneInfo` | Cao (`G2-AC03`, `OPS 02`) | **Không** (Telemetry & cache đọc file tĩnh) |
| `LAT-02` | `AuditService.summarize_month_usage` chạy 3 query SQL riêng lẻ khi kiểm tra quota | Chạy 3 `SELECT` nối tiếp (`total`, `holds`, `errors`) | Gộp thành 1 `SELECT` duy nhất bằng `func.sum(case(...))`, giữ nguyên kết quả | Trung bình (`OPS 02`) | **CÓ** (Chạm module `audit` — cần `[S1]+[S2]` review) |
| `LAT-03` | Chưa có retrieval cache có phân tách quyền (`SEC 01`) và xóa ngay khi thu hồi (`KNW 04`) | `RetrievalService` chưa nối `CachePurgePort` | Thêm `PermissionScopedRetrievalCache` (key theo `user_id` + `allowed_audiences` + `roles` + query/scope/date/versions; triển khai `purge_policy_caches`) và `search_prefiltered_candidates`; Layer 5 vẫn re-fetch DB bắt buộc | Cao (`G2-AC03`, `KNW 04`) | **CÓ** (Chạm module `retrieval` — cần `[S1]+[S2]` review) |

---

## 2. Quy chuẩn Xử lý Trích dẫn Tiếng Việt 100–250 từ (Bước 2)

Triển khai tại `backend/src/modules/answer/citation_ux.py`:
- **Phạm vi áp dụng theo hợp đồng repo (`CKPA-91`, `docs/01-overview.md`, `ANS 03`):**
  - Mục tiêu `100–250` từ tiếng Việt áp dụng cho **phần diễn giải của AI (`guidance_text`)**, đếm theo từ phân tách bằng khoảng trắng sau chuẩn hóa **Unicode NFC** (`count_vietnamese_words`), và loại bỏ ký tự ẩn zero-width (`\u200b`, `\u200c`, `\u200d`, `\ufeff`).
  - Các đoạn trích dẫn nguyên văn (`verbatim_quotes`, `CitationCard.quoted_text`) phải là **chuỗi con nguyên văn chính xác** từ `passage.content` để đảm bảo kiểm chứng Layer 5 (`ValidationService.verify_citations_and_state`) không bị phá vỡ.
- **Quy tắc xử lý trường hợp biên của `extract_citation_excerpt`:**
  1. **Nguồn ngắn (`< 100` từ):** Trả về toàn bộ đoạn nguồn (`status = "short_source"`), tuyệt đối **không bịa thêm chữ**.
  2. **Nguồn đạt chuẩn (`100–250` từ):** Giữ nguyên toàn bộ (`status = "in_range"`).
  3. **Nguồn dài (`> 250` từ) hoặc nhiều đoạn:** Cắt tại ranh giới đoạn văn (`\n\n`) hoặc ranh giới câu (`.`, `!`, `?`, `…`), tránh cắt nhầm số thập phân (`10.5%`), số điều khoản (`Điều 2.1`) hay giữa câu (`status = "truncated_at_boundary"`), luôn bảo toàn thuộc tính `raw_excerpt in passage_content`.
  4. **Bảng Markdown / Danh sách nhiều dòng:** Nếu khối bảng (`|...|`) hoặc danh sách là một khối cấu trúc vượt 250 từ, giữ nguyên khối thay vì cắt giữa hàng bảng (`status = "single_block_over_limit"`).
  5. **Cắt `guidance_text` (`trim_guidance_at_sentence_boundary`):** Chỉ cắt ở ranh giới câu khi tất cả `protected_tokens` (giá trị trường trọng yếu) vẫn còn nguyên vẹn; nếu cắt làm mất số liệu trọng yếu thì giữ nguyên, không cắt cụt ngầm.

---

## 3. Đo lường & Tối ưu Độ trễ `OPS 02` (Bước 3)

### 3.1 Điều kiện đo & Nguồn số liệu thật
- **Số liệu OPS 02 trên môi trường staging + LLM provider thực tế (`CKPA-99` / `[S5]` Ngọc Duy):** **`CẦN XÁC NHẬN`** (`answer/router.py` hiện vẫn đang nối `build_guarded_response` và `RetrievalService.search_hybrid` vẫn giữ scaffold `# TODO(G1)` chờ nối `pgvector`/LLM adapter thực tế).
- **Lệnh benchmark đã chạy tại local (`5` concurrent workers × `20` requests = `100` requests/round × `3` rounds = `300` requests/chế độ)** trên dữ liệu non-Sealed `DEV_60` + corpus G1 (`96` passages, `40` critical fields), dùng `AnswerOrchestratorService.execute_pipeline_with_timings` + SQLite in-memory + `_LocalBenchmarkLLM` (`0 ms` network delay để cô lập độ trễ tầng ứng dụng/retrieval/gate/DB):

```powershell
Set-Location backend
$env:PYTHONPATH="."; $env:APP_ENV="test"
..\.venv\Scripts\python.exe scripts/benchmark_ops02.py --mode local-pipeline --rounds 3 --concurrency 5 --requests-per-user 20
```

### 3.2 Kết quả đo thực tế (Tầng Ứng dụng + Retrieval/Gate/Validation/DB cục bộ)

| Cấu hình đo (3 rounds × 100 reqs @ 5 VUs) | `p50` mean (ms) | `p95` mean (ms) | `p95` stddev (ms) | `holds` / `errors` | Tầng chiếm thời gian lớn nhất |
|---|---:|---:|---:|---|---|
| Local Pipeline — **Không** Retrieval Cache (0% hit) | `3.243 ms` | `4.583 ms` | `0.212 ms` | `0` / `0` | `layer5_persist_audit_ms` (`1.532–1.674 ms`) |
| Local Pipeline — **Có** Permission-Scoped Cache (0% hit vì 60 query / 5 user tách key) | `3.504 ms` | `6.604 ms` | `2.836 ms` | `0` / `0` | `layer5_persist_audit_ms` (`1.671–2.215 ms`) |
| `layer4_llm_ms` (LLM thực tế ngoài mạng) | `CẦN XÁC NHẬN` | `CẦN XÁC NHẬN` | `CẦN XÁC NHẬN` | `CẦN XÁC NHẬN` | Dùng `--mode live-http --base-url ...` trên staging |

- **Phân tích trung thực từ số liệu đo:**
  - Tổng độ trễ tầng ứng dụng cục bộ (Policy Gate + Retrieval prefilter/RRF + Prompt Build + Validation + SQLite Persist/Audit) ở `p95` chỉ là **`4.583–6.604 ms`** (`~0.005s`), nằm rất xa dưới ngưỡng **`25,000 ms` (`25s`)** của `OPS 02`.
  - Trên corpus nhỏ 96 đoạn trong RAM với workload 100% cache-miss (`0% hit rate`), chi phí hash key cache khiến `layer3_retrieval_ms` tăng nhẹ ~`0.06–0.24 ms` (`0.40 ms` → `0.46–0.64 ms`). Trên môi trường PostgreSQL + `pgvector` thật, cache theo `user_id + audience` sẽ phát huy tác dụng khi các câu hỏi lặp lại giúp tránh round-trip DB/embedding.
  - Phần chiếm thời gian lớn nhất ở tầng ứng dụng là **`layer5_persist_audit_ms`** (~45% tổng thời gian cục bộ) và **`layer1_guard_quota_ms`** (~22%, đã giảm từ 3 query SQL xuống 1 query trong `AuditService.summarize_month_usage`).
  - **Không đánh đổi kiểm soát:** Layer 5 (`fetch_authoritative_passages` + `verify_final_delivery`) luôn chạy lại đối với mọi gói trả lời ngay cả khi Layer 3 trúng cache.

---

## 4. Nhật ký Swarming Log

| Thời gian (VN) | Vấn đề | Phân tích | Hành động | Kết quả | Người phối hợp |
|---|---|---|---|---|---|
| 2026-12-01 04:02 | Khởi tạo nhánh & kiểm tra đầu vào `CKPA-105` | Chưa có nhánh `feat/CKPA-105-swarm-workspace-latency-ux`, chưa có file feedback `CKPA-93` và số liệu `OPS 02` (`CKPA-99`) trong repo | Tạo nhánh từ `develop`, khảo sát luồng end-to-end, xác nhận không chạm `100 Sealed` | Đã chốt baseline & phân loại vấn đề thực tế trong code | `[S3]` Yến Nhi |
| 2026-12-03 21:08 | Chuẩn hóa NFC, biên trích dẫn 100–250 từ & UX `HOLD`/lịch sử | `AnswerPackageRenderer` báo sai `"Mức độ chắc chắn: Thấp..."` khi `HOLD`, thiếu `allow_historical=true` ở link Evidence, thiếu `NFC` và helper xử lý biên trích dẫn | Viết `citation_ux.py`, cập nhật `AnswerPackageRenderer.tsx`, `chat/page.tsx`, `evidence/page.tsx` | Hoàn tất UI/UX + thêm `React.memo` & badge thời gian xử lý | `[S3]` Yến Nhi *(chờ `[P4]` Trà My xác nhận 40 ca Val)* |
| 2026-12-03 21:13 | Đo stage time & tối ưu không đánh đổi an toàn | `load_system_prompt` đọc đĩa mỗi lần; `AuditService.summarize_month_usage` chạy 3 SQL query; thiếu retrieval cache có `CachePurgePort` | Thêm `PipelineStageTimings`, prompt/tz cache, gộp `summarize_month_usage` thành 1 SQL, thêm `PermissionScopedRetrievalCache` | Tối ưu xong & bảo toàn 100% `SEC 01` + `KNW 04` (`Worked Case 9`) | `[S3]` Yến Nhi *(chờ `[S1]+[S2]` review & `[S5]` đo staging)* |
| 2026-12-03 21:22 | Phát hiện mismatch `scope_filter` trong `prefilter_passages` | `AnswerQueryRequest.scope` mặc định 6 chiều (`customer_category:all...`) không khớp chuỗi `customer_group:b2b` / scope rút gọn khi kiểm tra substring | Giữ nguyên `prefilter_passages` (tránh tự ý đổi logic kiểm soát), ghi nhận rủi ro để `[S1]+[S2]` duyệt | Chưa đổi `prefilter_passages`; đã báo cáo rõ trong Risks | `[S1]` + `[S2]` (`CẦN XÁC NHẬN`) |

---

## 5. Trạng thái Kiểm thử & Việc còn tồn đọng

- **Backend Lint & Type-check:**
  - `python -m ruff check .`: **PASS** (`All checks passed!`)
  - `python -m mypy src`: **PASS** (`Success: no issues found in 81 source files`)
  - `python -m ruff check worker` & `compileall worker/src`: **PASS**
  - `check-csv` (21 & 23 cột UTF-8): **PASS**
- **Tests mục tiêu (`CKPA-105` + `CKPA-91` + Architecture Contracts + Retrieval RBAC):** **32 passed** (`test_ckpa105_citation_ux_and_cache.py`, `test_ckpa91_answer_package.py`, `test_architecture_contracts.py`, `test_retrieval_rbac_and_7states.py`), Worker `test_scheduled_activation.py`: **4 passed**.
- **Full Backend Pytest (chạy đủ 361 tests theo 2 đợt Batch A + Batch B với `APP_ENV=test`):**
  - Batch A (`test_ckpa91*`, `test_ckpa92*`, `test_ckpa94*`, `test_ckpa105*`, `tests/ops/`): **`127 passed`** (`524.84s`).
  - Batch B (14 module còn lại của `backend/tests/`): **`233 passed, 1 skipped`** (`955.42s`; 1 ca skip là test phụ thuộc PostgreSQL khi chạy local không có Postgres).
  - Tổng hợp toàn bộ `backend/tests/`: **`360 passed, 1 skipped, 0 failed`**.
- **Frontend `npm run lint` / `npm run build`:** **`CẦN XÁC NHẬN`** trên môi trường có Node.js/CI (máy local hiện không cài `node`/`npm` và `docker` trong PATH).
- **Việc còn tồn đọng / Cần xác nhận:**
  1. Nhận danh sách feedback thực tế từ `40 ca Validation SUB03` (`[P4]` Trà My — `CKPA-93`) để đối chiếu bổ sung nếu có ca phát sinh ngoài 6 mục UX đã xử lý.
  2. Chạy `python scripts/benchmark_ops02.py --mode live-http --base-url <STAGING_URL>` khi môi trường staging nối DB `pgvector` + LLM thật sẵn sàng (`[S5]` Ngọc Duy — `CKPA-99`).
  3. `[S1] + [S2]` review riêng phần chạm kiểm soát (`backend/src/modules/audit/service.py`, `backend/src/modules/retrieval/cache.py`, `backend/src/modules/retrieval/service.py`) và quyết định hướng chuẩn hóa so khớp `scope_filter` 6 chiều (`customer_group` vs `customer_category`) trong `prefilter_passages`.
