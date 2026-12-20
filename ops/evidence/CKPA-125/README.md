# CKPA-125 — Bằng Chứng Vận Hành `ENTRY + P01–P05` (Live Telemetry Sáng `20/12` Trước 12h & Bằng Chứng Backup 35 Ngày Host VM)

- **Jira Ticket:** `CKPA-125` (`[G3][S7][P01-06] Entry Readiness, Trực SLA >=99.5%, Cap 1k/2k & SEC07` — đã gộp `CKPA-132`)
- **Phạm vi gói bằng chứng này:** **`ENTRY + P01–P05`** (đã hoàn tất trực giám sát chỉ đọc `P05` trước `12:00` ngày `20/12/2026` theo yêu cầu của `[S1]`; `P06` giữ trung thực `PENDING_N1_BEFORE_24H` chờ nhóm `N1` chốt trước `24:00 20/12`).
- **Gate & Tiêu chí:** `G3-AC03`, `G3-AC05` | **Phạm vi:** Base Scope `M` (`ENABLE_O1_CONTEXT_IMPORT = false`, `0` Sealed cases, `0` PII/secrets, IP công khai Live VM đã ẩn thành `<LIVE_PILOT_VM_URL>`).
- **Phụ trách:** `[S5]` Nguyễn Ngọc Duy (Nhóm `N5` cùng `[P5]` Nguyễn Anh Khoa; tuân thủ nghiêm SoD: `[S5]` chỉ kiểm tra log chỉ đọc, không bắn phiên thay 5 Purchaser Rep Users).
- **Hệ thống kiểm chứng thực tế:**
  - **Live Pilot VM:** `<LIVE_PILOT_VM_URL>` (Build `origin/develop`, tuân thủ Code Freeze)
  - **Mốc thu thập `P04` (host VM read-only):** `2026-12-19 21:10 +07:00`
  - **Mốc thu thập `P05` (Live API trước `12:00`):** `2026-12-20 09:55:58 → 09:56:00 +07:00` (`Asia/Ho_Chi_Minh`)

---

## 1. Tóm Tắt Kết Quả Kiểm Chứng Thực Tế (`ENTRY + P01–P05`, No-Mock)

| Hạng mục | Yêu cầu RFP / DoD | Kết quả đo thực tế & Giới hạn ghi nhận | Trạng thái | Tệp minh chứng |
| :--- | :--- | :--- | :---: | :--- |
| **`ENTRY-03` Live HTTP Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode http` trên Live VM | **3/3 checks PASS** (lặp lại sáng `20/12`), `90/90` active passages đã lập chỉ mục `pgvector`, `streaming=false`, `UTC+7` | **PASS** | `ckpa114-live-http-readiness.json` |
| **`ENTRY-03` Local Smoke Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode local` | **4/4 checks PASS** (`1.231s`). *Lưu ý:* `postgres_for_update_lock: true` trên local SQLite là kiểm tra tĩnh/source-inspection | **PASS (local)** | `ckpa114-local-readiness.json` |
| **`OPS 06` Uptime Probe `60s`** | `infra/scripts/ops06_uptime_probe.py` (`>= 99,5%`, `08:00–17:00 VN`, tính cả provider impact) | Sáng `20/12 09:55:58 VN`: Exit **`0`**, **`116/116` probes healthy → `100.0% >= 99.5%`**, `database=true`, `redis=true`, `0` planned maintenance excluded, `0` provider impact; host `ckpa-ops06-probe.timer` (`60s`) `active/waiting` & `7/7` container `healthy` | **PASS (`P01–P05`)** | `ops06-live-probe.json`, `live-ops06-health-and-containers.txt` |
| **`OPS 08` Monthly Cap & `SEC 04/06`** | `GET /api/v1/audit/cost-meter` (`<= 1k` gói, `<= 2k` calls, `O1=OFF`, `SEC 04` locks) | Sáng `20/12 09:56 VN` (`2026-12`): **`30/1000` gói** (gồm `14` holds, `0` errors), **`27/2000` calls**, `95,845` in / `9,917` out tokens, **`8,605.07 VND`** (tăng từ `23` gói lúc `21:10 19/12`); `ENABLE_O1_CONTEXT_IMPORT=false`, `LLM_ALLOW_TRAINING=false`, `ZDR=true`, `REDIS_URL=<SET>` | **PASS (`P01–P05`)** | `ops08-live-cost-meter.json`, `live-ops08-sec07-db-summary.txt`, `live-sec04-sec06-flags.txt` |
| **`OPS 07` Backup 35 ngày & Replay** | Duy trì Backup 35 ngày (`RTO <= 4h / RPO <= 24h`) + bằng chứng host VM | **Đã bổ sung đầy đủ bằng chứng host Live VM:** `ckpa-ops07-backup.timer` `active (waiting)` (`02:00 +07`), `.service` `status=0/SUCCESS` (`BACKUP_OK 683459 bytes`), `run_daily_backup.sh` xác nhận **`-mtime +35 -delete` (35 ngày)** + `sha256sum`, 2 file `.dump`/`.sha256` (`668K`, `677K`); kết hợp drill `ops07_backup_restore_replay.py`: `gate_passed=true`, `RTO=0.027s`, `RPO=1.0h`, `0` resurrected | **LIVE_VERIFIED + DRILL_PASS** | `live-systemd-ops06-ops07-units.txt`, `live-ops07-backup-status.txt`, `live-ops07-backups-and-ops06-journal.txt`, `ops07-backup-35d-drill.json` |
| **`SEC 07` Incident Readiness & Containment** | Trực `2h ack / 4h containment`, thông báo Purchaser `<= 4h elapsed`, bảo toàn bằng chứng 0 PII | Kiểm tra `416` DB audit logs (`19/12 06:04–19:10 VN`) + `100` API audit logs mới nhất (`20/12 09:15–09:55 VN`, có `1` `iam.session_cap_exceeded` xác nhận giới hạn 5 phiên): **`0` sự cố `SEC 07`**, `0` PII. **Giới hạn `SEC07-02`:** `/api/v1/admin/emergency-disable` trên Live VM vẫn trả `"source": "memory_fallback"` → cần ticket theo dõi chuyển sang Redis | **LIMITATION_NOTED (`memory_fallback`)** | `sec07-live-audit-summary.json`, `live-ops08-sec07-db-summary.txt` |

