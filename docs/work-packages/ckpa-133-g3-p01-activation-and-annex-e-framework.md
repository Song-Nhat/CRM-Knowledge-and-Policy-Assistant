# BIÊN BẢN KÍCH HOẠT CỔNG G3 (PHIÊN `P01`) & KHUNG THEO DÕI `DEL 03` / `ANNEX E` (`CKPA-133`)

> **TRẠNG THÁI:** **READY_FOR_SIGNOFF — `[S1]` ĐÃ HOÀN TẤT 100% KỸ THUẬT, ENTRY GATE `ENTRY-01..03`, CODE FREEZE & KHUNG `DEL 03 / ANNEX E` | CHỜ `3` CHỮ KÝ WAIVER (`[P1]`, `[P5]`, `[S4]`) & ĐỒNG KÝ KÍCH HOẠT `P01` CỦA `[P1]`**  
> **Dự án:** SongNhat CRM Knowledge and Policy Assistant (`CKPA`)  
> **Mã Jira:** `CKPA-133` (`[G3][S7][P01] Ký Waiver 20 Phiên, Khởi chạy G3 & Khung Annex E`) | **Parent Epic:** `CKPA-121` | **Sprint:** `Sprint 7` (`18–20/12/2026`)  
> **Phụ trách (Assignee):** `[S1]` Hoàng Tiến *(Named Lead / Scrum Master — Nhóm `N1`)* | **Đồng kích hoạt & Nghiệm thu:** `[P1]` Vắn Mỹ Vân *(Purchaser Sponsor / PO — Nhóm `N1`)*  
> **Tiêu chí Cổng G3:** `G3-AC01`, `G3-AC06` (**Mandatory `M` Base Scope — `OPTION_O1_ENABLED = False`**)  
> **Tham chiếu RFP:** Mục 2 (*Pilot boundaries*: `20` named users, `5` concurrent sessions, caps `1.000/2.000`, `<= 8` passages, `<= 6.000` chars, `<= 2` calls, `<= 6.000` in / `<= 900` out tokens), Mục 9–10 (*Release gates & Delivery schedule*), `DEL 03`, `Annex E` (`150.000 VND/h`, `3` phút `7->4p`, `3` tháng ramp-up `21/36`, hòa vốn `458`, hoàn vốn 24th `1.240` hoặc `3,68p`, trần `64,8M`), `VN 06`  
> **Ngày lập hồ sơ:** `2026-12-19` (`Asia/Ho_Chi_Minh`, `UTC+7`)  
> **Mở khóa trực tiếp:** `CKPA-122`, `CKPA-124`, `CKPA-125`, `CKPA-126` *(đã được mở khóa đầu vào từ `CKPA-184 = Done`)*

---

## 1. Bảng Đối Soát Hoàn Tất Entry Gate G3 (`ENTRY-01..03`)

Toàn bộ hạng mục kỹ thuật, dữ liệu và hạ tầng của `ENTRY-01..03` đã được xác minh trực tiếp bằng bằng chứng thật trên GitHub, Jira và máy chủ live Azure `Japan East` (`https://20.46.119.178.sslip.io`):

