# DỰ THẢO BIÊN BẢN CHẤP THUẬN ĐIỀU CHỈNH LỊCH TRÌNH CỔNG G3 (PURCHASER SCHEDULE DEVIATION / ACADEMIC PILOT EQUIVALENCE WAIVER)

> **TRẠNG THÁI:** **DRAFT v2.1 — `[S1]` ĐÃ KÝ (`2026-12-18`) | CHỜ `[P1]`, `[P5]`, `[S4]` KÝ DUYỆT TRƯỚC PHIÊN `P01` *(NẾU ÁP DỤNG NGOẠI LỆ THAY LỊCH CHUẨN `2027-01-04`)* **
> **Mã tham chiếu:** `CKPA-G3-WAIVER-2026-12-18` | **Mốc đóng băng nền:** `v0.3.7.8-g2-rc` (`OPTION_O1_ENABLED = False`, `Base Scope M`)  
> **Liên kết Spec-Kit:** `specs/007-g3-g4-jira-rollout/spec.md`, `.specify/memory/constitution.md` (`CONST-VII`)  
> **Đối chiếu RFP gốc:** Mục 2 (*Pilot boundaries*), Mục 8 (*Observed effort*), Mục 9 (*Release gates*), Mục 10 (*Delivery schedule and dependencies*)

---

## 1. Bối Cảnh & Xung Đột Hợp Đồng Cần Giải Quyết Minh Bạch

1. **Quy định gốc trong RFP (Mục 2, 8, 9, 10):**
   - Yêu cầu vận hành có giám sát (`G3`) kéo dài **ít nhất 20 ngày làm việc** (*"At least twenty business days supervised use... Do not compress the twenty business days"*).
   - Giữ tách biệt rành mạch giữa **Cổng `G3` (Pilot Acceptance)** và **Cổng `G4` (Handover)**.
   - Nghiêm cấm tự ý làm yếu chỉ tiêu nghiệm thu sau khi mở kết quả hoặc hấp thu âm thầm các sai lệch tiến độ mà không có quyết định mới bằng văn bản.
2. **Thực trạng lịch trình cập nhật trên Jira (`CKPA-121..181` & `Sprints 7–11`):**
   - Do hạn kết thúc học phần là **Chủ nhật `2027-01-03`**, Cổng G2 hoàn tất nghiệm thu vào **`2026-12-17/18`** (`v0.3.7.8-g2-rc` + `Errata v2.2`), và cần chốt Weekly Report các ngày Thứ Bảy (`2026-12-19`, `2026-12-26`, `2027-01-02`):
     - **Entry Gate G3 (Cập nhật `2026-12-18`):** Đã hoàn tất PR `#113` (`MERGED @ 618e8d4`), `CKPA-183` (`Done`), Issue `#108` (`CLOSED`), 6 PR `#110`–`#115` + `60eaf15` + `0ad62fb` trên Build `develop`, tách `BUG-05` sang `CKPA-184` (Tiền G3) và nộp hồ sơ `CKPA-120`; đang chờ merge Purchaser **PR #114** (`CKPA-119`, `[P1]` đã ký `8f2c48c`), duyệt `CKPA-120`, chốt 5 Purchaser Rep Users, chạy readiness `CKPA-184` & bật probe `60s`.
     - **Cổng `G3` (`21` tasks chia 3 Sprint: `Sprint 7–9`, `CKPA-121..151`):** Vận hành **10 Phiên Giám sát (`P01–P10`: `2026-12-19` đến `2026-12-23`, 2 ca/ngày)**, tổng hợp chứng nhận `[S4]` & `DEL 03 / Annex E` ngày **`2026-12-24`**, và Hội đồng ký 2 Quyết định Kép G3 ngày **`2026-12-25`**.
       - *Sprint 7 (`2026-12-18..20`):* `8` tasks — Entry Gate & Đợt 1 (`P01–P04`).
       - *Sprint 8 (`2026-12-21..22`):* `6` tasks — Kiểm toán giữa kỳ `5/10` phiên, Họp Mid-Pilot Review (`P06`) & Đợt 2 (`P05–P08`).
       - *Sprint 9 (`2026-12-23..25`):* `7` tasks — Khóa sổ `P09–P10`, Chứng nhận `DEL 03` / `Annex E` & Hội đồng G3 (`25/12`).
     - **Cổng `G4` (`19` tasks thuộc `Sprint 10`, `CKPA-152..181`):** Thực thi trọn **`7` ngày** từ **`2026-12-26` đến `2027-01-01`** (tận dụng hạ tầng `OPS 07`/`OPS 08` đã hợp nhất từ PR `#110`/`#112`).
     - **Đóng học phần (`Sprint 11`, `2027-01-02..03`):** Buffer nộp báo cáo tổng kết cuối (`2027-01-02`) và hoàn tất đóng môn (`2027-01-03`).

