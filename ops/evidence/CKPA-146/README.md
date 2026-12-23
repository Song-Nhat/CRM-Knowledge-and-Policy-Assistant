# CKPA-146 — Khóa Sổ Telemetry 20 Phiên (`ANS 04` & `OPS 08`, Phiên `P19`)

- **Trạng thái hiện tại:** **`TOOLING_READY_LOCAL_VERIFIED — AWAITING_P19_LIVE_LOCK`** *(Chờ cửa sổ Phiên `P19`: `00:00–12:00 27/12/2026 UTC+7`; tuyệt đối tuân thủ **No-Mock**, không giả lập số liệu live trước giờ khóa sổ).*
- **Mã Jira:** `CKPA-146` (`Sprint 9`, Phiên `P19`, hạn chốt `12:00 27/12/2026 UTC+7`)
- **Phụ trách:** `[S3]` Phạm Lương Yến Nhi (Nhóm `N4` cùng `[P2]` Trương Đình Hữu Tài)
- **Tiêu chí RFP & Gate:** `G3-AC03`, `G3-AC05` (Mandatory `M`), RFP Mục 2 (*caps*), `ANS 04`, `OPS 08`, Mục 12 (*all attempts/failures/holds/retries — successful answers alone are not a pricing denominator*).

---

## 1. Phạm Vi & Công Cụ Đã Hoàn Thiện (`verify_ckpa146_p19_telemetry.py`)

Script read-only `backend/scripts/verify_ckpa146_p19_telemetry.py` (không sửa code ứng dụng trong Code Freeze G3) thực hiện đồng thời:

1. **Kiểm chứng `ANS 04` (`0%` sai lệch số học trên Deterministic Critical Fields):**
   - Đối chiếu 1-1 toàn bộ `package_payload.critical_fields` trong `answer_packages` với bảng chuẩn `critical_fields` (`value` theo `Decimal` / `_normalize_numeric_token`, `operator`, `unit`, `currency`, `approval_role`, `time_limit`, `exception_condition`).
   - Chạy lại `ValidationService.verify_critical_fields_integrity(...)` trên `guidance_text` của các gói `answered` / `answered_with_conditions`.
   - Fail-closed ngay nếu phát hiện bất kỳ sai lệch số học hoặc metadata nào (`mismatch_rate_percent > 0`).
2. **Tổng hợp & Khóa trần `OPS 08` (tính đủ Hold, Failure, Retry & Tokens):**
   - Trích xuất `GET /api/v1/audit/cost-meter` và đối soát 1-1 với `usage_cost_meters`, `answer_packages`, `audit_logs`:
     - `total_packages <= 1.000` (tính đủ cả `hold`, `hold_and_refer`, `stale`, `refused_out_of_scope` và `is_error = true`).
     - `total_llm_calls <= 2.000` và `max_calls_per_package <= 2`.
     - `max_input_tokens <= 6.000` (gồm instructions), `max_output_tokens <= 900`, `0%` silent truncation (`evaluate_token_budget` + kiểm tra trạng thái gói đã trả lời).
     - Thống kê chi tiết `distinct_task_id`, `tasks_with_retries`, `retry_attempts_count`, `repair_attempted_count`, `repair_succeeded_count`, phân bổ trạng thái gói và tổng chi phí ước tính (`VND`).

---

## 2. Lệnh Chạy Khóa Sổ Live Tại Phiên `P19` (`27/12/2026`)

Trên máy có quyền read-only tới Live VM / PostgreSQL Pilot (sau khi kết thúc lưu lượng Đợt 3 trước `12:00 27/12`):

```bash
python backend/scripts/verify_ckpa146_p19_telemetry.py \
  --mode http \
  --month-key 2026-12 \
  --base-url "$CKPA_BASE_URL" \
  --token "$CKPA_API_TOKEN" \
  --db-url "$CKPA_READONLY_DB_URL" \
  --window-start-vn "2026-12-19T06:30:00+07:00" \
  --window-end-vn "2026-12-27T12:00:00+07:00" \
  --require-non-empty \
  --json-out ops/evidence/CKPA-146/ckpa146-p19-live-telemetry.json \
  --md-out ops/evidence/CKPA-146/ckpa146-p19-live-telemetry.md \
  --csv-out ops/evidence/CKPA-146/ckpa146-p19-live-breakdown.csv \
  --sha-out ops/evidence/CKPA-146/SHA256SUMS.txt
```

---

## 3. Tệp Trong Thư Mục Hiện Tại (Local Verification Baseline)

- `ckpa146-local-verification.json`, `ckpa146-local-verification.md`, `ckpa146-local-breakdown.csv`: Kết quả kiểm chứng cục bộ trên SQLite in-memory (`mode=local`) xác nhận công cụ `ANS 04` & `OPS 08` hoạt động chính xác (`ALL_PASSED`).
- `p19-runbook-checklist.csv`: Bảng kiểm thao tác tại Phiên `P19` (`27/12/2026`).
- `SHA256SUMS.txt`: Bảng băm SHA-256 (LF, no-BOM) cho toàn bộ tệp trong gói hiện tại.
