# 03 — Cơ sở Dữ liệu & Hợp đồng Dữ liệu / API

> Tài liệu đặc tả lược đồ cơ sở dữ liệu PostgreSQL 16 (**`25` bảng ORM** trên `9` module lưu trữ, **`10` Alembic migrations** tới `20261211_01`), hiện trạng đánh chỉ mục (`3` GIN trigram + `1` HNSW `vector_cosine_ops` + B-Tree khóa/tra cứu), hợp đồng `2` tệp CSV UTF-8 (`21` & `23` cột), danh mục `13` nhóm API `/api/v1/*` (`56` endpoints + `3` probe routes `/health`, `/ready`, `/health/ready`), header telemetry `X-CKPA-*`, bảng mã lỗi Fail-Closed, cấu trúc JSON `AnswerPackage` `7` phần và hợp đồng `8` Ports trong `shared/contracts.py` cho mốc `v0.3.7.8-g2-rc` (Spec 020 & Spec 021).

---

## 1. Hạ tầng PostgreSQL 16 & Extensions

Cấu hình khởi tạo CSDL nằm tại [infra/db/init.sql](../infra/db/init.sql) và kết nối qua SQLAlchemy 2.0 Async (`DATABASE_URL` trong [backend/src/db.py](../backend/src/db.py)):

| Extension | Trạng thái hiện tại | Vai trò kỹ thuật |
|---|---|---|
| `vector` (`pgvector 0.8+`) | Đã cài trong `init.sql` & migrations `b01d4334f030`, `20261208_01`, `20261208_02` | Lưu trữ vector `PassageEmbedding.embedding` với `Vector(settings.EMBEDDING_DIM)` (mặc định `1536` khớp `EMBEDDING_MODEL = "text-embedding-3-small"` khi bật `EMBEDDING_RUNTIME_ENABLED` / worker `index_passages`, tách biệt với cache RAM `1024d` của ONNX local `Vietnamese_Embedding`), dấu vân tay delta `content_sha256` và index HNSW `ix_passage_embeddings_embedding_hnsw`. |
| `unaccent` | Đã cài trong `init.sql` & migration `20261208_01` | Chuẩn hóa truy vấn và văn bản tiếng Việt bỏ dấu cho tìm kiếm tiếng Việt (`VN 01`). |
| `uuid-ossp` | Đã cài trong `init.sql` *(chưa có trong Alembic migration)* | Sinh định danh UUID khi cần tạo khóa tham chiếu nội bộ. |
| `pg_trgm` | Đã cài trong `init.sql` & migrations `20261208_01`, `20261208_02` | Hỗ trợ tìm kiếm mờ trigram với `3` GIN index (`ix_passages_title_trgm`, `ix_passages_content_trgm`, `ix_passages_clause_ref_trgm`) song hành cùng char-4gram TF-IDF & BM25+ trong `RetrievalService`. |

---

## 2. Sơ đồ Thực thể Quan hệ (`erDiagram`) & Danh mục 25 Bảng ORM

Tệp [backend/migrations/env.py](../backend/migrations/env.py) nạp `9` module có mô hình ORM, tạo thành **`25` bảng ORM** thông qua chuỗi **`10` Alembic migrations** tại `backend/migrations/versions/` (`b01d4334f030` → `20261121_01` → `20261123_01` → `20261127_01` → `20261128_01` → `20261130_01` → `20261207_01` → `20261208_01` → `20261208_02` → `20261211_01`). Bốn sub-module `policy/admin`, `knowledge/retrieval`, `policy/selection`, `answer/validation` xử lý logic miền không tạo bảng riêng.

