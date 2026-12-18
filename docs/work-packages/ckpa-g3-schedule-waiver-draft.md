# BIÊN BẢN CHẤP THUẬN ĐIỀU CHỈNH LỊCH TRÌNH CỔNG G3 (PURCHASER SCHEDULE DEVIATION / ACADEMIC PILOT EQUIVALENCE WAIVER)

> **TRẠNG THÁI:** **FINAL DRAFT v2.2 (ĐỒNG BỘ 20 PHIÊN & TIỀN G3 `CKPA-184` PASS) — `[S1]` ĐÃ KÝ (`2026-12-18`, tái xác nhận đồng bộ `2026-12-19`) | CHỜ `[P1]`, `[P5]`, `[S4]` KÝ DUYỆT CHÍNH THỨC (`3/4` CHỮ KÝ CÒN LẠI)**  
> **Mã tham chiếu:** `CKPA-G3-WAIVER-2026-12-18` | **Jira liên kết:** `CKPA-133` *(khởi chạy `CKPA-121`, giải tỏa 2 điểm bảo lưu của `[S4]` tại `CKPA-124`)*  
> **Mốc đóng băng G2 đã nghiệm thu:** `v0.3.7.8-g2-rc` / `v0.3.0-g2-supervised` (`main @ 05afd7ca`, `Errata v2.2 @ 3d9f7066`)  
> **Build triển khai Pilot G3 (Pre-G3 Stabilization + `CKPA-184` PASS):** `origin/develop @ 542f09b` *(kế thừa `v0.3.8-g3-rc @ 8b4ac34` + `PR #118` vá lỗi live `OPS 02`)* — **`OPTION_O1_ENABLED = False`, `Base Scope M` thuần túy**  
> **Đối chiếu RFP gốc:** Mục 2 (*Pilot boundaries*), Mục 8 (*Observed effort*), Mục 9 (*Release gates*), Mục 10 (*Delivery schedule and dependencies*)

---

## 1. Bối Cảnh & Xung Đột Hợp Đồng Cần Giải Quyết Minh Bạch

1. **Quy định gốc trong RFP (Mục 2, 8, 9, 10):**
   - Yêu cầu vận hành có giám sát (`G3`) kéo dài **ít nhất 20 ngày làm việc** (*"At least twenty business days supervised use... Do not compress the twenty business days"*).
   - Giữ tách biệt rành mạch giữa **Cổng `G3` (Pilot Acceptance — `25%`)** và **Cổng `G4` (Handover — `15%`)**, đồng thời tách Quyết định nghiệm thu Pilot khỏi Quyết định đầu tư mở rộng thương mại (`<= 24` tháng hoàn vốn theo `Annex E`).
   - Nghiêm cấm tự ý làm yếu chỉ tiêu nghiệm thu sau khi mở kết quả hoặc hấp thu âm thầm các sai lệch tiến độ mà không có quyết định mới bằng văn bản.
