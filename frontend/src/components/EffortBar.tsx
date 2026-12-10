"use client";

import { useEffect, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { createPilotEffortLog, formatApiError } from "../lib/api";
import { detectSuspectedPii, formatDurationMmSs } from "../lib/format";
import type { PilotArm, PilotEffortLogItem, PilotEffortOutcome } from "../types/answer";
import { StatusBadge } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

const MAX_EFFORT_SECONDS = 7200;

const OUTCOME_LABELS: Record<PilotEffortOutcome, string> = {
  resolved: "Giải quyết được",
  needs_referral: "Cần chuyển Referral",
  manual_lookup_needed: "Phải tra tay thêm",
  unused_or_abandoned: "Chưa sử dụng",
};

export interface EffortBarProps {
  taskId: string;
  answerPackageId?: string | null;
  lookupSeconds: number;
  verifySeconds: number;
  logged?: boolean;
  isStale?: boolean;
  pilotArm?: PilotArm;
  onBeforeSubmit?: () => { lookupSeconds: number; verifySeconds: number };
  onLogged?: (item: PilotEffortLogItem) => void;
  onResetCase?: () => void;
}

function clampSeconds(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(MAX_EFFORT_SECONDS, Math.max(0, Math.round(value)));
}

/** Compact pilot effort logging bar docked under the /chat answer workspace. */
export function EffortBar({
  taskId,
  answerPackageId = null,
  lookupSeconds,
  verifySeconds,
  logged = false,
  isStale = false,
  pilotArm = "arm_b_ckpa",
  onBeforeSubmit,
  onLogged,
  onResetCase,
}: EffortBarProps) {
  const { showToast } = useToast();
  const [extrasOpen, setExtrasOpen] = useState(false);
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
    setExtrasOpen(false);
    setReworkMinutes("");
    setNote("");
    setSubmitting(null);
  }, [taskId, answerPackageId]);

  const piiHits = note.trim() ? detectSuspectedPii(note) : [];
  const hasPii = piiHits.length > 0;
  const trimmedRework = reworkMinutes.trim();
  const parsedRework = trimmedRework === "" ? 0 : Number(trimmedRework);
  const reworkInvalid =
    trimmedRework !== "" &&
    (!Number.isFinite(parsedRework) || parsedRework < 0 || parsedRework > 120);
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
        message: `Đã ghi nhận ca (${OUTCOME_LABELS[outcome]}) · ${formatDurationMmSs(saved.total_seconds)}.`,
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
        variant="green"
        padding={3}
        aria-label="Kết quả ghi nhận ca tra cứu"
        data-testid="effort-bar-saved"
      >
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack align="center" wrap="wrap" gap={2}>
            <Icon icon="success" color="success" size="sm" />
            <Code>Đã ghi nhận ca · {formatDurationMmSs(displaySeconds)}</Code>
            {savedLog && (
              <StatusBadge tone="ok" label={OUTCOME_LABELS[savedLog.outcome]} dot={false} />
            )}
          </HStack>
          {onResetCase && (
            <Button label="Ca mới" variant="secondary" size="sm" onClick={onResetCase} />
          )}
        </HStack>
      </Card>
    );
  }

  return (
    <Card
      padding={4}
      aria-label="Ghi nhận thời lượng ca tra cứu"
      data-testid="effort-bar"
    >
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <VStack gap={0.5}>
            <HStack align="center" gap={2}>
              <StatusDot variant="accent" label="Đang tính giờ" isPulsing />
              <Code>Đang tính giờ ca tra cứu · {formatDurationMmSs(totalSeconds)}</Code>
            </HStack>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              Tra cứu {formatDurationMmSs(lookupSeconds)} · Đối chiếu{" "}
              {formatDurationMmSs(verifySeconds)}
            </Text>
          </VStack>

          <Button
            label={extrasOpen ? "Ẩn ghi chú" : "Thêm thời gian tra tay / ghi chú"}
            variant="ghost"
            size="sm"
            aria-expanded={extrasOpen}
            onClick={() => setExtrasOpen((open) => !open)}
          />
        </HStack>

        {isStale && (
          <Banner
            status="warning"
            collapsible={false}
            role="note"
            data-testid="effort-stale-notice"
            title="Câu trả lời đã hết hiệu lực"
            description='Không thể ghi nhận kết quả "Giải quyết được". Hãy chọn kết quả phản ánh đúng thực tế xử lý hoặc tạo lại câu trả lời mới.'
          />
        )}

        <HStack wrap="wrap" gap={2}>
          <Button
            label={submitting === "resolved" ? "Đang lưu..." : "Giải quyết được"}
            variant="primary"
            size="sm"
            isLoading={submitting === "resolved"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid || isStale}
            tooltip={
              isStale
                ? "Không thể ghi nhận giải quyết được khi câu trả lời đã hết hiệu lực."
                : undefined
            }
            onClick={() => void handleSubmit("resolved")}
          />
          <Button
            label={submitting === "needs_referral" ? "Đang lưu..." : "Cần chuyển Referral"}
            variant="secondary"
            size="sm"
            isLoading={submitting === "needs_referral"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("needs_referral")}
          />
          <Button
            label={submitting === "manual_lookup_needed" ? "Đang lưu..." : "Phải tra tay thêm"}
            variant="secondary"
            size="sm"
            isLoading={submitting === "manual_lookup_needed"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("manual_lookup_needed")}
          />
          <Button
            label={submitting === "unused_or_abandoned" ? "Đang lưu..." : "Chưa sử dụng"}
            variant="ghost"
            size="sm"
            isLoading={submitting === "unused_or_abandoned"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("unused_or_abandoned")}
          />
        </HStack>

        {extrasOpen && (
          <VStack gap={3}>
            <Grid columns={{ minWidth: 220 }} gap={3}>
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
            </Grid>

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
        )}
      </VStack>
    </Card>
  );
}

export default EffortBar;
