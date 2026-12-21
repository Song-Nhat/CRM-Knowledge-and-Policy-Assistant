"use client";

/**
 * CriticalFieldsTab (T018) — Deterministic policy parameters table loaded from
 * GET /api/v1/policy/versions/{policy_version_id}/critical-fields (Principle I, 0% LLM).
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { RefreshIcon, SlidersIcon } from "../icons";
import { PrecisionFade } from "../../lib/motion";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge, type StatusBadgeVariant } from "../ui/StatusBadge";
import { ApiError, formatApiError, listPolicyCriticalFields } from "../../lib/api";
import { LIFECYCLE_STATUS_META, normalizeVi } from "../../lib/format";
import type { CriticalFieldItem, CriticalFieldType, PolicyLifecycleStatus } from "../../types/answer";

export interface CriticalFieldsTabProps {
  defaultPolicyVersionId: string;
  allowHistorical: boolean;
  isWithdrawn?: boolean;
  onTestThreshold?: (field: CriticalFieldItem) => void;
}

const FIELD_TYPE_LABELS_VI: Record<CriticalFieldType, string> = {
  number: "Số lượng",
  currency: "Tiền tệ",
  duration: "Thời hạn",
  role: "Vai trò",
  document_list: "Hồ sơ",
  boolean: "Điều kiện",
  text_rule: "Quy định",
};

function toStatusBadgeVariant(status: PolicyLifecycleStatus): StatusBadgeVariant | undefined {
  switch (status) {
    case "draft":
    case "owner_reviewed":
    case "approved":
    case "scheduled":
    case "effective":
    case "superseded":
    case "withdrawn":
      return status;
    case "quarantined":
      return "conflict";
    case "feedback_candidate":
      return "hold";
    default:
      return undefined;
  }
}

function getFieldUnit(field: CriticalFieldItem): string {
  if (field.unit && field.currency && field.unit !== field.currency) {
    return `${field.unit} ${field.currency}`;
  }
  return field.unit ?? field.currency ?? "";
}

export function CriticalFieldsTab({
  defaultPolicyVersionId,
  allowHistorical,
  isWithdrawn = false,
  onTestThreshold,
}: CriticalFieldsTabProps) {
  const [versionIdInput, setVersionIdInput] = useState(defaultPolicyVersionId);
  const [activeVersionId, setActiveVersionId] = useState(defaultPolicyVersionId);
  const [fields, setFields] = useState<CriticalFieldItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  useEffect(() => {
    setVersionIdInput(defaultPolicyVersionId);
    setActiveVersionId(defaultPolicyVersionId);
  }, [defaultPolicyVersionId]);

  const loadCriticalFields = useCallback(
    async (targetVersionId: string) => {
      const trimmed = targetVersionId.trim();
      if (!trimmed || isWithdrawn) {
        setFields([]);
        setError(null);
        setNotFound(false);
        return;
      }

      setLoading(true);
      setError(null);
      setNotFound(false);
      try {
        const items = await listPolicyCriticalFields(trimmed, allowHistorical);
        setFields(items);
      } catch (err) {
        setFields([]);
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
          setError(null);
        } else {
          setError(formatApiError(err, "Không thể tải bảng trường trọng yếu."));
        }
      } finally {
        setLoading(false);
      }
    },
    [allowHistorical, isWithdrawn]
  );

  useEffect(() => {
    void loadCriticalFields(activeVersionId);
  }, [activeVersionId, loadCriticalFields]);

  function handleSubmitVersion(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    const trimmed = versionIdInput.trim();
    if (!trimmed) return;
    if (trimmed === activeVersionId) {
      void loadCriticalFields(trimmed);
    } else {
      setActiveVersionId(trimmed);
    }
  }

  if (isWithdrawn) {
    return (
      <VStack gap={3} data-testid="critical-fields-tab">
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Không hiển thị trường trọng yếu (fail-closed)"
          description="Phiên bản tài liệu này đã bị thu hồi. Hệ thống ẩn toàn bộ tham số định lượng để tránh áp dụng quy định hết hiệu lực."
        />
      </VStack>
    );
  }

  return (
    <VStack gap={3} data-testid="critical-fields-tab">
      <HStack as="form" onSubmit={handleSubmitVersion} gap={2} align="end" wrap="wrap">
        <TextInput
          label="Mã phiên bản chính sách"
          size="sm"
          value={versionIdInput}
          onChange={(val) => setVersionIdInput(val)}
          placeholder="VD: PVER-001"
          containerStyle={{ flex: "1 1 200px" }}
          controlStyle={{ fontFamily: "var(--ckpa-font-mono)", fontVariantNumeric: "tabular-nums" }}
        />
        <Button
          type="submit"
          label="Tra cứu"
          variant="secondary"
          size="sm"
          isLoading={loading}
          isDisabled={loading || !versionIdInput.trim()}
        />
        <IconButton
          label="Tải lại trường trọng yếu"
          tooltip="Tải lại bảng trường trọng yếu"
          icon={<Icon icon={RefreshIcon} />}
          variant="ghost"
          size="sm"
          isLoading={loading}
          onClick={() => void loadCriticalFields(activeVersionId)}
        />
        <InfoTip
          label="Thông tin về Trường trọng yếu xác định"
          size="md"
          style={{ minWidth: 28, minHeight: 28, padding: 4 }}
          content="Bảng Trường trọng yếu được trích xuất trực tiếp từ cơ sở dữ liệu chính sách (0% LLM), bảo đảm nguyên vẹn toán tử, ngưỡng số và vai trò phê duyệt."
        />
      </HStack>

      <HStack gap={2} wrap="wrap" align="center" justify="between">
        <HStack gap={2} wrap="wrap" align="center">
          <Token label={`Phiên bản: ${activeVersionId}`} size="sm" />
          {allowHistorical && <Token label="Chế độ lịch sử" size="sm" color="orange" />}
        </HStack>
        <span
          className="ckpa-mono tabular-nums"
          style={{
            fontSize: 11,
            fontWeight: 600,
            padding: "2px 8px",
            borderRadius: 6,
            color: "var(--ckpa-accent-text)",
            backgroundColor: "var(--ckpa-accent-soft)",
            border: "1px solid var(--ckpa-accent-border)",
          }}
        >
          Tham số xác định · 0% LLM
        </span>
      </HStack>

      {loading && <SkeletonCard lines={3} label="Đang tải bảng trường trọng yếu" />}

      {!loading && error && (
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Không thể tải trường trọng yếu"
          description={error}
        />
      )}

      {!loading && !error && notFound && (
        <EmptyState
          icon="document"
          title={`Không tìm thấy trường trọng yếu cho mã "${activeVersionId}"`}
          description="Tài liệu dạng đoạn văn có thể chưa khai báo policy_version_id trùng mã phiên bản tài liệu. Hãy nhập đúng policy_version_id ở ô trên nếu cần tra cứu."
        />
      )}

      {!loading && !error && !notFound && fields.length === 0 && (
        <EmptyState
          icon="document"
          title="Chưa có trường trọng yếu định lượng"
          description="Phiên bản chính sách này không có tham số định lượng cấu trúc nào nằm trong phạm vi quyền xem của bạn."
        />
      )}

      {!loading && !error && !notFound && fields.length > 0 && (
        <PrecisionFade y={6} duration={0.28}>
          <ScrollableArea axis="inline" label="Bảng trường trọng yếu định lượng">
            <Table density="compact" dividers="rows" hasHover data-testid="critical-fields-table">
              <TableHeader>
                <TableRow>
                  <TableHeaderCell>Tên trường</TableHeaderCell>
                  <TableHeaderCell>Toán tử · Ngưỡng · Đơn vị</TableHeaderCell>
                  <TableHeaderCell>Phê duyệt</TableHeaderCell>
                  <TableHeaderCell>Thời hạn &amp; Ngoại lệ</TableHeaderCell>
                  <TableHeaderCell>Điều khoản</TableHeaderCell>
                  <TableHeaderCell>Trạng thái</TableHeaderCell>
                  {onTestThreshold && <TableHeaderCell>Kiểm tra</TableHeaderCell>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {fields.map((field) => {
                  const statusMeta = LIFECYCLE_STATUS_META[field.status] ?? {
                    label: field.status,
                    shortLabel: field.status,
                    tone: "neutral" as const,
                  };
                  const semanticVariant = toStatusBadgeVariant(field.status);
                  const unitLabel = getFieldUnit(field);
                  return (
                    <TableRow key={field.field_id}>
                      <TableCell>
                        <VStack gap={0.5}>
                          <Text weight="semibold">{normalizeVi(field.field_name)}</Text>
                          <Text type="supporting" color="secondary">
                            {FIELD_TYPE_LABELS_VI[field.field_type] ?? field.field_type}
                          </Text>
                        </VStack>
                      </TableCell>
                      <TableCell>
                        <span
                          className="ckpa-mono tabular-nums"
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 6,
                            padding: "3px 8px",
                            borderRadius: 6,
                            border: "1px solid var(--ckpa-border-hairline)",
                            backgroundColor: "var(--ckpa-surface-subtle)",
                            whiteSpace: "nowrap",
                            fontSize: 12,
                          }}
                        >
                          <span style={{ fontWeight: 700, color: "var(--ckpa-accent-text)" }}>
                            {field.operator}
                          </span>
                          <span style={{ fontWeight: 600, color: "var(--ckpa-text-primary)" }}>
                            {normalizeVi(field.value)}
                          </span>
                          {unitLabel && (
                            <span style={{ color: "var(--ckpa-text-secondary)" }}>
                              {normalizeVi(unitLabel)}
                            </span>
                          )}
                        </span>
                      </TableCell>
                      <TableCell>
                        <Text>{normalizeVi(field.approval_role)}</Text>
                      </TableCell>
                      <TableCell>
                        <VStack gap={0.5}>
                          <span className="tabular-nums">
                            <Text>{field.time_limit ? normalizeVi(field.time_limit) : "—"}</Text>
                          </span>
                          {field.exception_condition && (
                            <Text type="supporting" color="secondary">
                              Ngoại lệ: {normalizeVi(field.exception_condition)}
                            </Text>
                          )}
                          {field.required_documents.length > 0 && (
                            <Text type="supporting" color="secondary">
                              Hồ sơ: {field.required_documents.map(normalizeVi).join(", ")}
                            </Text>
                          )}
                        </VStack>
                      </TableCell>
                      <TableCell>
                        <span className="ckpa-mono tabular-nums" style={{ fontSize: 12 }}>
                          <Text type="supporting">{normalizeVi(field.source_clause)}</Text>
                        </span>
                      </TableCell>
                      <TableCell>
                        <StatusBadge
                          variant={semanticVariant}
                          tone={statusMeta.tone}
                          label={statusMeta.shortLabel}
                          dot={Boolean(semanticVariant)}
                        />
                      </TableCell>
                      {onTestThreshold && (
                        <TableCell>
                          <IconButton
                            label={`Kiểm tra ngưỡng cho ${normalizeVi(field.field_name)}`}
                            tooltip="Nạp vào công cụ kiểm tra ngưỡng"
                            icon={<Icon icon={SlidersIcon} />}
                            variant="ghost"
                            size="sm"
                            onClick={() => onTestThreshold(field)}
                          />
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </ScrollableArea>
        </PrecisionFade>
      )}
    </VStack>
  );
}

export default CriticalFieldsTab;