2. **Làm rõ hai điểm đồng bộ cho Kiểm toán độc lập `[S4]` (`CKPA-124`):**
   - **Điểm 1 — Thống nhất lịch trình `10 Ngày / 20 Phiên` (`P01–P20`):** Phiên bản `v2.2` này thay thế bản nháp `v2.1` cũ trên `origin/develop @ 7762284` (vốn ghi `10 Phiên / 5 ngày`), đồng bộ `100%` với Jira Live (`CKPA-121..184`, `Sprint 7–11`) và kế hoạch `KeHoach_G3_20Phien_Va_G4_2026-12-18_01-02.xlsx`:
     - **Hạn đóng học phần cứng:** Trước **`23:59 Thứ Bảy 2027-01-02`**.
     - **Entry Gate G3 (`ENTRY-01..03`, hoàn tất kỹ thuật `2026-12-18..19`):**
       - `CKPA-119` (`Done`, Purchaser `PR #114 @ 60a9d68` & `PR #115 @ a526f06` `MERGED`), `CKPA-120` (`Done`, `[P1]` duyệt `APPROVED`), `CKPA-183` (`Done`, Issue `#108` `CLOSED`).
       - **`CKPA-184` (`Done` — `PR #118 @ 542f09b`, CI `13/13 PASS`):** Hoàn tất benchmark live `OPS 02` (`5 CCU × 100 req`, `0` Sealed) trên máy chủ live `https://20.46.119.178.sslip.io` (Azure `Japan East`, `pgvector 90/90` embeddings, OpenAI `gpt-4o-mini` + `text-embedding-3-small`, `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true`) đạt `ops02_passed=true`, `live_llm_exercised=true`, **`p95=6.76s <= 25.0s`**, `failures=0`, `provider_throttling=0`, `silent_truncation=0`, max `4,519 <= 6,000` input tokens và `529 <= 900` output tokens.
       - **`CKPA-114` Live HTTP Readiness:** `3/3 PASS` (`0.189s`); bật `ckpa-ops06-probe.timer` (`60s` HTTPS) và `ckpa-ops07-backup.timer` (`02:00 VN`, retention `35` ngày, có baseline `SHA-256`).
     - **Cổng `G3` (`21` tasks + `CKPA-184` chia `3` Sprint: `Sprint 7–9`, `CKPA-121..151`):** Vận hành đủ **`10` Ngày / `20` Phiên Giám sát (`P01–P20`: `2026-12-18` đến `2026-12-27`, `2` ca/ngày — Ca 1 `00:00–12:00` & Ca 2 `12:00–24:00`)**, tổng hợp Chứng nhận độc lập `[S4]` (`CKPA-149`, `12:00 28/12`) + `DEL 03 / Annex E` (`CKPA-150`, `14:00 28/12`), và Hội đồng ký **2 Quyết định Kép G3** (`CKPA-151`) lúc **`17:00 2026-12-28`**.
       - *Sprint 7 (`2026-12-18..20`):* `8` tasks + `CKPA-184` — Entry Gate, `OPS 02` & Đợt 1 (`P01–P06`).
       - *Sprint 8 (`2026-12-21..24`):* `6` tasks — Kiểm toán giữa kỳ `10/20` phiên (`P10`), Họp Mid-Pilot Review (`P11`) & Đợt 2 (`P07–P14`).
       - *Sprint 9 (`2026-12-25..28`):* `7` tasks — Khóa sổ `P15–P20`, Chứng nhận `DEL 03` / `Annex E` & Hội đồng G3 (`17:00 28/12`).
     - **Cổng `G4` (`19` tasks thuộc `Sprint 10`, `CKPA-152..181`):** Thực thi tập trung trọn **`4` ngày** từ **`2026-12-29` đến `2027-01-01`** (tận dụng hạ tầng `OPS 07`/`OPS 08` đã hợp nhất từ PR `#110`/`#112`).
     - **Đóng học phần (`Sprint 11`, `2027-01-02`):** Nộp báo cáo tổng kết cuối & hoàn tất đóng môn **trước `23:59 Thứ Bảy 2027-01-02`**.
   - **Điểm 2 — Minh bạch mốc mã nguồn giữa G2 Freeze (`v0.3.7.8-g2-rc`) và Live Pilot Build (`542f09b`):**
     - Mốc nghiệm thu G2 bất biến là **`v0.3.7.8-g2-rc`** / **`v0.3.0-g2-supervised`** (`05afd7ca`).
     - Build chạy Pilot G3 thực tế trên máy chủ `https://20.46.119.178.sslip.io` là **`origin/develop @ 542f09b`** (`v0.3.8-g3-rc @ 8b4ac34` gồm PR `#110`–`#116` xử lý `CKPA-183` + PR `#118` xử lý `CKPA-184` `OPS 02` live).
     - Toàn bộ `git diff 05afd7ca..542f09b` được khai báo công khai làm đầu vào trực tiếp cho kiểm toán diff & xác định phạm vi retest độc lập của `[S4]` tại G4 (`CKPA-153` / `CKPA-155`). Sau mốc `542f09b`, áp dụng **Code Freeze cứng** (chỉ mở nhánh `ops/`, `verify/`, `policy/`, `data/`, `sec/`, `docs/`; cấm `feat/` trong suốt `P01–P20`).

---

## 2. Điều Khoản Ngoại Lệ Đề Xuất (Không Làm Yếu Chỉ Tiêu Chất Lượng)

Để tuân thủ nguyên tắc *"Do not silently compress; missed/deviated targets require a documented decision"* của RFP Mục 9–10 và Hiến pháp dự án (`CONST-VII`), Bên mua (`[P1]`) và Đội cung cấp (`[S1]`) thống nhất các điều kiện ràng buộc sau khi phê duyệt ngoại lệ lịch trình học thuật:

1. **Bảo toàn 100% Chỉ tiêu Định lượng & Kiểm soát (`No Metric Dilution`):**
   - Không giảm ngưỡng `>= 20%` tiết kiệm nỗ lực trung bình có đối chứng công bằng (`Arm A` thủ công vs `Arm B` CKPA trên cùng kho tài liệu đã làm sạch — `14/14` tệp `SHA-256` khóa sổ từ `CKPA-117`/`CKPA-124`).
   - Giữ **`0` dung sai** với `4` Critical Controls (`0` unauthorized disclosure, `0` fabricated critical field, `0` false approval, `0` guidance từ chính sách `withdrawn`/`scheduled`), giữ **`OPTION_O1_ENABLED = False`** (`Base Scope M`).
   - Không gộp hoặc cắt bớt các kiểm định `G4` (`OPS 07` Backup/Restore `RTO <= 4h` + Replay `35d`, `OPS 08` Open Exit Export + Neutral Reader + Test cạn trần, `DEL 04` Handover, `Annex C` Purge).
