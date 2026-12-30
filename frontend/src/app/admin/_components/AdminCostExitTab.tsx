"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { EmptyState } from "../../../components/ui/EmptyState";
import { SkeletonCard } from "../../../components/ui/Skeleton";
import {
  downloadOpenExportBundle,
  formatApiError,
  getMonthlyCostMeter,
  type OpenExportBundleDownload,
} from "../../../lib/api";
import type { CostMeterSummary } from "../../../types/answer";
import { AdminKpiCard, triggerBlobDownload } from "./AdminEmergencyEffortTabs";

function calcPercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

function progressVariant(percent: number): "error" | "warning" | "accent" {
  if (percent >= 95) return "error";
  if (percent >= 80) return "warning";
  return "accent";
}

function formatByteSize(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${bytes} B`;
}

function formatEstimatedCostVnd(amount?: number): string {
  const safe = typeof amount === "number" && Number.isFinite(amount) ? Math.max(0, amount) : 0;
  return `${Math.round(safe).toLocaleString("vi-VN")} VND`;
}

interface AdminCostExitTabProps {
  canManagePolicies: boolean;
  includesAuditLogs: boolean;
  onReportSuccess: (msg: string) => void;
  onReportError: (msg: string) => void;
  onClearError?: () => void;
}

export default function AdminCostExitTab({
  canManagePolicies,
  includesAuditLogs,
  onReportSuccess,
  onReportError,
  onClearError,
}: AdminCostExitTabProps) {
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [costLoading, setCostLoading] = useState(false);
  const [handoverDownload, setHandoverDownload] = useState<OpenExportBundleDownload | null>(null);
  const [handoverLoading, setHandoverLoading] = useState(false);

  const mountedRef = useRef(true);
  const costSeqRef = useRef(0);

  const fetchCostMeter = useCallback(
    async (clearError = false) => {
      const seq = ++costSeqRef.current;
      if (clearError) onClearError?.();
      setCostLoading(true);
      try {
        const data = await getMonthlyCostMeter();
        if (!mountedRef.current || seq !== costSeqRef.current) return;
        setCostMeter(data);
      } catch (err) {
        if (!mountedRef.current || seq !== costSeqRef.current) return;
        onReportError(formatApiError(err, "Không thể tải thông tin định mức & chi phí."));
      } finally {
        if (mountedRef.current && seq === costSeqRef.current) {
          setCostLoading(false);
        }
      }
    },
    [onClearError, onReportError]
  );

  useEffect(() => {
    mountedRef.current = true;
    if (canManagePolicies) {
      void fetchCostMeter(false);
    }
    return () => {
      mountedRef.current = false;
      costSeqRef.current += 1;
    };
  }, [canManagePolicies, fetchCostMeter]);

  async function handleExportHandover() {
    onClearError?.();
    setHandoverLoading(true);
    try {
      const result = await downloadOpenExportBundle();
      if (!mountedRef.current) return;
      triggerBlobDownload(result.blob, result.filename);
      setHandoverDownload(result);
      onReportSuccess(`Đã xuất gói bàn giao ZIP v2.0 (${result.filename}).`);
    } catch (err) {
      if (!mountedRef.current) return;
      onReportError(formatApiError(err, "Không thể xuất dữ liệu bàn giao."));
    } finally {
      if (mountedRef.current) {
        setHandoverLoading(false);
      }
    }
  }

  const pkgPercent = costMeter ? calcPercent(costMeter.total_packages, costMeter.package_quota) : 0;
  const llmPercent = costMeter
    ? calcPercent(costMeter.total_llm_calls, costMeter.llm_call_quota)
    : 0;

  const handoverDatasetFiles = [
    "passages.csv",
    "critical_fields.csv",
    "policy_versions.jsonl",
    "policy_lifecycle_events.jsonl",
    "referrals.jsonl",
    "feedback_candidates.jsonl",
    ...(includesAuditLogs ? ["audit_logs.jsonl"] : []),
    "manifest.json",
  ];

  return (
    <VStack id="admin-panel-cost" role="tabpanel" aria-labelledby="admin-tab-cost" gap={4}>
      {canManagePolicies ? (
        <Card padding={4}>
          <VStack gap={4}>
            <HStack justify="between" align="start" wrap="wrap" gap={3}>
              <VStack gap={1}>
                <Heading level={2} textWrap="balance">
                  Định mức &amp; Chi phí hàng tháng
                </Heading>
                <Text size="sm" color="secondary" textWrap="pretty">
                  Theo dõi mức sử dụng gói trả lời, lượt gọi AI và token trong chu kỳ hiện tại.
                </Text>
              </VStack>
              <Button
                label="Tải định mức"
                variant="secondary"
                size="sm"
                isDisabled={costLoading}
                isLoading={costLoading}
                onClick={() => void fetchCostMeter(true)}
              />
            </HStack>

            {costLoading && !costMeter ? (
              <SkeletonCard lines={3} showHeader={false} label="Đang tải định mức sử dụng" />
            ) : costMeter ? (
              <VStack gap={4}>
                <VStack gap={4} style={{ fontVariantNumeric: "tabular-nums" }}>
                  <ProgressBar
                    label={`Gói trả lời (${costMeter.month_key})`}
                    value={costMeter.total_packages}
                    max={costMeter.package_quota}
                    variant={progressVariant(pkgPercent)}
                    hasValueLabel
                    formatValueLabel={(v, m) => `${v} / ${m} (${calcPercent(v, m)}%)`}
                  />

                  <ProgressBar
                    label="Lượt gọi mô hình AI"
                    value={costMeter.total_llm_calls}
                    max={costMeter.llm_call_quota}
                    variant={progressVariant(llmPercent)}
                    hasValueLabel
                    formatValueLabel={(v, m) => `${v} / ${m} (${calcPercent(v, m)}%)`}
                  />
                </VStack>

                <Grid columns={{ minWidth: 180 }} gap={3}>
                  <AdminKpiCard
                    label="Chi phí ước tính"
                    valueTestId="cost-estimated-vnd"
                    value={
                      <Text size="lg" weight="bold" hasTabularNumbers justify="end" display="block">
                        {formatEstimatedCostVnd(costMeter.total_estimated_cost_vnd)}
                      </Text>
                    }
                  />
                  <AdminKpiCard
                    label="Token đầu vào"
                    value={
                      <Text size="lg" weight="bold" hasTabularNumbers justify="end" display="block">
                        {costMeter.total_input_tokens.toLocaleString("vi-VN")}
                      </Text>
                    }
                  />
                  <AdminKpiCard
                    label="Token đầu ra"
                    value={
                      <Text size="lg" weight="bold" hasTabularNumbers justify="end" display="block">
                        {costMeter.total_output_tokens.toLocaleString("vi-VN")}
                      </Text>
                    }
                  />
                  <AdminKpiCard
                    label="Lượt tạm dừng (Hold)"
                    value={
                      <Text size="lg" weight="bold" hasTabularNumbers justify="end" display="block">
                        {costMeter.hold_count}
                      </Text>
                    }
                  />
                  <AdminKpiCard
                    label="Lỗi hệ thống"
                    value={
                      <Text size="lg" weight="bold" hasTabularNumbers justify="end" display="block">
                        {costMeter.error_count}
                      </Text>
                    }
                  />
                </Grid>
              </VStack>
            ) : (
              <EmptyState
                icon="document"
                title="Chưa tải dữ liệu định mức"
                actionLabel="Tải định mức"
                onAction={() => void fetchCostMeter(true)}
              />
            )}
          </VStack>
        </Card>
      ) : (
        <Card padding={4}>
          <Text size="sm" color="secondary" textWrap="pretty">
            Thông tin định mức &amp; chi phí chỉ hiển thị cho Quản trị viên hoặc Chủ sở hữu chính
            sách.
          </Text>
        </Card>
      )}

      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={2} textWrap="balance">
                Xuất dữ liệu bàn giao (Open Handover)
              </Heading>
              <Text size="sm" color="secondary" textWrap="pretty">
                Xuất gói lưu trữ định dạng mở ZIP v2.0 (CSV UTF-8 &amp; JSONL kèm manifest SHA-256)
                không khóa công nghệ để bàn giao vận hành.
              </Text>
            </VStack>
            <Button
              label={handoverLoading ? "Đang xuất..." : "Xuất dữ liệu bàn giao"}
              variant="secondary"
              size="sm"
              data-testid="export-open-handover"
              isDisabled={handoverLoading}
              isLoading={handoverLoading}
              onClick={() => void handleExportHandover()}
            />
          </HStack>

          {handoverDownload ? (
            <VStack gap={3} data-testid="handover-export-summary">
              <Grid columns={{ minWidth: 200 }} gap={3}>
                <AdminKpiCard
                  label="Phiên bản lược đồ"
                  value={
                    <Text size="lg" weight="bold" hasTabularNumbers>
                      2.0
                    </Text>
                  }
                />
                <AdminKpiCard
                  label="Định dạng chuẩn"
                  value={
                    <Text size="lg" weight="bold">
                      ZIP (CSV + JSONL)
                    </Text>
                  }
                  sub="open_zip_utf8_csv_jsonl"
                />
                <AdminKpiCard
                  label="Tệp đã tải xuống"
                  value={
                    <Code style={{ wordBreak: "break-word" }}>{handoverDownload.filename}</Code>
                  }
                />
                <AdminKpiCard
                  label="Dung lượng gói"
                  value={
                    <Text size="lg" weight="bold" hasTabularNumbers>
                      {formatByteSize(handoverDownload.sizeBytes)}
                    </Text>
                  }
                  sub="Đã loại trừ hồ sơ CRM O1"
                />
              </Grid>

              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text size="xsm" weight="semibold" color="secondary">
                    Mã kiểm toàn vẹn SHA-256 (X-CKPA-Export-SHA256)
                  </Text>
                  <Code
                    data-testid="handover-export-sha256"
                    style={{ fontVariantNumeric: "tabular-nums", wordBreak: "break-all" }}
                  >
                    {handoverDownload.sha256 ?? "Không có trong header phản hồi"}
                  </Code>
                </VStack>
              </Card>

              <HStack wrap="wrap" gap={2}>
                {handoverDatasetFiles.map((file) => (
                  <Token key={file} label={file} size="sm" />
                ))}
              </HStack>
            </VStack>
          ) : (
            <EmptyState
              icon="document"
              title="Chưa tạo gói bàn giao"
              description="Bấm Xuất dữ liệu bàn giao để tải xuống gói ZIP v2.0 gồm CSV UTF-8, JSONL và manifest kiểm toàn vẹn SHA-256."
            />
          )}
        </VStack>
      </Card>
    </VStack>
  );
}
