# CKPA-99 (OPS 02) — Báo Cáo Benchmark Hiệu Năng p95 <= 25s @ 5 Users & Chi Phí

- **Release Target:** `v0.3.7-g2-rc` | **Mode:** `http`
- **Phạm vi đo (`execution_scope`):** `live_http_stack (real FastAPI + DB + Redis)`
- **Thời điểm chạy (`Asia/Ho_Chi_Minh`):** `2026-12-08T00:04:08.347561+07:00`
- **Người dùng đồng thời (`5` P4 accounts):** `p4-staff-sales-01, p4-staff-sales-02, p4-staff-cs-01, p4-staff-warranty-01, p4-staff-warranty-02`
- **Tổng số yêu cầu đại diện:** `100` (`0` Sealed cases)

## 1. Kết Quả Latency & Thông Lượng (`p95 <= 25,0s`)
- **p50:** `0.088431s` | **p90:** `0.144355s` | **p95:** `0.182697s` (SLA `<= 25.0s`: **PASS**)
- **min / max:** `0.045263s` / `0.282656s` | **Wall time:** `1.994746s` (`50.13 req/s`)

## 2. Stage Times (ms)
- `layer1_guard_quota_ms`: mean `10.194 ms`, p95 `18.394 ms`
- `layer2_policy_gate_ms`: mean `13.585 ms`, p95 `30.518 ms`
- `layer3_retrieval_ms`: mean `13.418 ms`, p95 `29.86 ms`
- `layer4_prompt_build_ms`: mean `0.0 ms`, p95 `0.0 ms`
- `layer4_llm_ms`: mean `0.0 ms`, p95 `0.0 ms`
- `layer5_validation_ms`: mean `0.0 ms`, p95 `0.0 ms`
- `layer5_persist_audit_ms`: mean `49.644 ms`, p95 `91.669 ms`
- `total_ms`: mean `73.5 ms`, p95 `152.641 ms`
- `http_end_to_end`: mean `98.492 ms`, p95 `182.697 ms`

## 3. Phân Bổ Kết Quả, Holds, Failures & Provider Throttling
- `answered`: `0` | `holds` (gồm throttling/failure): `90` | `refused_out_of_scope`: `10`
- `failures`: `0` | `provider_throttling`: `0`

## 4. Kiểm Tra Trần Mục 2 (`100%` Tuân Thủ, No Silent Truncation)
- Passages/gói: `0 <= 8`
- Ký tự Unicode/đoạn: `0 <= 6000`
- LLM calls/gói: `0 <= 2`
- Input tokens (gồm instructions): `0 <= 6000`
- Output tokens: `0 <= 900`
- Silent truncation: `0` | Telemetry complete: `True` -> **PASS**

## 5. Chi Phí & Hạn Mức Tháng (`OPS 02` / `OPS 08`)
- Packages: `100/1000` | LLM Calls: `0/2000`
- Tokens: `0` in + `0` out
- Ước tính chi phí: **`$0.0` USD** (~`0` VND)