```mermaid
erDiagram
    users ||--o{ user_roles : "has_roles"
    documents ||--o{ document_versions : "has_versions"
    document_versions ||--o{ passages : "contains"
    passages ||--|| passage_embeddings : "indexed_as"

    authority_matrix ||--o{ policies : "governs"
    policies ||--o{ policy_versions : "has_versions"
    document_versions ||--o{ policy_versions : "backs"
    policy_versions ||--o{ critical_fields : "defines"
    policy_versions ||--o{ policy_lifecycle_events : "audits"

    import_batches ||--|| import_manifests : "reconciles"
    import_batches ||--o{ import_records : "stages"
    import_batches ||--o{ quarantine_rows : "isolates"

    answer_packages ||--o{ answer_citations : "cites"
    evaluation_runs ||--o{ evaluation_case_results : "records"

    users {
        string id PK
        string email UK
        string full_name
        string company
        string branch
        string department
        boolean is_active
    }
    user_roles {
        int id PK
        string user_id FK
        string role_name
        string allowed_audiences
    }
    documents {
        string id PK
        string title
        string policy_family
        string authority_tier
        string owner
        string source_ref
    }
    document_versions {
        string id PK
        string document_id FK
        string approver
        datetime recorded_at
        datetime published_at
        datetime effective_from
        datetime effective_to
        string status
        string supersedes_version_id
    }
    passages {
        string id PK
        string document_id FK
        string document_version_id FK
        string title
        text content
        string source_ref
        int page_number
        string clause_ref
        string language
        string scope
        string audience
        string status
        boolean has_essential_attachments
        boolean is_tombstoned
    }
    passage_embeddings {
        string passage_id PK
        string embedding_model
        string content_sha256
        vector_1536 embedding
    }
    authority_matrix {
        string id PK
        string authority_tier
        string policy_family
        string owner_name
        string owner_role
        string backup_owner
        int escalation_sla_hours
    }
    policies {
        string id PK
        string title
        string policy_family
        string authority_entry_id FK
    }
    policy_versions {
        string id PK
        string policy_id FK
        string document_version_id FK
        string scope
        string audience
        string status
        datetime effective_from
        datetime effective_to
        datetime recorded_at
        string supersedes_version_id
        string owner
        string approver
    }
    critical_fields {
        string id PK
        string policy_id
        string policy_version_id FK
        string document_version_id
        string field_name
        string field_type
        string operator
        string value
        string unit
        string currency
        string approval_role
        string time_limit
        text exception_condition
        text required_documents
        string source_clause
        string scope
        string audience
        string status
    }
    policy_lifecycle_events {
        int id PK
        string policy_version_id FK
        string from_status
        string to_status
        string actor_id
        string actor_role
        text reason
    }
    import_batches {
        string id PK
        string source_type
        string batch_type
        datetime batch_timestamp
        string idempotency_key UK
        string submitted_by
        string status
    }
    import_manifests {
        string batch_id PK
        int expected_rows
        int received_rows
        int accepted_rows
        int rejected_rows
        int quarantined_rows
        json summary_json
    }
    import_records {
        int id PK
        string batch_id FK
        string source_type
        string record_id
        int row_number
        json raw_payload
    }
    quarantine_rows {
        int id PK
        string batch_id FK
        int row_number
        string record_id
        string reason_code
        text reason_detail
        json raw_payload
        boolean resolved
    }
    answer_packages {
        string id PK
        string task_id
        string user_id
        text original_question
        date governing_date
        string scope
        string status
        text guidance_text
        text hold_reason
        string referral_target
        boolean is_stale
        int llm_calls_used
        json package_payload
    }
    answer_citations {
        int id PK
        string answer_package_id FK
        string passage_id
        string document_version_id
        int page_number
        string clause_ref
    }
    change_impact_reports {
        string id PK
        string event_type
        string source_type
        string source_id
        string policy_version_id
        string document_version_id
        string actor_id
        text reason
        int stale_answers_marked
        int active_view_refresh_interval_seconds
    }
    local_referrals {
        string id PK
        string task_id
        string answer_package_id
        string requester_id
        string target_owner
        string policy_family
        text question_summary
        string status
        text owner_response
        text resolution_note
    }
    feedback_candidates {
        string id PK
        string task_id
        string answer_package_id
        string reporter_id
        string reason
        string unanswered_topic
        text comment
        string candidate_status
        boolean auto_applied
    }
    audit_logs {
        int id PK
        string actor_id
        string actor_role
        string action
        string resource_type
        string resource_id
        string outcome
        text detail
        json metadata_json
    }
    usage_cost_meters {
        int id PK
        string month_key
        string task_id
        string answer_package_id
        int llm_calls
        int input_tokens
        int output_tokens
        boolean is_hold
        boolean is_error
        numeric estimated_cost_vnd
    }
    pilot_effort_logs {
        string id PK
        string task_id
        string answer_package_id
        string actor_id
        string pilot_arm
        string outcome
        int lookup_seconds
        int verify_seconds
        int manual_rework_seconds
        int total_seconds
        boolean is_lost_effort
        text note
    }
    evaluation_runs {
        string id PK
        string release_gate
        string partition
        string evaluator_id
        int total_cases
        int critical_control_errors
        float applicability_rate
        float grounding_rate
        float completeness_rate
        float recall_at_5
        float usefulness_rate
        float fabrication_on_unanswerable_rate
        boolean passed_thresholds
        text notes
    }
    evaluation_case_results {
        int id PK
        string run_id FK
        string case_id
        string partition
        string category
        boolean is_answerable
        boolean passed
        boolean critical_error
        text detail
    }
```

### 2.1 Tóm tắt 25 Bảng ORM theo Bounded Context & Hiện trạng Index

| Bounded Context / Module | Danh sách Bảng ORM (`__tablename__`) | Hiện trạng Khóa & Index trong `10` Alembic Migrations (`3` GIN trigram + `1` HNSW + B-Tree) |
|---|---|---|
| `identity` | `users`, `user_roles` | `users.email` (`unique, index`), `user_roles(user_id, role_name)` (`uq_user_role`); migration `20261211_01` seed sẵn `20` tài khoản mẫu SongNhat vào `users`/`user_roles` khi bảng `users` đang trống. |
| `knowledge` | `documents`, `document_versions`, `passages`, `passage_embeddings`, `change_impact_reports` | B-Tree đơn trên `status`, `document_id`, `document_version_id`, `is_tombstoned`, `policy_version_id`, `passage_embeddings.content_sha256` (`20261208_02`); migrations `20261208_01` & `20261208_02` (dialect-guarded PostgreSQL) bổ sung `unaccent`/`pg_trgm`, `3` GIN trigram index (`ix_passages_title_trgm`, `ix_passages_content_trgm`, `ix_passages_clause_ref_trgm`) và `1` HNSW index (`ix_passage_embeddings_embedding_hnsw` `vector_cosine_ops`). `change_impact_reports` lưu thay đổi nguồn, số answer bị stale (qua `AnswerStalePort`) và `active_view_refresh_interval_seconds=60`. |
| `knowledge/ingestion` | `import_batches`, `import_manifests`, `import_records`, `quarantine_rows` | `import_batches.idempotency_key` (`unique`), `uq_import_record_batch_id` đảm bảo retry idempotent; `import_records` lưu staging dòng hợp lệ; `quarantine_rows` hỗ trợ Steward xử lý hàng đợi lỗi. |
| `policy` | `authority_matrix`, `policies`, `policy_versions`, `critical_fields`, `policy_lifecycle_events` | B-Tree đơn trên `status`, `policy_id`, `policy_version_id`, `document_version_id`, `is_tombstoned`; giữ audit bất biến trên `policy_lifecycle_events`. *(Composite `(status, effective_from, effective_to)` chưa tạo trong migration — đủ nhanh với trần Base Scope `<= 30` tài liệu.)* |
| `answer` | `answer_packages`, `answer_citations` | Lưu đồng bộ sau validation; index `task_id`, `user_id`, `status`, `is_stale`, `answer_citations.document_version_id` & `policy_version_id` (`20261130_01`) hỗ trợ đánh dấu stale theo `KNW 04`. |
| `collaboration/referral` | `local_referrals` | Index `task_id`, `answer_package_id`, `requester_id`, `target_owner`, `status`, `owner_role`, `hold_reason` (`20261127_01`). |
| `collaboration/feedback` | `feedback_candidates` | Index `task_id`, `answer_package_id`, `reporter_id`, `reason`; mặc định `auto_applied=False`. |
| `audit` | `audit_logs`, `usage_cost_meters`, `pilot_effort_logs` | Index `actor_id`, `action`, `month_key`, `task_id`; bảng `pilot_effort_logs` (`20261207_01`, Gate G3 Telemetry) có 5 index (`task_id`, `answer_package_id`, `actor_id`, `outcome`, `is_lost_effort`). |
| `audit/evaluation` | `evaluation_runs`, `evaluation_case_results` | Index `release_gate`, `partition`, `run_id`, `case_id` tách biệt `real_200` (`dev_60/val_40/sealed_100`) và `challenges_80`. |

