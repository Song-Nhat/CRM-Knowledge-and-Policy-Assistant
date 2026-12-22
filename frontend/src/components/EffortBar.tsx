"use client";

import { useEffect, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Popover } from "@astryxdesign/core/Popover";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { createPilotEffortLog, formatApiError } from "../lib/api";
import { detectSuspectedPii, formatDurationMmSs } from "../lib/format";
import type { PilotArm, PilotEffortLogItem, PilotEffortOutcome } from "../types/answer";
import { CheckCircleIcon, ClockIcon, LockIcon } from "./icons";
import { StatusBadge } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

const MAX_EFFORT_SECONDS = 7200;

const OUTCOME_FULL_LABELS: Record<PilotEffortOutcome, string> = {
  resolved: "Giải quyết được",
  needs_referral: "Cần chuyển Referral",
  manual_lookup_needed: "Phải tra tay thêm",
  unused_or_abandoned: "Chưa sử dụng",
};

const OUTCOME_SHORT_LABELS: Record<PilotEffortOutcome, string> = {
  resolved: "Giải quyết",
  needs_referral: "Chuyển xử lý",
  manual_lookup_needed: "Tra tay thêm",
  unused_or_abandoned: "Chưa dùng",
};

export interface EffortBarProps {
  taskId: string;
  answerPackageId?: string | null;
  lookupSeconds: number;
  verifySeconds: number;
  logged?: boolean;
  isStale?: boolean;
  isIndependentEvaluator?: boolean;
  pilotArm?: PilotArm;
  onBeforeSubmit?: () => { lookupSeconds: number; verifySeconds: number };
  onLogged?: (item: PilotEffortLogItem) => void;
  onResetCase?: () => void;
}

function clampSeconds(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(MAX_EFFORT_SECONDS, Math.max(0, Math.round(value)));
}

/**
 * Compact precision pilot effort dock under the /chat answer workspace.
 * Preserves INV-06 stale guard and Principle V SoD guard for independent_evaluator.
 */
