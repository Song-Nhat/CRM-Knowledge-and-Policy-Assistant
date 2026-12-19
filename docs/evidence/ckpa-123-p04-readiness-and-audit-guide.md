# Bằng chứng Chuẩn bị & Hướng dẫn Chạy Kiểm toán CKPA-123 (`[G3][S7][P04]`)

- **Jira:** `CKPA-123` | **Gate / Phạm vi:** `G3-AC02`, `G3-AC05`, `M` (Mandatory Base Scope), `ANS 03–04`, `ANS 06–07`, `DAT 06`, Mục 2 RFP (`<= 2` calls/package, `<= 6.000` in / `<= 900` out tokens), Critical Gate: `0 fabricated critical field`.
- **Phụ trách:** `[S3]` Phạm Lương Yến Nhi (Nhóm N4 cùng `[P2]` Trương Đình Hữu Tài).
- **Phiên / Hạn chốt:** Phiên `P04` (`12:00–24:00 19/12/2026 UTC+7`), hạn chốt `23:30 19/12/2026 (UTC+7)`.
- **Trạng thái Code Freeze:** Đã giữ nguyên **0** chỉnh sửa trên mã nguồn sản phẩm (`backend/src/**`, `frontend/**`, `worker/**`, `backend/migrations/**`, `.env.example`).

---

## 1. Trạng thái Dữ liệu Đợt 1 (`P01–P06`) tại thời điểm chuẩn bị (`2026-12-18`)

- **Kết luận hiện tại:** **CHƯA THỂ XÁC NHẬN DoD TRÊN DỮ LIỆU THẬT** vì tính tới `2026-12-18`, Phiên `P04` (`19/12/2026`) chưa diễn ra và trên máy kiểm tra chưa có chuỗi kết nối read-only tới PostgreSQL staging/pilot hoặc gói xuất dữ liệu `P01–P06`.
- Không sử dụng `data/app.db` (`11/2026`) hay tài khoản 5 Rep Users (`P4`), không gọi LLM thật, không tạo `AnswerPackage` trên môi trường đo.

---

## 2. Kết quả Kiểm tra Mã nguồn Tĩnh (Chỉ đọc — giữ Code Freeze)

1. **`task_id` (`distinct_task_id`) & Usage Meter:**
   - Trường thực tế trong mã nguồn và DB là `task_id` (`backend/src/modules/answer/models.py:17`, `backend/src/modules/audit/models.py:32`).
   - Luồng UI (`/chat`, `frontend/src/app/chat/page.tsx:405-443` và `frontend/src/hooks/useEffortTimer.ts:80-135`) giữ `task_id` gốc khi gửi `POST /api/v1/answer/follow-up` và `POST /api/v1/answer/regenerate`.
   - Backend (`backend/src/modules/answer/service.py:736-763`) bảo toàn `request.task_id` khi được truyền lên, tạo `answer_id` mới (`ANS-...`), kiểm tra `prior_record.user_id == user.user_id`, và `_persist_usage_row` (`backend/src/modules/audit/service.py:438-468`) ghi 1 dòng `UsageCostMeter` riêng cho mỗi `(month_key, answer_package_id)` mang cùng `task_id`.
   - **Điểm cần giám sát trong dữ liệu thật (không sửa vì Code Freeze):** `AnswerQueryRequest.task_id` (`backend/src/modules/answer/schemas.py:25`) là `Optional` (`default=None`); nếu có request API nào gọi `/follow-up` hoặc `/regenerate` mà bỏ trống `task_id`, `service.py:762` sẽ sinh `TASK-...` mới.
2. **Active Refresh (Active View Refresh `60s`):**
   - Backend cấu hình `ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS = 60` (`backend/src/shared/constants.py:4`), trả về qua `POST /api/v1/validation/verify` (`backend/src/modules/answer/validation/service.py:481-717`) và ghi trong `change_impact_reports` (`backend/src/modules/knowledge/change_impact.py:52`).
   - Frontend (`/chat` `frontend/src/app/chat/page.tsx:306-396`, `/evidence` `frontend/src/app/evidence/page.tsx:119, 358-429, 545`, `EvidenceDrawer.tsx:29, 260`) thực hiện client-pull mỗi `60_000 ms`, `focus` và `visibilitychange`.
3. **ANS 04 – Deterministic Critical Fields & Chống tính toán số học qua LLM:**
   - Giá trị `AnswerPackage.critical_fields` lấy từ bảng `critical_fields` (`backend/src/modules/policy/models.py:61-101`, `backend/src/modules/policy/service.py:569-592`, `backend/src/modules/policy/selection/service.py:323-404`); parser LLM (`backend/src/ai_gateway/gateway.py:372-535`) không nhận `critical_fields` từ JSON của LLM; Layer 5 (`backend/src/modules/answer/validation/service.py:241-340`) chặn `guidance_text` nếu thiếu/biến đổi số trong `critical_fields`.
   - **Điểm cần giám sát bổ sung:** `verify_critical_fields_integrity` không quét các số phát sinh thêm trong `guidance_text` ngoài tập `critical_fields`; công cụ `backend/scripts/audit_p04_linkage_and_ans04.py` bổ sung bước quét token định lượng và biểu thức số học lạ (`SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED`).

---

## 3. Công cụ Bàn giao & Tự kiểm chứng trên Dữ liệu Tạm (`DỮ LIỆU GIẢ LẬP CHỈ ĐỂ KIỂM THỬ`)

