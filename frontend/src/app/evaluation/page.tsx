"use client";

/**
 * T032 (US6) — Independent Evaluation Portal (/evaluation) enforcing Chinese Wall (Principle V).
 * Role-gated for independent_evaluator ([S4]) and administrator.
 * Syncs partition to URL `?partition={dev_60,val_40,sealed_100,challenges_80}`.
 */

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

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
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { EvaluationCasesDrawer } from "../../components/evaluation/EvaluationCasesDrawer";
import { EvaluationRunCreateDialog } from "../../components/evaluation/EvaluationRunCreateDialog";
import { LockIcon, PlusIcon, RefreshIcon, ShieldAlertIcon, ShieldIcon } from "../../components/icons";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard, SkeletonKpiRow, SkeletonTable } from "../../components/ui/Skeleton";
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
import { formatPercent, triggerBlobDownload } from "../../lib/format";
import { AnimatedNumber } from "../../lib/motion";
import type { EvalPartition, EvaluationRunResponse } from "../../types/answer";

const VALID_PARTITIONS: ReadonlySet<EvalPartition> = new Set([
  "dev_60",
  "val_40",
  "sealed_100",
  "challenges_80",
]);

const PARTITION_LABELS: Record<EvalPartition, string> = {
  dev_60: "Dev 60",
  val_40: "Val 40",
  sealed_100: "Sealed 100 · S4",
  challenges_80: "Challenges 80",
};

const PARTITION_SELECTOR_OPTIONS: { value: EvalPartition; label: string }[] = [
  { value: "dev_60", label: "Dev 60 (Phát triển)" },
  { value: "val_40", label: "Val 40 (Kiểm định)" },
  { value: "sealed_100", label: "Sealed 100 · S4 (Niêm phong)" },
  { value: "challenges_80", label: "Challenges 80 (Biên)" },
];

function isValidPartition(raw: string | null | undefined): raw is EvalPartition {
  return typeof raw === "string" && VALID_PARTITIONS.has(raw as EvalPartition);
}

