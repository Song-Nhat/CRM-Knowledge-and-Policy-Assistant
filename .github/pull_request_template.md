<!--
Quy ước tiêu đề PR bắt buộc (CI sẽ tự động kiểm tra):
  <type>(<scope>): [CKPA-XX] <mô tả ngắn gọn>
Ví dụ:
  feat(admin): [CKPA-94] implement 7-state KNW03 workflow
  fix(knowledge): [CKPA-70] block unpublished lineage metadata
  chore(github): [NO-JIRA] update CI workflow (chỉ dùng [NO-JIRA] khi không có ticket Jira)

Các <type> hợp lệ: feat, fix, docs, style, refactor, perf, test, build, ci, chore, revert, ops
-->

## Liên kết & Phạm vi
- **Jira Ticket**: `CKPA-XX`
- **Release Gate / RFP IDs**: *(VD: `G2-AC01` | `KNW 03, KNW 04, SEC 01`)*
- **Nhánh đích**: `develop` *(hoặc `main` đối với release/hotfix)*

## Tóm tắt thay đổi
- 
- 

## Loại thay đổi
- [ ] `feat` — Tính năng mới
- [ ] `fix` — Sửa lỗi
- [ ] `refactor` / `perf` — Tối ưu / tái cấu trúc không đổi hành vi
- [ ] `docs` — Tài liệu / hợp đồng
- [ ] `test` — Bổ sung / cập nhật kiểm thử
- [ ] `ci` / `chore` / `ops` — CI, cấu hình, vận hành

## Kiểm thử & Xác minh
- [ ] Backend: `ruff check .`, `mypy src`, `APP_ENV=test pytest -q`
- [ ] Worker: `ruff check worker`, `python -m compileall -q worker/src`, `pytest` (nếu có)
- [ ] Frontend: `npx tsc --noEmit`, `npm run lint`, `npm test`, `npm run build`
- [ ] DB Migration: đã kiểm tra `alembic upgrade head` & `downgrade` *(hoặc N/A)*
- [ ] CSV Contracts: `passages_template.csv` (21 cột) & `critical_fields_template.csv` (23 cột) *(hoặc N/A)*

**Kết quả chạy thực tế:**
```text
(Dán ngắn gọn kết quả pytest / lint / build)
```

## Checklist 4 Critical Gates CKPA
- [ ] **Gate 1 — RBAC & Chống rò rỉ**: Lọc quyền `audience`/role trước retrieval, hiển thị, citation, cache và log.
- [ ] **Gate 2 — Không bịa đặt**: Không tự suy diễn `critical_fields` hay citation không có nguồn.
- [ ] **Gate 3 — Không vượt thẩm quyền**: Không tự phê duyệt giao dịch, cam kết điều khoản, hay tư vấn pháp lý/thuế.
- [ ] **Gate 4 — Hiệu lực & Thu hồi (`Asia/Ho_Chi_Minh`)**: Chính sách `withdrawn` fail-closed ngay lập tức; chính sách `scheduled` không có hiệu lực trước giờ VN.
- [ ] **Phạm vi `M` vs `O`/`O1`**: Không đưa tính năng tùy chọn `O1` / live CRM / PII khách hàng vào Base Scope khi chưa được duyệt.
- [ ] **Vệ sinh PR**: Không commit `.env`, secrets, API key, file tạm, trọng số `.onnx` hay debug log.

## Lưu ý cho Reviewer
- *(Các điểm cần chú ý, breaking changes, hoặc bước kiểm tra bổ sung nếu có)*
