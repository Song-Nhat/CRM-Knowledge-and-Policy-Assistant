# Active View Refresh Limits — CKPA

**Truy vết:** CKPA-97 (G2-AC02) | KNW 07 | OPS 05  
**Nhánh:** `feat/CKPA-97-anti-injection-non-stream-gate`  
**Người viết:** Yến Nhi (s3-yen-nhi) | Cộng tác: Ngọc Duy, Anh Khoa  
**Ngày:** 2026-11-30

---

## 1. Mục đích

Tài liệu này mô tả các giới hạn **Active View Refresh** — quy tắc kiểm soát việc làm mới (refresh) dữ liệu trên màn hình đang hiển thị kết quả cho người dùng sau khi nhận được `AnswerPackage`.

"Active View" là trạng thái giao diện đang hiển thị một `AnswerPackage` đã được phân phối. Hệ thống cần quy định rõ:
- Khi nào view có thể tự cập nhật trạng thái
- Bao nhiêu lần được phép refresh
- Điều gì xảy ra khi nguồn tài liệu bị thu hồi giữa chừng

---

## 2. Bảng tóm tắt giới hạn

| Tham số | Giá trị | Nguồn | Trạng thái |
|---|---|---|---|
| **Thời gian thu hồi tối đa (withdrawal propagation)** | ≤ 300 giây (5 phút) | `config.CACHE_WITHDRAWAL_MAX_SECONDS = 300` | ✅ Có trong cấu hình |
| **Ngưỡng snapshot stale** | > 25 giờ | `config.IMPORT_SNAPSHOT_STALENESS_HOURS = 25` | ✅ Có trong cấu hình |
| **P95 latency tối đa** | ≤ 25 giây | `config.OPS_LATENCY_P95_SECONDS = 25` | ✅ Có trong cấu hình |
| **Số lần refresh tối đa / phiên** | **CẦN XÁC NHẬN** | Chưa có trong RFP/config | ⚠️ Chưa xác định |
| **Khoảng cách tối thiểu giữa 2 lần refresh** | **CẦN XÁC NHẬN** | Chưa có trong RFP/config | ⚠️ Chưa xác định |
| **Thời gian sống tối đa của active view** | **CẦN XÁC NHẬN** | Chưa có trong RFP/config | ⚠️ Chưa xác định |

---

## 3. Hành vi khi nguồn bị thu hồi giữa chừng (KNW 04)

### 3.1 Luồng xử lý

```
Người dùng nhận AnswerPackage (status=ANSWERED)
        ↓
Trong ≤ 300s: Admin thu hồi PolicyVersion → KNW 04 propagation
        ↓
ChangeImpactService.record_impact() đánh dấu AnswerPackageRecord.is_stale = True
        ↓
Cache bị purge (CachePurgePort.purge_policy_caches)
        ↓
Lần refresh tiếp theo của client → fetch lại AnswerPackage
        ↓
ValidationService.verify_final_delivery() phát hiện PolicyWithdrawn
        ↓
Trả về status=STALE + guidance_text cảnh báo tiếng Việt
        ↓
Frontend hiển thị banner cảnh báo "Nguồn đã bị thu hồi"
```

### 3.2 Hành vi của Final Non-Streaming Gate (SEC 05 / CKPA-97)

Khi gate phát hiện nguồn đã bị thu hồi **trong lúc xử lý** (giữa thời điểm retrieve và thời điểm deliver):

- **Không gửi bất kỳ byte nào** từ câu trả lời chưa kiểm chứng
- Trả về `AnswerPackage` với `status=STALE` hoặc `status=HOLD`
- Ghi audit log với lý do thu hồi đầy đủ
- Guidance text tiếng Việt: *"Nguồn chính sách dẫn chiếu đã bị thu hồi hoặc hết hiệu lực trong quá trình xử lý (KNW 04); kết luận tạm giữ để tránh sử dụng quy định cũ."*

---

## 4. Quy trình refresh view (hiện tại)

Hệ thống **không tự động push** cập nhật về client. Client phải chủ động:

1. Poll `GET /api/v1/answer/{answer_id}` hoặc re-submit câu hỏi
2. Frontend nhận `status=STALE` → hiển thị cảnh báo + nút "Làm mới"
3. Người dùng nhấn "Làm mới" → gửi lại request qua `/api/v1/answer/regenerate`

> [!NOTE]
> Websocket/SSE push chưa được triển khai trong Base Scope G1/G2. Mọi refresh đều là pull từ client.

---

## 5. Tham chiếu mã RFP

| Mã RFP | Nội dung liên quan |
|---|---|
| **KNW 04** | Thu hồi tức thì, purge cache ≤ 5 phút, đánh dấu answer stale |
| **KNW 07** | Active view refresh limits (giới hạn số lần và tần suất cập nhật) |
| **OPS 05** | Emergency disable — khi kích hoạt, mọi AI delivery bị HOLD; manual search vẫn hoạt động |
| **SEC 05** | Final server-side gate — không stream nội dung chưa xác minh quyền + trạng thái thu hồi |
| **ANS 08** | Không tìm kiếm web công khai; không để lộ secret trong prompt |

---

## 6. Items cần xác nhận (CẦN XÁC NHẬN)

Các con số sau **chưa có trong tài liệu RFP hiện tại** và cần P2 (Policy Owner) hoặc P5 (Privacy & Security Owner) xác nhận trước Gate G2:

- [ ] **KNW 07 — Số lần refresh tối đa** mỗi phiên hoặc mỗi `AnswerPackage`
- [ ] **KNW 07 — Khoảng cách tối thiểu** giữa 2 lần refresh (throttle)
- [ ] **KNW 07 — TTL (time-to-live)** của active view — sau bao lâu view bị coi là expired
- [ ] Hành vi khi người dùng **vượt quá số lần refresh** cho phép: HOLD hay redirect?

> [!CAUTION]
> Không được tự đặt con số cho các mục trên. Chờ xác nhận từ P2/P5 rồi cập nhật tài liệu này và `config.py`.

---

## 7. Lịch sử thay đổi

| Ngày | Người thực hiện | Nội dung |
|---|---|---|
| 2026-11-30 | Yến Nhi (CKPA-97) | Tạo tài liệu ban đầu, truy vết KNW 07 / OPS 05 / SEC 05 |