- **Script kiểm toán chỉ đọc:** `backend/scripts/audit_p04_linkage_and_ans04.py`
- **Bộ test kiểm chứng công cụ & hợp đồng pipeline (7 test):** `backend/tests/test_ckpa123_p04_linkage_and_ans04_audit.py`
  - Chạy hoàn toàn trên SQLite tạm/in-memory và dữ liệu giả lập có mock LLM (0% Rep Users, 0% LLM thật, 0% DB thật).
  - Chứng minh công cụ cho kết quả `PASS` với chuỗi `ask -> follow-up -> regenerate` hợp lệ và bắt chính xác cả 5 nhóm lỗi cố tình: mất/`NULL`/trùng user `task_id`, thiếu/sai dòng `UsageCostMeter` hoặc vượt trần `2 calls / 6000 in / 900 out`, `FABRICATED_CRITICAL_FIELD`, `CRITICAL_FIELD_MISMATCH`, số học qua LLM (`SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED`), và `AnswerPackage` không được đánh dấu `is_stale` sau `ChangeImpactReport`.

---

## 4. Hướng dẫn Chạy trong Phiên P04 (`19/12/2026`, Windows PowerShell)

Mở VS Code → Terminal PowerShell tại thư mục gốc repo `crm-knowledge-and-policy-assistant`:

### Cách A: Khi được `[S5]` / `[S1]` / `[P5]` cấp chuỗi kết nối PostgreSQL chỉ đọc (`READ-ONLY`)
```powershell
New-Item -ItemType Directory -Force -Path ..\p04_out | Out-Null
.\.venv\Scripts\python.exe backend\scripts\audit_p04_linkage_and_ans04.py `
  --database-url "<POSTGRES_READ_ONLY_URL>" `
  --since-vn "2026-12-19T00:00:00+07:00" `
  --until-vn "2026-12-19T23:59:59+07:00" `
  --out-json ..\p04_out\p04_real_audit.json `
  --out-md ..\p04_out\p04_real_audit.md
Get-Content ..\p04_out\p04_real_audit.md
```

### Cách B: Khi được `[S5]` / `[P5]` gửi thư mục export JSON/JSONL/CSV ẩn PII
Đặt các file bảng (`answer_packages`, `answer_citations`, `usage_cost_meters`, `critical_fields`, `policy_versions`, `change_impact_reports`, `audit_logs`, `passages`) vào một thư mục ngoài repo, ví dụ `..\p04_export\`, rồi chạy:
```powershell
New-Item -ItemType Directory -Force -Path ..\p04_out | Out-Null
.\.venv\Scripts\python.exe backend\scripts\audit_p04_linkage_and_ans04.py `
  --export-dir ..\p04_export `
  --since-vn "2026-12-19T00:00:00+07:00" `
  --until-vn "2026-12-19T23:59:59+07:00" `
  --out-json ..\p04_out\p04_real_audit.json `
  --out-md ..\p04_out\p04_real_audit.md
Get-Content ..\p04_out\p04_real_audit.md
```

> **Quy tắc xử lý kết quả trong Phiên P04:**
> - Nếu `Exit code = 0` và `inspected_answer_packages == total_answer_packages_in_scope` (có đủ dữ liệu P01–P04/P06): đính kèm `..\p04_out\p04_real_audit.md` và `p04_real_audit.json` lên Jira `CKPA-123`.
> - Nếu xuất hiện bất kỳ lỗi nào (đặc biệt `CRITICAL_GATE` như `FABRICATED_CRITICAL_FIELD`, `CRITICAL_FIELD_MISMATCH`, `SUSPECTED_LLM_ARITHMETIC_OR_FABRICATED`): **KHÔNG tự sửa mã nguồn** (Code Freeze), gửi ngay báo cáo cho `[S1]` và `[P2]`.

---

## 5. Xuất gói bàn giao khử PII cho `[P2]` (`CKPA-128_...`)

Script chỉ-đọc `backend/scripts/export_p04_ckpa128_handover.py` gom 5 file đã khử PII/mã hóa user ID (`CKPA-128_referrals.json`, `CKPA-128_policy_lifecycle.json`, `CKPA-128_arm_ab_samples.json`, `CKPA-128_audit_logs.json`, `CKPA-128_handover_summary.md`) để `[P2]` kiểm tra độc lập và chạy `ci_purchaser_guard.py` bên repo Purchaser:

### Từ PostgreSQL chỉ đọc (`READ-ONLY`)
```powershell
.\.venv\Scripts\python.exe backend\scripts\export_p04_ckpa128_handover.py `
  --database-url "<POSTGRES_READ_ONLY_URL>" `
  --out-dir ..\p04_out\ckpa128_handover `
  --prefix CKPA-128 `
  --since-vn "2026-12-19T12:00:00+07:00" `
  --until-vn "2026-12-19T23:59:59+07:00"
```

### Hoặc từ thư mục file export (`--export-dir ..\p04_export`)
```powershell
.\.venv\Scripts\python.exe backend\scripts\export_p04_ckpa128_handover.py `
  --export-dir ..\p04_export `
  --out-dir ..\p04_out\ckpa128_handover `
  --prefix CKPA-128 `
  --since-vn "2026-12-19T12:00:00+07:00" `
  --until-vn "2026-12-19T23:59:59+07:00"
```
*(Nếu `[P2]` chốt số baseline Arm A tính bằng giây, thêm `--baseline-arm-a-seconds <SỐ_GIÂY>`.)*
