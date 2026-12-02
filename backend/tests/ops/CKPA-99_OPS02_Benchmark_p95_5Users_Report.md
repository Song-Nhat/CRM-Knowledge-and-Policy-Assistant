# CKPA-99 (OPS 02) — Báo Cáo Benchmark Hiệu Năng p95 <= 25s @ 5 Users & Chi Phí

- **Release Target:** `v0.3.0-g2-rc` | **Mode:** `pipeline`
- **Thời điểm chạy (`Asia/Ho_Chi_Minh`):** `2026-12-03T00:57:17.045071+07:00`
- **Người dùng đồng thời (`5` P4 accounts):** `p4-staff-sales-01, p4-staff-sales-02, p4-staff-cs-01, p4-staff-warranty-01, p4-staff-warranty-02`
- **Tổng số yêu cầu đại diện:** `100` (`0` Sealed cases)

## 1. Kết Quả Latency & Thông Lượng (`p95 <= 25,0s`)
- **p50:** `0.047219s` | **p90:** `0.062458s` | **p95:** `0.06286s` (SLA `<= 25.0s`: **PASS**)
- **min / max:** `0.002653s` / `0.070225s` | **Wall time:** `1.002949s` (`99.71 req/s`)

## 2. Stage Times (ms)
- `auth_and_quota`: mean `0.01 ms`, p95 `0.023 ms`
- `policy_and_selection_gate`: mean `5.969 ms`, p95 `9.518 ms`
- `retrieval`: mean `7.461 ms`, p95 `11.898 ms`
- `llm_generation`: mean `11.938 ms`, p95 `19.037 ms`
- `validation_and_audit`: mean `4.477 ms`, p95 `7.139 ms`

## 3. Phân Bổ Kết Quả, Holds, Failures & Provider Throttling
- `answered`: `65` | `holds` (gồm throttling/failure): `25` | `refused_out_of_scope`: `10`
- `failures`: `5` | `provider_throttling`: `5`

## 4. Kiểm Tra Trần Mục 2 (`100%` Tuân Thủ, No Silent Truncation)
- Passages/gói: `1 <= 8`
- Ký tự Unicode/đoạn: `5950 <= 6000`
- LLM calls/gói: `2 <= 2`
- Input tokens (gồm instructions): `5450 <= 6000`
- Output tokens: `880 <= 900`
- Silent truncation: `0` -> **PASS**

## 5. Chi Phí & Hạn Mức Tháng (`OPS 02` / `OPS 08`)
- Packages: `100/1000` | LLM Calls: `88/2000`
- Tokens: `203830` in + `24320` out
- Ước tính chi phí: **`$0.7528` USD** (~`19,121` VND)
