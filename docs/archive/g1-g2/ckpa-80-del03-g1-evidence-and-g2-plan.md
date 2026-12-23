# HỒ SƠ BẰNG CHỨNG CỔNG G1 (DEL 03 PART 1), QUYẾT TOÁN GIỜ CÔNG W1–W3 (276H) & KẾ HOẠCH SPRINT 6 — CỔNG G2 (242H) (CKPA-80 — FINAL v1.0)

- **Mã Jira:** `CKPA-80` (`CRM-G1-SUB27`) | **Parent Epic:** `CKPA-44` (`Done`) | **Story liên quan:** `CKPA-77` (`CRM-G1-ST09` — `Done`)
- **Tiêu chí Cổng G1:** `G1-AC01`, `G1-AC02`, `G1-AC03`, `G1-AC04`, `G1-AC05`, `G1-AC06`, `G1-AC07` (**`7/7 PASS` — `0` lỗi Critical Control**)
- **Truy vết RFP:** `Mục 6`, `Mục 9 (G1)`, `Mục 10 (W1–W3 & W4)`, `Mục 11 (Hours by role/week)`, `Mục 12 (DEL 02, DEL 03)`, `DAT 07`, `SEC 06` | **Phân loại:** `M` (`OPTION_O1_ENABLED = False`)
- **Assignee / Lead:** `[S1]` Hoàng Tiến (Named Lead) | **Reporter / Nghiệm thu:** `[P1]` Vắn Mỹ Vân (Purchaser Sponsor)
- **Phối hợp (RACI):** `[S4]` Phạm Quý Hải, `[P5]` Nguyễn Anh Khoa, `[P3]` Trần Chí Kha, `[S3]` Phạm Lương Yến Nhi
- **Trạng thái hồ sơ:** **Bản chính thức `Final v1.0` (đồng bộ chốt Cổng G1 ngày `2026-11-27`)** — Toàn bộ 7/7 tiêu chí `G1-AC01..G1-AC07` và 30/30 Sub-tasks Cổng G1 (`276h/276h`) đã hoàn tất `Done`; mã nguồn đóng băng tại tag bất biến `v0.2.1-g1-offline` (`771b331`); kế hoạch Sprint 6 (`CKPA-85`) chuẩn hóa đồng bộ **`242h / 3 Giai đoạn / 30 Tasks`** (`CKPA-91` → `CKPA-120`) đệ trình Hội đồng Cổng G1 (`CKPA-81` / `CKPA-84`).

---

## 1. Ma trận Bằng chứng Nghiệm thu Cổng G1 (`DEL 03 Part 1` — `G1-AC01..G1-AC07`)

