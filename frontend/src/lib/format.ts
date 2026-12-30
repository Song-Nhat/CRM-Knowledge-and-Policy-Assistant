/**
 * Shared Vietnamese formatting, lifecycle metadata, scope labels, PII guard, and internal summary builder.
 */
import type {
  AnswerPackage,
  CriticalFieldItem,
  PilotEffortOutcome,
  PolicyFamily,
  PolicyLifecycleStatus,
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

/** Vietnamese labels for the 3 SongNhat policy families. */
export const POLICY_FAMILY_LABELS_VI: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

/** Vietnamese labels for standard owner / governance role identifiers. */
export const OWNER_ROLE_LABELS_VI: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản trị tri thức (Steward)",
  knowledge_steward: "Quản trị tri thức (Steward)",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
};

/** Resolve a human-readable Vietnamese label for a policy/referral owner role. */
export function formatOwnerRoleVi(owner: string): string {
  const key = owner.trim();
  return normalizeVi(OWNER_ROLE_LABELS_VI[owner] ?? OWNER_ROLE_LABELS_VI[key] ?? owner);
}

/** Vietnamese labels for the 4 canonical Pilot effort outcomes. */
export const EFFORT_OUTCOME_LABELS_VI: Record<PilotEffortOutcome, string> = {
  resolved: "Giải quyết được",
  needs_referral: "Cần chuyển Referral",
  manual_lookup_needed: "Phải tra tay thêm",
  unused_or_abandoned: "Chưa sử dụng",
};

/** Vietnamese labels for the 6 policy scope dimensions. */
export const SCOPE_DIMENSION_LABELS_VI: Record<string, string> = {
  company: "Công ty",
  branch: "Chi nhánh",
  role: "Vai trò",
  customer_category: "Nhóm KH",
  product: "Sản phẩm",
  transaction_scope: "Phạm vi GD",
};

/** Vietnamese labels for standard scope option values. */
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

export interface ScopePair {
  key: string;
  value: string;
  label: string;
  valueLabel: string;
}

/** Split semicolon-delimited `key=value` or `key:value` scope pairs with Vietnamese labels. */
export function parseScopePairs(scope?: string | null): ScopePair[] {
  if (!scope) return [];
  const pairs: ScopePair[] = [];
  for (const rawPart of normalizeVi(scope).split(";")) {
    const part = rawPart.trim();
    if (!part) continue;
    const eqIdx = part.indexOf("=");
    const colonIdx = part.indexOf(":");
    const sepIdx =
      eqIdx >= 0 && colonIdx >= 0 ? Math.min(eqIdx, colonIdx) : Math.max(eqIdx, colonIdx);
    if (sepIdx <= 0) continue;
    const rawKey = part.slice(0, sepIdx).trim().toLowerCase();
    const key = rawKey === "customer_group" ? "customer_category" : rawKey;
    const value = part.slice(sepIdx + 1).trim();
    if (!key || !value) continue;
    pairs.push({
      key,
      value,
      label: SCOPE_DIMENSION_LABELS_VI[key] ?? key,
      valueLabel: formatScopeValueVi(value),
    });
  }
  return pairs;
}

/** Format a deterministic critical field value with case-insensitive single-suffix deduplication. */
export function formatCriticalFieldValue(
  cf: Pick<CriticalFieldItem, "operator" | "value" | "unit" | "currency">
): string {
  const operator = normalizeVi(cf.operator ?? "").trim();
  const value = normalizeVi(cf.value ?? "").trim();
  const unit = normalizeVi(cf.unit ?? "").trim();
  const currency = normalizeVi(cf.currency ?? "").trim();

  const dedupedSuffixes: string[] = [];
  for (const candidate of [unit, currency]) {
    if (!candidate) continue;
    const lower = candidate.toLocaleLowerCase("vi-VN");
    const existingIdx = dedupedSuffixes.findIndex(
      (item) => item.toLocaleLowerCase("vi-VN") === lower
    );
    if (existingIdx >= 0) {
      if (
        candidate === candidate.toLocaleUpperCase("vi-VN") &&
        dedupedSuffixes[existingIdx] !== dedupedSuffixes[existingIdx].toLocaleUpperCase("vi-VN")
      ) {
        dedupedSuffixes[existingIdx] = candidate;
      }
      continue;
    }
    dedupedSuffixes.push(candidate);
  }

  const valueLower = value.toLocaleLowerCase("vi-VN");
  const finalSuffixes = dedupedSuffixes.filter((suffix) => {
    if (suffix === "%" && value.endsWith("%")) {
      return false;
    }
    const suffixLower = suffix.toLocaleLowerCase("vi-VN");
    return valueLower !== suffixLower && !valueLower.endsWith(` ${suffixLower}`);
  });

  return [operator, value, ...finalSuffixes].filter(Boolean).join(" ") || "—";
}

// Aligned with backend/src/shared/pii_guard.py (labeled/branch MST, VN mobile/landlines 024/028, email, 9/10/12-digit IDs).
const VN_BRANCH_OR_LABELED_MST_REGEX =
  /\b\d{10}-\d{3}\b|\b(?:mst|mã\s+số\s+thuế)[\s:#-]+\d{10}(?:-\d{3})?\b/i;
const VN_BRANCH_OR_LABELED_MST_REGEX_GLOBAL =
  /\b\d{10}-\d{3}\b|\b(?:mst|mã\s+số\s+thuế)[\s:#-]+\d{10}(?:-\d{3})?\b/gi;
const VN_PHONE_REGEX = /(?<![\d.,])(?:\+?84|0)[\s.-]?[1-9](?:[\s.-]?\d){7,9}(?!\d)/;
const VN_PHONE_REGEX_GLOBAL = /(?<![\d.,])(?:\+?84|0)[\s.-]?[1-9](?:[\s.-]?\d){7,9}(?!\d)/g;
const EMAIL_REGEX = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
// JS \b is ASCII-only, so match trailing Vietnamese currency "đ" with an explicit Latin/VN non-letter lookahead.
const VN_ID_REGEX =
  /\b\d{9}\b|\b\d{12}\b|\b(?!\d+000000\b)\d{10}\b(?!\s*(?:vnd|vnđ|đồng|đ(?![A-Za-z0-9_\u00C0-\u024F\u1E00-\u1EFF])|usd|eur|tỷ|tỉ|triệu))/i;

/** Detect client-side Vietnamese phone (mobile + landline), email, or CCCD/CMND/MST strings (SEC 02). */
export function detectSuspectedPii(text: string): string[] {
  const normalized = normalizeVi(text);
  const hits: string[] = [];
  let remaining = normalized;
  let idDetected = false;
  // Strip labeled/branch MST before phone matching so 0-prefixed MSTs stay CCCD/MST (mirrors pii_guard.py).
  if (VN_BRANCH_OR_LABELED_MST_REGEX.test(remaining)) {
    idDetected = true;
    remaining = remaining.replace(VN_BRANCH_OR_LABELED_MST_REGEX_GLOBAL, " ");
  }
  if (VN_PHONE_REGEX.test(remaining)) {
    hits.push("SĐT");
    remaining = remaining.replace(VN_PHONE_REGEX_GLOBAL, " ");
  }
  if (EMAIL_REGEX.test(remaining)) hits.push("Email");
  if (idDetected || VN_ID_REGEX.test(remaining)) hits.push("CCCD/MST");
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
      const valueText = formatCriticalFieldValue(cf);
      const parts = [
        `${normalizeVi(cf.field_name)}: ${valueText}`,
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
