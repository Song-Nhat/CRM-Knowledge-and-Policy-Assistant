"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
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
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { RefreshIcon } from "../icons";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge, type StatusTone } from "../ui/StatusBadge";
import {
  downloadOpenExportBundle,
  downloadPilotEffortCsv,
  formatApiError,
  getMonthlyCostMeter,
  listPilotEffortLogs,
  previewOpenHandoverManifest,
  type OpenExportBundleDownload,
  type PilotEffortFilterParams,
} from "../../lib/api";
import { formatDurationMmSs, formatVnDateTime, toIsoDateString } from "../../lib/format";
import type {
  CostMeterSummary,
  OpenExportBundle,
  PilotArm,
  PilotEffortListResponse,
  PilotEffortOutcome,
} from "../../types/answer";

export interface CostHandoverPanelProps {
  canViewCostMeter: boolean;
  canExportHandover: boolean;
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

const EFFORT_OUTCOME_OPTIONS = [
  { value: "all", label: "Tất cả kết quả" },
  { value: "resolved", label: "Giải quyết được" },
  { value: "needs_referral", label: "Cần chuyển Referral" },
  { value: "manual_lookup_needed", label: "Phải tra tay thêm" },
  { value: "unused_or_abandoned", label: "Chưa sử dụng" },
];

const PILOT_ARM_OPTIONS = [
  { value: "all", label: "Tất cả nhánh" },
  { value: "arm_a_manual", label: "Nhánh A (Tra cứu thủ công)" },
  { value: "arm_b_ckpa", label: "Nhánh B (CKPA)" },
];

const EFFORT_OUTCOME_META: Record<PilotEffortOutcome, { label: string; tone: StatusTone }> = {
  resolved: { label: "Giải quyết được", tone: "ok" },
  needs_referral: { label: "Cần chuyển Referral", tone: "warn" },
  manual_lookup_needed: { label: "Phải tra tay thêm", tone: "err" },
  unused_or_abandoned: { label: "Chưa sử dụng", tone: "neutral" },
};

const PILOT_ARM_LABELS: Record<PilotArm, string> = {
  arm_a_manual: "Nhánh A (Thủ công)",
  arm_b_ckpa: "Nhánh B (CKPA)",
};

function calcPercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

function progressVariant(percent: number): "error" | "warning" | "accent" {
  if (percent >= 95) return "error";
  if (percent >= 80) return "warning";
  return "accent";
}

function formatVnd(amount: number | undefined): string {
  if (typeof amount !== "number" || !Number.isFinite(amount)) return "0 ₫";
  return `${new Intl.NumberFormat("vi-VN").format(Math.round(amount))} ₫`;
}

function formatByteSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function currentMonthKeyVn(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Ho_Chi_Minh",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(new Date());
  const y = parts.find((p) => p.type === "year")?.value ?? "2026";
  const m = parts.find((p) => p.type === "month")?.value ?? "12";
  return `${y}-${m}`;
}

export function CostHandoverPanel({
  canViewCostMeter,
  canExportHandover,
  onSuccess,
  onError,
}: CostHandoverPanelProps) {
  const [monthKey, setMonthKey] = useState(currentMonthKeyVn);
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [costLoading, setCostLoading] = useState(false);

  const [manifestPreview, setManifestPreview] = useState<OpenExportBundle | null>(null);
  const [manifestLoading, setManifestLoading] = useState(false);
  const [handoverDownload, setHandoverDownload] = useState<OpenExportBundleDownload | null>(null);
  const [handoverLoading, setHandoverLoading] = useState(false);

  const [effortData, setEffortData] = useState<PilotEffortListResponse | null>(null);
  const [effortLoading, setEffortLoading] = useState(false);
  const [effortDateFrom, setEffortDateFrom] = useState("");
  const [effortDateTo, setEffortDateTo] = useState("");
  const [effortOutcome, setEffortOutcome] = useState<PilotEffortOutcome | "">("");
  const [effortPilotArm, setEffortPilotArm] = useState<PilotArm | "">("");
  const [exportingCsv, setExportingCsv] = useState(false);

  const buildEffortFilters = useCallback((): PilotEffortFilterParams => {
    return {
      ...(effortDateFrom ? { date_from: effortDateFrom } : {}),
      ...(effortDateTo ? { date_to: effortDateTo } : {}),
      ...(effortOutcome ? { outcome: effortOutcome } : {}),
      ...(effortPilotArm ? { pilot_arm: effortPilotArm } : {}),
    };
  }, [effortDateFrom, effortDateTo, effortOutcome, effortPilotArm]);

  const loadCostMeter = useCallback(
    async (targetMonth?: string) => {
      if (!canViewCostMeter) return;
      setCostLoading(true);
      try {
        const key = (targetMonth ?? monthKey).trim();
        const data = await getMonthlyCostMeter(key || undefined);
        setCostMeter(data);
      } catch (err) {
        onError(formatApiError(err, "Không thể tải định mức & chi phí tháng."));
      } finally {
        setCostLoading(false);
      }
    },
    [canViewCostMeter, monthKey, onError]
  );

  const loadEffortLogs = useCallback(
    async (event?: FormEvent) => {
      event?.preventDefault();
      setEffortLoading(true);
      try {
        const res = await listPilotEffortLogs(buildEffortFilters());
        setEffortData(res);
      } catch (err) {
        onError(formatApiError(err, "Không thể tải nhật ký nỗ lực Pilot."));
      } finally {
        setEffortLoading(false);
      }
    },
    [buildEffortFilters, onError]
  );

  useEffect(() => {
    if (canViewCostMeter) {
      void loadCostMeter();
    }
    void loadEffortLogs();
  }, [canViewCostMeter, loadCostMeter, loadEffortLogs]);

  async function handlePreviewManifest() {
    setManifestLoading(true);
    try {
      const data = await previewOpenHandoverManifest();
      setManifestPreview(data);
      onSuccess(`Đã tải xem trước Manifest gói bàn giao mở (v${data.schema_version}).`);
    } catch (err) {
      onError(formatApiError(err, "Không thể xem trước manifest bàn giao mở."));
    } finally {
      setManifestLoading(false);
    }
  }

  async function handleDownloadHandoverBundle() {
    setHandoverLoading(true);
    try {
      const result = await downloadOpenExportBundle();
      triggerBlobDownload(result.blob, result.filename);
      setHandoverDownload(result);
      onSuccess(`Đã tải gói bàn giao mở ZIP (${result.filename}).`);
    } catch (err) {
      onError(formatApiError(err, "Không thể tải gói bàn giao ZIP."));
    } finally {
      setHandoverLoading(false);
    }
  }

  async function handleExportEffortCsv() {
    setExportingCsv(true);
    try {
      const blob = await downloadPilotEffortCsv(buildEffortFilters());
      const dateStamp = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Ho_Chi_Minh",
      }).format(new Date());
      triggerBlobDownload(blob, `ckpa-pilot-effort-${dateStamp}.csv`);
      onSuccess("Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8).");
    } catch (err) {
      onError(formatApiError(err, "Không thể xuất CSV nhật ký nỗ lực Pilot."));
    } finally {
      setExportingCsv(false);
    }
  }

  const pkgPct = costMeter ? calcPercent(costMeter.total_packages, costMeter.package_quota) : 0;
  const llmPct = costMeter ? calcPercent(costMeter.total_llm_calls, costMeter.llm_call_quota) : 0;

  return (
    <VStack gap={4} data-testid="cost-handover-panel">
      {/* 1. Monthly Cost Meter (OPS 06) */}
      {canViewCostMeter && (
        <Card padding={4} data-testid="cost-meter-card">
          <VStack gap={3}>
            <HStack justify="between" align="center" wrap="wrap" gap={2}>
              <Heading level={2}>Định mức &amp; Chi phí Tháng (OPS 06)</Heading>
              <HStack gap={2} align="end">
                <TextInput
                  label="Tháng (YYYY-MM)"
                  placeholder="2026-12"
                  value={monthKey}
                  onChange={(val) => setMonthKey(val)}
                  width="150px"
                />
                <IconButton
                  label="Làm mới định mức chi phí"
                  tooltip="Làm mới định mức chi phí"
                  icon={<Icon icon={RefreshIcon} />}
                  size="sm"
                  variant="secondary"
                  isLoading={costLoading}
                  onClick={() => void loadCostMeter(monthKey)}
                />
              </HStack>
            </HStack>

            {costLoading && !costMeter ? (
              <SkeletonCard lines={3} label="Đang tải định mức chi phí" />
            ) : costMeter ? (
              <VStack gap={3}>
                <Grid columns={{ minWidth: 200 }} gap={3}>
                  <Card variant="muted" padding={3}>
                    <VStack gap={1.5}>
                      <Text size="xsm" color="secondary" weight="semibold">
                        Gói trả lời ({costMeter.month_key})
                      </Text>
                      <Heading level={3}>
                        {costMeter.total_packages} / {costMeter.package_quota}
                      </Heading>
                      <ProgressBar
                        label="Định mức gói trả lời"
                        value={pkgPct}
                        variant={progressVariant(pkgPct)}
                      />
                    </VStack>
                  </Card>

                  <Card variant="muted" padding={3}>
                    <VStack gap={1.5}>
                      <Text size="xsm" color="secondary" weight="semibold">
                        Lượt gọi LLM
                      </Text>
                      <Heading level={3}>
                        {costMeter.total_llm_calls} / {costMeter.llm_call_quota}
                      </Heading>
                      <ProgressBar
                        label="Định mức lượt gọi LLM"
                        value={llmPct}
                        variant={progressVariant(llmPct)}
                      />
                    </VStack>
                  </Card>

                  <Card variant="muted" padding={3}>
                    <VStack gap={1.5}>
                      <Text size="xsm" color="secondary" weight="semibold">
                        Chi phí ước tính (VND)
                      </Text>
                      <Heading level={3} data-testid="cost-meter-vnd">
                        {formatVnd(costMeter.total_estimated_cost_vnd)}
                      </Heading>
                      <Text size="xsm" color="secondary">
                        In: {costMeter.total_input_tokens.toLocaleString("vi-VN")} · Out:{" "}
                        {costMeter.total_output_tokens.toLocaleString("vi-VN")} · Hold:{" "}
                        {costMeter.hold_count} · Lỗi: {costMeter.error_count}
                      </Text>
                    </VStack>
                  </Card>
                </Grid>
              </VStack>
            ) : (
              <EmptyState title="Chưa có dữ liệu định mức" description="Chọn tháng YYYY-MM và làm mới." />
            )}
          </VStack>
        </Card>
      )}

      {/* 2. Open Handover Manifest Preview & ZIP Bundle (OPS 08 / DEL 04) */}
      {canExportHandover && (
        <Card padding={4} data-testid="open-handover-card">
          <VStack gap={3}>
            <HStack justify="between" align="center" wrap="wrap" gap={2}>
              <VStack gap={0.5}>
                <Heading level={2}>Gói Bàn giao Mở (OPS 08 / DEL 04)</Heading>
                <Text size="sm" color="secondary">
                  Xem trước manifest JSON (<Code>/audit/export-open</Code>) và tải gói ZIP v2.0 kèm
                  đối chiếu mã băm SHA-256.
                </Text>
              </VStack>
              <HStack gap={2} wrap="wrap">
                <Button
                  label={manifestLoading ? "Đang tải..." : "Xem trước Manifest"}
                  variant="secondary"
                  size="sm"
                  data-testid="preview-open-manifest-btn"
                  isLoading={manifestLoading}
                  onClick={() => void handlePreviewManifest()}
                />
                <Button
                  label={handoverLoading ? "Đang đóng gói..." : "Tải gói bàn giao ZIP (SHA-256)"}
                  variant="primary"
                  size="sm"
                  data-testid="open-export-bundle-btn"
                  isLoading={handoverLoading}
                  onClick={() => void handleDownloadHandoverBundle()}
                />
              </HStack>
            </HStack>

            {handoverDownload && (
              <Card variant="muted" padding={3} data-testid="handover-download-summary">
                <VStack gap={1}>
                  <Text size="sm" weight="semibold">
                    Tệp vừa xuất: <Code>{handoverDownload.filename}</Code> (
                    {formatByteSize(handoverDownload.sizeBytes)})
                  </Text>
                  <Text size="xsm" color="secondary" data-testid="handover-sha256">
                    SHA-256: <Code>{handoverDownload.sha256 ?? "Không khả dụng"}</Code>
                  </Text>
                </VStack>
              </Card>
            )}

            {manifestPreview && (
              <Collapsible
                defaultIsOpen
                trigger={
                  <Text weight="semibold" size="sm">
                    Manifest Preview ({manifestPreview.format} · v{manifestPreview.schema_version} ·{" "}
                    {manifestPreview.timezone})
                  </Text>
                }
              >
                <VStack gap={2} data-testid="open-manifest-preview">
                  <HStack gap={1.5} wrap="wrap">
                    {manifestPreview.included_datasets.map((ds) => (
                      <Token
                        key={ds}
                        label={`${ds}: ${manifestPreview.record_counts[ds] ?? 0}`}
                        size="sm"
                      />
                    ))}
                  </HStack>
                  <ScrollableArea axis="inline" label="Nội dung JSON Manifest">
                    <Code>{JSON.stringify(manifestPreview, null, 2)}</Code>
                  </ScrollableArea>
                </VStack>
              </Collapsible>
            )}
          </VStack>
        </Card>
      )}

      {/* 3. Pilot Effort Logs & CSV Export (Gate G3) */}
      <Card padding={4} data-testid="pilot-effort-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Nhật ký Nỗ lực Pilot (Gate G3)</Heading>
            <HStack gap={2}>
              <IconButton
                label="Làm mới nhật ký nỗ lực"
                tooltip="Làm mới nhật ký nỗ lực"
                icon={<Icon icon={RefreshIcon} />}
                size="sm"
                variant="secondary"
                isLoading={effortLoading}
                onClick={() => void loadEffortLogs()}
              />
              <Button
                label={exportingCsv ? "Đang xuất..." : "Xuất CSV Effort"}
                variant="secondary"
                size="sm"
                data-testid="export-effort-csv-btn"
                isLoading={exportingCsv}
                onClick={() => void handleExportEffortCsv()}
              />
            </HStack>
          </HStack>

          <HStack as="form" gap={2} align="end" wrap="wrap" onSubmit={loadEffortLogs}>
            <DateInput
              label="Từ ngày"
              value={toIsoDateString(effortDateFrom)}
              onChange={(val) => setEffortDateFrom(val ?? "")}
            />
            <DateInput
              label="Đến ngày"
              value={toIsoDateString(effortDateTo)}
              onChange={(val) => setEffortDateTo(val ?? "")}
            />
            <Selector
              label="Kết quả"
              options={EFFORT_OUTCOME_OPTIONS}
              value={effortOutcome || "all"}
              data-testid="effort-outcome-filter"
              onChange={(val) => setEffortOutcome(val === "all" ? "" : (val as PilotEffortOutcome))}
            />
            <Selector
              label="Nhánh Pilot"
              options={PILOT_ARM_OPTIONS}
              value={effortPilotArm || "all"}
              data-testid="effort-pilot-arm-filter"
              onChange={(val) => setEffortPilotArm(val === "all" ? "" : (val as PilotArm))}
            />
            <Button type="submit" label="Lọc" variant="primary" size="sm" isLoading={effortLoading} />
          </HStack>

          {effortLoading && !effortData ? (
            <SkeletonCard lines={3} label="Đang tải nhật ký nỗ lực Pilot" />
          ) : effortData ? (
            <VStack gap={3}>
              <Grid columns={{ minWidth: 160 }} gap={2}>
                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Tổng bản ghi / Ca
                  </Text>
                  <Heading level={3}>
                    {effortData.summary.total_logs} / {effortData.summary.distinct_tasks}
                  </Heading>
                </Card>
                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Tỷ lệ giải quyết (Resolved)
                  </Text>
                  <Heading level={3}>
                    {(effortData.summary.resolved_rate * 100).toFixed(1)}%
                  </Heading>
                </Card>
                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Thời gian trung bình
                  </Text>
                  <Heading level={3}>
                    {formatDurationMmSs(Math.round(effortData.summary.avg_total_seconds))}
                  </Heading>
                </Card>
                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Ca mất nỗ lực (Lost Effort)
                  </Text>
                  <Heading level={3}>{effortData.summary.lost_effort_count}</Heading>
                </Card>
              </Grid>

              {effortData.items.length === 0 ? (
                <EmptyState
                  title="Không có bản ghi nỗ lực phù hợp"
                  description="Thử mở rộng khoảng ngày hoặc bỏ bộ lọc kết quả."
                />
              ) : (
                <ScrollableArea axis="inline" label="Bảng nhật ký nỗ lực Pilot">
                  <Table hasHover isStriped>
                    <TableHeader>
                      <TableRow>
                        <TableHeaderCell>Thời điểm (VN)</TableHeaderCell>
                        <TableHeaderCell>Nhân sự / Task</TableHeaderCell>
                        <TableHeaderCell>Nhánh</TableHeaderCell>
                        <TableHeaderCell>Kết quả</TableHeaderCell>
                        <TableHeaderCell>Tổng thời gian</TableHeaderCell>
                        <TableHeaderCell>Ghi chú</TableHeaderCell>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {effortData.items.map((item) => {
                        const meta = EFFORT_OUTCOME_META[item.outcome];
                        return (
                          <TableRow key={item.id}>
                            <TableCell>{formatVnDateTime(item.created_at)}</TableCell>
                            <TableCell>
                              <VStack gap={0.5}>
                                <Code>{item.actor_id}</Code>
                                <Text size="xsm" color="secondary">
                                  {item.task_id}
                                </Text>
                              </VStack>
                            </TableCell>
                            <TableCell>{PILOT_ARM_LABELS[item.pilot_arm]}</TableCell>
                            <TableCell>
                              <StatusBadge tone={meta.tone} label={meta.label} />
                            </TableCell>
                            <TableCell>{formatDurationMmSs(item.total_seconds)}</TableCell>
                            <TableCell>{item.note ?? "—"}</TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </ScrollableArea>
              )}
            </VStack>
          ) : (
            <EmptyState title="Chưa có dữ liệu nỗ lực" description="Nhấn làm mới để tải." />
          )}
        </VStack>
      </Card>
    </VStack>
  );
}
