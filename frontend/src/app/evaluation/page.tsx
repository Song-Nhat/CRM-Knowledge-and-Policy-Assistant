"use client";

/**
 * T032 (US6) — Independent Evaluation Portal (/evaluation) enforcing Chinese Wall (Principle V).
 * Role-gated for independent_evaluator ([S4]) and administrator.
 * Wires:
 *  - GET  /api/v1/evaluation/runs?partition=...
 *  - POST /api/v1/evaluation/runs
 *  - GET  /api/v1/evaluation/runs/{run_id}/cases
 *  - GET  /api/v1/audit/effort-logs/export.csv
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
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

import { EvaluationCasesDrawer } from "../../components/evaluation/EvaluationCasesDrawer";
import { EvaluationRunCreateDialog } from "../../components/evaluation/EvaluationRunCreateDialog";
import { PlusIcon, RefreshIcon, ShieldIcon } from "../../components/icons";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  ApiError,
  downloadPilotEffortCsv,
  formatApiError,
  getStoredUserProfile,
  listEvaluationRuns,
  subscribeAuthChange,
  type UserProfile,
} from "../../lib/api";
import type { EvalPartition, EvaluationRunResponse } from "../../types/answer";

const PARTITION_LABELS: Record<EvalPartition, string> = {
  dev_60: "Dev 60",
  val_40: "Val 40",
  sealed_100: "Sealed 100 · S4",
  challenges_80: "Challenges 80",
};

function formatPercent(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.URL.revokeObjectURL(url);
}

export default function EvaluationPage() {
  const { showToast } = useToast();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [partition, setPartition] = useState<EvalPartition>("dev_60");
  const [runs, setRuns] = useState<EvaluationRunResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chineseWallLocked, setChineseWallLocked] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [selectedRun, setSelectedRun] = useState<EvaluationRunResponse | null>(null);
  const [exportingCsv, setExportingCsv] = useState(false);

  useEffect(() => {
    const sync = () => setProfile(getStoredUserProfile());
    sync();
    return subscribeAuthChange(sync);
  }, []);

  const isIndependentEvaluator = Boolean(profile?.roles?.includes("independent_evaluator"));
  const isAdministrator = Boolean(profile?.roles?.includes("administrator"));
  const canAccessEvaluation = isIndependentEvaluator || isAdministrator;

  const loadRuns = useCallback(
    async (targetPartition: EvalPartition, signalRef?: { cancelled: boolean }) => {
      if (!canAccessEvaluation) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      setChineseWallLocked(false);
      try {
        const data = await listEvaluationRuns(targetPartition);
        if (signalRef?.cancelled) return;
        setRuns(data);
      } catch (err: unknown) {
        if (signalRef?.cancelled) return;
        // Fail-closed: clear any prior partition data immediately on error / 403
        setRuns([]);
        if (err instanceof ApiError && err.status === 403) {
          setChineseWallLocked(true);
          setError(
            "Hàng rào Chinese Wall (HTTP 403): Phân vùng niêm phong sealed_100 chỉ dành riêng cho Đánh giá viên Độc lập (independent_evaluator · S4) theo Nguyên tắc V."
          );
        } else {
          setError(formatApiError(err, "Không thể tải danh sách đợt đánh giá."));
        }
      } finally {
        if (!signalRef?.cancelled) {
          setLoading(false);
        }
      }
    },
    [canAccessEvaluation]
  );

  useEffect(() => {
    const signalRef = { cancelled: false };
    void loadRuns(partition, signalRef);
    return () => {
      signalRef.cancelled = true;
    };
  }, [partition, loadRuns]);

  const summary = useMemo(() => {
    const totalRuns = runs.length;
    const passedRuns = runs.filter((r) => r.passed_thresholds).length;
    const latestRun = runs[0] ?? null;
    return { totalRuns, passedRuns, latestRun };
  }, [runs]);

  async function handleExportEffortCsv() {
    if (exportingCsv) return;
    setExportingCsv(true);
    try {
      const blob = await downloadPilotEffortCsv();
      triggerBlobDownload(blob, "ckpa-pilot-effort-logs.csv");
      showToast({
        tone: "success",
        message: "Đã tải tệp CSV nhật ký nỗ lực Pilot (effort-logs/export.csv).",
      });
    } catch (err: unknown) {
      showToast({
        tone: "error",
        message: formatApiError(err, "Không thể xuất tệp CSV nhật ký nỗ lực Pilot."),
      });
    } finally {
      setExportingCsv(false);
    }
  }

  function handleRunCreated(created: EvaluationRunResponse) {
    showToast({
      tone: created.passed_thresholds ? "success" : "info",
      message: created.passed_thresholds
        ? `Đã ghi nhận đợt đánh giá ${created.id} — Đạt toàn bộ ngưỡng Mục 8.`
        : `Đã ghi nhận đợt đánh giá ${created.id} — Chưa đạt ${created.failed_criteria.length} tiêu chí Mục 8.`,
    });
    if (created.partition === partition) {
      void loadRuns(partition);
    } else {
      setPartition(created.partition);
    }
  }

  // Role-gate for non-evaluator / non-administrator users
  if (profile && !canAccessEvaluation) {
    return (
      <VStack gap={4} data-testid="evaluation-forbidden">
        <Card padding={5}>
          <VStack gap={3}>
            <HStack gap={2} align="center">
              <Icon icon={ShieldIcon} size="md" />
              <Heading level={2}>403 — Khu vực Đánh giá Độc lập (Chinese Wall)</Heading>
            </HStack>
            <Banner
              status="error"
              collapsible={false}
              role="alert"
              title="Không có quyền truy cập Cổng Đánh giá Độc lập"
              description="Trang /evaluation chỉ dành cho Đánh giá viên Độc lập (independent_evaluator · S4) và Quản trị hệ thống (administrator). Mọi dữ liệu phân vùng sealed_100 được cô lập tuyệt đối theo Nguyên tắc V."
            />
          </VStack>
        </Card>
      </VStack>
    );
  }

  return (
    <VStack gap={4} data-testid="evaluation-page">
      <HStack justify="between" align="center" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <HStack gap={2} align="center" wrap="wrap">
            <Heading level={1}>Cổng Đánh giá Độc lập (Chinese Wall)</Heading>
            <InfoTip
              label="Thông tin hàng rào Chinese Wall và Mục 8 RFP"
              content="Nguyên tắc V: Phân vùng sealed_100 được cô lập hoàn toàn cho independent_evaluator (S4), tách biệt với các phân vùng dev_60, val_40 và challenges_80. Ngưỡng đạt Mục 8: Lỗi kiểm soát = 0 · Áp dụng ≥ 95% · Bám nguồn ≥ 95% · Đầy đủ ≥ 90% · Recall@5 ≥ 90% · Hữu ích ≥ 80% · Bịa đặt ≤ 5%."
            />
          </HStack>
          <HStack gap={2} align="center" wrap="wrap">
            {isIndependentEvaluator ? (
              <StatusBadge
                tone="ok"
                label="Đánh giá viên Độc lập [S4] · Toàn quyền 4 phân vùng"
                data-testid="evaluation-clearance-badge"
              />
            ) : (
              <StatusBadge
                tone="warn"
                label="Quản trị viên · Phân vùng sealed_100 bị khóa Chinese Wall"
                data-testid="evaluation-clearance-badge"
              />
            )}
            <Text type="supporting" color="secondary">
              Đối chiếu ngưỡng định lượng Mục 8 (DEL 02 · DEL 03 · VN 02)
            </Text>
          </HStack>
        </VStack>

        <HStack gap={2} align="center" wrap="wrap">
          <IconButton
            label="Làm mới danh sách đợt đánh giá"
            tooltip="Làm mới danh sách đợt đánh giá"
            variant="secondary"
            size="sm"
            icon={<Icon icon={RefreshIcon} size="sm" />}
            isLoading={loading}
            onClick={() => void loadRuns(partition)}
          />
          <Button
            label={exportingCsv ? "Đang xuất CSV..." : "Xuất Effort Logs CSV"}
            variant="secondary"
            size="sm"
            data-testid="export-effort-csv-button"
            icon={<Icon icon="upload" size="sm" />}
            isLoading={exportingCsv}
            isDisabled={exportingCsv}
            tooltip="Tải nhanh tệp CSV nhật ký nỗ lực Pilot (GET /api/v1/audit/effort-logs/export.csv)"
            onClick={() => void handleExportEffortCsv()}
          />
          <Button
            label="Ghi nhận đợt đánh giá"
            variant="primary"
            size="sm"
            data-testid="create-evaluation-run-button"
            icon={<Icon icon={PlusIcon} size="sm" />}
            onClick={() => setCreateOpen(true)}
          />
        </HStack>
      </HStack>

      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="center" wrap="wrap" gap={3}>
            <SegmentedControl
              label="Chọn phân vùng đánh giá"
              size="sm"
              value={partition}
              onChange={(val) => {
                if (
                  val === "dev_60" ||
                  val === "val_40" ||
                  val === "sealed_100" ||
                  val === "challenges_80"
                ) {
                  setPartition(val);
                  setSelectedRun(null);
                }
              }}
            >
              <SegmentedControlItem value="dev_60" label={PARTITION_LABELS.dev_60} />
              <SegmentedControlItem value="val_40" label={PARTITION_LABELS.val_40} />
              <SegmentedControlItem
                value="sealed_100"
                label={PARTITION_LABELS.sealed_100}
                icon={<Icon icon={ShieldIcon} size="xsm" />}
              />
              <SegmentedControlItem value="challenges_80" label={PARTITION_LABELS.challenges_80} />
            </SegmentedControl>

            <Text type="supporting" color="secondary">
              Không trộn chỉ số giữa bộ thực tế (dev_60 / val_40 / sealed_100) và challenges_80.
            </Text>
          </HStack>

          {!loading && !chineseWallLocked && !error && runs.length > 0 && (
            <Grid columns={{ minWidth: 190 }} gap={3}>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Tổng số đợt ({partition})
                  </Text>
                  <Heading level={2} data-testid="evaluation-total-runs">
                    {summary.totalRuns}
                  </Heading>
                </VStack>
              </Card>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Đạt chuẩn Mục 8
                  </Text>
                  <Heading level={2}>
                    {summary.passedRuns} / {summary.totalRuns}
                  </Heading>
                </VStack>
              </Card>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Đợt gần nhất
                  </Text>
                  <HStack gap={1.5} align="center" wrap="wrap">
                    <Token label={summary.latestRun?.release_gate ?? "—"} size="sm" />
                    {summary.latestRun && (
                      <StatusBadge
                        tone={summary.latestRun.passed_thresholds ? "ok" : "err"}
                        label={summary.latestRun.passed_thresholds ? "Đạt" : "Chưa đạt"}
                      />
                    )}
                  </HStack>
                </VStack>
              </Card>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Lỗi nghiêm trọng đợt gần nhất
                  </Text>
                  <Heading level={2}>
                    {summary.latestRun?.critical_control_errors ?? 0}
                  </Heading>
                </VStack>
              </Card>
            </Grid>
          )}

          {loading && <SkeletonCard lines={5} label="Đang tải danh sách đợt đánh giá" />}

          {!loading && chineseWallLocked && (
            <Card variant="muted" padding={4} data-testid="evaluation-chinese-wall-403">
              <VStack gap={3}>
                <HStack gap={2} align="center">
                  <Icon icon={ShieldIcon} size="md" />
                  <Heading level={3}>Phân vùng sealed_100 đang khóa (Chinese Wall · HTTP 403)</Heading>
                </HStack>
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  title="Không đủ thẩm quyền đọc phân vùng niêm phong sealed_100"
                  description={
                    error ??
                    "Phân vùng sealed_100 chỉ dành riêng cho Đánh giá viên Độc lập (independent_evaluator · S4) theo Nguyên tắc V. Quản trị viên và nhóm phát triển không được phép truy cập dữ liệu niêm phong."
                  }
                />
                <HStack gap={2} wrap="wrap">
                  <Button
                    label="Quay lại phân vùng dev_60"
                    variant="secondary"
                    size="sm"
                    onClick={() => setPartition("dev_60")}
                  />
                </HStack>
              </VStack>
            </Card>
          )}

          {!loading && !chineseWallLocked && error && (
            <Banner
              status="error"
              collapsible={false}
              role="alert"
              title="Lỗi tải dữ liệu đánh giá"
              description={error}
            />
          )}

          {!loading && !chineseWallLocked && !error && runs.length === 0 && (
            <EmptyState
              icon="shield"
              title={`Chưa có đợt đánh giá nào ở phân vùng ${partition}`}
              description="Nhấn “Ghi nhận đợt đánh giá” để lưu kết quả đo lường theo ngưỡng Mục 8 RFP."
              actionLabel="Ghi nhận đợt đánh giá"
              onAction={() => setCreateOpen(true)}
            />
          )}

          {!loading && !chineseWallLocked && !error && runs.length > 0 && (
            <VStack gap={2}>
              <ScrollableArea axis="inline" label="Bảng chỉ số Mục 8 theo đợt đánh giá">
                <Table data-testid="evaluation-runs-table" hasHover isStriped>
                  <TableHeader>
                    <TableRow>
                      <TableHeaderCell>Mã đợt &amp; Cổng</TableHeaderCell>
                      <TableHeaderCell>Số ca</TableHeaderCell>
                      <TableHeaderCell>Lỗi CC (=0)</TableHeaderCell>
                      <TableHeaderCell>Áp dụng (≥95%)</TableHeaderCell>
                      <TableHeaderCell>Bám nguồn (≥95%)</TableHeaderCell>
                      <TableHeaderCell>Đầy đủ (≥90%)</TableHeaderCell>
                      <TableHeaderCell>Recall@5 (≥90%)</TableHeaderCell>
                      <TableHeaderCell>Hữu ích (≥80%)</TableHeaderCell>
                      <TableHeaderCell>Bịa đặt (≤5%)</TableHeaderCell>
                      <TableHeaderCell>Mục 8</TableHeaderCell>
                      <TableHeaderCell>Ca chi tiết</TableHeaderCell>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {runs.map((run) => (
                      <TableRow key={run.id} data-testid={`evaluation-run-row-${run.id}`}>
                        <TableCell>
                          <HStack gap={1.5} align="center" wrap="wrap">
                            <Code>{run.id}</Code>
                            <Token label={run.release_gate} size="sm" />
                          </HStack>
                        </TableCell>
                        <TableCell>
                          <Text hasTabularNumbers>{run.total_cases}</Text>
                        </TableCell>
                        <TableCell>
                          <StatusBadge
                            tone={run.critical_control_errors === 0 ? "ok" : "err"}
                            label={String(run.critical_control_errors)}
                            dot={false}
                          />
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={run.applicability_rate < 0.95 ? "semibold" : "normal"}
                            color={run.applicability_rate < 0.95 ? "accent" : "primary"}
                          >
                            {formatPercent(run.applicability_rate)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={run.grounding_rate < 0.95 ? "semibold" : "normal"}
                            color={run.grounding_rate < 0.95 ? "accent" : "primary"}
                          >
                            {formatPercent(run.grounding_rate)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={run.completeness_rate < 0.9 ? "semibold" : "normal"}
                            color={run.completeness_rate < 0.9 ? "accent" : "primary"}
                          >
                            {formatPercent(run.completeness_rate)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={run.recall_at_5 < 0.9 ? "semibold" : "normal"}
                            color={run.recall_at_5 < 0.9 ? "accent" : "primary"}
                          >
                            {formatPercent(run.recall_at_5)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={run.usefulness_rate < 0.8 ? "semibold" : "normal"}
                            color={run.usefulness_rate < 0.8 ? "accent" : "primary"}
                          >
                            {formatPercent(run.usefulness_rate)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text
                            hasTabularNumbers
                            weight={
                              run.fabrication_on_unanswerable_rate > 0.05 ? "semibold" : "normal"
                            }
                            color={
                              run.fabrication_on_unanswerable_rate > 0.05 ? "accent" : "primary"
                            }
                          >
                            {formatPercent(run.fabrication_on_unanswerable_rate)}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <StatusBadge
                            tone={run.passed_thresholds ? "ok" : "err"}
                            label={run.passed_thresholds ? "Đạt ngưỡng" : "Chưa đạt"}
                          />
                        </TableCell>
                        <TableCell>
                          <IconButton
                            label={`Xem chi tiết ca kiểm thử của đợt ${run.id}`}
                            tooltip="Xem chi tiết từng ca kiểm thử"
                            variant="ghost"
                            size="sm"
                            data-testid={`inspect-cases-${run.id}`}
                            icon={<Icon icon="search" size="sm" />}
                            onClick={() => setSelectedRun(run)}
                          />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </ScrollableArea>

              <Text type="supporting" color="secondary">
                Ngưỡng Mục 8 RFP: Lỗi CC = 0 · Áp dụng ≥ 95% · Bám nguồn ≥ 95% · Đầy đủ ≥ 90% ·
                Recall@5 ≥ 90% · Hữu ích ≥ 80% · Bịa đặt ≤ 5%.
              </Text>
            </VStack>
          )}
        </VStack>
      </Card>

      <EvaluationRunCreateDialog
        isOpen={createOpen}
        onOpenChange={setCreateOpen}
        defaultPartition={partition}
        isIndependentEvaluator={isIndependentEvaluator}
        onCreated={handleRunCreated}
      />

      <EvaluationCasesDrawer run={selectedRun} onClose={() => setSelectedRun(null)} />
    </VStack>
  );
}