| Mã kiểm soát | Hạng mục điều kiện mở cổng G3 | Bằng chứng xác minh thực tế (`2026-12-18..19`) | Trạng thái |
| :---: | :--- | :--- | :---: |
| **`ENTRY-01A`** | Chốt nốt Cổng G2 (`CKPA-119`, `CKPA-120`, `CKPA-183`) | `CKPA-119` (`Done`, Purchaser `PR #114 @ 60a9d68` & `PR #115 @ a526f06` `MERGED`), `CKPA-120` (`Done`, `[P1]` duyệt `APPROVED`), `CKPA-183` (`Done`, Issue `#108` `CLOSED`). Tag G2 bất biến: `v0.3.7.8-g2-rc` / `v0.3.0-g2-supervised` (`05afd7ca`). | **PASS (DONE)** |
| **`ENTRY-01B`** | Hoàn tất Tiền G3 `CKPA-184` (`OPS 02` live `5 CCU × 100 req`) | `CKPA-184` = **`Done`** (`PR #118 @ 542f09b`, CI **`13/13 PASS`**). Báo cáo live [`CKPA-99_OPS02_Benchmark_p95_5Users_Report.md`](../../ops/evidence/pre-g3-benchmarks/CKPA-99_OPS02_Benchmark_p95_5Users_Report.md): `ops02_passed=true`, `live_llm_exercised=true`, **`p95=6.755s <= 25.0s`**, `max=7.010s`, `answered=67`, `holds=23`, `refused=10`, **`failures=0`**, **`provider_throttling=0`**, **`silent_truncation=0`**, max `4,519 <= 6,000` input tokens, max `529 <= 900` output tokens, `0` Sealed cases. | **PASS (DONE)** |
| **`ENTRY-01C`** | Khóa **Code Freeze** & Minh bạch build Pilot (`542f09b`) | Máy chủ live chạy đúng `origin/develop @ 542f09b` (`git status` sạch, `7/7` container `healthy`/`Up`, `ENABLE_O1_CONTEXT_IMPORT=false`, `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true`, `LLM_TELEMETRY_ENABLED=false`). Mọi diff `05afd7ca..542f09b` được khai báo minh bạch cho `[S4]` tại `CKPA-124` và G4 `CKPA-153`. Khóa Code Freeze (xem Mục 2). | **PASS (LOCKED)** |
| **`ENTRY-02`** | Biên bản Ngoại lệ Lịch trình `20` Phiên (`CKPA-G3-WAIVER-2026-12-18`) | Đã đồng bộ lên **`v2.2`** tại [ckpa-g3-schedule-waiver-draft.md](./ckpa-g3-schedule-waiver-draft.md) (khớp `100%` cửa sổ `10` Ngày / `20` Phiên `P01–P20`, giải tỏa cả `2` điểm bảo lưu của `[S4]` trong `CKPA-124`). **`[S1]` đã ký** (`2026-12-18`, tái xác nhận `v2.2` `2026-12-19`). | **PENDING `3/4` SIGNATURES** *(`[P1]`, `[P5]`, `[S4]`)* |
| **`ENTRY-03A`** | Chốt danh sách `5` Purchaser Rep Users (`0% S1–S5`) & `20` Named Users | Khóa cứng `5/5` Purchaser Rep Users (`SN-USR-01..05` — `100%` nhân sự Song Nhật, `0% S1–S5`, `0% S3`, `0% S4`) khớp `CKPA-109`, `CKPA-113` (`5/5` đã ký thật) và `CKPA-124`; `20/20` Named Users đã seed sẵn trên PostgreSQL live (xem Mục 3). | **PASS (LOCKED)** |
| **`ENTRY-03B`** | Readiness `CKPA-114`, `pgvector 90/90`, Probe `OPS 06` (`60s`) & Backup `OPS 07` (`35d`) | `CKPA-114` live HTTPS `3/3 PASS` (`0.189s`); corpus 3 họ (`11` docs, `93` passages accepted + `3` quarantined `PAS-040/066/082`, `40` critical fields); **`90/90` (`100%`)** passages đã đánh chỉ mục `pgvector` (`text-embedding-3-small`, `1536d`) + ONNX Stage-1 prewarm `ok`; `ckpa-ops06-probe.timer` (`60s` HTTPS) & `ckpa-ops07-backup.timer` (`02:00 VN`, retention `35d`, baseline `668K` `SHA-256: d519a816...`) đang hoạt động. | **PASS (LIVE)** |

---

## 2. Xác Nhận Khóa Code Freeze & Môi Trường Live Pilot G3

### 2.1. Thông số đóng băng máy chủ Live Pilot (`2026-12-19`)