| Mã Tiêu chí | Yêu cầu RFP chính | Bằng chứng thực tế đã xác minh (`develop @ 771b331` / `v0.2.1-g1-offline` / Jira) | Hậu kiểm chuyển giao sang G2 (`CKPA-84` → `CKPA-85`) | Kết luận |
| :---: | :--- | :--- | :--- | :---: |
| **`G1-AC01`** | Full Approved Corpus 3 họ (`<= 30` tài liệu, `<= 300` đoạn, `<= 50` trường), 100% `source_uri` & cờ `DAT 08` | `CKPA-50`, `CKPA-51`, `CKPA-58` (PR #27: **11 tài liệu, 96 đoạn, 40 trường**, chuẩn 21/23 cột UTF-8), `CKPA-62` (`Done`), `CKPA-82` (`[P3]` kiểm lại 100% `source_uri` & `SHA-256` trên 136/136 bản ghi, cách ly `DAT 08`: `93 Accepted + 3 Quarantined` tại Purchaser PR #52 & #55 — `Done`), `CKPA-83` (`[P2]` xác nhận — `Done`). | Duy trì kiểm soát toàn vẹn corpus trong suốt G2. | **ĐẠT (`PASS`)** |
| **`G1-AC02`** | 2 Base CSV Validators, Quarantine, Full-Snapshot Reconciliation (`Expected = Accepted + Quarantined`), Benchmark `OPS 01` 500 dòng `<= 30p` & LKG 100% | `CKPA-52` (PR #26), `CKPA-59` (PR #28), `CKPA-60` (PR #29: `0.3738s <= 30p`, LKG `100%`), `CKPA-76` (PR #39 `5859835`: nối chuỗi Alembic `base -> b01d4334f030 -> 20261121_01 -> 20261123_01`, `TRUNCATE ... CASCADE`, hash `SHA-256` `<= 64` ký tự cho `_compose_document_version_id`), `CKPA-75` (`[S4]` kiểm định độc lập trên tag `v0.2.1-g1-offline`: CI PostgreSQL 16 + `pgvector` run `45908752712` đạt `258 passed, 0 failed`, Alembic round-trip `PASS`, nhánh `docs/ckpa75-s4-signoff-2026-11-28 @ 5f8db38` — `Done`). | Đóng băng baseline offline làm nền cho `v0.3.0-g2-rc` (`CKPA-101`). | **ĐẠT (`PASS`)** |
| **`G1-AC03`** | Immediate Withdrawal commit trạng thái trước `ack`, fail-closed (`SEC 05`, `KNW 04`), khóa `O1` mặc định trong Base Scope (`DAT 07`) | `CKPA-59` (PR #28: authoritative commit trước `ack`, live re-fetch fail-closed, `403 O1_OPTION_DISABLED_IN_BASE_SCOPE`), `CKPA-78` (`fb1ee1a`: fail-closed `ENABLE_O1_CONTEXT_IMPORT`, allowlist + key normalization — `Done`), `CKPA-70` (PR #40 `f1ff44f`: guard `withdrawn` & `effective_from` — `Done`). | `RETRO-S5-01`: giữ `OPTION_O1_ENABLED = False`; `RETRO-S5-02`: đối soát log `--strict-live` trên DB đã seed tại Purchaser PR #65. | **ĐẠT (`PASS`)** |
| **`G1-AC04`** | Pre-retrieval RBAC 4 vai trò (`SEC 01`: `reader`, `policy_owner`, `steward`, `administrator`), 7 trạng thái `KNW 03`, 0% rò rỉ link/citation/cache/log | `CKPA-46` (PR #25), `CKPA-54` (PR #20), `CKPA-72` (`c32208c`: chặn `403` `allow_future_preview` cho `reader`), RBAC phân vùng `SEALED_100` (`8f89d1d`), `CKPA-70` (PR #40 `f1ff44f` chặn lộ metadata `SCHEDULED`/`DRAFT`/`WITHDRAWN` ở `get_document_lineage` — `Done`); `ruff` & `mypy` 77 files sạch, pytest local `257 passed, 1 skipped` / CI `258/258 passed`. | Tiếp tục kiểm toán 0 lộ dữ liệu trên 180 ca tại `CKPA-104` & PR #65. | **ĐẠT (`PASS`)** |
| **`G1-AC05`** | Governing Date `UTC+7` (`OPS 03`), khớp 6 chiều `DAT 04`, Hold khi thiếu ngày chi phối | `CKPA-62` (`Done`), `CKPA-63` (PR #23: `52/52` PASS), `CKPA-64` (`[S4]` kiểm thử biên `OPS 03/04` `31/31` PASS — `Done`), `CKPA-76` (PR #39 chuẩn hóa `DAT04_NO_GOVERNING_DATE`), `CKPA-83` (`[P2]` xác nhận ranh giới `2026-11-06 09:00:00 UTC+7` & 6 chiều `DAT 04` — `Done`), `CKPA-75` (`[S4]` `PASS` — `Done`). | Áp dụng xuyên suốt cho chấm điểm 100 Sealed tại G2 (`CKPA-106..108`). | **ĐẠT (`PASS`)** |
| **`G1-AC06`** | Deterministic Critical Field Lookup (`DAT 06`, 0% số học qua LLM), Hold khi thiếu bảng/chú thích (`DAT 08`) hoặc xung đột nguồn (`DAT 05`, `OPS 04`) | `CKPA-63` (PR #23: `Decimal` thuần, `llm_used=False`, auto `HOLD` 4 kịch bản), `CKPA-64` (`30/30` PASS), `CKPA-72` & `CKPA-78` (`_parse_decimal` VN/float/decimal & 60 DEV / 40 VAL `run_selection()` — `Done`), `CKPA-83` (`[P2]` xác nhận 40 trường trọng yếu & cơ chế `HOLD` — `Done`), `CKPA-75` (`[S4]` `PASS` — `Done`). | Hiển thị trường định lượng ngoài LLM trên Workspace G2 (`CKPA-91`). | **ĐẠT (`PASS`)** |
| **`G1-AC07`** | Môi trường Test tách Prod (`SEC 06`), 0% PII (`SEC 02`), kho `sealed-eval-repo` chặn `S2/S3`, bộ 200 Real Tasks (`60/40/100`) + 80 Challenges (`40 VN 02`) | `CKPA-46`, `CKPA-47` (`0% PII` thật), `CKPA-48`, `CKPA-55`, `CKPA-65` & `CKPA-66` (bộ 100 Sealed V2 `VG-19..VG-43` + 80 Challenges, 5 Rep Users 100% Purchaser — `Done`), `CKPA-67` (`[S4]` đóng băng `ckpa-dev-val-eval/sealed-eval-repo @ 33180db` `APPROVED_RELEASED_FROZEN`, `SHA-256` `372988c4...` — `Done`), `CKPA-68` (`[P2]` & `[P3]` đồng ký nhãn vàng kép — `Done`), `CKPA-79` (`[P5]` xác nhận khóa `100%` quyền `S2/S3/S5` — `Done`). | `RETRO-S5-03`: lưu kèm snapshot JSON/CSV Collaborators kho `sealed-eval-repo` tại `CKPA-104`. | **ĐẠT (`PASS`)** |

---

## 2. Báo cáo Quyết toán Giờ Công G1 Tuần 1–3 theo 10 Vai Trò (RFP Mục 11 — `276h / 276h`)

> **Chuẩn hóa số liệu đối chiếu `DEL 05`:** Theo bảng gốc `PhanCongCongViec_G1.xlsx` (`2_Ma_Tran_10Vai_Workload_G1`) và Epic `CKPA-44`, tổng định mức Cổng G1 của 30 Sub-tasks là **276h** (`W1 = 100h`, `W2 = 112h`, `W3 = 64h`; `Purchaser = 124h`, `Supplier = 152h`). Con số `372h` xuất hiện trong bản nháp mô tả cũ đã chính thức được chuẩn hóa về **276h** trên toàn bộ hệ thống Jira và hồ sơ nghiệm thu.

| Mã Role | Thành viên | Phía RFP | W1 — Sprint 3 | W2 — Sprint 4 | W3 — Sprint 5 | Tổng KH G1 (h) | Thực tế Hoàn tất `Done` (h) | Tỷ lệ Hoàn thành | Nhịp bền vững (`<= 40h/w`) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `P1` | Vắn Mỹ Vân | Purchaser | 0h | 0h | 4h | **4h** | **4h** (`CKPA-84`) | 100.0% | Đạt (Max 4h/w) |
| `P2` | Trương Đình Hữu Tài | Purchaser | 8h | 12h | 4h | **24h** | **24h** | 100.0% | Đạt (Max 12h/w) |
| `P3` | Trần Chí Kha | Purchaser | 16h | 8h | 12h | **36h** | **36h** | 100.0% | Đạt (Max 16h/w) |
| `P4` | Ngô Thị Trà My | Purchaser | 16h | 16h | 0h | **32h** | **32h** | 100.0% | Đạt (Max 16h/w) |
| `P5` | Nguyễn Anh Khoa | Purchaser | 8h | 8h | 12h | **28h** | **28h** | 100.0% | Đạt (Max 12h/w) |
| **Cộng Bên Mua** | **5 vai trò Purchaser** | **Purchaser** | **48h** | **44h** | **32h** | **124h** | **124h** | **100.0%** | **Đạt chuẩn** |
| `S1` | Hoàng Tiến | Supplier | 0h | 8h | 8h | **16h** | **16h** | 100.0% | Đạt (Max 8h/w) |
| `S2` | Trần Quốc Hưng | Supplier | 8h | 16h | 4h | **28h** | **28h** | 100.0% | Đạt (Max 16h/w) |
| `S3` | Phạm Lương Yến Nhi | Supplier | 16h | 24h | 4h | **44h** | **44h** | 100.0% | Đạt (Max 24h/w) |
| `S4` | Phạm Quý Hải | Supplier | 12h | 12h | 16h | **40h** | **40h** | 100.0% | Đạt (Max 16h/w) |
| `S5` | Nguyễn Ngọc Duy | Supplier | 16h | 8h | 0h | **24h** | **24h** | 100.0% | Đạt (Max 16h/w) |
| **Cộng Nhà Thầu** | **5 vai trò Supplier** | **Supplier** | **52h** | **68h** | **32h** | **152h** | **152h** | **100.0%** | **Đạt chuẩn** |
| **TỔNG TOÀN DỰ ÁN** | **10 Vai trò chuẩn RFP** | **5 P + 5 S** | **100h** | **112h** | **64h** | **276h** | **276h** | **100.0%** | **100% `<= 24h/w`** |

---

## 3. Kế hoạch Triển khai Sprint 6 — Tuần 4 & Cổng G2 (`CKPA-85` — `242h / 3 Giai đoạn / 30 Tasks`)

> **Đồng bộ nguồn chuẩn `PhanCongCongViec_G2.xlsx` & Live Jira Epic `CKPA-85`:** Kế hoạch Sprint 6 (Cổng G2 — Supervised Use) gồm **30 Tasks thực thi (`CKPA-91` → `CKPA-120`, ánh xạ `CRM-G2-SUB01..SUB30`)** với tổng định mức chuẩn hóa **242h** (`Purchaser: 126h + Supplier: 116h`; mọi vai trò `14h–32h/tuần <= 40h/tuần`, thay thế hoàn toàn con số nháp cũ `360h`), kích hoạt ngay sau khi Hội đồng ký `CKPA-84` chốt Cổng G1:

### 3.1. Giai đoạn 1 (Ngày 1–2 Sprint 6 — Build Workspace, Lifecycle, Ops & Legal Prep — `98h`)
- **WP 04 — Answer Package, Referral & Anti-Injection (`[S3]` Yến Nhi, `16h`):** `CKPA-91` (`8h`: Answer Package thông thường `100–250` từ, trường cứng `ANS 03-04`, cờ `O1` & nút `KNW 01`), `CKPA-92` (`4h`: Local Referral 3 trạng thái & 9 ca Phụ lục B `KNW 05`), `CKPA-97` (`4h`: chống Prompt Injection & khóa Non-Streaming Server Gate `ANS 08`).
- **WP 05 — Vòng đời 7 Trạng thái & Change Impact (`[S2]` Quốc Hưng, `8h`):** `CKPA-94` (`8h`: 7 trạng thái `KNW 03`, báo cáo Change Impact / chặn Stale Answer `KNW 04` & 5 nhãn phản hồi `KNW 07`).
- **Vận hành, Chuẩn bị 80 Challenges & Đóng băng RC (`[S5]` Ngọc Duy `16h`, `[S4]` Quý Hải `12h`, `[S1]` Hoàng Tiến `8h` — `36h`):** `CKPA-98` (`16h`: Purge cache vật lý `<= 5` phút `OPS 05`, bộ đếm trần `1k/2k` `OPS 08` & probe `OPS 06`), `CKPA-100` (`12h`: chuẩn bị 80 Challenges gồm `4x10 VN 02` & kịch bản `OPS 05`), `CKPA-101` (`8h`: đóng băng tag `v0.3.0-g2-rc` bàn giao kiểm định độc lập).
- **Pháp lý, Chính sách, Dữ liệu & Chuẩn bị UAT Bên Mua (`38h`):** `[P5]` Anh Khoa `14h` (`CKPA-103`: lập luận phân loại AI có ngày & bằng chứng tuân thủ `Annex F`); `[P2]` Hữu Tài `6h` (`CKPA-95`: nghiệm thu luồng duyệt, thu hồi & referral); `[P3]` Chí Kha `6h` (`CKPA-96`: diễn tập Change Impact & 5 nhãn `KNW 07`); `[P4]` Trà My `12h` (`CKPA-93`: `6h` đánh giá UX tiếng Việt trên 40 ca Val & `CKPA-109`: `6h` chuẩn bị 5 NSD đại diện ngoài `S1–S5`).

### 3.2. Giai đoạn 2 (Ngày 3–4 Sprint 6 — Kiểm định Độc lập 100 Sealed / 80 Challenges & Swarming — `104h`)
- **Benchmark Hiệu năng, Swarming & QA Độc lập (`[S5]` `10h`, `[S2]` `8h`, `[S3]` `8h`, `[S4]` `16h` — `42h`):** `CKPA-99` (`10h`: benchmark `p95 <= 25s` @ 5 concurrent users / 100 requests `OPS 02`), `CKPA-102` (`8h`) & `CKPA-105` (`8h`: swarming sửa lỗi non-Sealed WP 05 / WP 04), `CKPA-106` (`16h`: `[S4]` chạy độc lập 100 Sealed & báo cáo tách riêng 80 Challenges).
- **Thẩm định Độc lập, Pháp lý & Tiền thẩm định Bên Mua (`62h`):** `[P5]` Anh Khoa `12h` (`CKPA-104`: ký duyệt pháp lý `SEC 03/07/08`, xác nhận `0` lộ dữ liệu & đính kèm snapshot Collaborators JSON/CSV kho `sealed-eval-repo`); `[P2]` Hữu Tài `14h` (`CKPA-107`: Reviewer #1 chấm độc lập 100 Sealed & 80 Challenges); `[P3]` Chí Kha `14h` (`CKPA-108`: Reviewer #2 chấm Applicability & Recall@5); `[P4]` Trà My `14h` (`CKPA-110`: 5 NSD chấm Usefulness `>= 80%` & diễn tập Fallback); `[P1]` Mỹ Vân `8h` (`CKPA-118`: tiền thẩm định `DEL 02/03` & hồ sơ pháp lý).

### 3.3. Giai đoạn 3 (Ngày 5 Sprint 6 — Đào tạo, Chốt Hồ sơ `DEL 02/03` & Hội đồng Nghiệm thu G2 — `40h`)
- **Kiểm toán Mẫu số & Chốt Hồ sơ Steward (`[P3]` Chí Kha, `8h`):** `CKPA-111` (`4h`: ký bảng mẫu số có tính `Hold` & Raw vs Used) và `CKPA-117` (`4h`: chốt nhật ký Steward & hồ sơ G2).
- **Hoàn tất Đào tạo, Ký Hồ sơ Độc lập & Xác nhận Sẵn sàng Pilot (`20h`):** `[P2]` Hữu Tài `4h` (`CKPA-112`: đào tạo Policy Owner & Substitute/Disable), `[P4]` Trà My `4h` (`CKPA-113`: ký hoàn tất đào tạo 5 NSD & 20 Users), `[S5]` Ngọc Duy `4h` (`CKPA-114`: xác nhận Cap `1k/2k` & Probe `99.5%` trước G3), `[S4]` Quý Hải `4h` (`CKPA-115`: ký báo cáo điểm độc lập `DEL 03`), `[P5]` Anh Khoa `4h` (`CKPA-116`: đồng ký hồ sơ pháp lý & sự cố G2).
- **Hội đồng Nghiệm thu Cổng G2 & Sprint 6 Retro (`[P1]` Mỹ Vân `6h`, `[S1]` Hoàng Tiến `6h` — `12h`):** `CKPA-119` (`6h`: ký Biên bản G2 mốc `25%` & lệnh mở 20 ngày Pilot G3) và `CKPA-120` (`6h`: báo cáo giờ công Tuần 4 & Sprint 6 Review/Retro).

### 3.4. Bảng Tổng hợp Định mức Giờ công Sprint 6 theo 10 Vai trò (`242h`)

| Vai trò | `P1` Mỹ Vân | `P2` Hữu Tài | `P3` Chí Kha | `P4` Trà My | `P5` Anh Khoa | `S1` Hoàng Tiến | `S2` Quốc Hưng | `S3` Yến Nhi | `S4` Quý Hải | `S5` Ngọc Duy | **Tổng G2** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **GĐ1 (`98h`)** | 0h | 6h | 6h | 12h | 14h | 8h | 8h | 16h | 12h | 16h | **98h** |
| **GĐ2 (`104h`)** | 8h | 14h | 14h | 14h | 12h | 0h | 8h | 8h | 16h | 10h | **104h** |
| **GĐ3 (`40h`)** | 6h | 4h | 8h | 4h | 4h | 6h | 0h | 0h | 4h | 4h | **40h** |
| **Tổng Tuần 4** | **14h** | **24h** | **28h** | **30h** | **30h** | **14h** | **16h** | **24h** | **32h** | **30h** | **`242h`** |

---

## 4. Checklist Hoàn thiện Bản Chính thức `Final v1.0` (`CKPA-80`)
- [x] Đính kèm Báo cáo Kiểm định Độc lập G1 của `[S4]` Phạm Quý Hải (`CKPA-75` — `PASS` `258/258` trên PostgreSQL 16 + `pgvector` tại tag `v0.2.1-g1-offline`, nhánh `docs/ckpa75-s4-signoff-2026-11-28 @ 5f8db38`).
- [x] Đính kèm Log Swarming Fix & Delta Retest (`CKPA-76` PR #39 `5859835` & `CKPA-70` PR #40 `f1ff44f` hợp nhất tại `develop @ 771b331`) — xác nhận `0` lỗi Critical Control.
- [x] Đính kèm Báo cáo tối ưu Selection/Hold & kiểm thử trạng thái khóa cứng `O1` (`CKPA-72 @ c32208c` & `CKPA-78 @ fb1ee1a`).
- [x] Đính kèm Chứng nhận Kiểm toán ACL kho `sealed-eval-repo @ 33180db` (`APPROVED_RELEASED_FROZEN`) & tái quét `0% PII` của `[P5]` Nguyễn Anh Khoa (`CKPA-79` — `Done`, kèm lưu ý đính kèm snapshot Collaborators JSON/CSV tại `CKPA-104`).
- [x] Cập nhật quyết toán giờ thực tế cuối Sprint 5 (`276h / 276h — 100% Done`) và đồng bộ kế hoạch Sprint 6 (`242h / 30 Tasks` tại `CKPA-85`) đệ trình `[P1]` Vắn Mỹ Vân nghiệm thu tại `CKPA-81` / `CKPA-84`.
