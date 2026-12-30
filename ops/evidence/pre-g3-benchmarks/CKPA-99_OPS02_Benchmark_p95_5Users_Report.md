# CKPA-99 (OPS 02) — Báo Cáo Benchmark Hiệu Năng p95 <= 25s @ 5 Users & Chi Phí

- **Release Target:** `v0.3.8-g3-rc` | **Mode:** `http`
- **Phạm vi đo (`execution_scope`):** `live_http_stack (real FastAPI + DB + Redis)`
- **Thời điểm chạy (`Asia/Ho_Chi_Minh`):** `2026-12-19T06:22:32.028486+07:00`
- **Người dùng đồng thời (`5` P4 accounts):** `p4-staff-sales-01, p4-staff-sales-02, p4-staff-cs-01, p4-staff-warranty-01, p4-staff-warranty-02`
- **Tổng số yêu cầu đại diện:** `100` (`0` Sealed cases)

## 1. Kết Quả Latency & Thông Lượng (`p95 <= 25,0s`)
- **p50:** `4.882077s` | **p90:** `6.474038s` | **p95:** `6.755148s` (SLA `<= 25.0s`: **PASS**)
- **min / max:** `0.015796s` / `7.010116s` | **Wall time:** `93.224723s` (`1.07 req/s`)

## 2. Stage Times (ms)
- `layer1_guard_quota_ms`: mean `2.965 ms`, p95 `5.284 ms`
- `layer2_policy_gate_ms`: mean `350.143 ms`, p95 `903.99 ms`
- `layer3_retrieval_ms`: mean `344.362 ms`, p95 `899.093 ms`
- `layer4_prompt_build_ms`: mean `1.17 ms`, p95 `2.391 ms`
- `layer4_llm_ms`: mean `4184.04 ms`, p95 `6319.815 ms`
- `layer5_validation_ms`: mean `4.367 ms`, p95 `9.245 ms`
- `layer5_persist_audit_ms`: mean `15.27 ms`, p95 `26.254 ms`
- `total_ms`: mean `4567.451 ms`, p95 `6723.705 ms`
- `http_end_to_end`: mean `4581.737 ms`, p95 `6755.148 ms`

## 3. Phân Bổ Kết Quả, Holds, Failures & Provider Throttling
- `answered`: `67` | `holds` (gồm throttling/failure): `23` | `refused_out_of_scope`: `10`
- `failures`: `0` | `provider_throttling`: `0`

## 4. Kiểm Tra Trần Mục 2 (`100%` Tuân Thủ, No Silent Truncation)
- Passages/gói: `2 <= 8`
- Ký tự Unicode/đoạn: `559 <= 6000`
- LLM calls/gói: `2 <= 2`
- Input tokens (gồm instructions): `4519 <= 6000`
- Output tokens: `529 <= 900`
- Silent truncation: `0` | Telemetry complete: `True` | Live LLM exercised: `True` | HTTP failures OK: `True` | HTTP throttling OK: `True` -> **PASS**

## 5. Chi Phí & Hạn Mức Tháng (`OPS 02` / `OPS 08`)
- Packages: `100/1000` | LLM Calls: `90/2000`
- Tokens: `295989` in + `29871` out
- Ước tính chi phí: **`$1.0387` USD** (~`26,383` VND)