*(Lưu ý: Toàn bộ 25 bảng đều kế thừa `TimestampMixin` với cột `created_at` và `updated_at` kiểu `DateTime(timezone=True)`; hiện chưa bật PostgreSQL Row-Level Security — phân quyền thực thi bằng SQL/Python tầng ứng dụng và Layer 5 re-fetch.)*

**KNW 04 Change Impact:** Khi lifecycle sang `effective`, `superseded` hoặc `withdrawn`, khi thu hồi tức thời, hoặc khi ingestion thay đổi/tombstone nguồn authoritative, hệ thống ghi `change_impact_reports` và đồng bộ đánh dấu stale các answer package có citation đến document version bị ảnh hưởng. `POST /api/v1/validation/verify` đọc trạng thái stale đã lưu và kiểm tra lại passage/citation từ DB; không tin trạng thái do client gửi. Giao diện Chat/Evidence kiểm tra khi focus và polling mỗi `60` giây; thay đổi đang mở có thể được phát hiện trễ tối đa một chu kỳ polling.

---

## 3. Hợp đồng 2 CSV UTF-8 (`data/templates/`) & Quy tắc Ingestion

### 3.1 Nguyên tắc chung (`DAT 01, DAT 02, DAT 08`)
- **Định dạng mã hóa:** Bắt buộc UTF-8 (`utf-8` hoặc `utf-8-sig`); cấm TCVN3, VNI-Windows, Windows-1258.
- **Tần suất & Trần khối lượng:** Tối đa `1` batch/ngày/schema, tối đa **`500` dòng** thay đổi/batch (`IMPORT_MAX_ROWS_PER_BATCH=500`).
- **Tách biệt `full_snapshot` vs `delta` (`BatchType`):** Mỗi batch phải ghi rõ `batch_type` và `idempotency_key` duy nhất; xuất `ImportManifest` bảo toàn cân bằng `expected_rows` vs `accepted_rows + rejected_rows + quarantined_rows`.
- **Partial Apply Full-Snapshot (`DAT 02`):** Các dòng `accepted` được upsert vào trạng thái chuẩn. Các dòng `quarantined` không ghi đè bản ghi chuẩn; nếu ID đã tồn tại, giữ nguyên bản `last-known-good` cũ. Toàn lô vẫn bảo toàn `expected_rows = accepted_rows + quarantined_rows`.
- **Tombstone trong Full-Snapshot:** Chỉ tombstone bản ghi `active` thuộc họ/`scope` của lô và vắng mặt hoàn toàn trong file CSV mới, đồng thời không nằm trong danh sách lỗi/ID quarantine của lô. Không tombstone theo dòng bị thiếu ID hoặc dòng lỗi định dạng ID.
- **Tombstone trong Delta:** Không tombstone bản ghi vắng mặt. Chỉ thực thi xóa mềm khi dòng CSV có `record_action = tombstone` hoặc `delete` tường minh.
- **Idempotency & Late-Batch Guard:** Chạy lại cùng `idempotency_key` và cùng SHA-256 payload là no-op và trả kết quả batch cũ. Cùng key nhưng payload khác trả `409 Conflict`.
- **Mốc thứ tự lô:** Dùng `batch_timestamp` UTC+7/ISO-8601 do nguồn xuất bản; không dùng `source_recorded_at`/`recorded_at` để so sánh batch muộn. Nếu `incoming.batch_timestamp < current.last_batch_timestamp` thì bỏ qua batch. Nếu bằng nhau, chỉ cập nhật khi ID phiên bản `document_version_id/policy_version_id` có bằng chứng cao hơn; nếu không có, từ chối cập nhật.
- **Xóa tường minh (`Tombstone`):** Thiếu dòng trong CSV tuyệt đối không tự hiểu là lệnh xóa; xóa hợp lệ phải dùng `record_action = "tombstone"` hoặc đối soát `full_snapshot` đã duyệt.
- **Snapshot Age:** `snapshot_age_seconds = now_utc - latest_committed_batch_timestamp`; age tính theo timestamp batch đã commit, không tính thời gian server nhận file.
- **Tách biệt `O1` (`DAT 07`):** Không tồn tại CSV template thứ `3` cho ngữ cảnh khách hàng trong Base Scope.
- **Feature flag O1:** `ENABLE_O1_CONTEXT_IMPORT=false` mặc định. Khi tắt, API O1 trả `403 O1_OPTION_DISABLED_IN_BASE_SCOPE`; không nạp hồ sơ khách hàng. Khi bật phải dùng validator O1 riêng, context allowlist, trần 2.000 dòng và bảng riêng ngoài bảng tri thức chính sách. Trạng thái mua O1 cần S1/Purchaser xác nhận trước khi thay đổi `.env`.
- **Kiểm chứng checksum & quarantine:** Khi gửi manifest G1, validator đối chiếu SHA-256 theo đúng canonical field set của `data/g1/scripts/validate_g1_repo.ps1`. Dòng hợp lệ được lưu vào `import_records` theo batch; dòng lỗi giữ nguyên payload trong `quarantine_rows`. Đây là vùng staging, không tự phát hành bản ghi vào retrieval.
- **Nạp có kiểm soát:** `POST /api/v1/ingestion/csv/import` yêu cầu `idempotency_key` và manifest checksum. Nạp lại cùng key/cùng nội dung trả lại cùng batch; dùng lại key với nội dung khác trả `409`.

### 3.2 `passages_template.csv` — `21` Cột UTF-8
Khớp 100% `PASSAGES_CSV_COLUMNS` trong [backend/src/modules/knowledge/ingestion/service.py](../backend/src/modules/knowledge/ingestion/service.py) và tệp mẫu [data/templates/passages_template.csv](../data/templates/passages_template.csv):

