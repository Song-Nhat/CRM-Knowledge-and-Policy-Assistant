"use client";

/**
 * Chat Workspace (/chat) — SongNhat CKPA Flagship Split-Pane Ask & Evidence Workspace
 * Desktop (>= 1024px): Resizable 58/42 split-pane (pointer drag + keyboard arrows + dbl-click reset)
 * Tablet/Mobile (< 1024px): Animated tab switcher ("Câu trả lời" | "Nguồn đối chiếu") + EvidenceDrawer
 * Preserves INV-02 (fail-closed clear), INV-03/KNW-04 (5-stage non-streaming verification),
 * INV-06 (60s + focus/visibility revalidation), KNW-02 internal guidance, and Base vs O1 gating.
 */

import { motion, useReducedMotion } from "motion/react";
import { useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { ChatComposer } from "@astryxdesign/core/Chat";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import AnswerPackageRenderer from "../../components/AnswerPackageRenderer";
import { ChatDatePopover } from "../../components/chat/ChatDatePopover";
import {
  ChatScopePopover,
  type ScopeDimensionOption,
  type ScopeDimKey,
} from "../../components/chat/ChatScopePopover";
import { SyncVerificationStepper } from "../../components/chat/SyncVerificationStepper";
import EffortBar from "../../components/EffortBar";
import EvidenceDrawer from "../../components/EvidenceDrawer";
import {
  AlertTriangleIcon,
  BookIcon,
  CalendarIcon,
  ExternalLinkIcon,
  FileTextIcon,
  HistoryIcon,
  LockIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  ShieldAlertIcon,
  ShieldIcon,
} from "../../components/icons";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { useEffortTimer } from "../../hooks/useEffortTimer";
import { useStaleRevalidation, type RevalidationContext } from "../../hooks/useStaleRevalidation";
import {
  ApiError,
  askFollowUpQuestion,
  askPolicyQuestion,
  createLocalReferral,
  formatApiError,
  getSelectionScopeOptions,
  getStoredUserProfile,
  regenerateAnswerPackage,
  submitKNW01Flag,
  subscribeAuthChange,
  verifyAnswerCurrentState,
  type UserProfile,
} from "../../lib/api";
import {
  detectSuspectedPii,
  formatScopeValueVi,
  formatVnDate,
  normalizeVi,
  SCOPE_DIMENSION_LABELS_VI,
} from "../../lib/format";
import { EASE_PRECISION, PrecisionFade, SPRING_SNAPPY, SpotlightSurface } from "../../lib/motion";
import type {
  AnswerCitation,
  AnswerPackage,
  FeedbackReason,
  PolicyFamily,
} from "../../types/answer";

const FUTURE_PREVIEW_ROLES = new Set(["administrator", "steward", "policy_owner"]);

const STALE_GUIDANCE_MESSAGE =
  "Nội dung hướng dẫn trước đó đã bị vô hiệu hóa vì nguồn chính sách vừa thay đổi hoặc bị thu hồi. Vui lòng tạo lại câu trả lời để kiểm tra nguồn hiệu lực hiện tại.";

const DEFAULT_SPLIT_PCT = 58;
const MIN_SPLIT_PCT = 42;
const MAX_SPLIT_PCT = 74;

const DEFAULT_SCOPE_DIMS: Record<ScopeDimKey, string> = {
  company: "SN",
  branch: "all",
  role: "all",
  customer_category: "all",
  product: "all",
  transaction_scope: "all",
};

const SCOPE_DIM_KEYS: ScopeDimKey[] = [
  "company",
  "branch",
  "role",
  "customer_category",
  "product",
  "transaction_scope",
];

const DEFAULT_SCOPE = SCOPE_DIM_KEYS.map((k) => `${k}:${DEFAULT_SCOPE_DIMS[k]}`).join(";");

function buildFallbackScopeDimensions(): ScopeDimensionOption[] {
  return SCOPE_DIM_KEYS.map((key) => {
    const def = DEFAULT_SCOPE_DIMS[key];
    const baseValues = key === "company" ? ["SN", "all"] : ["all"];
    return {
      key,
      label: SCOPE_DIMENSION_LABELS_VI[key] ?? key,
      defaultValue: def,
      options: baseValues.map((val) => ({ value: val, label: formatScopeValueVi(val) })),
    };
  });
}

const SAMPLE_QUESTIONS: { label: string; query: string }[] = [
  {
    label: "Chiết khấu 12% B2B",
    query: "Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?",
  },
  {
    label: "Đổi mới lỗi 7 ngày",
    query: "Quy trình bảo hành đổi trả sản phẩm lỗi trong 7 ngày đầu cần chứng từ và thẩm quyền nào?",
  },
  {
    label: "Xuất dữ liệu KH",
    query: "Nhân viên kinh doanh cần điều kiện và phê duyệt gì khi xuất dữ liệu khách hàng từ CRM?",
  },
  {
    label: "Ngoại lệ báo giá VIP",
    query: "Trường hợp xin ngoại lệ thời hạn thanh toán cho khách hàng VIP cần chuyển đầu mối nào xử lý?",
  },
];

function parseScope(scopeStr: string): Record<ScopeDimKey, string> {
  const result: Record<ScopeDimKey, string> = { ...DEFAULT_SCOPE_DIMS };
  for (const part of scopeStr.split(";")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const sepIdx = trimmed.indexOf(":");
    if (sepIdx <= 0) continue;
    const key = trimmed.slice(0, sepIdx).trim() as ScopeDimKey;
    const val = trimmed.slice(sepIdx + 1).trim();
    if (key in result && val) {
      result[key] = val;
    }
  }
  return result;
}

function buildScope(dims: Record<ScopeDimKey, string>): string {
  return SCOPE_DIM_KEYS.map((key) => `${key}:${dims[key]}`).join(";");
}

function detectPolicyFamily(pkg: AnswerPackage): PolicyFamily {
  const q = pkg.original_question.toLowerCase();
  if (q.includes("báo giá") || q.includes("chiết khấu") || q.includes("duyệt")) {
    return "commercial_quoting_approval";
  }
  if (q.includes("bảo hành") || q.includes("sửa chữa") || q.includes("warranty")) {
    return "service_warranty_routing";
  }
  return "customer_info_handling";
}

function clampSplitPct(next: number): number {
  return Math.max(MIN_SPLIT_PCT, Math.min(MAX_SPLIT_PCT, next));
}

/** Sync ?q= query parameter from CommandPalette without blocking static prerender. */
function QueryPrefillSync({ onPrefill }: { onPrefill: (q: string) => void }) {
  const searchParams = useSearchParams();
  const qParam = searchParams.get("q");
  const lastPrefilledRef = useRef<string | null>(null);

  useEffect(() => {
    const trimmed = qParam?.trim();
    if (!trimmed || trimmed === lastPrefilledRef.current) return;
    lastPrefilledRef.current = trimmed;
    onPrefill(trimmed.slice(0, 2000));
  }, [qParam, onPrefill]);

  return null;
}

// ---------------------------------------------------------------------------
// Context Pill Bar (Governing Date UTC+7, 6D Scope Summary, Base vs O1 Toggle)
// ---------------------------------------------------------------------------
function QueryContextPills({
  governingDate,
  activeScopeCount,
  allowFuture,
  o1Enabled,
  onClearDate,
}: {
  governingDate: string;
  activeScopeCount: number;
  allowFuture: boolean;
  o1Enabled: boolean;
  onClearDate: () => void;
}) {
  const modeButtonBase: React.CSSProperties = {
    display: "inline-flex",
    alignItems: "center",
    gap: 4,
    minHeight: 26,
    padding: "2px 9px",
    borderRadius: 999,
    border: "1px solid transparent",
    fontSize: 11.5,
    fontWeight: 600,
    lineHeight: "16px",
    whiteSpace: "nowrap",
  };

  return (
    <div
      className="ckpa-context-strip"
      role="group"
      aria-label="Ngữ cảnh tra cứu hiện tại"
      data-testid="chat-context-pills"
    >
      <span
        className="ckpa-context-pill ckpa-mono tabular-nums"
        data-active={Boolean(governingDate) ? "true" : "false"}
      >
        <CalendarIcon width={12} height={12} />
        {governingDate ? formatVnDate(governingDate) : "Hôm nay"} (UTC+7)
        {governingDate && (
          <button
            type="button"
            onClick={onClearDate}
            aria-label="Đặt lại ngày hiệu lực về hôm nay"
            style={{
              border: "none",
              background: "transparent",
              color: "inherit",
              cursor: "pointer",
              padding: "0 2px",
              fontSize: 12,
              lineHeight: 1,
            }}
          >
            ×
          </button>
        )}
      </span>

      <span
        className="ckpa-context-pill"
        data-active={activeScopeCount > 0 || allowFuture ? "true" : "false"}
      >
        <ShieldIcon width={12} height={12} />
        Phạm vi 6D: {activeScopeCount > 0 ? `${activeScopeCount} bộ lọc` : "Mặc định (SN)"}
      </span>

      {allowFuture && (
        <StatusBadge variant="scheduled" label="Xem trước chờ hiệu lực" dot={false} />
      )}

      {/* Base vs O1 Toggle — O1 strictly disabled/gated unless backend enables O1 */}
      <Tooltip
        content={
          o1Enabled
            ? "Option O1 đang được máy chủ cho phép cho gói trả lời này."
            : "Tùy chọn O1 đang bị khóa (Phạm vi chuẩn · 0 hồ sơ CRM). Chỉ bật khi cấu hình ENABLE_O1_CONTEXT_IMPORT được kích hoạt."
        }
      >
        <div
          className="ckpa-mode-toggle"
          role="group"
          aria-label="Chế độ hồ sơ khách hàng"
          data-testid="base-o1-toggle"
        >
          <button
            type="button"
            aria-pressed={!o1Enabled}
            style={{
              ...modeButtonBase,
              backgroundColor: !o1Enabled ? "var(--ckpa-surface-base)" : "transparent",
              borderColor: !o1Enabled ? "var(--ckpa-border-hairline)" : "transparent",
              color: !o1Enabled ? "var(--ckpa-text-primary)" : "var(--ckpa-text-secondary)",
              cursor: "default",
            }}
          >
            Base
          </button>
          <button
            type="button"
            disabled={!o1Enabled}
            aria-disabled={!o1Enabled}
            aria-pressed={o1Enabled}
            data-testid="o1-mode-toggle-button"
            style={{
              ...modeButtonBase,
              backgroundColor: o1Enabled ? "var(--ckpa-status-effective-bg)" : "transparent",
              borderColor: o1Enabled ? "var(--ckpa-status-effective-border)" : "transparent",
              color: o1Enabled ? "var(--ckpa-status-effective-fg)" : "var(--ckpa-text-muted)",
              cursor: o1Enabled ? "default" : "not-allowed",
            }}
          >
            {!o1Enabled && <LockIcon width={11} height={11} />}
            O1
          </button>
        </div>
      </Tooltip>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Right Pane: Side-by-Side Evidence Inspector
// ---------------------------------------------------------------------------
function EvidenceInspectorPane({
  answer,
  loading,
  errorMessage,
  governingDate,
  scopeDims,
  selectedPassageId,
  hoveredPassageId,
  onSelectPassage,
  onOpenDrawer,
}: {
  answer: AnswerPackage | null;
  loading: boolean;
  errorMessage: string | null;
  governingDate: string;
  scopeDims: Record<ScopeDimKey, string>;
  selectedPassageId: string | null;
  hoveredPassageId: string | null;
  onSelectPassage: (cit: AnswerCitation) => void;
  onOpenDrawer: (passageId: string, quotedText?: string) => void;
}) {
  const prefersReduced = useReducedMotion();
  const cardRefs = useRef<Record<string, HTMLElement | null>>({});

  useEffect(() => {
    if (!selectedPassageId) return;
    const target = cardRefs.current[selectedPassageId];
    if (!target) return;
    target.scrollIntoView({
      block: "nearest",
      behavior: prefersReduced ? "auto" : "smooth",
    });
  }, [prefersReduced, selectedPassageId]);

  const effectiveDateDisplay = answer?.governing_date
    ? formatVnDate(answer.governing_date)
    : governingDate
      ? formatVnDate(governingDate)
      : "Hôm nay";

  const matchedScopeEntries = useMemo(() => {
    const sourceDims =
      answer?.scope_matched_dimensions && Object.keys(answer.scope_matched_dimensions).length > 0
        ? answer.scope_matched_dimensions
        : scopeDims;
    return SCOPE_DIM_KEYS.map((key) => ({
      key,
      label: SCOPE_DIMENSION_LABELS_VI[key] ?? key,
      rawValue: sourceDims[key] ?? "unspecified",
    }));
  }, [answer, scopeDims]);

  const isStale = answer?.status === "stale";
  const o1Active = Boolean(answer?.o1_enabled && answer?.o1_record);
  const citations = useMemo(
    () => (answer && !isStale ? answer.citations : []),
    [answer, isStale]
  );
  const droppedPassages = answer?.telemetry?.dropped_passages ?? [];
  const hasTruncation = answer?.telemetry?.silent_truncation === true;
  const hasSnapshotWarning =
    answer?.snapshot_age_hours != null && answer.snapshot_age_hours > 25;

  const citationQuoteSet = useMemo(
    () => new Set(citations.map((cit) => normalizeVi(cit.quoted_text).trim()).filter(Boolean)),
    [citations]
  );
  const extraQuotes = useMemo(() => {
    if (!answer || isStale) return [];
    return answer.verbatim_quotes
      .map((q) => normalizeVi(q))
      .filter((q) => q.trim().length > 0 && !citationQuoteSet.has(q.trim()));
  }, [answer, citationQuoteSet, isStale]);

  return (
    <aside
      aria-label="Khung đối chiếu nguồn và chứng cứ"
      data-testid="evidence-inspector"
      className="ckpa-inspector-panel"
    >
      <div className="ckpa-inspector-header">
        <HStack justify="between" align="center" gap={2} wrap="wrap">
          <HStack align="center" gap={2}>
            <span
              aria-hidden="true"
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 26,
                height: 26,
                borderRadius: 7,
                backgroundColor: "var(--ckpa-accent-soft)",
                border: "1px solid var(--ckpa-accent-border)",
                color: "var(--ckpa-accent)",
              }}
            >
              <BookIcon width={14} height={14} />
            </span>
            <VStack gap={0}>
              <Text weight="semibold">Đối chiếu nguồn & Chứng cứ</Text>
              <span
                className="ckpa-mono tabular-nums"
                style={{ fontSize: 11, color: "var(--ckpa-text-muted)" }}
              >
                {citations.length > 0
                  ? `${citations.length} trích dẫn xác minh`
                  : "Chưa có đoạn trích"}
              </span>
            </VStack>
          </HStack>

          <Button
            label="Kho nguồn"
            variant="ghost"
            size="sm"
            href="/evidence"
            icon={<Icon icon={ExternalLinkIcon} size="xsm" />}
          />
        </HStack>
      </div>

      <div className="ckpa-inspector-body">
        <VStack gap={3}>
          {/* Query Context Snapshot */}
          <div className="ckpa-inspector-context-card">
            <VStack gap={2}>
              <HStack justify="between" align="center" wrap="wrap" gap={2}>
                <span
                  style={{
                    fontSize: 11.5,
                    fontWeight: 600,
                    letterSpacing: "0.02em",
                    textTransform: "uppercase",
                    color: "var(--ckpa-text-muted)",
                  }}
                >
                  Ngữ cảnh truy vấn
                </span>
                <span
                  className="ckpa-mono tabular-nums"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                    fontSize: 11.5,
                    fontWeight: 600,
                    color: answer?.is_historical
                      ? "var(--ckpa-status-superseded-fg)"
                      : answer?.is_future_preview
                        ? "var(--ckpa-status-scheduled-fg)"
                        : "var(--ckpa-text-primary)",
                  }}
                >
                  {answer?.is_historical ? (
                    <HistoryIcon width={12} height={12} />
                  ) : (
                    <CalendarIcon width={12} height={12} />
                  )}
                  {effectiveDateDisplay} (UTC+7)
                </span>
              </HStack>

              <HStack wrap="wrap" gap={1.5}>
                {matchedScopeEntries.map((item) => (
                  <span
                    key={item.key}
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 4,
                      padding: "2px 7px",
                      borderRadius: 5,
                      border: `1px solid ${
                        item.rawValue === "unspecified"
                          ? "var(--ckpa-status-hold-border)"
                          : "var(--ckpa-border-hairline)"
                      }`,
                      backgroundColor:
                        item.rawValue === "unspecified"
                          ? "var(--ckpa-status-hold-bg)"
                          : "var(--ckpa-surface-base)",
                      color:
                        item.rawValue === "unspecified"
                          ? "var(--ckpa-status-hold-fg)"
                          : "var(--ckpa-text-secondary)",
                      fontSize: 11,
                      lineHeight: "16px",
                    }}
                  >
                    <strong>{item.label}:</strong> {formatScopeValueVi(item.rawValue)}
                  </span>
                ))}
              </HStack>

              {/* Selected Record (O1 only — NEVER render customer record in Base mode) */}
              {o1Active && answer?.o1_record ? (
                <div
                  style={{
                    marginTop: 4,
                    padding: "8px 10px",
                    borderRadius: 8,
                    border: "1px solid var(--ckpa-status-effective-border)",
                    backgroundColor: "var(--ckpa-status-effective-bg)",
                    fontSize: 12,
                  }}
                >
                  <HStack justify="between" align="center" gap={2} wrap="wrap">
                    <strong style={{ color: "var(--ckpa-status-effective-fg)" }}>
                      Hồ sơ đính kèm (O1)
                    </strong>
                    <span className="ckpa-mono">{answer.o1_record.customer_id}</span>
                  </HStack>
                  <Text type="supporting" color="secondary">
                    Hạng: {normalizeVi(answer.o1_record.customer_tier)}
                    {answer.o1_record.assigned_branch
                      ? ` · ${formatScopeValueVi(answer.o1_record.assigned_branch)}`
                      : ""}
                    {answer.o1_record.assigned_company
                      ? ` · ${formatScopeValueVi(answer.o1_record.assigned_company)}`
                      : ""}
                  </Text>
                </div>
              ) : (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    fontSize: 11.5,
                    color: "var(--ckpa-text-muted)",
                  }}
                >
                  <LockIcon width={12} height={12} />
                  <span>Chế độ Phạm vi chuẩn (Base) — 0 hồ sơ khách hàng đính kèm.</span>
                </div>
              )}
            </VStack>
          </div>

          {/* Source Access & Freshness Warnings */}
          {isStale && (
            <div
              role="alert"
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                border: "1px solid var(--ckpa-status-withdrawn-border)",
                backgroundColor: "var(--ckpa-status-withdrawn-bg)",
                color: "var(--ckpa-status-withdrawn-fg)",
                fontSize: 12.5,
                lineHeight: 1.5,
              }}
            >
              <HStack align="center" gap={1.5}>
                <ShieldAlertIcon width={14} height={14} />
                <strong>Nguồn đã thu hồi hoặc thay đổi</strong>
              </HStack>
              <p style={{ margin: "4px 0 0" }}>
                Toàn bộ trích dẫn đã bị gỡ khỏi khung đối chiếu theo cơ chế fail-closed.
              </p>
            </div>
          )}

          {!isStale && (droppedPassages.length > 0 || hasTruncation || hasSnapshotWarning) && (
            <div
              role="alert"
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                border: "1px solid var(--ckpa-status-hold-border)",
                backgroundColor: "var(--ckpa-status-hold-bg)",
                color: "var(--ckpa-status-hold-fg)",
                fontSize: 12.5,
                lineHeight: 1.5,
              }}
            >
              <HStack align="center" gap={1.5}>
                <AlertTriangleIcon width={14} height={14} />
                <strong>Cảnh báo truy cập & độ mới nguồn</strong>
              </HStack>
              <ul style={{ margin: "4px 0 0", paddingInlineStart: 16 }}>
                {hasSnapshotWarning && (
                  <li>
                    Ảnh chụp dữ liệu đã cũ ({answer?.snapshot_age_hours} giờ &gt; 25 giờ).
                  </li>
                )}
                {hasTruncation && (
                  <li>Một phần nguồn dài đã bị cắt ngắn khi tổng hợp.</li>
                )}
                {droppedPassages.length > 0 && (
                  <li>
                    Đoạn bị loại do quyền hoặc hết hiệu lực:{" "}
                    <span className="ckpa-mono">{droppedPassages.join(", ")}</span>
                  </li>
                )}
              </ul>
            </div>
          )}

          {/* Body state */}
          {loading ? (
            <div
              style={{
                padding: "20px 16px",
                borderRadius: 10,
                border: "1px dashed var(--ckpa-border-hairline)",
                backgroundColor: "var(--ckpa-surface-subtle)",
                textAlign: "center",
              }}
            >
              <VStack gap={1.5} align="center">
                <LockIcon
                  width={18}
                  height={18}
                  style={{ color: "var(--ckpa-accent)" }}
                />
                <Text weight="semibold">Đang khóa và xác thực nguồn</Text>
                <Text type="supporting" color="secondary">
                  Không hiển thị trích dẫn tạm trước khi bước 05/05 hoàn tất (KNW-04).
                </Text>
              </VStack>
            </div>
          ) : errorMessage && !answer ? (
            <div
              style={{
                padding: "20px 16px",
                borderRadius: 10,
                border: "1px solid var(--ckpa-status-withdrawn-border)",
                backgroundColor: "var(--ckpa-status-withdrawn-bg)",
                color: "var(--ckpa-status-withdrawn-fg)",
                fontSize: 13,
                lineHeight: 1.5,
              }}
            >
              <strong>Không có nguồn đã xác minh</strong>
              <p style={{ margin: "4px 0 0" }}>
                Phiên tra cứu gặp lỗi nên toàn bộ trích dẫn trước đó đã bị xóa (fail-closed).
              </p>
            </div>
          ) : citations.length === 0 ? (
            <div
              style={{
                padding: "24px 16px",
                borderRadius: 10,
                border: "1px dashed var(--ckpa-border-hairline)",
                backgroundColor: "var(--ckpa-surface-base)",
                textAlign: "center",
              }}
            >
              <VStack gap={1.5} align="center">
                <FileTextIcon
                  width={18}
                  height={18}
                  style={{ color: "var(--ckpa-text-muted)" }}
                />
                <Text type="supporting" color="secondary">
                  {isStale
                    ? "Trích dẫn bị ẩn vì nguồn hết hiệu lực."
                    : "Chưa có đoạn văn bản gốc nào được trích dẫn cho câu trả lời này."}
                </Text>
              </VStack>
            </div>
          ) : (
            <VStack gap={3}>
              {citations.map((cit, idx) => {
                const isSelected = selectedPassageId === cit.passage_id;
                const isHovered = hoveredPassageId === cit.passage_id;
                const isHighlighted = isSelected || isHovered;
                const viewerHref = `/evidence?passage_id=${encodeURIComponent(cit.passage_id)}${
                  answer?.is_historical ? "&allow_historical=true" : ""
                }`;

                return (
                  <article
                    key={`${cit.passage_id}-${cit.document_version_id}`}
                    ref={(el) => {
                      cardRefs.current[cit.passage_id] = el;
                    }}
                    onClick={() => onSelectPassage(cit)}
                    data-testid={`inspector-citation-${cit.passage_id}`}
                    data-selected={isSelected ? "true" : "false"}
                    className="ckpa-inspector-quote-card"
                    style={{
                      borderColor: isSelected
                        ? "var(--ckpa-accent)"
                        : isHovered
                          ? "var(--ckpa-accent-border)"
                          : "var(--ckpa-border-hairline)",
                      backgroundColor: isSelected
                        ? "var(--ckpa-accent-soft)"
                        : "var(--ckpa-surface-base)",
                    }}
                  >
                    {isSelected && (
                      <motion.span
                        layoutId="ckpa-evidence-active-rail"
                        transition={prefersReduced ? { duration: 0.01 } : SPRING_SNAPPY}
                        aria-hidden="true"
                        className="ckpa-inspector-active-rail"
                      />
                    )}

                    <VStack gap={2}>
                      <HStack justify="between" align="start" gap={2}>
                        <HStack align="center" gap={1.5} wrap="wrap">
                          <span
                            className="ckpa-mono tabular-nums"
                            style={{
                              fontSize: 11.5,
                              fontWeight: 700,
                              color: isHighlighted
                                ? "var(--ckpa-accent-text)"
                                : "var(--ckpa-text-secondary)",
                            }}
                          >
                            [{idx + 1}]
                          </span>
                          <span
                            style={{
                              fontSize: 13,
                              fontWeight: 600,
                              lineHeight: "18px",
                              color: "var(--ckpa-text-primary)",
                            }}
                          >
                            {normalizeVi(cit.title)}
                          </span>
                        </HStack>

                        <HStack align="center" gap={1}>
                          <IconButton
                            icon={<Icon icon={ExternalLinkIcon} size="xsm" />}
                            variant="ghost"
                            size="sm"
                            href={viewerHref}
                            label={`Mở ${normalizeVi(cit.title)} trong Kho nguồn`}
                            tooltip="Mở trong Kho nguồn"
                          />
                        </HStack>
                      </HStack>

                      {/* Monospace clause / page / version tag */}
                      <div
                        className="ckpa-mono tabular-nums"
                        style={{
                          display: "flex",
                          flexWrap: "wrap",
                          gap: 6,
                          fontSize: 11,
                          lineHeight: "16px",
                          color: "var(--ckpa-text-secondary)",
                        }}
                      >
                        <span className="ckpa-inspector-meta-tag">
                          {normalizeVi(cit.clause_ref)} · tr.{cit.page_number}
                        </span>
                        <span className="ckpa-inspector-meta-tag">
                          {cit.document_id} · v:{cit.document_version_id}
                        </span>
                        <span className="ckpa-inspector-meta-tag">
                          Hiệu lực:{" "}
                          {cit.effective_date
                            ? formatVnDate(cit.effective_date)
                            : effectiveDateDisplay}
                        </span>
                      </div>

                      {/* Verbatim quote — visually distinct from AI guidance prose */}
                      {cit.quoted_text && (
                        <blockquote
                          style={{
                            margin: 0,
                            padding: "10px 12px",
                            borderRadius: "0 8px 8px 0",
                            borderInlineStart: `3px solid ${
                              isHighlighted ? "var(--ckpa-accent)" : "var(--ckpa-border-strong)"
                            }`,
                            backgroundColor: isSelected
                              ? "var(--ckpa-surface-base)"
                              : "var(--ckpa-surface-subtle)",
                            boxShadow: isSelected
                              ? "inset 0 0 0 1px var(--ckpa-accent-border)"
                              : "none",
                            fontSize: 12.5,
                            lineHeight: 1.6,
                            color: "var(--ckpa-text-primary)",
                            whiteSpace: "pre-wrap",
                          }}
                        >
                          {normalizeVi(cit.quoted_text)}
                        </blockquote>
                      )}

                      <HStack justify="end">
                        <Button
                          label="Xem toàn bộ"
                          variant="secondary"
                          size="sm"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenDrawer(cit.passage_id, cit.quoted_text);
                          }}
                        />
                      </HStack>
                    </VStack>
                  </article>
                );
              })}

              {extraQuotes.length > 0 && (
                <VStack gap={2}>
                  <span
                    style={{
                      fontSize: 11.5,
                      fontWeight: 600,
                      color: "var(--ckpa-text-muted)",
                    }}
                  >
                    Đoạn trích nguyên văn bổ sung
                  </span>
                  {extraQuotes.map((quote, idx) => (
                    <blockquote
                      key={idx}
                      style={{
                        margin: 0,
                        padding: "10px 12px",
                        borderRadius: "0 8px 8px 0",
                        borderInlineStart: "3px solid var(--ckpa-border-strong)",
                        backgroundColor: "var(--ckpa-surface-subtle)",
                        fontSize: 12.5,
                        lineHeight: 1.6,
                        color: "var(--ckpa-text-primary)",
                      }}
                    >
                      {quote}
                    </blockquote>
                  ))}
                </VStack>
              )}
            </VStack>
          )}
        </VStack>
      </div>
    </aside>
  );
}