export function EffortBar({
  taskId,
  answerPackageId = null,
  lookupSeconds,
  verifySeconds,
  logged = false,
  isStale = false,
  isIndependentEvaluator = false,
  pilotArm = "arm_b_ckpa",
  onBeforeSubmit,
  onLogged,
  onResetCase,
}: EffortBarProps) {
  const { showToast } = useToast();
  const [reworkMinutes, setReworkMinutes] = useState("");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState<PilotEffortOutcome | null>(null);
  const [savedLog, setSavedLog] = useState<PilotEffortLogItem | null>(null);
  const submittingRef = useRef(false);
  const caseSeqRef = useRef(0);

  useEffect(() => {
    caseSeqRef.current += 1;
    submittingRef.current = false;
    setSavedLog(null);
    setReworkMinutes("");
    setNote("");
    setSubmitting(null);
  }, [taskId, answerPackageId]);

  if (isIndependentEvaluator) {
    return (
      <Card
        padding={3}
        aria-label="Phân tách nhiệm vụ đánh giá độc lập"
        data-testid="effort-bar-sod-notice"
        style={{
          backgroundColor: "var(--ckpa-surface-subtle)",
          border: "1px solid var(--ckpa-border-hairline)",
          borderRadius: 10,
        }}
      >
        <HStack align="center" gap={2}>
          <LockIcon width={14} height={14} style={{ color: "var(--ckpa-text-secondary)", flexShrink: 0 }} />
          <Text type="supporting" color="secondary">
            Tài khoản Đánh giá độc lập (SoD): chỉ xem kết quả tra cứu, không ghi nhận nhật ký nỗ lực ca.
          </Text>
        </HStack>
      </Card>
    );
  }

  const piiHits = note.trim() ? detectSuspectedPii(note) : [];
  const hasPii = piiHits.length > 0;
  const trimmedRework = reworkMinutes.trim();
  const parsedRework = trimmedRework === "" ? 0 : Number(trimmedRework);
  const reworkInvalid =
    trimmedRework !== "" &&
    (!Number.isFinite(parsedRework) || parsedRework < 0 || parsedRework > 120);
  const hasExtras = Boolean(trimmedRework || note.trim());
  const totalSeconds = clampSeconds(lookupSeconds) + clampSeconds(verifySeconds);
  const isSaved = Boolean(savedLog) || logged;

  async function handleSubmit(outcome: PilotEffortOutcome) {
    if (
      submittingRef.current ||
      submitting ||
      isSaved ||
      hasPii ||
      reworkInvalid ||
      (outcome === "resolved" && isStale)
    ) {
      return;
    }
    submittingRef.current = true;
    const submitSeq = caseSeqRef.current;

    const manualReworkSeconds =
      Number.isFinite(parsedRework) && parsedRework > 0 ? clampSeconds(parsedRework * 60) : 0;

    setSubmitting(outcome);
    try {
      const flushed = onBeforeSubmit?.();
      const finalLookupSeconds = clampSeconds(flushed?.lookupSeconds ?? lookupSeconds);
      const finalVerifySeconds = clampSeconds(flushed?.verifySeconds ?? verifySeconds);
      const saved = await createPilotEffortLog({
        task_id: taskId,
        answer_package_id: answerPackageId,
        pilot_arm: pilotArm,
        outcome,
        lookup_seconds: finalLookupSeconds,
        verify_seconds: finalVerifySeconds,
        manual_rework_seconds: manualReworkSeconds,
        note: note.trim() || null,
      });
      if (submitSeq !== caseSeqRef.current) return;
      setSavedLog(saved);
      onLogged?.(saved);
      showToast({
        tone: "success",
        message: `Đã ghi nhận ca (${OUTCOME_FULL_LABELS[outcome]}) · ${formatDurationMmSs(saved.total_seconds)}.`,
      });
    } catch (err) {
      if (submitSeq !== caseSeqRef.current) return;
      showToast({
        tone: "error",
        message: formatApiError(err, "Không thể ghi nhận thời lượng ca tra cứu."),
      });
    } finally {
      if (submitSeq === caseSeqRef.current) {
        submittingRef.current = false;
        setSubmitting(null);
      }
    }
  }

  if (isSaved) {
    const displaySeconds = savedLog?.total_seconds ?? totalSeconds;
    return (
      <Card
        padding={3}
        aria-label="Kết quả ghi nhận ca tra cứu"
        data-testid="effort-bar-saved"
        style={{
          backgroundColor: "var(--ckpa-status-effective-bg)",
          border: "1px solid var(--ckpa-status-effective-border)",
          borderRadius: 10,
        }}
      >
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" wrap="wrap" gap={2}>
            <CheckCircleIcon
              width={15}
              height={15}
              style={{ color: "var(--ckpa-status-effective-fg)", flexShrink: 0 }}
            />
            <span
              className="ckpa-mono tabular-nums"
              style={{
                fontSize: 12,
                fontWeight: 600,
                color: "var(--ckpa-status-effective-fg)",
              }}
            >
              Đã ghi nhận · {formatDurationMmSs(displaySeconds)}
            </span>
            {savedLog && (
              <StatusBadge
                variant="effective"
                label={OUTCOME_FULL_LABELS[savedLog.outcome]}
                dot={false}
              />
            )}
          </HStack>
          {onResetCase && (
            <Button label="Ca mới" variant="secondary" size="sm" onClick={onResetCase} />
          )}
        </HStack>
      </Card>
    );
  }

  const timerBreakdown = `Tra cứu ${formatDurationMmSs(lookupSeconds)} · Đối chiếu ${formatDurationMmSs(verifySeconds)}`;

  return (
    <Card
      padding={3}
      aria-label="Ghi nhận thời lượng ca tra cứu"
      data-testid="effort-bar"
      style={{
        backgroundColor: "var(--ckpa-surface-base)",
        border: "1px solid var(--ckpa-border-hairline)",
        borderRadius: 10,
      }}
    >
      <VStack gap={2}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <Tooltip content={timerBreakdown}>
            <HStack align="center" gap={2}>
              <span
                className="ckpa-mono tabular-nums"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "3px 8px",
                  borderRadius: 6,
                  backgroundColor: "var(--ckpa-accent-soft)",
                  border: "1px solid var(--ckpa-accent-border)",
                  color: "var(--ckpa-accent-text)",
                  fontSize: 12,
                  fontWeight: 600,
                }}
              >
                <ClockIcon width={12} height={12} />
                {formatDurationMmSs(totalSeconds)}
              </span>
              <Text type="supporting" color="secondary">
                Ghi nhận nỗ lực ca
              </Text>
            </HStack>
          </Tooltip>

          <HStack align="center" wrap="wrap" gap={2}>
            <Button
              label={submitting === "resolved" ? "Đang lưu..." : OUTCOME_SHORT_LABELS.resolved}
              aria-label={OUTCOME_FULL_LABELS.resolved}
              variant="primary"
              size="sm"
              isLoading={submitting === "resolved"}
              isDisabled={Boolean(submitting) || hasPii || reworkInvalid || isStale}
              tooltip={
                isStale
                  ? "Không thể ghi nhận giải quyết được khi câu trả lời đã hết hiệu lực."
                  : OUTCOME_FULL_LABELS.resolved
              }
              onClick={() => void handleSubmit("resolved")}
            />
            <Button
              label={
                submitting === "needs_referral"
                  ? "Đang lưu..."
                  : OUTCOME_SHORT_LABELS.needs_referral
              }
              aria-label={OUTCOME_FULL_LABELS.needs_referral}
              variant="secondary"
              size="sm"
              isLoading={submitting === "needs_referral"}
              isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
              tooltip={OUTCOME_FULL_LABELS.needs_referral}
              onClick={() => void handleSubmit("needs_referral")}
            />
            <Button
              label={
                submitting === "manual_lookup_needed"
                  ? "Đang lưu..."
                  : OUTCOME_SHORT_LABELS.manual_lookup_needed
              }
              aria-label={OUTCOME_FULL_LABELS.manual_lookup_needed}
              variant="secondary"
              size="sm"
              isLoading={submitting === "manual_lookup_needed"}
              isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
              tooltip={OUTCOME_FULL_LABELS.manual_lookup_needed}
              onClick={() => void handleSubmit("manual_lookup_needed")}
            />
            <Button
              label={
                submitting === "unused_or_abandoned"
                  ? "Đang lưu..."
                  : OUTCOME_SHORT_LABELS.unused_or_abandoned
              }
              aria-label={OUTCOME_FULL_LABELS.unused_or_abandoned}
              variant="ghost"
              size="sm"
              isLoading={submitting === "unused_or_abandoned"}
              isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
              tooltip={OUTCOME_FULL_LABELS.unused_or_abandoned}
              onClick={() => void handleSubmit("unused_or_abandoned")}
            />

            <Popover
              label="Thêm thời gian tra tay và ghi chú ca tra cứu"
              placement="above"
              alignment="end"
              presentation="adaptive"
              width={360}
              padding={4}
              content={
                <VStack gap={3}>
                  <Text weight="semibold">Thời gian tra tay & ghi chú</Text>
                  <Text type="supporting" color="secondary">
                    {timerBreakdown}
                  </Text>
                  <TextInput
                    label="Phút tra tay thêm (0–120)"
                    inputMode="decimal"
                    value={reworkMinutes}
                    onChange={(val) => setReworkMinutes(val)}
                    placeholder="0"
                    isDisabled={Boolean(submitting)}
                    status={
                      reworkInvalid
                        ? {
                            type: "error",
                            message: "Phải nằm trong khoảng 0 đến 120 phút.",
                          }
                        : undefined
                    }
                  />
                  <TextInput
                    label="Ghi chú ngắn (tối đa 300 ký tự)"
                    value={note}
                    onChange={(val) => setNote(val.slice(0, 300))}
                    placeholder="Ví dụ: Đã đối chiếu lại điều khoản ngoại lệ..."
                    isDisabled={Boolean(submitting)}
                  />
                  {reworkInvalid && (
                    <Banner
                      status="error"
                      collapsible={false}
                      role="alert"
                      data-testid="effort-rework-error"
                      title="Thời gian tra tay không hợp lệ"
                      description="Thời gian tra tay thêm phải nằm trong khoảng từ 0 đến 120 phút."
                    />
                  )}
                  {hasPii && (
                    <Banner
                      status="error"
                      collapsible={false}
                      role="alert"
                      data-testid="effort-pii-warning"
                      title={`Phát hiện thông tin nhạy cảm (${piiHits.join(", ")})`}
                      description="Vui lòng xóa SĐT, email hoặc số CCCD/MST trong ghi chú trước khi lưu."
                    />
                  )}
                </VStack>
              }
            >
              <span className="ckpa-chat-tool-slot">
                <IconButton
                  icon={<Icon icon="moreHorizontal" size="sm" />}
                  variant={hasExtras || hasPii || reworkInvalid ? "secondary" : "ghost"}
                  size="sm"
                  className="ckpa-touch-target"
                  label="Thêm thời gian tra tay và ghi chú"
                  tooltip={
                    hasPii || reworkInvalid
                      ? "Kiểm tra cảnh báo trong ghi chú / thời gian tra tay"
                      : "Thêm thời gian tra tay & ghi chú"
                  }
                  data-testid="effort-extras-trigger"
                />
              </span>
            </Popover>
          </HStack>
        </HStack>

        {isStale && (
          <div
            role="note"
            data-testid="effort-stale-notice"
            style={{
              padding: "8px 10px",
              borderRadius: 8,
              border: "1px solid var(--ckpa-status-hold-border)",
              backgroundColor: "var(--ckpa-status-hold-bg)",
              color: "var(--ckpa-status-hold-fg)",
              fontSize: 12,
              lineHeight: "17px",
            }}
          >
            <strong>Câu trả lời đã hết hiệu lực:</strong> Không thể ghi nhận &ldquo;Giải quyết được&rdquo;. Hãy chọn kết quả thực tế hoặc tạo lại câu trả lời mới.
          </div>
        )}

        {hasPii && (
          <Banner
            status="error"
            collapsible={false}
            role="alert"
            title={`Ghi chú chứa dữ liệu nhạy cảm (${piiHits.join(", ")})`}
            description="Mở biểu tượng tùy chọn để xóa SĐT, email hoặc CCCD/MST trước khi lưu."
          />
        )}
      </VStack>
    </Card>
  );
}

export default EffortBar;