function useNarrowMobile(): boolean {
  const [narrow, setNarrow] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(max-width: 639px)");
    const sync = () => setNarrow(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  return narrow;
}

function EvaluationContent() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { showToast } = useToast();
  const isNarrowMobile = useNarrowMobile();

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [partition, setPartition] = useState<EvalPartition>(() => {
    const raw = searchParams.get("partition");
    return isValidPartition(raw) ? raw : "dev_60";
  });
  const [runs, setRuns] = useState<EvaluationRunResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chineseWallLocked, setChineseWallLocked] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [selectedRun, setSelectedRun] = useState<EvaluationRunResponse | null>(null);
  const [exportingCsv, setExportingCsv] = useState(false);
  const runsSeqRef = useRef(0);

  useEffect(() => {
    return () => {
      runsSeqRef.current += 1;
    };
  }, []);

  // Sync URL ?partition= -> state on browser Back/Forward
  useEffect(() => {
    const raw = searchParams.get("partition");
    if (isValidPartition(raw)) {
      setPartition((prev) => (prev === raw ? prev : raw));
    }
  }, [searchParams]);

  const selectPartition = useCallback(
    (next: EvalPartition) => {
      setPartition(next);
      setSelectedRun(null);
      const params = new URLSearchParams(searchParams.toString());
      params.set("partition", next);
      router.replace(`${pathname}?${params.toString()}`, { scroll: false });
    },
    [pathname, router, searchParams]
  );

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
      const seq = ++runsSeqRef.current;
      setLoading(true);
      setError(null);
      setChineseWallLocked(false);
      try {
        const data = await listEvaluationRuns(targetPartition);
        if (signalRef?.cancelled || seq !== runsSeqRef.current) return;
        setRuns(data);
      } catch (err: unknown) {
        if (signalRef?.cancelled || seq !== runsSeqRef.current) return;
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
        if (!signalRef?.cancelled && seq === runsSeqRef.current) {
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
      selectPartition(created.partition);
    }
  }

  // Role-gate for non-evaluator / non-administrator users
  if (profile && !canAccessEvaluation) {
    return (
      <VStack gap={4} data-testid="evaluation-forbidden">
        <Card
          padding={5}
          style={{
            backgroundColor: "var(--ckpa-status-withdrawn-bg)",
            border: "1px solid var(--ckpa-status-withdrawn-border)",
          }}
        >
          <VStack gap={3}>
            <HStack gap={2} align="center">
              <Icon icon={ShieldAlertIcon} size="md" />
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
          <div
            style={{
              display: "flex",
              alignItems: "flex-start",
              gap: "8px",
              flexWrap: "nowrap",
              maxWidth: "100%",
            }}
          >
            <div style={{ minWidth: 0, flex: "0 1 auto" }}>
              <Heading level={1}>Cổng Đánh giá Độc lập (Chinese Wall)</Heading>
            </div>
            <div style={{ flexShrink: 0, paddingTop: "2px" }}>
              <InfoTip
                label="Thông tin hàng rào Chinese Wall và Mục 8 RFP"
                content="Nguyên tắc V: Phân vùng sealed_100 được cô lập hoàn toàn cho independent_evaluator (S4), tách biệt với các phân vùng dev_60, val_40 và challenges_80. Ngưỡng đạt Mục 8: Lỗi kiểm soát = 0 · Áp dụng ≥ 95% · Bám nguồn ≥ 95% · Đầy đủ ≥ 90% · Recall@5 ≥ 90% · Hữu ích ≥ 80% · Bịa đặt ≤ 5%."
              />
            </div>
          </div>
          <HStack gap={2} align="center" wrap="wrap">
            {isIndependentEvaluator ? (
              <StatusBadge
                variant="effective"
                label="Đánh giá viên [S4] · 4 phân vùng"
                data-testid="evaluation-clearance-badge"
              />
            ) : (
              <StatusBadge
                variant="hold"
                label="Quản trị viên · Khóa sealed_100 (Chinese Wall)"
                data-testid="evaluation-clearance-badge"
              />
            )}
            <Text type="supporting" color="secondary">
              Đối chiếu ngưỡng định lượng Mục 8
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

      <Card padding={4} className="ckpa-precision-card">
        <VStack gap={4}>
          <HStack justify="between" align="center" wrap="wrap" gap={3}>
            {isNarrowMobile ? (
              <div style={{ width: "100%", minHeight: "36px" }}>
                <Selector
                  label="Chọn phân vùng đánh giá"
                  options={PARTITION_SELECTOR_OPTIONS}
                  value={partition}
                  onChange={(val) => {
                    if (isValidPartition(val)) {
                      selectPartition(val);
                    }
                  }}
                />
              </div>
            ) : (
              <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                <SegmentedControl
                  label="Chọn phân vùng đánh giá"
                  size="md"
                  value={partition}
                  onChange={(val) => {
                    if (isValidPartition(val)) {
                      selectPartition(val);
                    }
                  }}
                >
                  <SegmentedControlItem value="dev_60" label={PARTITION_LABELS.dev_60} />
                  <SegmentedControlItem value="val_40" label={PARTITION_LABELS.val_40} />
                  <SegmentedControlItem
                    value="sealed_100"
                    label={PARTITION_LABELS.sealed_100}
                    icon={<Icon icon={isIndependentEvaluator ? ShieldIcon : LockIcon} size="xsm" />}
                  />
                  <SegmentedControlItem
                    value="challenges_80"
                    label={PARTITION_LABELS.challenges_80}
                  />
                </SegmentedControl>
              </div>
            )}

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
                    <AnimatedNumber value={summary.totalRuns} />
                  </Heading>
                </VStack>
              </Card>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Đạt chuẩn Mục 8
                  </Text>
                  <Heading level={2}>
                    <span className="tabular-nums">
                      <AnimatedNumber value={summary.passedRuns} /> / {summary.totalRuns}
                    </span>
                  </Heading>
                </VStack>
              </Card>
              <Card variant="muted" padding={3}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Đợt gần nhất
                  </Text>
                  <HStack gap={2} align="center" wrap="wrap">
                    <Token label={summary.latestRun?.release_gate ?? "—"} size="sm" />
                    {summary.latestRun && (
                      <StatusBadge
                        variant={summary.latestRun.passed_thresholds ? "effective" : "withdrawn"}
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
                    <AnimatedNumber value={summary.latestRun?.critical_control_errors ?? 0} />
                  </Heading>
                </VStack>
              </Card>
            </Grid>
          )}

          {loading && (
            <VStack gap={3}>
              <SkeletonKpiRow count={4} label="Đang tải chỉ số tổng quan đánh giá" />
              <SkeletonTable rows={4} columns={8} label="Đang tải danh sách đợt đánh giá" />
            </VStack>
          )}

          {!loading && chineseWallLocked && (
            <Card
              padding={4}
              data-testid="evaluation-chinese-wall-403"
              style={{
                backgroundColor: "var(--ckpa-status-withdrawn-bg)",
                border: "1px solid var(--ckpa-status-withdrawn-border)",
              }}
            >
              <VStack gap={3}>
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <HStack gap={2} align="center">
                    <LockIcon
                      width={18}
                      height={18}
                      style={{ color: "var(--ckpa-status-withdrawn-fg)", flexShrink: 0 }}
                    />
                    <Heading level={3}>
                      Phân vùng sealed_100 đang khóa (Chinese Wall · HTTP 403)
                    </Heading>
                  </HStack>
                  <StatusBadge variant="withdrawn" label="Khóa nghiêm ngặt · S4" />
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
                    onClick={() => selectPartition("dev_60")}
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
              endContent={
                <Button
                  label="Thử lại"
                  variant="secondary"
                  size="sm"
                  onClick={() => void loadRuns(partition)}
                />
              }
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
                <Table data-testid="evaluation-runs-table" density="compact" hasHover isStriped>
                  <TableHeader>
                    <TableRow>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Mã đợt</span>
                          <Text size="sm" color="secondary" weight="normal">
                            &amp; Cổng
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>Số ca</TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Lỗi CC</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (=0)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Áp dụng</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≥95%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Bám nguồn</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≥95%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Đầy đủ</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≥90%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Recall@5</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≥90%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Hữu ích</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≥80%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>
                        <VStack gap={0}>
                          <span>Bịa đặt</span>
                          <Text size="sm" color="secondary" weight="normal">
                            (≤5%)
                          </Text>
                        </VStack>
                      </TableHeaderCell>
                      <TableHeaderCell>Mục 8</TableHeaderCell>
                      <TableHeaderCell>Chi tiết</TableHeaderCell>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {runs.map((run) => (
                      <TableRow key={run.id} data-testid={`evaluation-run-row-${run.id}`}>
                        <TableCell>
                          <VStack gap={1} align="start">
                            <Code>{run.id}</Code>
                            <Token label={run.release_gate} size="sm" />
                          </VStack>
                        </TableCell>
                        <TableCell>
                          <Text hasTabularNumbers>{run.total_cases}</Text>
                        </TableCell>
                        <TableCell>
                          <StatusBadge
                            variant={run.critical_control_errors === 0 ? "effective" : "withdrawn"}
                            label={String(run.critical_control_errors)}
                            dot={false}
                          />
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.applicability_rate < 0.95 ? 600 : 400,
                              color:
                                run.applicability_rate < 0.95
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.applicability_rate)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.grounding_rate < 0.95 ? 600 : 400,
                              color:
                                run.grounding_rate < 0.95
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.grounding_rate)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.completeness_rate < 0.9 ? 600 : 400,
                              color:
                                run.completeness_rate < 0.9
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.completeness_rate)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.recall_at_5 < 0.9 ? 600 : 400,
                              color:
                                run.recall_at_5 < 0.9
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.recall_at_5)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.usefulness_rate < 0.8 ? 600 : 400,
                              color:
                                run.usefulness_rate < 0.8
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.usefulness_rate)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span
                            className="tabular-nums"
                            style={{
                              fontWeight: run.fabrication_on_unanswerable_rate > 0.05 ? 600 : 400,
                              color:
                                run.fabrication_on_unanswerable_rate > 0.05
                                  ? "var(--ckpa-status-withdrawn-fg)"
                                  : "var(--ckpa-text-primary)",
                            }}
                          >
                            {formatPercent(run.fabrication_on_unanswerable_rate)}
                          </span>
                        </TableCell>
                        <TableCell>
                          <StatusBadge
                            variant={run.passed_thresholds ? "effective" : "withdrawn"}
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

              <Text type="supporting" color="secondary" hasTabularNumbers>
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

export default function EvaluationPage() {
  return (
    <Suspense
      fallback={
        <VStack gap={4}>
          <Heading level={1}>Cổng Đánh giá Độc lập (Chinese Wall)</Heading>
          <SkeletonCard lines={4} label="Đang tải cổng đánh giá" />
        </VStack>
      }
    >
      <EvaluationContent />
    </Suspense>
  );
}
