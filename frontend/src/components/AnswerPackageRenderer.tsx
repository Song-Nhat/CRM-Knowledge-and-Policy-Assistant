"use client";

/**
 * AnswerPackageRenderer — 3-Layer Verified Policy Answer Workspace (SongNhat CKPA)
 * Layer 1: Tóm tắt hướng dẫn (100–250 từ, citation chips, KNW-02 internal notice)
 * Layer 2: DeterministicPolicyPlate (0% AI locked quantitative fields, tabular-nums)
 * Layer 3: Trích dẫn nguyên văn liên kết (synchronized w/ Evidence Inspector & Drawer)
 * Preserves RFP contracts: ANS 01/03/04, KNW 01/02/04, VN 01/03, Principle I/III/IV/VI.
 */

import { motion, useReducedMotion } from "motion/react";
import { memo, useEffect, useMemo, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { formatApiError } from "../lib/api";
import {
  buildInternalCopyText,
  detectSuspectedPii,
  formatScopeValueVi,
  formatVnDate,
  normalizeVi,
  parseScope,
  SCOPE_DIMENSION_KEYS,
  SCOPE_DIMENSION_LABELS_VI,
} from "../lib/format";
import { EASE_PRECISION, PrecisionFade, SPRING_SNAPPY, SpotlightSurface } from "../lib/motion";
import type {
  AnswerCitation,
  AnswerPackage,
  AnswerTelemetry,
  CriticalFieldItem,
  CustomerContextO1,
  FeedbackReason,
} from "../types/answer";
import {
  AlertTriangleIcon,
  CalendarIcon,
  CheckCircleIcon,
  CopyIcon,
  ExternalLinkIcon,
  FileTextIcon,
  FlagIcon,
  HistoryIcon,
  LockIcon,
  RefreshIcon,
  SendIcon,
  ShieldAlertIcon,
} from "./icons";
import { StatusBadge, type StatusBadgeVariant } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

/** 5 exact Backend FeedbackReason values (KNW 01 / KNW 07). */
const KNW01_FLAG_OPTIONS: { value: FeedbackReason; label: string }[] = [
  { value: "missing_source", label: "Thiếu nguồn chính sách" },
  { value: "outdated_rule", label: "Quy định đã lỗi thời" },
  { value: "wrong_scope", label: "Áp dụng sai phạm vi" },
  { value: "missing_exception", label: "Thiếu trường hợp ngoại lệ" },
  { value: "rejected", label: "Nội dung chưa chính xác" },
];

const REFERRAL_TARGET_LABELS: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản lý tri thức",
  administrator: "Quản trị viên hệ thống",
  referral_handler: "Đầu mối xử lý chuyển tuyến",
};

const MAX_CITATIONS = 8;
const MAX_CRITICAL_FIELDS = 8;
const MAX_FIELD_CHARS = 6000;
const UNAVAILABLE_LABEL = "Không khả dụng";

type DisplayStatusKey =
  | "answered"
  | "answered_with_conditions"
  | "hold_and_refer"
  | "hold"
  | "clarification_required"
  | "referred"
  | "stale"
  | "refused_out_of_scope";

const DISPLAY_STATUS_META: Record<
  DisplayStatusKey,
  { label: string; variant: StatusBadgeVariant }
> = {
  answered: { label: "Đã trả lời", variant: "effective" },
  answered_with_conditions: { label: "Trả lời có điều kiện", variant: "hold" },
  hold_and_refer: { label: "Tạm dừng & Chuyển xử lý", variant: "hold" },
  hold: { label: "Tạm dừng", variant: "hold" },
  clarification_required: { label: "Cần làm rõ", variant: "hold" },
  referred: { label: "Đã chuyển xử lý", variant: "owner_reviewed" },
  stale: { label: "Đã hết hiệu lực", variant: "withdrawn" },
  refused_out_of_scope: { label: "Từ chối ngoài phạm vi", variant: "draft" },
};

const OPERATOR_DISPLAY: Record<string, string> = {
  "<=": "≤",
  ">=": "≥",
  "==": "=",
  "=": "=",
  "<": "<",
  ">": ">",
  in: "in",
  between: "between",
  required: "required",
};

function countWords(text: string): number {
  return normalizeVi(text).trim().split(/\s+/).filter(Boolean).length;
}

function formatReferralTarget(target?: string | null): string {
  if (!target) return "Không cần chuyển tuyến (đủ căn cứ)";
  return REFERRAL_TARGET_LABELS[target] ?? normalizeVi(target);
}

function hasConflictSignal(holdReason?: string | null): boolean {
  if (!holdReason) return false;
  const lower = normalizeVi(holdReason).toLocaleLowerCase("vi-VN");
  return (
    lower.includes("xung đột") ||
    lower.includes("mâu thuẫn") ||
    lower.includes("conflict") ||
    lower.includes("chú thích") ||
    lower.includes("phụ lục") ||
    lower.includes("footnote") ||
    lower.includes("dat05") ||
    lower.includes("dat08")
  );
}

