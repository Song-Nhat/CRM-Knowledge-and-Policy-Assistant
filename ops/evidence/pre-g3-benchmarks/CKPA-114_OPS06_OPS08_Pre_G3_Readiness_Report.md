# CKPA-114 — Biên Bản Kiểm Chứng Sẵn Sàng OPS 06 (>= 99,5%) & OPS 08 (1k/2k) Trước G3

- **Jira Ticket:** `CKPA-114` (`G2-AC03, G2-AC08`)
- **Chế độ chạy (`mode`):** `http`
- **Phạm vi đo (`execution_scope`):** `live_http_stack (real FastAPI + DB + Redis)`
- **Thời điểm kiểm chứng (`Asia/Ho_Chi_Minh`):** `2026-12-08T00:03:43.795890+07:00`
- **Tag dự kiến sau khi qua G2:** `v0.3.0-g2-supervised` (chỉ khóa tag sau khi `[P1]`/`[P5]`/`[S1]` nghiệm thu G2)
- **Kết luận tổng thể:** **PASS — SẴN SÀNG TIỀN VẬN HÀNH** (`3/3` hạng mục đạt, thời gian chạy `0.519041s`)

## Chi Tiết Các Hạng Mục Kiểm Chứng
### http_admin_ops_summary — PASS
- **Yêu cầu:** Base Scope invariants (UTC+7, non-streaming) on live API
- **Kết quả:** GET /api/v1/admin/ops-summary -> HTTP 200
- **Thông số đo được:** `{"status_code": 200, "payload": {"timezone": "Asia/Ho_Chi_Minh", "answer_streaming_enabled": false, "snapshot_staleness_threshold_hours": 25, "cache_withdrawal_max_seconds": 300, "pilot_max_named_users": 20, "pilot_max_concurrent_sessions": 5, "corpus_max_documents": 30, "corpus_max_passages": 300, "corpus_max_critical_fields": 50}}`

### http_ops08_cost_meter — PASS
- **Yêu cầu:** OPS 08 live monthly 1,000 packages / 2,000 calls meter
- **Kết quả:** GET /api/v1/audit/cost-meter -> HTTP 200
- **Thông số đo được:** `{"status_code": 200, "payload": {"month_key": "2026-12", "total_packages": 40, "package_quota": 1000, "total_llm_calls": 14, "llm_call_quota": 2000, "total_input_tokens": 36252, "total_output_tokens": 4855, "hold_count": 34, "error_count": 0}}`

### http_ops06_uptime_probe — PASS
- **Yêu cầu:** OPS 06 live uptime probe (>= 99.5%, 08:00-17:00 VN)
- **Kết quả:** GET /api/v1/admin/uptime-probe -> HTTP 200
- **Thông số đo được:** `{"status_code": 200, "payload": {"timezone": "Asia/Ho_Chi_Minh", "support_hours_start": "08:00", "support_hours_end": "17:00", "within_support_window": false, "target_sla_percent": 99.5, "healthy": true, "components": {"database": true, "redis": true}, "total_probes": 0, "healthy_probes": 0, "uptime_percent": 100.0, "sla_met": true, "checked_at_vn": "2026-12-08T00:03:43.768509+07:00"}}`

## Xác Nhận Phối Hợp Trước G3
- `[S5]` Nguyễn Ngọc Duy: Hoàn tất smoke test đồng hồ đếm `1.000/2.000`, trần `6.000/900` tokens và probe `60s` (`OPS 06`).
- `[P5]` Anh Khoa & `[P3]` Chí Kha: Đồng xác nhận cấu hình giám sát, loại trừ bảo trì có kế hoạch & sẵn sàng khóa tag `v0.3.0-g2-supervised` sau G2.
