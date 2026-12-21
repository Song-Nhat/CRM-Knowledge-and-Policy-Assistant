# SongNhat CKPA — Design System Master File

> **LOGIC:** Global source of truth for the flagship UI/UX rebuild of SongNhat CKPA (CRM Knowledge & Policy Assistant).
> If `design-system/songnhat-ckpa/pages/[page-name].md` exists, its rules override this file.
> Built on **@astryxdesign/core v0.7.22** + extended dual-theme CSS tokens + `motion` + `lucide-react`.
> Do **NOT** use Tailwind utility classes and do **NOT** use purple/pink AI chatbot gradients.

---

**Project:** SongNhat CKPA (CRM Knowledge & Policy Assistant)
**Refined:** 2026-12-21
**Aesthetic:** Industrial Precision (Minimalism & Swiss Utility)
**Theme Polarity:** Light Precision Default (`data-theme="light"`) · Deep Graphite Dark Mode (`data-theme="dark"`)
**Primary Accent:** Industrial Cobalt (`#1D4ED8` light / `#60A5FA` dark)
**Design Dials:** Variance 6/10 (Balanced / Crisp Hierarchy) | Motion 7/10 (Weighted Precision) | Density 6/10 (Enterprise Standard)

---

## 1. Non-Negotiable Architecture & RFP Principles

1. **Astryx Core Preserved**: Keep `@astryxdesign/core` v0.7.22 and `@astryxdesign/theme-neutral` as the component foundation. Extend theming via `globals.css` custom properties scoped to `[data-theme="light"]` / `[data-theme="dark"]` and Astryx `<Theme>` — never remove Astryx or introduce Tailwind.
2. **NO Purple / Pink AI Gradients**: Reject generic AI SaaS tropes (violet/magenta glows, blurred rainbow orbs, neon gradients). Surfaces are calm, planar, and hairlined like an audited compliance instrument.
3. **Vietnamese First (`vi-VN`)**: All Astryx built-in strings (`skipToContent`, `ChatComposer` labels, `isRequired` / `isOptional` markers) are localized via `InternationalizationProvider locale="vi-VN"`. Typography uses full Vietnamese Unicode coverage (`U+1EA0–U+1EF1`).
4. **Always-Visible Governance (`KNW-02`)**: A slim internal-guidance ribbon stays visible in `AppShell`: *"Hướng dẫn nội bộ — không thay thế phê duyệt hay thực thi giao dịch"*.
5. **Fail-Closed & RBAC / Chinese Wall**: Missing, withdrawn, conflicting, or unverified states render explicitly with icon + text (never color alone). Preserve all `data-testid` attributes, API contracts, auth guards, and role gates.
6. **Zero Raw Emojis as Icons**: Use `lucide-react` wrappers exported from `src/components/icons/index.tsx` (`strokeWidth={1.75}`, `aria-hidden="true"`).
7. **Three SongNhat Policy Families**:
   - Báo giá & phê duyệt thương mại (`commercial_quoting_approval`)
   - Xử lý thông tin KH (`customer_info_handling`)
   - Điều phối dịch vụ & bảo hành (`service_warranty_routing`)

---

## 2. Color System (Dual Theme — WCAG AA Locked)

### Light Precision (Default · `data-theme="light"`)

| Token | Value | Usage |
|-------|-------|-------|
| `--ckpa-surface-canvas` | `#F4F6F9` | App background canvas (subtle precision dot grid) |
| `--ckpa-surface-base` | `#FFFFFF` | Primary cards, inputs, tables, drawers |
| `--ckpa-surface-raised` | `#FFFFFF` | Popovers, command palette, dialogs |
| `--ckpa-surface-subtle` | `#EEF2F6` | Nested wells, code blocks, muted table headers |
| `--ckpa-surface-header` | `rgba(255, 255, 255, 0.84)` | Frosted translucent `TopNav` (`backdrop-filter: blur(12px)`) |
| `--ckpa-border-hairline` | `#D9E0EA` | Crisp 1px full-perimeter card & panel borders |
| `--ckpa-border-strong` | `#94A3B8` | Input/control borders (meets ≥ 3:1 non-text contrast) |
| `--ckpa-text-primary` | `#0F172A` | Primary headings & body copy (> 15:1 on white) |
| `--ckpa-text-secondary` | `#475569` | Labels, helper text, metadata (> 7:1 on white) |
| `--ckpa-text-muted` | `#64748B` | Subtle hints, timestamps (> 4.6:1 on white) |
| `--ckpa-accent` | `#1D4ED8` | Industrial Cobalt primary accent & active indicator |
| `--ckpa-accent-hover` | `#1E40AF` | Hover state for primary actions |
| `--ckpa-accent-soft` | `#EFF6FF` | Selected nav item & cobalt tinted badges |
| `--ckpa-accent-border` | `#BFDBFE` | Subtle cobalt outline |
| `--ckpa-accent-text` | `#1E40AF` | High-contrast cobalt text on soft/light surfaces |
| `--ckpa-grid-dot` | `rgba(15, 23, 42, 0.055)` | Ultra-subtle architectural dot pattern on canvas |

