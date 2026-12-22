/**
 * Shared Vietnamese formatting, lifecycle metadata, scope labels, PII guard, and internal summary builder.
 */
import type {
  AnswerPackage,
  PolicyFamily,
  PolicyLifecycleStatus,
  ReferralStatus,
  StatusBadgeVariant,
  StatusTone,
} from "../types/answer";

export type IsoDateString = `${number}${number}${number}${number}-${number}${number}-${number}${number}`;

/** Validate and narrow a YYYY-MM-DD date string for Astryx DateInput. */
export function toIsoDateString(value?: string | null): IsoDateString | undefined {
  if (!value) return undefined;
  const trimmed = value.trim();
  return /^\d{4}-\d{2}-\d{2}$/.test(trimmed) ? (trimmed as IsoDateString) : undefined;
}

const VN_TIMEZONE = "Asia/Ho_Chi_Minh";

const VN_DATE_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  timeZone: VN_TIMEZONE,
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
});

const VN_DATETIME_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  timeZone: VN_TIMEZONE,
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

/** Normalize Vietnamese Unicode text to canonical NFC form. */
export function normalizeVi(text: string): string {
  return (text ?? "").normalize("NFC");
}

const VN_COMMON_SURNAMES = new Set([
  "nguyễn",
  "trần",
  "lê",
  "phạm",
  "hoàng",
  "huỳnh",
  "phan",
  "vũ",
  "võ",
  "đặng",
  "bùi",
  "đỗ",
  "hồ",
  "ngô",
  "dương",
  "lý",
  "đinh",
  "đoàn",
  "trương",
  "đào",
  "mai",
  "tô",
  "cao",
  "lương",
  "trịnh",
]);

/** Shorten Vietnamese personal names to middle + given name while leaving role titles unchanged. */
export function formatShortDisplayName(fullName: string): string {
  const normalized = normalizeVi(fullName).trim().replace(/\s+/g, " ");
  if (!normalized || /[\d&]/.test(normalized)) return normalized;
  const parts = normalized.split(" ");
  if (parts.length < 3) return normalized;
  if (!VN_COMMON_SURNAMES.has(parts[0].toLowerCase())) return normalized;
  return parts.slice(-2).join(" ");
}

function parseIsoDateSafe(iso?: string | null): Date | null {
  if (!iso) return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  // Date-only YYYY-MM-DD: anchor to midday VN time so timezone offset never shifts the calendar day.
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    const parsed = new Date(`${trimmed}T12:00:00+07:00`);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }
  const parsed = new Date(trimmed);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** Format an ISO date or timestamp into dd/MM/yyyy in Asia/Ho_Chi_Minh. */
export function formatVnDate(iso?: string | null): string {
  const date = parseIsoDateSafe(iso);
  if (!date) return "-";
  const parts = VN_DATE_FORMATTER.formatToParts(date);
  const day = parts.find((p) => p.type === "day")?.value ?? "";
  const month = parts.find((p) => p.type === "month")?.value ?? "";
  const year = parts.find((p) => p.type === "year")?.value ?? "";
  return day && month && year ? `${day}/${month}/${year}` : "-";
}

/** Format an ISO timestamp into dd/MM/yyyy HH:mm (VN) in Asia/Ho_Chi_Minh. */
export function formatVnDateTime(iso?: string | null): string {
  const date = parseIsoDateSafe(iso);
  if (!date) return "-";
  const parts = VN_DATETIME_FORMATTER.formatToParts(date);
  const day = parts.find((p) => p.type === "day")?.value ?? "";
  const month = parts.find((p) => p.type === "month")?.value ?? "";
  const year = parts.find((p) => p.type === "year")?.value ?? "";
  const hour = parts.find((p) => p.type === "hour")?.value ?? "00";
  const minute = parts.find((p) => p.type === "minute")?.value ?? "00";
  return day && month && year ? `${day}/${month}/${year} ${hour}:${minute} (VN)` : "-";
}

