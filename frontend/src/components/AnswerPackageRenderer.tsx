"use client";

/**
 * AnswerPackageRenderer — 3-Layer Verified Policy Answer Workspace (Astryx)
 * Layer 1: Tóm tắt hướng dẫn | Layer 2: Thông số trọng yếu | Layer 3: Trích dẫn nguyên văn liên kết
 * Preserves RFP contracts: ANS 01, ANS 03, ANS 04, KNW 01, KNW 02, VN 01, VN 03.
 */

import { memo, useEffect, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Blockquote } from "@astryxdesign/core/Blockquote";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Link } from "@astryxdesign/core/Link";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { formatApiError } from "../lib/api";
import {
  buildInternalCopyText,
  detectSuspectedPii,
  formatCriticalFieldValue,
  formatOwnerRoleVi,
  formatScopeValueVi,
  formatVnDate,
  normalizeVi,
  parseScopePairs,
  SCOPE_DIMENSION_LABELS_VI,
} from "../lib/format";
import type {
  AnswerCitation,
  AnswerPackage,
  CriticalFieldItem,
  CustomerContextO1,
  FeedbackReason,
  StatusTone,
} from "../types/answer";
import { StatusBadge } from "./ui/StatusBadge";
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

const MAX_CITATIONS = 8;
const MAX_CRITICAL_FIELDS = 8;
const MAX_FIELD_CHARS = 6000;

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
  if (target.trim() === "referral_handler") {
    return "Đầu mối xử lý chuyển tuyến";
  }
  return formatOwnerRoleVi(target);
}

function parseScopeDimensions(pkg: AnswerPackage): Record<string, string> {
  if (pkg.scope_matched_dimensions && Object.keys(pkg.scope_matched_dimensions).length > 0) {
    return pkg.scope_matched_dimensions;
  }
  const result: Record<string, string> = {};
  for (const key of SCOPE_DIMENSION_KEYS) {
    result[key] = "unspecified";
  }
  for (const pair of parseScopePairs(pkg.scope)) {
    if (pair.key in result && pair.value) {
      result[pair.key] = pair.value;
    }
  }
  return result;
}

function normalizeClauseRef(value?: string | null): string {
  return normalizeVi(value ?? "")
    .trim()
    .replace(/\s+/g, " ")
    .toLocaleLowerCase("vi-VN");
}

function matchCitationForField(
  cf: CriticalFieldItem,
  citations: AnswerCitation[]
): AnswerCitation | null {
  if (citations.length === 0) return null;
  const cfClause = normalizeClauseRef(cf.source_clause);
  const cfDocVer = cf.document_version_id?.trim() ?? "";

  if (cfDocVer && cfClause) {
    const exact = citations.find(
      (cit) =>
        cit.document_version_id.trim() === cfDocVer &&
        normalizeClauseRef(cit.clause_ref) === cfClause
    );
    if (exact) return exact;
  }
  if (cfClause) {
    const byClause = citations.find(
      (cit) => normalizeClauseRef(cit.clause_ref) === cfClause
    );
    if (byClause) return byClause;
  }
  if (cfDocVer) {
    const byDocVer = citations.find((cit) => cit.document_version_id.trim() === cfDocVer);
    if (byDocVer) return byDocVer;
  }
  return null;
}

