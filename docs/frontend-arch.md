# Kiến trúc Frontend Web App (Next.js 15 App Router + React 19 + Astryx v0.7.22)

> **Trạng thái:** Kiến trúc Đã Triển Khai (Implemented Web-App Architecture — Base Scope `M` + Gate G3 Pilot Effort + Astryx Design System Option D v2 / `v1.0.0-rc`)
> **Phạm vi áp dụng:** Ứng dụng Web nội bộ **SongNhat CRM Knowledge & Policy Assistant (CKPA)** (`frontend/`), phục vụ nhân viên tra cứu (`reader`), chủ sở hữu chính sách (`policy_owner`), điều phối tri thức (`steward`), xử lý chuyển tuyến (`referral_handler`), quản trị (`administrator`), quyền riêng tư & bảo mật (`privacy_security_owner`) và đánh giá độc lập (`independent_evaluator`) trong Base Scope (`M`).
> **Tài liệu liên quan:** [02-architecture.md](./02-architecture.md), [03-database-and-contracts.md](./03-database-and-contracts.md), [frontend/package.json](../frontend/package.json).

---

## 1. Mục tiêu & Ràng buộc Bắt buộc (`INV-01..06`)

Kiến trúc Web App sử dụng **Next.js 15 App Router + React 19 + TypeScript 5 + Design System Astryx (`@astryxdesign/core@0.7.22` + `@astryxdesign/theme-neutral@0.7.22`)**, không dùng Tailwind CSS, TanStack Query hay legacy `src/styles/*`, bảo toàn tuyệt đối `0 dangerouslySetInnerHTML` và `6` bất biến nghiệp vụ trên Desktop lẫn Mobile Browser:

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

Ứng dụng Web (`frontend/src/`) được tổ chức gọn theo 4 nhóm rõ ràng, dùng hoàn toàn Native `fetch` + React 19 hooks + `@astryxdesign/core`:

```mermaid
flowchart TB
    subgraph Browser ["Trình duyệt Nội bộ (Desktop 1280/1440 & Mobile 390)"]
        subgraph App ["1. Next.js 15 App Router (src/app/)"]
            LAYOUT["layout.tsx: Be Vietnam Pro + JetBrains Mono,\nAstryxProviders (vi-VN) + theme-neutral + globals.css,\nToastProvider, AppShell (+ Ctrl+K CommandPalette)"]
            PAGES["Routes: /login, /, /chat, /evidence, /referrals, /admin, /admin/users"]
        end

        subgraph Comps ["2. Components & Shared Deep UI Modules (src/components/)"]
            DOMAIN["AnswerPackageRenderer (7 phần + Copy nội bộ),\nEvidenceDrawer (side-by-side + <mark> highlight + Esc),\nEffortBar (1Hz leaf store), AppShell"]
            UI["src/components/ui/: ToastProvider, ConfirmDialog (2-step),\nSkeleton, EmptyState, StatusBadge"]
        end

        subgraph Logic ["3. Hooks, API Client, Formatters & Types"]
            HOOKS["src/hooks/useEffortTimer.ts (external store 1Hz)\nsrc/hooks/useActiveViewGuard.ts (60s/focus anti-race)"]
            LIB["src/lib/api.ts (Native Fetch + AbortSignal + useAuthSession + RBAC)\nsrc/lib/format.ts & latestLoader.ts (NFC, VN date, PII guard, debounce+abort)"]
            TYPES["src/types/answer.ts (1:1 với Pydantic schemas)"]
            THEME["src/astryx-themes.ts + globals.css (@astryxdesign/theme-neutral tokens)"]
        end
    end

    subgraph Edge ["4. Backend API"]
        BE["FastAPI Modular Monolith (/api/v1/*)"]
    end

    LAYOUT --> PAGES --> DOMAIN --> UI
    PAGES & DOMAIN --> HOOKS & LIB & THEME
    LIB --> TYPES
    LIB -->|HTTPS + Bearer JWT| BE
```

### 2.1 Cấu trúc thư mục thực tế trong `frontend/src/`