---

## 2. Điều Khoản Ngoại Lệ Đề Xuất (Không Làm Yếu Chỉ Tiêu Chất Lượng)

Để tuân thủ nguyên tắc *"Do not silently compress; missed/deviated targets require a documented decision"* của RFP Mục 9–10 và Hiến pháp dự án (`CONST-VII`), Bên mua (`[P1]`) và Đội cung cấp (`[S1]`) thống nhất các điều kiện ràng buộc sau nếu phê duyệt ngoại lệ lịch trình học thuật:

1. **Bảo toàn 100% Chỉ tiêu Định lượng & Kiểm soát (`No Metric Dilution`):**
   - Không giảm ngưỡng `>= 20%` tiết kiệm nỗ lực trung bình có đối chứng công bằng (`Arm A` thủ công vs `Arm B` CKPA trên cùng kho tài liệu đã làm sạch).
   - Không gộp hoặc cắt bớt các kiểm định `G4` (`OPS 07` Backup/Restore `RTO <= 4h` + Replay `35d`, `OPS 08` Open Exit Export + Neutral Reader + Test cạn trần, `DEL 04` Handover, `Annex C` Purge).
2. **Bù đắp mật độ mẫu quan sát (`Equivalent Observation Volume`):**
   - Trong cửa sổ **10 Phiên / 5 ngày (`2026-12-19..2026-12-23`)**, 05 nhân viên đại diện (`[P4]`, `100%` ngoài `S1–S5`, `0% S3`) phải ghi nhận đầy đủ nhật ký nỗ lực qua `PilotEffortLog` (`POST /api/v1/audit/effort-logs`, tách bạch `arm_a_manual` và `arm_b_ckpa`, đủ 6 thành phần thời gian, đếm mỗi nhiệm vụ duy nhất một lần kể cả ca bỏ dở/fallback) để thống kê trung vị, trung bình, độ phủ và khoảng bất định (`uncertainty`).
   - Toàn bộ log `uptime-probe` `60s` (`OPS 06`) trong suốt 10 phiên phải được ghi nhận liên tục (`>= 99,5%`) và tính cả thời gian gián đoạn từ nhà cung cấp AI.
3. **Phân tách Quyết định Đầu tư & Nghiệm thu Bàn giao (Mục 9 RFP):**
   - Việc nghiệm thu sản phẩm phần mềm Pilot theo lịch học thuật (`G3` Deliverable Acceptance — `25%`) tách biệt hoàn toàn với quyết định đầu tư mở rộng thương mại thực tế tại SongNhat (`<= 24` tháng hoàn vốn theo Annex E); báo cáo `DEL 03` và biên bản `CKPA-151` phải ghi rõ **giới hạn ngoại lệ học thuật 10 Phiên** và khuyến nghị chạy tiếp đủ 20 ngày làm việc trước mọi quyết định mở rộng sản xuất.

---

## 3. Khung Phê Duyệt Chính Thức (Ký Duyệt Trước Khi Mở `P01`)

| Vai trò | Đại diện | Nội dung xác nhận | Trạng thái | Ngày ký (`UTC+7`) |
|---|---|---|---|---|
| **Purchaser Sponsor (`[P1]`)** | Vắn Mỹ Vân | Phê duyệt ngoại lệ cửa sổ `G3` (`10 Phiên: 2026-12-19..23`, chốt `25/12`) kèm điều kiện bù mật độ mẫu & tách quyết định đầu tư | `PENDING SIGNATURE` | `____-__-__` |
| **Privacy & Security Owner (`[P5]`)** | Nguyễn Anh Khoa | Xác nhận không nới lỏng `SEC 01–08` / phê duyệt bảo mật trước dữ liệu Pilot | `PENDING SIGNATURE` | `____-__-__` |
| **Supplier Project Lead (`[S1]`)** | Hoàng Tiến | Cam kết vận hành `Sprint 7–10` (`v0.3.7.8-g2-rc` / Tiền G3 `develop`) đúng lịch và không cắt giảm tiêu chí chất lượng `G3`/`G4` | `SIGNED_BY_S1` | `2026-12-18` |
| **Independent Quality Lead (`[S4]`)** | Phạm Quý Hải | Giữ `0` ca trực SoD, ghi nhận sai lệch lịch trình trong `DEL 03` & không làm yếu chỉ tiêu | `PENDING SIGNATURE` | `____-__-__` |
