# Kiến trúc Frontend Web App (Next.js App Router + Vanilla CSS Design System)

> **Trạng thái:** Kiến trúc Đã Triển Khai (Implemented Web-App Architecture — Base Scope `M` + Gate G3 Pilot Effort)
> **Phạm vi áp dụng:** Ứng dụng Web nội bộ **SongNhat CRM Knowledge & Policy Assistant (CKPA)** (`frontend/`), phục vụ nhân viên tra cứu (`reader`), chủ sở hữu chính sách (`policy_owner`), điều phối tri thức (`steward`) và quản trị (`administrator`) trong Base Scope (`M`).
> **Tài liệu liên quan:** [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [frontend/package.json](../frontend/package.json).

---

## 1. Mục tiêu & Ràng buộc Bắt buộc (`INV-01..06`)

Kiến trúc Web App ưu tiên **tối giản phụ thuộc** (Next.js 14 App Router + React 18 + TypeScript + Vanilla CSS Design Tokens & CSS Modules, không kéo theo Tailwind CSS hay TanStack Query), **bảo toàn tuyệt đối bất biến nghiệp vụ**, và **vận hành mượt trên Desktop lẫn Mobile Browser**.

Mọi thành phần trên Web App bắt buộc bảo toàn `6` bất biến từ [02-architecture.md](./02-architecture.md):

| Bất biến | Yêu cầu thiết kế trên Web App |
|---|---|
| **INV-01 — Policy Control Outside Prompt** | Không cài đặt logic RBAC, tính ngày hiệu lực `Asia/Ho_Chi_Minh`, `6` chiều `scope` hay tính toán ngưỡng `critical_fields` trên trình duyệt. Web App chỉ thu thập đầu vào và hiển thị kết quả đã kiểm chứng từ Backend. |
| **INV-02 — Fail-Closed** | Khi nhận `401`, `403`, `501` hoặc `503 AUTHORITY_UNAVAILABLE`, Web App dừng hiển thị hướng dẫn ngay lập tức, chuyển sang trạng thái Fail-Closed kèm hướng dẫn tra cứu CSV thủ công / chuyển chủ sở hữu. |
| **INV-03 — No Pre-Verification Streaming** | Không dùng SSE/WebSocket để stream câu trả lời LLM chưa kiểm chứng. Gọi đồng bộ `POST /api/v1/answer` (`p95 <= 25s`) và hiển thị tiến trình chờ dạng Progress Stepper. |
| **INV-04 — Deterministic Critical Output** | Render `critical_fields` (giá trị, toán tử, đơn vị, tiền tệ, vai trò duyệt, thời hạn, ngoại lệ, hồ sơ bắt buộc) bằng component cấu trúc cố định từ JSON Backend, tách biệt hoàn toàn với đoạn diễn giải LLM. |
| **INV-05 — Untrusted Data Isolation** | Render an toàn dữ liệu đầu vào và trích dẫn (không `dangerouslySetInnerHTML` chưa sanitize); luôn hiển thị cảnh báo `SEC 02` (không nhập SĐT, email, CCCD/MST, dữ liệu khách hàng) và `pii_warning` từ Backend. |
| **INV-06 — Atomic Authoritative Withdrawal** | **Cấm lưu offline cache** nội dung `AnswerPackage`, `Passage` hoặc `CriticalField` (trong `localStorage`, `IndexedDB` hay Service Worker Cache). Xóa ngay cache bộ nhớ khi nhận `409 POLICY_WITHDRAWN`, `AnswerStatus.STALE` hoặc đăng xuất. |

---

## 2. Kiến trúc Phân tầng & Cấu trúc Thư mục Đã Triển Khai

Ứng dụng Web (`frontend/src/`) được tổ chức gọn theo 4 nhóm rõ ràng, dùng hoàn toàn Native `fetch` + React hooks + CSS Modules:

```mermaid
flowchart TB
    subgraph Browser ["Trình duyệt Nội bộ (Desktop 1280/1440 & Mobile 390)"]
        subgraph App ["1. Next.js App Router (src/app/)"]
            LAYOUT["layout.tsx: Be Vietnam Pro + IBM Plex Mono,\nToastProvider, AppShell, tokens.css + globals.css"]
            PAGES["Routes: /login, /, /chat, /evidence, /referrals, /admin"]
        end

        subgraph Comps ["2. Components & Shared Deep UI Modules (src/components/)"]
            DOMAIN["AnswerPackageRenderer (7 phần + Copy nội bộ),\nEvidenceDrawer (<mark> highlight + Esc),\nEffortBar (Gate G3), AppShell"]
            UI["src/components/ui/: ToastProvider, ConfirmDialog (2-step),\nSkeleton, EmptyState, StatusBadge"]
        end

        subgraph Logic ["3. Hooks, API Client, Formatters & Types"]
            HOOKS["src/hooks/useEffortTimer.ts\n(idle -> lookup -> verify -> logged, giữ task_id)"]
            LIB["src/lib/api.ts (Native Fetch + Bearer sessionStorage + formatApiError)\nsrc/lib/format.ts (NFC, ngày VN, MM:SS, PII guard, buildInternalCopyText)"]
            TYPES["src/types/answer.ts (1:1 với Pydantic schemas)"]
            STYLES["src/styles/: tokens.css, Workspace.module.css,\nAdmin.module.css, Drawer.module.css"]
        end
    end

    subgraph Edge ["4. Backend API"]
        BE["FastAPI Modular Monolith (/api/v1/*)"]
    end

    LAYOUT --> PAGES --> DOMAIN --> UI
    PAGES & DOMAIN --> HOOKS & LIB & STYLES
    LIB --> TYPES
    LIB -->|HTTPS + Bearer JWT| BE
```

### 2.1 Cấu trúc thư mục thực tế trong `frontend/src/`

```text
frontend/src/
├── app/
│   ├── layout.tsx                # Root Layout: next/font (Be_Vietnam_Pro, IBM_Plex_Mono), ToastProvider, AppShell
│   ├── globals.css               # Base layout, shell, cards, buttons, tables, chips, modal/toast primitives
│   ├── login/page.tsx            # (/login) Đổi SSO/OIDC assertion lấy JWT & hồ sơ người dùng
│   ├── page.tsx                  # (/) Trang chủ 4 khu vực làm việc theo RBAC & lưu ý dự phòng CSV
│   ├── chat/page.tsx             # (/chat) 3-layer Workspace: Composer + AnswerPackage + EvidenceDrawer + EffortBar
│   ├── evidence/page.tsx         # (/evidence) Kho nguồn lọc 7 trạng thái vòng đời, nguyên văn & lineage (supersedes)
│   ├── referrals/page.tsx        # (/referrals) Hàng đợi phiếu chuyển xử lý & tab phản hồi / chủ đề chưa trả lời
│   └── admin/page.tsx            # (/admin) 4-tab quản trị vận hành, định mức, tạm khóa & nhật ký nỗ lực Pilot
├── components/
│   ├── AppShell.tsx              # Sidebar RBAC, Topbar, mobile nav drawer, banner tài liệu dự phòng CSV
│   ├── AnswerPackageRenderer.tsx # Render đủ 7 phần AnswerPackage, bảng critical_fields xác định, sao chép nội bộ, KNW 01
│   ├── EvidenceDrawer.tsx        # Slide-over xem nhanh chứng cứ gốc, highlight <mark> an toàn, focus trap & Esc
│   ├── EffortBar.tsx             # Thanh ghi nhận 1-click Gate G3 (Giải quyết được / Referral / Tra tay) + PII guard
│   └── ui/
│       ├── ToastProvider.tsx     # Global toast (aria-live="polite", không chiếm role="status" của banner trang)
│       ├── ConfirmDialog.tsx     # Modal xác nhận 2 bước (focus trap, Esc, khôi phục focus, checkbox/lý do bắt buộc)
│       ├── Skeleton.tsx          # SkeletonCard / loading placeholders nhất quán
│       ├── EmptyState.tsx        # Trạng thái trống có ngữ cảnh và CTA phục hồi
│       └── StatusBadge.tsx       # Nhãn trạng thái ngữ nghĩa (ok / warn / err / crit / neutral)
├── hooks/
│   └── useEffortTimer.ts         # Đồng hồ đo lookup_seconds & verify_seconds gắn vòng đời task_id
├── lib/
│   ├── api.ts                    # Typed Fetch client cho /api/v1/*, sessionStorage auth, chuẩn hóa lỗi TV (formatApiError)
│   └── format.ts                 # normalizeVi, formatVnDate/DateTime, formatDurationMmSs, LIFECYCLE_STATUS_META, SCOPE_LABELS_VI, detectSuspectedPii, buildInternalCopyText
├── styles/
│   ├── tokens.css                # Design Tokens Light Corporate Navy & Slate (WCAG AA >= 4.5:1), spacing, z-index
│   ├── Workspace.module.css      # Scoped styles cho không gian /chat & EffortBar
│   ├── Admin.module.css          # Scoped styles cho 4-tab /admin, KPI grid, progress bar, danger zone
│   └── Drawer.module.css         # Scoped styles cho slide-over EvidenceDrawer & <mark> highlight
└── types/
    └── answer.ts                 # TypeScript contracts đồng bộ 1:1 với Backend Pydantic schemas
```

---

## 3. Thiết kế Kỹ thuật Trọng tâm

### 3.1 Hệ thống Styling Vanilla CSS + Design Tokens + CSS Modules
- **Không phụ thuộc CSS framework nặng**: loại bỏ Tailwind CSS và TanStack Query để giữ bundle nhỏ, thời gian build nhanh và kiểm soát hoàn toàn độ tương phản WCAG AA.
- **Design Tokens (`src/styles/tokens.css`)**: định nghĩa bảng màu *Light Corporate Navy & Slate* (`--brand-primary`, `--brand-accent`, semantic tones `--ok-*`, `--warn-*`, `--err-*`, `--crit-*`, `--neutral-*`), thang spacing `4px`, bo góc, bóng đổ, z-index (`--z-sticky`, `--z-drawer`, `--z-modal`, `--z-toast`) và kích thước shell.
- **Typography tiếng Việt (`src/app/layout.tsx`)**: nạp `Be_Vietnam_Pro` (`--font-sans`) và `IBM_Plex_Mono` (`--font-mono`) qua `next/font/google` với subset `vietnamese`, kết hợp `normalizeVi()` (Unicode NFC) để tránh lệch dấu tiếng Việt khi tìm kiếm hoặc highlight.
- **CSS Modules theo miền**: `Workspace.module.css` (`/chat` & `EffortBar`), `Admin.module.css` (`/admin`), `Drawer.module.css` (`EvidenceDrawer`), kết hợp các class nền dùng chung (`ckpa-card`, `ckpa-btn`, `ckpa-chip`, `ckpa-table`, `ckpa-modal`) trong `src/app/globals.css`.

### 3.2 Shared Deep UI Modules
- **`src/lib/format.ts`**: tập trung toàn bộ logic chuẩn hóa hiển thị tiếng Việt (`normalizeVi`, `formatVnDate` `dd/MM/yyyy`, `formatVnDateTime` `dd/MM/yyyy HH:mm (VN)` neo múi giờ `Asia/Ho_Chi_Minh`, `formatDurationMmSs`), từ điển 9 trạng thái vòng đời (`LIFECYCLE_STATUS_META`), nhãn 6 chiều phạm vi (`SCOPE_LABELS_VI` / `formatScopeValueVi`), bộ lọc PII phía client (`detectSuspectedPii` phát hiện SĐT VN, email, CCCD/MST 9–12 số), và hàm `buildInternalCopyText(pkg)` tạo bản tóm tắt nội bộ kèm cảnh báo không gửi khách hàng.
- **`ToastProvider` (`src/components/ui/ToastProvider.tsx`)**: cung cấp `useToast()` hiển thị thông báo nổi tối đa 4 mục bằng `aria-live="polite"` (chủ đích không dùng `role="status"` để không xung đột selector kiểm thử với banner trạng thái trong trang).
- **`ConfirmDialog` (`src/components/ui/ConfirmDialog.tsx`)**: hộp thoại xác nhận 2 bước (`role="dialog"`, `aria-modal="true"`) với focus trap `Tab`/`Shift+Tab`, đóng bằng `Esc` hoặc backdrop, tự khôi phục focus cho nút mở, hỗ trợ checkbox xác nhận bắt buộc (`requireCheckLabel`) và nhập lý do tối thiểu (`requireReason`).
- **`Skeleton`, `EmptyState`, `StatusBadge`**: đồng bộ trạng thái đang tải, trạng thái rỗng có nút hành động và nhãn trạng thái có chấm màu ngữ nghĩa trên mọi màn hình.

### 3.3 API Client, Phiên Làm Việc & Bảo toàn `INV-02` / `INV-06`
- **Client tập trung (`src/lib/api.ts`)**: dùng Native `fetch` tới `${NEXT_PUBLIC_API_URL}/api/v1/*`, đính kèm Bearer JWT từ `window.sessionStorage` (`ckpa_access_token`, `ckpa_user_profile`). Khi đăng nhập qua `/login`, các nút đăng nhập nhanh dev được chặn bởi điều kiện `NODE_ENV !== "production" || NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true"`; khi gặp va chạm trần `429` phiên đồng thời, client tự thu hồi token cũ trước khi thử lại. Khi nhận `401` hoặc đăng xuất (`POST /api/v1/identity/logout`), xóa ngay thông tin phiên và phát sự kiện đồng bộ `ckpa-auth-change`.
- **Không lưu nội dung chính sách vào Web Storage (`INV-06`)**: mọi `AnswerPackage`, `PassageSummary`, `CriticalFieldItem` chỉ tồn tại trong React memory state.
- **Tái xác thực trạng thái đang mở**: cả `/chat` (`POST /api/v1/validation/verify`) và `/evidence` (`GET /api/v1/knowledge/passages/{id}`) tự kiểm tra lại mỗi `60s` và khi cửa sổ lấy lại `focus`. Nếu nguồn bị thu hồi (`stale: true` hoặc `409`), giao diện chuyển sang trạng thái `stale`, xóa sạch trích dẫn/trường trọng yếu và hiện banner cảnh báo đỏ.
- **Chuẩn hóa thông báo lỗi tiếng Việt (`formatApiError`)**: dịch `401`, `403`, `429` và chuỗi `detail` từ FastAPI sang thông báo thân thiện, không lộ JSON thô.

### 3.4 Luồng Đo Nỗ Lực Pilot — Gate G3 (`useEffortTimer` + `EffortBar` -> `/admin`)
1. **Đo thời lượng tự động (`src/hooks/useEffortTimer.ts`)**: quản lý state machine `idle -> lookup -> verify -> logged` gắn chặt với `task_id`. Giữ nguyên `task_id` và cộng dồn thời gian khi người dùng bấm *Hỏi tiếp* hoặc *Tạo lại*; chỉ reset khi bắt đầu *Ca mới*.
2. **Ghi nhận 1-click trên `/chat` (`src/components/EffortBar.tsx`)**: hiển thị ngay dưới kết quả trả lời với đồng hồ `MM:SS` (`Tra cứu` + `Đối chiếu`), 3 nút kết quả (`Giải quyết được`, `Cần chuyển Referral`, `Phải tra tay thêm`) và phần mở rộng nhập phút tra tay thêm / ghi chú ngắn (chặn PII ngay tại client bằng `detectSuspectedPii` và được Backend xác thực `422`). Gửi `POST /api/v1/audit/effort-logs`.
3. **Tổng hợp & Xuất CSV trên `/admin` (Tab 4 — `Nhật ký nỗ lực Pilot`)**: gọi `GET /api/v1/audit/effort-logs` hiển thị 4 thẻ KPI (`Số ca phân biệt`, `Thời gian TB / ca`, `Tỷ lệ giải quyết`, `Lost Effort`), bộ lọc theo ngày/kết quả, bảng chi tiết nhật ký và nút **Xuất CSV (UTF-8)** gọi `GET /api/v1/audit/effort-logs/export.csv` kèm Bearer token.

### 3.5 Kiến trúc Các Màn Hình Chính & Responsive

| Tuyến đường | Chức năng & Thiết kế Cốt lõi | Responsive (Desktop `1280/1440` & Mobile `390`) |
|---|---|---|
| `/chat` | **Workspace 3 lớp**: (1) Composer câu hỏi có chọn 6 chiều phạm vi, ngày chi phối, chip câu hỏi mẫu, cảnh báo PII client-side (`SEC 02`), phím tắt `Ctrl+Enter`/gửi và Progress Stepper (`INV-03`); (2) `AnswerPackageRenderer` hiển thị đủ 7 phần, bảng `critical_fields` xác định (`INV-04`), nút **Sao chép tham khảo nội bộ** (`[data-testid="copy-internal-summary"]`), gắn cờ `KNW 01` & chuyển xử lý; (3) Slide-over `EvidenceDrawer` highlight nguyên văn bằng `<mark>` (tách React node an toàn, tuyệt đối không dùng `dangerouslySetInnerHTML`, `INV-05`) kèm `Esc` đóng; và thanh `EffortBar` (Gate G3). | Desktop: bố cục 2 cột + slide-over drawer. Mobile (`390x844`): xếp dọc 1 cột, bảng cuộn ngang cục bộ (`overflow-x: auto`), không tràn ngang trang. |
| `/evidence` | Bộ lọc **7 trạng thái vòng đời** (`Tất cả`, `Đang hiệu lực`, `Đã lên lịch`, `Đã thay thế`, `Đã thu hồi`, `Bản nháp`, `Chờ duyệt / Đã duyệt`, `Cách ly` — lọc theo quyền `administrator`/`policy_owner`/`steward`) gọi `POST /api/v1/retrieval/search`, hiển thị nguyên văn, ngày giờ chuẩn VN (`dd/MM/yyyy`), bảng lịch sử phiên bản `supersedes` và nút nhảy nhanh tới phiên bản thay thế. | Thanh tìm kiếm & chip lọc tự xuống dòng, lưới chi tiết 2 cột gộp thành 1 cột trên màn hình nhỏ. |
| `/referrals` | Hàng đợi ưu tiên xử lý `LocalReferral` theo vòng đời (`Đã chuyển -> Đã phản hồi -> Đã đóng`), bộ lọc chip theo trạng thái, cập nhật nhanh `PATCH /api/v1/referral/{id}`, kết hợp tab **Hàng đợi phản hồi & Chủ đề chưa trả lời** (`k >= 5`, không tự động sửa quy định `KNW 06`). | Thẻ phiếu chuyển xử lý co giãn mượt trên cả Desktop và Mobile. |
| `/admin` | Bảng điều khiển **4 tab** có điều hướng bàn phím (`ArrowLeft`/`ArrowRight`/`Home`/`End`): (1) **Độ mới dữ liệu & Vận hành** (Snapshot Age, Ops Summary, nạp 2-CSV `full_snapshot` + Manifest & Quarantine, chuyển vòng đời 7 trạng thái, báo cáo tác động thay đổi, Thu hồi khẩn cấp qua `ConfirmDialog` 2 bước); (2) **Định mức & Chi phí** (Cost Meter có `role="progressbar"` + Open Handover Export); (3) **Tạm khóa khẩn cấp** (bật/tắt qua `ConfirmDialog` 2 bước); (4) **Nhật ký nỗ lực Pilot** (KPI Gate G3, lọc & xuất CSV UTF-8). | Tab bar tự bọc/cuộn, KPI grid `auto-fit`, bảng quản trị nằm trong khung `.ckpa-table-wrap` tránh tràn trang. |

---

## 4. Quy chuẩn Chất lượng, A11y & Kiểm thử E2E

- **Kiểm tra tĩnh bắt buộc**: `npm run lint` (`next lint`) và `npx tsc --noEmit` trong `frontend/` phải đạt exit code `0`.
- **Chuẩn tiếp cận (A11y)**:
  - Mọi trang có thẻ `<h1>` hiển thị rõ; landmark `<aside aria-label="Điều hướng chính">`, `<main>`, `role="tablist"`/`role="tab"`/`role="tabpanel"`, `role="progressbar"`, `role="dialog" aria-modal="true"`.
  - Hỗ trợ đầy đủ thao tác bàn phím (`Esc` đóng `EvidenceDrawer`/`ConfirmDialog`/banner dự phòng, focus trap & focus restoration trong modal/drawer, phím mũi tên chuyển tab `/admin`).
- **Kiểm thử E2E Playwright (`frontend/tests/e2e/ckpa-ui.spec.ts`)**:
  - Mock đầy đủ hợp đồng `/api/v1/**` (bao gồm `POST /api/v1/retrieval/search`, `POST/GET /api/v1/audit/effort-logs` có chặn PII `422`, `GET /api/v1/audit/effort-logs/export.csv`).
  - Bao phủ 7 nhóm kịch bản: `/login`, `/` (AppShell + banner dự phòng CSV + 4 thẻ điều hướng), `/chat` (6-dim scope, PII warning, 3-layer AnswerPackage, copy nội bộ, `EvidenceDrawer` `<mark>` + `Esc`, `EffortBar` 1-click), `/referrals` (lọc chip + PATCH + Feedback Candidates), `/admin` (đủ 4 tab + 2-step `ConfirmDialog` cho Thu hồi & Tạm khóa + xuất CSV Effort), `/evidence` (lọc 7 trạng thái + tìm kiếm + định dạng ngày VN + nội dung đoạn), và kiểm tra Responsive/A11y/Hold/Stale trên Desktop (`1280x800`, `1440x900`) & Mobile (`390x844`) với `0` lỗi console, `0` lỗi API `>= 400`, `0` tràn ngang (`scrollWidth <= innerWidth + 1`).

### 4.1 Điểm nợ kỹ thuật Frontend cần theo dõi (G3/G4)
- **Độ lớn tệp màn hình:** Một số trang/component tập trung nhiều trạng thái và logic hiển thị (`admin/page.tsx` ~1.978 dòng, `AnswerPackageRenderer.tsx` ~1.241 dòng, `referrals/page.tsx` ~1.139 dòng, `evidence/page.tsx` ~1.101 dòng). Khuyến nghị tách thành sub-component theo tab/section sau khi chốt Gate G2 để giảm chi phí bảo trì mà không đổi hợp đồng API.