2. **Bù đắp mật độ mẫu quan sát (`Equivalent Observation Volume`) & Tách vai `SoD`:**
   - Trong cửa sổ **`10` Ngày / `20` Phiên (`2026-12-18..2026-12-27`)**, đúng **`05` Purchaser Representative Users** (`SN-USR-01..05`: `[P4]` Trà My, `[P1]` Mỹ Vân, `[P2]` Hữu Tài, `[P3]` Chí Kha, `[P5]` Anh Khoa — **`100%` ngoài `S1–S5`, `0% S3`, `0% S4`**) ghi nhận đầy đủ nhật ký nỗ lực qua `PilotEffortLog` (`POST /api/v1/audit/effort-logs`, tách bạch `arm_a_manual` và `arm_b_ckpa` theo bảng ngẫu nhiên hóa cân bằng `50/50` của `[S4]` tại `CKPA-124`, đủ `6` thành phần thời gian `T1..T6`, đếm mỗi `distinct_task_id` đúng `1` lần kể cả ca bỏ dở/hold/fallback) để thống kê trung vị, trung bình, độ phủ và khoảng bất định (`uncertainty`).
   - `[S4]` Phạm Quý Hải giữ tuyệt đối **`0` ca trực vận hành**, không sửa mã nguồn, chỉ kiểm toán `read-only` và báo cáo trực tiếp `[P1]`.
   - Toàn bộ log `uptime-probe` `60s` (`OPS 06`) trong suốt `20` phiên phải được ghi nhận liên tục (`>= 99,5%`) và tính cả thời gian gián đoạn từ nhà cung cấp AI.
3. **Phân tách Quyết định Đầu tư & Nghiệm thu Bàn giao (Mục 9 RFP):**
   - Việc nghiệm thu sản phẩm phần mềm Pilot theo lịch học thuật (`G3` Deliverable Acceptance — `25%`) tách biệt hoàn toàn với quyết định đầu tư mở rộng thương mại thực tế tại Song Nhật (`<= 24` tháng hoàn vốn theo `Annex E`); báo cáo `DEL 03` (`CKPA-150`) và biên bản Hội đồng G3 (`CKPA-151`) bắt buộc ghi rõ **giới hạn ngoại lệ học thuật `10` Ngày / `20` Phiên** và khuyến nghị chạy tiếp đủ `20` ngày làm việc trước mọi quyết định mở rộng sản xuất.

---

## 3. Khung Phê Duyệt Chính Thức (`4` Chữ Ký — Ký Duyệt Trước Khi Chốt `CKPA-133 -> Done`)

> **Nguyên tắc No-Mock:** Tuyệt đối không giả lập chữ ký của `[P1]`, `[P5]`, `[S4]`. Các ô chưa ký giữ nguyên trạng thái `PENDING SIGNATURE` cho đến khi từng cá nhân xác nhận ký trên Jira `CKPA-133` / PR tương ứng.

| Vai trò | Đại diện | Nội dung xác nhận | Trạng thái | Ngày ký (`UTC+7`) |
|---|---|---|---|---|
| **Purchaser Sponsor (`[P1]`)** | Vắn Mỹ Vân | Phê duyệt ngoại lệ cửa sổ `G3` (`10` Ngày / `20` Phiên `P01–P20`: `2026-12-18..27`, chốt `28/12`) kèm điều kiện bù mật độ mẫu, build `542f09b` & tách Quyết định Kép G3 | `PENDING SIGNATURE` | `____-__-__` |
| **Privacy & Security Owner (`[P5]`)** | Nguyễn Anh Khoa | Xác nhận không nới lỏng `SEC 01–08`, giữ `OPTION_O1_ENABLED = False`, `LLM_ALLOW_TRAINING = False`, `ZDR = True` trên máy chủ Pilot `Japan East` | `PENDING SIGNATURE` | `____-__-__` |
| **Supplier Project Lead (`[S1]`)** | Hoàng Tiến | Cam kết vận hành `Sprint 7–11` trên build đóng băng `542f09b` (`CKPA-184` PASS, Code Freeze), hoàn tất đóng môn trước `23:59 02/01/2027` và không cắt giảm tiêu chí `G3`/`G4` | `SIGNED_BY_S1` | `2026-12-18` *(tái xác nhận `v2.2`: `2026-12-19`)* |
| **Independent Quality Lead (`[S4]`)** | Phạm Quý Hải | Xác nhận đã giải tỏa 2 điểm bảo lưu `CKPA-124` (Waiver `20` phiên & ghi nhận diff `05afd7ca..542f09b`), giữ `0` ca trực SoD & không làm yếu chỉ tiêu | `PENDING SIGNATURE` | `____-__-__` |