| STT | Tên cột | Kiểu | Bắt buộc | Quy tắc kiểm tra & Quarantine |
|---:|---|---|:---:|---|
| 1 | `passage_id` | `string` | Có | Mã định danh đoạn ổn định duy nhất (VD: `PAS-001`) |
| 2 | `document_id` | `string` | Có | Mã tài liệu gốc ổn định (`<= 30` tài liệu active) |
| 3 | `document_version_id` | `string` | Có | Mã phiên bản tài liệu (VD: `VER-001`) |
| 4 | `title` | `string` | Có | Tiêu đề tài liệu / điều khoản |
| 5 | `content` | `text` | Có | Văn bản đã biên tập, **`<= 6.000` ký tự Unicode**; vượt -> `PASSAGE_TOO_LONG` |
| 6 | `source_ref` | `string` | Có | Tham chiếu nguồn kho gốc ổn định (VD: `SP-POL-2026-001`) |
| 7 | `page_number` | `integer` | Có | Số trang bản gốc (`>= 1`) |
| 8 | `clause_ref` | `string` | Có | Điều/khoản/mục gốc (VD: `Điều 2.3`) |
| 9 | `language` | `enum` | Có | `vi` (mặc định) hoặc `en` (nếu có ngôn ngữ chi phối đã duyệt) |
| 10 | `owner` | `string` | Có | Chủ sở hữu chính sách (`Policy Owner`) |
| 11 | `approver` | `string` | Khi duyệt | Người phê duyệt có thẩm quyền (`DAT 01`) |
| 12 | `recorded_at` | `ISO-8601` | Có | Thời điểm hệ thống ghi nhận nguồn (`Asia/Ho_Chi_Minh`; thứ tự chống late-batch dùng `batch_timestamp` của lô) |
| 13 | `published_at` | `ISO-8601` | Khi phát hành | Thời điểm phát hành (`DAT 01`, tách biệt `effective_from`) |
| 14 | `effective_from` | `ISO-8601` | Có | Thời điểm bắt đầu hiệu lực (`Asia/Ho_Chi_Minh`) |
| 15 | `effective_to` | `ISO-8601` | Không | Thời điểm hết hiệu lực (để trống nếu vô thời hạn) |
| 16 | `scope` | `string` | Có | 6 chiều phạm vi (`company:SN;branch:all;role:sales;customer_group:all;product:all`) |
| 17 | `audience` | `string` | Có | Danh sách vai trò được phép xem (`reader,policy_owner,steward,administrator`) |
| 18 | `status` | `enum` | Có | `draft`, `owner_reviewed`, `approved`, `scheduled`, `effective`, `superseded`, `withdrawn` |
| 19 | `supersedes` | `string` | Không | ID phiên bản bị thay thế (`DAT 01, DAT 05`) |
| 20 | `has_essential_attachments` | `boolean` | Có | Phải là `true`; khác `true` -> **`MISSING_ESSENTIAL_ATTACHMENTS`** vào Quarantine (`DAT 08`) |
| 21 | `record_action` | `enum` | Có | `upsert` hoặc `tombstone`; khác -> **`INVALID_RECORD_ACTION`** |

### 3.3 `critical_fields_template.csv` — `23` Cột UTF-8
Khớp 100% `CRITICAL_FIELDS_CSV_COLUMNS` trong [backend/src/modules/knowledge/ingestion/service.py](../backend/src/modules/knowledge/ingestion/service.py) và tệp mẫu [data/templates/critical_fields_template.csv](../data/templates/critical_fields_template.csv):

| STT | Tên cột | Kiểu | Bắt buộc | Quy tắc kiểm tra (`DAT 06, OPS 04`) |
|---:|---|---|:---:|---|
| 1 | `field_id` | `string` | Có | Mã định danh trường ổn định (VD: `CF-001`; tối đa `50` dòng Base Scope) |
| 2 | `policy_id` | `string` | Có | Mã chính sách (`POL-001`) |
| 3 | `policy_version_id` | `string` | Có | Mã phiên bản chính sách (`PVER-001`) |
| 4 | `document_version_id` | `string` | Có | Mã phiên bản tài liệu nguồn (`VER-001`) |
| 5 | `field_name` | `string` | Có | Tên trường chính sách (VD: `Hạn mức chiết khấu tiêu chuẩn tối đa`) |
| 6 | `field_type` | `enum` | Có | `number`, `currency`, `duration`, `role`, `document_list`, `boolean`, `text_rule` |
| 7 | `operator` | `enum` | Có | `<=`, `<`, `>=`, `>`, `==`, `in`, `between`, `required` |
| 8 | `value` | `string` | Có | Giá trị chuẩn hóa (VD: `10`, `50000000`, `5;10`) |
| 9 | `unit` | `string` | Điều kiện | Đơn vị đo (`%`, `ngày làm việc`, `giờ`, `tháng`) |
| 10 | `currency` | `string` | Điều kiện | Bắt buộc (`VND`/`USD`) khi `field_type=currency`; thiếu -> **`MISSING_CURRENCY_UNIT`** (`OPS 04`) |
| 11 | `approval_role` | `string` | Có | Vai trò có thẩm quyền duyệt (VD: `Sales Manager`) |
| 12 | `time_limit` | `string` | Không | Hạn xử lý (VD: `24 gio lam viec`) |
| 13 | `exception_condition` | `string` | Không | Điều kiện ngoại lệ hoặc `none` |
| 14 | `required_documents` | `string` | Không | Tài liệu bắt buộc phân tách bởi dấu `;` |
| 15 | `effective_from` | `ISO-8601` | Có | Thời điểm bắt đầu hiệu lực (`Asia/Ho_Chi_Minh`) |
| 16 | `effective_to` | `ISO-8601` | Không | Thời điểm hết hiệu lực |
| 17 | `scope` | `string` | Có | Phạm vi áp dụng khớp `passages` |
| 18 | `audience` | `string` | Có | Đối tượng được phép xem (`SEC 01`) |
| 19 | `source_clause` | `string` | Có | Điều khoản/trang gốc (VD: `Điều 2.3, trang 4`) |
| 20 | `owner` | `string` | Có | Chủ sở hữu chính sách |
| 21 | `approver` | `string` | Có | Người phê duyệt giá trị chính xác (`Phụ lục C`) |
| 22 | `status` | `enum` | Có | Trạng thái vòng đời (`draft` .. `withdrawn`) |
| 23 | `record_action` | `enum` | Có | `upsert` hoặc `tombstone` (`DAT 02`) |