```text
frontend/src/
├── astryx-themes.ts              # Khởi tạo Astryx Neutral theme provider tokens
├── app/
│   ├── layout.tsx                # Root Layout: next/font (Be_Vietnam_Pro, JetBrains_Mono), AstryxProviders (vi-VN), ToastProvider, AppShell
│   ├── globals.css               # Astryx CSS reset + token overrides + scrollbar-gutter ổn định
│   ├── error.tsx / global-error.tsx / not-found.tsx  # Ranh giới khôi phục Fail-Closed tiếng Việt (textWrap balance/pretty)
│   ├── login/page.tsx            # (/login) Trọng tâm SSO/OIDC (0 ô mật khẩu SEC 01), Collapsible tài khoản dev
│   ├── page.tsx                  # (/) Trang chủ 4 khu vực làm việc theo RBAC & lưu ý dự phòng CSV
│   ├── chat/                     # (/chat) Bố cục bất đối xứng 360px/fluid (chat.module.css), hủy Esc INV-03, khóa PII SEC 02 & EffortBar
│   ├── evidence/                 # (/evidence) Master-Detail 380px (evidence.module.css, _components/EvidenceDetailPane.tsx, loading.tsx), đồng bộ URL & 5xx resilience
│   ├── referrals/                # (/referrals) Modal tạo phiếu tách lười (_components/ReferralCreateDialog.tsx, loading.tsx), khóa PII SEC 02 & huy hiệu cam urgent
│   ├── admin/                    # (/admin) Shell 243 LOC tải lười 4 tab (_components/AdminOpsTab, AdminCostExitTab, AdminEmergencyEffortTabs, loading.tsx) + cách ly SoD [S4]
│   └── admin/users/              # (/admin/users) Bảng zero-CLS aria-busy, hủy tìm kiếm AbortSignal & dialog tách lười (_components/IamUserDialogs.tsx)
├── components/
│   ├── AstryxProviders.tsx       # Root Astryx Theme + InternationalizationProvider (vi-VN) + ToastViewport
│   ├── AppShell.tsx              # Sidebar RBAC, Topbar (mobile 2 hàng), Ctrl+K CommandPalette (INV-06 safe), OPS 05 polling 15s
│   ├── AnswerPackageRenderer.tsx # Render đủ 7 phần AnswerPackage, bảng critical_fields căn phải tabular-nums bấm mở trích dẫn, sao chép nội bộ, KNW 01
│   ├── EvidenceDrawer.tsx        # Side-pane desktop không che mờ bảng số / sheet mobile, highlight <mark> tương phản cao & Esc
│   ├── EffortBar.tsx             # Thanh ghi nhận 1-click Gate G3 (đồng hồ 1Hz cô lập tại lá, NumberInput 0..120) + PII guard
│   └── ui/
│       ├── ToastProvider.tsx     # Global toast gắn Astryx ToastSurface (single live-region)
│       ├── ConfirmDialog.tsx     # Modal xác nhận 2 bước (Cancel autofocus, Step 1 bỏ chọn mặc định, width mobile an toàn)
│       ├── Skeleton.tsx          # SkeletonCard / loading placeholders
│       ├── EmptyState.tsx        # Trạng thái trống có ngữ cảnh và CTA phục hồi
│       └── StatusBadge.tsx       # Nhãn trạng thái ngữ nghĩa trên Astryx Badge (gồm tone urgent cam + Tooltip bàn phím)
├── hooks/
│   ├── useEffortTimer.ts         # External store 1Hz đo lookup_seconds & verify_seconds gắn vòng đời task_id (0 re-render cha)
│   └── useActiveViewGuard.ts     # Tái xác thực 60s/focus/visibilitychange chống race (INV-02/INV-06)
├── lib/
│   ├── api.ts                    # Typed Fetch client + AbortSignal + useAuthSession() + RBAC predicates + formatApiError
│   ├── format.ts                 # normalizeVi, formatVnDate/DateTime, formatDurationMmSs, formatCriticalFieldValue, parseScopePairs, detectSuspectedPii, buildInternalCopyText
│   └── latestLoader.ts           # Debounce 250ms + AbortController + monotonic sequence chống ghi đè kết quả tìm kiếm
└── types/
    └── answer.ts                 # TypeScript contracts đồng bộ 1:1 với Backend Pydantic schemas (gồm CostMeterSummary.total_estimated_cost_vnd)
```

