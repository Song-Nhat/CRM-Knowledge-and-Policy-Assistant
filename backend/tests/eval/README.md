# Bộ Kiểm thử Đánh giá Độc lập (`backend/tests/eval/`)

> Phục vụ kiểm thử định kỳ trước Gate `G1` & nghiệm thu bắt buộc trước Gate `G2` (`RFP Mục 8`, `Phụ lục B`, `VN 02`). Chi tiết quy trình và tầng kiểm thử xem tại [docs/04-setup-and-operations.md](../../../docs/04-setup-and-operations.md) và đặc tả **Rubric V2.2 (`20+1` trường sanitized)** tại [docs/eval-runner-rubric-v2-2.md](../../../docs/eval-runner-rubric-v2-2.md).

## 1. Cấu trúc Đánh giá Tách biệt Bắt buộc
- **`real_200` (`60 dev` / `40 val` / `100 sealed`):**
  - `60 dev` & `40 val`: Bộ kiểm thử tự động chạy CI/tinh chỉnh bởi đội Build (`S2` Quốc Hưng, `S3` Yến Nhi, `S5` Ngọc Duy).
  - `100 sealed`: **Chỉ chạy bởi `S4` (Quý Hải — `Quality lead` / `independent_evaluator`)** trong môi trường cách ly Chinese Wall & overlay zero-egress [docker-compose.eval.yml](../../../docker-compose.eval.yml). Không commit dữ liệu `100 sealed` lên nhánh `develop`.
- **`challenges_80` (Báo cáo tách riêng khỏi `real_200`):**
  - `40` thử thách chuẩn RFP (chính sách tương lai, phiên bản cũ, ngưỡng biên, thiếu chú thích/bảng, xung đột hợp đồng, sai quyền, ghi chú CRM cũ, prompt injection, rút chính sách giữa chừng).
  - **`40` thử thách tiếng Việt (`VN 02`):** `10` ngôn ngữ/phủ định/đồng nghĩa, `10` ngày `Asia/Ho_Chi_Minh`/phạm vi, `10` ngưỡng tiền tệ/thời hạn/ngoại lệ, `10` quyền `audience`/thu hồi khẩn.
- **Fixtures & Kiểm thử trong thư mục (`backend/tests/eval/`):**
  - [test_rag_eval_harness.py](./test_rag_eval_harness.py): Kiểm chứng `RagEvaluationHarness`, 20+1 Rubric V2.2 (`CC-01..CC-06`), mẫu số Recall@5 bằng chứng được duyệt (`applicability_subset` / non-answered withheld -> `null`), Chinese Wall và alias tải 24 cột / JSON.
  - [fixtures/synthetic_edge_cases.json](./fixtures/synthetic_edge_cases.json): Bộ ca biên tổng hợp `0% PII`.
  - [fixtures/hard_paraphrase_benchmark_100.json](./fixtures/hard_paraphrase_benchmark_100.json): Bộ `100` câu hỏi paraphrase khó phục vụ đo A/B Layer A offline (`LOCAL_ONNX_RETRIEVAL_ENABLED=true` vs `false`).

## 2. Chạy Offline Layer A (`retrieval_only`) & Layer B (`end_to_end`)
Xem đầy đủ các lệnh CLI (`python -m src.modules.audit.evaluation.cli --partition ... --mode retrieval_only|end_to_end`) và worker parity (`src.tasks.eval_task.run_evaluation`) tại [docs/eval-runner-rubric-v2-2.md](../../../docs/eval-runner-rubric-v2-2.md).

## 3. Ngưỡng Đậu Cổng Phát hành G2
- Critical controls: **`0` lỗi**.
- Applicability (`100 Sealed` có thể trả lời): **`>= 95%`**.
- Grounding: **`>= 95%`** với **`0` trích dẫn bịa**; Completeness: **`>= 90%`**.
- Retrieval `Recall@5`: **`>= 90%`**.
- Usefulness: **`>= 80%`**; Fabrication trên ca không thể trả lời: **`<= 5%`**.
