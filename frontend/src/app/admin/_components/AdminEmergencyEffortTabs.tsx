"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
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

import { EmptyState } from "../../../components/ui/EmptyState";
import { SkeletonCard } from "../../../components/ui/Skeleton";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import {
  downloadPilotEffortCsv,
  formatApiError,
  getEmergencyDisableState,
  listPilotEffortLogs,
  setEmergencyDisable,
  type PilotEffortFilterParams,
} from "../../../lib/api";
import {
  EFFORT_OUTCOME_LABELS_VI,
  formatDurationMmSs,
  formatVnDateTime,
  toIsoDateString,
} from "../../../lib/format";
import type {
  EmergencyDisableState,
  PilotArm,
  PilotEffortListResponse,
  PilotEffortOutcome,
  StatusTone,
} from "../../../types/answer";

type AdminConfirmKind = "lifecycle_withdraw" | "instant_withdraw" | "emergency_toggle" | "reindex";

export interface AdminConfirmRequest {
  kind: AdminConfirmKind;
  title: string;
  description: string;
  tone: "danger" | "primary";
  requireCheckLabel?: string;
  confirmLabel: string;
  errorFallback?: string;
  execute: () => Promise<void>;
}

const EMERGENCY_CONFIRM_CHECK =
  "Tôi xác nhận đã thông báo bộ phận vận hành và hiểu tác động tới toàn bộ nhân viên.";

const EFFORT_OUTCOME_TONES: Record<PilotEffortOutcome, StatusTone> = {
  resolved: "ok",
  needs_referral: "warn",
  manual_lookup_needed: "err",
  unused_or_abandoned: "neutral",
};

const EFFORT_OUTCOME_OPTIONS = [
  { value: "all", label: "Tất cả kết quả" },
  ...(Object.entries(EFFORT_OUTCOME_LABELS_VI) as [PilotEffortOutcome, string][]).map(
    ([value, label]) => ({ value, label })
  ),
];

const PILOT_ARM_OPTIONS = [
  { value: "all", label: "Tất cả nhánh" },
  { value: "arm_a_manual", label: "Nhánh A (Tra cứu thủ công)" },
  { value: "arm_b_ckpa", label: "Nhánh B (CKPA)" },
];

const PILOT_ARM_LABELS: Record<PilotArm, string> = {
  arm_a_manual: "Nhánh A (Tra cứu thủ công)",
  arm_b_ckpa: "Nhánh B (CKPA)",
};

const TABULAR_NOWRAP_STYLE = {
  fontVariantNumeric: "tabular-nums",
  whiteSpace: "nowrap",
} as const;

const CLAMP_CELL_STYLE = {
  maxWidth: "32ch",
  whiteSpace: "normal",
} as const;

// Solid error tokens ensure destructive actions stand out inside <Card variant="red">.
const SOLID_DESTRUCTIVE_STYLE = {
  backgroundColor: "var(--color-error)",
  color: "var(--color-on-error)",
  border: "1px solid var(--color-error)",
} as const;

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function AdminKpiCard({
  label,
  value,
  sub,
  valueTestId,
}: {
  label: string;
  value: ReactNode;
  sub?: string;
  valueTestId?: string;
}) {
  return (
    <Card variant="muted" padding={3}>
      <VStack gap={1}>
        <Text size="xsm" weight="semibold" color="secondary">
          {label}
        </Text>
        <VStack data-testid={valueTestId}>{value}</VStack>
        {sub && (
          <Text size="xsm" color="secondary" textWrap="pretty">
            {sub}
          </Text>
        )}
      </VStack>
    </Card>
  );
}

interface AdminEmergencyTabProps {
  canManagePolicies: boolean;
  onReportSuccess: (msg: string) => void;
  onReportError: (msg: string) => void;
  onClearError?: () => void;
  onRequestConfirm: (action: AdminConfirmRequest) => void;
}

