# CKPA-125 — Bằng Chứng Vận Hành `ENTRY + P01–P03` (Partial Sprint 7 Snapshot: Readiness, SLA `OPS 06`, Cap `OPS 08`, Drill `OPS 07` & `SEC 07`)

- **Jira Ticket:** `CKPA-125` (`[G3][S7][P01-06] Entry Readiness, Trực SLA >=99.5%, Cap 1k/2k & SEC07` — **giữ trạng thái `In Progress`** cho tới khi bổ sung chốt `P04–P06` ngày `20/12/2026`)
- **Phạm vi gói bằng chứng này:** **`ENTRY + P01–P03` (Partial Snapshot tới `2026-12-19 08:20 +07:00`)** — KHÔNG đóng trước `P04–P06`.
- **Gate & Tiêu chí:** `G3-AC03`, `G3-AC05` | **Phạm vi:** Base Scope `M` (`ENABLE_O1_CONTEXT_IMPORT = false`, `0` Sealed cases, `0` PII/secrets, IP công khai Live VM đã ẩn thành `<LIVE_PILOT_VM_URL>`)
- **Phụ trách:** `[S5]` Nguyễn Ngọc Duy (Nhóm `N5` cùng `[P5]` Nguyễn Anh Khoa)
- **Hệ thống kiểm chứng thực tế:**
  - **Live Pilot VM:** `<LIVE_PILOT_VM_URL>` (Build `origin/develop @ afb9ab1`, đóng băng từ `v0.3.7.8-g2-rc` / `v0.3.0-g2-supervised`, tuân thủ Code Freeze)
  - **Thời điểm thu thập live:** `2026-12-19 08:20:51 → 08:20:53 +07:00` (`Asia/Ho_Chi_Minh`, nằm trong khung giờ chuẩn `08:00–17:00 VN`)

---

## 1. Tóm Tắt Kết Quả Kiểm Chứng Thực Tế (`ENTRY + P01–P03`, No-Mock)

| Hạng mục | Yêu cầu RFP / DoD | Kết quả đo thực tế & Giới hạn ghi nhận | Trạng thái | Tệp minh chứng |
| :--- | :--- | :--- | :---: | :--- |
| **`ENTRY-03` Live HTTP Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode http` trên Live VM | **3/3 checks PASS** (`0.745s`), `90/90` active passages đã lập chỉ mục `pgvector`, `streaming=false`, `UTC+7` | **PASS** | `ckpa114-live-http-readiness.json` |
| **`ENTRY-03` Local Smoke Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode local` | **4/4 checks PASS** (`1.231s`). *Lưu ý:* `postgres_for_update_lock: true` trong bản local SQLite là kết quả kiểm tra tĩnh/source-inspection, không phải khóa PostgreSQL live | **PASS (local)** | `ckpa114-local-readiness.json` |
| **`OPS 06` Uptime Probe `60s`** | `infra/scripts/ops06_uptime_probe.py` (`>= 99,5%`, `08:00–17:00 VN`, tính cả provider impact) | Exit `0`, **`22/22` probes healthy → `100.0% >= 99.5%`**, `database=true`, `redis=true`, `sla_met=true`, `0` planned maintenance excluded, `0` provider impact *(chênh lệch `21` vs `22` probes giữa 2 tệp do đo cách nhau vài giây)* | **PASS (observed)** | `ops06-live-probe.json` |
| **`OPS 08` Monthly Cap & `SEC 04/06`** | `GET /api/v1/audit/cost-meter` (`<= 1k` gói, `<= 2k` calls, `O1=OFF`, `SEC 04` locks) | Tháng `2026-12`: **`5/1000` gói** (gồm `2` holds, `0` errors), **`5/2000` calls**, `17,969` in / `1,330` out tokens, `1,478.85 VND`; `isolated_from_production=true`, `llm_allow_training=false`, `llm_zero_data_retention=true`, `llm_telemetry_enabled=false`. *Lưu ý:* 4 trường `vpc/database/storage/api_keys_isolated` trả `null` trên `/iam-status`; nguồn xác nhận cách ly 4 lớp đối chiếu từ `CKPA-133 ENTRY-01C` | **PASS (observed)** | `ops08-live-cost-meter.json` |
| **`OPS 07` Backup 35d & Replay** | Duy trì Backup 35 ngày (`RTO <= 4h / RPO <= 24h`) + `ops07_backup_restore_replay.py` | Chạy `ops07_backup_restore_replay.py --mode drill-sqlite` đạt **`gate_passed=true`** (`RTO = 0.027s <= 4h`, `RPO = 1.0h <= 24h`, `0` bản ghi hồi sinh). *Giới hạn:* Chưa đính kèm `systemctl status ckpa-ops07-backup.timer` hay danh sách dump 35 ngày từ host Live VM (mới tham chiếu từ `CKPA-133`) | **DRILL_PASS (local) / LIVE_RETENTION_UNVERIFIED** | `ops07-backup-35d-drill.json` |
| **`SEC 07` Incident Readiness & Containment** | Trực `2h ack / 4h containment`, thông báo Purchaser `<= 4h elapsed`, bảo toàn bằng chứng 0 PII | Kiểm tra `100` dòng `/api/v1/audit/logs` phủ khung **`2026-12-18T23:49Z → 2026-12-19T01:20Z`** (`06:49 → 08:20 VN` ngày `19/12`, không claim phủ toàn bộ `P01–P03`): **`0` sự cố `SEC 07`**, `0` PII. **Giới hạn quan trọng (`SEC07-02`):** `/api/v1/admin/emergency-disable` trên Live VM đang trả `"source": "memory_fallback"` (chưa lưu Redis/DB; cần ticket theo dõi bật Redis backend để bảo đảm đồng bộ đa worker/sau restart) | **LIMITATION_NOTED (`memory_fallback`)** | `sec07-live-audit-summary.json` |