### 3.4 Bảng Mã lỗi Quarantine Hiện hữu (`IngestionService`)
- `SCHEMA_HEADER_MISMATCH`: Sai tên hoặc số lượng cột (`!= 21` hoặc `!= 23`).
- `BATCH_LIMIT_EXCEEDED`: Số dòng vượt quá `500` dòng/batch (`IMPORT_MAX_ROWS_PER_BATCH`).
- `INVALID_RECORD_ACTION`: Giá trị `record_action` không phải `upsert` hay `tombstone`.
- `PASSAGE_TOO_LONG`: Độ dài `content` vượt `6.000` ký tự Unicode (`PASSAGE_MAX_CHARS`).
- `MISSING_ESSENTIAL_ATTACHMENTS`: Cờ `has_essential_attachments != "true"` (`DAT 08`).
- `MISSING_CURRENCY_UNIT`: Dòng `field_type == "currency"` bị thiếu `currency` (`OPS 04`).
- `MISSING_REQUIRED_FIELD`, `INVALID_*`, `DUPLICATE_RECORD_ID`, `CHECKSUM_MISSING`, `CHECKSUM_MISMATCH`: Lỗi giá trị/kiểu từng dòng; dòng được cách ly và lưu raw payload.

---

## 4. Danh mục 13 Nhóm API `/api/v1/*` & Bảng Mã lỗi Fail-Closed

### 4.1 Danh mục Endpoints Thực tế (`backend/src/main.py` — `56` endpoints `/api/v1/*` + `3` probe routes)
*(Không có endpoint công khai nào ngoài `GET /health`, `GET /ready`, `GET /health/ready`, `GET /api/v1/selection/health`, `POST /api/v1/identity/token`, và `GET /api/v1/identity/dev-users` ở riêng `development`/`test`. Trong `staging`/`production`, `/docs`, `/redoc`, `/openapi.json` và `/api/v1/identity/dev-users` bị tắt hoàn toàn.)*

| Nhóm Prefix | Endpoint cụ thể | Quyền RBAC yêu cầu | Chức năng chính |
|---|---|---|---|
| **Probes** | `GET /health`, `GET /ready`, `GET /health/ready` | Public | Liveness & readiness probe (`/health/ready` là alias của `/ready`) kiểm tra sống DB (`SELECT 1`) + Redis (`PING`), `timezone`, `streaming_enabled` (`false`), `mounted_modules` (`13`). |
| **1. `identity`** (`11`) | `POST /api/v1/identity/token`, `GET /api/v1/identity/dev-users`, `POST /api/v1/identity/logout`, `GET /api/v1/identity/me`, `POST /api/v1/identity/check-permission`, `GET /api/v1/identity/iam-status`, `GET /api/v1/identity/users`, `POST /api/v1/identity/users`, `PATCH /api/v1/identity/users/{user_id}`, `PUT /api/v1/identity/users/{user_id}/roles`, `POST /api/v1/identity/users/{user_id}/status` | Public (`/token`); Dev/Test only (`/dev-users`, trả `404` ở `staging`/`production`); Authenticated (`/logout`, `/me`, `/check-permission`); `administrator`, `privacy_security_owner` (`/iam-status`, `GET /users`); `administrator` (`POST/PATCH /users*`, `PUT /roles`, `POST /status`) | Xác thực OIDC/JWT (ép OIDC ở `staging`/`production`), danh sách dev quick-login từ DB, giải phóng slot phiên đồng thời (`<= 5`), quản trị danh bạ user DB & phân quyền RBAC có SoD + thu hồi JWT tức thời. |
| **2. `ingestion`** (`4`) | `POST /api/v1/ingestion/csv/validate`, `POST /api/v1/ingestion/csv/import`, `POST /api/v1/ingestion/o1/context/import`, `GET /api/v1/ingestion/quarantine` | `steward`, `policy_owner`, `administrator` | Dry-run hoặc nạp có kiểm soát `2` CSV UTF-8 (`21`/`23` cột, `<= 10 MB`) kèm manifest checksum và kích hoạt `IndexingDispatchPort`; chốt chặn `O1` fail-closed `403` (hoặc `501` nếu bật cờ); xem hàng đợi `QuarantineRow`. |
| **3. `knowledge`** (`3`) | `GET /api/v1/knowledge/passages/{passage_id}`, `GET /api/v1/knowledge/documents/{document_id}/lineage`, `GET /api/v1/knowledge/snapshot-age` | Authenticated (`audience` checked) | Xem chi tiết nguồn trực tiếp (thực thi `403`/`409` đồng nhất với `/chat`), lịch sử `supersedes` & độ tuổi snapshot. |
| **4. `policy`** (`3`) | `GET /api/v1/policy/authority-matrix`, `GET /api/v1/policy/versions/{policy_version_id}/critical-fields`, `POST /api/v1/policy/threshold-check` | Authenticated | Đọc `5` lớp thẩm quyền, lấy `CriticalField` từ DB & tính so sánh biên ngoài LLM. |
| **5. `retrieval`** (`1`) | `POST /api/v1/retrieval/search` | Authenticated | Chuẩn hóa truy vấn tiếng Việt + tìm kiếm hybrid pre-filtered (`<= 8` đoạn). |
| **6. `answer`** (`3`) | `POST /api/v1/answer`, `POST /api/v1/answer/follow-up`, `POST /api/v1/answer/regenerate` | Authenticated (`allow_future_preview`: `policy_owner`, `steward`, `administrator`) | Trả `AnswerPackage` `7` phần đồng bộ sau Layer 5 validation (không stream), giữ `task_id` và gắn headers telemetry `X-CKPA-Input-Tokens`, `X-CKPA-Output-Tokens`, `X-CKPA-Stage-Timings-Ms`, `X-CKPA-Silent-Truncation`, `X-CKPA-Prompt-Version`, `X-CKPA-Dropped-Passages`. |
| **7. `validation`** (`1`) | `POST /api/v1/validation/verify` | Authenticated | Đọc stale flag đã lưu và kiểm tra lại từng citation/passage/critical field từ DB ngay trước hiển thị; trả `active_view_refresh_interval_seconds=60` (`KNW 04`, `OPS 05`). |
| **8. `referral`** (`5`) | `POST /api/v1/referral`, `POST /api/v1/referral/annex-b`, `GET /api/v1/referral`, `GET /api/v1/referral/{referral_id}`, `PATCH /api/v1/referral/{referral_id}` | Authenticated (`PATCH`: `policy_owner`, `referral_handler`, `steward`, `administrator`) | Tạo, đánh giá 9 ca Phụ lục B (`SC-01..SC-09`), tra cứu và cập nhật phiếu chuyển xử lý nội bộ (`referred` → `owner_responded` → `closed`). |
| **9. `feedback`** (`4`) | `POST /api/v1/feedback`, `GET /api/v1/feedback/candidates`, `GET /api/v1/feedback/unanswered-topics`, `GET /api/v1/feedback/curation-export` | Authenticated (`POST`); `steward`, `policy_owner`, `administrator` (`GET`) | Ghi nhận đúng `5` phân loại `KNW 07` vào hàng đợi (`auto_applied=false`); thống kê topic ẩn danh chỉ trả nhóm có `k >= 5` và xuất gói rà soát đã lọc PII. |
| **10. `audit`** (`6`) | `GET /api/v1/audit/logs`, `GET /api/v1/audit/cost-meter`, `GET /api/v1/audit/export-open`, `POST /api/v1/audit/effort-logs`, `GET /api/v1/audit/effort-logs`, `GET /api/v1/audit/effort-logs/export.csv` | `/logs`: `privacy_security_owner`, `administrator`; `/cost-meter`: `administrator`, `policy_owner`; `/export-open`: `administrator`, `policy_owner`, `steward`; `POST/GET /effort-logs`: Authenticated (`POST` chặn `independent_evaluator` theo SoD); `/export.csv`: `administrator`, `policy_owner`, `steward`, `privacy_security_owner`, `independent_evaluator` | Audit log hạn chế quyền, theo dõi quota tháng, xuất mở `OPS 08` (`OpenExportResponse`: `format="json"`, `schema_version="1.0"`, `included_datasets` & `record_counts` đếm `passages`/`critical_fields`/`referrals` trực tiếp từ DB; gói ZIP v2.0 `/export-open/bundle` nằm trên lộ trình G4), và thu thập/xuất CSV nỗ lực Pilot Gate G3 (`PilotEffortLog`). |
| **11. `evaluation`** (`3`) | `POST /api/v1/evaluation/runs`, `GET /api/v1/evaluation/runs`, `GET /api/v1/evaluation/runs/{run_id}/cases` | `POST /runs`: `independent_evaluator`, `administrator`; `GET /runs*`: Authenticated (chặn dev truy cập `sealed_100`) | Ghi nhận & đọc kết quả run cùng chi tiết từng case theo phân vùng độc lập Chinese Wall. |
| **12. `selection`** (`3`) | `GET /api/v1/selection/scope-options`, `POST /api/v1/selection/run`, `GET /api/v1/selection/health` | Authenticated (`/scope-options`, `/run`; `allow_future_preview`: `policy_owner`, `steward`, `administrator`); Public (`/health`) | Trả danh sách giá trị `6` chiều `scope` đồng bộ DB, phân giải `governing_date` (UTC+7), khớp `scope` (`DAT 04`), tra cứu `critical_fields` và quyết định `HOLD` xác định (0% LLM). |
| **13. `admin`** (`9`) | `POST /api/v1/admin/policies/{policy_version_id}/transition`, `POST /api/v1/admin/policies/{policy_version_id}/withdraw`, `POST /api/v1/admin/emergency-disable`, `GET /api/v1/admin/emergency-disable`, `GET /api/v1/admin/ops-summary`, `POST /api/v1/admin/reindex-embeddings`, `GET /api/v1/admin/uptime-probe`, `GET /api/v1/admin/change-impacts`, `GET /api/v1/admin/manual-csv-fallback` | `transition`/`withdraw`/`POST emergency-disable`: `policy_owner`, `administrator`; `POST /reindex-embeddings`: `steward`, `administrator`; `ops-summary`/`uptime-probe`/`change-impacts`: `steward`, `policy_owner`, `administrator`; `GET emergency-disable` & `manual-csv-fallback`: Authenticated | Chuyển trạng thái vòng đời, rút chính sách tức thời (`<= 300s`), tắt khẩn cấp trên Redis shared state, kích hoạt đồng bộ lại `pgvector`, đo uptime `OPS 06`, xem Change Impact & tải CSV dự phòng đã lọc RBAC. |

