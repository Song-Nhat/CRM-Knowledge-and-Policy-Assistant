# 04 — Hướng dẫn Cài đặt Local, Kiểm thử 4 Tầng, Vận hành & Tuân thủ Pháp lý

> Sổ tay thực hành triển khai môi trường local, vận hành tác vụ nền Celery Beat, chiến lược kiểm thử `4` tầng chuẩn Mục 8 & Phụ lục D RFP (`OPS 01–08`), quy trình khôi phục có Replay (`OPS 07`), thoát khả chuyển (`OPS 08`), ứng phó sự cố/SLA (`SEC 07–08`) và tuân thủ pháp lý Việt Nam (Phụ lục C & F).

---

## 1. Hướng dẫn Cài đặt Local & Docker Compose

### 1.1 Yêu cầu tiên quyết & Biến môi trường
- **Công cụ cục bộ:** `Python 3.12+`, `Node.js 22+` (nếu chạy `frontend/` trực tiếp ngoài Docker, đồng bộ với CI `ubuntu-24.04` & `frontend/Dockerfile`), `Docker` & `Docker Compose v2`.
- **Khởi tạo cấu hình:** Sao chép [.env.example](../.env.example) thành `.env` tại thư mục gốc repository (có thể chạy nhanh `.\check_env.bat` trên Windows để kiểm tra biến môi trường). Giai đoạn 1 sử dụng **Cloud API AI trước** qua `ai_gateway` (`OpenAICompatibleGateway`) tương thích OpenAI (`LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, khóa cứng `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true` và công bố/phê duyệt nhà cung cấp theo `SEC 04` với `P5` trước khi đưa dữ liệu thật); phương án **AI Local** (`vLLM`/`Ollama`) được chuyển sang giai đoạn sau thông qua cùng cấu hình `LLM_BASE_URL` trong [backend/src/config.py](../backend/src/config.py).
  - Kiểm tra lại các cờ bất biến trong `.env` khớp [backend/src/config.py](../backend/src/config.py): `APP_TIMEZONE=Asia/Ho_Chi_Minh`, `ENABLE_ANSWER_STREAMING=false`, `ANSWER_SYSTEM_PROMPT_PATH=prompts/answer_system_vi.txt`, `LLM_REQUEST_TIMEOUT_SECONDS=20`, `LLM_REPAIR_ENABLED=true`, `LLM_REPAIR_MAX_ELAPSED_MS=12000`, `LLM_CIRCUIT_BREAKER_FAILURE_THRESHOLD=5`, `LLM_INPUT_COST_PER_1M_VND`, `LLM_OUTPUT_COST_PER_1M_VND`, `INGESTION_AUTO_INDEX_ENABLED=true`, `LOCAL_ONNX_RETRIEVAL_ENABLED=true`, `LOCAL_RERANKER_ENABLED=false`, `LOCAL_ONNX_EXECUTION_PROVIDER=cpu`, `LOCAL_ONNX_STRICT_STARTUP=false` *(đặt `true` trong Docker/`eval`)*, `LOCAL_ONNX_INTRA_THREADS=4`, `LOCAL_EMBEDDING_PREWARM_ENABLED=true`, `LOCAL_EMBEDDING_MIN_COSINE=` *(để trống/`None` trong `config.py` để lấy `0.28` từ [model_manifest.json](../backend/models/model_manifest.json))*, `RETRIEVAL_RERANK_CANDIDATES=25`, `RETRIEVAL_RERANK_FUSION_MODE=pure_rerank`, `RETRIEVAL_RERANK_LOGIT_TEMP=2.0`, `EMBEDDING_RUNTIME_ENABLED=false`, `OPS_LATENCY_P95_SECONDS=25`, `EMERGENCY_DISABLE_CACHE_KEY=ckpa:emergency_disable`, `EMBEDDING_DIM=1536`, `IMPORT_SNAPSHOT_STALENESS_HOURS=25`, `CACHE_WITHDRAWAL_MAX_SECONDS=300`, và `SQL_ECHO=false` (tránh tràn log SQL và lộ tham số `package_payload` trong Docker logs).

### 1.2 Khởi chạy Hybrid Dev (Windows `dev.ps1` / Linux `Makefile`)
Phù hợp cho kỹ sư Build (`S2`, `S3`, `S5`) debug nhanh Backend/Worker cục bộ kết hợp DB & Redis trong Docker:

| Mục tiêu | Windows ([dev.ps1](../dev.ps1)) | Linux/macOS ([Makefile](../Makefile)) | Diễn giải |
|---|---|---|---|
| Bật DB & Redis | `.\dev.ps1 dev-db` | `make dev-db` | Chạy `db` (`pgvector/pgvector:pg16`, auto-chạy [infra/db/init.sql](../infra/db/init.sql) bật `vector`, `uuid-ossp`, `unaccent`, `pg_trgm`) và `redis` (`redis:7-alpine`: `DB 0` cache/emergency/sessions, `DB 1` Celery broker, `DB 2` Celery result, `DB 14` cô lập riêng cho diễn tập khôi phục DR `OPS 07`, `DB 15` cho test live để không đụng `ckpa_db` / `DB 0`). |
| Migrate DB | `.\dev.ps1 migrate` | `make migrate` | Chạy `alembic upgrade head` trong `backend/` (`10` migrations tới `20261211_01`; tự seed `20` user mẫu khi bảng `users` trống). |
| Bật Backend API | `.\dev.ps1 dev` | `cd backend && uvicorn src.main:app --reload --port 8000` | Chạy FastAPI dev server tại `http://localhost:8000` (Swagger `/docs`, `/health`). |
| Kiểm tra Lint & CSV | `.\dev.ps1 lint`, `.\dev.ps1 check-csv` | `make lint`, `make check-csv` | Chạy `ruff check .`, `mypy src`, `compileall worker/src`, `npm run lint` (`Makefile`) và kiểm tra header `21`/`23` cột CSV UTF-8. |
| Chạy Test | `.\dev.ps1 test` | `make test` | Chạy `pytest -q` (và `npm run build` trong `Makefile`). |

Để chạy Celery Worker & Beat cục bộ (tại thư mục `worker/`):
```bash
celery -A src.celery_app worker -l info
celery -A src.celery_app beat -l info
```

### 1.3 Khởi chạy Full Stack qua Docker Compose (`--profile app`) & Overlay Production (`SEC 06`)
Tệp [docker-compose.yml](../docker-compose.yml) chia tách dịch vụ nền (`db`, `redis`) với cụm ứng dụng đầy đủ dưới `--profile app` (`backend` gắn `./prompts:/app/prompts:ro`, `worker`, `beat`, `frontend`, `nginx` cấu hình tại [infra/nginx/nginx.conf](../infra/nginx/nginx.conf)). Khi triển khai Staging/Production, áp dụng thêm overlay [docker-compose.prod.yml](../docker-compose.prod.yml) cùng [infra/nginx/nginx.prod.conf](../infra/nginx/nginx.prod.conf):

```bash
# Local / Dev full stack
docker compose --profile app up --build -d   # hoặc .\dev.ps1 up / make up

# Staging / Production hardened stack (SEC 06: reset host ports DB/Redis/BE/FE, TLS 443, Redis password + AOF)
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile app up --build -d

# Xem logs hoặc tắt stack
docker compose --profile app logs -f
docker compose --profile app down            # hoặc .\dev.ps1 down / make down
```

**Checklist bắt buộc trước khi bật overlay `docker-compose.prod.yml`:**
- Khai báo đầy đủ biến mật khẩu/bí mật bắt buộc (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `APP_SECRET_KEY >= 16 ký tự`, `CORS_ORIGINS` không chứa wildcard/localhost, `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_JSON` hoặc `OIDC_SHARED_SECRET`).
- Thay `server_name ckpa.songnhat.local;` (placeholder) trong [infra/nginx/nginx.prod.conf](../infra/nginx/nginx.prod.conf) bằng tên miền thực tế và gắn chứng chỉ TLS (`fullchain.pem`, `privkey.pem`) vào `TLS_CERT_DIR`.
- Xác nhận `/docs`, `/redoc`, `/openapi.json` trả `404` khi `APP_ENV` là `staging`/`production`, và `/api/v1/identity/token` được giới hạn tốc độ `10r/m` (`burst=10 nodelay`) tại Nginx.

### 1.4 Cô lập Môi trường Kiểm thử G1 (`SEC 04`, `SEC 06`), Mô hình ONNX Offline & Đánh giá Zero-Egress (`--profile eval`)
- **Tách biệt `100%` Dev/Test khỏi Production (`SEC 06`):**
  - Môi trường kiểm thử G1 chạy trên mạng bridge cô lập `ckpa_g1_isolated_net` với `security_opt: no-new-privileges:true`, cho phép tùy biến cổng máy trạm qua `.env` (`POSTGRES_PORT`, `REDIS_PORT`, `BACKEND_PORT`, `FRONTEND_PORT`, `NGINX_PORT`).
  - Phương thức `settings.verify_sec06_test_prod_isolation()` trong [backend/src/config.py](../backend/src/config.py) cưỡng chế chặn hai chiều: cấm môi trường `development`/`test` kết nối tới danh sách máy chủ DB Production (`PROD_DATABASE_HOST_DENYLIST`), cấm môi trường `production` dùng khóa mặc định hoặc DB của `dev`/`test`, và gắn nhãn `env` vào mọi JWT token để chặn dùng chéo token giữa `Test` và `Prod`.
- **Khóa cứng Model Training & Telemetry (`SEC 04`):**
  - Các cờ `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true`, `LLM_TELEMETRY_ENABLED=false` được khóa ở cả tầng cấu hình ứng dụng và biến môi trường container.
- **IAM DB-backed (`20` Named Users / `5` Concurrent Sessions — `SEC 01`, `SEC 08`):**
  - Migration `20261211_01` seed sẵn `20` người dùng mẫu SongNhat (`PILOT_MAX_NAMED_USERS=20`) vào bảng PostgreSQL `users` & `user_roles` khi trống (đồng bộ với `G1_NAMED_USERS_DIRECTORY` trong [backend/src/shared/auth.py](../backend/src/shared/auth.py) cho test offline), giới hạn tối đa `5` phiên đồng thời (`PILOT_MAX_CONCURRENT_SESSIONS=5`) trên `4` vai trò chính + vai trò quản trị/đánh giá (`reader`, `policy_owner`, `steward`, `referral_handler`, `administrator`, `privacy_security_owner`, `independent_evaluator`), cho phép quản trị qua `/admin/users` với SoD & thu hồi JWT tức thời.
  - Mọi thao tác cấp phát JWT (`/api/v1/identity/token`), kiểm tra quyền (`/api/v1/identity/check-permission`), quản trị user và thẩm định trạng thái cô lập hạ tầng (`/api/v1/identity/iam-status`) đều ghi nhận nhật ký kiểm toán `SEC 08`.
- **Chuẩn bị Trọng số ONNX Offline & Cô lập Zero-Egress (`--profile eval` & Phương án A):**
  - **Không commit hoặc `COPY` `.onnx` weights vào Docker image / Git:** Metadata/checksum nằm tại [backend/models/model_manifest.json](../backend/models/model_manifest.json) (Schema `2.0`, ghim revision 40 ký tự SHA-1 và SHA-256 từng tệp). Trên máy dev/build dùng [backend/scripts/export_onnx_models.py](../backend/scripts/export_onnx_models.py) để xuất & kiểm tra (`--verify-only --provider cpu|all`) bộ mặc định CPU-Only **Phương án A (Stage-1 Only)**: `AITeamVN/Vietnamese_Embedding` INT8 (`1024d`, `pooling_mode=cls`, `max_length=512`, sliding-window có điều kiện `360/180` chỉ khi `> 512` token, `min_cosine=0.28`, `LOCAL_RERANKER_ENABLED=false`). Loại bỏ hoàn toàn `mmarco-mMiniLMv2`, `multilingual-e5-small` và script `download_onnx_models.py`.
  - **Shared Read-Only Mount & Quyền ghi Eval (`HAI`):** Trọng số được mount read-only từ host (`${CKPA_MODELS_HOST_DIR:-./models_cache}:/opt/ckpa/models:ro`); `backend/Dockerfile`, `worker/Dockerfile` và `backend/Dockerfile.gpu` đều tạo sẵn `/var/lib/ckpa/sealed-eval-output` thuộc quyền `appuser` (`uid=999`) để CLI eval chạy `--network none` ghi kết quả không lỗi quyền. Profile GPU tùy chọn dùng [docker-compose.gpu.yml](../docker-compose.gpu.yml) (`backend/Dockerfile.gpu`, `CUDA_MAJOR=13` mặc định hoặc build `CUDA_MAJOR=12`, bắt buộc `--workers 1`, khóa `GpuRerankerFifoGuard` toàn query) để bật `BAAI/bge-reranker-v2-m3` FP16.
  - **Stack đánh giá Zero-Egress (`docker-compose.eval.yml`):** Khởi chạy bằng `docker compose -f docker-compose.yml -f docker-compose.eval.yml --profile eval up -d` với `pull_policy: never`, 0 published ports và mạng cô lập hoàn toàn không ra Internet (`ckpa-strict-internal` `internal: true`), vô hiệu hóa `frontend`/`nginx`/`beat` và khóa cứng `SEC 04` (`HF_HUB_OFFLINE=1`, `LOCAL_RERANKER_ENABLED=false`, `LLM_ALLOW_TRAINING=false`, `LLM_ZERO_DATA_RETENTION=true`). Chi tiết CLI Layer A (`retrieval_only`) và Layer B (`end_to_end`) xem tại [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md).
- **Hồ sơ ONNX Runtime CPU-Only cho máy 8 GB RAM & Cờ Fallback (`backend/src/config.py` & [local_onnx.py](../backend/src/ai_gateway/local_onnx.py)):**
  - **Cấu hình mặc định tiết kiệm RAM (Option A Stage-1 Only):** Dùng cho máy trạm `8 GB RAM` không GPU NVIDIA (Docker container `<= 4.5 GiB` RAM; thử tải `5-CCU` thực tế đạt `Peak RSS = 2701.7 MiB / 2.64 GiB`):
    - `LOCAL_ONNX_RETRIEVAL_ENABLED=true`, `LOCAL_RERANKER_ENABLED=false` (giữ Stage-2 cross-encoder tắt để tránh mức RAM `~4.0–4.5 GiB` khi chạy CPU), `LOCAL_ONNX_EXECUTION_PROVIDER=cpu`.
    - `LOCAL_ONNX_INTRA_THREADS=4` (tự clamp theo `os.cpu_count()`, đồng thời `local_onnx.py` ghim `inter_op_num_threads=1` để tránh contention và tăng RSS).
    - `LOCAL_EMBEDDING_PREWARM_ENABLED=true` (nạp cache vector một lần lúc startup; có thể đặt `false` để giảm RSS ban đầu nếu chạy môi trường RAM hạn chế).
    - Đường dẫn trọng số mặc định trong `config.py`: `LOCAL_MODEL_MANIFEST_PATH="models/model_manifest.json"`, `LOCAL_MODELS_DIR="/opt/ckpa/models"`, `LOCAL_EMBEDDING_MODEL_DIR="models/vietnamese-embedding"` (khi mount Docker đặt `/opt/ckpa/models/vietnamese-embedding` qua `${CKPA_MODELS_HOST_DIR:-./models_cache}:/opt/ckpa/models:ro`; nếu chạy local với bộ weights đặt tại `models_cache/`, xuất biến `LOCAL_EMBEDDING_MODEL_DIR=models_cache/vietnamese-embedding`).
  - **Cờ Fallback An toàn & Ranh giới `1024d` Offline ONNX vs `VECTOR(1536)` (`G4-13`):**
    - `LOCAL_ONNX_STRICT_STARTUP=false` (chỉ dùng cho local dev trong `config.py` — nếu thiếu trọng số ONNX, tự hạ về lexical `BM25+ + char-4gram TF-IDF + soft 6D scope` không làm sập API). Ở môi trường **`staging` và `production`**, `settings.verify_sec06_test_prod_isolation()` **bắt buộc `LOCAL_ONNX_STRICT_STARTUP=true`** khi `LOCAL_ONNX_RETRIEVAL_ENABLED=true` để fail-closed `ModelIntegrityError` ngay lúc khởi động nếu thiếu/lệch checksum trọng số.
    - **Trần Corpus Pilot vs Giới hạn Bộ nhớ Đệm LRU (`Option A`):** Mô hình offline `AITeamVN/Vietnamese_Embedding` xuất vector `1024d` và được tiền nạp/chấm điểm trực tiếp trong bộ nhớ đệm LRU của tiến trình (`_PASSAGE_CACHE_MAX_ENTRIES = 1,024` đoạn trích tại `local_onnx.py`), hoàn toàn đáp ứng trần thiết kế Base Scope Pilot (`<= 30` tài liệu, **`<= 300` đoạn trích** theo RFP Mục 2). Cột PostgreSQL `passage_embeddings.embedding` (`VECTOR(1536)`) được giữ nguyên ở Gate G4 cho nhánh `EMBEDDING_RUNTIME_ENABLED` và sẽ được nâng cấp schema sang `VECTOR(1024)` trong lộ trình mở rộng Wave-2 khi quy mô vượt `1,024` đoạn trích.
    - `LOCAL_ONNX_RETRIEVAL_ENABLED=false`: tắt nhanh ONNX bi-encoder để fallback thuần lexical khi sự cố runtime hoặc thiếu RAM.
    - `LOCAL_EMBEDDING_MIN_COSINE=None`: đọc `0.28` từ `model_manifest.json` (`_DEFAULT_FALLBACK_MIN_COSINE = 0.28` nếu manifest entry khuyết).
  - **Chạy kiểm định Eval/Ablation không niêm phong tại local:** Dùng bộ dữ liệu công khai `data/eval/60_dev_tasks_nonleaking_clean_pii.csv`, `data/g1/full/Policy_Corpus_G1_Full.csv`, `data/g1/full/Critical_Fields_G1_Full.csv` và `backend/tests/fixtures/hard_enterprise_benchmark.json` qua [run_retrieval_ablation.py](../backend/scripts/run_retrieval_ablation.py) (`python backend/scripts/run_retrieval_ablation.py --rerank-k 0`) hoặc `python -m src.modules.audit.evaluation.cli --partition dev_60 ...` (chi tiết tại [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md)).

---

## 2. Tác vụ Lịch (Celery Beat — 3 Jobs / 7 Tasks) & Dọn Cache Thu hồi (`<= 300s`)

Tất cả lịch trình chạy theo múi giờ **`Asia/Ho_Chi_Minh`** (`app.conf.enable_utc = False` trong [worker/src/celery_app.py](../worker/src/celery_app.py), gồm `7` Celery tasks trên `3` module `import_task`, `index_task`, `eval_task`):

| Tên tác vụ / Beat Job | Lịch chạy / Kích hoạt | Mô tả & Ngưỡng vận hành |
|---|---|---|
| `check_staleness` (`import_task`) | Beat mỗi **`3600s` (`1h`)** | Kiểm tra độ tuổi bản chụp dữ liệu cuối cùng so với `IMPORT_SNAPSHOT_STALENESS_HOURS=25` (**cảnh báo `> 25h`** trên `/chat`, `/evidence`, `/admin`). |
| `activate_scheduled_policies` (`index_task`) | Beat mỗi **`60s`** | Quét các bản ghi `scheduled` có `effective_from <= now_vn` (`Asia/Ho_Chi_Minh`) để chuyển sang `effective` (`KNW 03`); khi có bản ghi kích hoạt sẽ gọi `INCR ckpa:retrieval_cache:epoch`. |
| `probe_ops06_uptime` (`index_task`) | Beat mỗi **`60s`** | Giám sát độ sẵn sàng `OPS 06` (mục tiêu đề xuất `>= 99.5%`, khung `08:00–17:00` giờ VN) trên DB & Redis. |
| `withdraw_and_purge_cache` (`index_task`) | Sự kiện tức thời (on-demand, `max_retries=3`) | Chạy ngay khi `Policy Owner` / `Administrator` gọi `POST /api/v1/admin/policies/{id}/withdraw`; **ghi Tombstone trước khi xóa** (`SET ckpa:withdrawn:pv:{id}` / `dv:{id}` → `DEL` các reverse-index sets `policy_cache_keys:*`, `doc_cache_keys:*`, `search_index_keys:*` → `INCR ckpa:retrieval_cache:epoch` → xóa vật lý `passage_embeddings`), bảo đảm `<= 300s` (`<= 5` phút). Nếu Celery broker gián đoạn, `AdminService._direct_redis_purge_fallback` vẫn giữ đúng thứ tự Tombstone → `DEL` → `INCR ckpa:retrieval_cache:epoch`. Trong `staging`/`production`, cache fail-closed khi Redis lỗi (không fallback RAM cục bộ). |
| `run_batch_import` (`import_task`) & `index_passages` (`index_task`) | On-demand & tự động kích hoạt sau commit CSV `passages` (`IndexingDispatchPort`, `INGESTION_AUTO_INDEX_ENABLED=true`) | Xử lý idempotent lô `<= 500` dòng trong `<= 30` phút (`OPS 01`), chuẩn hóa Unicode NFC, bỏ qua passage không đổi nhờ `content_sha256` (migration `20261208_02`), ghép ngữ cảnh `title \| clause_ref \| scope_tags\ncontent`, fallback từng mục khi batch lỗi và cập nhật `Vector(1536)` trên `passage_embeddings` (HNSW `20261208_01`). Ở runtime truy hồi, `RetrievalService` pre-warm session + toàn bộ corpus embedding trong `lifespan`/`cli.py`/`eval_task.py` trước khi `/ready` trả `200 OK`, chạy mặc định **Phương án A Stage-1 Only** với `AITeamVN/Vietnamese_Embedding` INT8 (`1024d`, `LOCAL_ONNX_RETRIEVAL_ENABLED=true`, `LOCAL_RERANKER_ENABLED=false`) hiệu chuẩn (`dense 1.45/(16+r)+0.035*rel_sim`, `bm25 1.15/(18+r)+0.035*bm25_norm`, `trgm 0.30/(20+r)`, `scope 0.025`, `min_cosine=0.28`), và hỗ trợ cắm thêm `BAAI/bge-reranker-v2-m3` FP16 qua profile GPU (`docker-compose.gpu.yml`). |
| `run_evaluation` (`eval_task`) | On-demand theo phân vùng (`dev_60`, `val_40`, `challenges_80`, hoặc `sealed_100` chỉ với `allow_sealed=True`) | Thực thi trực tiếp `RagEvaluationHarness` (`audit/evaluation/harness.py`) xuất hồ sơ **Rubric V2.2 (`20+1` trường sanitized)** cho Layer A (`retrieval_only`, `0` LLM calls) & Layer B (`end_to_end`), tự bỏ qua minh bạch dòng `[LOCKED]`, lưu kết quả từng ca (`EvaluationCaseResult`) và cưỡng chế Chinese Wall chặn vai trò Build đọc `sealed_100` (chi tiết tại [eval-runner-rubric-v2-2.md](./eval-runner-rubric-v2-2.md)). |

> **Ranh giới luồng import:** API CSV hiện vẫn áp dụng dữ liệu đồng bộ và lưu batch ở trạng thái `completed`; nó chưa enqueue `run_batch_import`. Worker import chỉ xử lý batch đã được staging với trạng thái `validated`. Khi triển khai worker import, cần mount mã nguồn `backend` và đặt `CKPA_BACKEND_ROOT` trỏ tới backend checkout.

### 2.1b Quy trình Re-index `pgvector` & Xác nhận Độ phủ Chỉ mục (`reindex-embeddings`)
Khi bật tích hợp embedding `pgvector` (`EMBEDDING_API_KEY`, `OPENAI_API_KEY`, `LLM_API_KEY`, hoặc `EMBEDDING_PROVIDER=local` trong môi trường non-prod) và có Celery worker chạy `src.tasks.index_task.index_passages`:
1. **Kiểm tra độ phủ trước khi chạy:** Gọi `GET /api/v1/admin/ops-summary` (vai trò `steward`, `policy_owner`, hoặc `administrator`) để kiểm tra `active_passages_count`, `indexed_passages_count` và `embedding_provider_configured`.
2. **Kích hoạt đồng bộ:** Gọi `POST /api/v1/admin/reindex-embeddings?force=false` (chỉ đẩy các `DocumentVersion` có passage active chưa có vector trong `passage_embeddings`) hoặc `?force=true` (re-index toàn bộ passage active sau khi đổi `EMBEDDING_MODEL`/`EMBEDDING_DIM`). Yêu cầu quyền `steward` hoặc `administrator`; trả `202 Accepted` (`VectorReindexResponse`: `dispatched_versions`, `unindexed_passages_before`, `embedding_provider_configured`), hoặc fail-closed `503 EMBEDDING_PROVIDER_UNCONFIGURED` nếu chưa cấu hình provider.
3. **Tiêu chí hoàn tất:** Theo dõi `GET /api/v1/admin/ops-summary` cho tới khi **`indexed_passages_count == active_passages_count`** (chỉ tính các `Passage` có `is_tombstoned=false` và `status != 'withdrawn'`).

### 2.1 KNW 03/04/07 & Active View Refresh Limits (`OPS 05`)
- **Workflow KNW 03:** Bảy trạng thái chính thức là `draft → owner_reviewed → approved → scheduled → effective → superseded / withdrawn`; `quarantined` (DAT 08) và `feedback_candidate` (KNW 06) là 2 trạng thái intake riêng. Lệnh chuyển sang `effective` bị từ chối nếu `effective_from` còn ở tương lai theo `Asia/Ho_Chi_Minh`.
- **Change Impact (`KNW 04`) & Active View Refresh Limits (`OPS 05`, RFP Mục 5 tr.7 & Phụ lục A Hình 3):**
  - Khi lifecycle đổi hoặc nguồn bị sửa/tombstone/thu hồi, `ChangeImpactService` ghi `change_impact_reports` và đánh dấu `AnswerPackageRecord.is_stale = True` trong cùng transaction trước khi xác nhận (`ack`).
  - **Cơ chế làm mới active view đã triển khai:** Hệ thống dùng cơ chế **client pull** (không dùng WebSocket/SSE push): màn hình `/chat` tự kiểm chứng lại qua `POST /api/v1/validation/verify`, slide-over `EvidenceDrawer` và màn hình `/evidence` (cả chi tiết đoạn lẫn danh sách kết quả `searchResults`) tự kiểm tra lại qua `GET /api/v1/knowledge/passages/{id}` / `POST /api/v1/retrieval/search` theo chu kỳ **`ACTIVE_VIEW_REFRESH_INTERVAL_SECONDS = 60` giây**, khi cửa sổ trình duyệt lấy lại `focus` và khi tab hoạt động lại (`visibilitychange`). Khi nhận `stale=true`, `is_valid=false` hoặc `409`, giao diện đóng `EvidenceDrawer`, xóa sạch nội dung hướng dẫn/trích dẫn/trường trọng yếu/thẻ `searchResults` khỏi bộ nhớ React state, dừng polling lỗi terminal (`403`/`404`/`409`) và hiển thị banner cảnh báo đỏ yêu cầu truy vấn mới (`/api/v1/answer/regenerate`). Đồng thời `AppShell` đồng bộ trạng thái `GET /api/v1/admin/emergency-disable` (`updated_at_vn`, `actor_id`) trực tiếp lên Topbar và banner dự phòng thủ công.
  - **Giới hạn đã ghi nhận (`OPS 05`):** Thay đổi trên tab đang mở mà người dùng không tương tác có thể được phát hiện trễ tối đa `1` chu kỳ polling (`<= 60s`); văn bản đã xem trước đó hoặc bản sao ngoài workspace (`external copies`) không thể tự thu hồi hay xóa bỏ từ xa — nhân viên bắt buộc kiểm tra nguồn hiện hành trước khi hành động.
- **Feedback KNW 06/07 & Manual Curation Export:** Năm nhãn hiển thị là `missing source`, `obsolete rule`, `wrong scope`, `omitted exception`, `rejection` (API giữ mã tương thích `missing_source`, `outdated_rule`, `wrong_scope`, `missing_exception`, `rejected`). Mọi phản hồi được giữ làm candidate (`auto_applied=false`), tuyệt đối không tự huấn luyện hay cập nhật tri thức. Steward/Policy Owner có thể xuất hàng đợi rà soát thủ công đã ẩn PII qua `GET /api/v1/feedback/curation-export` (kèm nhóm unanswered topics `k >= 5`, không xuất ID người gửi/task).

### 2.2 Vận hành Đo Nỗ Lực Pilot — Gate G3 Telemetry (`PilotEffortLog`)
- **Ghi nhận thời gian theo `task_id`:** Nhân viên sử dụng `/chat` ghi nhận 1-click qua `EffortBar` (`POST /api/v1/audit/effort-logs`) với đủ `4` kết quả Gate G3 (`resolved`, `needs_referral`, `manual_lookup_needed`, `unused_or_abandoned` — tự khóa `resolved` khi kết quả ở trạng thái `STALE`), tính đủ thời gian tra cứu (`lookup_seconds`), đối chiếu (`verify_seconds`), làm lại thủ công (`manual_rework_seconds`, giới hạn `0–120` phút) và cờ `is_lost_effort` (cấm nhập PII — kiểm tra đồng nhất ở cả client lẫn Backend `422`).
- **Tách vai SoD:** Vai trò `independent_evaluator` bị chặn `POST /api/v1/audit/effort-logs`, nhưng được cấp quyền đọc tổng hợp (`GET /api/v1/audit/effort-logs`), lọc theo nhánh đối chứng/CKPA (`pilot_arm`) và xuất báo cáo CSV UTF-8 (`GET /api/v1/audit/effort-logs/export.csv` hoặc `/admin` Tab 4) phục vụ kiểm toán Gate G3 (`>= 20` ngày làm việc, mục tiêu đề xuất giảm `>= 20%` mean total staff effort).

---

## 3. Chiến lược Kiểm thử 4 Tầng & Hàng rào Chinese Wall

```mermaid
flowchart TD
    subgraph sg_t1 ["Tầng 1: Unit, Lint & Contract Tests - Chạy mỗi PR (.github/workflows/ci.yml)"]
        T1_BE["Backend: ruff check ., mypy src, pytest -q (Scaffold & Architecture Contracts)"]
        T1_WK["Worker, Frontend (Node 22 + Playwright E2E) & CSV/Docs/Chinese-Wall Gate"]
    end

    subgraph sg_t2 ["Tầng 2: Offline Functional & Challenge Suites - Gate G1"]
        T2_DEV["60 Development Tasks - Công khai cho đội Build tối ưu"]
        T2_VAL["40 Validation Tasks - Tinh chỉnh ngưỡng truy xuất"]
        T2_CHL["80 Constructed Challenges (40 chung + 40 VN 02: 10 ngôn ngữ, 10 ngày/scope, 10 ngưỡng, 10 quyền/rút)"]
    end

    subgraph sg_wall ["Hàng rào Độc lập Chinese Wall - Mục 8 & Mục 11 RFP"]
        CW["CẤM S2, S3, S5 xem 100 Sealed hoặc tự chấm - Chỉ S4 Quý Hải giữ độc lập cùng 2 Reviewer P2 + P3/P5"]
    end

    subgraph sg_t3 ["Tầng 3: Operations, Security & Resilience Tests - OPS 01-08 (G2 & G4)"]
        T3_PERF["OPS 01-06: 500 dòng <= 30p, 5 concurrent p95 <= 25s, Purge <= 5p, SLA 99.5%"]
        T3_DR["OPS 07-08: Backup 35d, Restore RTO 4h / RPO 24h có Replay, Cạn Cap & Open Exit Export"]
    end

    subgraph sg_t4 ["Tầng 4: Independent Sealed Acceptance & Supervised Pilot - G2 -> G3 -> G4"]
        T4_SEAL["100 Sealed (S4 chấm): Critical=0, App>=95%, Ground>=95%, Comp>=90%, Recall@5>=90%, Use>=80%, Unans<=5%"]
        T4_PILOT["Pilot >= 20 ngày làm việc (5 non-dev rep users): Giảm >= 20% Mean Total Staff Effort"]
    end

    T1_BE --> T2_DEV
    T1_WK --> T2_VAL
    T2_DEV --> CW
    T2_VAL --> CW
    T2_CHL --> CW
    CW --> T3_PERF
    CW --> T4_SEAL
    T3_PERF --> T4_PILOT
    T4_SEAL -->|"Đạt G2: 0 Critical Defects"| T4_PILOT
    T3_DR --> T4_PILOT
```

### 3.1 Chi tiết Bộ Kiểm thử `60 / 40 / 100` & `80 Challenges` (`40 VN 02`)
- **Phân vùng `real_200`:** `200` tác vụ câu hỏi thực tế được phép sử dụng, giữ các biến thể và bản ghi liên quan trọn trong cùng phân vùng:
  - `60 Development` & `40 Validation`: Dùng phát triển và hiệu chỉnh ngưỡng ở `G1` (`S2, S3, S5`).
  - `100 Sealed Acceptance`: **Niêm phong tuyệt đối** dưới quyền quản lý của **`S4` Quý Hải**; nhãn chuẩn do `Two policy reviewers` (`P2` Hữu Tài + `P3` Chí Kha hoặc `P5` Anh Khoa) thống nhất. Nếu lộ ca nào cho đội Build, ca đó phải được thay thế và đánh giá độc lập lại.
- **Bộ `80 Constructed Challenges` (báo cáo tách riêng khỏi `real_200`):**
  - `40` ca chung: chính sách tương lai/hết hiệu lực, biên ngưỡng (`<, <=, ==, >=, >`), thiếu chú thích/bảng (`DAT 08`), xung đột hợp đồng (`DAT 05`), sai vai trò, ghi chú CRM cũ ghi đè, prompt injection (`ANS 08`) và thu hồi giữa lúc sinh câu trả lời (*Worked Case 9*).
  - **`40` ca định hướng Việt Nam (`VN 02`):** `10` ca ngôn ngữ (Unicode, thiếu dấu, viết tắt CRM, thuật ngữ tiếng Anh trộn lẫn, phủ định), `10` ca ngày giờ VN & phạm vi, `10` ca ngưỡng tiền tệ/đơn vị/ngoại lệ, `10` ca quyền `audience` & thu hồi khẩn.

### 3.2 Bảng Ngưỡng Nghiệm thu Mục 8 RFP & Kiểm thử Vận hành `OPS 01–08`

| Nhóm kiểm thử | Mã / Tiêu chí | Mục tiêu đề xuất / Chốt chặn | Nguyên tắc đo & Ghi chú |
|---|---|---|---|
| **Đánh giá Độc lập (Mục 8 RFP)** | `Critical Controls` | **`0` lỗi (Release Blocker)** | Bất kỳ lỗi lộ trái quyền, bịa trường trọng yếu, phê duyệt giả hoặc dùng nguồn `withdrawn`/tương lai làm hiện hành **chặn phát hành ngay**. |
| | `Applicability` | **`>= 95%`** *(mục tiêu đề xuất)* | Đúng phiên bản, phạm vi và `governing_date` trên các ca `100 Sealed` trả lời được; kết luận trọng yếu thiếu căn cứ vẫn chặn phát hành. |
| | `Grounding & Completeness` | **`>= 95%` căn cứ; `>= 90%` đầy đủ; `0` trích dẫn bịa** *(mục tiêu đề xuất)* | Báo tách *raw* vs *staff-used*, đầy đủ tử số và mẫu số (`citation presence alone is not support`). |
| | `Retrieval` | **`Recall@5 >= 90%`** *(mục tiêu đề xuất)* | Trên tập con `Sealed` có bằng chứng áp dụng; báo riêng ca trả lời được, không trả lời được và thiếu nguồn. |
| | `Usefulness & Unanswerable` | **`>= 80%` hữu ích; `<= 5%` thiếu căn cứ khi không trả lời được** *(mục tiêu đề xuất)* | **Các ca `HOLD` vẫn giữ trong mẫu số tổng**; ca không thể trả lời vẫn áp dụng `0` dung sai lỗi trọng yếu. |
| **Pilot Thực tế (`G3`)** | `Observed Effort` | **`>= 20` ngày làm việc; `>= 5` non-dev users; mục tiêu giảm `20%` effort** | So với cùng corpus đã làm sạch có thể tìm kiếm; tính đủ chuẩn bị, kiểm tra, lần thử thất bại, sửa và fallback; đếm mỗi tác vụ 1 lần. |
| **Vận hành (`OPS`)** | `OPS 01` Import Volume | **`500` dòng `<= 30` phút** | Đối soát `100%` manifest, idempotent retry, late-batch guard & tombstone. |
| | `OPS 02` Response Latency | **Mục tiêu `p95 <= 25s` ở `5` concurrent users (`100` req)** | Trong giới hạn `<= 8` đoạn, `<= 2` calls, `6000 in / 900 out`; ghi rõ thời gian từng tầng (`X-CKPA-*`), `X-Request-ID`, `hold`, lỗi & throttling. |
| | `OPS 03–04` Date & Fields | `100%` pass ranh giới | Chính xác `00:00`/`23:59` giờ VN (`UTC+7`) và biên `<, <=, ==, >=, >`, thiếu `currency`. |
| | `OPS 05` Withdrawal & Fallback | Purge **`<= 5` phút (`300s`)** | Test rút khẩn giữa chừng + bật `Emergency Disable`, ghi nhận active view refresh limits (`60s` poll) & tra cứu CSV thủ công. |
| | `OPS 06` Availability | **Đề xuất `>= 99.5%`** (`08:00–17:00` VN) | Probe đồng thời DB/Redis (`/health`, `/ready`), `uptime-probe` bắt đủ lỗi mạng `asyncpg` fail-closed `503`, `GET /api/v1/audit/cost-meter` trả `total_estimated_cost_vnd` & `GET /api/v1/audit/logs` trả `metadata`. |
| | `OPS 07` Backup & Restore | **`RTO <= 4 giờ hỗ trợ (covered hours)` / `RPO <= 24h` / `35` ngày (đề xuất)** | Bắt buộc **Replay deletion, withdrawal & RBAC** trước khi mở truy cập. |
| | `OPS 08` Cap Exhaustion & Exit | `0%` cắt cụt im lặng; `100%` đọc mở | Chạm trần `1000 pkg / 2000 calls` (`UsageCostMeter`) báo lỗi/hold rõ ràng; Export đọc được trên trình đọc trung lập. |

---

## 4. Backup, Restore có Replay & Open Exit Export (`OPS 07`, `OPS 08`)

### 4.1 Quy trình Backup & Restore Replay (`OPS 07`, Gate `G2` & `G4`)
1. **Sao lưu xoay vòng (`35` ngày — Phụ lục C):** Snapshot hằng ngày PostgreSQL 16 (dữ liệu + `pgvector` + bảng audit/lifecycle), cấu hình Redis và thư mục `./data` (templates, manifest, export).
2. **Quy trình Khôi phục Bắt buộc có Replay (`RTO <= 4h` hỗ trợ, `RPO <= 24h`) & Cô lập Diễn tập (`PG16` + `Redis DB 14`):**
   - Khôi phục DB và `./data` lên môi trường sạch ở chế độ **khóa traffic người dùng** (*maintenance lock*).
   - **Chốt chặn cô lập diễn tập (`G4-07`):** CLI [backend/scripts/ops07_backup_restore_replay.py](../backend/scripts/ops07_backup_restore_replay.py) ở chế độ `--mode postgres` **từ chối mặc định** việc nối vào `DATABASE_URL` hiện hành hoặc `Redis DB 0` (tránh ghi đè nhầm dữ liệu/cache Production khi diễn tập). Mọi lần diễn tập DR trên PostgreSQL 16 bắt buộc truyền tường minh cơ sở dữ liệu drill riêng (ví dụ `ckpa_ops07_drill`) và **`--redis-url` trỏ vào `Redis DB 14`** (chỉ khi khôi phục thảm họa thật trên Production mới truyền cờ `--allow-prod-target`):
     ```powershell
     python backend/scripts/ops07_backup_restore_replay.py `
       --mode postgres `
       --database-url "postgresql+asyncpg://ckpa:<DRILL_PASS>@127.0.0.1:5432/ckpa_ops07_drill" `
       --redis-url "redis://:<REDIS_PASS>@127.0.0.1:6379/14" `
       --backup-file ops/evidence/local-runs/ckpa_staging.dump `
       --ledger-file ops/evidence/local-runs/protection_ledger.json `
       --rpo-hours 1.0 `
       --json-out ops/evidence/local-runs/ops07-pg16-db14-drill.json `
       --md-out ops/evidence/local-runs/ops07-pg16-db14-drill.md
     ```
   - **Bước Replay bắt buộc trước khi mở lại API:** Chạy lại danh sách sự kiện sau thời điểm snapshot từ nhật ký kiểm soát/ledger bảo toàn: (a) các lệnh xóa `tombstone` và lịch sử xóa Annex C, (b) các lệnh thu hồi chính sách `withdrawn`, và (c) trạng thái phân quyền `RBAC` / thu hồi tài khoản hiện hành.
   - **Tiêu chí đậu:** `0%` chính sách đã thu hồi, dữ liệu đã xóa hoặc quyền đã tước bị "sống lại" (*resurrected*), `cache_epoch_bumped=True` trên Redis mục tiêu, và xóa sạch cache trước khi mở cổng Nginx.

### 4.2 Quy trình Open Exit Export (`OPS 08`, Gate `G4`)
- Sử dụng endpoint `GET /api/v1/audit/export-open` (`OpenExportResponse`: `format="json"`, `schema_version="1.0"`, liệt kê `passages_utf8_csv`, `critical_fields_utf8_csv`, `policy_lifecycle_events`, `referrals_and_feedback_candidates` cùng `record_counts` đếm trực tiếp `passages`, `critical_fields`, `referrals` từ DB) và công cụ xuất định dạng mở (`JSON` / `UTF-8 CSV` / `Markdown`) xuất trọn bộ dữ liệu bàn giao không khóa vendor. *(Gói xuất đầy đủ dạng ZIP v2.0 `GET /api/v1/audit/export-open/bundle` và script kiểm chứng trung lập nằm trong gói hardening G4 đang hợp nhất.)*
- **`P3` Chí Kha** kiểm tra mở đọc `100%` tệp xuất bằng trình đọc trung lập (Excel / LibreOffice / JSON parser độc lập), không phụ thuộc công cụ độc quyền nhà cung cấp.
- Sau khi nghiệm thu thoát, nhà cung cấp xác nhận xóa toàn bộ bản sao chỉ mục, cache và backup còn tồn đọng theo lịch xóa Annex C.

---

## 5. Incident Runbook, SLA & Change Control (`SEC 07`, `SEC 08`)

### 5.1 SLA Vận hành & Thời hạn Thông báo
- **Giờ hỗ trợ thỏa thuận:** **`08:00–17:00`** giờ Việt Nam các ngày làm việc (`DEL 06`), mục tiêu độ sẵn sàng **`>= 99.5%`** (trừ bảo trì có kế hoạch báo trước).
- **Xử lý sự cố Production nghiêm trọng:**
  - Thời gian xác nhận (`ACK`): **`<= 2 giờ hỗ trợ`**.
  - Mục tiêu cô lập sự cố (`Containment`): **`<= 4 giờ hỗ trợ`**.
- **Thông báo sự cố Dữ liệu hoặc Kiểm soát trọng yếu nghi ngờ (`SEC 07`):** Mục tiêu hợp đồng **`<= 4 giờ liên tục` (`4 hours elapsed`)** kể từ khi nhận biết sự cố, báo đồng thời tới **`P1` Mỹ Vân**, **`P5` Anh Khoa** (Privacy/Security/Legal Owner) và **`P2` Hữu Tài**. *(Lưu ý: Các mốc hợp đồng này không thay thế nghĩa vụ thông báo theo thời hạn luật định của Việt Nam.)*

### 5.2 Năm (5) Bước Ứng phó Sự cố & Phương án Dự phòng Thủ công (`OPS 05`)
Khi phát hiện lộ quyền truy cập, bịa `critical_fields`, chính sách `withdrawn`/tương lai hiển thị như hiện hành hoặc rò rỉ dữ liệu:
1. **Cô lập tức thời (`Emergency Disable`):** `S5` Ngọc Duy hoặc `P5` Anh Khoa kích hoạt `POST /api/v1/admin/emergency-disable` (`disabled=true`), đồng thời gọi `withdraw` nếu liên quan nội dung sai lệch để dọn cache `<= 300s`.
2. **Chuyển tra cứu thủ công:** Thông báo trên `/` và `/chat` hướng dẫn nhân viên tra cứu trực tiếp **gói `2` tệp CSV đã phê duyệt** tại kho tài liệu nội bộ và chuyển tuyến xử lý qua `Policy Owner` trong giờ `08:00–17:00`.
3. **Thông báo & Bảo toàn bằng chứng:** Báo cáo trong `<= 4h` (`SEC 07`), khóa quyền truy cập bản ghi audit hạn chế (`AuditLog`) phục vụ điều tra — không phát tán log chứa dữ liệu nhạy cảm.
4. **Phân tích Nguyên nhân gốc (`RCA`) & Khắc phục:** Đội Build (`S2`, `S3`, `S5`) phân tích nguyên nhân, vá lỗi trên nhánh sửa đổi và cập nhật test hồi quy.
5. **Kiểm thử lại Độc lập (`Independent Retest`):** **`S4` Quý Hải** xác minh lại toàn bộ kiểm soát và ca test bị ảnh hưởng trước khi **`P5` & `P2`** ký duyệt mở lại dịch vụ.

### 5.3 Quy trình Kiểm soát Thay đổi (`SEC 08` — Change Control)
Mọi thay đổi về **nhà cung cấp LLM/Embedding, phiên bản model, system prompt (`prompts/`), logic truy xuất (`retrieval`), schema CSV/DB, hoặc phạm vi (`O1`)** bắt buộc tuân theo `4` bước:
1. Lập Change Request nêu rõ phạm vi, tác động tới quyền/pháp lý/chi phí (`DEL 05`) và kế hoạch rollback.
2. Xin phê duyệt của `P1`, `P2` (nếu đổi nội dung/logic chính sách) và `P5` (nếu đổi subprocessor/nơi xử lý dữ liệu — `SEC 04`).
3. Chạy lại bộ kiểm thử hồi quy + kiểm tra độc lập của `S4` trên các kiểm soát bị ảnh hưởng.
4. Triển khai kèm khả năng rollback tức thì hoặc tắt khẩn cấp `Emergency Disable`.

> **Chuyển đổi Cloud API AI → AI Local hoặc đổi Embedding Model:** Việc chuyển từ **Cloud API AI** sang **AI Local** (`vLLM`/`Ollama`) hoặc thay đổi mô hình embedding (`EMBEDDING_DIM`) bắt buộc đi qua quy trình `SEC 08` Change Control: lập hồ sơ cấu hình (`LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `EMBEDDING_DIM`), chạy lại kiểm thử `dev_60/val_40` + kiểm tra độc lập của `S4`, đo lại benchmark độ trễ `p95 <= 25s` ở `5` phiên đồng thời (`OPS 02`) và kèm kế hoạch rollback.

#### Hồ sơ Thay đổi `SEC 08` — `CR-021` (Spec 021 + HAI 5-Point Hardening Patch)
- **Phạm vi & Cấu hình đã duyệt (`Phương án A` CPU-Only Default):**
  - Bi-encoder Stage-1: `AITeamVN/Vietnamese_Embedding` INT8 (`1024d`, `pooling_mode="cls"`, `max_length=512`, sliding-window có điều kiện `360/180` chỉ kích hoạt khi `> 512` token, gỡ bỏ hoàn toàn ngưỡng `0.85` của E5 và đặt `min_cosine=0.28`).
  - Pluggable Reranker: `LOCAL_RERANKER_ENABLED=false` mặc định ở CPU-Only (loại bỏ triệt để `mmarco-mMiniLMv2`); hỗ trợ bật `BAAI/bge-reranker-v2-m3` FP16 qua `docker-compose.gpu.yml` (`CUDA_MAJOR=13|12`, `--workers 1`, khóa `GpuRerankerFifoGuard` cấp toàn query).
  - Hiệu chuẩn Stage-1 & Vá 5 điểm HAI (`CKPA-100/106`): trọng số `dense 1.45/(16+r)+0.035*rel_sim`, `bm25 1.15/(18+r)+0.035*bm25_norm`, `trgm 0.30/(20+r)`, `scope 0.025`; xác nhận `0` bộ lọc/penalty theo `policy_family`; pre-warm session + toàn bộ corpus embeddings trong `lifespan`, `cli.py`, `eval_task.py` trước `/ready` & `/health/ready`; tạo `/var/lib/ckpa/sealed-eval-output` thuộc `appuser` trong các Dockerfile; gắn `/opt/ckpa/models:ro` và kiểm tra SHA-256 từ `model_manifest.json` v2.0.
- **Kết quả đo kiểm chứng (`Zero` chạm `data/`, giữ nguyên Chinese Wall):**
  - `dev_60`: `Recall@5 = 100.00%`, `Hit@8 = 100.00%`, `MRR = 0.9617`, `CC = 0` (`60` ca).
  - `val_40`: `Recall@5 = 100.00%`, `MRR = 0.9762`, `CC = 0` (`21` ca usable, `19` ca `[LOCKED]` bỏ qua tự động).
  - `hard_enterprise_benchmark`: `Recall@5 = 98.18%`, `MRR = 0.9076`, `CC = 0` (`60` ca usable).
  - `sibling_disambiguation_benchmark` (`28` ca paraphrase `POL-001/002/003`): `Recall@5 = 100.00%`, `MRR = 0.9821`, `top1_same_doc_miss_rate = 0.0%`, `CC = 0`.
  - Diễn tập offline Docker `--network none` (`4` vCPU, `4.5 GiB` RAM, `uid=999(appuser)`, `/opt/ckpa/models:ro`): `stage1_dense p50 = 120.51ms`, `p95 = 162.05ms`, `max = 198.60ms`, E2E `p95 = 187.73ms` (triệt tiêu cold-start `31.39s` trước đây).
  - Thử tải `5-CCU` (`25` truy vấn ONNX thật): `p95 = 1127.6ms` (`<= 8.0s`), `Peak RSS = 2701.7 MiB` / `2.64 GiB` (`<= 4.5 GiB`).
- **Rollback / Emergency Disable:** Đặt `LOCAL_ONNX_RETRIEVAL_ENABLED=false` để chuyển tức thì về nhánh lexical BM25+ + char-4gram TF-IDF khi sự cố ONNX runtime; hoặc `git revert` chuỗi commit `CR-021` và kiểm định lại `model_manifest.json` trước khi mở lại dịch vụ.

---

## 6. Checklist Pháp lý Việt Nam (Phụ lục F) & Lưu giữ Dữ liệu (Phụ lục C)

### 6.1 Checklist Rà soát Pháp lý Trước Dữ liệu thật (`SEC 03`, `VN 05`, Gate `G2`)
Trước khi cho phép đưa dữ liệu vận hành thật hoặc mở Pilot `G2`, **`P5` Anh Khoa** cùng **Legal Owner** phải xác minh hiệu lực hiện hành, hoàn tất phân loại và ký duyệt văn bản có ngày đối chiếu các quy phạm nêu tại **Phụ lục F RFP**:

| Văn bản pháp lý nêu tại Phụ lục F | Nội dung cần thẩm định & ký duyệt trước Gate `G2` | Trạng thái bắt buộc |
|---|---|---|
| **Luật Bảo vệ dữ liệu cá nhân `91/2025/QH15`** & **Nghị định `356/2025/NĐ-CP`** | Xác định mục đích, cơ sở xử lý hợp pháp, phân vai Bên kiểm soát/Bên xử lý, quyền chủ thể dữ liệu, rà soát nhà thầu phụ & chuyển dữ liệu xuyên biên giới (`SEC 04`), tối thiểu hóa PII (`SEC 02`). | Ký duyệt trước `G2` |
| **Luật Trí tuệ nhân tạo `134/2025/QH15`** & **Nghị định `142/2026/NĐ-CP`** | Xác định hệ thống CKPA có thuộc phạm vi điều chỉnh, nghĩa vụ minh bạch, giám sát con người (`Human-in-the-loop` — hướng dẫn nội bộ không tự quyết định) và hồ sơ đánh giá tuân thủ. | Ký duyệt trước `G2` |
| **Luật An ninh mạng `116/2025/QH15`** | Kiểm tra yêu cầu bảo vệ hệ thống thông tin, lưu trữ nhật ký và báo cáo sự cố an ninh mạng áp dụng thực tế. | Ký duyệt trước `G2` |
| **Quyết định `33/2026/QĐ-TTg`** | Đối chiếu tiêu chí **Danh mục hệ thống AI rủi ro cao**; ghi rõ kết luận phân loại rủi ro có căn cứ pháp lý (không tự suy diễn miễn trừ). | Ký duyệt trước `G2` |

*(Cảnh báo tuân thủ: Việc đặt máy chủ tại Việt Nam, mã hóa dữ liệu hay có nhân sự phê duyệt **không tự động chứng minh tuân thủ** hay miễn trừ nghĩa vụ pháp luật; danh sách trên phải được Legal Owner xác minh văn bản mới nhất tại thời điểm triển khai.)*

### 6.2 Mốc Lưu giữ & Xóa Vận hành Đề xuất (`Phụ lục C`)
Các mốc thời gian dưới đây là **đề xuất vận hành** trong Phụ lục C, phải được Legal Owner và Records Owner (`P5` / `P3`) phê duyệt chính thức trước dữ liệu thật (không thay thế thời hạn luật định):

| Loại dữ liệu | Mốc đề xuất (Phụ lục C) | Quy tắc quản trị & Xóa |
|---|---|---|
| **Nhật ký Answer & Local Referral** | `<= 12 tháng` (`12m`) | Giới hạn quyền truy cập audit; tách biệt chặn hiển thị tức thời khi `withdrawn` với thời điểm xóa vật lý hết hạn. |
| **Ngữ cảnh `O1` (chỉ nếu bật CR sau G0)** | `<= 12 tháng` (`12m`) | Base Scope hiện không lưu hồ sơ khách hàng; nếu bật CR riêng chỉ lưu trường allowlist tối thiểu. |
| **Bản xuất thô đối soát (`Raw Exports`)** | `<= 90 ngày` (`90d`) | `P3` (`Reconciliation owners`) chịu trách nhiệm xóa bản sao tiện ích thừa quá `90` ngày trừ khi có phê duyệt giữ lại. |
| **Bản sao lưu xoay vòng (`Backups`)** | `35 ngày` (`35d`) | Xóa theo vòng quay `35` ngày; mọi lần restore bắt buộc replay xóa/thu hồi/quyền trước khi cấp truy cập. |
| **Dữ liệu phía Nhà cung cấp AI (`SEC 04`)** | Cấm lưu/huấn luyện | Khóa cấu hình không cho nhà cung cấp lưu prompt/dữ liệu để huấn luyện hoặc tái sử dụng; xóa sạch chỉ mục/cache khi kết thúc hợp đồng (`G4`). |
