"use client";

/**
 * T030 (US6) — Modal dialog to record an Independent Evaluation Run (POST /api/v1/evaluation/runs)
 * against RFP Section 8 quantitative thresholds under Chinese Wall isolation (Principle V).
 */

import { useEffect, useMemo, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { NumberInput } from "@astryxdesign/core/NumberInput";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { ApiError, createEvaluationRun, formatApiError } from "../../lib/api";
import type {
  EvalPartition,
  EvaluationRunCreateRequest,
  EvaluationRunResponse,
  ReleaseGate,
} from "../../types/answer";
import { LockIcon, ShieldIcon } from "../icons";
import { StatusBadge } from "../ui/StatusBadge";

export interface EvaluationRunCreateDialogProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  defaultPartition: EvalPartition;
  isIndependentEvaluator: boolean;
  onCreated: (run: EvaluationRunResponse) => void;
}

const RELEASE_GATE_OPTIONS: { value: ReleaseGate; label: string }[] = [
  { value: "G0", label: "G0 · Khởi tạo & Thiết kế" },
  { value: "G1", label: "G1 · Kho tri thức & Chọn lọc" },
  { value: "G2", label: "G2 · Đánh giá Độc lập (Chinese Wall)" },
  { value: "G3", label: "G3 · Thí điểm Pilot (20 người dùng)" },
  { value: "G4", label: "G4 · Nghiệm thu & Bàn giao mở" },
];

const PARTITION_OPTIONS: { value: EvalPartition; label: string }[] = [
  { value: "dev_60", label: "dev_60 · Phát triển (60 ca)" },
  { value: "val_40", label: "val_40 · Kiểm định (40 ca)" },
  { value: "sealed_100", label: "sealed_100 · Niêm phong Chinese Wall (100 ca · chỉ S4)" },
  { value: "challenges_80", label: "challenges_80 · Tình huống biên (80 ca)" },
];

const DEFAULT_CASES_BY_PARTITION: Record<EvalPartition, number> = {
  dev_60: 60,
  val_40: 40,
  sealed_100: 100,
  challenges_80: 80,
};

function pctToRatio(percent: number): number {
  if (!Number.isFinite(percent)) return 0;
  const clamped = Math.min(100, Math.max(0, percent));
  return Math.round(clamped * 100) / 10000;
}

function previewSection8Failures(input: {
  criticalErrors: number;
  applicabilityPct: number;
  groundingPct: number;
  completenessPct: number;
  recallAt5Pct: number;
  usefulnessPct: number;
  fabricationPct: number;
}): string[] {
  const failures: string[] = [];
  if (input.criticalErrors > 0) {
    failures.push(`Lỗi kiểm soát nghiêm trọng = ${input.criticalErrors} (yêu cầu = 0)`);
  }
  if (input.applicabilityPct < 95) {
    failures.push(`Áp dụng đúng = ${input.applicabilityPct.toFixed(1)}% (< 95%)`);
  }
  if (input.groundingPct < 95) {
    failures.push(`Bám nguồn = ${input.groundingPct.toFixed(1)}% (< 95%)`);
  }
  if (input.completenessPct < 90) {
    failures.push(`Đầy đủ = ${input.completenessPct.toFixed(1)}% (< 90%)`);
  }
  if (input.recallAt5Pct < 90) {
    failures.push(`Recall@5 = ${input.recallAt5Pct.toFixed(1)}% (< 90%)`);
  }
  if (input.usefulnessPct < 80) {
    failures.push(`Hữu ích = ${input.usefulnessPct.toFixed(1)}% (< 80%)`);
  }
  if (input.fabricationPct > 5) {
    failures.push(`Bịa đặt khi không thể trả lời = ${input.fabricationPct.toFixed(1)}% (> 5%)`);
  }
  return failures;
}