### 4.2 Bảng Mã lỗi Fail-Closed Thống nhất (`backend/src/main.py`, `shared/exceptions.py` & `shared/auth.py`)

Mọi lỗi `4xx`/`5xx` (domain `CKPAError`, `RequestValidationError`, `StarletteHTTPException`, `PermissionError`, `IntegrityError`, `DataError`, mất kết nối CSDL và lỗi nội bộ `500`) đều được trả thống nhất theo `StandardErrorEnvelope` JSON `{"error_code": "...", "detail": ..., "request_id": "..."}` kèm đầy đủ header `SEC 06` (`X-Request-ID`, `Cache-Control: no-store`, v.v.) và ghi `error_code` tương ứng vào log `http_request`:

| HTTP Status | `error_code` / Exception | Điều kiện kích hoạt Fail-Closed |
|---|---|---|
| `401 Unauthorized` | `UNAUTHORIZED` (`HTTPException`) | Chưa gửi header `Authorization: Bearer ...` hoặc token hết hạn/đã thu hồi (giữ nguyên header `WWW-Authenticate` nếu có). |
| `403 Forbidden` | `ACCESS_DENIED` (`AccessDenied`), `O1_OPTION_DISABLED_IN_BASE_SCOPE` (`O1OptionDisabledError`), `FUTURE_PREVIEW_FORBIDDEN`, `FORBIDDEN` (`PermissionError`) | Thiếu vai trò `require_roles`, không khớp `audience`, truy cập `superseded` khi không bật historical mode, bật tùy chọn `O1` ở Base Scope, xem trước `scheduled` trái phép, hoặc vi phạm **Chinese Wall `sealed_100`**. |
| `404 Not Found` | `POLICY_NOT_FOUND` (`PolicyNotFound`), `NOT_FOUND` | Không tìm thấy `document_id`, `passage_id`, `policy_version_id`, `eval_run_id`, `referral_id` hoặc tuyến đường không tồn tại. |
| `405 Method Not Allowed` | `METHOD_NOT_ALLOWED` | Phương thức HTTP không được tuyến đường hỗ trợ. |
| `409 Conflict` | `POLICY_WITHDRAWN`, `STALE_ANSWER_BLOCKED`, `SOURCE_CONFLICT`, `DATA_CONFLICT` (`IntegrityError`), `IDEMPOTENCY_CONFLICT` (`IdempotencyKeyConflict`), `STALE_BATCH_REJECTED` (`StaleBatchRejected`) | Nguồn bị `withdrawn`/`tombstoned` (*Worked Case 9*), câu trả lời đã `stale`, vi phạm ràng buộc duy nhất/khóa ngoại CSDL (không bao giờ trả nhầm `503`), trùng khóa idempotency khác nội dung, lô CSV cũ hơn snapshot hiện hành, hoặc chuyển vòng đời trái phép. |
| `413 Content Too Large` | `PAYLOAD_TOO_LARGE` | Tệp CSV/manifest tải lên vượt trần `10 MB`. |
| `422 Unprocessable Content` | `VALIDATION_ERROR` (`RequestValidationError`), `INVALID_INPUT` (`InvalidInputError`/`DataError`), `INSUFFICIENT_EVIDENCE`, `CITATION_INVALID`, `CRITICAL_FIELD_MISSING`, `CORPUS_CEILING_EXCEEDED` (`CorpusCeilingExceeded`) | Lỗi schema/kiểu dữ liệu đầu vào (đã lọc bỏ `input` thô để tránh rò PII; từ chối chuỗi chỉ chứa khoảng trắng, ngưỡng không hữu hạn `NaN`/`Infinity` hoặc khoảng `between` đảo ngược `low > high`, `month_key` ngoài `01`–`12`, `date_from > date_to`, `critical_control_errors > total_cases`), thiếu nguồn xác thực, sai lệch trích dẫn nguyên văn (`quoted_text`), thiếu trường trọng yếu bắt buộc, hoặc vượt trần kho tri thức Base Scope (`<= 500` đoạn / `50` tài liệu). |
| `429 Too Many Requests` | `QUOTA_EXCEEDED` (`QuotaExceeded`), `TOO_MANY_REQUESTS` | Vượt trần tháng `1.000` `AnswerPackage` / `2.000` LLM calls (Common Bid Basis) hoặc chạm trần phiên đồng thời (`5`). |
| `500 Internal Server Error` | `CONFIGURATION_ERROR` (`ConfigurationError`), `INTERNAL_SERVER_ERROR` | Thiếu cấu hình máy chủ bắt buộc hoặc ngoại lệ bất ngờ — luôn trả thông điệp an toàn, tuyệt đối không lộ traceback hay đường dẫn nội bộ. |
| `501 Not Implemented` | `NOT_IMPLEMENTED` | Chốt fail-closed khi nhà cung cấp Auth hoặc bộ nhập `O1` chưa bật/chưa cấu hình. |
| `503 Service Unavailable` | `AUTHORITY_UNAVAILABLE` (`AuthorityUnavailable`, lỗi kết nối DB thật sự, `/ready` & `/health` khi dependency suy giảm), `EXTERNAL_SERVICE_UNAVAILABLE` (`ExternalServiceError`), `SERVICE_UNAVAILABLE` | Không kiểm tra được trạng thái thẩm quyền trên PostgreSQL/Redis, lỗi thanh lọc cache thu hồi (`POST /admin/policies/{id}/withdraw` fail-closed có giới hạn thời gian), hoặc dịch vụ phụ thuộc tạm ngưng — chặn trả lời & chuyển tra cứu thủ công. |