### Deep Graphite Dark (`data-theme="dark"`)

| Token | Value | Usage |
|-------|-------|-------|
| `--ckpa-surface-canvas` | `#0F1217` | App background canvas (subtle precision dot grid) |
| `--ckpa-surface-base` | `#161B22` | Primary cards, tables, panels |
| `--ckpa-surface-raised` | `#1C222B` | Popovers, command palette, dialogs |
| `--ckpa-surface-subtle` | `#212834` | Nested wells, code blocks, muted headers |
| `--ckpa-surface-header` | `rgba(22, 27, 34, 0.84)` | Frosted translucent `TopNav` (`backdrop-filter: blur(12px)`) |
| `--ckpa-border-hairline` | `#2A3342` | Crisp 1px perimeter border |
| `--ckpa-border-strong` | `#5E6D82` | Input/control borders (≥ 3:1 contrast) |
| `--ckpa-text-primary` | `#F1F5F9` | Primary headings & body copy (> 14:1) |
| `--ckpa-text-secondary` | `#AAB5C5` | Secondary text & metadata (> 7:1) |
| `--ckpa-text-muted` | `#8795A8` | Hints, timestamps (≥ 4.6:1) |
| `--ckpa-accent` | `#60A5FA` | Industrial Cobalt (dark-adapted) |
| `--ckpa-accent-hover` | `#93C5FD` | Hover state in dark mode |
| `--ckpa-accent-soft` | `rgba(59, 130, 246, 0.16)` | Selected nav / subtle active wash |
| `--ckpa-accent-border` | `rgba(96, 165, 250, 0.36)` | Subtle active outline |
| `--ckpa-accent-text` | `#93C5FD` | Accessible cobalt label on dark surfaces |
| `--ckpa-grid-dot` | `rgba(148, 163, 184, 0.07)` | Subtle precision dot grid |

### 7 Lifecycle States + Hold & Conflict (Locked Semantic Tokens)

Every status badge pairs **icon + text + semantic token** (never color alone). All text-on-background pairs satisfy WCAG AA (≥ 4.5:1) in both themes.

| State | Meaning | Light (`bg` / `fg` / `border`) | Dark (`bg` / `fg` / `border`) |
|-------|---------|---------------------------------|-------------------------------|
| `draft` | Bản nháp | `#F1F5F9` / `#334155` / `#CBD5E1` | `rgba(148,163,184,0.14)` / `#CBD5E1` / `rgba(148,163,184,0.34)` |
| `owner_reviewed` | Đã rà soát chủ sở hữu | `#EFF6FF` / `#1E40AF` / `#BFDBFE` | `rgba(59,130,246,0.16)` / `#93C5FD` / `rgba(96,165,250,0.36)` |
| `approved` | Đã phê duyệt | `#ECFEFF` / `#155E75` / `#A5F3FC` | `rgba(6,182,212,0.16)` / `#67E8F9` / `rgba(34,211,238,0.35)` |
| `scheduled` | Chờ hiệu lực | `#EEF2FF` / `#3730A3` / `#C7D2FE` | `rgba(99,102,241,0.18)` / `#A5B4FC` / `rgba(129,140,248,0.38)` |
| `effective` | Đang hiệu lực | `#ECFDF5` / `#065F46` / `#A7F3D0` | `rgba(16,185,129,0.16)` / `#6EE7B7` / `rgba(52,211,153,0.36)` |
| `superseded` | Đã thay thế | `#F8FAFC` / `#475569` / `#CBD5E1` | `rgba(100,116,139,0.18)` / `#CBD5E1` / `rgba(148,163,184,0.32)` |
| `withdrawn` | Đã thu hồi | `#FEF2F2` / `#991B1B` / `#FECACA` | `rgba(239,68,68,0.16)` / `#FCA5A5` / `rgba(248,113,113,0.38)` |
| `hold` | Tạm dừng / Chuyển xử lý | `#FFFBEB` / `#92400E` / `#FDE68A` | `rgba(245,158,11,0.16)` / `#FCD34D` / `rgba(251,191,36,0.38)` |
| `conflict` | Xung đột nguồn | `#FFF1F2` / `#9F1239` / `#FECDD3` | `rgba(244,63,94,0.18)` / `#FDA4AF` / `rgba(251,113,133,0.38)` |

