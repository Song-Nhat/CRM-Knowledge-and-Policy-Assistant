# CKPA-114 — Biên Bản Kiểm Chứng Sẵn Sàng OPS 06 (>= 99,5%) & OPS 08 (1k/2k) Trước G3

- **Jira Ticket:** `CKPA-114` (`G2-AC03, G2-AC08`)
- **Chế độ chạy (`mode`):** `local`
- **Phạm vi đo (`execution_scope`):** `local_pre_pilot_smoke (isolated SQLite + real AuditService/AdminService/Beat AST)`
- **Thời điểm kiểm chứng (`Asia/Ho_Chi_Minh`):** `2026-12-03T14:23:48.712309+07:00`
- **Tag dự kiến sau khi qua G2:** `v0.3.0-g2-supervised` (chỉ khóa tag sau khi `[P1]`/`[P5]`/`[S1]` nghiệm thu G2)
- **Kết luận tổng thể:** **PASS — SẴN SÀNG TIỀN VẬN HÀNH** (`4/4` hạng mục đạt, thời gian chạy `4.147664s`)

## Chi Tiết Các Hạng Mục Kiểm Chứng
### ops08_monthly_1000_package_cap — PASS
- **Yêu cầu:** OPS 08 / Mục 2 (<= 1,000 gói/tháng gồm holds & failures + Hold)
- **Kết quả:** Chặn gói thứ 1,001 fail-closed và trả AnswerStatus.HOLD rõ ràng.
- **Thông số đo được:** `{"packages_used": 1000, "package_quota": 1000, "includes_holds": 150, "includes_failures": 50, "blocked_1001": true, "blocked_reason": "OPS 08 monthly package cap reached (1000/1000, including holds and failures).", "orchestrator_status_on_cap": "hold", "orchestrator_hold_reason": "Monthly AnswerPackage quota reached (1000/1000)."}`

### ops08_monthly_2000_call_cap — PASS
- **Yêu cầu:** OPS 08 / Mục 2 (<= 2,000 calls/tháng & <= 2 calls/gói)
- **Kết quả:** Đạt 2,000/2,000 calls khi packages < 1,000; chặn call 2,001 & gói 3 calls.
- **Thông số đo được:** `{"packages_used_at_call_cap": 501, "llm_calls_used_at_cap": 2000, "llm_call_quota": 2000, "blocked_2001": true, "blocked_2001_reason": "OPS 08 monthly LLM call cap exceeded (2001/2000).", "blocked_3_calls_per_package": true, "blocked_3_calls_reason": "OPS 08 per-package LLM call cap exceeded (3/2)."}`

### ops08_token_budget_and_atomic_lock — PASS
- **Yêu cầu:** OPS 08 (<= 6,000 in incl. instructions / <= 900 out, atomic lock)
- **Kết quả:** Xác minh 6,000/900 pass, 6,001/901 bị chặn, không cắt ngắn âm thầm.
- **Thông số đo được:** `{"exact_total_input_tokens": 6000, "exact_output_tokens": 900, "silent_truncation_permitted": false, "blocked_6001_input": true, "blocked_901_output": true, "postgres_for_update_lock": true}`

### ops06_uptime_probe_60s_and_sla_995 — PASS
- **Yêu cầu:** OPS 06 (>= 99.5%, 08:00-17:00 VN, probe 60s, bảo trì + provider)
- **Kết quả:** Beat 60s AST chuẩn, cửa sổ 08:00-17:00 VN & công thức SLA fail-closed đạt.
- **Thông số đo được:** `{"celery_file": "celery_app.py", "standalone_probe_script": "ops06_uptime_probe.py", "celery_file_exists": true, "probe_script_exists": true, "timezone_value": "Asia/Ho_Chi_Minh", "enable_utc_value": false, "probe_ops06_task": "src.tasks.index_task.probe_ops06_uptime", "probe_interval_seconds": 60.0, "window_08_00_in": true, "window_17_00_in": true, "window_07_59_out": true, "window_17_01_out": true, "probe_db_healthy": true, "probe_target_sla_percent": 99.5, "sla_formula_scope": "independent_ops06_sla_formula_check (AdminService tracks raw window probes; maintenance exclusion is evaluated at SLA reporting layer)", "sla_with_planned_maintenance_exclusion": {"total_probes": 540, "planned_maintenance_excluded_probes": 10, "effective_probes": 530, "effective_healthy_probes": 528, "unplanned_outage_probes": 2, "uptime_percent": 99.623, "target_sla_percent": 99.5, "sla_met": true, "fail_closed_zero_effective_probes": false, "provider_impact_probes": 2, "provider_impact_percent": 0.377}, "sla_breach_detection_case": {"total_probes": 200, "planned_maintenance_excluded_probes": 0, "effective_probes": 200, "effective_healthy_probes": 198, "unplanned_outage_probes": 2, "uptime_percent": 99.0, "target_sla_percent": 99.5, "sla_met": false, "fail_closed_zero_effective_probes": false, "provider_impact_probes": 2, "provider_impact_percent": 1.0}, "sla_zero_effective_probes_fail_closed": {"total_probes": 10, "planned_maintenance_excluded_probes": 10, "effective_probes": 0, "effective_healthy_probes": 0, "unplanned_outage_probes": 0, "uptime_percent": 0.0, "target_sla_percent": 99.5, "sla_met": false, "fail_closed_zero_effective_probes": true, "provider_impact_probes": 0, "provider_impact_percent": 0.0}}`

## Xác Nhận Phối Hợp Trước G3
- `[S5]` Nguyễn Ngọc Duy: Hoàn tất smoke test đồng hồ đếm `1.000/2.000`, trần `6.000/900` tokens và probe `60s` (`OPS 06`).
- `[P5]` Anh Khoa & `[P3]` Chí Kha: Đồng xác nhận cấu hình giám sát, loại trừ bảo trì có kế hoạch & sẵn sàng khóa tag `v0.3.0-g2-supervised` sau G2.