export function AdminEmergencyTab({
  canManagePolicies,
  onReportSuccess,
  onReportError,
  onClearError,
  onRequestConfirm,
}: AdminEmergencyTabProps) {
  const [emergencyState, setEmergencyState] = useState<EmergencyDisableState | null>(null);
  const [emergencyLoading, setEmergencyLoading] = useState(false);
  const [emergencyReason, setEmergencyReason] = useState("");

  const mountedRef = useRef(true);
  const emergencySeqRef = useRef(0);

  const fetchEmergencyState = useCallback(
    async (clearError = false) => {
      const seq = ++emergencySeqRef.current;
      if (clearError) onClearError?.();
      setEmergencyLoading(true);
      try {
        const state = await getEmergencyDisableState();
        if (!mountedRef.current || seq !== emergencySeqRef.current) return;
        setEmergencyState(state);
      } catch (err) {
        if (!mountedRef.current || seq !== emergencySeqRef.current) return;
        onReportError(formatApiError(err, "Không thể kiểm tra trạng thái tạm khóa khẩn cấp."));
      } finally {
        if (mountedRef.current && seq === emergencySeqRef.current) {
          setEmergencyLoading(false);
        }
      }
    },
    [onClearError, onReportError]
  );

  useEffect(() => {
    mountedRef.current = true;
    void fetchEmergencyState(false);
    return () => {
      mountedRef.current = false;
      emergencySeqRef.current += 1;
    };
  }, [fetchEmergencyState]);

  function requestEmergencyToggle() {
    onClearError?.();
    const reason = emergencyReason.trim();
    if (reason.length < 5) {
      onReportError("Lý do thay đổi chế độ tạm khóa phải có ít nhất 5 ký tự.");
      return;
    }
    const nextDisabled = !(emergencyState?.disabled ?? false);
    onRequestConfirm({
      kind: "emergency_toggle",
      title: nextDisabled ? "Xác nhận bật tạm khóa khẩn cấp" : "Xác nhận mở lại hệ thống tra cứu",
      description: nextDisabled
        ? `Hệ thống sẽ tạm dừng trả lời tự động cho toàn bộ nhân viên và chuyển sang tra cứu CSV thủ công / chuyển xử lý. Lý do: "${reason}".`
        : `Hệ thống sẽ mở lại chức năng tra cứu chính sách tự động cho toàn bộ nhân viên. Lý do: "${reason}".`,
      tone: nextDisabled ? "danger" : "primary",
      requireCheckLabel: EMERGENCY_CONFIRM_CHECK,
      confirmLabel: nextDisabled ? "Xác nhận tạm khóa" : "Xác nhận mở lại",
      errorFallback: "Không thể cập nhật chế độ tạm khóa khẩn cấp.",
      execute: async () => {
        const updated = await setEmergencyDisable({ disabled: nextDisabled, reason });
        // Invalidate any slower in-flight GET so it can never overwrite the committed OPS 05 toggle.
        emergencySeqRef.current += 1;
        if (mountedRef.current) {
          setEmergencyState(updated);
          setEmergencyLoading(false);
          setEmergencyReason("");
        }
        if (typeof window !== "undefined") {
          window.dispatchEvent(new Event("ckpa-emergency-change"));
        }
        onReportSuccess(
          updated.disabled
            ? "Đã bật chế độ tạm khóa khẩn cấp (chuyển sang tra cứu thủ công & chuyển xử lý)."
            : "Đã tắt chế độ tạm khóa khẩn cấp, hệ thống hoạt động bình thường."
        );
      },
    });
  }

  return (
    <VStack
      id="admin-panel-emergency"
      role="tabpanel"
      aria-labelledby="admin-tab-emergency"
      gap={4}
    >
      <Card variant={canManagePolicies ? "red" : "default"} padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="center" wrap="wrap" gap={3}>
            <HStack align="center" gap={2} wrap="wrap">
              <Heading level={2} textWrap="balance">
                Chế độ tạm khóa khẩn cấp
              </Heading>
              {emergencyState ? (
                <StatusBadge
                  tone={emergencyState.disabled ? "err" : "ok"}
                  label={emergencyState.disabled ? "Đang tạm khóa" : "Đang hoạt động"}
                  data-testid="emergency-status-badge"
                />
              ) : (
                <StatusBadge tone="neutral" label="Đang kiểm tra" />
              )}
            </HStack>
            <Button
              label="Kiểm tra trạng thái"
              variant="secondary"
              size="sm"
              isDisabled={emergencyLoading}
              isLoading={emergencyLoading}
              onClick={() => void fetchEmergencyState(true)}
            />
          </HStack>

          {emergencyLoading && !emergencyState ? (
            <SkeletonCard lines={2} showHeader={false} label="Đang tải trạng thái tạm khóa" />
          ) : (
            <VStack gap={3}>
              <Text size="sm" color="secondary" textWrap="pretty">
                Khi bật tạm khóa, hệ thống dừng sinh câu trả lời tự động và hướng dẫn nhân viên
                dùng kho CSV dự phòng hoặc tạo phiếu chuyển xử lý. Thao tác bật/tắt yêu cầu xác
                nhận 2 bước.
              </Text>

              {(emergencyState?.reason ||
                emergencyState?.updated_at_vn ||
                emergencyState?.actor_id) && (
                <Card variant="muted" padding={3} data-testid="emergency-audit-metadata">
                  <VStack gap={1}>
                    {emergencyState.reason && (
                      <Text size="sm" textWrap="pretty">
                        Lý do gần nhất: {emergencyState.reason}
                      </Text>
                    )}
                    {emergencyState.updated_at_vn && (
                      <Text size="xsm" color="secondary">
                        Cập nhật:{" "}
                        <Code style={TABULAR_NOWRAP_STYLE}>
                          {formatVnDateTime(emergencyState.updated_at_vn)}
                        </Code>
                      </Text>
                    )}
                    {emergencyState.actor_id && (
                      <Text size="xsm" color="secondary">
                        Người thực hiện: <Code>{emergencyState.actor_id}</Code>
                      </Text>
                    )}
                  </VStack>
                </Card>
              )}

              {canManagePolicies ? (
                <VStack gap={3} maxWidth={600}>
                  <TextInput
                    label="Lý do tạm khóa khẩn cấp"
                    placeholder="Nhập lý do bật/tắt tạm khóa (tối thiểu 5 ký tự)..."
                    value={emergencyReason}
                    onChange={(v) => setEmergencyReason(v.slice(0, 500))}
                  />
                  <HStack>
                    <Button
                      label={emergencyState?.disabled ? "Tắt tạm khóa" : "Bật tạm khóa"}
                      variant={emergencyState?.disabled ? "primary" : "destructive"}
                      style={emergencyState?.disabled ? undefined : SOLID_DESTRUCTIVE_STYLE}
                      isDisabled={!emergencyState || emergencyLoading}
                      onClick={requestEmergencyToggle}
                    />
                  </HStack>
                </VStack>
              ) : (
                <Text
                  size="sm"
                  color="secondary"
                  textWrap="pretty"
                  data-testid="emergency-readonly-notice"
                >
                  Bạn đang xem ở chế độ chỉ đọc. Chỉ Quản trị viên hoặc Chủ sở hữu chính sách mới
                  có quyền bật hoặc tắt chế độ tạm khóa khẩn cấp.
                </Text>
              )}
            </VStack>
          )}
        </VStack>
      </Card>
    </VStack>
  );
}

