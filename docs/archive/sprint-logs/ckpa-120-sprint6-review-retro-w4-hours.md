# BIÊN BẢN SPRINT 6 REVIEW, RETROSPECTIVE & QUYẾT TOÁN GIỜ CÔNG TUẦN 4 (`CKPA-120`)

- **Mã Jira:** `CKPA-120` (`G2-AC08` — `[G2][Scrum] Sprint 6 Review, Giờ W4 & Retro G2`) | **Parent Epic:** `CKPA-85` (`[G2][WP04-05]`)
- **Phụ thuộc đầu vào:** `CKPA-91..119` (`Done` — G2 Sign-off `CKPA-119`, Purchaser PR `#113` `618e8d4`, PR `#114` `60a9d68f` & PR `#115` `a526f061` đã **`MERGED`** lên `main`), `CKPA-183` (`Done`), GitHub Issue `#108` (`CLOSED`), `CKPA-184` (tách `BUG-05` sang Tiền G3 / Sprint 7)
- **Mở khóa (Unlocks):** Đóng `CKPA-120 -> Done`, đóng Epic `CKPA-85 -> Done`, Complete Sprint 6 và mở cổng chuyển tiếp Pilot G3 (`CKPA-121`) trên baseline `v0.3.0-g2-supervised` (`05afd7ca` / `v0.3.7.8-g2-rc`)
- **Truy vết RFP:** Mục 10 (*Week 4 & holiday shift `2027-01-01 -> 2027-01-04`*), Mục 11 (*Hours by role and week*, `<= 8h/ngày`, `<= 40h/tuần`, SoD), Scrum Guide 2020
- **Người lập / Assignee (`CKPA-120`):** `[S1]` Hoàng Tiến *(Named Lead / Scrum Master)* | **Reporter / Nghiệm thu:** `[P1]` Vắn Mỹ Vân *(Purchaser Sponsor / PO)*
- **Collaborators:** Toàn bộ `10` thành viên (`P1`–`P5`, `S1`–`S5`)
- **Ngày lập & nộp hồ sơ:** `2026-12-18` (`Asia/Ho_Chi_Minh`)
- **Baseline đối chiếu:** Build `main @ 05afd7ca` (`v0.3.7.8-g2-rc` / tag `v0.3.0-g2-supervised` đóng băng cho G2) | Build `main @ 8b4ac34d` (`PR #116`, tag `v0.3.8-g3-rc`) | Purchaser `main @ a526f061` (`PR #114` `60a9d68f` & `PR #115` `a526f061` **`MERGED`**) | `REPO-SEALED @ 3d9f7066` (`Errata v2.2`)
- **Trạng thái văn kiện:** **`APPROVED_BY_PO — CLOSED` (`[P1]` Vắn Mỹ Vân duyệt `APPROVED` ngày `2026-12-18`, đóng `CKPA-120 -> Done`)**

---

## 1. Sprint 6 Review — Tổng hợp Hoàn tất Epic `CKPA-85` (`30` Tasks `CKPA-91..120` + Hậu G2)

Toàn bộ `3` giai đoạn triển khai trong Sprint 6 (`98h + 104h + 40h = 242h`) cùng đợt kiểm toán & ổn định hóa hậu G2 (`CKPA-183` / Issue `#108`) đã đạt kết quả xác minh như sau:

