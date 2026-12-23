# Biên bản Đóng băng Release Candidate `v0.3.0-g2-rc` (`CKPA-101`)

- **Jira Ticket:** `CKPA-101` — `[G2][DEL02] Đóng băng v0.3.0-g2-rc cho S4 độc lập`
- **Release Tag:** `v0.3.0-g2-rc` (immutable annotated tag trên nhánh `develop`)
- **Nhánh biên bản:** `docs/CKPA-101-freeze-v030-g2-rc-release`
- **Tiêu chí G2 / RFP:** `G2-AC01..G2-AC03` | `WP 04, WP 05, DEL 02, Mục 8, Mục 9 (G2), SEC 01–08, OPS 01–08`
- **Người thực hiện:** `[S1]` Hoàng Tiến (Named Lead)
- **Phối hợp:** `[S2]` Quốc Hưng, `[S3]` Yến Nhi, `[S5]` Ngọc Duy
- **Đơn vị tiếp nhận kiểm định độc lập:** `[S4]` Quý Hải (`100 Sealed` + `80 Challenges`) & `[S5]` Ngọc Duy (Benchmark `OPS 02`)
- **Ngày đóng băng:** `2026-12-01` (`Asia/Ho_Chi_Minh`)

---

## 1. Phạm vi Hợp nhất trước Đóng băng (`develop`)

Toàn bộ các PR đã được duyệt của đội Build (`S1`, `S2`, `S3`, `S5` — **0% sự tham gia duyệt/sửa của `S4`**) đã hợp nhất sạch vào `develop` (0 PR mở, 0 Issue mở):

| Hạng mục / PR | Ticket / Issue | Nội dung trọng tâm đã hợp nhất |
|---|---|---|
| Core Build GĐ1 (`CKPA-91`, `CKPA-92`, `CKPA-94`, `CKPA-98`) | `G2-AC01..02` | Workspace tiếng Việt 7 phần, Policy Lifecycle `7+2`, `KNW 04` Change Impact & `KNW 07` 5 nhãn phản hồi, `OPS 05` Emergency Disable `<5s` & Manual Fallback. |
| **PR #49** (`b661633`) | `CKPA-97` | Anti-Injection (`ANS 08 / SC-06`) + Final Non-Streaming Gate (`SEC 05 / SC-09`) + 68 test bảo mật. |
| **PR #50** (`109fc11`) | `CKPA-101` / `#48` | Vá `SourceConflict` đa tài liệu (`DOC-001..011:VER-001`) khi nạp `Critical_Fields_G1_Full.csv` & lưu `AnswerPackageRecord`. |
| **PR #51** (`cdf354e`) | `CKPA-101` / `#48` | Đấu nối `POST /api/v1/answer` (`/follow-up`, `/regenerate`) qua `execute_pipeline`, DB-backed pre-filtered `search_hybrid`, tự động lưu `AnswerCitationRecord` (`document_version_id` + `policy_version_id`) và cập nhật kiến trúc [docs/02-architecture.md](../../02-architecture.md). |
| Hotfix PostgreSQL FK (`077825d`, `ea98254`) | `CKPA-101` | Đảm bảo thứ tự `flush()` bảng cha trước bảng con (`policies`/`policy_versions` -> `critical_fields`, `answer_packages` -> `answer_citations`) trên PostgreSQL thật. |

---

## 2. Kết quả Kiểm chứng Toàn diện Trước Gắn Tag

### 2.1 Kiểm thử Tự động Backend (`backend/`)
- **`ruff check src tests`:** `All checks passed!` (0 lỗi)
- **`mypy src`:** `Success: no issues found in 80 source files` (0 lỗi)
- **`pytest -p no:faker -q`:** **`422 passed, 1 skipped, 0 failed`** (`17.36s`)

### 2.2 Xác minh HTTP Live trên PostgreSQL + Redis + Bộ CSV G1 Chuẩn (No-Mock)
- **Import `Policy_Corpus_G1_Full.csv` (`full_snapshot`):** `93` accepted/imported, `3` quarantined (`DAT 08` thiếu phụ lục), `0` rejected.
- **Import `Critical_Fields_G1_Full.csv` (`full_snapshot`):** `40/40` accepted/imported (`0` `SourceConflict`, `0` lỗi FK PostgreSQL).
- **Luồng E2E `KNW 04` (`CKPA-95` — đã đính kèm bằng chứng JSON & ảnh chụp):**
  1. `POST /api/v1/answer` (`p4-tra-my`, role `reader`) → HTTP `200`, `answer_id: ANS-F68594DFA4`, tự động lưu **8 citations** (`DOC-001:VER-001`) và **8 critical fields** (`PV-001`: `CF-001..004, CF-011..014`).
  2. `POST /api/v1/admin/policies/PV-001/withdraw` (`p2-huu-tai`, role `policy_owner`) → HTTP `200`, **`stale_answers_marked: 1`**, `cache_purge_deadline_seconds: 300`, `change_impact_report_id: IMP-949A6B8C6F554098`.
  3. `POST /api/v1/validation/verify` (`p4-tra-my`, `answer_id: ANS-F68594DFA4`) → HTTP `200`, **`is_valid: false`, `stale: true`**, `active_view_refresh_interval_seconds: 60`.

---

## 3. Quy tắc Đóng băng & Cách ly Kiểm định Độc lập (`Chinese Wall` — RFP Mục 8)

1. **Bất biến mã nguồn:** Tag `v0.3.0-g2-rc` là bản duy nhất được triển khai lên môi trường đánh giá độc lập. Đội Build (`S1`, `S2`, `S3`, `S5`) **khóa quyền ghi** trên môi trường đánh giá trong suốt thời gian `[S4]` Quý Hải chạy `100 Sealed` (`ckpa-dev-val-eval/sealed-eval-repo @ 33180db`) và `80 Challenges`.
2. **Quy tắc tái kiểm thử bắt buộc:** Nếu phát sinh sửa lỗi mã nguồn/prompt/selector sau khi `[S4]` bắt đầu chạy, phải phát hành tag RC mới và chạy lại toàn bộ bộ kiểm thử theo RFP Mục 8 & `SEC 08`.
3. **Cách ly môi trường (`SEC 06` & `SEC 04`):** `APP_ENV` tách biệt 100% với Production (`verify_sec06_test_prod_isolation()` chạy lúc khởi động); `ENABLE_O1_CONTEXT_IMPORT = False`, `ENABLE_ANSWER_STREAMING = False`, `LLM_ALLOW_TRAINING = False`, `LLM_ZERO_DATA_RETENTION = True`.

---

## 4. Xác nhận Bàn giao
- **Sẵn sàng cho `[S4]` Quý Hải:** Chạy đánh giá độc lập `100 Sealed` + `80 Challenges` trên tag `v0.3.0-g2-rc`.
- **Sẵn sàng cho `[S5]` Ngọc Duy:** Chạy benchmark hiệu năng `OPS 02` (`p95 <= 25s` ở `5` concurrent users / `100` requests) trên tag `v0.3.0-g2-rc`.