function hasOpenOverlayDialog(): boolean {
  if (
    document.querySelector(
      '[role="dialog"][aria-modal="true"], dialog[open], [role="combobox"][aria-expanded="true"]'
    )
  ) {
    return true;
  }
  try {
    return Boolean(
      document.querySelector(
        'dialog:popover-open, [role="dialog"]:popover-open, :popover-open [role="listbox"]'
      )
    );
  } catch {
    return false;
  }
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
      <Card variant="muted" padding={3} data-testid="o1-panel-locked">
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <Text type="supporting" color="secondary">
            <Text weight="semibold" color="primary">
              Hồ sơ khách hàng (O1):
            </Text>{" "}
            Không đính kèm bản ghi CRM
          </Text>
          <Token label="Phạm vi chuẩn" size="sm" />
        </HStack>
      </Card>
    );
  }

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

          {!isStale && (
            <Button
              label={copying ? "Đang sao chép..." : "Sao chép tham khảo nội bộ"}
              variant="secondary"
              size="sm"
              icon={<Icon icon="copy" size="sm" />}
              isDisabled={copying}
              data-testid="copy-internal-summary"
              onClick={() => void handleCopyInternalSummary()}
            />
          )}
        </HStack>

        <HStack wrap="wrap" align="center" gap={1.5}>
          <Token label={`Ngày áp dụng: ${formatVnDate(pkg.governing_date)} (VN)`} size="sm" />
          <Token label={`Mã ca: ${pkg.task_id}`} size="sm" />
          <Token label={`Mã KQ: ${pkg.answer_id}`} size="sm" />
          {pkg.is_historical && <StatusBadge tone="crit" label="Tra cứu lịch sử" dot={false} />}
          {pkg.is_future_preview && (
            <StatusBadge tone="warn" label="Xem trước hiệu lực" dot={false} />
          )}
          {pkg.snapshot_age_hours != null && (
            <StatusBadge
              tone={pkg.snapshot_age_hours > 25 ? "err" : "ok"}
              label={`Dữ liệu ${pkg.snapshot_age_hours} giờ trước${
                pkg.snapshot_age_hours > 25 ? " (>25h)" : ""
              }`}
              dot={false}
            />
          )}
        </HStack>

        <O1CompactStrip o1Enabled={o1Enabled} o1Record={pkg.o1_record} />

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

        <Blockquote>{normalizeVi(pkg.original_question)}</Blockquote>

        <HStack wrap="wrap" gap={1.5} aria-label="Phạm vi áp dụng 6 chiều">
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
            <Text
              as="p"
              textWrap="pretty"
              style={{ whiteSpace: "pre-wrap", maxWidth: "70ch" }}
            >
              {normalizedGuidance.trim()
                ? normalizedGuidance
                : pkg.hold_reason
                  ? `Hệ thống tạm dừng kết luận tự động (${normalizeVi(pkg.hold_reason)}). Vui lòng tra cứu trực tiếp tại Kho nguồn hoặc chuyển Chủ sở hữu chính sách.`
                  : "Chưa có hướng dẫn tự động từ kho chính sách hiệu lực cho yêu cầu này. Vui lòng đối chiếu Kho nguồn hoặc tạo phiếu chuyển xử lý."}
            </Text>
          </Card>
        </VStack>

        <Divider />

        <Grid columns={{ minWidth: 220 }} gap={2}>
          <Card variant="muted" padding={3} data-testid="confidence-note">
            <Text type="supporting" color="secondary">
              <Text weight="semibold" color="primary">
                Độ tin cậy:
              </Text>{" "}
              {confidenceText}
            </Text>
          </Card>

          <Card variant="blue" padding={3}>
            <Text type="supporting">
              <Text weight="semibold">Tuyến chuyển xử lý:</Text>{" "}
              {formatReferralTarget(pkg.referral_target)}
            </Text>
          </Card>
        </Grid>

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
function CriticalFieldRow({
  cf,
  matchedCitation,
  onOpenEvidence,
}: {
  cf: CriticalFieldItem;
  matchedCitation: AnswerCitation | null;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
}) {
  const charCount = criticalFieldUnicodeLength(cf);
  const exceedsLimit = charCount > MAX_FIELD_CHARS;
  const valueParts = formatCriticalFieldValue(cf);
  const normalizedClause = normalizeVi(cf.source_clause);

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
      <TableCell style={{ textAlign: "end" }}>
        <Text as="span" type="code" hasTabularNumbers justify="end" display="block">
          {valueParts}
        </Text>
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
        {matchedCitation && onOpenEvidence ? (
          <Button
            variant="ghost"
            size="sm"
            label={normalizedClause}
            data-testid={`cf-clause-trigger-${cf.field_id}`}
            aria-label={`Xem chứng cứ ${normalizedClause}`}
            onClick={() =>
              onOpenEvidence(matchedCitation.passage_id, matchedCitation.quoted_text)
            }
          />
        ) : (
          <Code>{normalizedClause}</Code>
        )}
      </TableCell>
    </TableRow>
  );
}