| Giai đoạn / Gói việc | Phạm vi chính (`CKPA-91..120`, `CKPA-183`) | Trạng thái & Bằng chứng chốt G2 (`2026-12-18`) |
| :--- | :--- | :--- |
| **Giai đoạn 1 (`98h`)** — *Workspace, Lifecycle, Ops & Legal Prep* | `CKPA-91..98`, `CKPA-100`, `CKPA-101`, `CKPA-103`, `CKPA-109` | **Hoàn tất:** Đóng băng RC kiểm định trên Build `main @ 05afd7c` (`v0.3.7.8-g2-rc`); hoàn tất gói pháp lý/AI `CKPA-103` & `OPTION_O1_ENABLED = False`. |
| **Giai đoạn 2 (`104h`)** — *Independent Eval & Swarming* | `CKPA-99`, `CKPA-102`, `CKPA-104..108`, `CKPA-110`, `CKPA-118` | **Hoàn tất trên `Errata v2.2` (`3d9f7066`):** Đạt `100 Sealed = 95.00%`, `80 Challenges = 95.31%`, **`0` lỗi Critical Control**; `[P2]`/`[P3]` (`CKPA-107`/`108`) đạt `100%` đối soát & `[P4]` (`CKPA-110`) Fallback Drill `100%`. |
| **Giai đoạn 3 (`40h`)** — *Đào tạo, `DEL 02/03`, `CKPA-119`, `CKPA-120`* | `CKPA-111..117`, `CKPA-119`, `CKPA-120` | **Hoàn tất 100% (`30/30` Done):** Purchaser **PR #113** (`618e8d4`), **PR #114** (`CKPA-119`, `60a9d68f`) và **PR #115** (`develop -> main`, `a526f061`) đều đã **`MERGED`** (CI Purchaser Repo Guardrails `PASS`); tag `v0.3.0-g2-supervised` đã gắn trên `05afd7ca`; `[P1]` đã nghiệm thu **`APPROVED`** cho **`CKPA-120`** ngày `2026-12-18`. |
| **QA Audit & Ổn định hóa hậu G2** (`CKPA-183` / `#108`) | PR `#110`–`#115`, `60eaf15`, `0ad62fb` → `develop`; tách `BUG-05` → `CKPA-184` | **`CKPA-183` = `Done`, Issue `#108` = `CLOSED`:** Trên `develop` (`0ad62fb` / `3ffe726`), Backend PG16+Redis7+ONNX **`875 passed, 0 failed, 0 skipped`**, Worker tuần tự PG16 **`46 passed, 0 failed, 0 skipped`**, Playwright **`20/20 passed`**, live isolated `OPS 07`/`08` **`PASS`**, CI **`12/12` `SUCCESS`**. Việc chạy live `OPS 02` (`BUG-05`) đủ TPM đã tách sang **`CKPA-184`** (`To Do`, Epic G3 `CKPA-121`). |

---

## 2. Bảng Quyết toán Giờ công Tuần 4 (`242h`) theo `10` Vai trò (`RFP Mục 11`)

Đối chiếu trực tiếp định mức `PhanCongCongViec_G2.xlsx` & Epic `CKPA-85`: tổng giờ công Tuần 4 là **`242h`** (`Purchaser 126h + Supplier 116h`), **100% vai trò tuân thủ trần `<= 8h/ngày` và `14h–32h/tuần` (`<= 40h/tuần`)**.

| Vai trò | Thành viên | Phía RFP | Tasks phụ trách trong G2 (`CKPA-91..120`) | GĐ 1 (h) | GĐ 2 (h) | GĐ 3 (h) | Tổng W4 (h) | Trạng thái & Đối chiếu trần `40h/tuần` |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **`P1`** | Vắn Mỹ Vân | Purchaser | `CKPA-118` (8h), `CKPA-119` (6h) | 0 | 8 | 6 | **14h** | Đạt (`14h <= 40h`); đã `Done` 100%, PR `#114`/`#115` **`MERGED`** (`a526f061`) |
| **`P2`** | Trương Đình Hữu Tài | Purchaser | `CKPA-95` (6h), `CKPA-107` (14h), `CKPA-112` (4h) | 6 | 14 | 4 | **24h** | Đạt (`24h <= 40h`); đã `Done` 100% |
| **`P3`** | Trần Chí Kha | Purchaser | `CKPA-96` (6h), `CKPA-108` (14h), `CKPA-111` (4h), `CKPA-117` (4h) | 6 | 14 | 8 | **28h** | Đạt (`28h <= 40h`); đã `Done` 100% + merge PR `#113` |
| **`P4`** | Ngô Thị Trà My | Purchaser | `CKPA-93`/`109` (12h), `CKPA-110` (14h), `CKPA-113` (4h) | 12 | 14 | 4 | **30h** | Đạt (`30h <= 40h`); đã `Done` 100% |
| **`P5`** | Nguyễn Anh Khoa | Purchaser | `CKPA-103` (14h), `CKPA-104` (12h), `CKPA-116` (4h) | 14 | 12 | 4 | **30h** | Đạt (`30h <= 40h`); đã `Done` 100% + duyệt `QEI-01` |
| **`S1`** | Hoàng Tiến | Supplier | `CKPA-101` (8h), `CKPA-120` (6h) *(+ điều phối `CKPA-183`)* | 8 | 0 | 6 | **14h** | Đạt (`14h <= 40h`); nộp biên bản `CKPA-120` |
| **`S2`** | Trần Quốc Hưng | Supplier | `CKPA-94` (8h), `CKPA-102` (8h) | 8 | 8 | 0 | **16h** | Đạt (`16h <= 40h`); đã `Done` 100% |
| **`S3`** | Phạm Lương Yến Nhi | Supplier | `CKPA-91`/`92`/`97` (16h), `CKPA-105` (8h) | 16 | 8 | 0 | **24h** | Đạt (`24h <= 40h`); đã `Done` 100% |
| **`S4`** | Phạm Quý Hải | Supplier | `CKPA-100` (12h), `CKPA-106` (16h), `CKPA-115` (4h) | 12 | 16 | 4 | **32h** | Đạt (`32h <= 40h`, `0` ca Code `feat/`); đã ký `DEL 03` (`CKPA-115`) |
| **`S5`** | Nguyễn Ngọc Duy | Supplier | `CKPA-98` (16h), `CKPA-99` (10h), `CKPA-114` (4h) | 16 | 10 | 4 | **30h** | Đạt (`30h <= 40h`); tiếp nhận `CKPA-184` Tiền G3 |
| **TỔNG** | **10 Vai trò** | **5P + 5S** | **30 Tasks (`CKPA-91..120`)** | **98h** | **104h** | **40h** | **242h** | **`126h` Purchaser + `116h` Supplier; không vượt trần tuần** |

