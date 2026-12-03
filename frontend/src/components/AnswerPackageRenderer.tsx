"use client";

/**
 * CKPA-91 · G2-AC01 · feat/CKPA-91-answer-pkg-o1-flag-fields
 * AnswerPackageRenderer — 7 phần Answer Package & Deterministic Critical Fields
 * RFP: ANS 01, ANS 03, ANS 04, KNW 01, KNW 02, Mục 2, VN 01, VN 03
 */

import Link from "next/link";
import { useState } from "react";

import type {
  AnswerCitation,
  AnswerPackage,
  CriticalFieldItem,
  CustomerContextO1,
  FeedbackReason,
} from "../types/answer";

/** 5 exact Backend FeedbackReason values (KNW 01 / KNW 07). */
const KNW01_FLAG_OPTIONS: { value: FeedbackReason; label: string }[] = [
  { value: "missing_source", label: "Thiếu nguồn (missing_source)" },
  { value: "outdated_rule", label: "Quy định lỗi thời (outdated_rule)" },
  { value: "wrong_scope", label: "Sai phạm vi (wrong_scope)" },
  { value: "missing_exception", label: "Thiếu ngoại lệ (missing_exception)" },
  { value: "rejected", label: "Từ chối (rejected)" },
];

const SCOPE_DIMENSION_LABELS: { key: string; label: string }[] = [
  { key: "company", label: "Công ty" },
  { key: "branch", label: "Chi nhánh" },
  { key: "role", label: "Vai trò" },
  { key: "customer_category", label: "Nhóm KH" },
  { key: "product", label: "Sản phẩm" },
  { key: "transaction_scope", label: "Phạm vi GD" },
];

const MAX_CITATIONS = 8;
const MAX_CRITICAL_FIELDS = 8;
const MAX_FIELD_CHARS = 6000;

function countWords(text: string): number {
  return text.trim().split(/\s+/).filter(Boolean).length;
}