/** Format elapsed seconds into MM:SS (e.g., 84 -> "01:24"). */
export function formatDurationMmSs(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export interface LifecycleStatusMeta {
  label: string;
  shortLabel: string;
  tone: StatusTone;
}

/** Semantic labels and tones for all 9 PolicyLifecycleStatus values (KNW 03, KNW 06, DAT 08). */
export const LIFECYCLE_STATUS_META: Record<PolicyLifecycleStatus, LifecycleStatusMeta> = {
  effective: { label: "Đang hiệu lực", shortLabel: "Hiệu lực", tone: "ok" },
  scheduled: { label: "Đã lên lịch", shortLabel: "Hẹn hiệu lực", tone: "crit" },
  superseded: { label: "Đã thay thế", shortLabel: "Thay thế", tone: "warn" },
  withdrawn: { label: "Đã thu hồi", shortLabel: "Thu hồi", tone: "err" },
  draft: { label: "Bản nháp", shortLabel: "Nháp", tone: "neutral" },
  owner_reviewed: { label: "Chủ sở hữu đã rà soát", shortLabel: "Đã rà soát", tone: "crit" },
  approved: { label: "Đã phê duyệt", shortLabel: "Phê duyệt", tone: "crit" },
  quarantined: { label: "Đang cách ly", shortLabel: "Cách ly", tone: "err" },
  feedback_candidate: { label: "Chờ rà soát phản hồi", shortLabel: "Chờ rà soát", tone: "warn" },
};

/** Canonical mapping from PolicyLifecycleStatus to WCAG AA StatusBadge variant. */
export const LIFECYCLE_TO_BADGE_VARIANT: Record<PolicyLifecycleStatus, StatusBadgeVariant> = {
  draft: "draft",
  owner_reviewed: "owner_reviewed",
  approved: "approved",
  scheduled: "scheduled",
  effective: "effective",
  superseded: "superseded",
  withdrawn: "withdrawn",
  quarantined: "conflict",
  feedback_candidate: "hold",
};

/** Map a PolicyLifecycleStatus to its semantic StatusBadge variant. */
export function mapLifecycleToBadgeVariant(status: PolicyLifecycleStatus): StatusBadgeVariant {
  return LIFECYCLE_TO_BADGE_VARIANT[status] ?? "draft";
}

/** Vietnamese labels for the 3 core SongNhat policy families. */
export const POLICY_FAMILY_LABEL: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

/** Vietnamese display labels for policy owner and governance role identifiers. */
export const OWNER_LABEL: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản trị tri thức (Steward)",
  knowledge_steward: "Quản trị tri thức (Steward)",
  referral_handler: "Người xử lý chuyển tiếp",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
};

/** Format a policy owner or role identifier into a normalized Vietnamese label. */
export function formatOwnerLabel(owner: string): string {
  return normalizeVi(OWNER_LABEL[owner] ?? owner);
}

export interface ReferralStatusMeta {
  label: string;
  tone: StatusTone;
  variant: StatusBadgeVariant;
  priorityCue?: string;
  priorityTone?: StatusTone;
}

/** Semantic labels, badge variants, and priority cues for local referral statuses (KNW 05). */
export const REFERRAL_STATUS_META: Record<ReferralStatus, ReferralStatusMeta> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    variant: "hold",
    priorityCue: "Cần xử lý",
    priorityTone: "warn",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    variant: "owner_reviewed",
    priorityCue: "Chờ xác nhận đóng",
    priorityTone: "crit",
  },
  closed: {
    label: "Đã đóng",
    tone: "ok",
    variant: "effective",
  },
};

export type ScopeDimensionKey =
  | "company"
  | "branch"
  | "role"
  | "customer_category"
  | "product"
  | "transaction_scope";

export const SCOPE_DIMENSION_KEYS: readonly ScopeDimensionKey[] = [
  "company",
  "branch",
  "role",
  "customer_category",
  "product",
  "transaction_scope",
] as const;

