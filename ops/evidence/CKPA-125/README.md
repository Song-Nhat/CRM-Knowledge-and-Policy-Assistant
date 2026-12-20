# CKPA-125 — Bằng Chứng Vận Hành Trọn Vẹn Sprint 7 (`ENTRY + P01–P06`: Readiness, SLA `OPS 06`, Cap `OPS 08`, Backup 35 Ngày `OPS 07` & `SEC 07`)

- **Jira Ticket:** `CKPA-125` (`[G3][S7][P01-06] Entry Readiness, Trực SLA >=99.5%, Cap 1k/2k & SEC07` — đã gộp `CKPA-132`, blocks `CKPA-135`)
- **Phạm vi gói bằng chứng này:** **HOÀN TẤT TRỌN VẸN `ENTRY + P01–P06` (Sprint 7: `18–20/12/2026`)**, thu thập chốt cuối ca `P06` lúc **`2026-12-20 22:15:33 +07:00`** (trước hạn chót `23:30 20/12/2026`, đồng xác nhận cùng phiên trực thực địa `P06` của `[P1]` Vắn Mỹ Vân `17:05–17:30 VN`).
- **Gate & Tiêu chí:** `G3-AC03`, `G3-AC05` | **Phạm vi:** Base Scope `M` (`ENABLE_O1_CONTEXT_IMPORT = false`, `0` Sealed cases, `0` PII/secrets, IP công khai Live VM đã ẩn thành `<LIVE_PILOT_VM_URL>`).
- **Phụ trách:** `[S5]` Nguyễn Ngọc Duy (Nhóm `N5` cùng `[P5]` Nguyễn Anh Khoa; tuân thủ nghiêm SoD: chỉ kiểm tra log chỉ đọc, không bắn phiên thay 5 Purchaser Rep Users).
- **Hệ thống kiểm chứng thực tế:** `<LIVE_PILOT_VM_URL>` (Build `origin/develop`, tuân thủ Code Freeze G3).

---

## 1. Tóm Tắt Kết Quả Kiểm Chứng Thực Tế Trọn Sprint 7 (`ENTRY + P01–P06`, No-Mock)