---

## 3. Lịch trực SLA `08:00–17:00 VN` & Lịch Khởi động Pilot G3 (`RFP Mục 10`)

1. **Lịch chuẩn RFP (không nén 20 ngày làm việc — đã ghi trong `CKPA-119`):**
   - Áp dụng quy tắc **dời ngày nghỉ lễ VN `2027-01-01 -> 2027-01-04`**: Cổng Pilot G3 (**20 ngày làm việc sử dụng có giám sát** cho `20` người dùng định danh, tối đa `5` phiên đồng thời, không nén 20 ngày làm việc nếu không có Waiver 4 bên) được ấn định khởi động chính thức từ **`2027-01-04`**.
   - *(Lưu ý đối chiếu học thuật: Trường hợp Hội đồng cần chạy tương đương mật độ quan sát sớm hơn trong cửa sổ học phần, chỉ được kích hoạt sau khi đủ `4` chữ ký `[P1]`, `[P5]`, `[S1]`, `[S4]` tại [ckpa-g3-schedule-waiver-draft.md](../g1-g2/ckpa-g3-schedule-waiver-draft.md) — `CKPA-G3-WAIVER-2026-12-18`.)*
2. **Lịch trực SLA vận hành Pilot (`08:00–17:00 Asia/Ho_Chi_Minh`, `OPS 06 >= 99.5%`):**
   - **Ca trực kỹ thuật & giám sát (`[S5]` Ngọc Duy phối hợp `[S2]`/`[S3]`):** Giám sát Celery beat `probe_ops06_uptime` (`60s`), `UsageCostMeter` (`<= 1,000` packages / `<= 2,000` LLM calls / tháng), trạng thái `pgvector` (`indexed_passages_count == active_passages_count > 0`) và xử lý sự cố trong khung `08:00–17:00 VN`.
   - **Ca trực an ninh & thu hồi (`[P5]` Anh Khoa phối hợp `[P2]`/`[P3]`):** Kiểm tra lệnh thu hồi/tombstone (`<= 300s`), `emergency-disable`, và rà soát `0%` PII/O1 rò rỉ.
   - **Kỷ luật phiên người dùng (`[P4]` `5` đại diện):** Luôn bấm **Đăng xuất** ngay khi kết thúc ca để giải phóng khe `5` concurrent sessions trong `60` phút TTL.

---

## 4. Đối soát Giấy tờ Mở Pilot (Annex F, Waiver G3 & `DEL 05` `CKPA-39`)

| Hồ sơ | Mã Jira / Đường dẫn | Trạng thái hiện tại (`2026-12-18`) | Điều kiện mở khóa / Người ký tiếp theo |
| :--- | :--- | :---: | :--- |
| **Annex F — Phân loại AI & Pháp lý G2** | `CKPA-103`, `CKPA-104`, `CKPA-116` (Purchaser `PR #82` / `main @ 618e8d4`) | **`Done`** | `[P1]`, `[P5]`, `[S1]`, `[S5]` đã hoàn tất đồng ký (`03/12/2026`); duy trì chế độ `OPTION_O1_ENABLED = False`, `LLM_ALLOW_TRAINING = False`. |
| **Biên bản Ngoại lệ Lịch trình G3** *(nếu chạy ngoài lịch `20` ngày `2027-01-04`)* | [ckpa-g3-schedule-waiver-draft.md](../g1-g2/ckpa-g3-schedule-waiver-draft.md) (`CKPA-G3-WAIVER-2026-12-18`) | **`SIGNED_BY_S1` / Chờ `[P1]`, `[P5]`, `[S4]`** | Nếu Hội đồng giữ nguyên lịch chuẩn `2027-01-04` theo `CKPA-119`, không dùng ngoại lệ; nếu chạy nén học thuật phải có đủ chữ ký `[P1]`, `[P5]`, `[S4]`. |
| **Báo giá Thương mại `DEL 05`** | `CKPA-39` (`Done` phần kỹ thuật `22/11/2026`) | **`PENDING_SUPPLIER_QUOTE`** *(bảo vệ tài chính Phần V `CKPA-119`)* | Phần cấu trúc 13 hạng mục + mô hình `Annex E` đã nghiệm thu; **bắt buộc** Supplier nộp **Bảng giá Thương mại 14 dòng đơn giá VND thực tế + VAT & Hóa đơn VAT** vào `CKPA-39` trước khi chuyển khoản giải ngân mốc `25%` G2. |