function Layer2CriticalFields({
  fields,
  citations,
  capWarning,
  isStale,
  onOpenEvidence,
}: {
  fields: CriticalFieldItem[];
  citations: AnswerCitation[];
  capWarning?: string | null;
  isStale: boolean;
  onOpenEvidence?: (passageId: string, quotedText?: string) => void;
}) {
  const safeFields = isStale ? [] : fields;
  const safeCitations = isStale ? [] : citations;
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
                  <TableHeaderCell style={{ textAlign: "end" }}>Ngưỡng · Giá trị</TableHeaderCell>
                  <TableHeaderCell>Thẩm quyền duyệt</TableHeaderCell>
                  <TableHeaderCell>Thời hạn</TableHeaderCell>
                  <TableHeaderCell>Ngoại lệ</TableHeaderCell>
                  <TableHeaderCell>Hồ sơ yêu cầu</TableHeaderCell>
                  <TableHeaderCell>Điều khoản</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((cf) => (
                  <CriticalFieldRow
                    key={cf.field_id}
                    cf={cf}
                    matchedCitation={matchCitationForField(cf, safeCitations)}
                    onOpenEvidence={onOpenEvidence}
                  />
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
    <Card variant="muted" padding={3}>
      <VStack gap={2}>
        <HStack justify="between" align="start" wrap="wrap" gap={2}>
          <HStack align="start" gap={1.5}>
            <Code style={{ whiteSpace: "nowrap", flexShrink: 0 }}>[{index + 1}]</Code>
            <Text weight="semibold">{normalizeVi(cit.title)}</Text>
          </HStack>

          <HStack align="center" gap={2}>
            {onOpenEvidence && (
              <Button
                label="Xem chứng cứ"
                variant="secondary"
                size="sm"
                data-testid="open-evidence-drawer"
                onClick={() => onOpenEvidence(cit.passage_id, cit.quoted_text)}
              />
            )}
            <Link href={viewerHref} isStandalone>
              Mở toàn trang →
            </Link>
          </HStack>
        </HStack>

        <HStack wrap="wrap" gap={1.5}>
          <Token label={cit.document_id} size="sm" />
          <Token label={`v:${cit.document_version_id}`} size="sm" />
          <Token label={`${normalizeVi(cit.clause_ref)} · tr.${cit.page_number}`} size="sm" />
          <Token
            label={`Hiệu lực: ${
              cit.effective_date ? formatVnDate(cit.effective_date) : "Theo ngày áp dụng"
            }`}
            size="sm"
          />
          <Token
            label={`Chủ sở hữu: ${
              cit.owner ? formatOwnerRoleVi(cit.owner) : "Chủ sở hữu chính sách"
            }`}
            size="sm"
          />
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
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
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

  useEffect(() => {
    setFlagOpen(false);
    setComment("");
    setFlagError(null);
  }, [pkg.answer_id]);

  useEffect(() => {
    if (!flagOpen) return;
    let overlayOpenOnEscape = false;
    const handleKeyDownCapture = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      overlayOpenOnEscape = hasOpenOverlayDialog();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const hadOpenOverlay = overlayOpenOnEscape;
      overlayOpenOnEscape = false;
      if (
        event.defaultPrevented ||
        event.isComposing ||
        flagBusyRef.current ||
        hadOpenOverlay ||
        hasOpenOverlayDialog()
      ) {
        return;
      }
      event.preventDefault();
      setFlagOpen(false);
      setFlagError(null);
    };
    window.addEventListener("keydown", handleKeyDownCapture, true);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDownCapture, true);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [flagOpen]);

  async function handleSubmitFlag() {
    if (flagBusyRef.current) return;
    const trimmed = comment.trim();
    if (trimmed.length < 3) {
      setFlagError("Vui lòng mô tả ngắn gọn ít nhất 3 ký tự.");
      return;
    }
    const piiHits = detectSuspectedPii(trimmed);
    if (piiHits.length > 0) {
      setFlagError(
        `Phát hiện dữ liệu nhạy cảm (${piiHits.join(", ")}). Vui lòng ẩn danh trước khi gửi.`
      );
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
    <Card padding={4} aria-label="Phản hồi và chuyển xử lý nội bộ">
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={3}>
          <VStack gap={0.5}>
            <Text weight="semibold">Cần bổ sung ngoại lệ hoặc chuyển đầu mối xử lý?</Text>
            <Text type="supporting" color="secondary">
              Gửi góp ý tới Quản lý tri thức hoặc tạo phiếu chuyển tuyến ngay từ ca này.
            </Text>
          </VStack>

          <HStack align="center" wrap="wrap" gap={2}>
            <Button
              label={flagOpen ? "Đóng báo lỗi (Esc)" : "Báo lỗi nội dung"}
              variant="secondary"
              size="sm"
              data-testid="knw01-flag-button"
              aria-expanded={flagOpen}
              onClick={() => {
                setFlagOpen((prev) => !prev);
                setFlagError(null);
              }}
            />

            {onReferral && (
              <Button
                label={
                  isReferralBusy
                    ? "Đang tạo phiếu..."
                    : `Chuyển ${formatReferralTarget(pkg.referral_target ?? "policy_owner")}`
                }
                variant="primary"
                size="sm"
                data-testid="inline-referral-button"
                isLoading={isReferralBusy}
                isDisabled={isReferralBusy}
                onClick={() => void handleReferralClick()}
              />
            )}
          </HStack>
        </HStack>

        {flagOpen && (
          <VStack gap={3}>
            <Divider />
            <Grid columns={{ minWidth: 220 }} gap={3}>
              <Selector
                label="Lý do phản hồi"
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
                status="error"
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
                variant="primary"
                size="sm"
                isLoading={sendingFlag}
                isDisabled={sendingFlag || comment.trim().length < 3 || flagPiiHits.length > 0}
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
        )}
      </VStack>
    </Card>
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
  const o1Enabled = showO1 ?? Boolean(pkg.o1_enabled || pkg.o1_record);

  return (
    <VStack as="article" gap={4} aria-label="Chi tiết câu trả lời">
      <Layer1GuidanceSummary pkg={pkg} o1Enabled={o1Enabled} />

      <Layer2CriticalFields
        fields={pkg.status === "stale" ? [] : pkg.critical_fields}
        citations={pkg.status === "stale" ? [] : pkg.citations}
        capWarning={pkg.status === "stale" ? null : pkg.critical_field_cap_warning}
        isStale={pkg.status === "stale"}
        onOpenEvidence={onOpenEvidence}
      />

      <Layer3Citations
        citations={pkg.citations}
        verbatimQuotes={pkg.verbatim_quotes}
        status={pkg.status}
        isHistorical={pkg.is_historical}
        onOpenEvidence={onOpenEvidence}
      />

      <ActionFooterBar
        pkg={pkg}
        onFlag={onKNW01Flag}
        onReferral={onReferral}
        referralSubmitting={referralSubmitting}
      />

      <Banner
        status="warning"
        collapsible={false}
        role="note"
        aria-label="Lưu ý sử dụng nội bộ"
        title="Lưu ý sử dụng nội bộ"
        description={normalizeVi(pkg.internal_use_warning)}
      />
    </VStack>
  );
});

export default AnswerPackageRenderer;