---

## 3. Thiết kế Kỹ thuật Trọng tâm

### 3.1 Hệ thống Styling Astryx Design System (`@astryxdesign/core` + `theme-neutral`)
- **Thuần Astryx + 2 CSS Modules bố cục tối giản**: Toàn bộ UI sử dụng Astryx components (`Layout`, `Card`, `Grid`, `HStack`, `VStack`, `Table`, `Dialog`, `Selector`, `TextInput`, `CheckboxList`, `Banner`, `Button`, `Token`) và CSS design tokens `var(--color-*)`, `var(--spacing-*)`, `var(--radius-*)` từ `@astryxdesign/theme-neutral@0.7.22` (kèm `InternationalizationProvider locale="vi-VN"`). Chỉ dùng 2 CSS Modules tối giản (`chat.module.css`, `evidence.module.css`) cho lưới split-pane responsive (`>= 1024px` / `>= 1280px`) và đệm focus-ring; tuyệt đối không dùng Tailwind CSS, màu hex cứng hay `<main>` lồng nhau bên trong `AppShell`.
- **Typography tiếng Việt (`src/app/layout.tsx`)**: nạp `Be_Vietnam_Pro` (`--font-sans`) và `JetBrains_Mono` (`--font-mono`) qua `next/font/google` với subset `vietnamese`, kết hợp `tabular-nums` cho toàn bộ chỉ số tiền tệ `VND` / thời gian / hạn mức và `normalizeVi()` (Unicode NFC) để tránh lệch dấu tiếng Việt khi tìm kiếm hoặc highlight.
- **Độ sạch & A11y tự động**: Xác minh bằng `npx astryx doctor` và `npx astryx doctor --built .next` bên cạnh Playwright E2E.

### 3.2 Shared Deep UI Modules
- **`src/lib/format.ts`**: tập trung toàn bộ logic chuẩn hóa hiển thị tiếng Việt (`normalizeVi`, `formatVnDate` `dd/MM/yyyy`, `formatVnDateTime` `dd/MM/yyyy HH:mm (VN)` neo múi giờ `Asia/Ho_Chi_Minh`, `formatDurationMmSs`), từ điển 9 trạng thái vòng đời (`LIFECYCLE_STATUS_META`), nhãn 6 chiều phạm vi (`SCOPE_LABELS_VI` / `formatScopeValueVi`), bộ lọc PII phía client (`detectSuspectedPii` khớp 1:1 với `backend/src/shared/pii_guard.py`: SĐT di động & máy bàn `024`/`028`, email, CCCD/CMND đúng `9` hoặc `12` số — không chặn nhầm số tiền VND `10–11` chữ số), và hàm `buildInternalCopyText(pkg)` tạo bản tóm tắt nội bộ giữ nguyên cả đơn vị & tiền tệ kèm cảnh báo không gửi khách hàng.
- **`ToastProvider` (`src/components/ui/ToastProvider.tsx`)**: cung cấp `useToast()` hiển thị thông báo nổi tối đa 4 mục bằng `aria-live="polite"` (chủ đích không dùng `role="status"` để không xung đột selector kiểm thử với banner trạng thái trong trang).
- **`ConfirmDialog` (`src/components/ui/ConfirmDialog.tsx`)**: hộp thoại xác nhận 2 bước (`role="dialog"`, `aria-modal="true"`) với focus trap `Tab`/`Shift+Tab`, đóng bằng `Esc` hoặc backdrop, tự khôi phục focus cho nút mở, hỗ trợ checkbox xác nhận bắt buộc (`requireCheckLabel`), nhập lý do tối thiểu (`requireReason`) và hiển thị lỗi API trực tiếp trong modal (`errorMessage`).
- **`Skeleton`, `EmptyState`, `StatusBadge`**: đồng bộ trạng thái đang tải, trạng thái rỗng có nút hành động và nhãn trạng thái có chấm màu ngữ nghĩa trên mọi màn hình.

