# CKPA-146 — Báo Cáo Khóa Sổ Telemetry 20 Phiên (`ANS 04` & `OPS 08`)

- **Mã Jira:** `CKPA-146` | **Gate:** `G3-AC03`, `G3-AC05` (Mandatory `M`)
- **Phạm vi thực thi:** `local_inmemory_sqlite_verification` | **Tháng đối soát:** `2026-12`
- **Thời điểm thu thập (`Asia/Ho_Chi_Minh`):** `2026-12-23T18:27:24.638368+07:00`
- **Kết luận tổng thể:** **`PASS`** (2/2 checks đạt)

## 1. Bảng Tổng Hợp Kiểm Chứng (`ANS 04` & `OPS 08`)

| Check ID | Tiêu chí RFP / DoD | Kết quả | Chi tiết đo được |
| :--- | :--- | :---: | :--- |
| `ans04_deterministic_critical_fields` | ANS 04 (0% arithmetic/metadata drift on deterministic critical fields) | **PASS** | audited_packages=3, fields_checked=3, arithmetic_mismatches=0, metadata_mismatches=0, guidance_errors=0, mismatch_rate_percent=0.0 |
| `ops08_20_session_cost_meter_and_caps` | OPS 08 / Mục 2 & Mục 12 (<=1,000 pkgs incl. holds/failures, <=2,000 calls, <=2 calls/pkg, <=6,000 in / <=900 out incl. instructions, 0% silent truncation) | **PASS** | month=2026-12, packages=3/1000 (holds=2, errors=1, distinct_tasks=2, retries=1, repairs=1), calls=4/2000 (max_per_pkg=2/2), max_tokens=5850/6000 in, 840/900 out, silent_truncation=0 |

## 2. Kiểm Chứng Deterministic Critical Fields (`ANS 04`)

- Tổng số gói `AnswerPackage` đã kiểm toán: **`3`** (có critical fields: `2`)
- Tổng số `CriticalFieldItem` đã đối chiếu 1-1 với bảng `critical_fields`: **`3`**
- Sai lệch số học (`arithmetic_mismatch_count`): **`0`**
- Sai lệch thuộc tính/metadata (`metadata_mismatch_count`): **`0`**
- Lỗi toàn vẹn trên `guidance_text` (`guidance_integrity_error_count`): **`0`**
- **Tỷ lệ sai lệch số học (`ANS 04`):** **`0.0%`**

## 3. Thống Kê Toàn Bộ Nỗ Lực & Chi Phí `OPS 08` (Bao Gồm Hold, Failure, Retry)

| Chỉ số `OPS 08` / RFP Mục 2 & Mục 12 | Giá trị | Ngưỡng trần | Trạng thái |
| :--- | :---: | :---: | :---: |
| Tổng Packages (gồm Hold & Failure) | `3` | `<= 1000` | PASS |
| Tổng LLM Calls | `4` | `<= 2000` | PASS |
| Max Calls / Pkg (TB `1.3333`) | `2` | `<= 2` | PASS |
| Max Input Tokens (gồm instructions) | `5850` | `<= 6000` | PASS |
| Max Output Tokens | `840` | `<= 900` | PASS |
| Cắt ngắn âm thầm (`silent_truncation`) | `0` | `0` | PASS |

- **Hold (`is_hold`):** `2` | **Failure (`is_error`):** `1`
- **Distinct `task_id`:** `2` | **Tasks có Retry/Follow-up:** `1` (tổng lượt phát sinh thêm: `1`)
- **Auto-repair (`AuditLog`):** attempted `1`, succeeded `1`
- **Tổng Tokens:** `11950` in / `1050` out | **Chi phí ước tính:** `62.6 VND`
- **Phân bổ trạng thái gói:** `{"answered_with_conditions": 1, "hold": 2}`