| Hạng mục | Cấu hình xác minh thực tế trên VM Live | Ngưỡng / Yêu cầu RFP |
| :--- | :--- | :--- |
| **Endpoint HTTPS chính thức** | `https://20.46.119.178.sslip.io` *(Let's Encrypt TLS hợp lệ tới `2027-03-18`, Azure `Japan East`, `Standard_B2s_v2`: `2 vCPU / 8 GiB RAM + 4 GiB Swap`, `64 GiB SSD`)* | TLS `SEC 06`, tách biệt Test/Prod |
| **Commit chạy Live & Trạng thái Git** | `origin/develop @ 542f09b` (`git status` sạch; `7/7` container `Up/healthy`) | Diff khai báo minh bạch `05afd7ca..542f09b` |
| **Phạm vi & Cờ An toàn (`M` / `SEC 04`)** | `ENABLE_O1_CONTEXT_IMPORT=false`, `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true`, `LLM_TELEMETRY_ENABLED=false`, `answer_streaming_enabled=false`, `timezone=Asia/Ho_Chi_Minh` | Base Scope `M` thuần túy (`O1 = OFF`), `SEC 04` ZDR/No-Training |
| **Model & Giới hạn Mục 2** | `gpt-4o-mini` + `text-embedding-3-small` (`1536d`); `<= 8` passages, `<= 6.000` chars, `<= 2` calls/gói, `<= 6.000` in / `<= 900` out tokens, `<= 1.000` packages/tháng, `<= 2.000` calls/tháng, `<= 20` named users, `<= 5` concurrent sessions | Khớp `100%` Mục 2 & `OPS 08` |
| **Kho Tri Thức & `pgvector`** | `11` documents (`<= 30`), `9` policy_versions, `93` passages accepted (`<= 300`, trong đó `90/90` active đã index `pgvector` `100%`), `3` quarantined (`PAS-040`, `PAS-066`, `PAS-082` — `DAT 08`), `40` critical fields (`<= 50`) | `Same Cleaned Corpus 14/14 SHA-256 MATCH` (`CKPA-117`/`CKPA-124`) |
| **Giám sát & Sao lưu (`OPS 06` / `OPS 07`)** | `ckpa-ops06-probe.timer` (`60s` HTTPS external) + Celery Beat `probe_ops06_uptime` (`60s`); `ckpa-ops07-backup.timer` (`02:00 VN`, retention `35` ngày, backup gốc `ckpa_pg_20261219_060605.dump` `668K`) | `OPS 06 >= 99.5%`, `OPS 07` retention `35d` |
| **Làm sạch đồng hồ tiền Pilot (`P01 Clean Baseline`)** | Lưu trữ snapshot đầy đủ của đợt chạy benchmark Tiền G3 `CKPA-184` (`301` dòng `usage_cost_meters`, `285` `answer_packages` từ các lượt test `REQ-001..100` ngày `19/12 06:06–06:22`), đồng thời đặt sạch bảng chạy Pilot G3 (`answer_packages`, `answer_citations`, `usage_cost_meters`, `pilot_effort_logs` = **`0`**) và xoay log probe sang cửa sổ Pilot G3 sạch trước giờ mở ca `P01`/`P03` để **`1.000` packages / `2.000` calls** và `OPS 06 >= 99,5%` của `20` phiên chỉ phản ánh lưu lượng Pilot thật *(mục `CKPA-184` đã lưu riêng trong `ops/evidence/pre-g3-benchmarks/CKPA-99_OPS02_Benchmark_Log.json` và bản dump sao lưu)*. | Minh bạch mẫu số Pilot `N` & `OPS 06 / OPS 08` |

### 2.2. Quy tắc Code Freeze bắt buộc trong suốt `20` Phiên (`P01–P20`)

1. **Các nhánh được phép mở trong G3:** Chỉ chấp nhận nhánh có tiền tố **`ops/`**, **`verify/`**, **`policy/`**, **`data/`**, **`sec/`**, **`docs/`** để lưu bằng chứng vận hành, đối soát CSV, kiểm toán độc lập và tài liệu `DEL 03`.
2. **Các nhánh bị KHÓA CỨNG trong G3:** **CẤM mở nhánh `feat/`** thay đổi tính năng/luồng ứng dụng trong suốt `P01–P20`.
3. **Ngoại lệ vá lỗi khẩn (`SEC 08`):** Chỉ được mở `fix/` / `hotfix/` nếu phát sinh lỗi chặn vận hành hoặc lỗi Critical Control, và **bắt buộc** có phê duyệt bằng văn bản của `[P1]` + `[P5]` cùng tái kiểm thử độc lập của `[S4]` theo `SEC 08`.
4. **Ràng buộc `SoD` 5 nhóm trực (`N1–N5`) + QA độc lập:**
   - `5` nhóm trực luân phiên đúng vòng xoay `N1 → N3 → N2 → N4 → N5` (`4` chu kỳ = `20` phiên = `10` Ca 1 + `10` Ca 2, mỗi nhóm `4` ca).
   - **`[S4]` Phạm Quý Hải = `0` ca trực vận hành**, không sửa code, chỉ đọc (`read-only`) và báo cáo trực tiếp `[P1]`.

---

## 3. Chốt Danh Sách Đích Danh `5` Purchaser Representative Users (`0% S1–S5`) & Ánh Xạ Tài Khoản Live

Đối chiếu thống nhất giữa `CKPA-109` (`20_named_users_and_5_rep_users_matrix.csv`), `CKPA-113` (`5/5` đã ký thật cam kết Citation-First & Observed Effort `T1..T6`), `CKPA-124` (lịch ngẫu nhiên hóa `50/50` Arm A/B của `[S4]`) và bảng `users` đã seed trên PostgreSQL live (`20/20` Named Users):

| STT | Mã NSD (`CKPA-109`) | Account ID trên Hệ thống Live | Mã RFP | Họ và tên | Vai trò RBAC trên Live IAM | Phạm vi Họ Chính sách | Thuộc Supplier `S1–S5`? | Trạng thái Đào tạo (`CKPA-113`) |
| :---: | :---: | :--- | :---: | :--- | :---: | :--- | :---: | :---: |
| **1** | `SN-USR-01` | `p4-tra-my` | **`[P4]`** | **Ngô Thị Trà My** *(Lead Rep User)* | `reader` | `POL-001`, `POL-002`, `POL-003` | **KHÔNG (`FALSE`)** | Đã ký thật (`#10509` / Trainer) |
| **2** | `SN-USR-02` | `p1-my-van` | **`[P1]`** | **Vắn Mỹ Vân** *(Purchaser Sponsor)* | `policy_owner`, `reader` | `POL-001`, `POL-002`, `POL-003` | **KHÔNG (`FALSE`)** | Đã ký thật (Jira `#10509`) |
| **3** | `SN-USR-03` | `p2-huu-tai` | **`[P2]`** | **Trương Đình Hữu Tài** *(Policy Owner)* | `policy_owner` | `POL-001`, `POL-002` | **KHÔNG (`FALSE`)** | Đã ký thật (Jira `#10513`) |
| **4** | `SN-USR-04` | `p3-chi-kha` | **`[P3]`** | **Trần Chí Kha** *(Data Steward)* | `steward` | `POL-001`, `POL-002`, `POL-003` | **KHÔNG (`FALSE`)** | Đã ký thật (Jira `#10503`) |
| **5** | `SN-USR-05` | `p5-anh-khoa` | **`[P5]`** | **Nguyễn Anh Khoa** *(Privacy & Security)* | `administrator`, `privacy_security_owner` | `POL-001`, `POL-002`, `POL-003` | **KHÔNG (`FALSE`)** | Đã ký thật (`CKPA-113`) |

- **Xác nhận `SoD` cứng:** `5/5` (`100%`) thuộc Bên Mua Song Nhật; **`0%` `[S1]–[S5]`** (`0%` `[S3]`, `0%` `[S4]`). `[S1]` Hoàng Tiến chỉ hỗ trợ kỹ thuật L1 ở nhóm `N2` và **tuyệt đối không** nhập/sửa hộ `PilotEffortLog`.
- **15 suất còn lại (`20` Named Users tổng):** Đã seed đủ trên DB live (gồm `3` Policy Substitute, `2` Record Steward, `5` Staff Reader `p4-staff-*` và `5` tài khoản kỹ thuật/kiểm toán `s1..s5` tách quyền theo `SEC 01`; `15` suất nghiệp vụ Song Nhật mở rộng `SN-USR-06..20` giữ trạng thái `RESERVED_CAPACITY_SLOT` theo Scope Clarification `CKPA-113` được `[P1]` phê duyệt `#10589`).
- **Kỷ luật phiên đồng thời (`<= 5` concurrent sessions):** Người dùng bấm **Đăng xuất** ngay sau mỗi lượt kiểm thử/nhập liệu để giải phóng khe `5` phiên đồng thời (TTL `60` phút).

---

## 4. Khung Theo Dõi Số Lượng Nhiệm Vụ Duy Nhất `N`, Chi Phí Thực Tế & Tham Số Chuẩn `DEL 03 / Annex E`

> **QUY TẮC TRÌNH BÀY BẮT BUỘC (`RFP Mục 12–13` & `Annex E`):**
> - Toàn bộ các con số trong **Phụ lục E RFP** (`150.000 VND/giờ`, `3` phút tiết kiệm `7 -> 4` phút, `100 triệu VND` đầu tư NCC minh họa, `2 triệu VND/tháng` cố định, `500 VND/gói` biến đổi, `9 triệu VND` + `8h/tháng` công chủ sở hữu, hoàn vốn `24,2 / 33,3 / 53,0` tháng, hòa vốn `458`, hoàn vốn 24th `1.240` hoặc `3,68` phút, trần kịch bản `64,8 triệu VND`) là **KỊCH BẢN KIỂM THỬ SỨC CHỊU ĐỰNG MINH HỌA (`RFP_ILLUSTRATION_NOT_QUOTE`)** — tuyệt đối **không** được nâng cấp thành ngân sách, báo giá thương mại hay ROI đã duyệt của Song Nhật.
> - **Tách bạch `Capacity Value` vs `Cash Savings`:** Thời gian giải phóng của nhân viên chỉ là **Giá trị năng lực (`Capacity Value`)**, chỉ trở thành **Tiết kiệm tiền mặt (`Cash Savings`)** khi chi tiêu thực tế của công ty giảm.
> - **Loại trừ tuyệt đối lợi ích cấm (`0 VND`):** Không được cộng bất kỳ giá trị tiền tệ nào cho **`avoided penalty`** (tiền phạt tránh được), **`retained customer`** (giữ chân khách hàng) hay **`extra sales`** (doanh số tăng thêm).

### 4.1. Bộ tệp khung theo dõi `DEL 03 / Annex E` đã thiết lập cho `CKPA-133`

Khung theo dõi được xuất đồng bộ ở cả **CSV máy đọc** (trong kho Git này để kiểm thử tự động & đối chiếu với `[S4]` tại `P06` / `P10` / `P20`) và **Workbook Excel có công thức tự động** (nộp kèm hồ sơ quản trị):

| Tệp khung theo dõi (`docs/work-packages/g3/ckpa-133/`) | Mục đích & Nội dung khóa cứng | Người cập nhật / Đối chiếu |
| :--- | :--- | :--- |
| [`ckpa-133-annex-e-parameters-and-stress-test.csv`](./g3/ckpa-133/ckpa-133-annex-e-parameters-and-stress-test.csv) | Khóa `100%` công thức chuẩn `Annex E` (`ANXE-01..08` gắn nhãn `RFP_ILLUSTRATION_NOT_QUOTE`) + dòng so sánh thực tế `G3_ACTUAL_PENDING` tách bạch `Capacity Value` vs `Cash Savings` & cấm lợi ích loại trừ (`0 VND`). | `[S1]` lập, `[S4]` & `[P1]` đối chiếu |
| [`ckpa-133-pilot-n-and-actual-cost-ledger.csv`](./g3/ckpa-133/ckpa-133-pilot-n-and-actual-cost-ledger.csv) | Sổ theo dõi theo phiên (`P01–P20`) gồm: số nhiệm vụ duy nhất `N` (`distinct_task_id`, gồm `hold`/`fallback`/`unused`), `packages`, `llm_calls`, token `in/out`, chi phí API LLM/Embedding thực tế (`USD` & `VND`), chi phí hạ tầng Azure VM (`USD` & `VND`), giờ công duy trì nội bộ **`[P2]` + `[P3]`** (`150.000 VND/h`), và cờ phân tách `Capacity` vs `Cash`. Đã nạp bản ghi thật đầu tiên của `[P3]` Ngày 1 (`P01–P02`: **`2.50h` = `375.000 VND`** từ `CKPA-129` PR `#117`). | `[S1]` tổng hợp từ `[S5]`, `[S3]`, `[P4]`, `[P2]`, `[P3]`; `[S4]` kiểm toán `P06`/`P10`/`P20` |
| [`ckpa-133-5-rep-users-and-entry-gate-checklist.csv`](./g3/ckpa-133/ckpa-133-5-rep-users-and-entry-gate-checklist.csv) | Bảng kiểm chứng máy đọc `ENTRY-01..03`, `5` Purchaser Rep Users (`0% S1–S5`), mốc build `542f09b`, cờ `O1=False` & chữ ký Waiver. | `[S1]`, `[P1]`, `[P4]`, `[S4]`, `[P5]` |

### 4.2. Bảng tham số & ngưỡng chuẩn `Annex E` khóa làm chuẩn đối chiếu `DEL 03` (`G3-AC06`)

| Mã tham số | Chỉ tiêu / Kịch bản `Annex E` | Giá trị chuẩn RFP | Quy tắc áp dụng khi tính `DEL 03` (`CKPA-150`) |
| :---: | :--- | :---: | :--- |
| **`AE-P01`** | Đơn giá nhân công tải đầy minh họa (*Loaded labor rate*) | **`150.000 VND/giờ`** | Áp dụng thống nhất cho giờ tiết kiệm (Capacity) VÀ giờ công duy trì nội bộ `[P2]`/`[P3]` (chờ `[P1]` xác nhận nếu dùng đơn giá nội bộ Song Nhật). |
| **`AE-P02`** | Mức tiết kiệm minh họa (`7 -> 4` phút) & G0 Baseline | **`3,00` phút/tác vụ** *(G0 baseline `15,53`p -> mục tiêu `>= 20%` = `>= 3,11`p)* | Không giả định `3` phút; bắt buộc lấy hiệu `Mean(Arm A) - Mean(Arm B)` đo thực tế từ `PilotEffortLog` (`T1..T6`, `CKPA-149`). |
| **`AE-P03`** | Giai đoạn ổn định không tính lợi ích (*Ramp-up*) | **`3` tháng đầu (`0` lợi ích)** → **`21/36` tháng** hưởng lợi ích trong khung `24` tháng (`33/36` trong `3` năm) | Trong `3` tháng đầu vẫn tính đủ chi phí vận hành cố định (`3 × 2 = 6M` minh họa); lợi ích chỉ bắt đầu từ Tháng `4`. |
| **`AE-P04`** | Công thức năng lực ròng hằng tháng (kịch bản minh họa) | **`0,007 × N - 3,2` triệu VND/tháng** | Với `N` = số nhiệm vụ duy nhất/tháng (`distinct_task_id`, `1` gói/tác vụ); các lượt retry/follow-up tăng chi phí, không tăng lợi ích. |
| **`AE-P05`** | Điểm hòa vốn vận hành định kỳ (*OPEX Break-even*) | **`N >= 458` tác vụ/tháng** | Chỉ bù chi phí vận hành + bảo trì chủ sở hữu định kỳ (`3,2M`), chưa hoàn vốn đầu tư ban đầu. |
| **`AE-P06`** | Ngưỡng hoàn vốn `<= 24` tháng theo sản lượng | **`N >= 1.240` tác vụ/tháng** | Vượt trần `1.000` gói/tháng của Base Scope → đòi hỏi báo giá & kiểm thử tải mới nếu mở rộng. |
| **`AE-P07`** | Ngưỡng tiết kiệm thời gian để hoàn vốn `<= 24` tháng (trong trần `N = 1.000`) | **`>= 3,68` phút/tác vụ** *(làm tròn lên)* | Bắt buộc đo thực tế `Arm A` vs `Arm B` ở `G3` (`CKPA-149`), không suy đoán. |
| **`AE-P08`** | 3 Kịch bản hoàn vốn minh họa (`Annex E`) | **`24,2` tháng** *(chưa tính công Owner)* / **`33,3` tháng** *(đủ công Owner, TCO 36th `237,1M` vs `247,5M`)* / **`53,0` tháng** *(độ nhạy `80%` sử dụng)* | Báo cáo `CKPA-150` phải dựng tối thiểu `3` kịch bản độ nhạy tương tự bằng **số đo thực tế G3** + bảng giá thực tế `DEL 05`. |
| **`AE-P09`** | Trần công thức đầu tư NCC ban đầu cho mốc `24` tháng | **`64,8` triệu VND** *(`21 × 3,8 - 6 - 9`)* | Ghi rõ là **trần kịch bản công thức**, KHÔNG phải báo giá hay ngân sách được duyệt. |
| **`AE-P10`** | Hạng mục chi phí thực tế bắt buộc cộng đủ trong G3 | **API LLM + Embedding + Cloud/Storage (Azure VM) + Giờ duy trì nội bộ `[P2]` & `[P3]` + Giờ hỗ trợ vận hành** | Ghi nhận đủ cả `holds`, `failures`, `retries`, `regenerations`; không dùng mẫu số success-only. |
| **`AE-P11`** | Các khoản lợi ích bị **CẤM TUYỆT ĐỐI** | **`0 VND`** cho `avoided penalty`, `retained customer`, `extra sales` | Vi phạm `AE-P11` là lỗi **Blocker** không được ký duyệt `G3-AC06`. |

### 4.3. Chi phí thực tế ban đầu đã ghi nhận tại mốc kích hoạt `P01` (`2026-12-18..19` — No-Mock)

| Hạng mục chi phí | Nguồn đo thực tế | Số liệu thực tế ghi nhận (`P01–P02`) | Trạng thái cho `Annex E` |
| :--- | :--- | :--- | :--- |
| **1. Hạ tầng Cloud Server (Azure `Japan East`)** | Hóa đơn định mức VM `Standard_B2s_v2` (`\$0.1090/giờ` ≈ `\$2.616/ngày` + đĩa `64 GiB Standard SSD` ~`\$0.10/ngày`, dùng `Azure for Students` credit) | ~`\$2.72/ngày` (~`69.000 VND/ngày`, tương đương ~`2,07 triệu VND/tháng` quy đổi `25.400 VND/USD`) | Đang chạy live từ `19/12/2026`; đối soát cuối `P20` từ Azure Cost Analysis |
| **2. API LLM & Embedding (`OpenAI Tier 1`)** | `gpt-4o-mini` (`\$0.15/1M in`, `\$0.60/1M out`) + `text-embedding-3-small` (`\$0.02/1M in`); cài Hard Limit `\$5` | Tiền G3 (`CKPA-184` + reindex `90` passages): ~`\$0.06` thực tế (`\$1.04` theo biểu phí tham chiếu GPT-4o `26.383 VND`). **Lũy kế Pilot `P01` sau reset đồng hồ sạch:** `0` packages, `0` calls, `0 VND` | Sẽ trích tự động từ `GET /api/v1/audit/cost-meter` & OpenAI Usage cuối mỗi đợt (`P06`, `P10`, `P20`) |
| **3. Giờ duy trì nội bộ Steward `[P3]`** | `CKPA-129` (`PR #117` — `ckpa-129-p3-steward-maintenance-hours-annex-e.csv`) | Ngày 1 (`P01–P02`, `2026-12-18`): **`2,50` giờ** × `150.000 VND/h` = **`375.000 VND`** *(chờ `[P3]` ký chốt PR `#117`)* | Đã nối sẵn dòng đầu tiên vào sổ `ckpa-133-pilot-n-and-actual-cost-ledger.csv` |
| **4. Giờ duy trì nội bộ Policy Owner `[P2]`** | Chờ phát sinh từ `CKPA-128` (`P04`) và `CKPA-138` (`P19`) | **`PENDING_P04_P19_TIMESHEET`** (`0,00` giờ đã ghi nhận tại `P01`) | Sẽ cập nhật tại mốc đối chiếu `P06` và khóa sổ `P19` |
| **5. Số nhiệm vụ duy nhất `N` (`PilotEffortLog`)** | `GET /api/v1/audit/effort-logs` (`CKPA-122`, `CKPA-144`, kiểm toán `[S4]` tại `CKPA-124`/`135`/`149`) | **`0` ca** tại thời điểm mở cổng `P01` *(chờ `5` Rep Users chạy Đợt 1 tại `P03` ngày `19/12/2026`)* | Tuân thủ `100%` No-Mock |

---

## 5. Lệnh Kích Hoạt Phiên `P01` & Khung Ký Duyệt (`SoD` & `No-Mock`)

> **Lưu ý kiểm toán:** Toàn bộ hạng mục kỹ thuật, máy chủ live, `CKPA-184`, đồng bộ Waiver `v2.2` (`20` phiên), khóa Code Freeze, chốt `5` Purchaser Rep Users và khung theo dõi `DEL 03 / Annex E` đã hoàn tất **`100%`**. Biên bản này và Waiver `CKPA-G3-WAIVER-2026-12-18` chỉ còn chờ chữ ký xác nhận của các vai trò liên quan (`[P1]`, `[P5]`, `[S4]`) để chốt chính thức trạng thái **`Done`** cho `CKPA-133`.

| Vai trò RFP | Họ và tên | Nội dung xác nhận cho `CKPA-133` (Kích hoạt `P01` & Khung `Annex E`) | Trạng thái | Ngày (`UTC+7`) |
| :--- | :--- | :--- | :---: | :---: |
| **`[S1]` Named Lead / Scrum Master** *(Assignee `CKPA-133`, Nhóm `N1`)* | **Hoàng Tiến** | Xác nhận hoàn tất `ENTRY-01..03` kỹ thuật (`CKPA-120`/`184` Done, `542f09b` live HTTPS, Code Freeze, `90/90` pgvector, `OPS 06/07`), nộp Waiver `v2.2` (`20` phiên) & khung `DEL 03 / Annex E` | **`SIGNED_BY_S1`** | `2026-12-19` |
| **`[P1]` Purchaser Sponsor / PO** *(Đồng kích hoạt `P01`, Nhóm `N1`)* | **Vắn Mỹ Vân** | Ký duyệt Waiver `v2.2` (`20` phiên), đồng kích hoạt chính thức Phiên `P01`, xác nhận danh sách `5` Rep Users & chấp nhận khung `DEL 03 / Annex E` | **`PENDING SIGNATURE`** | `____-__-__` |
| **`[P5]` Privacy & Security Owner** | **Nguyễn Anh Khoa** | Ký duyệt Waiver `v2.2` xác nhận không nới lỏng `SEC 01–08`, `O1 = False`, `ZDR = True`, `0% PII` trước dữ liệu Pilot | **`PENDING SIGNATURE`** | `____-__-__` |
| **`[S4]` Independent Quality Lead** | **Phạm Quý Hải** | Ký duyệt Waiver `v2.2` (đã giải tỏa `2` điểm bảo lưu `CKPA-124`: `20` phiên & diff `05afd7ca..542f09b`), giữ `0` ca trực `SoD` & xác nhận khung kiểm toán `N` / `Annex E` | **`PENDING SIGNATURE`** | `____-__-__` |