### 3.3 API Client, Phiên Làm Việc & Bảo toàn `INV-02` / `INV-06`
- **Client tập trung (`src/lib/api.ts`) & Bảo mật HTTP (`next.config.mjs` + Nginx)**: dùng Native `fetch` tới `${NEXT_PUBLIC_API_URL}/api/v1/*` (mặc định same-origin `""` khi chạy trong Docker qua Nginx `:80` và có server rewrite `BACKEND_INTERNAL_URL` cho cổng dev `:3000`), đính kèm Bearer JWT từ `window.sessionStorage` (`ckpa_access_token`, `ckpa_user_profile`). `frontend/next.config.mjs` tắt `X-Powered-By` (`poweredByHeader: false`) và đặt `Cache-Control: no-store` cho các route HTML ứng dụng (`INV-06`), song hành với `Content-Security-Policy` và `Cache-Control: no-store` tại Nginx. Khi đăng nhập qua `/login`, các nút đăng nhập nhanh dev được chặn bởi `NODE_ENV !== "production" || NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true"` (Dockerfile mặc định `false`); khi gặp va chạm trần `429` phiên đồng thời, client tự thu hồi token cũ trước khi thử lại. Khi nhận `401` hoặc đăng xuất (`POST /api/v1/identity/logout`), xóa ngay thông tin phiên, phát sự kiện đồng bộ `ckpa-auth-change`, và chuyển hướng `/login?reason=expired` khi phiên hết hạn.
- **Trạng thái Emergency Disable trực tiếp (`OPS 05`)**: `AppShell` gọi `GET /api/v1/admin/emergency-disable` khi mở và lấy lại `focus`/`visibilitychange`, cập nhật nhãn Topbar (`Đã xác thực nguồn` / `Đang tạm khóa khẩn cấp` / `Chưa xác minh trạng thái`) và hiển thị banner chế độ dự phòng thủ công kèm liên kết tới `/evidence` và `/referrals` ngay khi hệ thống bị tạm khóa.
- **Không lưu nội dung chính sách vào Web Storage (`INV-06`) & Fail-Closed (`INV-02`)**: mọi `AnswerPackage`, `PassageSummary`, `CriticalFieldItem` chỉ tồn tại trong React memory state. Khi `POST /api/v1/answer` gặp lỗi (`503`/`403`/`401`/mất mạng), `/chat` xóa sạch kết quả cũ và đóng `EvidenceDrawer` ngay lập tức, hiển thị khung fail-closed hướng dẫn dùng `/evidence` và `/referrals`.
- **Tái xác thực trạng thái đang mở**: `/chat` (`POST /api/v1/validation/verify`), `EvidenceDrawer` (`GET /api/v1/knowledge/passages/{id}`) và `/evidence` (cả chi tiết đoạn lẫn `searchResults`) tự kiểm tra lại mỗi `60s`, khi `focus` và khi `visibilitychange`. Khi nhận `stale: true`, `409` hoặc bản ghi `withdrawn`/`is_tombstoned`, giao diện đóng drawer / gỡ nội dung nguyên văn tức thời khỏi cả màn hình lẫn thẻ `searchResults`, tắt nút Sao chép, xóa trích dẫn/trường trọng yếu và dừng polling khi gặp lỗi terminal (`403`/`404`/`409`).
- **Chuẩn hóa thông báo lỗi tiếng Việt, Timeout có chặn & Khôi phục Fail-Closed (`src/lib/api.ts`, `src/app/error.tsx`, `src/app/global-error.tsx`, `src/app/not-found.tsx`, Spec `005`)**: `fetchWithTimeout()` áp timeout có chặn (`45s` mặc định, `60s` cho tải lên/xuất CSV) mà vẫn bảo toàn `AbortError` khi người dùng chủ động hủy, chống treo phản hồi non-JSON/HTML từ reverse proxy (`INVALID_RESPONSE`), giữ nguyên `errorCode`, `requestId` (từ JSON và `X-Request-ID`), `isNetworkError`, `isTimeout` trên `ApiError`. `formatApiError()` dịch trọn vẹn lỗi mạng, timeout, `401`, `403`, `404`, `409` (`POLICY_WITHDRAWN`, `STALE_ANSWER_BLOCKED`, `IDEMPOTENCY_CONFLICT`, `STALE_BATCH_REJECTED`, `DATA_CONFLICT`), `413`, `422` (`VALIDATION_ERROR`, `INVALID_INPUT`, `CORPUS_CEILING_EXCEEDED`, `INSUFFICIENT_EVIDENCE`, `CITATION_INVALID`, `CRITICAL_FIELD_MISSING`), `429` và `5xx`/`503` (kèm `Mã tra cứu: <request_id>`) sang tiếng Việt, không lộ JSON thô hay stack trace. Ba ranh giới App Router (`error.tsx`, `global-error.tsx`, `not-found.tsx`) luôn hiển thị giao diện tiếng Việt an toàn dẫn thẳng tới `/evidence` và `/referrals`.