---

## 2. Minh Bạch Phạm Vi & Các Hạng Mục Đã Xử Lý So Với PR #120
1. **Hoàn tất ca `P04` & `P05` trước `12:00 20/12`:** Đã cập nhật số liệu thực địa mới nhất tới `09:56 20/12/2026` (`116/116` probes `100.0%`, `30/1000` gói, `27/2000` calls, `8,605.07 VND`, `0` sự cố `SEC 07`). Riêng `P06` (do nhóm `N1` chốt trước `24:00 20/12`) giữ trung thực trạng thái `PENDING_N1_BEFORE_24H`.
2. **Đóng hoàn toàn Mục #2 từ review PR #120 (`OPS07-01`):** Đã đính kèm đầy đủ 3 tệp bằng chứng trực tiếp từ host Live VM (`live-systemd-ops06-ops07-units.txt`, `live-ops07-backup-status.txt`, `live-ops07-backups-and-ops06-journal.txt`), nâng `OPS07-01` từ `LIVE_RETENTION_UNVERIFIED` lên **`LIVE_VERIFIED + DRILL_PASS`**.
3. **Giữ trung thực giới hạn `SEC07-02` (`memory_fallback`):** Chưa tự đánh dấu `READY_VERIFIED` cho tới khi cấu hình Redis backend cho `emergency_disable` được bật và xác minh lại.
4. **Tính toàn vẹn `SHA256SUMS.txt` (`SEC07-04`):** Toàn bộ `18` tệp bằng chứng được chuẩn hóa **LF (`\n`) + 1 newline cuối tệp**, ẩn toàn bộ IP công khai Live VM, và xác minh **`18/18` SHA-256 MATCH trực tiếp trên Git blob (`git show`)**.

---

## 3. Danh Mục 18 Tệp Bằng Chứng Trong Gói Này (Niêm Phong `SHA256SUMS.txt`)
- `ckpa114-live-http-readiness.json` & `ckpa114-live-http-readiness.md` (P05 live `20/12 09:55 VN`)
- `ckpa114-local-readiness.json` & `ckpa114-local-readiness.md`
- `ops06-live-probe.json` (P05 live `116/116 = 100.0%`)
- `ops08-live-cost-meter.json` (P05 live `30/1000` gói, `27/2000` calls)
- `ops07-backup-35d-drill.json` & `ops07-backup-35d-drill.md`
- `sec07-live-audit-summary.json` (P05 live `09:15–09:55 VN`)
- `live-systemd-ops06-ops07-units.txt` (xác minh `run_daily_backup.sh` `-mtime +35 -delete`)
- `live-ops07-backup-status.txt` (`ckpa-ops07-backup.timer` & `.service` `0/SUCCESS`)
- `live-ops07-backups-and-ops06-journal.txt` (2 file `.dump`/`.sha256` & journal `60s`)
- `live-ops06-health-and-containers.txt` (`7/7` container `healthy`)
- `live-ops08-sec07-db-summary.txt` (DB summary `416` logs, `0` sự cố)
- `live-sec04-sec06-flags.txt` (`O1=false`, `SEC 04/06` flags)
- `ops06-ops08-sec07-p01-p06-ledger.csv`
- `sec07-incident-readiness-checklist.csv`
- `SHA256SUMS.txt` (verified `18/18` on Git LF blobs)
