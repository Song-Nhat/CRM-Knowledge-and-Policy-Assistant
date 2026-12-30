"use client";

import { useMemo } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Blockquote } from "@astryxdesign/core/Blockquote";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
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
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonCard } from "../../../components/ui/Skeleton";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import {
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
  POLICY_FAMILY_LABELS_VI,
} from "../../../lib/format";
import type {
  AuthorityTier,
  DocumentLineageResponse,
  DocumentLineageVersion,
  PassageSummary,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../../types/answer";

const AUTHORITY_TIER_LABELS: Record<AuthorityTier, string> = {
  policy: "Chính sách",
  sop: "Quy trình chuẩn",
  manufacturer_terms: "Quy định nhà sản xuất",
  customer_contract: "Hợp đồng khách hàng",
  staff_note: "Ghi chú nội bộ",
};

const TABULAR_NOWRAP_CODE_STYLE = {
  fontVariantNumeric: "tabular-nums",
  whiteSpace: "nowrap",
} as const;

export function LifecycleBadge({ status }: { status: PolicyLifecycleStatus }) {
  const meta = LIFECYCLE_STATUS_META[status] ?? {
    label: status,
    shortLabel: status,
    tone: "neutral" as const,
  };
  return <StatusBadge tone={meta.tone} label={meta.label} />;
}

export interface EvidenceDetailPaneProps {
  passage: PassageSummary;
  withdrawnFailClosed: boolean;
  lineage: DocumentLineageResponse | null;
  lineageLoading: boolean;
  snapshotAge: SnapshotAgeResponse | null;
  jumpingVersionId: string | null;
  onJumpToVersion: (targetVersion: DocumentLineageVersion) => void;
}

export function EvidenceDetailPane({
  passage,
  withdrawnFailClosed,
  lineage,
  lineageLoading,
  snapshotAge,
  jumpingVersionId,
  onJumpToVersion,
}: EvidenceDetailPaneProps) {
  const activeSupersedingVersion = useMemo<DocumentLineageVersion | null>(() => {
    if (!lineage) return null;
    return (
      lineage.versions.find(
        (entry) =>
          entry.status === "effective" &&
          entry.document_version_id !== passage.document_version_id
      ) ??
      lineage.versions.find(
        (entry) =>
          entry.supersedes === passage.document_version_id &&
          entry.document_version_id !== passage.document_version_id
      ) ??
      null
    );
  }, [lineage, passage.document_version_id]);

  const isWithdrawn = passage.status === "withdrawn" || passage.is_tombstoned;
  const isWithdrawnOrStale = isWithdrawn || passage.status === "superseded";
  const isUnpublishedState =
    passage.status === "draft" ||
    passage.status === "owner_reviewed" ||
    passage.status === "approved" ||
    passage.status === "scheduled" ||
    passage.status === "quarantined";

  return (
    <VStack gap={4}>
      {isWithdrawnOrStale && (
        <Card
          variant="red"
          padding={4}
          role="alert"
          data-testid="evidence-withdrawn-banner"
        >
          <HStack justify="between" align="center" wrap="wrap" gap={3}>
            <HStack align="start" gap={3}>
              <Icon icon="warning" color="error" size="md" />
              <VStack gap={1}>
                <Heading level={3}>
                  {isWithdrawn
                    ? "Tài liệu này đã bị thu hồi"
                    : "Phiên bản này đã được thay thế"}
                </Heading>
                <Text as="p" textWrap="pretty">
                  Không dùng nội dung này cho giao dịch hiện tại.
                  {activeSupersedingVersion
                    ? ` Phiên bản mới hơn hiện có: ${activeSupersedingVersion.document_version_id}.`
                    : ""}
                </Text>
                {isWithdrawn && (
                  <Text as="p" type="supporting" color="secondary" hasTabularNumbers>
                    {normalizeVi(passage.title)} · {normalizeVi(passage.clause_ref)} (tr.{" "}
                    {passage.page_number}) · Hiệu lực: {formatVnDate(passage.effective_from)}
                    {passage.effective_to ? ` → ${formatVnDate(passage.effective_to)}` : ""}
                  </Text>
                )}
              </VStack>
            </HStack>

            {activeSupersedingVersion && (
              <HStack align="center" wrap="wrap" gap={2}>
                <Button
                  label={
                    jumpingVersionId === activeSupersedingVersion.document_version_id
                      ? "Đang mở..."
                      : activeSupersedingVersion.status === "effective"
                        ? `Mở bản đang hiệu lực (${activeSupersedingVersion.document_version_id})`
                        : `Xem bản thay thế (${activeSupersedingVersion.document_version_id})`
                  }
                  variant="destructive"
                  size="sm"
                  isLoading={jumpingVersionId === activeSupersedingVersion.document_version_id}
                  isDisabled={jumpingVersionId === activeSupersedingVersion.document_version_id}
                  onClick={() => onJumpToVersion(activeSupersedingVersion)}
                />
                <Button
                  label="Xem lịch sử"
                  variant="secondary"
                  size="sm"
                  href="#lineage-table"
                />
              </HStack>
            )}
          </HStack>
        </Card>
      )}

      {!isWithdrawnOrStale && isUnpublishedState && (
        <Banner
          status="info"
          collapsible={false}
          role="note"
          title="Trạng thái nội bộ chưa phát hành"
          description={
            passage.status === "scheduled"
              ? `Phiên bản này đã lên lịch và chỉ bắt đầu có hiệu lực từ ngày ${formatVnDate(passage.effective_from)}. Chưa áp dụng cho giao dịch hôm nay.`
              : "Trích đoạn này đang ở trạng thái nội bộ chưa phát hành (bản nháp, chờ duyệt hoặc cách ly). Chỉ dùng để rà soát quản trị."
          }
        />
      )}

      <Card padding={4}>
        <VStack gap={3}>
          <HStack justify="between" align="start" wrap="wrap" gap={2}>
            <Heading level={2}>{normalizeVi(passage.title)}</Heading>
            <LifecycleBadge status={passage.status} />
          </HStack>

          {withdrawnFailClosed || isWithdrawn ? (
            <Banner
              status="error"
              collapsible={false}
              title="Nội dung đã bị chặn (fail-closed)"
              description="Nội dung nguyên văn không được hiển thị do phiên bản tài liệu này đã bị thu hồi (fail-closed). Vui lòng đối chiếu thông tin tài liệu nguồn bên dưới hoặc mở phiên bản đang hiệu lực trong Lịch sử phiên bản."
            />
          ) : (
            <Blockquote>
              <Text
                as="p"
                textWrap="pretty"
                style={{ whiteSpace: "pre-wrap", maxWidth: "70ch" }}
              >
                {normalizeVi(passage.content)}
              </Text>
            </Blockquote>
          )}
        </VStack>
      </Card>

      <Card padding={4}>
        <VStack gap={3}>
          <Heading level={3}>Thông tin tài liệu nguồn</Heading>
          <MetadataList columns="multi">
            <MetadataListItem label="Mã trích đoạn">
              <Code style={TABULAR_NOWRAP_CODE_STYLE}>{passage.passage_id}</Code>
            </MetadataListItem>
            <MetadataListItem label="Tài liệu">
              <HStack wrap="wrap" gap={1} align="center">
                <Code style={TABULAR_NOWRAP_CODE_STYLE}>{passage.document_id}</Code>
                <Text color="secondary">·</Text>
                <Code style={TABULAR_NOWRAP_CODE_STYLE}>{passage.document_version_id}</Code>
              </HStack>
            </MetadataListItem>
            <MetadataListItem label="Điều khoản">
              <Text hasTabularNumbers>
                {normalizeVi(passage.clause_ref)} (tr. {passage.page_number})
              </Text>
            </MetadataListItem>
            <MetadataListItem label="Hiệu lực">
              <Text hasTabularNumbers>
                {formatVnDate(passage.effective_from)} →{" "}
                {passage.effective_to ? formatVnDate(passage.effective_to) : "Không giới hạn"}
              </Text>
            </MetadataListItem>
            <MetadataListItem label="Đối tượng áp dụng">
              <Text>{passage.audience.join(", ") || "—"}</Text>
            </MetadataListItem>
            <MetadataListItem label="Phụ lục">
              <Text>
                {passage.has_essential_attachments ? "Đầy đủ" : "Thiếu phụ lục"}
              </Text>
            </MetadataListItem>
            <MetadataListItem label="Nguồn gốc">
              <Text type="code" wordBreak="break-all">
                {passage.source_ref}
              </Text>
            </MetadataListItem>
            {lineage ? (
              <MetadataListItem label="Đơn vị phụ trách">
                <Text>
                  {normalizeVi(lineage.owner)} ·{" "}
                  {AUTHORITY_TIER_LABELS[lineage.authority_tier] ?? lineage.authority_tier} (
                  {POLICY_FAMILY_LABELS_VI[lineage.policy_family] ?? lineage.policy_family})
                </Text>
              </MetadataListItem>
            ) : lineageLoading ? (
              <MetadataListItem label="Đơn vị phụ trách">
                <Text color="secondary">Đang tải thông tin chủ sở hữu...</Text>
              </MetadataListItem>
            ) : null}
            {snapshotAge?.snapshot_age_hours != null && (
              <MetadataListItem label="Độ tuổi dữ liệu">
                <span style={{ fontVariantNumeric: "tabular-nums" }}>
                  <StatusBadge
                    tone={snapshotAge.is_stale ? "err" : "ok"}
                    label={`${snapshotAge.snapshot_age_hours} giờ${snapshotAge.is_stale ? " (Cần cập nhật)" : ""}`}
                    dot={false}
                  />
                </span>
              </MetadataListItem>
            )}
          </MetadataList>
        </VStack>
      </Card>

      {lineageLoading ? (
        <VStack id="lineage-table">
          <SkeletonCard lines={3} label="Đang tải lịch sử phiên bản" />
        </VStack>
      ) : lineage && lineage.versions.length > 0 ? (
        <Card id="lineage-table" padding={4}>
          <VStack gap={3}>
            <Heading level={3}>Lịch sử phiên bản</Heading>
            <ScrollableArea axis="inline" label="Lịch sử phiên bản tài liệu">
              <Table
                density="compact"
                dividers="rows"
                hasHover
                aria-label="Lịch sử phiên bản tài liệu"
              >
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Phiên bản</TableHeaderCell>
                    <TableHeaderCell>Trạng thái</TableHeaderCell>
                    <TableHeaderCell>Hiệu lực từ</TableHeaderCell>
                    <TableHeaderCell>Đến ngày</TableHeaderCell>
                    <TableHeaderCell>Thời điểm ghi nhận</TableHeaderCell>
                    <TableHeaderCell>Thay thế cho</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {lineage.versions.map((entry) => {
                    const isCurrent =
                      entry.document_version_id === passage.document_version_id;
                    const isRecommendedActive =
                      isWithdrawnOrStale &&
                      activeSupersedingVersion?.document_version_id ===
                        entry.document_version_id;
                    return (
                      <TableRow key={entry.document_version_id}>
                        <TableCell>
                          <HStack align="center" wrap="wrap" gap={1.5}>
                            <Code style={TABULAR_NOWRAP_CODE_STYLE}>
                              {entry.document_version_id}
                            </Code>
                            {isCurrent && <Token label="đang xem" size="sm" color="green" />}
                            {isRecommendedActive && (
                              <Button
                                label={
                                  jumpingVersionId === entry.document_version_id
                                    ? "Đang mở..."
                                    : "Mở bản này"
                                }
                                variant="secondary"
                                size="sm"
                                isLoading={jumpingVersionId === entry.document_version_id}
                                isDisabled={jumpingVersionId === entry.document_version_id}
                                onClick={() => onJumpToVersion(entry)}
                              />
                            )}
                          </HStack>
                        </TableCell>
                        <TableCell>
                          <LifecycleBadge status={entry.status} />
                        </TableCell>
                        <TableCell>
                          <Code color="secondary" style={TABULAR_NOWRAP_CODE_STYLE}>
                            {formatVnDate(entry.effective_from)}
                          </Code>
                        </TableCell>
                        <TableCell>
                          <Code color="secondary" style={TABULAR_NOWRAP_CODE_STYLE}>
                            {entry.effective_to ? formatVnDate(entry.effective_to) : "—"}
                          </Code>
                        </TableCell>
                        <TableCell>
                          <Code color="secondary" style={TABULAR_NOWRAP_CODE_STYLE}>
                            {formatVnDateTime(entry.recorded_at)}
                          </Code>
                        </TableCell>
                        <TableCell>
                          {entry.supersedes ? (
                            <Code color="secondary" style={TABULAR_NOWRAP_CODE_STYLE}>
                              {entry.supersedes}
                            </Code>
                          ) : (
                            <Text color="secondary">—</Text>
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </ScrollableArea>
          </VStack>
        </Card>
      ) : null}
    </VStack>
  );
}