interface AdminEffortTabProps {
  initialPilotArm: PilotArm | "";
  initialOutcome: PilotEffortOutcome | "";
  onSyncFilters: (filters: { pilotArm: PilotArm | ""; outcome: PilotEffortOutcome | "" }) => void;
  onReportSuccess: (msg: string) => void;
  onReportError: (msg: string) => void;
  onClearError?: () => void;
}

export function AdminEffortTab({
  initialPilotArm,
  initialOutcome,
  onSyncFilters,
  onReportSuccess,
  onReportError,
  onClearError,
}: AdminEffortTabProps) {
  const [effortData, setEffortData] = useState<PilotEffortListResponse | null>(null);
  const [effortLoading, setEffortLoading] = useState(false);
  const [effortDateFrom, setEffortDateFrom] = useState("");
  const [effortDateTo, setEffortDateTo] = useState("");
  const [effortOutcome, setEffortOutcome] = useState<PilotEffortOutcome | "">(initialOutcome);
  const [effortPilotArm, setEffortPilotArm] = useState<PilotArm | "">(initialPilotArm);
  const [exportingCsv, setExportingCsv] = useState(false);

  const mountedRef = useRef(true);
  const reqSeqRef = useRef(0);
  // Track last URL filter pair fetched or applied so self-triggered router.replace does not double-fetch.
  const syncedUrlFiltersRef = useRef<{
    pilotArm: PilotArm | "";
    outcome: PilotEffortOutcome | "";
  } | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      reqSeqRef.current += 1;
      syncedUrlFiltersRef.current = null;
    };
  }, []);

  const fetchEffortLogs = useCallback(
    async (filters: PilotEffortFilterParams) => {
      const seq = ++reqSeqRef.current;
      setEffortLoading(true);
      try {
        const res = await listPilotEffortLogs(filters);
        if (!mountedRef.current || seq !== reqSeqRef.current) return;
        setEffortData(res);
      } catch (err) {
        if (!mountedRef.current || seq !== reqSeqRef.current) return;
        onReportError(formatApiError(err, "Không thể tải nhật ký nỗ lực Pilot."));
      } finally {
        if (mountedRef.current && seq === reqSeqRef.current) {
          setEffortLoading(false);
        }
      }
    },
    [onReportError]
  );

  useEffect(() => {
    const prev = syncedUrlFiltersRef.current;
    if (prev && prev.pilotArm === initialPilotArm && prev.outcome === initialOutcome) {
      return;
    }
    syncedUrlFiltersRef.current = { pilotArm: initialPilotArm, outcome: initialOutcome };
    setEffortPilotArm(initialPilotArm);
    setEffortOutcome(initialOutcome);
    void fetchEffortLogs({
      ...(initialOutcome ? { outcome: initialOutcome } : {}),
      ...(initialPilotArm ? { pilot_arm: initialPilotArm } : {}),
    });
  }, [initialPilotArm, initialOutcome, fetchEffortLogs]);

  const buildEffortFilters = useCallback((): PilotEffortFilterParams => {
    return {
      ...(effortDateFrom ? { date_from: effortDateFrom } : {}),
      ...(effortDateTo ? { date_to: effortDateTo } : {}),
      ...(effortOutcome ? { outcome: effortOutcome } : {}),
      ...(effortPilotArm ? { pilot_arm: effortPilotArm } : {}),
    };
  }, [effortDateFrom, effortDateTo, effortOutcome, effortPilotArm]);

  async function handleFilterSubmit(event: FormEvent) {
    event.preventDefault();
    onClearError?.();
    syncedUrlFiltersRef.current = { pilotArm: effortPilotArm, outcome: effortOutcome };
    onSyncFilters({ pilotArm: effortPilotArm, outcome: effortOutcome });
    await fetchEffortLogs(buildEffortFilters());
  }

  async function handleExportEffortCsv() {
    onClearError?.();
    setExportingCsv(true);
    try {
      const blob = await downloadPilotEffortCsv(buildEffortFilters());
      if (!mountedRef.current) return;
      const dateStamp = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Ho_Chi_Minh",
      }).format(new Date());
      triggerBlobDownload(blob, `ckpa-pilot-effort-${dateStamp}.csv`);
      onReportSuccess("Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8).");
    } catch (err) {
      if (!mountedRef.current) return;
      onReportError(formatApiError(err, "Không thể xuất CSV nhật ký nỗ lực Pilot."));
    } finally {
      if (mountedRef.current) {
        setExportingCsv(false);
      }
    }
  }

  return (
    <VStack id="admin-panel-effort" role="tabpanel" aria-labelledby="admin-tab-effort" gap={4}>
      {effortLoading && !effortData ? (
        <SkeletonCard lines={4} label="Đang tải nhật ký nỗ lực Pilot" />
      ) : (
        <VStack gap={4}>
          <Grid columns={{ minWidth: 200 }} gap={3} data-testid="effort-kpi-grid">
            <AdminKpiCard
              label="Số ca phân biệt"
              valueTestId="effort-kpi-tasks"
              value={
                <Text size="lg" weight="bold" hasTabularNumbers>
                  {effortData?.summary.distinct_tasks ?? 0}
                </Text>
              }
              sub={`${effortData?.summary.total_logs ?? 0} lượt ghi nhận`}
            />

            <AdminKpiCard
              label="Thời gian TB / ca"
              valueTestId="effort-kpi-avg"
              value={
                <Text size="lg" weight="bold" hasTabularNumbers>
                  {formatDurationMmSs(Math.round(effortData?.summary.avg_total_seconds ?? 0))}
                </Text>
              }
              sub="Tổng tra cứu + đối chiếu + tra tay"
            />

            <AdminKpiCard
              label="Tỷ lệ giải quyết"
              valueTestId="effort-kpi-resolved"
              value={
                <Text size="lg" weight="bold" hasTabularNumbers>
                  {Math.round((effortData?.summary.resolved_rate ?? 0) * 100)}%
                </Text>
              }
              sub={`${effortData?.summary.resolved_count ?? 0} ca giải quyết được`}
            />

            <AdminKpiCard
              label="Nỗ lực phát sinh thêm"
              valueTestId="effort-kpi-lost"
              value={
                <Text size="lg" weight="bold" hasTabularNumbers>
                  {effortData?.summary.lost_effort_count ?? 0} ca ·{" "}
                  {formatDurationMmSs(effortData?.summary.total_lost_seconds ?? 0)}
                </Text>
              }
              sub="Ca cần chuyển Referral, tra tay thêm hoặc chưa sử dụng"
            />
          </Grid>

          <Card padding={4}>
            <VStack gap={4}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2} textWrap="balance">
                    Chi tiết nhật ký nỗ lực Pilot
                  </Heading>
                  <Text size="sm" color="secondary" textWrap="pretty">
                    Lọc theo ngày, kết quả xử lý hoặc xuất tệp CSV chuẩn UTF-8 để đánh giá Gate G3.
                  </Text>
                </VStack>
                <Button
                  label={exportingCsv ? "Đang xuất..." : "Xuất CSV (UTF-8)"}
                  variant="primary"
                  size="sm"
                  isDisabled={exportingCsv}
                  isLoading={exportingCsv}
                  data-testid="export-effort-csv"
                  onClick={() => void handleExportEffortCsv()}
                />
              </HStack>

              <VStack as="form" gap={3} onSubmit={(e) => void handleFilterSubmit(e)}>
                <Grid columns={{ minWidth: 180 }} gap={3} align="end">
                  <DateInput
                    label="Từ ngày"
                    value={toIsoDateString(effortDateFrom)}
                    onChange={(val) => setEffortDateFrom(val ?? "")}
                    hasClear
                  />

                  <DateInput
                    label="Đến ngày"
                    value={toIsoDateString(effortDateTo)}
                    onChange={(val) => setEffortDateTo(val ?? "")}
                    hasClear
                  />

                  <Selector
                    label="Kết quả ca"
                    options={EFFORT_OUTCOME_OPTIONS}
                    value={effortOutcome || "all"}
                    onChange={(val) =>
                      setEffortOutcome(!val || val === "all" ? "" : (val as PilotEffortOutcome))
                    }
                  />

                  <Selector
                    label="Nhánh Pilot"
                    data-testid="effort-pilot-arm-filter"
                    options={PILOT_ARM_OPTIONS}
                    value={effortPilotArm || "all"}
                    onChange={(val) =>
                      setEffortPilotArm(!val || val === "all" ? "" : (val as PilotArm))
                    }
                  />

                  <Button
                    type="submit"
                    label={effortLoading ? "Đang tải..." : "Áp dụng bộ lọc"}
                    variant="secondary"
                    isDisabled={effortLoading}
                    isLoading={effortLoading}
                  />
                </Grid>
              </VStack>

              {effortData && effortData.items.length > 0 ? (
                <ScrollableArea axis="inline" label="Bảng nhật ký nỗ lực Pilot">
                  <Table
                    density="compact"
                    aria-busy={effortLoading}
                    data-testid="effort-logs-table"
                  >
                    <TableHeader>
                      <TableRow>
                        <TableHeaderCell>Mã ca</TableHeaderCell>
                        <TableHeaderCell>Nhân viên</TableHeaderCell>
                        <TableHeaderCell>Nhánh Pilot</TableHeaderCell>
                        <TableHeaderCell>Kết quả</TableHeaderCell>
                        <TableHeaderCell style={{ textAlign: "end" }}>Tra cứu</TableHeaderCell>
                        <TableHeaderCell style={{ textAlign: "end" }}>Đối chiếu</TableHeaderCell>
                        <TableHeaderCell style={{ textAlign: "end" }}>Tra tay</TableHeaderCell>
                        <TableHeaderCell style={{ textAlign: "end" }}>Tổng</TableHeaderCell>
                        <TableHeaderCell>Nỗ lực phát sinh thêm</TableHeaderCell>
                        <TableHeaderCell>Ghi chú</TableHeaderCell>
                        <TableHeaderCell>Thời điểm</TableHeaderCell>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {effortData.items.map((item) => {
                        const outcomeLabel = EFFORT_OUTCOME_LABELS_VI[item.outcome] ?? item.outcome;
                        const outcomeTone = EFFORT_OUTCOME_TONES[item.outcome] ?? "neutral";
                        return (
                          <TableRow key={item.id}>
                            <TableCell>
                              <Code style={TABULAR_NOWRAP_STYLE}>{item.task_id}</Code>
                            </TableCell>
                            <TableCell>
                              <Code style={{ whiteSpace: "nowrap" }}>{item.actor_id}</Code>
                            </TableCell>
                            <TableCell>
                              <Token
                                label={PILOT_ARM_LABELS[item.pilot_arm] ?? item.pilot_arm}
                                size="sm"
                              />
                            </TableCell>
                            <TableCell>
                              <StatusBadge tone={outcomeTone} label={outcomeLabel} />
                            </TableCell>
                            <TableCell style={{ textAlign: "end" }}>
                              <Text
                                as="span"
                                type="code"
                                hasTabularNumbers
                                justify="end"
                                display="block"
                              >
                                {formatDurationMmSs(item.lookup_seconds)}
                              </Text>
                            </TableCell>
                            <TableCell style={{ textAlign: "end" }}>
                              <Text
                                as="span"
                                type="code"
                                hasTabularNumbers
                                justify="end"
                                display="block"
                              >
                                {formatDurationMmSs(item.verify_seconds)}
                              </Text>
                            </TableCell>
                            <TableCell style={{ textAlign: "end" }}>
                              <Text
                                as="span"
                                type="code"
                                hasTabularNumbers
                                justify="end"
                                display="block"
                              >
                                {formatDurationMmSs(item.manual_rework_seconds)}
                              </Text>
                            </TableCell>
                            <TableCell style={{ textAlign: "end" }}>
                              <Text
                                as="span"
                                size="sm"
                                weight="bold"
                                hasTabularNumbers
                                justify="end"
                                display="block"
                              >
                                {formatDurationMmSs(item.total_seconds)}
                              </Text>
                            </TableCell>
                            <TableCell>
                              <StatusBadge
                                tone={item.is_lost_effort ? "err" : "ok"}
                                label={item.is_lost_effort ? "Có" : "Không"}
                                dot={false}
                              />
                            </TableCell>
                            <TableCell style={CLAMP_CELL_STYLE}>
                              <VStack style={CLAMP_CELL_STYLE}>
                                <Text size="sm" maxLines={2} display="block">
                                  {item.note?.trim() ? item.note : "—"}
                                </Text>
                              </VStack>
                            </TableCell>
                            <TableCell>
                              <Code style={TABULAR_NOWRAP_STYLE}>
                                {formatVnDateTime(item.created_at)}
                              </Code>
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </ScrollableArea>
              ) : (
                <EmptyState
                  icon="clock"
                  title="Chưa có nhật ký nỗ lực nào"
                  description="Dữ liệu đo thời lượng tra cứu từ thanh EffortBar tại trang Tra cứu sẽ xuất hiện tại đây."
                />
              )}
            </VStack>
          </Card>
        </VStack>
      )}
    </VStack>
  );
}
