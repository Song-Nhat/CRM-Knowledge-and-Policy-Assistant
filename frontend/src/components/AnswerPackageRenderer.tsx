"use client";

/**
 * AnswerPackageRenderer — 3-Layer Verified Policy Answer Workspace
 * Layer 1: Tóm tắt hướng dẫn | Layer 2: Thông số trọng yếu | Layer 3: Trích dẫn nguyên văn liên kết
 * Preserves RFP contracts: ANS 01, ANS 03, ANS 04, KNW 01, KNW 02, VN 01, VN 03.
 */

import Link from "next/link";
import { memo, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent } from "react";

import { formatApiError } from "../lib/api";
import {
  buildInternalCopyText,
  detectSuspectedPii,
  formatScopeValueVi,
  formatVnDate,
  normalizeVi,
  SCOPE_DIMENSION_LABELS_VI,
} from "../lib/format";
import styles from "../styles/Workspace.module.css";
import type {
  AnswerCitation,
  AnswerPackage,
  CriticalFieldItem,
  CustomerContextO1,
  FeedbackReason,
} from "../types/answer";
import { StatusBadge, type StatusTone } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

/** 5 exact Backend FeedbackReason values (KNW 01 / KNW 07). */
const KNW01_FLAG_OPTIONS: { value: FeedbackReason; label: string }[] = [
  { value: "missing_source", label: "Thiếu nguồn chính sách" },
  { value: "outdated_rule", label: "Quy định đã lỗi thời" },
  { value: "wrong_scope", label: "Áp dụng sai phạm vi" },
  { value: "missing_exception", label: "Thiếu trường hợp ngoại lệ" },
  { value: "rejected", label: "Nội dung chưa chính xác" },
];

const SCOPE_DIMENSION_KEYS = [
  "company",
  "branch",
  "role",
  "customer_category",
  "product",
  "transaction_scope",
] as const;

const REFERRAL_TARGET_LABELS: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản lý tri thức",
  administrator: "Quản trị viên hệ thống",
  referral_handler: "Đầu mối xử lý chuyển tuyến",
};

const MAX_CITATIONS = 8;
const MAX_CRITICAL_FIELDS = 8;
const MAX_FIELD_CHARS = 6000;

type MobileLayerTab = "guidance" | "critical" | "citations";

type DisplayStatusKey =
  | "answered"
  | "answered_with_conditions"
  | "hold_and_refer"
  | "hold"
  | "clarification_required"
  | "referred"
  | "stale"
  | "refused_out_of_scope";

const DISPLAY_STATUS_META: Record<DisplayStatusKey, { label: string; tone: StatusTone }> = {
  answered: { label: "Đã trả lời", tone: "ok" },
  answered_with_conditions: { label: "Trả lời có điều kiện", tone: "warn" },
  hold_and_refer: { label: "Tạm dừng & Chuyển xử lý", tone: "err" },
  hold: { label: "Tạm dừng", tone: "warn" },
  clarification_required: { label: "Cần làm rõ", tone: "warn" },
  referred: { label: "Đã chuyển xử lý", tone: "crit" },
  stale: { label: "Đã hết hiệu lực", tone: "err" },
  refused_out_of_scope: { label: "Từ chối ngoài phạm vi", tone: "neutral" },
};

function countWords(text: string): number {
  return normalizeVi(text).trim().split(/\s+/).filter(Boolean).length;
}

function formatReferralTarget(target?: string | null): string {
  if (!target) return "Không cần chuyển tuyến (đủ căn cứ)";
  return REFERRAL_TARGET_LABELS[target] ?? normalizeVi(target);
}

function parseScopeDimensions(pkg: AnswerPackage): Record<string, string> {
  if (pkg.scope_matched_dimensions && Object.keys(pkg.scope_matched_dimensions).length > 0) {
    return pkg.scope_matched_dimensions;
  }
  const result: Record<string, string> = {};
  for (const key of SCOPE_DIMENSION_KEYS) {
    result[key] = "unspecified";
  }
  for (const part of pkg.scope.split(";")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const sepIdx = trimmed.includes(":") ? trimmed.indexOf(":") : trimmed.indexOf("=");
    if (sepIdx <= 0) continue;
    let key = trimmed.slice(0, sepIdx).trim().toLowerCase();
    const val = trimmed.slice(sepIdx + 1).trim();
    if (key === "customer_group") key = "customer_category";
    if (key in result && val) {
      result[key] = val;
    }
  }
  return result;
}

function resolveDisplayStatus(pkg: AnswerPackage): DisplayStatusKey {
  if (pkg.status === "stale") return "stale";
  if (pkg.status === "refused_out_of_scope") return "refused_out_of_scope";
  if (pkg.status === "answered_with_conditions") return "answered_with_conditions";
  if (pkg.status === "answered") {
    const hasConditions =
      pkg.is_historical ||
      pkg.is_future_preview ||
      Boolean(pkg.uncertainty_note) ||
      pkg.missing_facts.length > 0 ||
      pkg.critical_fields.some((cf) => Boolean(cf.exception_condition));
    return hasConditions ? "answered_with_conditions" : "answered";
  }
  if (pkg.status === "hold_and_refer") return "hold_and_refer";
  if ((pkg.status === "hold" || pkg.status === "referred") && pkg.referral_target) {
    return "hold_and_refer";
  }
  return pkg.status;
}