export function EvaluationRunCreateDialog({
  isOpen,
  onOpenChange,
  defaultPartition,
  isIndependentEvaluator,
  onCreated,
}: EvaluationRunCreateDialogProps) {
  const [releaseGate, setReleaseGate] = useState<ReleaseGate>("G2");
  const [partition, setPartition] = useState<EvalPartition>(defaultPartition);
  const [totalCases, setTotalCases] = useState<number>(DEFAULT_CASES_BY_PARTITION[defaultPartition]);
  const [criticalErrors, setCriticalErrors] = useState<number>(0);
  const [applicabilityPct, setApplicabilityPct] = useState<number>(95);
  const [groundingPct, setGroundingPct] = useState<number>(95);
  const [completenessPct, setCompletenessPct] = useState<number>(90);
  const [recallAt5Pct, setRecallAt5Pct] = useState<number>(90);
  const [usefulnessPct, setUsefulnessPct] = useState<number>(80);
  const [fabricationPct, setFabricationPct] = useState<number>(0);
  const [notes, setNotes] = useState<string>("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chineseWallBlocked, setChineseWallBlocked] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    setPartition(defaultPartition);
    setTotalCases(DEFAULT_CASES_BY_PARTITION[defaultPartition]);
    setCriticalErrors(0);
    setApplicabilityPct(95);
    setGroundingPct(95);
    setCompletenessPct(90);
    setRecallAt5Pct(90);
    setUsefulnessPct(80);
    setFabricationPct(0);
    setNotes("");
    setError(null);
    setChineseWallBlocked(false);
  }, [isOpen, defaultPartition]);

  const isSealedLockedForUser = partition === "sealed_100" && !isIndependentEvaluator;

  const clientValidationError = useMemo(() => {
    if (!Number.isInteger(totalCases) || totalCases < 1 || totalCases > 200) {
      return "Tổng số ca kiểm thử phải là số nguyên từ 1 đến 200.";
    }
    if (!Number.isInteger(criticalErrors) || criticalErrors < 0) {
      return "Số lỗi kiểm soát nghiêm trọng phải là số nguyên không âm.";
    }
    if (criticalErrors > totalCases) {
      return "Số lỗi kiểm soát nghiêm trọng không được vượt quá tổng số ca kiểm thử.";
    }
    return null;
  }, [totalCases, criticalErrors]);

  const thresholdFailures = useMemo(
    () =>
      previewSection8Failures({
        criticalErrors,
        applicabilityPct,
        groundingPct,
        completenessPct,
        recallAt5Pct,
        usefulnessPct,
        fabricationPct,
      }),
    [
      criticalErrors,
      applicabilityPct,
      groundingPct,
      completenessPct,
      recallAt5Pct,
      usefulnessPct,
      fabricationPct,
    ]
  );

  function handlePartitionChange(next: string) {
    if (
      next === "dev_60" ||
      next === "val_40" ||
      next === "sealed_100" ||
      next === "challenges_80"
    ) {
      setPartition(next);
      setTotalCases(DEFAULT_CASES_BY_PARTITION[next]);
      setCriticalErrors((prev) => Math.min(prev, DEFAULT_CASES_BY_PARTITION[next]));
      setChineseWallBlocked(false);
      setError(null);
    }
  }

  async function handleSubmit(e?: FormEvent) {
    e?.preventDefault();
    if (clientValidationError || submitting) return;

    setSubmitting(true);
    setError(null);
    setChineseWallBlocked(false);

    const payload: EvaluationRunCreateRequest = {
      release_gate: releaseGate,
      partition,
      total_cases: totalCases,
      critical_control_errors: criticalErrors,
      applicability_rate: pctToRatio(applicabilityPct),
      grounding_rate: pctToRatio(groundingPct),
      completeness_rate: pctToRatio(completenessPct),
      recall_at_5: pctToRatio(recallAt5Pct),
      usefulness_rate: pctToRatio(usefulnessPct),
      fabrication_on_unanswerable_rate: pctToRatio(fabricationPct),
      notes: notes.trim() || null,
    };

    try {
      const created = await createEvaluationRun(payload);
      onCreated(created);
      onOpenChange(false);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 403) {
        setChineseWallBlocked(true);
        setError(
          "Chặn Chinese Wall (HTTP 403): Phân vùng sealed_100 chỉ dành riêng cho Đánh giá viên Độc lập (independent_evaluator · S4) theo Nguyên tắc V."
        );
      } else {
        setError(formatApiError(err, "Không thể ghi nhận đợt đánh giá. Vui lòng kiểm tra lại."));
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!submitting) onOpenChange(open);
      }}
      width={660}
      purpose="form"
      aria-label="Ghi nhận đợt đánh giá độc lập"
      data-testid="evaluation-run-create-dialog"
    >
      <Layout
        height="auto"
        header={
          <DialogHeader
            title="Ghi nhận đợt đánh giá độc lập"
            subtitle="Đối chiếu chỉ số định lượng theo Mục 8 RFP (DEL 02 · DEL 03 · VN 02)."
            onOpenChange={submitting ? undefined : onOpenChange}
            hasDivider
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack as="form" id="evaluation-run-create-form" gap={4} onSubmit={handleSubmit}>
              <Grid columns={{ minWidth: 220 }} gap={3}>
                <Selector
                  label="Cổng phát hành (Release Gate)"
                  options={RELEASE_GATE_OPTIONS}
                  value={releaseGate}
                  isDisabled={submitting}
                  onChange={(val) => {
                    if (val === "G0" || val === "G1" || val === "G2" || val === "G3" || val === "G4") {
                      setReleaseGate(val);
                    }
                  }}
                />
                <Selector
                  label="Phân vùng dữ liệu (Partition)"
                  options={PARTITION_OPTIONS}
                  value={partition}
                  isDisabled={submitting}
                  onChange={handlePartitionChange}
                />
              </Grid>

              {isSealedLockedForUser && (
                <Card
                  padding={3}
                  role="status"
                  data-testid="create-dialog-sealed-warning"
                  style={{
                    backgroundColor: "var(--ckpa-status-hold-bg)",
                    border: "1px solid var(--ckpa-status-hold-border)",
                  }}
                >
                  <HStack gap={2} align="start">
                    <LockIcon
                      width={16}
                      height={16}
                      style={{
                        color: "var(--ckpa-status-hold-fg)",
                        flexShrink: 0,
                        marginTop: "2px",
                      }}
                    />
                    <VStack gap={0.5}>
                      <Text weight="semibold" size="sm">
                        Phân vùng sealed_100 được bảo vệ bởi hàng rào Chinese Wall
                      </Text>
                      <Text size="xsm" color="secondary">
                        Tài khoản hiện tại không có vai trò independent_evaluator (S4). Backend sẽ
                        từ chối (HTTP 403) mọi thao tác ghi trên phân vùng niêm phong sealed_100.
                      </Text>
                    </VStack>
                  </HStack>
                </Card>
              )}

              <Grid columns={{ minWidth: 220 }} gap={3}>
                <NumberInput
                  label="Tổng số ca kiểm thử"
                  description="Số nguyên từ 1 đến 200 ca"
                  value={totalCases}
                  min={1}
                  max={200}
                  step={1}
                  isIntegerOnly
                  isRequired
                  isDisabled={submitting}
                  onChange={(val) => setTotalCases(val)}
                />
                <NumberInput
                  label="Lỗi kiểm soát nghiêm trọng (CC-01..CC-06)"
                  description="Ngưỡng bắt buộc Mục 8: = 0"
                  value={criticalErrors}
                  min={0}
                  max={Math.max(0, totalCases)}
                  step={1}
                  isIntegerOnly
                  isRequired
                  isDisabled={submitting}
                  status={
                    criticalErrors > 0
                      ? { type: "warning", message: "Vượt ngưỡng bắt buộc (= 0)" }
                      : undefined
                  }
                  onChange={(val) => setCriticalErrors(val)}
                />
              </Grid>

              <VStack gap={2}>
                <HStack gap={1.5} align="center">
                  <Text type="label" weight="semibold">
                    Chỉ số chất lượng Mục 8 RFP (%)
                  </Text>
                  <InfoTip
                    label="Giải thích ngưỡng Mục 8 RFP"
                    content="Ngưỡng đạt chuẩn Mục 8: Lỗi kiểm soát = 0 · Áp dụng ≥ 95% · Bám nguồn ≥ 95% · Đầy đủ ≥ 90% · Recall@5 ≥ 90% · Hữu ích ≥ 80% · Bịa đặt ≤ 5%. Giá trị nhập theo % sẽ tự động quy đổi sang hệ [0, 1] khi gửi máy chủ."
                  />
                </HStack>

                <Grid columns={{ minWidth: 180 }} gap={3}>
                  <NumberInput
                    label="Áp dụng đúng (≥ 95%)"
                    value={applicabilityPct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setApplicabilityPct(val)}
                  />
                  <NumberInput
                    label="Bám nguồn (≥ 95%)"
                    value={groundingPct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setGroundingPct(val)}
                  />
                  <NumberInput
                    label="Đầy đủ thông tin (≥ 90%)"
                    value={completenessPct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setCompletenessPct(val)}
                  />
                  <NumberInput
                    label="Recall@5 (≥ 90%)"
                    value={recallAt5Pct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setRecallAt5Pct(val)}
                  />
                  <NumberInput
                    label="Hữu ích nghiệp vụ (≥ 80%)"
                    value={usefulnessPct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setUsefulnessPct(val)}
                  />
                  <NumberInput
                    label="Bịa đặt câu không trả lời được (≤ 5%)"
                    value={fabricationPct}
                    min={0}
                    max={100}
                    step={0.5}
                    units="%"
                    isRequired
                    isDisabled={submitting}
                    onChange={(val) => setFabricationPct(val)}
                  />
                </Grid>
              </VStack>

              <Card
                padding={3}
                style={{
                  backgroundColor:
                    thresholdFailures.length === 0
                      ? "var(--ckpa-status-effective-bg)"
                      : "var(--ckpa-status-withdrawn-bg)",
                  border:
                    thresholdFailures.length === 0
                      ? "1px solid var(--ckpa-status-effective-border)"
                      : "1px solid var(--ckpa-status-withdrawn-border)",
                }}
              >
                <VStack gap={2}>
                  <HStack justify="between" align="center" wrap="wrap" gap={2}>
                    <HStack gap={1.5} align="center">
                      <Icon icon={ShieldIcon} size="sm" />
                      <Text type="label" weight="semibold">
                        Dự báo kết quả Mục 8
                      </Text>
                    </HStack>
                    <StatusBadge
                      variant={thresholdFailures.length === 0 ? "effective" : "withdrawn"}
                      label={
                        thresholdFailures.length === 0
                          ? "Đạt toàn bộ ngưỡng Mục 8"
                          : `Chưa đạt (${thresholdFailures.length} tiêu chí)`
                      }
                    />
                  </HStack>
                  {thresholdFailures.length > 0 && (
                    <HStack gap={1.5} wrap="wrap">
                      {thresholdFailures.map((reason) => (
                        <Token key={reason} label={reason} size="sm" />
                      ))}
                    </HStack>
                  )}
                </VStack>
              </Card>

              <TextArea
                label="Ghi chú đợt đánh giá (không nhập PII hoặc nội dung đề thi gốc)"
                placeholder="Ví dụ: Đợt kiểm định Rubric V2.2 sau khi cập nhật kho chính sách G1..."
                value={notes}
                rows={3}
                maxLength={2000}
                isOptional
                isDisabled={submitting}
                onChange={(val) => setNotes(val)}
              />

              {clientValidationError && (
                <Banner
                  status="warning"
                  collapsible={false}
                  role="alert"
                  title="Dữ liệu chưa hợp lệ"
                  description={clientValidationError}
                />
              )}

              {error && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid={
                    chineseWallBlocked
                      ? "create-dialog-chinese-wall-403"
                      : "create-dialog-error-banner"
                  }
                  title={
                    chineseWallBlocked
                      ? "403 — Bị chặn bởi hàng rào Chinese Wall"
                      : "Không thể ghi nhận đợt đánh giá"
                  }
                  description={error}
                />
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={3}>
            <HStack justify="end" gap={2}>
              <Button
                label="Hủy"
                variant="secondary"
                size="sm"
                isDisabled={submitting}
                onClick={() => onOpenChange(false)}
              />
              <Button
                type="button"
                label={submitting ? "Đang ghi nhận..." : "Lưu đợt đánh giá"}
                variant="primary"
                size="sm"
                data-testid="submit-evaluation-run-button"
                isLoading={submitting}
                isDisabled={submitting || Boolean(clientValidationError)}
                onClick={() => void handleSubmit()}
              />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}

export default EvaluationRunCreateDialog;