function parseScopeDimensions(pkg: AnswerPackage): Record<string, string> {
  if (pkg.scope_matched_dimensions && Object.keys(pkg.scope_matched_dimensions).length > 0) {
    return pkg.scope_matched_dimensions;
  }
  return parseScope(pkg.scope);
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

function formatBoolTelemetry(val: boolean | null | undefined): string {
  if (val === null || val === undefined) return UNAVAILABLE_LABEL;
  return val ? "Có (true)" : "Không (false)";
}

function formatStageTimings(timings: Record<string, number> | null | undefined): string {
  if (!timings || Object.keys(timings).length === 0) return UNAVAILABLE_LABEL;
  return Object.entries(timings)
    .map(([stage, ms]) => `${stage}: ${Math.round(ms)}ms`)
    .join(" · ");
}

function formatCostVnd(cost: number | null | undefined): string {
  if (cost === null || cost === undefined || !Number.isFinite(cost)) return UNAVAILABLE_LABEL;
  return `${cost.toLocaleString("vi-VN", { maximumFractionDigits: 2 })} ₫`;
}

/** Build internal copy text guaranteed to include governing date & version metadata. */
function buildVersionedInternalCopyText(pkg: AnswerPackage): string {
  const base = buildInternalCopyText(pkg);
  if (!base) return "";
  const versionLines = pkg.citations.slice(0, MAX_CITATIONS).map(
    (cit, idx) =>
      `  [${idx + 1}] ${cit.document_id} · v:${cit.document_version_id} · ${normalizeVi(cit.clause_ref)} (tr.${cit.page_number})`
  );
  const metaFooter = [
    "",
    "Siêu dữ liệu kiểm chứng:",
    `- Mã kết quả: ${pkg.answer_id}`,
    `- Ngày hiệu lực áp dụng: ${formatVnDate(pkg.governing_date)} (UTC+7)`,
    `- Phạm vi: ${pkg.scope}`,
    ...(versionLines.length > 0 ? ["- Phiên bản nguồn đối chiếu:", ...versionLines] : []),
  ];
  return [base, ...metaFooter].join("\n");
}

// ---------------------------------------------------------------------------
// Option O1 Compact Strip (ONLY rendered when Option O1 is actually ON)
// ---------------------------------------------------------------------------
function O1CompactStrip({ o1Record }: { o1Record?: CustomerContextO1 | null }) {
  return (
    <Card
      padding={3}
      data-testid="o1-panel-active"
      style={{
        backgroundColor: "var(--ckpa-status-effective-bg)",
        border: "1px solid var(--ckpa-status-effective-border)",
        borderRadius: 10,
      }}
    >
      <VStack gap={2}>
        <HStack justify="between" align="center" gap={2} wrap="wrap">
          <Text weight="semibold">Hồ sơ khách hàng (O1 · 1/1)</Text>
          <StatusBadge variant="effective" label="Đang đính kèm" dot={false} />
        </HStack>
        {!o1Record ? (
          <Text type="supporting" color="secondary">
            Đã bật chế độ hồ sơ khách hàng nhưng chưa đính kèm bản ghi cụ thể.
          </Text>
        ) : (
          <HStack wrap="wrap" gap={1.5}>
            <Token label={`ID: ${o1Record.customer_id}`} size="sm" />
            <Token label={`Hạng: ${normalizeVi(o1Record.customer_tier)}`} size="sm" />
            <Token
              label={`Ngành: ${o1Record.industry_code ? normalizeVi(o1Record.industry_code) : "—"}`}
              size="sm"
            />
            <Token
              label={`Chi nhánh: ${
                o1Record.assigned_branch ? formatScopeValueVi(o1Record.assigned_branch) : "—"
              }`}
              size="sm"
            />
            <Token
              label={`Pháp nhân: ${
                o1Record.assigned_company ? formatScopeValueVi(o1Record.assigned_company) : "—"
              }`}
              size="sm"
            />
          </HStack>
        )}
      </VStack>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Synchronized Citation Chips (links left guidance ↔ right Evidence Inspector)
// ---------------------------------------------------------------------------
function CitationChipStrip({
  citations,
  selectedPassageId,
  onSelectCitation,
  onHoverCitation,
}: {
  citations: AnswerCitation[];
  selectedPassageId?: string | null;
  onSelectCitation?: (cit: AnswerCitation) => void;
  onHoverCitation?: (passageId: string | null) => void;
}) {
  const prefersReduced = useReducedMotion();
  if (citations.length === 0) return null;

  return (
    <div
      role="group"
      aria-label="Liên kết trích dẫn điều khoản"
      style={{
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: 8,
      }}
    >
      <span
        style={{
          fontSize: 12,
          fontWeight: 500,
          color: "var(--ckpa-text-secondary)",
        }}
      >
        Trích dẫn:
      </span>
      {citations.slice(0, MAX_CITATIONS).map((cit, idx) => {
        const isActive = selectedPassageId === cit.passage_id;
        return (
          <button
            key={`${cit.passage_id}-${idx}`}
            type="button"
            onClick={() => onSelectCitation?.(cit)}
            onMouseEnter={() => onHoverCitation?.(cit.passage_id)}
            onMouseLeave={() => onHoverCitation?.(null)}
            onFocus={() => onHoverCitation?.(cit.passage_id)}
            onBlur={() => onHoverCitation?.(null)}
            aria-pressed={isActive}
            data-testid={`citation-chip-${cit.passage_id}`}
            style={{
              position: "relative",
              display: "inline-flex",
              alignItems: "center",
              gap: 5,
              minHeight: 28,
              padding: "3px 9px",
              borderRadius: 999,
              border: `1px solid ${
                isActive ? "var(--ckpa-accent-border)" : "var(--ckpa-border-hairline)"
              }`,
              backgroundColor: isActive ? "var(--ckpa-accent-soft)" : "var(--ckpa-surface-base)",
              color: isActive ? "var(--ckpa-accent-text)" : "var(--ckpa-text-primary)",
              fontSize: 12,
              lineHeight: "16px",
              fontWeight: 600,
              cursor: "pointer",
              transition: prefersReduced
                ? "none"
                : "border-color 200ms cubic-bezier(0.22, 1, 0.36, 1), background-color 200ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
          >
            {isActive && (
              <motion.span
                layoutId="ckpa-active-citation-chip"
                transition={prefersReduced ? { duration: 0.01 } : SPRING_SNAPPY}
                aria-hidden="true"
                style={{
                  position: "absolute",
                  inset: -1,
                  borderRadius: 999,
                  border: "1.5px solid var(--ckpa-accent)",
                  pointerEvents: "none",
                }}
              />
            )}
            <span className="ckpa-mono tabular-nums">[{idx + 1}]</span>
            <span>{normalizeVi(cit.clause_ref)}</span>
            <span
              className="ckpa-mono tabular-nums"
              style={{ fontSize: 12, lineHeight: "16px", fontWeight: 500, color: "var(--ckpa-text-muted)" }}
            >
              tr.{cit.page_number}
            </span>
          </button>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Layer 1: Tóm tắt hướng dẫn
// ---------------------------------------------------------------------------
function Layer1GuidanceSummary({
  pkg,
  o1Enabled,
  selectedPassageId,
  onSelectCitation,
  onHoverCitation,
  onReferral,
  referralSubmitting,
}: {
  pkg: AnswerPackage;
  o1Enabled: boolean;
  selectedPassageId?: string | null;
  onSelectCitation?: (cit: AnswerCitation) => void;
  onHoverCitation?: (passageId: string | null) => void;
  onReferral?: () => Promise<void>;
  referralSubmitting?: boolean;
}) {
  const displayKey = resolveDisplayStatus(pkg);
  const statusMeta = DISPLAY_STATUS_META[displayKey];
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
  const isStale = pkg.status === "stale";
  const isHoldState =
    pkg.status === "hold" ||
    pkg.status === "hold_and_refer" ||
    pkg.status === "clarification_required";
  const isConflict = isHoldState && hasConflictSignal(pkg.hold_reason);
  const badgeVariant: StatusBadgeVariant = isConflict ? "conflict" : statusMeta.variant;

  return (
    <Card
      padding={4}
      aria-label="Lớp 1: Tóm tắt hướng dẫn"
      className="ckpa-precision-card"
      style={{ borderRadius: 12 }}
    >
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Tóm tắt hướng dẫn</Heading>
            <StatusBadge
              variant={badgeVariant}
              label={statusMeta.label}
              data-testid="answer-status-badge"
            />
          </HStack>

          <HStack wrap="wrap" align="center" gap={2}>
            <span
              className="ckpa-mono tabular-nums"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 5,
                padding: "3px 8px",
                borderRadius: 6,
                border: `1px solid ${
                  pkg.is_historical
                    ? "var(--ckpa-status-superseded-border)"
                    : pkg.is_future_preview
                      ? "var(--ckpa-status-scheduled-border)"
                      : "var(--ckpa-border-hairline)"
                }`,
                backgroundColor: pkg.is_historical
                  ? "var(--ckpa-status-superseded-bg)"
                  : pkg.is_future_preview
                    ? "var(--ckpa-status-scheduled-bg)"
                    : "var(--ckpa-surface-subtle)",
                color: pkg.is_historical
                  ? "var(--ckpa-status-superseded-fg)"
                  : pkg.is_future_preview
                    ? "var(--ckpa-status-scheduled-fg)"
                    : "var(--ckpa-text-secondary)",
                fontSize: 12,
                fontWeight: 600,
              }}
            >
              {pkg.is_historical ? (
                <HistoryIcon width={12} height={12} />
              ) : (
                <CalendarIcon width={12} height={12} />
              )}
              {formatVnDate(pkg.governing_date)} (UTC+7)
            </span>

            {pkg.is_historical && (
              <StatusBadge variant="superseded" label="Tra cứu lịch sử" />
            )}
            {pkg.is_future_preview && (
              <StatusBadge variant="scheduled" label="Chờ hiệu lực · Xem trước" />
            )}
            {pkg.snapshot_age_hours != null && (
              <StatusBadge
                variant={pkg.snapshot_age_hours > 25 ? "withdrawn" : "effective"}
                label={`Dữ liệu ${pkg.snapshot_age_hours}h${pkg.snapshot_age_hours > 25 ? " (>25h)" : ""}`}
                dot={false}
              />
            )}
          </HStack>
        </HStack>

        {o1Enabled && <O1CompactStrip o1Record={pkg.o1_record} />}

        {/* Withdrawn / Stale fail-closed alert (ZERO bouncy spring) */}
        {isStale && (
          <div
            role="alert"
            data-testid="stale-fail-closed-banner"
            style={{
              padding: "12px 14px",
              borderRadius: 10,
              border: "1px solid var(--ckpa-status-withdrawn-border)",
              backgroundColor: "var(--ckpa-status-withdrawn-bg)",
              color: "var(--ckpa-status-withdrawn-fg)",
            }}
          >
            <VStack gap={2}>
              <HStack align="center" gap={2} wrap="wrap">
                <ShieldAlertIcon width={16} height={16} />
                <strong style={{ fontSize: 14 }}>
                  Hết hiệu lực / Đã thu hồi (Fail-closed)
                </strong>
                <StatusBadge variant="withdrawn" label="Ngưng sử dụng" dot={false} />
              </HStack>
              <p style={{ margin: 0, fontSize: 13, lineHeight: 1.55 }}>
                Nguồn chính sách liên quan đã thay đổi hoặc bị thu hồi. Không sử dụng hướng dẫn cũ;
                vui lòng tạo lại câu trả lời để kiểm tra phiên bản hiệu lực hiện tại.
                {pkg.hold_reason ? ` (${normalizeVi(pkg.hold_reason)})` : ""}
              </p>
            </VStack>
          </div>
        )}

        {/* Sharp Amber Hold / Conflict / Missing Footnote Card (ZERO bouncy spring) */}
        {isHoldState && (
          <div
            role="alert"
            data-testid="hold-conflict-card"
            style={{
              padding: "14px 16px",
              borderRadius: 10,
              border: `1.5px solid ${
                isConflict
                  ? "var(--ckpa-status-conflict-border)"
                  : "var(--ckpa-status-hold-border)"
              }`,
              backgroundColor: isConflict
                ? "var(--ckpa-status-conflict-bg)"
                : "var(--ckpa-status-hold-bg)",
              color: isConflict
                ? "var(--ckpa-status-conflict-fg)"
                : "var(--ckpa-status-hold-fg)",
            }}
          >
            <VStack gap={2}>
              <HStack justify="between" align="center" wrap="wrap" gap={2}>
                <HStack align="center" gap={2}>
                  <AlertTriangleIcon width={16} height={16} />
                  <strong style={{ fontSize: 14 }}>
                    {isConflict
                      ? "Tạm dừng — Xung đột nguồn hoặc thiếu chú thích"
                      : "Tạm dừng kết luận (Không suy đoán)"}
                  </strong>
                </HStack>
                <StatusBadge
                  variant={isConflict ? "conflict" : "hold"}
                  label={isConflict ? "Cần phân xử nguồn" : "Chờ bổ sung / Chuyển tuyến"}
                  dot={false}
                />
              </HStack>

              <p style={{ margin: 0, fontSize: 13, lineHeight: 1.55 }}>
                {pkg.hold_reason
                  ? normalizeVi(pkg.hold_reason)
                  : "Chưa đủ căn cứ chính sách hiệu lực cho phạm vi này. Vui lòng bổ sung thông tin hoặc chuyển xử lý nội bộ."}
              </p>

              {pkg.citations.length > 0 && (
                <VStack gap={1}>
                  <span style={{ fontSize: 12, fontWeight: 600 }}>
                    Nguồn được phép đối chiếu liên quan:
                  </span>
                  <ul style={{ margin: 0, paddingInlineStart: 18, fontSize: 12, lineHeight: 1.6 }}>
                    {pkg.citations.slice(0, MAX_CITATIONS).map((cit) => (
                      <li key={cit.passage_id}>
                        <span className="ckpa-mono">{cit.document_id}</span> ·{" "}
                        {normalizeVi(cit.title)} ({normalizeVi(cit.clause_ref)}, tr.{cit.page_number})
                      </li>
                    ))}
                  </ul>
                </VStack>
              )}

              <HStack align="center" wrap="wrap" gap={2}>
                {onReferral ? (
                  <Button
                    label="Mở Chuyển xử lý nội bộ"
                    variant="secondary"
                    size="sm"
                    icon={<Icon icon={SendIcon} size="xsm" />}
                    isLoading={Boolean(referralSubmitting)}
                    isDisabled={Boolean(referralSubmitting)}
                    data-testid="hold-card-referral-button"
                    onClick={() => void onReferral()}
                  />
                ) : (
                  <Button
                    label="Mở Chuyển xử lý nội bộ"
                    variant="secondary"
                    size="sm"
                    icon={<Icon icon={ExternalLinkIcon} size="xsm" />}
                    href="/referrals"
                    data-testid="hold-card-referral-button"
                  />
                )}
              </HStack>
            </VStack>
          </div>
        )}

        {pkg.pii_warning && (
          <Banner
            status="warning"
            collapsible={false}
            role="alert"
            title="Lưu ý bảo mật dữ liệu"
            description={normalizeVi(pkg.pii_warning)}
          />
        )}

        <VStack gap={2}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Text type="label" weight="semibold" color="secondary">
              Hướng dẫn thực hiện
            </Text>
            {pkg.status !== "hold" &&
              pkg.status !== "hold_and_refer" &&
              pkg.status !== "stale" &&
              pkg.status !== "refused_out_of_scope" && (
                <Token
                  data-testid="guidance-word-count"
                  size="sm"
                  color={inRecommendedRange || !isPositiveAnswer ? "default" : "orange"}
                  label={`${wordCount} từ${isPositiveAnswer ? " · chuẩn 100–250" : ""}`}
                />
              )}
          </HStack>

          <div
            data-testid="ai-guidance-box"
            style={{
              padding: "14px 16px",
              borderRadius: 10,
              border: `1px solid ${
                isStale
                  ? "var(--ckpa-status-withdrawn-border)"
                  : isPositiveAnswer
                    ? "var(--ckpa-border-hairline)"
                    : "var(--ckpa-status-hold-border)"
              }`,
              backgroundColor: isStale
                ? "var(--ckpa-surface-subtle)"
                : isPositiveAnswer
                  ? "var(--ckpa-surface-subtle)"
                  : "var(--ckpa-status-hold-bg)",
            }}
          >
            <p
              style={{
                margin: 0,
                maxWidth: "68ch",
                whiteSpace: "pre-wrap",
                fontSize: 14.5,
                lineHeight: 1.65,
                color: "var(--ckpa-text-primary)",
              }}
            >
              {normalizedGuidance.trim()
                ? normalizedGuidance
                : pkg.hold_reason
                  ? `Hệ thống tạm dừng kết luận tự động (${normalizeVi(pkg.hold_reason)}). Vui lòng tra cứu trực tiếp tại Kho nguồn hoặc chuyển Chủ sở hữu chính sách.`
                  : "Chưa có hướng dẫn tự động từ kho chính sách hiệu lực cho yêu cầu này. Vui lòng đối chiếu Kho nguồn hoặc tạo phiếu chuyển xử lý."}
            </p>
          </div>

          {!isStale && pkg.citations.length > 0 && (
            <CitationChipStrip
              citations={pkg.citations}
              selectedPassageId={selectedPassageId}
              onSelectCitation={onSelectCitation}
              onHoverCitation={onHoverCitation}
            />
          )}
        </VStack>

        {/* Escalation route & uncertainty indicator */}
        <HStack justify="between" align="center" wrap="wrap" gap={2} data-testid="confidence-note">
          <Text type="supporting" color="secondary">
            <Text weight="semibold" color="primary">
              Mức độ chắc chắn:
            </Text>{" "}
            {confidenceText}
          </Text>
          <Token
            label={`Tuyến leo thang: ${formatReferralTarget(pkg.referral_target)}`}
            size="sm"
            color={pkg.referral_target ? "blue" : "default"}
          />
        </HStack>

        {pkg.missing_facts.length > 0 && (
          <div
            role="note"
            style={{
              padding: "10px 12px",
              borderRadius: 8,
              border: "1px solid var(--ckpa-status-hold-border)",
              backgroundColor: "var(--ckpa-status-hold-bg)",
              color: "var(--ckpa-status-hold-fg)",
              fontSize: 13,
              lineHeight: 1.5,
            }}
          >
            <strong>Điều kiện / thông tin cần bổ sung:</strong>{" "}
            {pkg.missing_facts.map((fact) => normalizeVi(fact)).join(" · ")}
          </div>
        )}
      </VStack>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Layer 2: DeterministicPolicyPlate (Code-locked 0% AI structured thresholds)
// ---------------------------------------------------------------------------
function formatOperatorSymbol(operator: string): string {
  const trimmed = normalizeVi(operator).trim();
  return OPERATOR_DISPLAY[trimmed] ?? trimmed;
}

function formatCriticalFieldValue(cf: CriticalFieldItem): string {
  const operator = formatOperatorSymbol(cf.operator);
  const value = normalizeVi(cf.value).trim();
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
        candidate === candidate.toUpperCase() &&
        dedupedSuffixes[existingIdx] !== dedupedSuffixes[existingIdx].toUpperCase()
      ) {
        dedupedSuffixes[existingIdx] = candidate;
      }
      continue;
    }
    dedupedSuffixes.push(candidate);
  }

  const valueLower = value.toLocaleLowerCase("vi-VN");
  const finalSuffixes = dedupedSuffixes.filter((suffix) => {
    const suffixLower = suffix.toLocaleLowerCase("vi-VN");
    return valueLower !== suffixLower && !valueLower.endsWith(` ${suffixLower}`);
  });

  return [operator, value, ...finalSuffixes].filter(Boolean).join(" ") || "—";
}

function CriticalFieldRow({
  cf,
  matchedCitation,
  onSelectCitation,
}: {
  cf: CriticalFieldItem;
  matchedCitation?: AnswerCitation;
  onSelectCitation?: (cit: AnswerCitation) => void;
}) {
  const charCount = criticalFieldUnicodeLength(cf);
  const exceedsLimit = charCount > MAX_FIELD_CHARS;
  const valueParts = formatCriticalFieldValue(cf);

  return (
    <TableRow>
      <TableCell>
        <VStack gap={0.5}>
          <Text weight="semibold">{normalizeVi(cf.field_name)}</Text>
          <span
            className="ckpa-mono tabular-nums"
            style={{ fontSize: 12, lineHeight: "18px", color: "var(--ckpa-text-muted)" }}
          >
            {cf.field_type} · {cf.field_id}
          </span>
          {exceedsLimit && (
            <StatusBadge
              variant="withdrawn"
              label={`Vượt giới hạn ${MAX_FIELD_CHARS} ký tự (${charCount})`}
              dot={false}
            />
          )}
        </VStack>
      </TableCell>
      <TableCell>
        <span
          className="ckpa-mono tabular-nums"
          title={`Toán tử gốc: ${cf.operator}`}
          style={{
            display: "inline-flex",
            alignItems: "center",
            padding: "2px 7px",
            borderRadius: 6,
            backgroundColor: "var(--ckpa-accent-soft)",
            border: "1px solid var(--ckpa-accent-border)",
            color: "var(--ckpa-accent-text)",
            fontSize: 12,
            fontWeight: 600,
            whiteSpace: "nowrap",
          }}
        >
          {valueParts || "—"}
        </span>
      </TableCell>
      <TableCell>
        <Text>{normalizeVi(cf.approval_role)}</Text>
      </TableCell>
      <TableCell>
        <span className="ckpa-mono tabular-nums" style={{ fontSize: 12 }}>
          {cf.time_limit ? normalizeVi(cf.time_limit) : "—"}
        </span>
      </TableCell>
      <TableCell>
        <Text>{cf.exception_condition ? normalizeVi(cf.exception_condition) : "—"}</Text>
      </TableCell>
      <TableCell>
        <Text>
          {cf.required_documents.length > 0
            ? cf.required_documents.map((doc) => normalizeVi(doc)).join(", ")
            : "—"}
        </Text>
      </TableCell>
      <TableCell>
        {matchedCitation && onSelectCitation ? (
          <button
            type="button"
            onClick={() => onSelectCitation(matchedCitation)}
            className="ckpa-mono tabular-nums"
            style={{
              padding: "2px 7px",
              borderRadius: 6,
              border: "1px solid var(--ckpa-border-hairline)",
              backgroundColor: "var(--ckpa-surface-subtle)",
              color: "var(--ckpa-accent-text)",
              fontSize: 12,
              fontWeight: 600,
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
          >
            {normalizeVi(cf.source_clause)}
          </button>
        ) : (
          <Code>{normalizeVi(cf.source_clause)}</Code>
        )}
      </TableCell>
    </TableRow>
  );
}

function DeterministicPolicyPlate({
  fields,
  citations,
  capWarning,
  isStale,
  onSelectCitation,
}: {
  fields: CriticalFieldItem[];
  citations: AnswerCitation[];
  capWarning?: string | null;
  isStale: boolean;
  onSelectCitation?: (cit: AnswerCitation) => void;
}) {
  const safeFields = isStale ? [] : fields;
  const shown = safeFields.slice(0, MAX_CRITICAL_FIELDS);
  const overflow = safeFields.length > MAX_CRITICAL_FIELDS;

  const citationByClause = useMemo(() => {
    const map = new Map<string, AnswerCitation>();
    for (const cit of citations) {
      map.set(normalizeVi(cit.clause_ref).trim().toLocaleLowerCase("vi-VN"), cit);
    }
    return map;
  }, [citations]);

  return (
    <SpotlightSurface
      className="ckpa-precision-card"
      style={{
        borderRadius: 12,
        padding: 16,
      }}
    >
      <section aria-label="Lớp 2: Thông số trọng yếu" data-testid="deterministic-policy-plate">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack align="center" wrap="wrap" gap={2}>
              <span
                aria-hidden="true"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  width: 24,
                  height: 24,
                  borderRadius: 6,
                  backgroundColor: "var(--ckpa-surface-subtle)",
                  border: "1px solid var(--ckpa-border-strong)",
                  color: "var(--ckpa-text-primary)",
                }}
              >
                <LockIcon width={13} height={13} />
              </span>
              <Heading level={2}>Thông số trọng yếu</Heading>
              <StatusBadge variant="approved" label="Khóa định lượng · 0% AI" />
            </HStack>
            <span
              className="ckpa-mono tabular-nums"
              style={{
                fontSize: 12,
                lineHeight: "18px",
                fontWeight: 600,
                padding: "2px 8px",
                borderRadius: 999,
                backgroundColor: "var(--ckpa-surface-subtle)",
                border: "1px solid var(--ckpa-border-hairline)",
                color: "var(--ckpa-text-secondary)",
              }}
            >
              {shown.length}/{MAX_CRITICAL_FIELDS} thông số
            </span>
          </HStack>

          <Text type="supporting" color="secondary">
            Giá trị ngưỡng, toán tử, đơn vị tiền tệ, thẩm quyền duyệt, SLA, hồ sơ và ngoại lệ được
            trích xuất nguyên bản từ cấu trúc chính sách (không qua suy luận AI).
          </Text>

          {!isStale && (capWarning || overflow) && (
            <Banner
              status="warning"
              collapsible={false}
              role="alert"
              title="Giới hạn hiển thị thông số"
              description={
                capWarning
                  ? normalizeVi(capWarning)
                  : `Số thông số (${safeFields.length}) vượt giới hạn hiển thị ${MAX_CRITICAL_FIELDS}.`
              }
            />
          )}

          {shown.length === 0 ? (
            <Text color="secondary">
              {isStale
                ? "Thông số trọng yếu đã được gỡ bỏ vì nguồn chính sách liên quan đã hết hiệu lực hoặc bị thu hồi."
                : "Không có thông số hoặc ngưỡng phê duyệt chuẩn hóa áp dụng cho câu hỏi này."}
            </Text>
          ) : (
            <ScrollableArea axis="inline" label="Bảng thông số trọng yếu chuẩn hóa">
              <Table density="compact" aria-label="Bảng thông số trọng yếu chuẩn hóa">
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Thông số</TableHeaderCell>
                    <TableHeaderCell>Ngưỡng · Toán tử</TableHeaderCell>
                    <TableHeaderCell>Thẩm quyền duyệt</TableHeaderCell>
                    <TableHeaderCell>Thời hạn SLA</TableHeaderCell>
                    <TableHeaderCell>Điều kiện ngoại lệ</TableHeaderCell>
                    <TableHeaderCell>Hồ sơ yêu cầu</TableHeaderCell>
                    <TableHeaderCell>Điều khoản</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((cf) => {
                    const matched = citationByClause.get(
                      normalizeVi(cf.source_clause).trim().toLocaleLowerCase("vi-VN")
                    );
                    return (
                      <CriticalFieldRow
                        key={cf.field_id}
                        cf={cf}
                        matchedCitation={matched}
                        onSelectCitation={onSelectCitation}
                      />
                    );
                  })}
                </TableBody>
              </Table>
            </ScrollableArea>
          )}
        </VStack>
      </section>
    </SpotlightSurface>
  );
}

// ---------------------------------------------------------------------------
// Layer 3: Trích dẫn nguyên văn liên kết (Scannable Cards -> Inspector / Drawer)
// ---------------------------------------------------------------------------
const CitationCard = memo(function CitationCard({
  cit,
  index,
  isHistorical,
  isSelected,
  onSelectCitation,
  onHoverCitation,
  onOpenEvidence,
}: {
  cit: AnswerCitation;
  index: number;
  isHistorical?: boolean;
  isSelected?: boolean;
  onSelectCitation?: (cit: AnswerCitation) => void;
  onHoverCitation?: (passageId: string | null) => void;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
}) {
  const viewerHref = `/evidence?passage_id=${encodeURIComponent(cit.passage_id)}${
    isHistorical ? "&allow_historical=true" : ""
  }`;

  return (
    <div
      onMouseEnter={() => onHoverCitation?.(cit.passage_id)}
      onMouseLeave={() => onHoverCitation?.(null)}
      style={{
        position: "relative",
        padding: "12px 14px",
        borderRadius: 10,
        border: `1px solid ${
          isSelected ? "var(--ckpa-accent-border)" : "var(--ckpa-border-hairline)"
        }`,
        backgroundColor: isSelected ? "var(--ckpa-accent-soft)" : "var(--ckpa-surface-base)",
        transition: "border-color 200ms cubic-bezier(0.22, 1, 0.36, 1), background-color 200ms cubic-bezier(0.22, 1, 0.36, 1)",
      }}
    >
      <VStack gap={2}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" gap={2} wrap="wrap">
            <button
              type="button"
              onClick={() => onSelectCitation?.(cit)}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: 0,
                border: "none",
                background: "transparent",
                color: "var(--ckpa-text-primary)",
                fontWeight: 600,
                fontSize: 13.5,
                cursor: onSelectCitation ? "pointer" : "default",
                textAlign: "start",
              }}
            >
              <span
                className="ckpa-mono tabular-nums"
                style={{
                  color: "var(--ckpa-accent-text)",
                  fontSize: 12,
                  fontWeight: 700,
                }}
              >
                [{index + 1}]
              </span>
              <span>{normalizeVi(cit.title)}</span>
            </button>
            <span
              className="ckpa-mono tabular-nums"
              style={{
                fontSize: 12,
                lineHeight: "18px",
                fontWeight: 600,
                padding: "2px 6px",
                borderRadius: 5,
                backgroundColor: "var(--ckpa-surface-subtle)",
                border: "1px solid var(--ckpa-border-hairline)",
                color: "var(--ckpa-text-secondary)",
              }}
            >
              {normalizeVi(cit.clause_ref)} · tr.{cit.page_number}
            </span>
          </HStack>

          <HStack align="center" gap={1}>
            {onOpenEvidence && (
              <Button
                label="Xem chứng cứ"
                variant="secondary"
                size="sm"
                data-testid="open-evidence-drawer"
                onClick={() => onOpenEvidence(cit.passage_id, cit.quoted_text)}
              />
            )}
            <IconButton
              icon={<Icon icon={ExternalLinkIcon} size="sm" />}
              variant="ghost"
              size="sm"
              href={viewerHref}
              label={`Mở toàn trang ${normalizeVi(cit.title)} trong Kho nguồn`}
              tooltip="Mở toàn trang trong Kho nguồn"
            />
          </HStack>
        </HStack>

        <HStack wrap="wrap" gap={1.5}>
          <span
            className="ckpa-mono tabular-nums"
            style={{
              fontSize: 12,
              lineHeight: "18px",
              padding: "1px 6px",
              borderRadius: 4,
              backgroundColor: "var(--ckpa-surface-subtle)",
              color: "var(--ckpa-text-secondary)",
            }}
          >
            {cit.document_id} · v:{cit.document_version_id}
          </span>
          <span
            className="ckpa-mono tabular-nums"
            style={{
              fontSize: 12,
              lineHeight: "18px",
              padding: "1px 6px",
              borderRadius: 4,
              backgroundColor: "var(--ckpa-surface-subtle)",
              color: "var(--ckpa-text-secondary)",
            }}
          >
            Hiệu lực: {cit.effective_date ? formatVnDate(cit.effective_date) : "Theo ngày áp dụng"}
          </span>
          {cit.owner && (
            <Token label={`Chủ sở hữu: ${normalizeVi(cit.owner)}`} size="sm" />
          )}
        </HStack>

        {cit.quoted_text && (
          <figure
            style={{
              margin: 0,
              padding: "9px 12px",
              borderRadius: "0 8px 8px 0",
              borderInlineStart: `3px solid ${
                isSelected ? "var(--ckpa-accent)" : "var(--ckpa-border-strong)"
              }`,
              backgroundColor: "var(--ckpa-surface-subtle)",
            }}
          >
            <figcaption
              className="ckpa-mono tabular-nums"
              style={{
                display: "flex",
                alignItems: "center",
                gap: 5,
                marginBottom: 4,
                fontSize: 12,
                lineHeight: "18px",
                fontWeight: 600,
                color: "var(--ckpa-text-muted)",
              }}
            >
              <FileTextIcon width={11} height={11} />
              <span>
                NGUYÊN VĂN · {normalizeVi(cit.clause_ref)} · tr.{cit.page_number}
              </span>
            </figcaption>
            <p
              style={{
                margin: 0,
                fontSize: 13,
                lineHeight: 1.55,
                color: "var(--ckpa-text-primary)",
              }}
            >
              {normalizeVi(cit.quoted_text)}
            </p>
          </figure>
        )}
      </VStack>
    </div>
  );
});

function Layer3Citations({
  citations,
  verbatimQuotes,
  status,
  isHistorical,
  selectedPassageId,
  onSelectCitation,
  onHoverCitation,
  onOpenEvidence,
}: {
  citations: AnswerCitation[];
  verbatimQuotes: string[];
  status: AnswerPackage["status"];
  isHistorical: boolean;
  selectedPassageId?: string | null;
  onSelectCitation?: (cit: AnswerCitation) => void;
  onHoverCitation?: (passageId: string | null) => void;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
}) {
  const isStale = status === "stale";
  const safeCitations = isStale ? [] : citations;
  const shown = safeCitations.slice(0, MAX_CITATIONS);
  const overflow = safeCitations.length > MAX_CITATIONS;

  const citationQuoteSet = new Set(
    shown.map((cit) => normalizeVi(cit.quoted_text).trim()).filter(Boolean)
  );
  const rawExtraQuotes = isStale
    ? []
    : verbatimQuotes
        .map((q) => normalizeVi(q))
        .filter((q) => q.trim().length > 0 && !citationQuoteSet.has(q.trim()));
  const seenExtraQuotes = new Map<string, number>();
  const extraQuotes = rawExtraQuotes.map((quote) => {
    const base = `${quote.slice(0, 48)}-${quote.length}`;
    const occ = (seenExtraQuotes.get(base) ?? 0) + 1;
    seenExtraQuotes.set(base, occ);
    return { key: occ > 1 ? `${base}-${occ}` : base, quote };
  });

  return (
    <Card
      padding={4}
      aria-label="Lớp 3: Trích dẫn nguyên văn liên kết"
      className="ckpa-precision-card"
      style={{ borderRadius: 12 }}
    >
      <VStack gap={3}>
        <HStack justify="between" align="center" gap={2}>
          <Heading level={2}>Trích dẫn nguyên văn liên kết</Heading>
          <Token label={`${shown.length}/${MAX_CITATIONS} nguồn`} size="sm" />
        </HStack>

        {overflow && (
          <Banner
            status="warning"
            collapsible={false}
            role="alert"
            title="Giới hạn trích dẫn"
            description={`Có ${citations.length} đoạn liên quan; chỉ hiển thị ${MAX_CITATIONS} đoạn ưu tiên cao nhất.`}
          />
        )}

        {shown.length === 0 ? (
          <Text color="secondary" data-testid="no-citations-notice">
            {getEmptyCitationMessage(status)}
          </Text>
        ) : (
          <VStack gap={2}>
            {shown.map((cit, idx) => (
              <CitationCard
                key={`${cit.passage_id}-${cit.document_version_id}`}
                cit={cit}
                index={idx}
                isHistorical={isHistorical}
                isSelected={selectedPassageId === cit.passage_id}
                onSelectCitation={onSelectCitation}
                onHoverCitation={onHoverCitation}
                onOpenEvidence={onOpenEvidence}
              />
            ))}
          </VStack>
        )}

        {extraQuotes.length > 0 && (
          <VStack gap={2} data-testid="verbatim-quotes-box">
            {shown.length > 0 && <Divider />}
            <Text type="supporting" weight="semibold" color="secondary">
              Đoạn trích nguyên văn bổ sung (không chỉnh sửa câu chữ)
            </Text>
            {extraQuotes.map(({ key, quote }) => (
              <figure
                key={key}
                style={{
                  margin: 0,
                  padding: "10px 12px",
                  borderRadius: "0 8px 8px 0",
                  borderInlineStart: "3px solid var(--ckpa-border-strong)",
                  backgroundColor: "var(--ckpa-surface-subtle)",
                }}
              >
                <p style={{ margin: 0, fontSize: 13, lineHeight: 1.55 }}>{quote}</p>
              </figure>
            ))}
          </VStack>
        )}
      </VStack>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Collapsible Technical Metadata & 9 X-CKPA-* Telemetry Headers Strip
// ---------------------------------------------------------------------------
function TelemetryMetadataCollapsible({
  pkg,
  o1Enabled,
}: {
  pkg: AnswerPackage;
  o1Enabled: boolean;
}) {
  const dims = parseScopeDimensions(pkg);
  const telemetry: AnswerTelemetry | undefined = pkg.telemetry;

  return (
    <Card
      padding={3}
      style={{
        backgroundColor: "var(--ckpa-surface-subtle)",
        border: "1px solid var(--ckpa-border-hairline)",
        borderRadius: 10,
      }}
    >
      <Collapsible
        defaultIsOpen={false}
        data-testid="answer-telemetry-collapsible"
        trigger={
          <HStack align="center" wrap="wrap" gap={2}>
            <Text type="supporting" weight="semibold">
              Thông số kỹ thuật & Telemetry (X-CKPA-*)
            </Text>
            <Code color="secondary">{pkg.task_id}</Code>
            {telemetry?.prompt_version && <Token label={telemetry.prompt_version} size="sm" />}
            {telemetry?.silent_truncation === true && (
              <StatusBadge variant="hold" label="Cắt ngắn nguồn" dot={false} />
            )}
          </HStack>
        }
      >
        <VStack gap={3}>
          <Divider />

          <HStack wrap="wrap" align="center" gap={1.5} aria-label="Phạm vi áp dụng 6 chiều">
            <Text type="supporting" weight="semibold" color="secondary">
              Phạm vi 6 chiều:
            </Text>
            {SCOPE_DIMENSION_KEYS.map((key) => {
              const rawVal = dims[key] ?? "unspecified";
              const isMatched = rawVal !== "unspecified";
              const dimLabel = SCOPE_DIMENSION_LABELS_VI[key] ?? key;
              const valLabel = formatScopeValueVi(rawVal);
              return (
                <Token
                  key={key}
                  label={`${dimLabel}: ${valLabel}`}
                  size="sm"
                  color={isMatched ? "default" : "red"}
                />
              );
            })}
          </HStack>

          {!o1Enabled && (
            <HStack align="center" gap={1.5}>
              <Text type="supporting" color="secondary">
                Hồ sơ khách hàng (Option O1): Đang tắt (Phạm vi chuẩn · 0 hồ sơ CRM)
              </Text>
              <InfoTip
                className="ckpa-touch-target"
                style={{ padding: 4 }}
                label="Giải thích chế độ Phạm vi chuẩn Base Scope"
                content="Ở Phạm vi chuẩn (Base Scope), hệ thống không nhập hoặc đính kèm hồ sơ khách hàng từ CRM. Thẻ O1 chỉ hiển thị khi Option O1 được kích hoạt có kiểm soát."
              />
            </HStack>
          )}

          <MetadataList columns={2} label={{ position: "top" }}>
            <MetadataListItem label="Mã ca / Mã kết quả">
              <Code>
                {pkg.task_id} · {pkg.answer_id}
              </Code>
            </MetadataListItem>
            <MetadataListItem label="X-Request-ID / Lượt gọi LLM">
              <Code>
                {telemetry?.request_id ?? UNAVAILABLE_LABEL} · {pkg.llm_calls_used} lượt
              </Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Input-Tokens">
              <Code>
                {telemetry?.input_tokens != null
                  ? telemetry.input_tokens.toLocaleString("vi-VN")
                  : UNAVAILABLE_LABEL}
              </Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Output-Tokens">
              <Code>
                {telemetry?.output_tokens != null
                  ? telemetry.output_tokens.toLocaleString("vi-VN")
                  : UNAVAILABLE_LABEL}
              </Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Estimated-Cost-Vnd">
              <Code>{formatCostVnd(telemetry?.estimated_cost_vnd)}</Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Prompt-Version">
              <Code>{telemetry?.prompt_version ?? UNAVAILABLE_LABEL}</Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Guidance-Length-Status">
              <Code>{telemetry?.guidance_length_status ?? UNAVAILABLE_LABEL}</Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Silent-Truncation">
              <Code>{formatBoolTelemetry(telemetry?.silent_truncation)}</Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Repair-Attempted">
              <Code>{formatBoolTelemetry(telemetry?.repair_attempted)}</Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Dropped-Passages">
              <Code>
                {telemetry
                  ? telemetry.dropped_passages.length > 0
                    ? telemetry.dropped_passages.join(", ")
                    : "0"
                  : UNAVAILABLE_LABEL}
              </Code>
            </MetadataListItem>
            <MetadataListItem label="X-CKPA-Stage-Timings-Ms">
              <Code>{formatStageTimings(telemetry?.stage_timings_ms)}</Code>
            </MetadataListItem>
          </MetadataList>
        </VStack>
      </Collapsible>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Compact Icon Action Bar + Expandable KNW 01 Flag Panel (NO forbidden CTAs)
// ---------------------------------------------------------------------------
function CompactActionBar({
  pkg,
  onFlag,
  onReferral,
  onRegenerate,
  referralSubmitting,
  regenerating,
}: {
  pkg: AnswerPackage;
  onFlag: (reason: FeedbackReason, comment: string) => Promise<void>;
  onReferral?: () => Promise<void>;
  onRegenerate?: () => void;
  referralSubmitting?: boolean;
  regenerating?: boolean;
}) {
  const { showToast } = useToast();
  const [copied, setCopied] = useState(false);
  const [copying, setCopying] = useState(false);
  const [flagOpen, setFlagOpen] = useState(false);
  const [reason, setReason] = useState<FeedbackReason>("missing_exception");
  const [comment, setComment] = useState("");
  const [sendingFlag, setSendingFlag] = useState(false);
  const [flagError, setFlagError] = useState<string | null>(null);
  const [localReferralBusy, setLocalReferralBusy] = useState(false);

  const flagBusyRef = useRef(false);
  const referralBusyRef = useRef(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    setFlagOpen(false);
    setComment("");
    setFlagError(null);
    setCopied(false);
  }, [pkg.answer_id]);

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

  const isStale = pkg.status === "stale";
  const isReferralBusy = Boolean(referralSubmitting) || localReferralBusy;
  const flagPiiHits = comment.trim() ? detectSuspectedPii(comment) : [];

  async function handleCopyInternalSummary() {
    if (copying || isStale) return;
    const text = buildVersionedInternalCopyText(pkg);
    if (!text) return;
    setCopying(true);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Trình duyệt không hỗ trợ sao chép nhanh.");
      }
      await navigator.clipboard.writeText(text);
      setCopied(true);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 2000);
      showToast({
        message: "Đã sao chép bản tóm tắt nội bộ kèm ngày và phiên bản nguồn.",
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

  return (
    <VStack gap={2} aria-label="Thao tác nhanh trên câu trả lời">
      <HStack justify="between" align="center" wrap="wrap" gap={2}>
        <HStack align="center" gap={2}>
          {!isStale && (
            <span className="ckpa-chat-tool-slot">
              <IconButton
                icon={<Icon icon={copied ? CheckCircleIcon : CopyIcon} size="sm" />}
                variant="ghost"
                size="sm"
                className="ckpa-touch-target"
                label="Sao chép tóm tắt tham khảo nội bộ"
                tooltip={copied ? "Đã sao chép kèm phiên bản" : "Sao chép kèm ngày & phiên bản"}
                isDisabled={copying}
                data-testid="copy-internal-summary"
                onClick={() => void handleCopyInternalSummary()}
              />
            </span>
          )}

          <span className="ckpa-chat-tool-slot">
            <IconButton
              icon={<Icon icon={FlagIcon} size="sm" />}
              variant={flagOpen ? "secondary" : "ghost"}
              size="sm"
              className="ckpa-touch-target"
              label={flagOpen ? "Đóng báo lỗi nội dung (Esc)" : "Báo lỗi nội dung (KNW 01)"}
              tooltip={flagOpen ? "Đóng báo lỗi (Esc)" : "Báo lỗi nội dung (KNW 01)"}
              data-testid="knw01-flag-button"
              onClick={() => {
                setFlagOpen((prev) => !prev);
                setFlagError(null);
              }}
            />
          </span>

          {onReferral && (
            <span className="ckpa-chat-tool-slot">
              <IconButton
                icon={<Icon icon={SendIcon} size="sm" />}
                variant="ghost"
                size="sm"
                className="ckpa-touch-target"
                label={`Chuyển xử lý tới ${formatReferralTarget(pkg.referral_target ?? "policy_owner")}`}
                tooltip={`Chuyển xử lý (${formatReferralTarget(pkg.referral_target ?? "policy_owner")})`}
                isLoading={isReferralBusy}
                isDisabled={isReferralBusy}
                data-testid="inline-referral-button"
                onClick={() => void handleReferralClick()}
              />
            </span>
          )}

          {onRegenerate && (
            <span className="ckpa-chat-tool-slot">
              <IconButton
                icon={<Icon icon={RefreshIcon} size="sm" />}
                variant="ghost"
                size="sm"
                className="ckpa-touch-target"
                label="Tạo lại câu trả lời với nguồn mới nhất"
                tooltip="Tạo lại câu trả lời với nguồn mới nhất"
                isLoading={Boolean(regenerating)}
                isDisabled={Boolean(regenerating)}
                data-testid="inline-regenerate-button"
                onClick={onRegenerate}
              />
            </span>
          )}
        </HStack>

        <HStack align="center" gap={1.5} aria-label="Lưu ý sử dụng nội bộ">
          <Text type="supporting" color="secondary">
            Hướng dẫn nội bộ — không thay thế phê duyệt hay thực thi giao dịch.
          </Text>
          <InfoTip
            className="ckpa-touch-target"
            style={{ padding: 4 }}
            label="Chi tiết quy định sử dụng nội bộ (KNW 02)"
            content={
              normalizeVi(pkg.internal_use_warning).trim() ||
              "Tài liệu nội bộ SongNhat. Không gửi trực tiếp cho khách hàng; kiểm tra nguồn hiệu lực và thẩm quyền trước khi thực thi."
            }
          />
        </HStack>
      </HStack>

      {flagOpen && (
        <Card
          padding={3}
          aria-label="Biểu mẫu báo lỗi nội dung KNW 01"
          className="ckpa-precision-card"
          style={{ borderRadius: 10 }}
        >
          <VStack gap={3}>
            <Grid columns={{ minWidth: 220 }} gap={3}>
              <Selector
                label="Lý do phản hồi (KNW 01)"
                options={KNW01_FLAG_OPTIONS}
                value={reason}
                isDisabled={sendingFlag}
                onChange={(val) => {
                  if (val) setReason(val as FeedbackReason);
                }}
              />
              <TextArea
                label="Mô tả chi tiết (tối thiểu 3 ký tự)"
                rows={2}
                placeholder="Ví dụ: Điều khoản 3.2 về ngoại lệ khách hàng VIP chưa được liệt kê..."
                value={comment}
                isDisabled={sendingFlag}
                onChange={(val) => setComment(val)}
                maxLength={2000}
              />
            </Grid>

            {flagPiiHits.length > 0 && (
              <Banner
                status="warning"
                collapsible={false}
                role="alert"
                data-testid="flag-pii-warning"
                title={`Lưu ý bảo mật dữ liệu (SEC 02): phát hiện ${flagPiiHits.join(", ")}`}
                description="Vui lòng ẩn danh SĐT, email hoặc CCCD/MST trước khi gửi."
              />
            )}

            {flagError && (
              <Banner
                status="error"
                collapsible={false}
                role="alert"
                title="Không thể gửi phản hồi"
                description={flagError}
              />
            )}

            <HStack gap={2}>
              <Button
                label={sendingFlag ? "Đang gửi..." : "Gửi phản hồi"}
                variant="destructive"
                size="sm"
                isLoading={sendingFlag}
                isDisabled={sendingFlag || comment.trim().length < 3}
                onClick={() => void handleSubmitFlag()}
              />
              <Button
                label="Hủy"
                variant="secondary"
                size="sm"
                isDisabled={sendingFlag}
                onClick={() => {
                  setFlagOpen(false);
                  setFlagError(null);
                }}
              />
            </HStack>
          </VStack>
        </Card>
      )}
    </VStack>
  );
}

// ---------------------------------------------------------------------------
// Main Component: AnswerPackageRenderer
// ---------------------------------------------------------------------------
export interface AnswerPackageRendererProps {
  pkg: AnswerPackage;
  onKNW01Flag: (reason: FeedbackReason, comment: string) => Promise<void>;
  onReferral?: () => Promise<void>;
  onRegenerate?: () => void;
  referralSubmitting?: boolean;
  regenerating?: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
  /** Currently selected citation passage ID for synchronized split-pane highlighting */
  selectedPassageId?: string | null;
  onSelectCitation?: (cit: AnswerCitation) => void;
  onHoverCitation?: (passageId: string | null) => void;
  /** Override to force-display O1 state; defaults to pkg.o1_enabled */
  showO1?: boolean;
}

const AnswerPackageRenderer = memo(function AnswerPackageRenderer({
  pkg,
  onKNW01Flag,
  onReferral,
  onRegenerate,
  referralSubmitting = false,
  regenerating = false,
  onOpenEvidence,
  selectedPassageId = null,
  onSelectCitation,
  onHoverCitation,
  showO1,
}: AnswerPackageRendererProps) {
  const prefersReduced = useReducedMotion();
  const o1Enabled = showO1 ?? Boolean(pkg.o1_enabled || pkg.o1_record);
  const isSevereState =
    pkg.status === "stale" || pkg.status === "hold" || pkg.status === "hold_and_refer";

  const content = (
    <VStack as="article" gap={3} aria-label="Chi tiết câu trả lời">
      <Layer1GuidanceSummary
        pkg={pkg}
        o1Enabled={o1Enabled}
        selectedPassageId={selectedPassageId}
        onSelectCitation={onSelectCitation}
        onHoverCitation={onHoverCitation}
        onReferral={onReferral}
        referralSubmitting={referralSubmitting}
      />

      <DeterministicPolicyPlate
        fields={pkg.status === "stale" ? [] : pkg.critical_fields}
        citations={pkg.status === "stale" ? [] : pkg.citations}
        capWarning={pkg.status === "stale" ? null : pkg.critical_field_cap_warning}
        isStale={pkg.status === "stale"}
        onSelectCitation={onSelectCitation}
      />

      <Layer3Citations
        citations={pkg.citations}
        verbatimQuotes={pkg.verbatim_quotes}
        status={pkg.status}
        isHistorical={pkg.is_historical}
        selectedPassageId={selectedPassageId}
        onSelectCitation={onSelectCitation}
        onHoverCitation={onHoverCitation}
        onOpenEvidence={onOpenEvidence}
      />

      <CompactActionBar
        pkg={pkg}
        onFlag={onKNW01Flag}
        onReferral={onReferral}
        onRegenerate={onRegenerate}
        referralSubmitting={referralSubmitting}
        regenerating={regenerating}
      />

      <TelemetryMetadataCollapsible pkg={pkg} o1Enabled={o1Enabled} />
    </VStack>
  );

  // Severe alerts (withdrawn/stale/hold) fade cleanly with zero vertical bounce.
  if (isSevereState) {
    return (
      <motion.div
        key={pkg.answer_id}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: prefersReduced ? 0.01 : 0.22, ease: EASE_PRECISION }}
      >
        {content}
      </motion.div>
    );
  }

  // KNW-04: Unified post-verification reveal as one block (zero streaming tokens).
  return (
    <PrecisionFade key={pkg.answer_id} y={8} duration={0.38}>
      {content}
    </PrecisionFade>
  );
});

export default AnswerPackageRenderer;
