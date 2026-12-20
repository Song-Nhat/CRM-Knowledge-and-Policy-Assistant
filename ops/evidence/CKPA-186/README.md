# CKPA-186 — Chuyển `emergency-disable` trên Live Pilot VM sang Redis Backend (`OPS 05` / `SEC07-02`)

- **Jira Ticket:** `CKPA-186` (liên kết `relates to CKPA-125`)
- **Gate / Controls:** `OPS 05`, `SEC07-02`, `SEC 08`
- **Hệ thống kiểm chứng:** `<LIVE_PILOT_VM_URL>` (`APP_ENV=isolated-test`, tuân thủ G3 Code Freeze — không sửa code backend, không rebuild image)
- **Thời điểm thực hiện:** `2026-12-20 23:10 → 23:12 +07:00` (`Asia/Ho_Chi_Minh`)

## 1. Nguyên nhân gốc (Root Cause)

- Container `ckpa-backend-1` kết nối Redis bình thường (`REDIS_URL_SET=True`, `REDIS_PING=True`), và `ckpa-redis-1` đã bật persistence (`appendonly=yes`, `aof_enabled=1`, `rdb_last_bgsave_status=ok`).
- `GET /api/v1/admin/emergency-disable` trả về `"source": "memory_fallback"` chỉ vì khóa `ckpa:emergency_disable` **chưa từng được khởi tạo trong Redis** (`KEY_EXISTS=0`, `KEY_VALUE=None`), khiến nhánh `if raw_val is not None:` trong `AdminService.get_emergency_disable_state()` bỏ qua và rơi xuống `"source": "memory_fallback"`.

## 2. Khắc phục & Kiểm chứng thực tế trên Live VM

| Bước | Thao tác | Kết quả | `source` | SLA `< 5s` |
| :---: | :--- | :--- | :---: | :---: |
| 1 | `GET /api/v1/admin/emergency-disable` (trước khi xử lý) | `200`, `disabled=false` | `memory_fallback` | N/A |
| 2 | `POST /api/v1/admin/emergency-disable` (`disabled=true`) | `200`, `redis_persisted=true`, `fallback_mode=manual_search_and_referral` | `redis` | `0.005977s` (**PASS**) |
| 3 | `docker restart ckpa-backend-1` → đợi `/health` `ok` → `GET` | `200`, **`disabled=true` được bảo toàn nguyên vẹn** (`updated_at_vn=2026-12-20T23:10:41.533130+07:00`) | `redis` | N/A |
| 4 | `POST /api/v1/admin/emergency-disable` (`disabled=false`, khôi phục bình thường) | `200`, `redis_persisted=true`, `fallback_mode=normal` | `redis` | `0.009898s` (**PASS**) |
| 5 | Kiểm tra PostgreSQL `audit_logs` (`ops05.emergency_disable`) | Ghi nhận đủ 2 bản ghi `enabled` / `disabled` với `redis_persisted=true` | N/A | **PASS** |

## 3. Kết luận DoD

- `GET /api/v1/admin/emergency-disable` trên Live Pilot VM trả về `"source": "redis"` (`disabled=false`, `fallback_mode="normal"`).
- Trạng thái công tắc được bảo toàn khi restart container `ckpa-backend-1`.
- Đã cập nhật `SEC07-02` trong `ops/evidence/CKPA-125/sec07-incident-readiness-checklist.csv` từ `LIMITATION_NOTED` lên **`READY_VERIFIED`** và cập nhật lại `SHA256SUMS.txt` (LF).