---

## 2. Minh Bạch Phạm Vi Thời Gian & Các Giới Hạn Đã Ghi Nhận
1. **Phạm vi phiên:** Gói này chỉ xác nhận **`ENTRY + P01–P03` tới `2026-12-19 08:20 +07:00`**; `P04–P06` giữ nguyên trạng thái `PENDING` trong `ops06-ops08-sec07-p01-p06-ledger.csv` và thẻ `CKPA-125` tiếp tục giữ `In Progress` cho tới khi bổ sung số liệu chốt cuối `P05–P06` (`20/12`).
2. **Giới hạn `SEC07-02` (`memory_fallback`):** Cần mở ticket theo dõi cấu hình Redis backend cho `emergency_disable` trên Live VM và kiểm chứng lại trước khi đánh dấu `SEC07-02` là `READY_VERIFIED`.
3. **Giới hạn `OPS07-01` (Live Backup 35 ngày):** Cần bổ sung bằng chứng `systemctl status ckpa-ops07-backup.timer` và danh sách file dump (đã khử thông tin nhạy cảm) từ host VM ở đợt chốt `P05–P06` (hoặc `CKPA-156`) để nâng từ `LIVE_RETENTION_UNVERIFIED` lên `LIVE_VERIFIED`.
4. **Tính toàn vẹn `SHA256SUMS.txt` (`SEC07-04`):** Toàn bộ 12 tệp bằng chứng được chuẩn hóa kết thúc dòng **LF (`\n`) + 1 newline cuối tệp**, và mã băm trong `SHA256SUMS.txt` được tính & đối chiếu trực tiếp từ byte của Git blob (`git show`), bảo đảm `sha256sum -c SHA256SUMS.txt` PASS 12/12 trên Linux/CI.

---

## 3. Danh Mục Tệp Bằng Chứng Trong Gói Này (Niêm Phong `SHA256SUMS.txt`)
- `ckpa114-live-http-readiness.json` & `ckpa114-live-http-readiness.md`
- `ckpa114-local-readiness.json` & `ckpa114-local-readiness.md`
- `ops06-live-probe.json`
- `ops08-live-cost-meter.json`
- `ops07-backup-35d-drill.json` & `ops07-backup-35d-drill.md`
- `sec07-live-audit-summary.json`
- `ops06-ops08-sec07-p01-p06-ledger.csv`
- `sec07-incident-readiness-checklist.csv`
- `SHA256SUMS.txt` (verified 12/12 on Git LF blobs)
