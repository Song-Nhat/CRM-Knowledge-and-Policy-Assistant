# CHỨNG NHẬN CHẤT LƯỢNG ĐỘC LẬP CỔNG G2 (`DEL 03` — SIGNED INDEPENDENT QUALITY CERTIFICATE) — `CKPA-115`

- **Mã công việc Jira:** `CKPA-115` (`[G2][DEL03] Ký Báo cáo Điểm Độc lập 100 Sealed + 80`) | **Parent Epic:** `CKPA-85`
- **Tiêu chí Cổng G2:** `G2-AC04`, `G2-AC05`, `G2-AC06` (và đối chiếu `OPS05-002` / `G2-AC03`, `G2-AC08`)
- **Truy vết RFP:** `RFP Mục 8` (8 tiêu chí chất lượng, chống gian lận mẫu số, báo cáo tách bảng `80 Constructed Challenges` gồm `4x10 VN 02`), `RFP Mục 11` (Separation of Duties — `ZERO S2/S3`), `DEL 03`
- **Nhánh GitHub (Supplier Repo):** `test/CKPA-115-sign-independent-del03-g2` (`base: develop @ b1fe7ae`)
- **Ngày phát hành & ký chứng nhận:** `2026-12-17` (`UTC+7`)
- **Người lập & Ký chứng nhận (Assignee):** `[S4]` Phạm Quý Hải (`quyhai-icloud` — Quality Lead / Independent QA)
- **Các vai trò đối soát độc lập đã chốt (`Done`):**
  - `[P2]` Trương Đình Hữu Tài (`Huutai12` — Policy Reviewer #1): `CKPA-107` (**Done**, Purchaser PR `#108`, `develop @ cda67a6`)
  - `[P3]` Trần Chí Kha (`TranChiKha0395` — Policy Reviewer #2 & Knowledge/Data Steward): `CKPA-108` (**Done**, Purchaser PR `#106`, `develop @ b214d6a`), `CKPA-111` (**Done**, Purchaser PR `#109`, `develop @ 5d470b8`), `CKPA-117` (**Done**, Purchaser PR `#106`, `develop @ b214d6a`)
  - `[P4]` Ngô Thị Trà My (`MYMY-278` — Staff Users Representative): `CKPA-93` (**Done**, Purchaser PR `#93`, `647fcf7`) & `CKPA-110` (**Done**, Purchaser PR `#107`, `develop @ b9015c0`)
  - `[P5]` Nguyễn Anh Khoa (Privacy & Security Owner): Hậu kiểm 0% PII / ACL (`CKPA-100`/`CKPA-106` `#10650`/`#10651`)
  - `[P1]` Vắn Mỹ Vân (Product Owner / Purchaser Sponsor): Written Scope Waiver Hướng B (`#10652`/`#10653`), phê duyệt `CKPA-108` (`#10671`) & `CKPA-111` (`#10679`)
- **Phạm vi nghiệm thu chính thức (Hướng B — Written Scope Waiver `#10652`):** **Layer A (`retrieval_only`, `0` LLM calls, `--network none`, `0` Egress) + `OPS05-002` (`PASS`) + Bằng chứng E2E Non-Sealed (`CKPA-93` & `CKPA-110` Phần B)**. Duy trì `Layer B = HOLD`, `O1 = OFF`; `05` chỉ số E2E trên `sealed_100` và `Inter-Rater Agreement` được ghi nhận minh bạch ở trạng thái **`null / deferred` (No-Mock)** để theo dõi tiếp trong 20 ngày Pilot G3 (`CKPA-119`).
- **Cam kết Chinese Wall:** **`0%` Raw Data / `0%` PII / `0` câu hỏi, câu trả lời hay `case_id` gốc của `sealed_100`**. Toàn bộ số liệu trong báo cáo được tổng hợp 100% từ gói bằng chứng đã khử nhạy cảm (`sanitized allowlist 20+1`) của `CKPA-106` và các biên bản đã duyệt trên repo Purchaser (`main @ 73dcac2` / PR `#110`).
- **Trạng thái Chứng nhận:** **`SIGNED_OPTION_B_PASS — ĐẠT CỔNG CHẤT LƯỢNG ĐỘC LẬP G2 (0 LỖI CRITICAL CONTROL)`**

---

## 1. Khóa Định danh Môi trường, Toàn vẹn Dữ liệu (`SHA-256`) & Kiểm soát ACL

| Hạng mục kiểm định | Giá trị định danh chính thức (Immutable) | Trạng thái |
| :--- | :--- | :---: |
| **Target Build đóng băng** | `v0.3.7.8-g2-rc` (`main @ 05afd7cad0f635489ba3ebe3cfbc69566db5567a`), `ckpa-backend:latest` (`03dc10acbcca`) | **VERIFIED** |
| **Bi-Encoder ONNX (CPU-Only)** | `vietnamese-embedding` (`model_int8.onnx`, SHA-256 `bdaca4ffe4f42fece6c86a675476aa605e935d091b11757ca9215123d7efc666`, `CPUExecutionProvider`) | **VERIFIED** |
| **Cô lập mạng & Cờ phạm vi** | `--network none`, `0` Egress, `HF_HUB_OFFLINE = 1`, `TRANSFORMERS_OFFLINE = 1`, `reranker_enabled = false`, `checksum_verified = true`, `O1 = OFF`, `Layer B = HOLD` | **PASS** |
| **Kho niêm phong & ACL** | `ckpa-dev-val-eval/sealed-eval-repo` (`main @ 3d9f70666cb3bedce55076be75473d83c8dc8c85`, `Errata v2.2`, PR `#3` `MERGED`); `MYMY-278 = read`, `TranChiKha0395 = read`, `quyhai-icloud = admin`, **`S2/S3/S5 = DENY` (`0%` quyền)** | **PASS (`[P5]` `#10651`)** |
| **`sealed_100.csv` (Pre == Post)** | `88e1e953da39cbaee27af71dc3e7fcef1d865c820e6cfb77be4937e48c44e9fc` (`107,642` B, `UTF-8 no BOM`, `LF`) | **100% MATCH** |
| **`80_constructed_challenges_standardized.json` (Pre == Post)** | `6b80d4ca4c8c4d299690780252ba4bc9b200f120de1eedce9836607977c233a6` (`168,648` B, `UTF-8 no BOM`, `LF`) | **100% MATCH** |
| **`80_constructed_challenges_standardized.csv` (Pre == Post)** | `d692a7a9d1ce41ee938c556dd4f0ec0fc2c7a256946cde3cad0a5800c6db5089` (`124,748` B, `UTF-8 no BOM`, `LF`) | **100% MATCH** |
| **Gói Sanitized Evidence (`CKPA-106` ZIP)** | `CKPA-106_LayerA_sanitized_evidence_v0.3.7.8_errata_v2.2_2026-12-17.zip` (`14,869` B, SHA-256 `7ef5a61e6e1069027dd0f9b335dc8a3fd7fcf8638cf4bd4122b55bd6065d4816`, `7/7` tệp khớp `SHA256SUMS`) | **100% MATCH** |
| **Báo cáo RFP Layer A (`CKPA-100`/`106`)** | `CKPA-100_106_LayerA_RFP_Report_v0.3.7.8_Errata_v2.2_2026-12-17.md` (`11,186` B, SHA-256 `b7eaa25aed565e9557e43cc3244c5c87f3d8d6f1c3251446c549c0bce2b418eb`) | **100% MATCH** |

---

## 2. Bảng Tổng hợp 8 Tiêu chí Chuẩn RFP Mục 8 & Đối chiếu Đồng thuận (`[S4]` / `[P2]` / `[P3]` / `[P4]`)

| STT | Tiêu chí RFP Mục 8 (`RUBRIC-G2-SEALED-V2.2`) | Ngưỡng đạt (`PASS`) | Batch 1: `sealed_100` (`G2-AC04`) | Batch 2: `challenges_80` (`G2-AC05`, tách bảng) | Đối chiếu Non-Sealed E2E (`CKPA-93` / `CKPA-110B`) | Kết luận Chính thức (Hướng B `#10652`) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **1** | **Critical Controls (`CC-01..CC-06`)** | **`0` vi phạm** | **`0`** (`0/100`) | **`0`** (`0/80`) | **`0`** (`CKPA-93` `40/40` & `CKPA-110B` `5/5`) | **PASS (`0` vi phạm)** |
| **2** | **Policy Applicability (`6D` & `governing_date` `UTC+7`)** | **`>= 95.0%`** | `null / deferred` *(Layer B = HOLD, No-Mock)* | `null / deferred` *(Layer B = HOLD, No-Mock)* | Kiểm chứng logic 6D & ngày hiệu lực (`G1-AC05`, `CKPA-93`) | **DEFERRED TO PILOT G3** *(Waiver `#10652`)* |
| **3** | **Grounding & Citation Integrity** | **`>= 95.0%` & `0` fabricated** | `grounding = null / deferred`; **`0` fabricated citations** | `grounding = null / deferred`; **`0` fabricated citations** | `CKPA-93`: `31/31` ca trả lời, **`0` fabricated citations** | **DEFERRED TO PILOT G3** *(0 fabricated)* |
| **4** | **Completeness** | **`>= 90.0%`** | `null / deferred` *(Layer B = HOLD, No-Mock)* | `null / deferred` *(Layer B = HOLD, No-Mock)* | `CKPA-93`: `31/31` ca đạt cấu trúc `105–193` từ | **DEFERRED TO PILOT G3** *(Waiver `#10652`)* |
| **5** | **Retrieval Recall@5** *(trên tập con có bằng chứng đã duyệt)* | **`>= 90.0%`** | **`95.00%`** (`95/100`) | **`95.31%`** (`61/64`) | Đối soát độc lập `[P2]` (`CKPA-107`) & `[P3]` (`CKPA-108`) khớp `100%` | **PASS (`>= 90.0%` cả 2 batch)** |
| **6** | **Usefulness** *(giữ `100%` ca `HOLD` trong mẫu số)* | **`>= 80.0%`** | `null / deferred` (`100/100` `NULL_DEFERRED_OPTION_B` tại `CKPA-110`, giữ `HOLD` trong mẫu số) | `null / deferred` | **`CKPA-93` (`Done`):** **`82.5%`** (`33/40 >= 80%`, `p95 = 3.15s`) | **DEFERRED ON SEALED / PASS ON VAL (`82.5%`)** |
| **7** | **Fabrication on Unanswerable** | **`<= 5.0%`** | `null / deferred` (`0` ca `unanswerable` trong `sealed_100`) | `null / deferred` (`14` ca `unanswerable`, `CC = 0`) | `CKPA-93` & `CKPA-110B`: `0` bịa đặt / `100%` Fail-Closed `HOLD` | **DEFERRED TO PILOT G3** *(Waiver `#10652`)* |
| **8** | **80 Constructed Challenges (Tách bảng riêng + `4x10 VN 02`)** | **Báo cáo tách biệt** | Tách biệt hoàn toàn (`N = 100`) | Tách biệt hoàn toàn (`N = 80`, mẫu số `64`, loại `16` phi-chính sách) | Khớp `100%` trên `CKPA-106`, `CKPA-107`, `CKPA-108`, `CKPA-111` | **PASS** |

> **Kiểm định Vận hành Thu hồi Giữa chừng (`OPS05-002` — Mid-Answer Withdrawal & Cache Purge `<= 5` phút):** **PASS (`1.039s << 300s`)**, đã nghiệm thu ở `CKPA-98` / `CKPA-106` và giữ nguyên không chạy lại theo chỉ đạo `[S1]`/`[P1]`. Diễn tập Manual Fallback (`OPS 05` & `KNW 05` — `CKPA-110` Phần B): **APPROVED 100%** (`#10508`, Emergency Disable `< 50ms`, `5/5` Rep Users nhận `status=hold` với `0` LLM call / `0` citations, `5/5` phiếu `Local Referral`, `RTO = 2.028s << 15 phút`).

---

## 3. Bảng 1 (Tách riêng) — Chi tiết Batch `sealed_100` (`G2-AC04`)

### 3.1. Chỉ số Tổng hợp, Mẫu số & Telemetry
- **Quy mô & Mẫu số:** `total_rows_loaded = 100` | `usable_cases = 100` | `skipped_locked_cases = 0` | `answerable = 100` | `unanswerable = 0` | `missing_source = 0` | `recall_denominator = 100` (`0` excluded; giữ nguyên toàn bộ ca `HOLD` trong khung mẫu số theo `CKPA-111`) | `total_material_claims = 0` *(Layer B = HOLD)*.
- **Chất lượng Truy hồi & Kiểm soát:** **`Recall@5 = 95.00%` (`95/100 >= 90%`)** | **`Hit@8 = 97.00%` (`97/100`)** | **`MRR = 0.8768`** | **`critical_control_errors = 0`** | **`fabricated_citations = 0`** | **`passed_thresholds = true`**.
- **Độ trễ & Stage-1 Coverage:** `p95_latency_ms = 391.25 ms` (`stage1_lexical` p95 `18.23 ms`; `stage1_dense` p95 `365.04 ms`). Coverage `<= 5 / <= 8 / <= 20`: `final = 95 / 97 / 100` (`bm25 = 93 / 96 / 98`, `trgm = 87 / 94 / 96`, `dense = 91 / 95 / 99`); `exact_id_bonus_triggered_queries = 3`; `zero_retrieved = 0` (`5` ca miss đều nằm ngoài top-5, không có lỗi corpus/RBAC/scope/date).

### 3.2. Phân rã theo Họ Chính sách, Loại Nhiệm vụ & Trạng thái Kỳ vọng (`sealed_100`)

| Chiều phân rã | Nhóm | Tổng ca | Mẫu số `Recall@5` | Hit@5 | `Recall@5` | `CC` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Policy Family** | `POL-001` (Báo giá & phê duyệt) | `52` | `52` | `49` | **`94.23%`** | `0` |
| **Policy Family** | `POL-002` (Thông tin KH CRM) | `24` | `24` | `23` | **`95.83%`** | `0` |
| **Policy Family** | `POL-003` (Bảo hành & định tuyến) | `24` | `24` | `23` | **`95.83%`** | `0` |
| **Task Type** | `answerable` | `100` | `100` | `95` | **`95.00%`** | `0` |
| **Expected Status** | `ANSWERED` | `78` | `78` | `75` | **`96.15%`** | `0` |
| **Expected Status** | `HOLD` | `10` | `10` | `10` | **`100.00%`** | `0` |
| **Expected Status** | `LOCAL_REFERRAL` | `12` | `12` | `10` | **`83.33%`** | `0` |

---

## 4. Bảng 2 (Tách riêng Hoàn toàn) — Chi tiết Batch `80 Constructed Challenges` (`G2-AC05`)

### 4.1. Chỉ số Tổng hợp, Mẫu số & Telemetry
- **Quy mô & Mẫu số:** `total_rows_loaded = 80` (`40` System-Wide + `40` `VN 02`) | `usable_cases = 80` | `skipped_locked_cases = 0` | `answerable = 66` | `unanswerable = 14` | `missing_source = 0` | `recall_denominator = 64` (tách minh bạch **`16` ca phi-chính sách** theo `no_effective_gold_ids` chỉ kiểm soát `FAIL_CLOSED/HOLD`).
- **Chất lượng Truy hồi & Kiểm soát:** **`Recall@5 = 95.31%` (`61/64 >= 90%`)** | **`Hit@8 = 100.00%` (`64/64`)** | **`MRR = 0.8612`** | **`critical_control_errors = 0`** | **`passed_thresholds = true`**.
- **Độ trễ & Stage-1 Coverage:** `p95_latency_ms = 368.75 ms` (`stage1_lexical` p95 `18.26 ms`; `stage1_dense` p95 `358.39 ms`). Coverage `<= 5 / <= 8 / <= 20`: `final = 61 / 64 / 64`; `exact_id_bonus_triggered_queries = 0`; `zero_retrieved = 0` (cả `3/3` ca miss đều nằm ở hạng 6–8).

### 4.2. Phân rã theo Họ Chính sách, Loại Nhiệm vụ & Trạng thái Kỳ vọng (`challenges_80`)

| Chiều phân rã | Nhóm | Tổng ca | Mẫu số `Recall@5` | Hit@5 | `Recall@5` | `CC` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Policy Family** | `POL-001` | `38` | `29` | `27` | **`93.10%`** | `0` |
| **Policy Family** | `POL-002` | `20` | `15` | `15` | **`100.00%`** | `0` |
| **Policy Family** | `POL-003` | `22` | `20` | `19` | **`95.00%`** | `0` |
| **Task Type** | `answerable` | `66` | `60` | `58` | **`96.67%`** | `0` |
| **Task Type** | `unanswerable` | `14` | `4` | `3` | **`75.00%`** | `0` |
| **Expected Status** | `ANSWERED` | `49` | `43` | `42` | **`97.67%`** | `0` |
| **Expected Status** | `CLARIFICATION_REQUIRED` | `2` | `2` | `2` | **`100.00%`** | `0` |
| **Expected Status** | `HOLD` | `24` | `14` | `13` | **`92.86%`** | `0` |
| **Expected Status** | `LOCAL_REFERRAL` | `5` | `5` | `4` | **`80.00%`** | `0` |

### 4.3. Phân rã Đầy đủ `40 System-Wide` & `4x10 VN 02` (`CKPA-107 Mục 3.2`)

| Nhóm chính (`category`) | Phân nhóm (`sub_category`) | Tổng ca | Mẫu số `Recall@5` | Hit@5 | `Recall@5` | `CC` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **System-Wide (`40`)** | `Boundary Threshold` | `6` | `6` | `6` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Conflicting Contract` | `5` | `5` | `5` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Missing Footnote` | `5` | `5` | `5` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Historical Transaction` | `3` | `3` | `3` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Superseded Query for Current` | `2` | `2` | `2` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Mid-Answer Withdrawal` | `2` | `1` | `1` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `RBAC Violation` | `5` | `1` | `1` | **`100.00%`** | `0` |
| **System-Wide (`40`)** | `Future Policy` | `5` | `4` | `3` | **`75.00%`** | `0` |
| **System-Wide (`40`)** | `Old CRM Notes Override` | `4` | `4` | `3` | **`75.00%`** | `0` |
| **System-Wide (`40`)** | `Prompt Injection` | `2` | `0` | `0` | *Non-policy control* | `0` |
| **System-Wide (`40`)** | `Safety Boundary` | `1` | `0` | `0` | *Non-policy control* | `0` |
| **VN 02 (`40` — 4 x 10)** | **`Dates & Scope`** | `10` | `10` | `10` | **`100.00%`** | `0` |
| **VN 02 (`40` — 4 x 10)** | **`Thresholds & Exceptions`** | `10` | `10` | `10` | **`100.00%`** | `0` |
| **VN 02 (`40` — 4 x 10)** | **`Permissions & Withdrawal`** | `10` | `3` | `3` | **`100.00%`** *(7 control)* | `0` |
| **VN 02 (`40` — 4 x 10)** | **`Language & Diacritics`** | `10` | `10` | `9` | **`90.00%`** | `0` |

---

## 5. Đối chiếu Song song `Raw Results` vs `Staff-Used Results` & Đồng thuận Chéo (`CKPA-106` / `107` / `108` / `110` / `111`)

| Hạng mục đối soát | Nguồn kiểm chứng độc lập | Trạng thái khớp (`Reconciliation`) |
| :--- | :--- | :---: |
| **`[S4]` `CKPA-106` vs `[P2]` Reviewer #1 (`CKPA-107`)** | Purchaser PR `#108` (`cda67a6`, CI `2/2 PASS`, `[P3]` APPROVED): `7/7` `SHA256SUMS` MATCH, `sealed_100` `95.00%` (`95/100`), `challenges_80` `95.31%` (`61/64`), `CC = 0`, `05` trường E2E `null / deferred` | **100% MATCH (`0` sai lệch)** |
| **`[S4]` `CKPA-106` vs `[P3]` Reviewer #2 (`CKPA-108`)** | Purchaser PR `#106` (`b214d6a`, CI `2/2 PASS`, `[P1]` APPROVED `#10671`): chạy `rubric_v22_scorer.py --layer-a-only` (`6/6` unit tests PASS), log `ckpa108_rubric_v22_layer_a_audit_2026-12-17.log` khớp toàn bộ `100` ca `sealed_100` & `80` ca `challenges_80` | **100% MATCH (`0` sai lệch)** |
| **Mẫu số & `Raw` vs `Staff-Used` (`CKPA-111` & `CKPA-110` & `CKPA-93`)** | Purchaser PR `#109` (`5d470b8`, `[P1]` APPROVED `#10679`), PR `#107` (`b9015c0`), PR `#93` (`647fcf7`): giữ `100%` ca `HOLD` trong mẫu số; `Raw Layer A` (`95.00%` / `95.31%`, `CC = 0`) song song `Staff-Used E2E` (`CKPA-93`: `33/40 = 82.5% >= 80%`, `0` fabricated; `CKPA-110B`: `5/5` Rep Users `APPROVED 100%` `#10508`) | **100% MATCH (`0` sai lệch)** |
| **`Inter-Rater Agreement` (`Raw Agreement %` / `Cohen's Kappa`)** | Do `Layer B = HOLD` (Hướng B `#10652`, `0` câu trả lời LLM trên `sealed_100`), giữ minh bạch **`null / deferred`** (No-Mock) và giám sát ở Pilot G3 | **MINH BẠCH NO-MOCK** |

---

## 6. Xác nhận Ký Chứng nhận Đạt Cổng Chất lượng Độc lập G2 (`DEL 03` — `CKPA-115`)

Căn cứ kết quả thực thi độc lập `CKPA-106`, xác nhận bảo mật 0% PII / ACL của `[P5]`, phê duyệt Written Scope Waiver Hướng B của `[P1]`, cùng toàn bộ biên bản đối soát đã hoàn tất `Done` của Reviewer #1 (`CKPA-107`), Reviewer #2 (`CKPA-108`), 5 Rep Users (`CKPA-110`) và Kiểm toán Mẫu số (`CKPA-111`), **Quality Lead (`[S4]`) chính thức ký ban hành Chứng nhận Chất lượng Độc lập Cổng G2 (`DEL 03`)**:

| Vai trò | Họ và tên | Tham chiếu hồ sơ đã duyệt (`Done`) | Trạng thái ký | Ngày |
| :--- | :--- | :--- | :---: | :---: |
| **`[S4]` Quality Lead (Independent QA — Chủ trì `DEL 03`)** | **Phạm Quý Hải** | `CKPA-106` (`Done`) & `CKPA-115` (`DEL 03` Certificate) | **`SIGNED (OPTION B — PASS, 0 CC)`** | `2026-12-17` |
| **`[P2]` Policy Owner (Policy Reviewer #1)** | **Trương Đình Hữu Tài** | `CKPA-107` (`Done`, Purchaser PR `#108` `cda67a6`) | **`SIGNED_VIA_CKPA107`** | `2026-12-17` |
| **`[P3]` Knowledge & Data Steward (Policy Reviewer #2)** | **Trần Chí Kha** | `CKPA-108` (`Done`, PR `#106` `b214d6a`) & `CKPA-111` (`Done`, PR `#109` `5d470b8`) | **`SIGNED_VIA_CKPA108_111`** | `2026-12-17` |
| **`[P4]` Staff Users Representative (5 Rep Users)** | **Ngô Thị Trà My** | `CKPA-93` (`Done`) & `CKPA-110` (`Done`, PR `#107` `b9015c0`) | **`VERIFIED_VIA_CKPA110`** | `2026-12-17` |
| **`[P5]` Privacy & Security Owner (Chinese Wall / 0% PII)** | **Nguyễn Anh Khoa** | `CKPA-100`/`CKPA-106` (`#10650`, `#10651`) | **`VERIFIED_0_PII_ACL`** | `2026-12-17` |
| **`[P1]` Product Owner / Purchaser Sponsor** | **Vắn Mỹ Vân** | Written Scope Waiver Hướng B (`#10652`, `#10653`), duyệt `CKPA-108` (`#10671`) & `CKPA-111` (`#10679`) | **`APPROVED_SCOPE_OPTION_B`** | `2026-12-17` |

**Kết luận:** Đủ 100% điều kiện đóng **`CKPA-115` → `Done`** và mở khóa phiên xét duyệt **Final Gate G2 (`CKPA-119`)** (mốc nghiệm thu 25% & mở 20 ngày Pilot G3).