function resolveDefaultConfidenceNote(pkg: AnswerPackage): string {
  const displayKey = resolveDisplayStatus(pkg);
  if (displayKey === "stale") {
    return "Không còn hiệu lực — nguồn chính sách đã bị thu hồi hoặc thay thế.";
  }
  if (displayKey === "refused_out_of_scope") {
    return "Ngoài phạm vi hỗ trợ — vui lòng chuyển bộ phận hoặc chủ sở hữu chuyên trách.";
  }
  if (
    displayKey === "hold" ||
    displayKey === "hold_and_refer" ||
    displayKey === "clarification_required" ||
    displayKey === "referred"
  ) {
    return "Chưa đủ căn cứ để kết luận — hệ thống tạm dừng và không suy đoán.";
  }
  if (displayKey === "answered_with_conditions") {
    return "Có điều kiện — cần đối chiếu thêm ngoại lệ hoặc thông tin bổ sung bên dưới.";
  }
  return "Cao — đã đối chiếu nguồn đang hiệu lực và thông số trọng yếu.";
}

function criticalFieldUnicodeLength(cf: CriticalFieldItem): number {
  return [
    cf.field_name,
    cf.value,
    cf.approval_role,
    cf.time_limit ?? "",
    cf.exception_condition ?? "",
    cf.source_clause,
    ...cf.required_documents,
  ]
    .join(" ")
    .length;
}

function getEmptyCitationMessage(status: AnswerPackage["status"]): string {
  if (status === "stale") {
    return "Trích dẫn đã bị ẩn vì nguồn chính sách liên quan vừa bị thu hồi hoặc hết hiệu lực.";
  }
  if (status === "refused_out_of_scope") {
    return "Không áp dụng trích dẫn do câu hỏi nằm ngoài phạm vi hỗ trợ của hệ thống.";
  }
  if (status === "hold" || status === "hold_and_refer" || status === "clarification_required") {
    return "Không tìm thấy đoạn chính sách hiệu lực phù hợp cho phạm vi và ngày áp dụng đã chọn.";
  }
  return "Chưa có trích dẫn được xác minh cho câu trả lời này.";
}