/** Parse a semicolon-delimited 6-dimension scope string (supports ":" or "=" and customer_group alias). */
export function parseScope(
  scopeStr: string,
  defaults?: Partial<Record<ScopeDimensionKey, string>>,
  fallback = "unspecified"
): Record<ScopeDimensionKey, string> {
  const result = {} as Record<ScopeDimensionKey, string>;
  for (const key of SCOPE_DIMENSION_KEYS) {
    result[key] = defaults?.[key] ?? fallback;
  }
  for (const part of scopeStr.split(";")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const colonIdx = trimmed.indexOf(":");
    const eqIdx = trimmed.indexOf("=");
    const sepIdx =
      colonIdx > 0 && (eqIdx <= 0 || colonIdx < eqIdx) ? colonIdx : eqIdx;
    if (sepIdx <= 0) continue;
    let key = trimmed.slice(0, sepIdx).trim().toLowerCase();
    const val = trimmed.slice(sepIdx + 1).trim();
    if (key === "customer_group") key = "customer_category";
    if (key in result && val) {
      result[key as ScopeDimensionKey] = val;
    }
  }
  return result;
}

/** Format a 0..1 rate into a percentage string (e.g., 0.945 -> "94.5%"). */
export function formatPercent(rate: number, fractionDigits = 1): string {
  if (!Number.isFinite(rate)) return "-";
  return `${(rate * 100).toFixed(fractionDigits)}%`;
}

/** Format deduplicated unit/currency label for a critical policy parameter or threshold preset. */
export function getFieldUnit(field?: {
  unit?: string | null;
  currency?: string | null;
} | null): string {
  if (!field) return "";
  if (field.unit && field.currency && field.unit !== field.currency) {
    return `${field.unit} ${field.currency}`;
  }
  return field.unit ?? field.currency ?? "";
}

/** Trigger a client-side file download for a Blob and release the object URL immediately. */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/** Vietnamese labels for the 6 policy scope dimensions. */
export const SCOPE_DIMENSION_LABELS_VI: Record<string, string> = {
  company: "Công ty",
  branch: "Chi nhánh",
  role: "Vai trò",
  customer_category: "Nhóm KH",
  product: "Sản phẩm",
  transaction_scope: "Phạm vi GD",
};

/** Vietnamese labels for standard scope option values (internal lookup for formatScopeValueVi). */
const SCOPE_VALUE_LABELS_VI: Record<string, string> = {
  all: "Tất cả",
  unspecified: "Chưa chỉ định",
  SN: "SongNhat",
  sn: "SongNhat",
  HCM: "TP. HCM",
  hcm: "TP. HCM",
  HN: "Hà Nội",
  hn: "Hà Nội",
  DN: "Đà Nẵng",
  dn: "Đà Nẵng",
  sales: "Kinh doanh",
  technical_sales: "Kinh doanh Kỹ thuật",
  inside_sales: "Kinh doanh Nội bộ",
  service_engineer: "Kỹ sư Dịch vụ",
  crm: "Quản trị CRM",
  cskh: "Chăm sóc KH / Bảo hành",
  cs: "Chăm sóc KH",
  warranty: "Bảo hành",
  warranty_claim: "Yêu cầu bảo hành",
  manager: "Quản lý",
  B2B: "B2B",
  b2b: "B2B",
  b2b_key_account: "B2B Key Account",
  B2C: "B2C",
  b2c: "B2C",
  VIP: "VIP",
  vip: "VIP",
  oem: "OEM",
  distributor: "Nhà phân phối",
  end_user: "Khách hàng cuối",
  industrial: "Thiết bị công nghiệp",
  motor_3phase: "Động cơ 3 pha",
  mv_inverter: "Biến tần trung thế",
  servo: "Hệ thống Servo",
  plc: "Bộ điều khiển PLC",
  hmi: "Màn hình HMI",
  automation_panel: "Tủ điện Tự động hóa",
  software: "Phần mềm",
  hardware: "Phần cứng",
  service: "Dịch vụ",
  all_commercial: "Thương mại chung",
  standard_quotation: "Báo giá tiêu chuẩn",
  standard_discount: "Chiết khấu tiêu chuẩn",
  contract_conflict: "Xung đột hợp đồng",
  contact_update: "Cập nhật liên hệ CRM",
  quote: "Báo giá",
  discount: "Chiết khấu",
  data_export: "Xuất dữ liệu",
};