### 3.4 Luồng Đo Nỗ Lực Pilot — Gate G3 (`useEffortTimer` + `EffortBar` -> `/admin`)
1. **Đo thời lượng tự động (`src/hooks/useEffortTimer.ts`)**: quản lý state machine `idle -> lookup -> verify -> logged` gắn chặt với `task_id` với callback ổn định (`useMemo`/`useCallback`) tránh render thừa theo chu kỳ `1Hz`. Giữ nguyên `task_id` và cộng dồn thời gian khi người dùng bấm *Hỏi tiếp* hoặc *Tạo lại*; chỉ reset khi bắt đầu *Ca mới* hoặc gặp lỗi truy vấn fail-closed.
2. **Ghi nhận 1-click trên `/chat` (`src/components/EffortBar.tsx`)**: hiển thị ngay dưới kết quả trả lời với đồng hồ `MM:SS` (`Tra cứu` + `Đối chiếu`), đủ **4 nút kết quả Gate G3** (`Giải quyết được`, `Cần chuyển Referral`, `Phải tra tay thêm`, `Chưa sử dụng` — tự khóa `"Giải quyết được"` khi câu trả lời `STALE`), cùng phần mở rộng nhập phút tra tay thêm (`0–120` phút có kiểm tra trực tiếp) / ghi chú ngắn (chặn PII ngay tại client bằng `detectSuspectedPii` và được Backend xác thực `422`). Gửi `POST /api/v1/audit/effort-logs`.
3. **Tổng hợp & Xuất CSV trên `/admin` (Tab 4 — `Nhật ký nỗ lực Pilot`)**: gọi `GET /api/v1/audit/effort-logs` hiển thị 4 thẻ KPI (`Số ca phân biệt`, `Thời gian TB / ca`, `Tỷ lệ giải quyết`, `Nỗ lực phát sinh thêm`), bộ lọc theo ngày, kết quả và **Nhánh Pilot (`pilot_arm`: Nhánh A đối chứng / Nhánh B CKPA)**, bảng chi tiết có cột `Nhánh Pilot` và nút **Xuất CSV (UTF-8)** gọi `GET /api/v1/audit/effort-logs/export.csv` kèm toàn bộ bộ lọc & Bearer token.

### 3.5 Kiến trúc Các Màn Hình Chính & Responsive