function parseScopeDimensions(pkg: AnswerPackage): Record<string, string> {
  if (pkg.scope_matched_dimensions && Object.keys(pkg.scope_matched_dimensions).length > 0) {
    return pkg.scope_matched_dimensions;
  }
  const result: Record<string, string> = {};
  for (const d of SCOPE_DIMENSION_LABELS) {
    result[d.key] = "unspecified";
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

type DisplayStatusKey =
  | "answered"
  | "answered_with_conditions"
  | "hold_and_refer"
  | "hold"
  | "clarification_required"
  | "referred"
  | "stale"
  | "refused_out_of_scope";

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

// ---------------------------------------------------------------------------
// Status Badge
// ---------------------------------------------------------------------------
function StatusBadge({ pkg }: { pkg: AnswerPackage }) {
  const displayKey = resolveDisplayStatus(pkg);
  const MAP: Record<
    DisplayStatusKey,
    { label: string; bg: string; fg: string; border: string }
  > = {
    answered: {
      label: "Answered",
      bg: "var(--ok-bg)",
      fg: "var(--ok-fg)",
      border: "var(--ok-border)",
    },
    answered_with_conditions: {
      label: "Answered with conditions",
      bg: "var(--warn-bg)",
      fg: "var(--warn-fg)",
      border: "var(--warn-border)",
    },
    hold_and_refer: {
      label: "Hold & Refer",
      bg: "var(--danger-bg)",
      fg: "var(--danger-fg)",
      border: "var(--danger-border)",
    },
    hold: {
      label: "Hold",
      bg: "var(--warn-bg)",
      fg: "var(--warn-fg)",
      border: "var(--warn-border)",
    },
    clarification_required: {
      label: "Cần làm rõ",
      bg: "var(--violet-bg)",
      fg: "var(--violet-fg)",
      border: "var(--violet-border)",
    },
    referred: {
      label: "Đã chuyển xử lý",
      bg: "var(--info-bg)",
      fg: "var(--info-fg)",
      border: "var(--info-border)",
    },
    stale: {
      label: "STALE — Đã thu hồi",
      bg: "var(--danger-bg)",
      fg: "var(--danger-fg)",
      border: "var(--danger-border)",
    },
    refused_out_of_scope: {
      label: "Ngoài phạm vi (ANS 07)",
      bg: "var(--bg-muted)",
      fg: "var(--text-secondary)",
      border: "var(--border-subtle)",
    },
  };
  const cfg = MAP[displayKey];
  return (
    <span
      data-testid="answer-status-badge"
      className="ckpa-pill"
      style={{
        backgroundColor: cfg.bg,
        color: cfg.fg,
        border: `1px solid ${cfg.border}`,
      }}
    >
      {cfg.label}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Part 1: Câu hỏi gốc & Trạng thái
// ---------------------------------------------------------------------------
function Part1Header({ pkg }: { pkg: AnswerPackage }) {
  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span style={PART_TAG_STYLE}>1 · Trạng thái</span>
          <StatusBadge pkg={pkg} />
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", fontSize: 11.5 }}>
          <span className="ckpa-chip mono">Task {pkg.task_id}</span>
          <span className="ckpa-chip mono">Pkg {pkg.answer_id}</span>
          <span className="ckpa-chip mono">LLM {pkg.llm_calls_used}/2</span>
        </div>
      </div>

      <blockquote
        style={{
          margin: 0,
          padding: "8px 12px",
          borderLeft: "3px solid var(--border-strong)",
          background: "var(--bg-canvas)",
          color: "var(--text-primary)",
          fontSize: 13.5,
          borderRadius: "0 var(--radius-sm) var(--radius-sm) 0",
        }}
      >
        {pkg.original_question}
      </blockquote>

      {pkg.pii_warning && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          <strong>PII (SEC 02):</strong> {pkg.pii_warning}
        </div>
      )}

      {pkg.status === "stale" && (
        <div role="alert" style={ALERT_STYLE("danger")}>
          <strong>STALE:</strong> Nguồn vừa bị thu hồi. Không sử dụng hướng dẫn này; hãy tra cứu
          lại.
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Option O1 Panel
// ---------------------------------------------------------------------------
function O1RecordPanel({
  o1Enabled,
  o1Record,
}: {
  o1Enabled: boolean;
  o1Record?: CustomerContextO1 | null;
}) {
  if (!o1Enabled) {
    return (
      <section
        data-testid="o1-panel-locked"
        className="ckpa-card"
        style={{
          background: "var(--bg-canvas)",
          borderStyle: "dashed",
          borderColor: "var(--border-strong)",
          padding: "10px 14px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          flexWrap: "wrap",
          fontSize: 12.5,
          color: "var(--text-secondary)",
        }}
      >
        <span>
          <strong>O1 CRM Context</strong> · 0 bản ghi khách hàng
        </span>
        <span className="ckpa-chip">OFF — Base Scope</span>
      </section>
    );
  }

  return (
    <section
      data-testid="o1-panel-active"
      className="ckpa-card"
      style={{
        background: "var(--ok-bg)",
        borderColor: "var(--ok-border)",
        display: "grid",
        gap: 8,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <span style={{ ...PART_TAG_STYLE, color: "var(--ok-fg)" }}>O1 · CRM Context (1/1)</span>
        <span
          className="ckpa-pill"
          style={{
            background: "var(--bg-surface)",
            color: "var(--ok-fg)",
            border: "1px solid var(--ok-border)",
          }}
        >
          Active
        </span>
      </div>
      {!o1Record ? (
        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
          O1 đã bật nhưng không đính kèm bản ghi khách hàng.
        </p>
      ) : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          <span className="ckpa-chip mono">ID: {o1Record.customer_id}</span>
          <span className="ckpa-chip">Hạng: {o1Record.customer_tier}</span>
          <span className="ckpa-chip">Ngành: {o1Record.industry_code ?? "—"}</span>
          <span className="ckpa-chip">CN: {o1Record.assigned_branch ?? "—"}</span>
          <span className="ckpa-chip">Pháp nhân: {o1Record.assigned_company ?? "—"}</span>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Part 2: Ngày hiệu lực & 6 chiều phạm vi
// ---------------------------------------------------------------------------
function Part2Scope({ pkg }: { pkg: AnswerPackage }) {
  const dims = parseScopeDimensions(pkg);

  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <span style={PART_TAG_STYLE}>2 · Hiệu lực &amp; Phạm vi 6 chiều</span>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <span className="ckpa-chip mono">
            {pkg.governing_date} ({pkg.timezone})
          </span>
          {pkg.is_historical && (
            <span
              className="ckpa-pill"
              style={{ background: "var(--info-bg)", color: "var(--info-fg)" }}
            >
              Lịch sử
            </span>
          )}
          {pkg.is_future_preview && (
            <span
              className="ckpa-pill"
              style={{ background: "var(--warn-bg)", color: "var(--warn-fg)" }}
            >
              Xem trước
            </span>
          )}
          {pkg.snapshot_age_hours != null && (
            <span
              className="ckpa-pill mono"
              style={{
                background: pkg.snapshot_age_hours > 25 ? "var(--danger-bg)" : "var(--ok-bg)",
                color: pkg.snapshot_age_hours > 25 ? "var(--danger-fg)" : "var(--ok-fg)",
              }}
            >
              Snapshot {pkg.snapshot_age_hours}h
            </span>
          )}
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(145px, 1fr))",
          gap: 6,
        }}
      >
        {SCOPE_DIMENSION_LABELS.map((dim) => {
          const val = dims[dim.key] ?? "unspecified";
          const isMatched = val !== "unspecified";
          return (
            <div
              key={dim.key}
              style={{
                padding: "6px 8px",
                borderRadius: "var(--radius-sm)",
                border: `1px solid ${isMatched ? "var(--ok-border)" : "var(--danger-border)"}`,
                background: isMatched ? "var(--ok-bg)" : "var(--danger-bg)",
                fontSize: 12,
              }}
            >
              <div style={{ color: "var(--text-muted)", fontSize: 11 }}>{dim.label}</div>
              <div
                className="mono"
                style={{
                  color: isMatched ? "var(--ok-fg)" : "var(--danger-fg)",
                  fontWeight: 600,
                }}
              >
                {val}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Part 3: Diễn giải tiếng Việt & Nguyên văn
// ---------------------------------------------------------------------------
function Part3Guidance({ pkg }: { pkg: AnswerPackage }) {
  const wordCount =
    pkg.guidance_word_count != null && pkg.guidance_word_count > 0
      ? pkg.guidance_word_count
      : countWords(pkg.guidance_text);
  const isPositiveAnswer =
    pkg.status === "answered" || pkg.status === "answered_with_conditions";
  const inRecommendedRange = wordCount >= 100 && wordCount <= 250;

  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
        <span style={PART_TAG_STYLE}>3 · Diễn giải (VN 01)</span>
        <span
          data-testid="guidance-word-count"
          className="ckpa-chip mono"
          style={{
            color: inRecommendedRange || !isPositiveAnswer ? "var(--text-secondary)" : "var(--warn-fg)",
            background: inRecommendedRange || !isPositiveAnswer ? "var(--bg-muted)" : "var(--warn-bg)",
          }}
        >
          {wordCount} từ (100–250)
          {isPositiveAnswer && wordCount < 100 && " · <100"}
          {isPositiveAnswer && wordCount > 250 && " · >250"}
        </span>
      </div>

      <div
        style={{
          background: isPositiveAnswer ? "var(--ok-bg)" : "var(--warn-bg)",
          border: `1px solid ${isPositiveAnswer ? "var(--ok-border)" : "var(--warn-border)"}`,
          borderRadius: "var(--radius-sm)",
          padding: "12px 14px",
          lineHeight: 1.65,
          whiteSpace: "pre-wrap",
          fontSize: 13.5,
        }}
      >
        {pkg.guidance_text}
      </div>

      {pkg.verbatim_quotes.length > 0 && (
        <div style={{ display: "grid", gap: 6 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>
            Nguyên văn điều khoản
          </div>
          {pkg.verbatim_quotes.map((q, i) => (
            <blockquote
              key={i}
              style={{
                margin: 0,
                padding: "6px 10px",
                borderLeft: "3px solid var(--border-strong)",
                background: "var(--bg-canvas)",
                color: "var(--text-secondary)",
                fontSize: 12.5,
                fontStyle: "italic",
              }}
            >
              {q}
            </blockquote>
          ))}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Part 4: Trích dẫn nguồn
// ---------------------------------------------------------------------------
function CitationCard({
  cit,
  onOpenEvidence,
}: {
  cit: AnswerCitation;
  onOpenEvidence?: (passageId: string) => void;
}) {
  return (
    <article
      style={{
        border: "1px solid var(--border-subtle)",
        borderRadius: "var(--radius-sm)",
        padding: "10px 12px",
        background: "var(--bg-canvas)",
        display: "grid",
        gap: 6,
        fontSize: 12.5,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <strong style={{ fontSize: 13 }}>{cit.title}</strong>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {onOpenEvidence && (
            <button
              type="button"
              className="ckpa-chip"
              data-testid="open-evidence-drawer"
              onClick={() => onOpenEvidence(cit.passage_id)}
              style={{ cursor: "pointer" }}
            >
              Xem nhanh
            </button>
          )}
          <Link
            href={`/evidence?passage_id=${encodeURIComponent(cit.passage_id)}`}
            style={{ color: "var(--accent-primary)", fontWeight: 600, fontSize: 12 }}
          >
            Evidence Viewer →
          </Link>
        </div>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
        <span className="ckpa-chip mono">{cit.document_id}</span>
        <span className="ckpa-chip mono">{cit.passage_id}</span>
        <span className="ckpa-chip mono">v:{cit.document_version_id}</span>
        <span className="ckpa-chip mono">
          {cit.clause_ref} · tr.{cit.page_number}
        </span>
        <span className="ckpa-chip">HL: {cit.effective_date ?? "Theo ngày chi phối"}</span>
        <span className="ckpa-chip">Owner: {cit.owner ?? "Policy Owner"}</span>
      </div>

      {cit.quoted_text && (
        <blockquote
          style={{
            margin: 0,
            padding: "6px 10px",
            borderLeft: "3px solid var(--accent-primary)",
            background: "var(--accent-soft)",
            fontStyle: "italic",
            fontSize: 12.5,
            color: "var(--text-primary)",
          }}
        >
          {cit.quoted_text}
        </blockquote>
      )}
    </article>
  );
}

function Part4Citations({
  citations,
  onOpenEvidence,
}: {
  citations: AnswerCitation[];
  onOpenEvidence?: (passageId: string) => void;
}) {
  const shown = citations.slice(0, MAX_CITATIONS);
  const overflow = citations.length > MAX_CITATIONS;

  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <span style={PART_TAG_STYLE}>4 · Trích dẫn nguồn</span>
        <span className="ckpa-chip mono">
          {shown.length}/{MAX_CITATIONS}
        </span>
      </div>
      {overflow && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          Vượt giới hạn {MAX_CITATIONS} đoạn (chỉ hiển thị {MAX_CITATIONS} đoạn đầu).
        </div>
      )}
      {shown.length === 0 ? (
        <p style={{ color: "var(--text-muted)", margin: 0, fontSize: 12.5 }}>
          Chưa có trích dẫn được xác minh.
        </p>
      ) : (
        <div style={{ display: "grid", gap: 8 }}>
          {shown.map((cit) => (
            <CitationCard
              key={`${cit.passage_id}-${cit.document_version_id}`}
              cit={cit}
              onOpenEvidence={onOpenEvidence}
            />
          ))}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Part 5: Deterministic Critical Fields
// ---------------------------------------------------------------------------
function CriticalFieldRow({ cf }: { cf: CriticalFieldItem }) {
  const charCount = criticalFieldUnicodeLength(cf);
  const exceedsLimit = charCount > MAX_FIELD_CHARS;

  return (
    <tr>
      <td style={TD_STYLE}>
        <div style={{ fontWeight: 600 }}>{cf.field_name}</div>
        <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
          {cf.field_type} · {cf.field_id}
        </div>
        {exceedsLimit && (
          <div style={{ fontSize: 11, color: "var(--danger-fg)", fontWeight: 700 }}>
            ⚠ Vượt {MAX_FIELD_CHARS} ký tự ({charCount})
          </div>
        )}
      </td>
      <td style={TD_STYLE}>
        <code className="mono" style={{ fontWeight: 600 }}>
          {cf.operator} {cf.value} {cf.unit ?? ""} {cf.currency ?? ""}
        </code>
      </td>
      <td style={TD_STYLE}>{cf.approval_role}</td>
      <td style={TD_STYLE}>{cf.time_limit ?? "—"}</td>
      <td style={TD_STYLE}>
        {cf.exception_condition ? (
          <span style={{ color: "var(--warn-fg)" }}>{cf.exception_condition}</span>
        ) : (
          "—"
        )}
      </td>
      <td style={TD_STYLE}>
        {cf.required_documents.length > 0 ? cf.required_documents.join(", ") : "—"}
      </td>
      <td style={TD_STYLE}>
        <code className="mono" style={{ fontSize: 11.5 }}>
          {cf.source_clause}
        </code>
      </td>
    </tr>
  );
}

function Part5CriticalFields({
  fields,
  capWarning,
}: {
  fields: CriticalFieldItem[];
  capWarning?: string | null;
}) {
  const shown = fields.slice(0, MAX_CRITICAL_FIELDS);
  const overflow = fields.length > MAX_CRITICAL_FIELDS;

  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={PART_TAG_STYLE}>5 · Trường trọng yếu (0% LLM)</span>
        <span className="ckpa-chip mono">
          {shown.length}/{MAX_CRITICAL_FIELDS} · ≤{MAX_FIELD_CHARS.toLocaleString()} ký tự
        </span>
      </div>
      {(capWarning || overflow) && (
        <div role="alert" style={ALERT_STYLE("warning")}>
          {capWarning ?? `Số trường (${fields.length}) vượt giới hạn ${MAX_CRITICAL_FIELDS}.`}
        </div>
      )}
      {shown.length === 0 ? (
        <p style={{ color: "var(--text-muted)", margin: 0, fontSize: 12.5 }}>
          Không có trường trọng yếu áp dụng.
        </p>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12.5 }}>
            <thead>
              <tr style={{ background: "var(--bg-muted)" }}>
                {[
                  "Trường",
                  "Toán tử · Giá trị",
                  "Thẩm quyền",
                  "Thời hạn",
                  "Ngoại lệ",
                  "Hồ sơ",
                  "Nguồn",
                ].map((h) => (
                  <th key={h} style={TH_STYLE}>
                    {h}
                  </th>
                ))}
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
// Part 6: Missing Facts + Referral Route + Hold Reason + Uncertainty
// ---------------------------------------------------------------------------
function Part6MissingAndRouting({ pkg }: { pkg: AnswerPackage }) {
  return (
    <section className="ckpa-card" style={{ display: "grid", gap: 8 }}>
      <span style={PART_TAG_STYLE}>6 · Thiếu sót, Chuyển tuyến &amp; Độ chắc chắn</span>

      <div style={{ fontSize: 12.5 }}>
        <strong style={{ color: "var(--warn-fg)" }}>Missing Facts:</strong>{" "}
        {pkg.missing_facts.length === 0 ? (
          <span style={{ color: "var(--text-muted)" }}>Không có</span>
        ) : (
          <ul style={{ paddingLeft: 18, margin: "4px 0 0", display: "grid", gap: 2 }}>
            {pkg.missing_facts.map((fact, i) => (
              <li key={i} style={{ color: "var(--warn-fg)" }}>
                {fact}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div
        style={{
          padding: "7px 10px",
          background: "var(--info-bg)",
          border: "1px solid var(--info-border)",
          borderRadius: "var(--radius-sm)",
          fontSize: 12.5,
        }}
      >
        <strong>Referral Route:</strong>{" "}
        <span className="mono" style={{ color: "var(--info-fg)", fontWeight: 600 }}>
          {pkg.referral_target ?? "Không cần chuyển tuyến"}
        </span>
      </div>

      {pkg.hold_reason && (
        <div style={ALERT_STYLE("warning")} role="note">
          <strong>HOLD:</strong> {pkg.hold_reason}
        </div>
      )}

      <div
        style={{
          padding: "7px 10px",
          background: "var(--warn-bg)",
          border: "1px solid var(--warn-border)",
          borderRadius: "var(--radius-sm)",
          fontSize: 12.5,
          color: "var(--text-primary)",
        }}
      >
        <strong>Uncertainty:</strong>{" "}
        {pkg.uncertainty_note ?? "Thấp — đã đối soát nguồn hiệu lực."}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// KNW 01 Flag Panel
// ---------------------------------------------------------------------------
interface KNW01PanelProps {
  pkg: AnswerPackage;
  onFlag: (reason: FeedbackReason, comment: string) => Promise<void>;
}

function KNW01FlagPanel({ onFlag }: KNW01PanelProps) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<FeedbackReason>("missing_exception");
  const [comment, setComment] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleSubmit() {
    const trimmed = comment.trim();
    if (trimmed.length < 3) {
      setErrorMsg("Nhập mô tả tối thiểu 3 ký tự.");
      return;
    }
    setSending(true);
    setErrorMsg(null);
    try {
      await onFlag(reason, trimmed);
      setSent(true);
      setComment("");
      setTimeout(() => {
        setSent(false);
        setOpen(false);
      }, 2500);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Không thể gửi phản hồi KNW 01.");
    } finally {
      setSending(false);
    }
  }

  return (
    <section
      className="ckpa-card"
      style={{
        background: "var(--danger-bg)",
        borderColor: "var(--danger-border)",
        display: "grid",
        gap: 8,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <div>
          <span style={{ ...PART_TAG_STYLE, color: "var(--danger-fg)" }}>KNW 01 · Báo lỗi / Thiếu ngoại lệ</span>
          <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 2 }}>
            Lưu <code className="mono">feedback_candidate</code> cho Steward duyệt (KNW 06).
          </div>
        </div>

        {!open && !sent && (
          <button
            type="button"
            data-testid="knw01-flag-button"
            onClick={() => setOpen(true)}
            className="ckpa-btn ckpa-btn-danger"
          >
            Gắn cờ KNW 01
          </button>
        )}
      </div>

      {sent && (
        <div role="status" style={ALERT_STYLE("ok")}>
          Đã ghi nhận phản hồi KNW 01 vào hàng đợi Steward.
        </div>
      )}

      {open && !sent && (
        <div style={{ display: "grid", gap: 8 }}>
          <label style={FIELD_LABEL_STYLE}>
            Lý do (KNW 07)
            <select
              className="ckpa-input"
              value={reason}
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
            Mô tả (≥ 3 ký tự)
            <textarea
              className="ckpa-input"
              rows={2}
              placeholder="Ví dụ: Điều khoản 3.2 về ngoại lệ VIP chưa được liệt kê..."
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              maxLength={2000}
            />
          </label>

          {errorMsg && (
            <div role="alert" style={{ color: "var(--danger-fg)", fontSize: 12 }}>
              {errorMsg}
            </div>
          )}

          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={sending || comment.trim().length < 3}
              className="ckpa-btn ckpa-btn-danger"
            >
              {sending ? "Đang gửi..." : "Gửi phản hồi"}
            </button>
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                setErrorMsg(null);
              }}
              className="ckpa-btn ckpa-btn-secondary"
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
// Part 7: Disclaimer KNW 02
// ---------------------------------------------------------------------------
function Part7Disclaimer({ warning }: { warning: string }) {
  return (
    <footer
      role="note"
      aria-label="Cảnh báo nội bộ KNW 02"
      style={{
        padding: "8px 12px",
        background: "var(--warn-bg)",
        border: "1px solid var(--warn-border)",
        borderRadius: "var(--radius-sm)",
        fontSize: 12,
        color: "var(--warn-fg)",
      }}
    >
      <strong>7 · KNW 02:</strong> {warning}
    </footer>
  );
}

// ---------------------------------------------------------------------------
// Main Component: AnswerPackageRenderer
// ---------------------------------------------------------------------------
export interface AnswerPackageRendererProps {
  pkg: AnswerPackage;
  onKNW01Flag: (reason: FeedbackReason, comment: string) => Promise<void>;
  onReferral?: () => Promise<void>;
  onOpenEvidence?: (passageId: string) => void;
  /** Override to force-display O1 state; defaults to pkg.o1_enabled */
  showO1?: boolean;
}

export default function AnswerPackageRenderer({
  pkg,
  onKNW01Flag,
  onReferral,
  onOpenEvidence,
  showO1,
}: AnswerPackageRendererProps) {
  const o1Enabled = showO1 ?? Boolean(pkg.o1_enabled || pkg.o1_record);

  return (
    <article aria-label="Answer Package" style={{ display: "grid", gap: 12 }}>
      <Part1Header pkg={pkg} />
      <O1RecordPanel o1Enabled={o1Enabled} o1Record={pkg.o1_record} />
      <Part2Scope pkg={pkg} />
      <Part3Guidance pkg={pkg} />
      <Part4Citations citations={pkg.citations} onOpenEvidence={onOpenEvidence} />
      <Part5CriticalFields
        fields={pkg.critical_fields}
        capWarning={pkg.critical_field_cap_warning}
      />
      <Part6MissingAndRouting pkg={pkg} />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: onReferral ? "1fr auto" : "1fr",
          gap: 12,
          alignItems: "start",
        }}
      >
        <KNW01FlagPanel pkg={pkg} onFlag={onKNW01Flag} />

        {onReferral && (
          <section className="ckpa-card" style={{ display: "grid", gap: 8 }}>
            <span style={PART_TAG_STYLE}>Chuyển xử lý · KNW 05</span>
            <button type="button" onClick={onReferral} className="ckpa-btn ckpa-btn-primary">
              Chuyển {pkg.referral_target ?? "policy_owner"}
            </button>
          </section>
        )}
      </div>

      <Part7Disclaimer warning={pkg.internal_use_warning} />
    </article>
  );
}

// ---------------------------------------------------------------------------
// Style helpers
// ---------------------------------------------------------------------------
const PART_TAG_STYLE: React.CSSProperties = {
  fontSize: 12,
  fontWeight: 700,
  letterSpacing: "0.02em",
  textTransform: "uppercase",
  color: "var(--text-secondary)",
};

const FIELD_LABEL_STYLE: React.CSSProperties = {
  display: "grid",
  gap: 4,
  fontSize: 12,
  fontWeight: 600,
  color: "var(--text-primary)",
};

const TH_STYLE: React.CSSProperties = {
  padding: "7px 8px",
  textAlign: "left",
  fontWeight: 600,
  borderBottom: "1px solid var(--border-strong)",
  whiteSpace: "nowrap",
  fontSize: 11.5,
  color: "var(--text-secondary)",
};

const TD_STYLE: React.CSSProperties = {
  padding: "7px 8px",
  borderBottom: "1px solid var(--border-subtle)",
  verticalAlign: "top",
  fontSize: 12.5,
};

function ALERT_STYLE(type: "warning" | "danger" | "ok"): React.CSSProperties {
  const map = {
    warning: { bg: "var(--warn-bg)", border: "var(--warn-border)", color: "var(--warn-fg)" },
    danger: { bg: "var(--danger-bg)", border: "var(--danger-border)", color: "var(--danger-fg)" },
    ok: { bg: "var(--ok-bg)", border: "var(--ok-border)", color: "var(--ok-fg)" },
  };
  const c = map[type];
  return {
    padding: "7px 10px",
    background: c.bg,
    border: `1px solid ${c.border}`,
    borderRadius: "var(--radius-sm)",
    color: c.color,
    fontSize: 12.5,
  };
}