---

## 5. Sprint 6 Retrospective — Bài học & Hành động Cải tiến vào Pilot G3 (`RETRO-S6-01..05`)

### Điểm làm tốt (`What went well`)
1. **Giữ kỷ luật đóng băng & tách nhánh sạch:** Bảo vệ nguyên vẹn `main @ 05afd7c` (`v0.3.7.8-g2-rc`) cho nghiệm thu độc lập, đồng thời xử lý trọn 6 PR `#110`–`#115` + `60eaf15` trên `develop` với CI xanh `12/12`.
2. **Bảo đảm tách vai `SoD` & truy vết `Errata v2.2`:** Tách bạch rõ phần chữ ký của `[S4]` (`CKPA-115`), `[P5]` (`QEI-01`), `[P2]`/`[P3]` (`CKPA-107`/`108`) và `[P1]` (`CKPA-119`) mà không làm loãng tiêu chí Critical Control.

### Điểm cần cải thiện (`Action Items` cho Tiền G3 & Pilot G3)
| Mã | Hành động cụ thể | Phụ trách | Mốc hoàn thành |
| :--- | :--- | :---: | :--- |
| **`RETRO-S6-01`** | **Không bao giờ tin "tín hiệu xanh giả" của Eval/Benchmark:** Luôn bật gate `live_llm_exercised` (`0` LLM calls = `FAIL`) và chạy `harness.py` parser contract tests (`#111`, `#115`) trước mọi báo cáo. | `[S4]`, `[S5]` | Trước khi đóng `CKPA-184` |
| **`RETRO-S6-02`** | **Hoàn tất Tiền G3 `OPS 02` thật (`CKPA-184`) & rebuild Docker stack (`60eaf15`):** Cung cấp `EMBEDDING_API_KEY`/`OPENAI_API_KEY` + LLM ≥ `150k–200k` TPM (`SEC 04`), rebuild `backend`/`worker`, `reindex-embeddings` đạt `indexed == active > 0`, rồi mới cắt `v0.3.8-g3-rc` sau khi `CKPA-119` xong. | `[S5]`, `[S1]` | Trước phiên Pilot đầu tiên |
| **`RETRO-S6-03`** | **Khóa sạch Chinese Wall & link Markdown trong CI:** Tiếp tục kiểm tự động `Data, Docs & Chinese-Wall Contracts` trên mọi PR để không tái diễn file `eval-out-*` hoặc link `specs/` hỏng. | `[S1]`, `[S4]` | Liên tục trong G3–G4 |
| **`RETRO-S6-04`** | **Siết kiểm tra đồng nhất version client–server & fixture isolation:** Kiểm thử `pg_dump`/`pg_restore` cùng major version (`postgresql-client-16` vs PG `16.16`) và chạy tuần tự Backend → Worker pytest trên chung DB PG16. | `[S2]`, `[S5]` | Đã áp dụng (`60eaf15`) & duy trì tới G4 |
| **`RETRO-S6-05`** | **Chốt bảng giá thương mại thực tế `DEL 05` (`14` dòng VND + VAT) tại `CKPA-39`:** Hoàn thiện hồ sơ tài chính thực tế tách khỏi số minh họa Phụ lục E để mở khóa thanh toán mốc `25%` G2. | `[S1]`, `[P1]` | Trước giải ngân G2 (`CKPA-119`) |

---

## 6. Xác nhận Nộp & Nghiệm thu `CKPA-120`

| Vai trò | Họ và tên | Trạng thái | Ngày (`UTC+7`) |
| :--- | :--- | :---: | :---: |
| **`[S1]` Named Lead / Scrum Master** *(Assignee `CKPA-120`)* | **Hoàng Tiến** | **`SIGNED_SUBMITTED`** *(Nộp Sprint 6 Review, Sổ giờ `242h` W4, Lịch `2027-01-04` & Retro G2)* | `2026-12-18` |
| **`[P1]` Purchaser Sponsor / PO** *(Reporter `CKPA-120`)* | **Vắn Mỹ Vân** | **`APPROVED`** *(Nghiệm thu toàn bộ `CKPA-120`, phê duyệt đóng `CKPA-120`/`CKPA-85`/Sprint 6 trên Jira; ghi nhận bảo lưu `CKPA-184` Tiền G3, `DEL 05` `CKPA-39` và tách Waiver sang `CKPA-133`)* | `2026-12-18` |