| Hạng mục | Yêu cầu RFP / DoD | Kết quả đo thực tế chốt cuối `P06` (`2026-12-20 22:15 VN`) | Trạng thái | Tệp minh chứng |
| :--- | :--- | :--- | :---: | :--- |
| **`ENTRY-03` Live HTTP Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode http` trên Live VM | **3/3 checks PASS** (xác nhận lại chốt `P06`), `90/90` active passages đã lập chỉ mục `pgvector`, `streaming=false`, `UTC+7` | **PASS** | `ckpa114-live-http-readiness.json` |
| **`ENTRY-03` Local Smoke Readiness** | `verify_ckpa114_ops06_ops08_readiness.py --mode local` | **4/4 checks PASS** (`1.231s`). *Lưu ý:* `postgres_for_update_lock: true` trên local SQLite là kiểm tra tĩnh/source-inspection | **PASS (local)** | `ckpa114-local-readiness.json` |
| **`OPS 06` Uptime Probe `60s`** | `infra/scripts/ops06_uptime_probe.py` (`>= 99,5%`, `08:00–17:00 VN`, tính cả provider impact) | Trọn cửa sổ `08:00–17:00 VN` ngày `20/12` đã đóng sạch: Exit **`0`**, **`541/541` probes healthy → `100.0% >= 99.5%`**, `database=true`, `redis=true`, `0` planned maintenance excluded, `0` provider impact; host `ckpa-ops06-probe.timer` (`60s`) `active/waiting` & `7/7` container `healthy` | **PASS (`P01–P06`)** | `ops06-live-probe.json`, `live-ops06-health-and-containers.txt` |
| **`OPS 08` Monthly Cap & `SEC 04/06`** | `GET /api/v1/audit/cost-meter` (`<= 1k` gói, `<= 2k` calls, `O1=OFF`, `SEC 04` locks) | Chốt cuối `P06` (`22:15 VN`, tháng `2026-12`): **`55/1000` gói** (gồm `26` holds, `0` errors), **`46/2000` calls**, `163,746` in / `16,197` out tokens, **`14,511.92 VND`** (tiến triển lũy kế `5 → 23 → 30 → 55` gói); `ENABLE_O1_CONTEXT_IMPORT=false`, `LLM_ALLOW_TRAINING=false`, `ZDR=true`, `REDIS_URL=<SET>` | **PASS (`P01–P06`)** | `ops08-live-cost-meter.json`, `live-ops08-sec07-db-summary.txt`, `live-sec04-sec06-flags.txt` |
| **`OPS 07` Backup 35 ngày & Replay** | Duy trì Backup 35 ngày (`RTO <= 4h / RPO <= 24h`) + bằng chứng host VM | **Đã xác minh trực tiếp host Live VM:** `ckpa-ops07-backup.timer` `active (waiting)` (`02:00 +07`), `.service` `status=0/SUCCESS` (`BACKUP_OK 683459 bytes`), `run_daily_backup.sh` có **`-mtime +35 -delete`** + `sha256sum`, 2 tệp `.dump`/`.sha256` (`668K`, `677K`); kết hợp drill `ops07_backup_restore_replay.py`: `gate_passed=true`, `RTO=0.027s`, `RPO=1.0h`, `0` resurrected | **LIVE_VERIFIED + DRILL_PASS** | `live-systemd-ops06-ops07-units.txt`, `live-ops07-backup-status.txt`, `live-ops07-backups-and-ops06-journal.txt`, `ops07-backup-35d-drill.json` |
| **`SEC 07` Incident Readiness & Containment** | Trực `2h ack / 4h containment`, thông báo Purchaser `<= 4h elapsed`, bảo toàn bằng chứng 0 PII | Kiểm tra `416` DB logs (`19/12`) + `100` API logs `P05` (`09:15–09:55 VN`) + `100` API logs `P06` (`18:38–22:15 VN 20/12`, có `1` `iam.session_cap_exceeded`) và xác nhận `[P1]` (`17:05–17:30 VN`): **`0` sự cố `SEC 07`**, `0` PII. **Giới hạn `SEC07-02`:** `/api/v1/admin/emergency-disable` trả `source: "memory_fallback"` — **đã tách ticket theo dõi `CKPA-186`** (`relates to CKPA-125`) | **LIMITATION_NOTED (`CKPA-186`)** | `sec07-live-audit-summary.json`, `live-ops08-sec07-db-summary.txt` |

---

## 2. Xác Nhận Hoàn Tất Đủ 4 Mục Mở Từ Review PR #120 Của `[S1]`
1. **Chốt đủ `P04–P06` trước `23:30 20/12`:** Đã hoàn tất thu thập thực địa toàn bộ `P04` (`21:10 19/12`), `P05` (`09:56 20/12`) và `P06` (`22:15 20/12`, trọn cửa sổ `541/541 = 100.0%`, `55/1000` gói, `46/2000` calls, `0` sự cố `SEC 07`).
2. **Bằng chứng Backup 35 ngày trên host Live VM (`OPS07-01`):** Đã đính kèm đầy đủ 3 tệp host (`live-systemd-ops06-ops07-units.txt`, `live-ops07-backup-status.txt`, `live-ops07-backups-and-ops06-journal.txt`), nâng lên **`LIVE_VERIFIED + DRILL_PASS`**.
3. **Ticket theo dõi `SEC07-02` (`memory_fallback` → Redis):** Đã tạo **`CKPA-186`** (`relates to CKPA-125`, trạng thái `To Do` trong Code Freeze G3).
4. **Vệ sinh & Toàn vẹn (`SEC07-04`):** Đã ẩn toàn bộ IP công khai VM trong repo & comment Jira; toàn bộ **`18/18` tệp** chuẩn hóa LF + trailing newline và xác minh **`18/18` SHA-256 MATCH trực tiếp trên Git blob (`git show`)**.

---

## 3. Danh Mục 18 Tệp Bằng Chứng Trong Gói Này (Niêm Phong `SHA256SUMS.txt`)
- `ckpa114-live-http-readiness.json` & `ckpa114-live-http-readiness.md` (P06 close `20/12 22:15 VN`)
- `ckpa114-local-readiness.json` & `ckpa114-local-readiness.md`
- `ops06-live-probe.json` (P06 close `541/541 = 100.0%`)
- `ops08-live-cost-meter.json` (P06 close `55/1000` gói, `46/2000` calls, `14,511.92 VND`)
- `ops07-backup-35d-drill.json` & `ops07-backup-35d-drill.md`
- `sec07-live-audit-summary.json` (P06 close `18:38–22:15 VN 20/12`)
- `live-systemd-ops06-ops07-units.txt` (`run_daily_backup.sh` `-mtime +35 -delete`)
- `live-ops07-backup-status.txt` (`ckpa-ops07-backup.timer` & `.service` `0/SUCCESS`)
- `live-ops07-backups-and-ops06-journal.txt` (2 tệp `.dump`/`.sha256` & journal `60s`)
- `live-ops06-health-and-containers.txt` (`7/7` container `healthy`)
- `live-ops08-sec07-db-summary.txt` (DB summary `416` logs, `0` sự cố)
- `live-sec04-sec06-flags.txt` (`O1=false`, `SEC 04/06` flags)
- `ops06-ops08-sec07-p01-p06-ledger.csv` (trọn bộ `ENTRY` + `P01–P06`)
- `sec07-incident-readiness-checklist.csv` (gắn mã `CKPA-186`)
- `SHA256SUMS.txt` (verified `18/18` on Git LF blobs)
