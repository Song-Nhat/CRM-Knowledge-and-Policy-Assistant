# CKPA-185 — Bằng chứng khắc phục & kiểm chứng chính sách live

- **Jira:** `CKPA-185` — *Done* (`2026-12-19 22:36 +07`, assignee: `[S1]` Tiến Hoàng)
- **PR đã merge:** [#121](https://github.com/Song-Nhat/CRM-Knowledge-and-Policy-Assistant/pull/121) (`b4168b07230bb7ee301f11f7381f744741de6616`)
- **Phạm vi RFP (Mandatory `M`):** `DAT 01–06`, `DAT 08`, `KNW 03`, `ANS 02`, `ANS 04`, `SEC 01`, `SEC 08`, `OPS 03–05`.
- **Dữ liệu nguồn G1:** Giữ nguyên 100% CSV và SHA-256 manifest do Purchaser ký duyệt (không chỉnh sửa `data/g1/*`).

## 1. Tóm tắt thay đổi đã hợp nhất (PR #121)

| Hạng mục | Nguyên nhân gốc | Cách khắc phục |
|---|---|---|
| Xung đột PK `PV-002` / `PV-000` (mất Critical Fields `POL-002`) | `_upsert_critical_field` không ghép prefix cho `policy_version_id` | `_resolve_policy_version_id` cô lập thành `POL-002:PV-002`, `POL-001:PV-002`, `POL-002:PV-000`, `POL-003:PV-000` + idempotency `DELTA` bậc 3; giữ nguyên ID không xung đột (`PV-001`, `PV-003`, `PV-003-OEM`). |
| Sai `policy_family` cho `DOC-005` / `DOC-008` | `_upsert_passage` gọi `_infer_policy_family` thiếu `source_ref` | Truyền `source_ref`/`source_clause`, ưu tiên khớp mã `POL-*`/`DOC-*`/SOP/DPA/OEM/HDNT và tự sửa bản ghi cũ bị gán mặc định `commercial_quoting_approval`. |
| Rác test `CC8531206E` | Dữ liệu drill/test sót trên `ckpa_db` | CLI `backend/scripts/import_full_g1_corpus.py --clean-residue` chỉ xóa tiền tố `DOC-CC8531206E-*` / `POL-CC8531206E-*`. |
| `authority_matrix` trống (`0` dòng) | Chưa có seeder chuẩn 5 tầng `DAT 03` | Thêm `backend/src/modules/policy/baseline_authority.py` và `backend/scripts/seed_authority_matrix.py` (15 bản ghi `AUTH-POL00{1,2,3}-{TIER}`, `ORDER BY id`, tự gắn `Policy.authority_entry_id`). |
| Thiếu lineage `supersedes_version_id`, `withdrawn_at` & trùng `quarantine_rows` | Importer chưa backfill và `process_staged_batch` bỏ qua dedupe | Backfill `supersedes_version_id` cho `DocumentVersion` & `PolicyVersion`; điền `withdrawn_at`/`withdrawn_by` (`[:64]`)/`withdrawal_reason`; deduplicate `QuarantineRow` trên cả `import_csv_bytes` và `process_staged_batch`. |
| An toàn giao dịch PostgreSQL | Bắt `OperationalError` trần không savepoint | Thêm `_execute_optional_query` dùng `begin_nested()` SAVEPOINT, chỉ bỏ qua lỗi thiếu bảng (`no such table` / `does not exist`), re-raise mọi lỗi DB thật. |

## 2. Bằng chứng kiểm thử & vận hành live

### A. Kiểm thử tự động (CI-parity & GitHub Actions)
- `ruff check .` (`backend/`): **PASS** (`0` lỗi)
- `mypy src` (`backend/`): **PASS** (`0` lỗi / `105` files)
- `pytest tests/domain/test_ingestion_policy_integrity.py -v`: **9 passed in 5.75s**
- `pytest -q` (`backend/` via `127.0.0.1` Postgres/Redis): **888 passed, 2 skipped, 0 failed** (`54.87s`)
- `pytest worker/tests -q`: **46 passed, 0 failed** (`3.26s`)
- `data/g1/scripts/validate_g1_repo.ps1`: **PASS** (`0` lỗi, `56/56` & `136/136` SHA-256, `0` PII)
- **GitHub Actions PR #121:** **13/13 checks xanh**

### B. Đối soát trực tiếp `ckpa_db` & OpenAI Vector Index
Chi tiết đầy đủ trong [live-verification.json](live-verification.json):
- `documents = 11`, `policies = 3`, `policy_versions = 12`, `authority_matrix = 15`.
- `passages_active = 93` (`380` bản ghi thừa cũ đã tombstone tự động), `critical_fields_active = 40`, **`cf_pv_mismatches = 0`**.
- `quarantine_unresolved = 3` (`PAS-040`, `PAS-066`, `PAS-082`).
- `passage_embeddings = 90` (`text-embedding-3-small`, 1536-dim; đã dọn sạch `380` tombstoned + `1` stale embedding của `PAS-049`).
- `snapshot_age`: **`0.1h` (`is_stale = false`)**.

### C. Kiểm chứng HTTP E2E live
- `GET /api/v1/policy/authority-matrix` -> **`200`**, `count = 15`
- `GET /api/v1/knowledge/snapshot-age` -> **`200`**, `is_stale = false` (`0.06h`)
- `GET /api/v1/admin/ops-summary` -> **`200`**, `active = 90`, `indexed = 90`, `embedding_provider_configured = true`
- `POST /api/v1/answer` (`POL-002`: cập nhật email hóa đơn GTGT) -> **`200`**, `answered_with_conditions`, `cfs = 8`, `citations = 1`

## 3. Lưu ý SoD (`SEC 08`, Gate G3/G4)
- Do có thay đổi mã nguồn ở `backend/src/modules/knowledge/ingestion/service.py` sau mốc Code Freeze G3, cần `[S4]` Quý Hải chạy independent retest (và `[P2]`/`[P5]` xác nhận) khi tổng hợp hồ sơ nghiệm thu G3/G4.
