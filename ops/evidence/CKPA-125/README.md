# CKPA-125 — Bằng Chứng Vận Hành Entry Readiness (`ENTRY-03`), SLA `OPS 06`, Cap `OPS 08`, Backup 35d `OPS 07` & Sẵn Sàng `SEC 07` (Sprint 7: `ENTRY` & `P01–P06`)

- **Jira Ticket:** `CKPA-125` (`[G3][S7][P01-06] Entry Readiness, Trực SLA >=99.5%, Cap 1k/2k & SEC07` — đã gộp `CKPA-132`)
- **Gate & Tiêu chí:** `G3-AC03`, `G3-AC05` | **Phạm vi:** Base Scope `M` (`ENABLE_O1_CONTEXT_IMPORT = false`, `0` Sealed cases, `0` PII/secrets)
- **Phụ trách:** `[S5]` Nguyễn Ngọc Duy (Nhóm `N5` cùng `[P5]` Nguyễn Anh Khoa; chặn `CKPA-135` của `[S4]` Phạm Quý Hải)
- **Hệ thống kiểm chứng thực tế:**
  - **Live Pilot VM (Azure Japan East):** `https://20.46.119.178.sslip.io` (Build `origin/develop @ afb9ab1`, đóng băng từ `v0.3.7.8-g2-rc` / `v0.3.0-g2-supervised`, tuân thủ Code Freeze)
  - **Thời điểm thu thập live:** `2026-12-19 08:20:51 → 08:20:53 +07:00` (`Asia/Ho_Chi_Minh`, nằm trong khung giờ chuẩn `08:00–17:00 VN`)

---

## 1. Tóm Tắt Kết Quả Kiểm Chứng Thực Tế (No-Mock)

| Hạng mục | Yêu cầu RFP / DoD | Kết quả đo thực tế | Trạng thái | Tệp minh chứng |
| :--- | :--- | :--- | :---: | :--- |
| **`ENTRY-03` Live HTTP Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode http` trên Live VM | **3/3 checks PASS** (`0.745s`), `90/90` active passages đã lập chỉ mục `pgvector`, `streaming=false`, `UTC+7` | **PASS** | `ckpa114-live-http-readiness.json` |
| **`ENTRY-03` Local Smoke Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode local` | **4/4 checks PASS** (`1.231s`): trần `1k` gói (gồm holds/failures), `2k` calls, `6k/900` tokens + `FOR UPDATE`, Beat AST `60.0s` & SLA fail-closed | **PASS** | `ckpa114-local-readiness.json` |
| **`OPS 06` Uptime Probe `60s`** | `infra/scripts/ops06_uptime_probe.py` (`>= 99,5%`, `08:00–17:00 VN`, tính cả provider impact) | Exit `0`, **`22/22` probes healthy → `100.0% >= 99.5%`**, `database=true`, `redis=true`, `sla_met=true`, `0` planned maintenance excluded, `0` provider impact | **PASS** | `ops06-live-probe.json` |
| **`OPS 08` Monthly Cap & `SEC 04/06`** | `GET /api/v1/audit/cost-meter` (`<= 1k` gói, `<= 2k` calls, `O1=OFF`, `SEC 04` locks) | Tháng `2026-12`: **`5/1000` gói** (gồm `2` holds, `0` errors), **`5/2000` calls**, `17,969` in / `1,330` out tokens, `1,478.85 VND`; `isolated_from_production=true`, `llm_allow_training=false`, `llm_zero_data_retention=true`, `llm_telemetry_enabled=false` | **PASS** | `ops08-live-cost-meter.json` |
| **`OPS 07` Backup 35d & Replay** | Duy trì Backup 35 ngày (`RTO <= 4h / RPO <= 24h`) + `ops07_backup_restore_replay.py` | Live VM timer `ckpa-ops07-backup.timer` (35d) active (xác nhận `CKPA-133`); chạy drill `ops07_backup_restore_replay.py`: **`gate_passed=true`**, **`RTO = 0.027s <= 4h`**, **`RPO = 1.0h <= 24h`**, `0` bản ghi thu hồi/tombstone/revoked hồi sinh | **PASS** | `ops07-backup-35d-drill.json` |
| **`SEC 07` Incident Readiness** | Trực `2h ack / 4h containment`, thông báo Purchaser `<= 4h elapsed`, bảo toàn bằng chứng 0 PII | Kiểm tra `100` dòng `GET /api/v1/audit/logs` live (đã khử PII): **`0` sự cố `SEC 07`**, `0` lần kích hoạt Emergency Disable, `0` lỗi Critical Control | **PASS** | `sec07-live-audit-summary.json` |

---

## 2. Minh Bạch Phạm Vi Thời Gian (`ENTRY` & `P01–P06`)
- **Đã thu thập và xác minh thực địa (tới `2026-12-19 08:20 +07:00`):** Toàn bộ `ENTRY-03`, phiên `P01–P03` đang vận hành trên Live VM (`22/22` uptime probes `100.0%`, `5/1000` packages, `5/2000` calls, `100` audit rows sạch `0` sự cố), cộng kiểm định độc lập `CKPA-114` local (`4/4 PASS`) và `OPS 07` Restore+Replay (`gate_passed=true`).
- **Các phiên đang diễn ra / kế tiếp (`P04` tối 19/12 & `P05–P06` ngày 20/12):** Ghi trạng thái trung thực `MONITORING_ACTIVE` / `SCHEDULED_N5_SHIFT` trong `ops06-ops08-sec07-p01-p06-ledger.csv` (tuân thủ nghiêm quy tắc **No-Mock**, không điền trước số liệu tương lai). Trong ca trực chính `N5` tại **`P05` (20/12/2026)**, `[S5]` sẽ tiếp tục giám sát timer `60s` & `cost-meter` trước hạn chốt `23:30 20/12/2026` nếu phát sinh cập nhật bổ sung.

---

## 3. Danh Mục Tệp Bằng Chứng Trong Gói Này (Niêm Phong `SHA256SUMS.txt`)
- `ckpa114-live-http-readiness.json` & `ckpa114-live-http-readiness.md` — Kết quả `verify_ckpa114_ops06_ops08_readiness.py --mode http` trên Live VM.
- `ckpa114-local-readiness.json` & `ckpa114-local-readiness.md` — Kết quả `verify_ckpa114_ops06_ops08_readiness.py --mode local` (4/4 checks).
- `ops06-live-probe.json` — Kết quả chạy trực tiếp `infra/scripts/ops06_uptime_probe.py` trên Live VM.
- `ops08-live-cost-meter.json` — Snapshot `/health`, `/iam-status`, `/emergency-disable`, `/cost-meter`, `/ops-summary` trên Live VM.
- `ops07-backup-35d-drill.json` & `ops07-backup-35d-drill.md` — Kết quả chạy `backend/scripts/ops07_backup_restore_replay.py` (`RTO <= 4h / RPO <= 24h`).
- `sec07-live-audit-summary.json` — Tổng hợp `100` bản ghi `GET /api/v1/audit/logs` đã khử PII.
- `ops06-ops08-sec07-p01-p06-ledger.csv` — Sổ theo dõi Sprint 7 (`ENTRY`, `P01–P06`).
- `sec07-incident-readiness-checklist.csv` — Bảng đối chiếu kiểm soát `SEC 07`, `OPS 06`, `OPS 07`, `OPS 08`.
- `SHA256SUMS.txt` — Bảng mã băm SHA-256 niêm phong toàn bộ bằng chứng giao `[S4]` (`CKPA-135`) & `[P5]`.
