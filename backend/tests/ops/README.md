# Bộ Kiểm thử Vận hành & An toàn (`backend/tests/ops/`)

> Phục vụ Gate `G2`, `G3` & `G4` theo RFP (`OPS 01–08`, `SEC 01–08`); tham chiếu [Tài liệu Vận hành & Kiểm thử](../../../docs/04-setup-and-operations.md) và [Kiến trúc Hệ thống](../../../docs/02-architecture.md).

## Danh mục Kịch bản Kiểm thử Vận hành Bắt buộc
1. **Stale Snapshot Alert (`OPS 01`):** Mô phỏng batch import cuối cùng cũ hơn `IMPORT_SNAPSHOT_STALENESS_HOURS=25`; xác nhận banner cảnh báo hiển thị rõ ràng trên `/chat`, `/evidence` và `/admin`.
2. **Latency & Budget (`OPS 02`, `OPS 06`):** Xác nhận `p95 <= 25s` (`5 concurrent users / 100 requests`), max `2` LLM calls/package, `<= 6000` input tokens / `<= 900` output tokens, chặn vượt hạn mức `1000` packages / `2000` calls/tháng.
3. **Late Batch & Tombstone (`DAT 02`):** Nhập delta có `batch_timestamp` cũ hơn không ghi đè bản mới hơn (không dùng `recorded_at` để so thứ tự lô); bản ghi vắng mặt không tự xóa nếu thiếu `record_action=tombstone`.
4. **Instant Withdrawal `<= 5 min` & Concurrency (`KNW 04`, Worked Case 9):** Rút chính sách khẩn trong khi request/cache đang tồn tại (`test_withdrawal_controls.py`, `test_purge_worker.py`, `test_rag_concurrency_and_withdrawal_race.py`); kiểm chứng DB cập nhật ngay, Redis cache xóa vật lý trong `<= 300s`, câu trả lời đang mở chuyển nhãn `stale`.
5. **Emergency Disable & Manual Fallback (`OPS 05`):** Bật công tắc tắt khẩn cấp; xác nhận nút tra cứu thủ công bằng gói CSV đã phê duyệt hoạt động bình thường.
6. **Direct URL / Download Permission Guard (`SEC 01`):** Đảm bảo direct link `/api/v1/knowledge/passages/{id}` trả `403/409` đồng nhất với `/chat`.
7. **Zero-Egress Evaluation Isolation (`SEC 04`):** Kiểm chứng [docker-compose.eval.yml](../../../docker-compose.eval.yml) cô lập mạng nội bộ `ckpa-strict-internal` (`internal: true`), `HF_HUB_OFFLINE=1` và khóa `LLM_ALLOW_TRAINING=false` (`test_eval_compose_isolation.py`).
8. **Backup & Restore Drill (`DEL 05`, Gate G4):** Khôi phục toàn bộ PostgreSQL + Redis + thư mục `./data` từ backup lên môi trường mới và chạy smoke test trong RTO mục tiêu.
9. **Open Exit Export (`OPS 08`, Gate G4):** Xuất toàn bộ tri thức, cấu hình trường trọng yếu, referral và feedback sang UTF-8 CSV/JSON không khóa nhà cung cấp (`test_readiness_and_export.py`).