| Tuyến đường | Chức năng & Thiết kế Cốt lõi | Responsive (Desktop `1280/1440` & Mobile `390`) |
|---|---|---|
| `/chat` | **Workspace 3 lớp**: (1) Composer câu hỏi (`>= 2` ký tự) có chọn 6 chiều phạm vi (giữ nguyên giá trị tùy biến khi đổi qua lại chế độ nhập mã), ngày chi phối, tùy chọn `Xem trước sắp hiệu lực` chỉ hiển thị với `administrator`/`steward`/`policy_owner`, chip câu hỏi mẫu, cảnh báo PII client-side (`SEC 02`), phím tắt `Ctrl+Enter`/gửi và Progress Stepper (`INV-03`); (2) `AnswerPackageRenderer` hiển thị đủ 7 phần, bảng `critical_fields` xác định (`INV-04`), nút **Sao chép tham khảo nội bộ** (ẩn khi `STALE`), gắn cờ `KNW 01` có cảnh báo PII & chuyển xử lý đầy đủ `owner_role`/`hold_reason`/`minimal_context`; (3) Slide-over `EvidenceDrawer` tự kiểm tra `60s`/`focus`/`visibilitychange`, highlight `<mark>` an toàn (`INV-05`) kèm `Esc` đóng; và thanh `EffortBar` 4 kết quả (Gate G3). | Desktop: bố cục 2 cột + slide-over drawer. Mobile (`390x844`): xếp dọc 1 cột, tab chuyển 3 lớp chuẩn ARIA (`aria-controls`, `role="tabpanel"`, roving `tabIndex`), bảng cuộn ngang cục bộ (`overflow-x: auto`), không tràn ngang trang. |
| `/evidence` | Bộ lọc **7 trạng thái vòng đời** (lọc theo quyền `administrator`/`policy_owner`/`steward`), bộ chọn **Ngày tra cứu lịch sử (`governing_date`)** cho `Đã thay thế`/`Tất cả` (`DAT 04`), đồng bộ `passage_id` qua `useSearchParams` (bọc `<Suspense>`), tái xác thực `60s`/`focus`/`visibilitychange` cho cả đoạn đang xem lẫn `searchResults`, ngày giờ chuẩn VN (`dd/MM/yyyy`), bảng lịch sử phiên bản `supersedes` và nút nhảy nhanh tới phiên bản thay thế. | Thanh tìm kiếm, chọn ngày lịch sử & chip lọc tự xuống dòng, lưới chi tiết 2 cột gộp thành 1 cột trên màn hình nhỏ. |
| `/referrals` | Hàng đợi ưu tiên xử lý `LocalReferral` theo vòng đời (`Đã chuyển -> Đã phản hồi -> Đã đóng`) hiển thị đầy đủ dấu vết `responded_by`/`owner_responded_at`/`closed_by`/`closed_at`, cảnh báo PII client-side cho toàn bộ biểu mẫu tạo/phản hồi/đóng/feedback, cập nhật nhanh `PATCH /api/v1/referral/{id}` (Backend đồng thời redaction PII), kiểm soát thứ tự request (`requestSeqRef`) và chặn gọi API thừa (`403`) ở tab **Hàng đợi phản hồi** với vai trò thường (`reader`/`referral_handler`). | Thẻ phiếu chuyển xử lý co giãn mượt trên cả Desktop và Mobile. |
| `/admin` | Bảng điều khiển **4 tab** có điều hướng bàn phím (`ArrowLeft`/`ArrowRight`/`Home`/`End`): (1) **Độ mới dữ liệu & Vận hành** (Snapshot Age, Ops Summary, độ phủ pgvector + đồng bộ vector `POST /admin/reindex-embeddings`, nạp 2-CSV + Manifest & Quarantine, chuyển vòng đời 7 trạng thái có `ConfirmDialog` 2 bước khi đích là `withdrawn`, báo cáo tác động thay đổi, Thu hồi khẩn cấp); (2) **Định mức & Chi phí** (Cost Meter có `role="progressbar"` + Open Handover Export); (3) **Tạm khóa khẩn cấp** (`steward` xem chỉ đọc `updated_at_vn`/`actor_id`, `policy_owner`/`administrator` bật/tắt qua `ConfirmDialog` 2 bước); (4) **Nhật ký nỗ lực Pilot** (KPI Gate G3, lọc theo ngày/kết quả/`pilot_arm` & xuất CSV UTF-8). | Tab bar tự bọc/cuộn, KPI grid co giãn linh hoạt, bảng quản trị dùng `ScrollableArea` của Astryx tránh tràn trang. |
| `/admin/users` | Quản trị danh bạ tài khoản IAM trong PostgreSQL (`administrator` toàn quyền, `privacy_security_owner` chỉ đọc): KPI định mức `active_count / 20`, tạo/cập nhật metadata không mật khẩu (`SEC 01`), phân quyền RBAC kèm kiểm tra xung đột `RULE-11-04/05`, vô hiệu hóa/kích hoạt lại qua `ConfirmDialog` 2 bước + thu hồi JWT tức thời qua Redis (`INV-06`). | Bảng danh bạ dùng `ScrollableArea`, hộp thoại `Dialog` co giãn chuẩn mobile/desktop. |