---

## 5. Hợp đồng JSON `AnswerPackage` 7 Phần & Hợp đồng `shared/contracts.py`

### 5.1 Hợp đồng JSON `AnswerPackage` 7 Phần
Khớp hoàn toàn giữa [backend/src/modules/answer/schemas.py](../backend/src/modules/answer/schemas.py) (`extra="forbid"`) và [frontend/src/types/answer.ts](../frontend/src/types/answer.ts):

```json
{
  "answer_id": "ANS-9F2A1C4E10",
  "task_id": "TASK-3B8D12A1",
  "status": "answered",
  "original_question": "Báo giá chiết khấu 12% cho động cơ tiêu chuẩn cần ai phê duyệt?",
  "governing_date": "2026-11-18",
  "timezone": "Asia/Ho_Chi_Minh",
  "scope": "company:SN;branch:all;role:sales;customer_category:all;product:all;transaction_scope:all",
  "scope_matched_dimensions": {
    "company": "SN",
    "branch": "all",
    "role": "sales",
    "customer_category": "all",
    "product": "all",
    "transaction_scope": "all"
  },
  "is_historical": false,
  "is_future_preview": false,
  "guidance_text": "Mức chiết khấu tiêu chuẩn tối đa là 10%. Với mức đề xuất 12% (vượt ngưỡng 10%), nhân viên phải trình Giám đốc Kinh doanh phê duyệt ngoại lệ bằng văn bản trước khi gửi báo giá.",
  "guidance_word_count": 37,
  "verbatim_quotes": [
    "Chiết khấu tối đa cho đơn hàng tiêu chuẩn là 10%; mọi trường hợp vượt 10% phải chuyển Giám đốc Kinh doanh phê duyệt bằng văn bản trước khi báo giá."
  ],
  "citations": [
    {
      "document_id": "DOC-001",
      "document_version_id": "VER-001",
      "passage_id": "PAS-001",
      "title": "Quy định hạn mức chiết khấu thương mại",
      "page_number": 4,
      "clause_ref": "Điều 2.3",
      "quoted_text": "Chiết khấu tối đa cho đơn hàng tiêu chuẩn là 10%; mọi trường hợp vượt 10% phải chuyển Giám đốc Kinh doanh phê duyệt bằng văn bản trước khi báo giá.",
      "evidence_url": "/evidence?passage_id=PAS-001",
      "effective_date": "2026-11-01",
      "owner": "policy_owner"
    }
  ],
  "critical_fields": [
    {
      "field_id": "CF-001",
      "policy_id": "POL-001",
      "policy_version_id": "PVER-001",
      "document_version_id": "VER-001",
      "field_name": "Hạn mức chiết khấu tiêu chuẩn tối đa",
      "field_type": "number",
      "operator": "<=",
      "value": "10",
      "unit": "%",
      "currency": null,
      "approval_role": "Sales Manager",
      "time_limit": "24 gio lam viec",
      "exception_condition": "Vượt 10% cần trình Giám đốc Kinh doanh duyệt ngoại lệ",
      "required_documents": ["Phieu de xuat bao gia", "Bang tinh gia von"],
      "source_clause": "Điều 2.3, trang 4",
      "status": "effective"
    }
  ],
  "critical_field_cap_warning": null,
  "missing_facts": [],
  "hold_reason": null,
  "uncertainty_note": null,
  "referral_target": "policy_owner",
  "internal_use_warning": "Hướng dẫn làm việc nội bộ — nhân viên phải kiểm tra hoàn cảnh, nguồn hiện hành và thẩm quyền trước khi hành động; không thay thế phê duyệt hay thực thi.",
  "o1_enabled": false,
  "o1_record": null,
  "pii_warning": null,
  "snapshot_age_hours": 2.5,
  "llm_calls_used": 1
}
```