// ---------------------------------------------------------------------------
// Main Page Component: ChatWorkspacePage
// ---------------------------------------------------------------------------
export default function ChatWorkspacePage() {
  const prefersReduced = useReducedMotion();
  const { showToast } = useToast();
  const {
    taskId: effortTaskId,
    phase: effortPhase,
    lookupSeconds,
    verifySeconds,
    startLookup,
    markAnswerArrived,
    markLogged,
    flushAndReadSeconds,
    resetCase,
  } = useEffortTimer();
  const effortPhaseRef = useRef(effortPhase);
  const effortTaskIdRef = useRef(effortTaskId);
  effortPhaseRef.current = effortPhase;
  effortTaskIdRef.current = effortTaskId;

  const [question, setQuestion] = useState("");
  const [submittedQuestion, setSubmittedQuestion] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const [followUpMode, setFollowUpMode] = useState(false);
  const [governingDate, setGoverningDate] = useState("");
  const [scope, setScope] = useState(DEFAULT_SCOPE);
  const [scopeDimensions, setScopeDimensions] = useState<ScopeDimensionOption[]>(() =>
    buildFallbackScopeDimensions()
  );
  const [showRawScope, setShowRawScope] = useState(false);
  const [allowFuture, setAllowFuture] = useState(false);

  const [drawerPassageId, setDrawerPassageId] = useState<string | null>(null);
  const [drawerHighlightText, setDrawerHighlightText] = useState<string | null>(null);
  const [selectedPassageId, setSelectedPassageId] = useState<string | null>(null);
  const [hoveredPassageId, setHoveredPassageId] = useState<string | null>(null);

  // Split-pane & responsive tab state
  const [splitPct, setSplitPct] = useState<number>(DEFAULT_SPLIT_PCT);
  const [mobileTab, setMobileTab] = useState<"answer" | "evidence">("answer");
  const splitContainerRef = useRef<HTMLDivElement>(null);
  const draggingSplitRef = useRef(false);
  const currentSplitRef = useRef(DEFAULT_SPLIT_PCT);

  const [answer, setAnswer] = useState<AnswerPackage | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);
  const [referralSubmitting, setReferralSubmitting] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);

  const answerRef = useRef<AnswerPackage | null>(null);
  const reqSeqRef = useRef(0);
  const caseResetSeqRef = useRef(0);
  const queryBusyRef = useRef(false);
  const referralBusyRef = useRef(false);
  const activeAbortRef = useRef<AbortController | null>(null);
  answerRef.current = answer;

  useEffect(() => {
    const syncAuth = () => setProfile(getStoredUserProfile());
    syncAuth();
    return subscribeAuthChange(syncAuth);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void getSelectionScopeOptions()
      .then((res) => {
        if (cancelled || !Array.isArray(res?.dimensions) || res.dimensions.length === 0) return;
        setScopeDimensions((prev) =>
          prev.map((dim) => {
            const remote = res.dimensions.find((item) => item.key === dim.key);
            if (!remote || !Array.isArray(remote.options) || remote.options.length === 0) {
              return dim;
            }
            return {
              key: dim.key,
              label: remote.label_vi || dim.label,
              options: remote.options.map((opt) => ({
                value: opt.value,
                label: opt.label_vi || formatScopeValueVi(opt.value),
              })),
              defaultValue: dim.defaultValue,
            };
          })
        );
      })
      .catch(() => {
        // Keep minimal fallback if scope-options endpoint is unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const canPreviewFuture = Boolean(
    profile?.roles.some((role) => FUTURE_PREVIEW_ROLES.has(role))
  );

  useEffect(() => {
    if (!canPreviewFuture && allowFuture) {
      setAllowFuture(false);
    }
  }, [canPreviewFuture, allowFuture]);

  useEffect(() => {
    return () => {
      activeAbortRef.current?.abort();
      activeAbortRef.current = null;
    };
  }, []);

  // Advance 5-stage KNW-04 synchronous verification stepper while waiting for POST /answer.
  useEffect(() => {
    if (!loading) {
      setLoadingStep(0);
      return;
    }
    setLoadingStep(0);
    const timers = [
      setTimeout(() => setLoadingStep(1), 500),
      setTimeout(() => setLoadingStep(2), 1250),
      setTimeout(() => setLoadingStep(3), 2150),
      setTimeout(() => setLoadingStep(4), 3100),
    ];
    return () => {
      timers.forEach((t) => clearTimeout(t));
    };
  }, [loading]);

  // Auto-select first citation when a fresh verified AnswerPackage arrives.
  useEffect(() => {
    if (!answer || answer.status === "stale" || answer.citations.length === 0) {
      setSelectedPassageId(null);
      return;
    }
    setSelectedPassageId((prev) =>
      prev && answer.citations.some((c) => c.passage_id === prev)
        ? prev
        : answer.citations[0].passage_id
    );
  }, [answer]);

  // Shared INV-06 active-view stale revalidation (60s + focus + visibilitychange).
  const checkCitedPassagesStillValid = useCallback(
    async (ctx: RevalidationContext) => {
      const current = answerRef.current;
      if (!current || current.status === "stale" || current.citations.length === 0) {
        return;
      }
      try {
        const verification = await verifyAnswerCurrentState(current);
        if (ctx.isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        if (!verification.is_valid || verification.stale) {
          const reason =
            verification.errors.join(" ") ||
            "Nguồn chính sách đã thay đổi trong lúc trang đang mở.";
          setDrawerPassageId(null);
          setDrawerHighlightText(null);
          setSelectedPassageId(null);
          setAnswer((prev) =>
            prev && prev.answer_id === current.answer_id
              ? {
                  ...prev,
                  status: "stale",
                  guidance_text: STALE_GUIDANCE_MESSAGE,
                  citations: [],
                  verbatim_quotes: [],
                  critical_fields: [],
                  critical_field_cap_warning: null,
                  missing_facts: [],
                  uncertainty_note: null,
                  o1_record: null,
                  hold_reason: reason,
                }
              : prev
          );
          setErrorMessage(
            "Nguồn chính sách hoặc quyền truy cập vừa thay đổi. Không sử dụng hướng dẫn cũ; vui lòng tra cứu lại."
          );
          showToast({
            tone: "warning",
            message: "Nguồn chính sách liên quan đã thay đổi — kết quả được đánh dấu hết hiệu lực.",
          });
        }
      } catch (err) {
        if (ctx.isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        const message =
          err instanceof ApiError && err.status === 409
            ? "Nguồn chính sách vừa bị thu hồi (HTTP 409)."
            : "Không thể xác minh trạng thái nguồn hiện tại.";
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setSelectedPassageId(null);
        setAnswer((prev) =>
          prev && prev.answer_id === current.answer_id
            ? {
                ...prev,
                status: "stale",
                guidance_text: STALE_GUIDANCE_MESSAGE,
                citations: [],
                verbatim_quotes: [],
                critical_fields: [],
                critical_field_cap_warning: null,
                missing_facts: [],
                uncertainty_note: null,
                o1_record: null,
                hold_reason: message,
              }
            : prev
        );
        setErrorMessage(`${message} Tạm ngưng sử dụng hướng dẫn cũ và tra cứu lại.`);
      }
    },
    [showToast]
  );

  useStaleRevalidation({
    enabled: Boolean(answer && answer.status !== "stale" && answer.citations.length > 0),
    onRevalidate: checkCitedPassagesStillValid,
  });

  const runQuery = useCallback(
    async (mode: "ask" | "follow_up" | "regenerate", explicitQuestion?: string) => {
      const rawText = explicitQuestion !== undefined ? explicitQuestion : question;
      const trimmedQuestion = rawText.trim().slice(0, 2000);
      if (trimmedQuestion.length < 2 || queryBusyRef.current) return;
      queryBusyRef.current = true;

      const reqId = ++reqSeqRef.current;
      const continuingTaskId =
        mode === "ask"
          ? undefined
          : taskId ?? answerRef.current?.task_id ?? effortTaskIdRef.current ?? undefined;

      if (mode === "ask" && effortPhaseRef.current === "verify") {
        resetCase();
      }
      startLookup(continuingTaskId);

      setSubmittedQuestion(trimmedQuestion);
      setLoading(true);
      setErrorMessage(null);
      setMobileTab("answer");
      const startedAt = performance.now();

      const payload = {
        question: trimmedQuestion,
        task_id: continuingTaskId,
        governing_date: governingDate || undefined,
        scope,
        allow_future_preview: canPreviewFuture ? allowFuture : false,
      };

      activeAbortRef.current?.abort();
      const controller = new AbortController();
      activeAbortRef.current = controller;

      try {
        const pkg =
          mode === "follow_up"
            ? await askFollowUpQuestion(payload, controller.signal)
            : mode === "regenerate"
              ? await regenerateAnswerPackage(payload, controller.signal)
              : await askPolicyQuestion(payload, controller.signal);

        if (reqId !== reqSeqRef.current) return;
        setLastLatencyMs(Math.round(performance.now() - startedAt));
        setAnswer(pkg);
        setTaskId(pkg.task_id);
        setFollowUpMode(true);
        setQuestion("");
        markAnswerArrived(pkg.task_id);
      } catch (err) {
        if ((err instanceof Error && err.name === "AbortError") || controller.signal.aborted) {
          return;
        }
        if (reqId !== reqSeqRef.current) return;
        setLastLatencyMs(Math.round(performance.now() - startedAt));
        const friendlyError = formatApiError(
          err,
          "Không thể kết nối máy chủ kiểm định chính sách. Vui lòng thử lại."
        );
        // INV-02 fail-closed: clear prior answer and open drawer whenever a query fails.
        setAnswer(null);
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setSelectedPassageId(null);
        setErrorMessage(friendlyError);
        setFollowUpMode(false);
        resetCase();
      } finally {
        if (activeAbortRef.current === controller) {
          activeAbortRef.current = null;
        }
        if (reqId === reqSeqRef.current) {
          queryBusyRef.current = false;
          setLoading(false);
        }
      }
    },
    [
      allowFuture,
      canPreviewFuture,
      governingDate,
      markAnswerArrived,
      question,
      resetCase,
      scope,
      startLookup,
      taskId,
    ]
  );

  const handleStopQuery = useCallback(() => {
    activeAbortRef.current?.abort();
    activeAbortRef.current = null;
    queryBusyRef.current = false;
    setLoading(false);
    setLoadingStep(0);
  }, []);

  const handleNewCase = useCallback(() => {
    activeAbortRef.current?.abort();
    activeAbortRef.current = null;
    reqSeqRef.current += 1;
    caseResetSeqRef.current += 1;
    queryBusyRef.current = false;
    referralBusyRef.current = false;
    setReferralSubmitting(false);
    setLoading(false);
    setLoadingStep(0);
    answerRef.current = null;
    setAnswer(null);
    setSubmittedQuestion(null);
    setTaskId(undefined);
    setFollowUpMode(false);
    setQuestion("");
    setGoverningDate("");
    setAllowFuture(false);
    setScope(DEFAULT_SCOPE);
    setShowRawScope(false);
    setErrorMessage(null);
    setLastLatencyMs(null);
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
    setSelectedPassageId(null);
    setHoveredPassageId(null);
    setMobileTab("answer");
    effortPhaseRef.current = "idle";
    effortTaskIdRef.current = null;
    resetCase();
  }, [resetCase]);

  // Global keyboard shortcuts: Alt+N (new case), Esc (close EvidenceDrawer).
  useEffect(() => {
    const onGlobalKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.altKey && !event.ctrlKey && !event.metaKey && event.key.toLowerCase() === "n") {
        event.preventDefault();
        handleNewCase();
        return;
      }
      if (event.key === "Escape" && drawerPassageId) {
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [drawerPassageId, handleNewCase]);

  const handleComposerSubmit = useCallback(
    (value: string) => {
      const mode = followUpMode && Boolean(taskId ?? answerRef.current?.task_id) ? "follow_up" : "ask";
      void runQuery(mode, value);
    },
    [followUpMode, runQuery, taskId]
  );

  const handleComposerKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        if (!loading && question.trim().length >= 2) {
          handleComposerSubmit(question);
        }
      }
    },
    [handleComposerSubmit, loading, question]
  );

  const handleOpenEvidence = useCallback((passageId: string, quotedText?: string) => {
    setSelectedPassageId(passageId);
    setDrawerPassageId(passageId);
    setDrawerHighlightText(quotedText ?? null);
  }, []);

  const handleCloseEvidence = useCallback(() => {
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
  }, []);

  const handleSelectCitation = useCallback((cit: AnswerCitation) => {
    setSelectedPassageId(cit.passage_id);
  }, []);

  const handleReferral = useCallback(async () => {
    const current = answerRef.current;
    if (!current || referralBusyRef.current) return;

    const startResetSeq = caseResetSeqRef.current;
    referralBusyRef.current = true;
    setReferralSubmitting(true);
    setErrorMessage(null);

    try {
      const safeTaskId = current.task_id.trim().slice(0, 64) || "TASK-UNKNOWN";
      const rawSummary = normalizeVi(current.original_question).trim().slice(0, 2000);
      const safeSummary =
        rawSummary.length >= 5
          ? rawSummary
          : `Yêu cầu chính sách: ${rawSummary || safeTaskId}`;
      const rawTarget = current.referral_target?.trim() || "policy_owner";
      const normalizedHoldReason = current.hold_reason
        ? normalizeVi(current.hold_reason).trim()
        : "";
      const ticket = await createLocalReferral({
        task_id: safeTaskId,
        answer_package_id: current.answer_id.trim() || undefined,
        owner_role: rawTarget.slice(0, 64),
        target_owner: rawTarget.slice(0, 128),
        policy_family: detectPolicyFamily(current),
        question_summary: safeSummary,
        hold_reason: normalizedHoldReason ? normalizedHoldReason.slice(0, 512) : undefined,
        minimal_context: {
          governing_date: current.governing_date,
          scope: current.scope,
          status: current.status,
        },
      });
      if (startResetSeq !== caseResetSeqRef.current) return;
      showToast({
        tone: "success",
        message: `Đã tạo phiếu chuyển xử lý nội bộ (${ticket.id}).`,
      });
    } catch (err) {
      if (startResetSeq !== caseResetSeqRef.current) return;
      const msg = formatApiError(err, "Không thể tạo phiếu chuyển xử lý. Vui lòng thử lại.");
      setErrorMessage(msg);
      showToast({ tone: "error", message: msg });
    } finally {
      if (startResetSeq === caseResetSeqRef.current) {
        referralBusyRef.current = false;
        setReferralSubmitting(false);
      }
    }
  }, [showToast]);

  const handleRegenerate = useCallback(() => {
    const current = answerRef.current;
    const regenQuestion = question.trim() || current?.original_question || submittedQuestion || "";
    if (regenQuestion.trim().length < 2) return;
    void runQuery("regenerate", regenQuestion);
  }, [question, runQuery, submittedQuestion]);

  const handleKNW01Flag = useCallback(
    async (reason: FeedbackReason, comment: string) => {
      const current = answerRef.current;
      if (!current) return;
      await submitKNW01Flag({
        task_id: current.task_id,
        answer_package_id: current.answer_id,
        reason,
        comment,
      });
      showToast({
        tone: "success",
        message: "Đã ghi nhận phản hồi và chuyển tới Quản lý tri thức.",
      });
    },
    [showToast]
  );

  // Resizable Split-Pane Handle (zero per-pixel React state updates during drag)
  const applySplitDom = useCallback((pct: number) => {
    const clamped = clampSplitPct(pct);
    currentSplitRef.current = clamped;
    splitContainerRef.current?.style.setProperty("--ckpa-split-pct", `${clamped}%`);
  }, []);

  const handleSplitPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      event.preventDefault();
      draggingSplitRef.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
    },
    []
  );

  const handleSplitPointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (!draggingSplitRef.current) return;
      const container = splitContainerRef.current;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pct = ((event.clientX - rect.left) / rect.width) * 100;
      applySplitDom(pct);
    },
    [applySplitDom]
  );

  const handleSplitPointerUp = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (!draggingSplitRef.current) return;
    draggingSplitRef.current = false;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    setSplitPct(Math.round(currentSplitRef.current));
  }, []);

  const handleSplitKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      const step = event.shiftKey ? 5 : 2;
      let next: number | null = null;
      if (event.key === "ArrowLeft") next = currentSplitRef.current - step;
      if (event.key === "ArrowRight") next = currentSplitRef.current + step;
      if (event.key === "Home") next = MIN_SPLIT_PCT;
      if (event.key === "End") next = MAX_SPLIT_PCT;
      if (next !== null) {
        event.preventDefault();
        const clamped = clampSplitPct(next);
        applySplitDom(clamped);
        setSplitPct(Math.round(clamped));
      }
    },
    [applySplitDom]
  );

  const handleSplitDoubleClick = useCallback(() => {
    applySplitDom(DEFAULT_SPLIT_PCT);
    setSplitPct(DEFAULT_SPLIT_PCT);
  }, [applySplitDom]);

  const handlePrefillQuestion = useCallback((prefill: string) => {
    setQuestion(prefill);
    setErrorMessage(null);
  }, []);

  const scopeDims = useMemo(() => parseScope(scope), [scope]);
  const nonDefaultScopeChips = useMemo(
    () =>
      SCOPE_DIM_KEYS.filter((key) => scopeDims[key] !== DEFAULT_SCOPE_DIMS[key]).map((key) => ({
        key,
        label: `${SCOPE_DIMENSION_LABELS_VI[key] ?? key}: ${formatScopeValueVi(scopeDims[key])}`,
      })),
    [scopeDims]
  );

  const piiMatches = detectSuspectedPii(question);
  const activeTaskId = answer?.task_id ?? taskId ?? effortTaskId ?? undefined;
  const hasActiveCase = Boolean(answer || activeTaskId || errorMessage || loading);
  const isIndependentEvaluator = Boolean(profile?.roles.includes("independent_evaluator"));
  const displayedUserQuestion = answer?.original_question ?? submittedQuestion;
  const o1Enabled = Boolean(answer?.o1_enabled);
  const citationCount = answer && answer.status !== "stale" ? answer.citations.length : 0;

  const hasDrawerChips =
    nonDefaultScopeChips.length > 0 ||
    Boolean(governingDate) ||
    allowFuture ||
    (followUpMode && Boolean(activeTaskId)) ||
    piiMatches.length > 0;

  const isIdle = !loading && !answer && !errorMessage;

  const commandBar = (
    <VStack onKeyDown={handleComposerKeyDown} width="100%" gap={2}>
      <div className="ckpa-composer-shell">
        <ChatComposer
          value={question}
          onChange={(val) => setQuestion(val.slice(0, 2000))}
          onSubmit={handleComposerSubmit}
          onStop={handleStopQuery}
          isStopShown={loading}
          elevation="low"
          placeholder={
            followUpMode && activeTaskId
              ? "Nhập câu hỏi làm rõ tiếp theo..."
              : "Nhập câu hỏi chính sách..."
          }
          drawer={
            hasDrawerChips ? (
              <VStack gap={2}>
                {piiMatches.length > 0 && (
                  <Banner
                    status="error"
                    collapsible={false}
                    role="alert"
                    data-testid="client-pii-warning"
                    title={`Phát hiện dữ liệu nhạy cảm (${piiMatches.join(", ")})`}
                    description="Vui lòng ẩn danh SĐT, email hoặc CCCD/MST trước khi gửi câu hỏi (SEC 02)."
                  />
                )}

                <HStack wrap="wrap" align="center" gap={1.5}>
                  {followUpMode && activeTaskId && (
                    <Token
                      label={`Hỏi tiếp ca: ${activeTaskId}`}
                      size="sm"
                      color="blue"
                      onRemove={() => setFollowUpMode(false)}
                    />
                  )}
                  {governingDate && (
                    <Token
                      label={`Ngày: ${formatVnDate(governingDate)}`}
                      size="sm"
                      color="teal"
                      onRemove={() => setGoverningDate("")}
                    />
                  )}
                  {allowFuture && (
                    <Token
                      label="Xem trước hiệu lực"
                      size="sm"
                      color="orange"
                      onRemove={() => setAllowFuture(false)}
                    />
                  )}
                  {nonDefaultScopeChips.map((chip) => (
                    <Token
                      key={chip.key}
                      label={chip.label}
                      size="sm"
                      onRemove={() =>
                        setScope(
                          buildScope({
                            ...scopeDims,
                            [chip.key]: DEFAULT_SCOPE_DIMS[chip.key],
                          })
                        )
                      }
                    />
                  ))}
                </HStack>
              </VStack>
            ) : undefined
          }
          footerActions={
            <HStack align="center" gap={2} wrap="wrap">
              <ChatScopePopover
                scope={scope}
                defaultScope={DEFAULT_SCOPE}
                scopeDims={scopeDims}
                scopeDimensions={scopeDimensions}
                showRawScope={showRawScope}
                onChangeScope={setScope}
                onChangeDimension={(key, value) =>
                  setScope(buildScope({ ...scopeDims, [key]: value }))
                }
                onToggleRawScope={setShowRawScope}
                canPreviewFuture={canPreviewFuture}
                allowFuture={allowFuture}
                onChangeAllowFuture={setAllowFuture}
                onResetScope={() => {
                  setScope(DEFAULT_SCOPE);
                  setAllowFuture(false);
                  setShowRawScope(false);
                }}
                activeFilterCount={nonDefaultScopeChips.length}
                isDisabled={loading}
              />

              <ChatDatePopover
                governingDate={governingDate}
                onChangeGoverningDate={setGoverningDate}
                isDisabled={loading}
              />

              <span className="ckpa-chat-tool-slot">
                <InfoTip
                  label="Quy định bảo mật thông tin khách hàng (SEC 02)"
                  content="Không nhập SĐT, email, CCCD/MST hoặc số tài khoản ngân hàng vào câu hỏi. Kết quả chỉ hiển thị sau khi đối soát đồng bộ nguồn hiệu lực (KNW-04, stream=false)."
                />
              </span>

              {answer && activeTaskId && !loading && (
                <span className="ckpa-chat-tool-slot">
                  <IconButton
                    icon={<Icon icon={RefreshIcon} size="sm" />}
                    variant="ghost"
                    size="sm"
                    label="Tạo lại câu trả lời với nguồn mới nhất"
                    tooltip="Tạo lại câu trả lời hiện tại"
                    onClick={handleRegenerate}
                  />
                </span>
              )}
            </HStack>
          }
          sendActions={
            <HStack align="center" gap={1.5}>
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {question.length}/2000
              </Text>
              <span className="ckpa-chat-kbd-hint">
                <Kbd keys="Ctrl+Enter" />
              </span>
            </HStack>
          }
        />
      </div>

      <QueryContextPills
        governingDate={governingDate}
        activeScopeCount={nonDefaultScopeChips.length}
        allowFuture={allowFuture}
        o1Enabled={o1Enabled}
        onClearDate={() => setGoverningDate("")}
      />
    </VStack>
  );

  return (
    <div className="ckpa-chat-workspace-root">
      <Suspense fallback={null}>
        <QueryPrefillSync onPrefill={handlePrefillQuestion} />
      </Suspense>

      <style>{`
        .ckpa-chat-workspace-root {
          width: 100%;
          max-width: ${isIdle ? "860px" : "100%"};
          margin-inline: auto;
        }

        .ckpa-chat-hero {
          width: 100%;
          padding-top: var(--spacing-6, 24px);
        }

        /* Double-lock fix for Astryx ChatComposer multi-line placeholder overlapping toolbar */
        .ckpa-composer-shell {
          width: 100%;
        }

        .ckpa-composer-shell .astryx-chat-composer-input {
          position: relative;
          min-height: 44px;
          overflow: hidden;
        }

        .ckpa-composer-shell .astryx-chat-composer-input > [aria-hidden="true"] {
          position: absolute;
          inset: 0;
          pointer-events: none;
          overflow: hidden;
          display: -webkit-box;
          -webkit-line-clamp: 2;
          -webkit-box-orient: vertical;
          text-overflow: ellipsis;
          line-height: 22px;
        }

        .ckpa-composer-shell .astryx-chat-composer-input > [contenteditable] {
          min-height: 40px;
          line-height: 22px;
        }

        .ckpa-chat-tool-slot {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          min-width: 28px;
          min-height: 28px;
        }

        .ckpa-chat-kbd-hint {
          display: inline-flex;
          align-items: center;
        }

        /* Context pills bar */
        .ckpa-context-strip {
          display: flex;
          align-items: center;
          flex-wrap: wrap;
          gap: 8px;
        }

        .ckpa-context-pill {
          display: inline-flex;
          align-items: center;
          gap: 5px;
          min-height: 26px;
          padding: 2px 9px;
          border-radius: 999px;
          border: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-base);
          color: var(--ckpa-text-secondary);
          font-size: 12px;
          font-weight: 500;
          line-height: 16px;
          white-space: nowrap;
        }

        .ckpa-context-pill[data-active="true"] {
          border-color: var(--ckpa-accent-border);
          background-color: var(--ckpa-accent-soft);
          color: var(--ckpa-accent-text);
          font-weight: 600;
        }

        .ckpa-mode-toggle {
          display: inline-flex;
          align-items: center;
          gap: 2px;
          padding: 2px;
          border-radius: 999px;
          border: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-subtle);
          margin-inline-start: auto;
        }

        /* Mobile tab switcher (< 1024px) */
        .ckpa-mobile-pane-tabs {
          display: flex;
          align-items: center;
          gap: 8px;
          padding: 4px;
          border-radius: 10px;
          border: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-subtle);
        }

        .ckpa-mobile-pane-tab {
          position: relative;
          flex: 1;
          min-height: 40px;
          display: inline-flex;
          align-items: center;
          justify-content: center;
          gap: 6px;
          padding: 6px 12px;
          border-radius: 7px;
          border: none;
          background: transparent;
          color: var(--ckpa-text-secondary);
          font-size: 13px;
          font-weight: 600;
          cursor: pointer;
          z-index: 1;
        }

        .ckpa-mobile-pane-tab[data-active="true"] {
          color: var(--ckpa-text-primary);
        }

        .ckpa-mobile-pane-tab-bg {
          position: absolute;
          inset: 0;
          border-radius: 7px;
          background-color: var(--ckpa-surface-base);
          border: 1px solid var(--ckpa-border-hairline);
          z-index: -1;
        }

        /* Desktop Resizable Split-Pane (>= 1024px) */
        .ckpa-split-workspace {
          --ckpa-split-pct: ${DEFAULT_SPLIT_PCT}%;
          display: flex;
          flex-direction: column;
          gap: 12px;
          width: 100%;
          min-width: 0;
        }

        .ckpa-split-handle {
          display: none;
        }

        .ckpa-split-left,
        .ckpa-split-right {
          min-width: 0;
          width: 100%;
        }

        .ckpa-split-left[data-mobile-hidden="true"],
        .ckpa-split-right[data-mobile-hidden="true"] {
          display: none;
        }

        /* Evidence Inspector pane */
        .ckpa-inspector-panel {
          border-radius: 12px;
          border: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-base);
          display: flex;
          flex-direction: column;
          overflow: hidden;
        }

        .ckpa-inspector-header {
          padding: 12px 14px;
          border-bottom: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-subtle);
        }

        .ckpa-inspector-body {
          padding: 14px;
        }

        .ckpa-inspector-context-card {
          padding: 10px 12px;
          border-radius: 9px;
          border: 1px solid var(--ckpa-border-hairline);
          background-color: var(--ckpa-surface-subtle);
        }

        .ckpa-inspector-quote-card {
          position: relative;
          padding: 12px;
          border-radius: 10px;
          border: 1px solid var(--ckpa-border-hairline);
          cursor: pointer;
          transition: border-color 200ms cubic-bezier(0.22, 1, 0.36, 1),
            background-color 200ms cubic-bezier(0.22, 1, 0.36, 1);
        }

        .ckpa-inspector-active-rail {
          position: absolute;
          inset-block: 8px;
          inset-inline-start: -1px;
          width: 3px;
          border-radius: 999px;
          background-color: var(--ckpa-accent);
          pointer-events: none;
        }

        .ckpa-inspector-meta-tag {
          padding: 1px 6px;
          border-radius: 4px;
          background-color: var(--ckpa-surface-subtle);
          border: 1px solid var(--ckpa-border-hairline);
        }

        @media (min-width: 1024px) {
          .ckpa-mobile-pane-tabs {
            display: none;
          }

          .ckpa-split-workspace {
            display: grid;
            grid-template-columns: minmax(0, var(--ckpa-split-pct)) 16px minmax(0, 1fr);
            align-items: start;
            gap: 0;
          }

          .ckpa-split-left[data-mobile-hidden="true"],
          .ckpa-split-right[data-mobile-hidden="true"] {
            display: block;
          }

          .ckpa-split-right {
            position: sticky;
            top: 12px;
            max-height: calc(100vh - 120px);
            display: flex;
            flex-direction: column;
          }

          .ckpa-inspector-panel {
            max-height: calc(100vh - 120px);
          }

          .ckpa-inspector-body {
            overflow-y: auto;
            flex: 1;
          }

          .ckpa-split-handle {
            display: flex;
            align-items: center;
            justify-content: center;
            width: 16px;
            min-height: 180px;
            height: 100%;
            align-self: stretch;
            cursor: col-resize;
            touch-action: none;
            user-select: none;
            border-radius: 8px;
            outline: none;
          }

          .ckpa-split-handle-grip {
            width: 4px;
            height: 44px;
            border-radius: 999px;
            background-color: var(--ckpa-border-hairline);
            transition: background-color 200ms cubic-bezier(0.22, 1, 0.36, 1),
              height 200ms cubic-bezier(0.22, 1, 0.36, 1);
          }

          .ckpa-split-handle:hover .ckpa-split-handle-grip,
          .ckpa-split-handle:focus-visible .ckpa-split-handle-grip {
            background-color: var(--ckpa-accent);
            height: 64px;
          }

          .ckpa-split-handle:focus-visible {
            box-shadow: inset 0 0 0 2px var(--ckpa-accent-border);
          }
        }

        @media (max-width: 639px) {
          .ckpa-composer-shell .astryx-chat-composer-input {
            min-height: 52px;
          }

          .ckpa-chat-tool-slot {
            min-width: 36px;
            min-height: 36px;
          }

          .ckpa-mode-toggle {
            margin-inline-start: 0;
          }
        }

        @media (max-width: 480px) {
          .ckpa-chat-kbd-hint {
            display: none;
          }
        }

        @media (max-height: 460px) {
          .ckpa-chat-hero {
            padding-top: 6px;
          }

          .ckpa-composer-shell .astryx-chat-composer-input {
            min-height: 46px;
          }
        }

        @media (prefers-reduced-motion: reduce) {
          .ckpa-inspector-quote-card,
          .ckpa-split-handle-grip {
            transition-duration: 0.01ms;
          }
        }
      `}</style>

      {isIdle ? (
        /* Centered Industrial Precision Hero */
        <PrecisionFade y={10} duration={0.42} className="ckpa-chat-hero">
          <VStack gap={5} width="100%" as="section" aria-label="Tra cứu chính sách nội bộ">
            <VStack gap={2} align="center" style={{ textAlign: "center" }}>
              <StatusBadge variant="approved" label="Kiểm định đồng bộ KNW-04 · UTC+7" />
              <Heading level={1}>Trợ lý chính sách nội bộ</Heading>
              <Text as="p" type="supporting" color="secondary">
                Đối soát văn bản hiệu lực · Tách biệt hướng dẫn AI, thông số khóa cứng 0% AI và
                trích dẫn gốc
              </Text>
            </VStack>

            <SpotlightSurface
              className="ckpa-precision-card"
              style={{ borderRadius: 16, padding: 16 }}
            >
              {commandBar}
            </SpotlightSurface>

            <VStack gap={2} align="center">
              <Text type="supporting" color="secondary">
                Tình huống tra cứu nhanh
              </Text>
              <HStack justify="center" wrap="wrap" gap={2}>
                {SAMPLE_QUESTIONS.map((sample) => (
                  <Button
                    key={sample.label}
                    label={sample.label}
                    variant="secondary"
                    size="sm"
                    icon={<Icon icon={SearchIcon} size="xsm" />}
                    isDisabled={loading}
                    onClick={() => {
                      setQuestion(sample.query);
                      setErrorMessage(null);
                    }}
                  />
                ))}
              </HStack>
            </VStack>
          </VStack>
        </PrecisionFade>
      ) : (
        /* Active Resizable Split-Pane Workspace */
        <VStack gap={3} width="100%">
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack align="center" wrap="wrap" gap={2}>
              <Heading level={1}>Trợ lý chính sách</Heading>
              {activeTaskId && <Token label={`Ca: ${activeTaskId}`} size="sm" />}
            </HStack>

            <HStack align="center" wrap="wrap" gap={2}>
              {lastLatencyMs !== null && (
                <Tooltip
                  content={`Thời gian phản hồi đồng bộ: ${(lastLatencyMs / 1000).toFixed(2)}s (mục tiêu ≤ 25s, không streaming)`}
                >
                  <span
                    className="ckpa-mono tabular-nums"
                    data-testid="workspace-latency-badge"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 5,
                      padding: "3px 9px",
                      borderRadius: 999,
                      border: `1px solid ${
                        lastLatencyMs <= 25_000
                          ? "var(--ckpa-status-effective-border)"
                          : "var(--ckpa-status-withdrawn-border)"
                      }`,
                      backgroundColor:
                        lastLatencyMs <= 25_000
                          ? "var(--ckpa-status-effective-bg)"
                          : "var(--ckpa-status-withdrawn-bg)",
                      color:
                        lastLatencyMs <= 25_000
                          ? "var(--ckpa-status-effective-fg)"
                          : "var(--ckpa-status-withdrawn-fg)",
                      fontSize: 12,
                      fontWeight: 600,
                    }}
                  >
                    {(lastLatencyMs / 1000).toFixed(1)}s
                  </span>
                </Tooltip>
              )}
              {hasActiveCase && (
                <Button
                  label="Ca mới"
                  variant="secondary"
                  size="sm"
                  icon={<Icon icon={PlusIcon} size="sm" />}
                  tooltip="Bắt đầu ca tra cứu mới (Alt+N)"
                  onClick={handleNewCase}
                />
              )}
            </HStack>
          </HStack>

          {/* Tablet / Mobile Animated Tab Toggle (< 1024px) */}
          <div
            className="ckpa-mobile-pane-tabs"
            role="tablist"
            aria-label="Chuyển đổi khung trả lời và nguồn đối chiếu"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mobileTab === "answer"}
              data-active={mobileTab === "answer"}
              data-testid="mobile-tab-answer"
              className="ckpa-mobile-pane-tab"
              onClick={() => setMobileTab("answer")}
            >
              {mobileTab === "answer" && (
                <motion.span
                  layoutId="ckpa-mobile-pane-tab"
                  transition={prefersReduced ? { duration: 0.01 } : SPRING_SNAPPY}
                  className="ckpa-mobile-pane-tab-bg"
                />
              )}
              <span>Câu trả lời</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileTab === "evidence"}
              data-active={mobileTab === "evidence"}
              data-testid="mobile-tab-evidence"
              className="ckpa-mobile-pane-tab"
              onClick={() => setMobileTab("evidence")}
            >
              {mobileTab === "evidence" && (
                <motion.span
                  layoutId="ckpa-mobile-pane-tab"
                  transition={prefersReduced ? { duration: 0.01 } : SPRING_SNAPPY}
                  className="ckpa-mobile-pane-tab-bg"
                />
              )}
              <span>Nguồn đối chiếu</span>
              {citationCount > 0 && (
                <span
                  className="ckpa-mono tabular-nums"
                  style={{
                    fontSize: 11,
                    padding: "1px 6px",
                    borderRadius: 999,
                    backgroundColor: "var(--ckpa-accent-soft)",
                    color: "var(--ckpa-accent-text)",
                  }}
                >
                  {citationCount}
                </span>
              )}
            </button>
          </div>

          <div
            ref={splitContainerRef}
            className="ckpa-split-workspace"
            style={{ "--ckpa-split-pct": `${splitPct}%` } as React.CSSProperties}
          >
            {/* LEFT PANE: Composer + Verified Answer Package + EffortBar */}
            <div
              className="ckpa-split-left"
              data-mobile-hidden={mobileTab !== "answer"}
            >
              <VStack gap={3} as="section" aria-label="Hồ sơ kết quả đối soát chính sách">
                {commandBar}

                {loading ? (
                  <VStack gap={2}>
                    {displayedUserQuestion && (
                      <div
                        style={{
                          padding: "8px 12px",
                          borderRadius: 8,
                          border: "1px solid var(--ckpa-border-hairline)",
                          backgroundColor: "var(--ckpa-surface-subtle)",
                          fontSize: 12.5,
                          color: "var(--ckpa-text-secondary)",
                        }}
                      >
                        <strong>Câu hỏi đang kiểm định:</strong>{" "}
                        {normalizeVi(displayedUserQuestion)}
                      </div>
                    )}
                    <SyncVerificationStepper activeStep={loadingStep} />
                  </VStack>
                ) : errorMessage && !answer ? (
                  <motion.div
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: prefersReduced ? 0.01 : 0.22, ease: EASE_PRECISION }}
                  >
                    <Card
                      padding={4}
                      role="alert"
                      data-testid="chat-fail-closed-panel"
                      style={{
                        backgroundColor: "var(--ckpa-status-withdrawn-bg)",
                        border: "1px solid var(--ckpa-status-withdrawn-border)",
                        borderRadius: 12,
                      }}
                    >
                      <VStack gap={3}>
                        <VStack gap={1.5}>
                          <HStack align="center" gap={2} wrap="wrap">
                            <ShieldAlertIcon
                              width={18}
                              height={18}
                              style={{ color: "var(--ckpa-status-withdrawn-fg)" }}
                            />
                            <Heading level={2}>
                              Không thể hiển thị kết quả tra cứu (Fail-closed)
                            </Heading>
                          </HStack>
                          <Text as="p">{errorMessage}</Text>
                          <Text as="p" type="supporting" color="secondary">
                            Kết quả trước đó (nếu có) đã được gỡ khỏi màn hình để tránh áp dụng
                            thông tin chưa xác minh. Bạn có thể tra cứu trực tiếp tại Kho nguồn
                            hoặc tạo phiếu chuyển xử lý nội bộ.
                          </Text>
                        </VStack>
                        <HStack wrap="wrap" gap={2}>
                          <Button
                            label="Mở Kho nguồn"
                            variant="secondary"
                            size="sm"
                            href="/evidence"
                          />
                          <Button
                            label="Tạo phiếu Chuyển xử lý"
                            variant="primary"
                            size="sm"
                            href="/referrals"
                          />
                        </HStack>
                      </VStack>
                    </Card>
                  </motion.div>
                ) : answer ? (
                  <VStack gap={3}>
                    {errorMessage && (
                      <Banner
                        status="warning"
                        collapsible={false}
                        role="alert"
                        title="Cảnh báo trạng thái nguồn"
                        description={errorMessage}
                      />
                    )}

                    <AnswerPackageRenderer
                      pkg={answer}
                      onKNW01Flag={handleKNW01Flag}
                      onReferral={handleReferral}
                      onRegenerate={handleRegenerate}
                      referralSubmitting={referralSubmitting}
                      regenerating={loading}
                      onOpenEvidence={handleOpenEvidence}
                      selectedPassageId={selectedPassageId}
                      onSelectCitation={handleSelectCitation}
                      onHoverCitation={setHoveredPassageId}
                    />

                    <EffortBar
                      taskId={answer.task_id || effortTaskId || ""}
                      answerPackageId={answer.answer_id}
                      lookupSeconds={lookupSeconds}
                      verifySeconds={verifySeconds}
                      logged={effortPhase === "logged"}
                      isStale={answer.status === "stale"}
                      isIndependentEvaluator={isIndependentEvaluator}
                      onBeforeSubmit={flushAndReadSeconds}
                      onLogged={markLogged}
                      onResetCase={handleNewCase}
                    />
                  </VStack>
                ) : null}
              </VStack>
            </div>

            {/* RESIZABLE SPLIT HANDLE (Desktop >= 1024px) */}
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Điều chỉnh độ rộng khung trả lời và nguồn đối chiếu"
              aria-valuenow={Math.round(splitPct)}
              aria-valuemin={MIN_SPLIT_PCT}
              aria-valuemax={MAX_SPLIT_PCT}
              tabIndex={0}
              data-testid="split-pane-handle"
              className="ckpa-split-handle"
              title="Kéo để đổi tỷ lệ khung · Nhấp đúp để đặt lại 58/42"
              onPointerDown={handleSplitPointerDown}
              onPointerMove={handleSplitPointerMove}
              onPointerUp={handleSplitPointerUp}
              onPointerCancel={handleSplitPointerUp}
              onKeyDown={handleSplitKeyDown}
              onDoubleClick={handleSplitDoubleClick}
            >
              <span className="ckpa-split-handle-grip" aria-hidden="true" />
            </div>

            {/* RIGHT PANE: Side-by-Side Evidence Inspector */}
            <div
              className="ckpa-split-right"
              data-mobile-hidden={mobileTab !== "evidence"}
            >
              <EvidenceInspectorPane
                answer={answer}
                loading={loading}
                errorMessage={errorMessage}
                governingDate={governingDate}
                scopeDims={scopeDims}
                selectedPassageId={selectedPassageId}
                hoveredPassageId={hoveredPassageId}
                onSelectPassage={handleSelectCitation}
                onOpenDrawer={handleOpenEvidence}
              />
            </div>
          </div>
        </VStack>
      )}

      <EvidenceDrawer
        passageId={drawerPassageId}
        highlightText={drawerHighlightText}
        allowHistorical={answer?.is_historical}
        onClose={handleCloseEvidence}
      />
    </div>
  );
}