*(Note: `scheduled` uses deep indigo-slate strictly for future-date status distinction — never as a chatbot gradient.)*

---

## 3. Typography (Vietnamese Unicode Complete)

Replaces `@astryxdesign/theme-neutral`'s `Figtree` (which misses `U+1EA0–U+1EF1` accented Vietnamese vowels).

- **Heading & Body**: `Be Vietnam Pro` (`next/font/google`, subsets `["latin", "vietnamese"]`, weights `400, 500, 600, 700`, variable `--font-be-vietnam-pro`).
- **Monospace / IDs / Thresholds / Dates**: `JetBrains Mono` (`next/font/google`, subsets `["latin", "vietnamese"]`, weights `400, 500, 600`, variable `--font-jetbrains-mono`).
- **Numeric Precision**: Apply `font-variant-numeric: tabular-nums` on all monospace text, policy IDs, SLA timers, counts, and `.tabular-nums`.
- **Line Wrapping**: `text-wrap: balance` on headings (`h1`–`h3`); `text-wrap: pretty` on running paragraphs.
- **No Italics / No Ultra-Bold (900)**: Cap weights at `600` (semibold) and `700` (bold).

---

## 4. Motion System (`src/lib/motion.ts`)

Weighted, GPU-composited motion (`transform` and `opacity` only — never animate `width`, `height`, `top`, or `left`). Always wrapped inside `<MotionConfig reducedMotion="user">`.

- **`EASE_PRECISION`**: `[0.22, 1, 0.36, 1]` (base weighted deceleration curve)
- **`SPRING_SNAPPY`**: `{ type: "spring", stiffness: 340, damping: 32 }` (command palette, active nav indicator, chips)
- **`SPRING_DRAWER`**: `{ type: "spring", stiffness: 320, damping: 34 }` (mobile drawer, side drawers)
- **`DURATION_HOVER`**: `0.22s` (never shorter than `200ms` for interactive feedback)
- **`DURATION_LAYOUT`**: `0.44s` (state transitions & panel entrances)
- **Shared Components**:
  - `AnimatedNumber`: Smooth `tabular-nums` counter for KPI cards (instant final value under reduced-motion).
  - `SpotlightSurface`: Subtle cursor-tracking radial cobalt sheen (`opacity` driven, disabled on touch/reduced-motion).
  - `PrecisionFade`: GPU-only `opacity` + `translateY` mount transition.

---

## 5. Layout, Touch Targets & Responsive Rules

- **Perimeter Borders Only**: Full 4-sided 1px hairline borders on cards; never single-sided card accent stripes.
- **Touch Targets (WCAG 2.2 AA)**: Minimum `32px` desktop icon controls, `36–44px` on touch/mobile (`< 640px`), minimum `8px` spacing between adjacent interactive controls.
- **Mobile Navigation (`< 768px` & Landscape `812x375`)**: `<MobileNavToggle label="Mở menu điều hướng" />` must always render in `TopNav.startContent` so navigation is reachable on every viewport. Keep header compact (`KNW-02` ribbon slims gracefully on short landscape screens).
- **Command Palette (`Ctrl+K` / `Cmd+K`)**: Instant keyboard launcher with focus trap, `Escape` close, focus return, role-aware routes, 3 SongNhat policy family quick queries, referral creation, admin tabs, and theme toggle.
- **Route Loading Boundaries**: Every data-heavy route (`/admin`, `/evidence`, `/referrals`, `/evaluation`) ships a `loading.tsx` skeleton matching the real layout.
- **URL State Persistence**: Tab, partition, search query, and drawer selections should sync to URL search params where applicable.

---

## 6. Pre-Delivery Checklist

- [ ] No purple/pink AI chatbot gradients anywhere
- [ ] Light Precision default + Deep Graphite Dark toggle persisted via `localStorage["ckpa_theme_mode"]`
- [ ] `Be Vietnam Pro` + `JetBrains Mono` loaded with `vietnamese` subset (zero broken glyphs in `U+1EA0–U+1EF1`)
- [ ] `InternationalizationProvider locale="vi-VN"` active
- [ ] `<MobileNavToggle />` visible on mobile & landscape phone viewports
- [ ] `KNW-02` internal-guidance ribbon visible inside `AppShell`
- [ ] All 7 lifecycle states + `hold` + `conflict` show icon + text + AA contrast in both themes
- [ ] Skeleton loaders instead of spinners on route loading boundaries
- [ ] `prefers-reduced-motion` respected across CSS & `motion/react`
- [ ] `npx tsc --noEmit` exits 0 with zero errors
