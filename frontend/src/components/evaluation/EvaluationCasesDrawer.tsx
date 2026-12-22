"use client";

/**
 * T031 (US6) — Slide-over drawer for per-case evaluation diagnostics
 * (GET /api/v1/evaluation/runs/{run_id}/cases) with explicit Chinese Wall 403 state.
 * Enhanced with SPRING_DRAWER motion, responsive narrow filter, and precision styling.
 */

import { motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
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

import { ApiError, formatApiError, listEvaluationRunCases } from "../../lib/api";
import { formatPercent } from "../../lib/format";
import { SPRING_DRAWER } from "../../lib/motion";
import type { EvaluationCaseResultResponse, EvaluationRunResponse } from "../../types/answer";
import { LockIcon, RefreshIcon } from "../icons";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonTable } from "../ui/Skeleton";
import { StatusBadge } from "../ui/StatusBadge";

export interface EvaluationCasesDrawerProps {
  run: EvaluationRunResponse | null;
  onClose: () => void;
}

type CaseFilterMode = "all" | "passed" | "failed" | "critical";

function useCompactWidth(): boolean {
  const [compact, setCompact] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(max-width: 639px)");
    const sync = () => setCompact(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  return compact;
}

export function EvaluationCasesDrawer({ run, onClose }: EvaluationCasesDrawerProps) {
  const prefersReduced = useReducedMotion();
  const isNarrow = useCompactWidth();
  const [cases, setCases] = useState<EvaluationCaseResultResponse[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chineseWallLocked, setChineseWallLocked] = useState(false);
  const [filterMode, setFilterMode] = useState<CaseFilterMode>("all");
  const casesSeqRef = useRef(0);

  useEffect(() => {
    return () => {
      casesSeqRef.current += 1;
    };
  }, []);

  const runId = run?.id ?? null;
  const isOpen = Boolean(run);

  const loadCases = useCallback(async (targetRunId: string, signalRef?: { cancelled: boolean }) => {
    const seq = ++casesSeqRef.current;
    setLoading(true);
    setError(null);
    setChineseWallLocked(false);
    try {
      const items = await listEvaluationRunCases(targetRunId);
      if (signalRef?.cancelled || seq !== casesSeqRef.current) return;
      setCases(items);
    } catch (err: unknown) {
      if (signalRef?.cancelled || seq !== casesSeqRef.current) return;
      setCases([]);
      if (err instanceof ApiError && err.status === 403) {
        setChineseWallLocked(true);
        setError(
          "Hàng rào Chinese Wall (HTTP 403): Chi tiết ca kiểm thử thuộc phân vùng niêm phong sealed_100 chỉ dành cho Đánh giá viên Độc lập (independent_evaluator · S4)."
        );
      } else {
        setError(formatApiError(err, "Không thể tải danh sách chi tiết ca kiểm thử."));
      }
    } finally {
      if (!signalRef?.cancelled && seq === casesSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!runId) {
      casesSeqRef.current += 1;
      setCases([]);
      setError(null);
      setChineseWallLocked(false);
      setLoading(false);
      setFilterMode("all");
      return;
    }
    const signalRef = { cancelled: false };
    setFilterMode("all");
    void loadCases(runId, signalRef);
    return () => {
      signalRef.cancelled = true;
    };
  }, [runId, loadCases]);

  const counts = useMemo(() => {
    let passed = 0;
    let failed = 0;
    let critical = 0;
    for (const item of cases) {
      if (item.passed) passed += 1;
      else failed += 1;
      if (item.critical_error) critical += 1;
    }
    return { total: cases.length, passed, failed, critical };
  }, [cases]);

  const filteredCases = useMemo(() => {
    if (filterMode === "passed") return cases.filter((c) => c.passed);
    if (filterMode === "failed") return cases.filter((c) => !c.passed);
    if (filterMode === "critical") return cases.filter((c) => c.critical_error);
    return cases;
  }, [cases, filterMode]);

  const filterOptions: { value: CaseFilterMode; label: string }[] = [
    { value: "all", label: `Tất cả (${counts.total})` },
    { value: "passed", label: `Đạt (${counts.passed})` },
    { value: "failed", label: `Chưa đạt (${counts.failed})` },
    { value: "critical", label: `Lỗi nghiêm trọng (${counts.critical})` },
  ];

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
      label="Chi tiết ca đánh giá"
      width={700}
      data-testid="evaluation-cases-drawer"
    >
      <Layout
        height="fill"
        header={
          <DrawerHeader
            title={run ? `Chi tiết ca đánh giá · ${run.id}` : "Chi tiết ca đánh giá"}
            hasDivider
            onOpenChange={(nextOpen) => {
              if (!nextOpen) onClose();
            }}
          />
        }
        content={
          <LayoutContent padding={4}>
            <motion.div
              key={runId ?? "empty"}
              initial={prefersReduced ? { opacity: 0 } : { opacity: 0, x: 16 }}
              animate={prefersReduced ? { opacity: 1 } : { opacity: 1, x: 0 }}
              transition={prefersReduced ? { duration: 0.15 } : SPRING_DRAWER}
            >
              <VStack gap={4}>
                {run && (
                  <Card variant="muted" padding={3} className="ckpa-precision-card">
                    <VStack gap={3}>
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <HStack gap={2} align="center" wrap="wrap">
                          <Token label={run.release_gate} size="sm" />
                          <Token label={run.partition} size="sm" />
                          <StatusBadge
                            variant={run.passed_thresholds ? "effective" : "withdrawn"}
                            label={run.passed_thresholds ? "Đạt Mục 8" : "Chưa đạt Mục 8"}
                          />
                        </HStack>
                        <IconButton
                          label="Tải lại chi tiết ca kiểm thử"
                          tooltip="Tải lại chi tiết ca kiểm thử"
                          variant="ghost"
                          size="sm"
                          icon={<Icon icon={RefreshIcon} size="sm" />}
                          isLoading={loading}
                          onClick={() => {
                            if (runId) void loadCases(runId);
                          }}
                        />
                      </HStack>

                      <MetadataList columns={3} label={{ position: "top" }}>
                        <MetadataListItem label="Tổng ca">
                          <Text hasTabularNumbers weight="semibold">
                            {run.total_cases}
                          </Text>
                        </MetadataListItem>
                        <MetadataListItem label="Lỗi nghiêm trọng">
                          <Text hasTabularNumbers weight="semibold">
                            {run.critical_control_errors}
                          </Text>
                        </MetadataListItem>
                        <MetadataListItem label="Áp dụng / Bám nguồn">
                          <Text hasTabularNumbers>
                            {formatPercent(run.applicability_rate)} /{" "}
                            {formatPercent(run.grounding_rate)}
                          </Text>
                        </MetadataListItem>
                        <MetadataListItem label="Đầy đủ / Recall@5">
                          <Text hasTabularNumbers>
                            {formatPercent(run.completeness_rate)} /{" "}
                            {formatPercent(run.recall_at_5)}
                          </Text>
                        </MetadataListItem>
                        <MetadataListItem label="Hữu ích">
                          <Text hasTabularNumbers>{formatPercent(run.usefulness_rate)}</Text>
                        </MetadataListItem>
                        <MetadataListItem label="Bịa đặt">
                          <Text hasTabularNumbers>
                            {formatPercent(run.fabrication_on_unanswerable_rate)}
                          </Text>
                        </MetadataListItem>
                      </MetadataList>
                    </VStack>
                  </Card>
                )}

                {loading && (
                  <VStack role="status" aria-label="Đang tải danh sách ca kiểm thử">
                    <SkeletonTable rows={5} columns={6} label="Đang tải danh sách ca kiểm thử" />
                  </VStack>
                )}

                {!loading && chineseWallLocked && (
                  <Card
                    padding={4}
                    data-testid="evaluation-cases-chinese-wall-403"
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
                          <Heading level={3}>Khóa Chinese Wall (HTTP 403)</Heading>
                        </HStack>
                        <StatusBadge variant="withdrawn" label="Chỉ S4" />
                      </HStack>
                      <Banner
                        status="error"
                        collapsible={false}
                        role="alert"
                        title="Truy cập phân vùng niêm phong sealed_100 bị từ chối"
                        description={
                          error ??
                          "Dữ liệu chi tiết ca kiểm thử của phân vùng sealed_100 chỉ dành riêng cho Đánh giá viên Độc lập (independent_evaluator · S4) theo Nguyên tắc V."
                        }
                      />
                      <Text type="supporting" color="secondary">
                        Hệ thống vận hành theo cơ chế fail-closed: không lưu đệm và không hiển thị
                        bất kỳ bản ghi ca kiểm thử nào khi không có quyền S4.
                      </Text>
                    </VStack>
                  </Card>
                )}

                {!loading && !chineseWallLocked && error && (
                  <Banner
                    status="error"
                    collapsible={false}
                    role="alert"
                    title="Không thể tải chi tiết ca kiểm thử"
                    description={error}
                    endContent={
                      runId ? (
                        <Button
                          label="Thử lại"
                          variant="secondary"
                          size="sm"
                          onClick={() => void loadCases(runId)}
                        />
                      ) : undefined
                    }
                  />
                )}

                {!loading && !chineseWallLocked && !error && cases.length === 0 && (
                  <EmptyState
                    icon="document"
                    title="Chưa có bản ghi chi tiết từng ca"
                    description="Đợt đánh giá này chỉ lưu chỉ số tổng hợp Mục 8 hoặc chưa đính kèm danh sách chẩn đoán từng ca."
                  />
                )}

                {!loading && !chineseWallLocked && !error && cases.length > 0 && (
                  <VStack gap={3}>
                    <HStack justify="between" align="center" wrap="wrap" gap={2}>
                      {isNarrow ? (
                        <div style={{ width: "100%" }}>
                          <Selector
                            label="Lọc kết quả ca kiểm thử"
                            options={filterOptions}
                            value={filterMode}
                            onChange={(val) => {
                              if (
                                val === "all" ||
                                val === "passed" ||
                                val === "failed" ||
                                val === "critical"
                              ) {
                                setFilterMode(val);
                              }
                            }}
                          />
                        </div>
                      ) : (
                        <SegmentedControl
                          label="Lọc kết quả ca kiểm thử"
                          size="sm"
                          value={filterMode}
                          onChange={(val) => {
                            if (
                              val === "all" ||
                              val === "passed" ||
                              val === "failed" ||
                              val === "critical"
                            ) {
                              setFilterMode(val);
                            }
                          }}
                        >
                          <SegmentedControlItem value="all" label={`Tất cả (${counts.total})`} />
                          <SegmentedControlItem value="passed" label={`Đạt (${counts.passed})`} />
                          <SegmentedControlItem
                            value="failed"
                            label={`Chưa đạt (${counts.failed})`}
                          />
                          <SegmentedControlItem
                            value="critical"
                            label={`Lỗi nghiêm trọng (${counts.critical})`}
                          />
                        </SegmentedControl>
                      )}
                      <Text type="supporting" color="secondary">
                        Chỉ hiển thị mã chẩn đoán chuẩn hóa (không lộ đề gốc · Rubric V2.2)
                      </Text>
                    </HStack>

                    {filteredCases.length === 0 ? (
                      <EmptyState
                        icon="search"
                        title="Không có ca kiểm thử khớp bộ lọc"
                        description="Thử chuyển bộ lọc sang Tất cả để xem toàn bộ bản ghi chẩn đoán."
                      />
                    ) : (
                      <ScrollableArea axis="inline" label="Bảng chi tiết ca đánh giá">
                        <Table data-testid="evaluation-cases-table" hasHover isStriped>
                          <TableHeader>
                            <TableRow>
                              <TableHeaderCell>Mã ca</TableHeaderCell>
                              <TableHeaderCell>Nhóm</TableHeaderCell>
                              <TableHeaderCell>Loại ca</TableHeaderCell>
                              <TableHeaderCell>Kết quả</TableHeaderCell>
                              <TableHeaderCell>Lỗi nghiêm trọng</TableHeaderCell>
                              <TableHeaderCell>Mã chẩn đoán</TableHeaderCell>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {filteredCases.map((item) => (
                              <TableRow key={item.id} data-testid={`eval-case-row-${item.case_id}`}>
                                <TableCell>
                                  <Code>{item.case_id}</Code>
                                </TableCell>
                                <TableCell>
                                  <Token label={item.category} size="sm" />
                                </TableCell>
                                <TableCell>
                                  <Text type="supporting">
                                    {item.is_answerable ? "Trả lời được" : "Không trả lời được"}
                                  </Text>
                                </TableCell>
                                <TableCell>
                                  <StatusBadge
                                    variant={item.passed ? "effective" : "withdrawn"}
                                    label={item.passed ? "Đạt" : "Chưa đạt"}
                                  />
                                </TableCell>
                                <TableCell>
                                  {item.critical_error ? (
                                    <StatusBadge variant="conflict" label="Lỗi CC" />
                                  ) : (
                                    <Text type="supporting" color="secondary">
                                      Không
                                    </Text>
                                  )}
                                </TableCell>
                                <TableCell>
                                  <Code color="secondary">{item.detail ?? "—"}</Code>
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </ScrollableArea>
                    )}
                  </VStack>
                )}
              </VStack>
            </motion.div>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={3}>
            <HStack justify="between" align="center" gap={2}>
              <Code color="secondary">{runId ?? ""}</Code>
              <Button label="Đóng" variant="secondary" size="sm" onClick={onClose} />
            </HStack>
          </LayoutFooter>
        }
      />
    </Drawer>
  );
}

export default EvaluationCasesDrawer;