// ---------------------------------------------------------------------------
// Option O1 Compact Strip
// ---------------------------------------------------------------------------
function O1CompactStrip({
  o1Enabled,
  o1Record,
}: {
  o1Enabled: boolean;
  o1Record?: CustomerContextO1 | null;
}) {
  if (!o1Enabled) {
    return (
      <div
        data-testid="o1-panel-locked"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 8,
          padding: "7px 10px",
          borderRadius: "var(--radius-sm)",
          border: "1px dashed var(--border-strong)",
          background: "var(--bg-canvas)",
          fontSize: 12,
          color: "var(--text-secondary)",
        }}
      >
        <span>
          <strong>Hồ sơ khách hàng (O1):</strong> Không đính kèm bản ghi CRM
        </span>
        <span className="ckpa-chip">Phạm vi chuẩn</span>
      </div>
    );
  }

  return (
    <div
      data-testid="o1-panel-active"
      style={{
        display: "grid",
        gap: 6,
        padding: "8px 10px",
        borderRadius: "var(--radius-sm)",
        border: "1px solid var(--ok-border)",
        background: "var(--ok-bg)",
        fontSize: 12,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
        <strong style={{ color: "var(--ok-fg)" }}>Hồ sơ khách hàng (O1 · 1/1)</strong>
        <StatusBadge tone="ok" label="Đang đính kèm" dot={false} />
      </div>
      {!o1Record ? (
        <span style={{ color: "var(--text-secondary)" }}>
          Đã bật chế độ hồ sơ khách hàng nhưng chưa đính kèm bản ghi cụ thể.
        </span>
      ) : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          <span className="ckpa-chip mono">ID: {o1Record.customer_id}</span>
          <span className="ckpa-chip">Hạng: {normalizeVi(o1Record.customer_tier)}</span>
          <span className="ckpa-chip">
            Ngành: {o1Record.industry_code ? normalizeVi(o1Record.industry_code) : "—"}
          </span>
          <span className="ckpa-chip">
            Chi nhánh: {o1Record.assigned_branch ? formatScopeValueVi(o1Record.assigned_branch) : "—"}
          </span>
          <span className="ckpa-chip">
            Pháp nhân: {o1Record.assigned_company ? formatScopeValueVi(o1Record.assigned_company) : "—"}
          </span>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Layer 1: Tóm tắt hướng dẫn
// ---------------------------------------------------------------------------
function Layer1GuidanceSummary({
  pkg,
  o1Enabled,
  hiddenOnMobile,
}: {
  pkg: AnswerPackage;
  o1Enabled: boolean;
  hiddenOnMobile: boolean;
}) {
  const { showToast } = useToast();
  const [copying, setCopying] = useState(false);

  const displayKey = resolveDisplayStatus(pkg);
  const statusMeta = DISPLAY_STATUS_META[displayKey];
  const dims = parseScopeDimensions(pkg);
  const normalizedGuidance = normalizeVi(pkg.guidance_text);
  const wordCount =
    pkg.guidance_word_count != null && pkg.guidance_word_count > 0
      ? pkg.guidance_word_count
      : countWords(normalizedGuidance);
  const isPositiveAnswer =
    pkg.status === "answered" || pkg.status === "answered_with_conditions";
  const inRecommendedRange = wordCount >= 100 && wordCount <= 250;
  const confidenceText = pkg.uncertainty_note
    ? normalizeVi(pkg.uncertainty_note)
    : resolveDefaultConfidenceNote(pkg);
  const isHoldState = pkg.status === "hold" || pkg.status === "hold_and_refer";
  const isStale = pkg.status === "stale";

  async function handleCopyInternalSummary() {
    if (copying || isStale) return;
    const text = buildInternalCopyText(pkg);
    if (!text) return;
    setCopying(true);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Trình duyệt không hỗ trợ sao chép nhanh.");
      }
      await navigator.clipboard.writeText(text);
      showToast({
        message: "Đã sao chép bản tóm tắt tham khảo nội bộ.",
        tone: "success",
      });
    } catch {
      showToast({
        message: "Không thể sao chép tự động. Vui lòng chọn và sao chép thủ công.",
        tone: "error",
      });
    } finally {
      setCopying(false);
    }
  }

  return (
    <section
      id="mobile-panel-guidance"
      role="tabpanel"
      aria-label="Lớp 1: Tóm tắt hướng dẫn"
      className={["ckpa-card", hiddenOnMobile ? styles.hiddenOnMobile : ""].filter(Boolean).join(" ")}
      style={{ display: "grid", gap: 12 }}
    >
      {/* Header row */}
      <div className={styles.panelHeader}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <h2 className={styles.panelTitle}>Tóm tắt hướng dẫn</h2>
          <StatusBadge
            tone={statusMeta.tone}
            label={statusMeta.label}
            data-testid="answer-status-badge"
          />
        </div>

        {!isStale && (
          <button
            type="button"
            data-testid="copy-internal-summary"
            onClick={() => void handleCopyInternalSummary()}
            disabled={copying}
            className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
            </svg>
            {copying ? "Đang sao chép..." : "Sao chép tham khảo nội bộ"}
          </button>
        )}
      </div>

      {/* Compact metadata chips */}
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6, fontSize: 12 }}>
        <span className="ckpa-chip mono">
          Ngày áp dụng: {formatVnDate(pkg.governing_date)} (VN)
        </span>
        <span className="ckpa-chip mono">Mã ca: {pkg.task_id}</span>
        <span className="ckpa-chip mono">Mã KQ: {pkg.answer_id}</span>
        {pkg.is_historical && <StatusBadge tone="crit" label="Tra cứu lịch sử" dot={false} />}
        {pkg.is_future_preview && <StatusBadge tone="warn" label="Xem trước hiệu lực" dot={false} />}
        {pkg.snapshot_age_hours != null && (
          <StatusBadge
            tone={pkg.snapshot_age_hours > 25 ? "err" : "ok"}
            label={`Dữ liệu ${pkg.snapshot_age_hours} giờ trước${pkg.snapshot_age_hours > 25 ? " (>25h)" : ""}`}
            dot={false}
          />
        )}
      </div>

      {/* Compact O1 context strip */}
      <O1CompactStrip o1Enabled={o1Enabled} o1Record={pkg.o1_record} />

      {/* Prominent Stale / Hold / PII alert banners */}
      {pkg.status === "stale" && (
        <div role="alert" style={ALERT_STYLE("danger")}>
          <strong>Hết hiệu lực:</strong> Nguồn chính sách liên quan đã thay đổi hoặc bị thu hồi.
          Không sử dụng hướng dẫn cũ; vui lòng tra cứu lại để cập nhật phiên bản mới nhất.
          {pkg.hold_reason ? ` (${normalizeVi(pkg.hold_reason)})` : ""}
        </div>
      )}

      {isHoldState && (
        <div role="alert" style={ALERT_STYLE(pkg.status === "hold_and_refer" ? "danger" : "warning")}>
          <strong>Tạm dừng kết luận:</strong>{" "}
          {pkg.hold_reason
            ? normalizeVi(pkg.hold_reason)
            : "Chưa đủ căn cứ chính sách hiệu lực cho phạm vi này. Vui lòng bổ sung thông tin hoặc chuyển xử lý nội bộ."}
        </div>
      )}

      {pkg.pii_warning && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          <strong>Lưu ý bảo mật dữ liệu:</strong> {normalizeVi(pkg.pii_warning)}
        </div>
      )}

      {/* Normalized NFC Original Question */}
      <blockquote
        style={{
          margin: 0,
          padding: "8px 12px",
          borderLeft: "3px solid var(--brand-primary)",
          background: "var(--bg-canvas)",
          color: "var(--text-primary)",
          fontSize: 13.5,
          fontWeight: 500,
          borderRadius: "0 var(--radius-sm) var(--radius-sm) 0",
        }}
      >
        {normalizeVi(pkg.original_question)}
      </blockquote>

      {/* Vietnamese 6-dimension scope tags */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }} aria-label="Phạm vi áp dụng 6 chiều">
        {SCOPE_DIMENSION_KEYS.map((key) => {
          const rawVal = dims[key] ?? "unspecified";
          const isMatched = rawVal !== "unspecified";
          const dimLabel = SCOPE_DIMENSION_LABELS_VI[key] ?? key;
          const valLabel = formatScopeValueVi(rawVal);
          return (
            <span
              key={key}
              className="ckpa-chip"
              style={{
                background: isMatched ? "var(--bg-subtle)" : "var(--err-bg)",
                borderColor: isMatched ? "var(--border-subtle)" : "var(--err-border)",
                color: isMatched ? "var(--text-secondary)" : "var(--err-fg)",
                fontSize: 12,
              }}
            >
              <span style={{ color: "var(--text-muted)" }}>{dimLabel}:</span>
              <strong style={{ color: isMatched ? "var(--text-primary)" : "var(--err-fg)" }}>
                {valLabel}
              </strong>
            </span>
          );
        })}
      </div>

      {/* Guidance text */}
      <div style={{ display: "grid", gap: 6 }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-secondary)" }}>
            Hướng dẫn thực hiện
          </span>
          {pkg.status !== "hold" &&
            pkg.status !== "hold_and_refer" &&
            pkg.status !== "stale" &&
            pkg.status !== "refused_out_of_scope" && (
            <span
              data-testid="guidance-word-count"
              className="ckpa-chip mono"
              style={{
                fontSize: 11.5,
                color:
                  inRecommendedRange || !isPositiveAnswer
                    ? "var(--text-secondary)"
                    : "var(--warn-fg)",
                background:
                  inRecommendedRange || !isPositiveAnswer ? "var(--bg-subtle)" : "var(--warn-bg)",
                borderColor:
                  inRecommendedRange || !isPositiveAnswer
                    ? "var(--border-subtle)"
                    : "var(--warn-border)",
              }}
            >
              {wordCount} từ
              {isPositiveAnswer ? " · chuẩn 100–250" : ""}
            </span>
          )}
        </div>

        <div
          data-testid="ai-guidance-box"
          style={{
            background: isPositiveAnswer ? "var(--ok-bg)" : "var(--warn-bg)",
            border: `1px solid ${isPositiveAnswer ? "var(--ok-border)" : "var(--warn-border)"}`,
            borderRadius: "var(--radius-sm)",
            padding: "12px 14px",
            lineHeight: 1.65,
            whiteSpace: "pre-wrap",
            fontSize: 13.5,
            color: "var(--text-primary)",
          }}
        >
          {normalizedGuidance.trim()
            ? normalizedGuidance
            : pkg.hold_reason
              ? `Hệ thống tạm dừng kết luận tự động (${normalizeVi(pkg.hold_reason)}). Vui lòng tra cứu trực tiếp tại Kho nguồn hoặc chuyển Chủ sở hữu chính sách.`
              : "Chưa có hướng dẫn tự động từ kho chính sách hiệu lực cho yêu cầu này. Vui lòng đối chiếu Kho nguồn hoặc tạo phiếu chuyển xử lý."}
        </div>
      </div>

      {/* Inline confidence, referral route & missing facts */}
      <div
        style={{
          display: "grid",
          gap: 8,
          paddingTop: 8,
          borderTop: "1px solid var(--border-subtle)",
          fontSize: 12.5,
        }}
      >
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            gap: 8,
          }}
        >
          <div
            data-testid="confidence-note"
            style={{
              padding: "8px 10px",
              borderRadius: "var(--radius-sm)",
              background: "var(--bg-canvas)",
              border: "1px solid var(--border-subtle)",
              color: "var(--text-secondary)",
            }}
          >
            <strong style={{ color: "var(--text-primary)" }}>Độ tin cậy:</strong> {confidenceText}
          </div>

          <div
            style={{
              padding: "8px 10px",
              borderRadius: "var(--radius-sm)",
              background: "var(--info-bg)",
              border: "1px solid var(--info-border)",
              color: "var(--info-fg)",
            }}
          >
            <strong>Tuyến chuyển xử lý:</strong>{" "}
            <span style={{ fontWeight: 600 }}>{formatReferralTarget(pkg.referral_target)}</span>
          </div>
        </div>

        {pkg.missing_facts.length > 0 && (
          <div style={ALERT_STYLE("warning")}>
            <strong>Thông tin cần bổ sung:</strong>
            <ul style={{ paddingLeft: 18, margin: "4px 0 0", display: "grid", gap: 2 }}>
              {pkg.missing_facts.map((fact, idx) => (
                <li key={idx}>{normalizeVi(fact)}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Layer 2: Thông số trọng yếu (Deterministic Critical Fields — ONLY <table> on /chat)
// ---------------------------------------------------------------------------
function CriticalFieldRow({ cf }: { cf: CriticalFieldItem }) {
  const charCount = criticalFieldUnicodeLength(cf);
  const exceedsLimit = charCount > MAX_FIELD_CHARS;
  const valueParts = [cf.operator, cf.value, cf.unit ?? "", cf.currency ?? ""]
    .map((part) => normalizeVi(part).trim())
    .filter(Boolean)
    .join(" ");

  return (
    <tr>
      <td>
        <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
          {normalizeVi(cf.field_name)}
        </div>
        <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
          {cf.field_type} · {cf.field_id}
        </div>
        {exceedsLimit && (
          <div style={{ fontSize: 11, color: "var(--err-fg)", fontWeight: 700, marginTop: 2 }}>
            Vượt giới hạn {MAX_FIELD_CHARS} ký tự ({charCount})
          </div>
        )}
      </td>
      <td className="mono" style={{ fontWeight: 600, whiteSpace: "nowrap", color: "var(--crit-fg)" }}>
        {valueParts || "—"}
      </td>
      <td>{normalizeVi(cf.approval_role)}</td>
      <td className="mono" style={{ whiteSpace: "nowrap" }}>
        {cf.time_limit ? normalizeVi(cf.time_limit) : "—"}
      </td>
      <td>
        {cf.exception_condition ? (
          <span style={{ color: "var(--warn-fg)", fontWeight: 500 }}>
            {normalizeVi(cf.exception_condition)}
          </span>
        ) : (
          "—"
        )}
      </td>
      <td>
        {cf.required_documents.length > 0
          ? cf.required_documents.map((doc) => normalizeVi(doc)).join(", ")
          : "—"}
      </td>
      <td className="mono" style={{ fontSize: 12, whiteSpace: "nowrap" }}>
        {normalizeVi(cf.source_clause)}
      </td>
    </tr>
  );
}

function Layer2CriticalFields({
  fields,
  capWarning,
  isStale,
  hiddenOnMobile,
}: {
  fields: CriticalFieldItem[];
  capWarning?: string | null;
  isStale: boolean;
  hiddenOnMobile: boolean;
}) {
  const safeFields = isStale ? [] : fields;
  const shown = safeFields.slice(0, MAX_CRITICAL_FIELDS);
  const overflow = safeFields.length > MAX_CRITICAL_FIELDS;

  return (
    <section
      id="mobile-panel-critical"
      role="tabpanel"
      aria-label="Lớp 2: Thông số trọng yếu"
      className={["ckpa-card", hiddenOnMobile ? styles.hiddenOnMobile : ""].filter(Boolean).join(" ")}
      style={{
        display: "grid",
        gap: 12,
        borderLeft: "4px solid var(--brand-accent)",
      }}
    >
      <div className={styles.panelHeader}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <h2 className={styles.panelTitle}>Thông số trọng yếu</h2>
          <StatusBadge tone="crit" label="Dữ liệu chuẩn hóa (không qua AI)" />
        </div>
        <span className="ckpa-chip mono" style={{ fontSize: 11.5 }}>
          {shown.length}/{MAX_CRITICAL_FIELDS} thông số
        </span>
      </div>

      {!isStale && (capWarning || overflow) && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          {capWarning
            ? normalizeVi(capWarning)
            : `Số thông số (${safeFields.length}) vượt giới hạn hiển thị ${MAX_CRITICAL_FIELDS}.`}
        </div>
      )}

      {shown.length === 0 ? (
        <p style={{ color: "var(--text-muted)", margin: 0, fontSize: 13 }}>
          {isStale
            ? "Thông số trọng yếu đã được gỡ bỏ vì nguồn chính sách liên quan đã hết hiệu lực hoặc bị thu hồi."
            : "Không có thông số hoặc ngưỡng phê duyệt chuẩn hóa áp dụng cho câu hỏi này."}
        </p>
      ) : (
        <div className="ckpa-table-wrap">
          <table className="ckpa-table" aria-label="Bảng thông số trọng yếu chuẩn hóa">
            <thead>
              <tr>
                <th scope="col">Thông số</th>
                <th scope="col">Ngưỡng · Giá trị</th>
                <th scope="col">Thẩm quyền duyệt</th>
                <th scope="col">Thời hạn</th>
                <th scope="col">Ngoại lệ</th>
                <th scope="col">Hồ sơ yêu cầu</th>
                <th scope="col">Điều khoản</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((cf) => (
                <CriticalFieldRow key={cf.field_id} cf={cf} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Layer 3: Trích dẫn nguyên văn liên kết
// ---------------------------------------------------------------------------
const CitationCard = memo(function CitationCard({
  cit,
  index,
  isHistorical,
  onOpenEvidence,
}: {
  cit: AnswerCitation;
  index: number;
  isHistorical?: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
}) {
  const viewerHref = `/evidence?passage_id=${encodeURIComponent(cit.passage_id)}${
    isHistorical ? "&allow_historical=true" : ""
  }`;

  return (
    <article
      style={{
        border: "1px solid var(--border-subtle)",
        borderRadius: "var(--radius-sm)",
        padding: "12px 14px",
        background: "var(--bg-canvas)",
        display: "grid",
        gap: 8,
        fontSize: 12.5,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          gap: 10,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "baseline", gap: 6, minWidth: 0 }}>
          <span className="mono" style={{ fontSize: 11.5, fontWeight: 700, color: "var(--brand-accent)" }}>
            [{index + 1}]
          </span>
          <strong style={{ fontSize: 13.5, color: "var(--text-primary)", lineHeight: 1.4 }}>
            {normalizeVi(cit.title)}
          </strong>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexShrink: 0 }}>
          {onOpenEvidence && (
            <button
              type="button"
              className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              data-testid="open-evidence-drawer"
              onClick={() => onOpenEvidence(cit.passage_id, cit.quoted_text)}
            >
              Xem chứng cứ
            </button>
          )}
          <Link
            href={viewerHref}
            style={{ color: "var(--brand-accent)", fontWeight: 600, fontSize: 12.5 }}
          >
            Mở toàn trang →
          </Link>
        </div>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
        <span className="ckpa-chip mono">{cit.document_id}</span>
        <span className="ckpa-chip mono">v:{cit.document_version_id}</span>
        <span className="ckpa-chip mono">
          {normalizeVi(cit.clause_ref)} · tr.{cit.page_number}
        </span>
        <span className="ckpa-chip">
          Hiệu lực: {cit.effective_date ? formatVnDate(cit.effective_date) : "Theo ngày áp dụng"}
        </span>
        <span className="ckpa-chip">
          Chủ sở hữu: {cit.owner ? normalizeVi(cit.owner) : "Chủ sở hữu chính sách"}
        </span>
      </div>

      {cit.quoted_text && (
        <blockquote
          style={{
            margin: 0,
            padding: "8px 12px",
            borderLeft: "3px solid var(--brand-accent)",
            background: "var(--brand-accent-soft)",
            borderRadius: "0 var(--radius-xs) var(--radius-xs) 0",
            fontStyle: "italic",
            fontSize: 13,
            lineHeight: 1.55,
            color: "var(--text-primary)",
            whiteSpace: "pre-wrap",
          }}
        >
          {normalizeVi(cit.quoted_text)}
        </blockquote>
      )}
    </article>
  );
});

function Layer3Citations({
  citations,
  verbatimQuotes,
  status,
  isHistorical,
  onOpenEvidence,
  hiddenOnMobile,
}: {
  citations: AnswerCitation[];
  verbatimQuotes: string[];
  status: AnswerPackage["status"];
  isHistorical: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
  hiddenOnMobile: boolean;
}) {
  const isStale = status === "stale";
  const safeCitations = isStale ? [] : citations;
  const shown = safeCitations.slice(0, MAX_CITATIONS);
  const overflow = safeCitations.length > MAX_CITATIONS;

  const citationQuoteSet = new Set(
    shown.map((cit) => normalizeVi(cit.quoted_text).trim()).filter(Boolean)
  );
  const extraQuotes = isStale
    ? []
    : verbatimQuotes
        .map((q) => normalizeVi(q))
        .filter((q) => q.trim().length > 0 && !citationQuoteSet.has(q.trim()));

  return (
    <section
      id="mobile-panel-citations"
      role="tabpanel"
      aria-label="Lớp 3: Trích dẫn nguyên văn liên kết"
      className={["ckpa-card", hiddenOnMobile ? styles.hiddenOnMobile : ""].filter(Boolean).join(" ")}
      style={{ display: "grid", gap: 12 }}
    >
      <div className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>Trích dẫn nguyên văn liên kết</h2>
        <span className="ckpa-chip mono" style={{ fontSize: 11.5 }}>
          {shown.length}/{MAX_CITATIONS} nguồn
        </span>
      </div>

      {overflow && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          Có {citations.length} đoạn liên quan; chỉ hiển thị {MAX_CITATIONS} đoạn ưu tiên cao nhất.
        </div>
      )}

      {shown.length === 0 ? (
        <p data-testid="no-citations-notice" style={{ color: "var(--text-muted)", margin: 0, fontSize: 13 }}>
          {getEmptyCitationMessage(status)}
        </p>
      ) : (
        <div style={{ display: "grid", gap: 10 }}>
          {shown.map((cit, idx) => (
            <CitationCard
              key={`${cit.passage_id}-${cit.document_version_id}`}
              cit={cit}
              index={idx}
              isHistorical={isHistorical}
              onOpenEvidence={onOpenEvidence}
            />
          ))}
        </div>
      )}

      {extraQuotes.length > 0 && (
        <div
          data-testid="verbatim-quotes-box"
          style={{
            display: "grid",
            gap: 6,
            paddingTop: shown.length > 0 ? 10 : 0,
            borderTop: shown.length > 0 ? "1px solid var(--border-subtle)" : "none",
          }}
        >
          <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>
            Đoạn trích nguyên văn bổ sung (không chỉnh sửa câu chữ)
          </span>
          {extraQuotes.map((quote, idx) => (
            <blockquote
              key={idx}
              style={{
                margin: 0,
                padding: "8px 12px",
                borderLeft: "3px solid var(--border-strong)",
                background: "var(--bg-canvas)",
                color: "var(--text-secondary)",
                fontSize: 12.5,
                fontStyle: "italic",
                whiteSpace: "pre-wrap",
              }}
            >
              {quote}
            </blockquote>
          ))}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// KNW 01 Flag Panel & Inline Referral Bar
// ---------------------------------------------------------------------------
function ActionFooterBar({
  pkg,
  onFlag,
  onReferral,
  referralSubmitting,
}: {
  pkg: AnswerPackage;
  onFlag: (reason: FeedbackReason, comment: string) => Promise<void>;
  onReferral?: () => Promise<void>;
  referralSubmitting?: boolean;
}) {
  const [flagOpen, setFlagOpen] = useState(false);
  const [reason, setReason] = useState<FeedbackReason>("missing_exception");
  const [comment, setComment] = useState("");
  const [sendingFlag, setSendingFlag] = useState(false);
  const [flagError, setFlagError] = useState<string | null>(null);
  const [localReferralBusy, setLocalReferralBusy] = useState(false);

  const flagBusyRef = useRef(false);
  const referralBusyRef = useRef(false);

  // Reset inline panel cleanly when switching to a new answer package.
  useEffect(() => {
    setFlagOpen(false);
    setComment("");
    setFlagError(null);
  }, [pkg.answer_id]);

  // Close KNW 01 flag panel on Escape when open (yield to top-most modal dialog first).
  useEffect(() => {
    if (!flagOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || flagBusyRef.current) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      event.preventDefault();
      setFlagOpen(false);
      setFlagError(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [flagOpen]);

  async function handleSubmitFlag() {
    if (flagBusyRef.current) return;
    const trimmed = comment.trim();
    if (trimmed.length < 3) {
      setFlagError("Vui lòng mô tả ngắn gọn ít nhất 3 ký tự.");
      return;
    }
    flagBusyRef.current = true;
    setSendingFlag(true);
    setFlagError(null);
    try {
      await onFlag(reason, trimmed);
      setComment("");
      setFlagOpen(false);
    } catch (err) {
      setFlagError(formatApiError(err, "Không thể gửi phản hồi. Vui lòng thử lại."));
    } finally {
      flagBusyRef.current = false;
      setSendingFlag(false);
    }
  }

  async function handleReferralClick() {
    if (!onReferral || referralSubmitting || referralBusyRef.current) return;
    referralBusyRef.current = true;
    setLocalReferralBusy(true);
    try {
      await onReferral();
    } finally {
      referralBusyRef.current = false;
      setLocalReferralBusy(false);
    }
  }

  const isReferralBusy = Boolean(referralSubmitting) || localReferralBusy;
  const flagPiiHits = comment.trim() ? detectSuspectedPii(comment) : [];

  return (
    <section
      aria-label="Phản hồi và chuyển xử lý nội bộ"
      className="ckpa-card"
      style={{ display: "grid", gap: 10 }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 10,
        }}
      >
        <div style={{ display: "grid", gap: 2 }}>
          <strong style={{ fontSize: 13, color: "var(--text-primary)" }}>
            Cần bổ sung ngoại lệ hoặc chuyển đầu mối xử lý?
          </strong>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Gửi góp ý tới Quản lý tri thức hoặc tạo phiếu chuyển tuyến ngay từ ca này.
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <button
            type="button"
            data-testid="knw01-flag-button"
            aria-expanded={flagOpen}
            onClick={() => {
              setFlagOpen((prev) => !prev);
              setFlagError(null);
            }}
            className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
            style={{ color: "var(--err-fg)", borderColor: "var(--err-border)" }}
          >
            {flagOpen ? "Đóng báo lỗi (Esc)" : "Báo lỗi nội dung"}
          </button>

          {onReferral && (
            <button
              type="button"
              data-testid="inline-referral-button"
              onClick={() => void handleReferralClick()}
              disabled={isReferralBusy}
              className="ckpa-btn ckpa-btn-primary ckpa-btn-sm"
            >
              {isReferralBusy
                ? "Đang tạo phiếu..."
                : `Chuyển ${formatReferralTarget(pkg.referral_target ?? "policy_owner")}`}
            </button>
          )}
        </div>
      </div>

      {flagOpen && (
        <div
          style={{
            display: "grid",
            gap: 10,
            paddingTop: 10,
            borderTop: "1px solid var(--border-subtle)",
          }}
        >
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
              gap: 10,
            }}
          >
            <label style={FIELD_LABEL_STYLE}>
              <span>Lý do phản hồi</span>
              <select
                className="ckpa-select"
                value={reason}
                disabled={sendingFlag}
                onChange={(e) => setReason(e.target.value as FeedbackReason)}
              >
                {KNW01_FLAG_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label style={FIELD_LABEL_STYLE}>
              <span>Mô tả chi tiết (tối thiểu 3 ký tự)</span>
              <textarea
                className="ckpa-textarea"
                rows={2}
                placeholder="Ví dụ: Điều khoản 3.2 về ngoại lệ khách hàng VIP chưa được liệt kê..."
                value={comment}
                disabled={sendingFlag}
                onChange={(e) => setComment(e.target.value)}
                maxLength={2000}
              />
            </label>
          </div>

          {flagPiiHits.length > 0 && (
            <div role="alert" data-testid="flag-pii-warning" style={ALERT_STYLE("warning")}>
              <strong>Lưu ý bảo mật dữ liệu (SEC 02):</strong> Phát hiện thông tin nhạy cảm (
              {flagPiiHits.join(", ")}) trong nội dung phản hồi. Vui lòng ẩn danh SĐT, email hoặc
              CCCD/MST trước khi gửi.
            </div>
          )}

          {flagError && (
            <div role="alert" style={ALERT_STYLE("danger")}>
              {flagError}
            </div>
          )}

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button
              type="button"
              onClick={() => void handleSubmitFlag()}
              disabled={sendingFlag || comment.trim().length < 3}
              className="ckpa-btn ckpa-btn-danger ckpa-btn-sm"
            >
              {sendingFlag ? "Đang gửi..." : "Gửi phản hồi"}
            </button>
            <button
              type="button"
              disabled={sendingFlag}
              onClick={() => {
                setFlagOpen(false);
                setFlagError(null);
              }}
              className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
            >
              Hủy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Main Component: AnswerPackageRenderer
// ---------------------------------------------------------------------------
export interface AnswerPackageRendererProps {
  pkg: AnswerPackage;
  onKNW01Flag: (reason: FeedbackReason, comment: string) => Promise<void>;
  onReferral?: () => Promise<void>;
  referralSubmitting?: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
  /** Override to force-display O1 state; defaults to pkg.o1_enabled */
  showO1?: boolean;
}

const AnswerPackageRenderer = memo(function AnswerPackageRenderer({
  pkg,
  onKNW01Flag,
  onReferral,
  referralSubmitting = false,
  onOpenEvidence,
  showO1,
}: AnswerPackageRendererProps) {
  const [mobileTab, setMobileTab] = useState<MobileLayerTab>("guidance");
  const mobileTabRefs = useRef<Partial<Record<MobileLayerTab, HTMLButtonElement | null>>>({});
  const o1Enabled = showO1 ?? Boolean(pkg.o1_enabled || pkg.o1_record);
  const mobileTabs: readonly { key: MobileLayerTab; label: string }[] = [
    { key: "guidance", label: "Hướng dẫn" },
    { key: "critical", label: "Thông số trọng yếu" },
    { key: "citations", label: "Trích dẫn" },
  ];

  function handleMobileTabKeyDown(
    event: ReactKeyboardEvent<HTMLButtonElement>,
    currentKey: MobileLayerTab
  ) {
    const idx = mobileTabs.findIndex((t) => t.key === currentKey);
    if (idx === -1) return;
    let nextIdx: number | null = null;
    if (event.key === "ArrowRight") nextIdx = (idx + 1) % mobileTabs.length;
    else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + mobileTabs.length) % mobileTabs.length;
    else if (event.key === "Home") nextIdx = 0;
    else if (event.key === "End") nextIdx = mobileTabs.length - 1;
    if (nextIdx !== null) {
      event.preventDefault();
      const nextKey = mobileTabs[nextIdx].key;
      setMobileTab(nextKey);
      mobileTabRefs.current[nextKey]?.focus();
    }
  }

  useEffect(() => {
    setMobileTab("guidance");
  }, [pkg.answer_id]);

  return (
    <article aria-label="Chi tiết câu trả lời" style={{ display: "grid", gap: 14, minWidth: 0 }}>
      {/* Mobile (<768px) quick sub-tabs across the 3 layers */}
      <div className={styles.mobileSubTabs} role="tablist" aria-label="Chuyển lớp kết quả">
        {mobileTabs.map((tab) => {
          const selected = mobileTab === tab.key;
          return (
            <button
              key={tab.key}
              id={`mobile-tab-${tab.key}`}
              ref={(el) => {
                mobileTabRefs.current[tab.key] = el;
              }}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`mobile-panel-${tab.key}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setMobileTab(tab.key)}
              onKeyDown={(e) => handleMobileTabKeyDown(e, tab.key)}
              className={[
                styles.mobileSubTab,
                selected ? styles.mobileSubTabActive : "",
              ]
                .filter(Boolean)
                .join(" ")}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Layer 1: Tóm tắt hướng dẫn */}
      <Layer1GuidanceSummary
        pkg={pkg}
        o1Enabled={o1Enabled}
        hiddenOnMobile={mobileTab !== "guidance"}
      />

      {/* Layer 2: Thông số trọng yếu */}
      <Layer2CriticalFields
        fields={pkg.status === "stale" ? [] : pkg.critical_fields}
        capWarning={pkg.status === "stale" ? null : pkg.critical_field_cap_warning}
        isStale={pkg.status === "stale"}
        hiddenOnMobile={mobileTab !== "critical"}
      />

      {/* Layer 3: Trích dẫn nguyên văn liên kết */}
      <Layer3Citations
        citations={pkg.citations}
        verbatimQuotes={pkg.verbatim_quotes}
        status={pkg.status}
        isHistorical={pkg.is_historical}
        onOpenEvidence={onOpenEvidence}
        hiddenOnMobile={mobileTab !== "citations"}
      />

      {/* Compact KNW 01 feedback & Referral bar */}
      <ActionFooterBar
        pkg={pkg}
        onFlag={onKNW01Flag}
        onReferral={onReferral}
        referralSubmitting={referralSubmitting}
      />

      {/* Mandatory Internal-Use Disclaimer (KNW 02) — backend warning preserved verbatim */}
      <footer
        role="note"
        aria-label="Lưu ý sử dụng nội bộ"
        style={{
          padding: "9px 12px",
          background: "var(--warn-bg)",
          border: "1px solid var(--warn-border)",
          borderRadius: "var(--radius-sm)",
          fontSize: 12,
          color: "var(--warn-fg)",
        }}
      >
        <strong>Lưu ý sử dụng nội bộ:</strong> {normalizeVi(pkg.internal_use_warning)}
      </footer>
    </article>
  );
});

export default AnswerPackageRenderer;

// ---------------------------------------------------------------------------
// Style helpers
// ---------------------------------------------------------------------------
const FIELD_LABEL_STYLE: CSSProperties = {
  display: "grid",
  gap: 4,
  fontSize: 12,
  fontWeight: 600,
  color: "var(--text-secondary)",
};

function ALERT_STYLE(type: "warning" | "danger"): CSSProperties {
  const palette =
    type === "danger"
      ? { bg: "var(--err-bg)", border: "var(--err-border)", color: "var(--err-fg)" }
      : { bg: "var(--warn-bg)", border: "var(--warn-border)", color: "var(--warn-fg)" };
  return {
    padding: "9px 12px",
    background: palette.bg,
    border: `1px solid ${palette.border}`,
    borderRadius: "var(--radius-sm)",
    color: palette.color,
    fontSize: 12.5,
    lineHeight: 1.5,
  };
}
