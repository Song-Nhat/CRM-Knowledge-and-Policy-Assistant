"use client";

/**
 * AnswerPackageRenderer — 3-Layer Verified Policy Answer Workspace (Astryx, Icon-First)
 * Layer 1: Tóm tắt hướng dẫn | Layer 2: Thông số trọng yếu | Layer 3: Trích dẫn nguyên văn liên kết
 * Preserves RFP contracts: ANS 01, ANS 03, ANS 04, KNW 01, KNW 02, VN 01, VN 03, Principle I/III/IV/VI.
 */

import { memo, useEffect, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Blockquote } from "@astryxdesign/core/Blockquote";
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
  SCOPE_DIMENSION_LABELS_VI,
} from "../lib/format";
import type {
  AnswerCitation,
  AnswerPackage,
  AnswerTelemetry,
  CriticalFieldItem,
  CustomerContextO1,
  FeedbackReason,
} from "../types/answer";
import { FlagIcon, RefreshIcon, SendIcon } from "./icons";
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

// ---------------------------------------------------------------------------
// Option O1 Compact Strip (ONLY rendered when Option O1 is actually ON)
// ---------------------------------------------------------------------------
function O1CompactStrip({ o1Record }: { o1Record?: CustomerContextO1 | null }) {
  return (
    <Card variant="green" padding={3} data-testid="o1-panel-active">
      <VStack gap={2}>
        <HStack justify="between" align="center" gap={2}>
          <Text weight="semibold">Hồ sơ khách hàng (O1 · 1/1)</Text>
          <StatusBadge tone="ok" label="Đang đính kèm" dot={false} />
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
// Layer 1: Tóm tắt hướng dẫn
// ---------------------------------------------------------------------------
function Layer1GuidanceSummary({
  pkg,
  o1Enabled,
}: {
  pkg: AnswerPackage;
  o1Enabled: boolean;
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
  const isHoldState = pkg.status === "hold" || pkg.status === "hold_and_refer";

  return (
    <Card padding={4} aria-label="Lớp 1: Tóm tắt hướng dẫn">
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Tóm tắt hướng dẫn</Heading>
            <StatusBadge
              tone={statusMeta.tone}
              label={statusMeta.label}
              data-testid="answer-status-badge"
            />
          </HStack>

          <HStack wrap="wrap" align="center" gap={1.5}>
            <Token label={`Hiệu lực: ${formatVnDate(pkg.governing_date)} (VN)`} size="sm" />
            {pkg.is_historical && <StatusBadge tone="crit" label="Tra cứu lịch sử" dot={false} />}
            {pkg.is_future_preview && (
              <StatusBadge tone="warn" label="Xem trước hiệu lực" dot={false} />
            )}
            {pkg.snapshot_age_hours != null && (
              <StatusBadge
                tone={pkg.snapshot_age_hours > 25 ? "err" : "ok"}
                label={`Dữ liệu ${pkg.snapshot_age_hours}h${pkg.snapshot_age_hours > 25 ? " (>25h)" : ""}`}
                dot={false}
              />
            )}
          </HStack>
        </HStack>

        {o1Enabled && <O1CompactStrip o1Record={pkg.o1_record} />}

        {pkg.status === "stale" && (
          <Banner
            status="error"
            collapsible={false}
            role="alert"
            title="Hết hiệu lực"
            description={`Nguồn chính sách liên quan đã thay đổi hoặc bị thu hồi. Không sử dụng hướng dẫn cũ; vui lòng tra cứu lại để cập nhật phiên bản mới nhất.${
              pkg.hold_reason ? ` (${normalizeVi(pkg.hold_reason)})` : ""
            }`}
          />
        )}

        {isHoldState && (
          <Banner
            status={pkg.status === "hold_and_refer" ? "error" : "warning"}
            collapsible={false}
            role="alert"
            title="Tạm dừng kết luận"
            description={
              pkg.hold_reason
                ? normalizeVi(pkg.hold_reason)
                : "Chưa đủ căn cứ chính sách hiệu lực cho phạm vi này. Vui lòng bổ sung thông tin hoặc chuyển xử lý nội bộ."
            }
          />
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

          <Card
            variant={isPositiveAnswer ? "green" : "yellow"}
            padding={4}
            data-testid="ai-guidance-box"
          >
            <Text as="p" style={{ whiteSpace: "pre-wrap" }}>
              {normalizedGuidance.trim()
                ? normalizedGuidance
                : pkg.hold_reason
                  ? `Hệ thống tạm dừng kết luận tự động (${normalizeVi(pkg.hold_reason)}). Vui lòng tra cứu trực tiếp tại Kho nguồn hoặc chuyển Chủ sở hữu chính sách.`
                  : "Chưa có hướng dẫn tự động từ kho chính sách hiệu lực cho yêu cầu này. Vui lòng đối chiếu Kho nguồn hoặc tạo phiếu chuyển xử lý."}
            </Text>
          </Card>
        </VStack>

        <HStack justify="between" align="center" wrap="wrap" gap={2} data-testid="confidence-note">
          <Text type="supporting" color="secondary">
            <Text weight="semibold" color="primary">
              Độ tin cậy:
            </Text>{" "}
            {confidenceText}
          </Text>
          <Token
            label={`Tuyến xử lý: ${formatReferralTarget(pkg.referral_target)}`}
            size="sm"
            color={pkg.referral_target ? "blue" : "default"}
          />
        </HStack>

        {pkg.missing_facts.length > 0 && (
          <Banner
            status="warning"
            collapsible={false}
            title="Thông tin cần bổ sung"
            description={pkg.missing_facts.map((fact) => normalizeVi(fact)).join(" · ")}
          />
        )}
      </VStack>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Layer 2: Thông số trọng yếu (Deterministic Critical Fields — ONLY <table> on /chat)
// ---------------------------------------------------------------------------
function formatCriticalFieldValue(cf: CriticalFieldItem): string {
  const operator = normalizeVi(cf.operator).trim();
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

function CriticalFieldRow({ cf }: { cf: CriticalFieldItem }) {
  const charCount = criticalFieldUnicodeLength(cf);
  const exceedsLimit = charCount > MAX_FIELD_CHARS;
  const valueParts = formatCriticalFieldValue(cf);

  return (
    <TableRow>
      <TableCell>
        <VStack gap={0.5}>
          <Text weight="semibold">{normalizeVi(cf.field_name)}</Text>
          <Code color="secondary">
            {cf.field_type} · {cf.field_id}
          </Code>
          {exceedsLimit && (
            <StatusBadge
              tone="err"
              label={`Vượt giới hạn ${MAX_FIELD_CHARS} ký tự (${charCount})`}
              dot={false}
            />
          )}
        </VStack>
      </TableCell>
      <TableCell>
        <Code>{valueParts || "—"}</Code>
      </TableCell>
      <TableCell>
        <Text>{normalizeVi(cf.approval_role)}</Text>
      </TableCell>
      <TableCell>
        <Code>{cf.time_limit ? normalizeVi(cf.time_limit) : "—"}</Code>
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
        <Code>{normalizeVi(cf.source_clause)}</Code>
      </TableCell>
    </TableRow>
  );
}

function Layer2CriticalFields({
  fields,
  capWarning,
  isStale,
}: {
  fields: CriticalFieldItem[];
  capWarning?: string | null;
  isStale: boolean;
}) {
  const safeFields = isStale ? [] : fields;
  const shown = safeFields.slice(0, MAX_CRITICAL_FIELDS);
  const overflow = safeFields.length > MAX_CRITICAL_FIELDS;

  return (
    <Card padding={4} aria-label="Lớp 2: Thông số trọng yếu">
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Thông số trọng yếu</Heading>
            <StatusBadge tone="crit" label="Dữ liệu chuẩn hóa (không qua AI)" />
          </HStack>
          <Token label={`${shown.length}/${MAX_CRITICAL_FIELDS} thông số`} size="sm" />
        </HStack>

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
                  <TableHeaderCell>Ngưỡng · Giá trị</TableHeaderCell>
                  <TableHeaderCell>Thẩm quyền duyệt</TableHeaderCell>
                  <TableHeaderCell>Thời hạn</TableHeaderCell>
                  <TableHeaderCell>Ngoại lệ</TableHeaderCell>
                  <TableHeaderCell>Hồ sơ yêu cầu</TableHeaderCell>
                  <TableHeaderCell>Điều khoản</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((cf) => (
                  <CriticalFieldRow key={cf.field_id} cf={cf} />
                ))}
              </TableBody>
            </Table>
          </ScrollableArea>
        )}
      </VStack>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Layer 3: Trích dẫn nguyên văn liên kết (Scannable Cards -> EvidenceDrawer)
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
    <Card variant="muted" padding={3}>
      <VStack gap={2}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" gap={1.5}>
            <Code>[{index + 1}]</Code>
            <Text weight="semibold">{normalizeVi(cit.title)}</Text>
            <Token label={`${normalizeVi(cit.clause_ref)} · tr.${cit.page_number}`} size="sm" />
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
              icon={<Icon icon="externalLink" size="sm" />}
              variant="ghost"
              size="sm"
              href={viewerHref}
              label={`Mở toàn trang ${normalizeVi(cit.title)} trong Kho nguồn`}
              tooltip="Mở toàn trang trong Kho nguồn"
            />
          </HStack>
        </HStack>

        <HStack wrap="wrap" gap={1.5}>
          <Token label={cit.document_id} size="sm" />
          <Token label={`v:${cit.document_version_id}`} size="sm" />
          <Token
            label={`Hiệu lực: ${
              cit.effective_date ? formatVnDate(cit.effective_date) : "Theo ngày áp dụng"
            }`}
            size="sm"
          />
          {cit.owner && <Token label={`Chủ sở hữu: ${normalizeVi(cit.owner)}`} size="sm" />}
        </HStack>

        {cit.quoted_text && <Blockquote>{normalizeVi(cit.quoted_text)}</Blockquote>}
      </VStack>
    </Card>
  );
});

function Layer3Citations({
  citations,
  verbatimQuotes,
  status,
  isHistorical,
  onOpenEvidence,
}: {
  citations: AnswerCitation[];
  verbatimQuotes: string[];
  status: AnswerPackage["status"];
  isHistorical: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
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
    <Card padding={4} aria-label="Lớp 3: Trích dẫn nguyên văn liên kết">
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
            {extraQuotes.map((quote, idx) => (
              <Blockquote key={idx}>{quote}</Blockquote>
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
    <Card variant="muted" padding={3}>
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
              <StatusBadge tone="warn" label="Cắt ngắn nguồn" dot={false} />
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
// Compact Icon Action Bar + Expandable KNW 01 Flag Panel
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
    const text = buildInternalCopyText(pkg);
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
        <HStack align="center" gap={1}>
          {!isStale && (
            <IconButton
              icon={<Icon icon={copied ? "checkDouble" : "copy"} size="sm" />}
              variant="ghost"
              size="sm"
              label="Sao chép tóm tắt tham khảo nội bộ"
              tooltip={copied ? "Đã sao chép" : "Sao chép tóm tắt tham khảo nội bộ"}
              isDisabled={copying}
              data-testid="copy-internal-summary"
              onClick={() => void handleCopyInternalSummary()}
            />
          )}

          <IconButton
            icon={<Icon icon={FlagIcon} size="sm" />}
            variant={flagOpen ? "secondary" : "ghost"}
            size="sm"
            label={flagOpen ? "Đóng báo lỗi nội dung (Esc)" : "Báo lỗi nội dung (KNW 01)"}
            tooltip={flagOpen ? "Đóng báo lỗi (Esc)" : "Báo lỗi nội dung (KNW 01)"}
            data-testid="knw01-flag-button"
            onClick={() => {
              setFlagOpen((prev) => !prev);
              setFlagError(null);
            }}
          />

          {onReferral && (
            <IconButton
              icon={<Icon icon={SendIcon} size="sm" />}
              variant="ghost"
              size="sm"
              label={`Chuyển xử lý tới ${formatReferralTarget(pkg.referral_target ?? "policy_owner")}`}
              tooltip={`Chuyển xử lý (${formatReferralTarget(pkg.referral_target ?? "policy_owner")})`}
              isLoading={isReferralBusy}
              isDisabled={isReferralBusy}
              data-testid="inline-referral-button"
              onClick={() => void handleReferralClick()}
            />
          )}

          {onRegenerate && (
            <IconButton
              icon={<Icon icon={RefreshIcon} size="sm" />}
              variant="ghost"
              size="sm"
              label="Tạo lại câu trả lời với nguồn mới nhất"
              tooltip="Tạo lại câu trả lời với nguồn mới nhất"
              isLoading={Boolean(regenerating)}
              isDisabled={Boolean(regenerating)}
              data-testid="inline-regenerate-button"
              onClick={onRegenerate}
            />
          )}
        </HStack>

        <HStack align="center" gap={1.5} aria-label="Lưu ý sử dụng nội bộ">
          <Text type="supporting" color="secondary">
            Chỉ dẫn nội bộ SongNhat — không gửi trực tiếp cho khách hàng.
          </Text>
          <InfoTip
            label="Chi tiết quy định sử dụng nội bộ (KNW 02)"
            content={
              normalizeVi(pkg.internal_use_warning).trim() ||
              "Tài liệu nội bộ SongNhat. Không gửi trực tiếp cho khách hàng; kiểm tra nguồn hiệu lực và thẩm quyền trước khi thực thi."
            }
          />
        </HStack>
      </HStack>

      {flagOpen && (
        <Card padding={3} aria-label="Biểu mẫu báo lỗi nội dung KNW 01">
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
  showO1,
}: AnswerPackageRendererProps) {
  const o1Enabled = showO1 ?? Boolean(pkg.o1_enabled || pkg.o1_record);

  return (
    <VStack as="article" gap={3} aria-label="Chi tiết câu trả lời">
      <Layer1GuidanceSummary pkg={pkg} o1Enabled={o1Enabled} />

      <Layer2CriticalFields
        fields={pkg.status === "stale" ? [] : pkg.critical_fields}
        capWarning={pkg.status === "stale" ? null : pkg.critical_field_cap_warning}
        isStale={pkg.status === "stale"}
      />

      <Layer3Citations
        citations={pkg.citations}
        verbatimQuotes={pkg.verbatim_quotes}
        status={pkg.status}
        isHistorical={pkg.is_historical}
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
});

export default AnswerPackageRenderer;