---

## 4. Quy chuẩn Chất lượng, A11y & Kiểm thử Unit / E2E

- **Kiểm tra tĩnh & Unit test bắt buộc**: `npm run lint` (`next lint`), `npx tsc --noEmit` và `npm test` (runner Node `node --test` không phụ thuộc gói ngoài, `16` unit test kiểm chứng `detectSuspectedPii`, `formatCriticalFieldValue`, `parseScopePairs`, `buildInternalCopyText`, `formatApiError`, `useEffortTimer` store và `createLatestDebouncedLoader` trên Node 20+) trong `frontend/` phải đạt exit code `0`.
- **Chuẩn tiếp cận (A11y)**:
  - Mọi trang có thẻ `<h1>` hiển thị rõ; landmark `<aside aria-label="Điều hướng chính">`, `<main>`, `role="tablist"`/`role="tab"`/`role="tabpanel"` (gồm cả mobile tabs của `AnswerPackageRenderer`), `role="progressbar"`, `role="dialog" aria-modal="true"`.
  - Hỗ trợ đầy đủ thao tác bàn phím (`Esc` đóng `EvidenceDrawer`/`ConfirmDialog`/banner dự phòng, focus trap & focus restoration trong modal/drawer, phím mũi tên chuyển tab).
- **Kiểm thử E2E Playwright (`frontend/tests/e2e/ckpa-ui.spec.ts` — `33` ca kiểm thử)**:
  - Mock đồng bộ 100% với quy tắc Backend thực tế (`RULE-11-04`, `CriticalFieldType`, giới hạn Pilot `20`/`5`/`300`, tìm kiếm `superseded` theo `governing_date`, lọc `pilot_arm`, `updated_at_vn`/`actor_id` Emergency Disable).
  - Bao phủ kịch bản cốt lõi lẫn hồi quy G2/G3: `/login` (kèm `?reason=expired`), `/` (`AppShell` + Topbar Emergency Disable + banner dự phòng CSV), `/chat` (6-dim scope, PII guard, 3-layer `AnswerPackage`, `INV-02` `503` fail-closed, `INV-06` `EvidenceDrawer` withdrawal/stale close, `EffortBar` 4 kết quả & khóa `STALE`), `/referrals` (lọc chip, PATCH + audit timestamps, chặn 403 tab Feedback cho `reader`), `/admin` (4 tab, 2-step `ConfirmDialog` cho cả `transition -> withdrawn` lẫn Thu hồi/Tạm khóa có báo lỗi inline, `steward` chỉ đọc Tab 3, lọc `pilot_arm` Tab 4), `/evidence` (lọc 7 trạng thái, `governing_date` lịch sử cho `reader`, redact `searchResults` & dừng polling khi `409`), và kiểm tra Responsive/A11y trên Desktop & Mobile với `0` lỗi console/pageerror và `0` tràn ngang.

### 4.1 Ghi chú Bảo trì Frontend (`v1.0.0-rc` / Feature `024`)
- **Đã hoàn tất module hóa ở Feature `024` (Slices 1–6):** `admin/page.tsx` đã rút gọn từ `1.977` xuống `243` dòng (tải lười 4 tab `AdminOpsTab`, `AdminCostExitTab`, `AdminEmergencyEffortTabs` + cách ly SoD `[S4]`); tách `EvidenceDetailPane`, `ReferralCreateDialog`, `IamUserDialogs` (`Layout` mặc định `height="fill"` cuộn nội bộ + ghim footer ở `1440x900` & `390x844`) và cô lập đồng hồ 1Hz `EffortBar` qua external store.
- **Theo dõi build offline:** `next/font/google` tải font lúc `next build` nên môi trường CI/Docker hoàn toàn offline nên cân nhắc chuyển sang `next/font/local` (bundle sẵn `.woff2` trong repo) ở đợt bảo trì sau.