/** Combined lookup map for both 6-dimension scope keys and common option values. */
const SCOPE_LABELS_VI: Record<string, string> = {
  ...SCOPE_DIMENSION_LABELS_VI,
  ...SCOPE_VALUE_LABELS_VI,
};

/** Resolve a human-readable Vietnamese label for a scope key or value. */
export function formatScopeValueVi(value: string): string {
  const trimmed = value.trim();
  return SCOPE_LABELS_VI[trimmed] ?? SCOPE_LABELS_VI[trimmed.toLowerCase()] ?? trimmed;
}

// Aligned with backend/src/shared/pii_guard.py (VN mobile, landlines 024/028, email, 9/12-digit IDs).
const VN_PHONE_REGEX = /(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){8,10}(?!\d)/;
const VN_PHONE_REGEX_GLOBAL = /(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){8,10}(?!\d)/g;
const EMAIL_REGEX = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
const VN_ID_REGEX = /\b\d{9}\b|\b\d{12}\b/;

/** Detect client-side Vietnamese phone (mobile + landline), email, or 9/12-digit CCCD/CMND strings (SEC 02). */
export function detectSuspectedPii(text: string): string[] {
  const normalized = normalizeVi(text);
  const hits: string[] = [];
  let remaining = normalized;
  if (VN_PHONE_REGEX.test(remaining)) {
    hits.push("SĐT");
    remaining = remaining.replace(VN_PHONE_REGEX_GLOBAL, " ");
  }
  if (EMAIL_REGEX.test(remaining)) hits.push("Email");
  if (VN_ID_REGEX.test(remaining)) hits.push("CCCD/MST");
  return hits;
}

/** Build a concise plain-text internal summary from a verified AnswerPackage (no customer export). */
export function buildInternalCopyText(pkg: AnswerPackage): string {
  if (pkg.status === "stale") return "";
  const lines: string[] = [
    "[TÓM TẮT NỘI BỘ CKPA]",
    `Mã ca: ${pkg.task_id}`,
    `Ngày hiệu lực áp dụng: ${formatVnDate(pkg.governing_date)} (VN)`,
    `Câu hỏi: ${normalizeVi(pkg.original_question)}`,
    "",
    "Hướng dẫn:",
    normalizeVi(pkg.guidance_text),
  ];

  if (pkg.critical_fields.length > 0) {
    lines.push("", "Thông số trọng yếu:");
    for (const cf of pkg.critical_fields) {
      const unitLabel = getFieldUnit(cf);
      const valueText = [cf.operator, cf.value, unitLabel].filter(Boolean).join(" ");
      const parts = [
        `${normalizeVi(cf.field_name)}: ${normalizeVi(valueText)}`,
        `Duyệt: ${normalizeVi(cf.approval_role)}`,
      ];
      if (cf.time_limit) {
        parts.push(`Thời hạn: ${normalizeVi(cf.time_limit)}`);
      }
      if (cf.source_clause) {
        parts.push(`Điều khoản: ${normalizeVi(cf.source_clause)}`);
      }
      lines.push(`- ${parts.join(" | ")}`);
    }
  }

  if (pkg.citations.length > 0) {
    lines.push("", "Nguồn trích dẫn:");
    pkg.citations.forEach((cit, idx) => {
      lines.push(
        `[${idx + 1}] ${normalizeVi(cit.title)} (${normalizeVi(cit.clause_ref)}, trang ${cit.page_number})`
      );
    });
  }

  const warning =
    normalizeVi(pkg.internal_use_warning).trim() ||
    "Tài liệu nội bộ SongNhat. Không gửi trực tiếp cho khách hàng; kiểm tra nguồn hiệu lực và thẩm quyền trước khi thực thi.";
  lines.push("", `Lưu ý nội bộ: ${warning}`);

  return lines.join("\n");
}