### 5.2 Hợp đồng [backend/src/shared/contracts.py](../backend/src/shared/contracts.py) — Baseline `v0.3.7.8-g2-rc` (Spec 020 & Spec 021)
Tệp [backend/src/shared/contracts.py](../backend/src/shared/contracts.py) chuẩn hóa `5` value objects (`@dataclass(frozen=True, slots=True)`) và `8` `@runtime_checkable` `Protocol` ports làm ranh giới giao tiếp chuẩn giữa `5` tầng trong kiến trúc `6 Bounded Contexts + 1 ai_gateway`:

- **Value Objects chuẩn:** `QuotaStatus`, `PolicyGateDecision`, `HybridQuerySpec`, `LLMGenerationRequest`, `LLMGenerationResult`.

| Port (`Protocol`) | Tầng & Module cài đặt thực tế | Phương thức & Hợp đồng Chuẩn (`contracts.py`) |
|---|---|---|
| **`PolicyGatePort`** | Tầng 2 (`modules/policy/service.py`) | `resolve_governing_date_vn(requested_date)` và `evaluate_policy_gate(candidates, requested_date, allow_future_preview, critical_fields, snapshot_age_hours, is_snapshot_stale) -> PolicyGateDecision` — chốt `governing_date` giờ VN, phát hiện xung đột `DAT 05` và lọc `CriticalFieldItem` xác định. |
| **`RetrievalPort`** | Tầng 3 (`modules/knowledge/retrieval/service.py`, `ai_gateway/local_onnx.py`) | `compute_rrf_score(vector_rank, fts_rank, trgm_rank, k=60)`, `async search_hybrid(user, spec: HybridQuerySpec, *, db=None, query_embedding=None) -> list[PassageSummary]` (kết hợp ONNX bi-encoder offline `AITeamVN/Vietnamese_Embedding` `1024d` INT8 + conditional `SlidingWindowConfig` + BM25+ + char-4gram TF-IDF + soft 6D scope, tùy chọn Stage-2 GPU `BAAI/bge-reranker-v2-m3` qua `GpuRerankerFifoGuard` và `pgvector` khi bật `EMBEDDING_RUNTIME_ENABLED`, gọi qua signature-aware `_invoke_retrieval_search`) và `async fetch_authoritative_passages(user, passage_ids, db=None) -> dict[str, PassageSummary]` (live re-fetch ngay trước Tầng 5 `verify_final_delivery`). |
| **`LLMGeneratorPort`** | Tầng 4 (`backend/src/ai_gateway/gateway.py`, gọi từ `modules/answer/`) | `async generate(request: LLMGenerationRequest) -> LLMGenerationResult` — cài đặt bởi `OpenAICompatibleGateway` (Cloud API AI trước, chuyển AI Local `vLLM`/`Ollama`/`llama.cpp` sau qua `LLM_BASE_URL`); nhận `system_prompt`, `user_prompt_envelope` XML đã `html.escape`, tối đa `8` đoạn, `stream=False`, `max_input_tokens=6000`, `max_output_tokens=900`, `timeout_seconds=20`, Structured JSON. |
| **`ValidationGatePort`** | Tầng 5 (`modules/answer/validation/service.py`) | `verify_critical_fields_integrity(guidance_text, critical_fields)` và `verify_final_delivery(user, package, authoritative_passages, emergency_disabled=False) -> AnswerPackage` — re-check quyền + authoritative state cuối DB, chống *Worked Case 9* (`AnswerStatus.STALE` / `HOLD`). |
| **`AuditMeterPort`** | Tầng 1 & 5 (`modules/audit/service.py`) | `async check_monthly_quota(db=None, month_key=None) -> QuotaStatus`, `async record_usage_meter(...)` và `async record_audit_event(...)` — kiểm soát trần `1.000` pkg / `2.000` calls và ghi đủ `hold`/`error`/tokens. |
| **`IndexingDispatchPort`** | Tầng 2 & Worker (`modules/knowledge/ingestion/router.py`, gọi từ `ingestion/service.py`) | `enqueue_document_versions(document_version_ids) -> int` — điều phối best-effort tác vụ `index_passages` trên Celery sau khi commit lô CSV `passages` mà không tạo phụ thuộc trực tiếp từ `backend` sang `worker`. |
| **`CachePurgePort`** | Tầng 5 & Admin (`modules/knowledge/retrieval/cache.py`, `worker/src/tasks/index_task.py`) | `async purge_policy_caches(policy_version_id, document_version_id) -> int` — ghi Redis tombstone trước khi xóa reverse-index keys và tăng `ckpa:retrieval_cache:epoch`, bảo đảm dọn vật lý `<= 300s` sau transaction DB `withdrawn`. |
| **`AnswerStalePort`** | Tầng 5 (`modules/answer/stale.py`, gọi từ `modules/knowledge/change_impact.py`) | `async mark_answers_stale(db, *, document_version_id=None, policy_version_id=None) -> int` — đánh dấu `AnswerPackageRecord.is_stale = True` trong cùng transaction `KNW 04` mà không tạo vòng import `knowledge -> answer`. |
