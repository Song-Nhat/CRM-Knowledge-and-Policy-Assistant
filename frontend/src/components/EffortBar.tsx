"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { NumberInput, type NumberInputEntryError } from "@astryxdesign/core/NumberInput";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useEffortTimerSeconds, type EffortTimerStore } from "../hooks/useEffortTimer";
import { createPilotEffortLog, formatApiError } from "../lib/api";
import {
  detectSuspectedPii,
  EFFORT_OUTCOME_LABELS_VI,
  formatDurationMmSs,
} from "../lib/format";
import type { PilotArm, PilotEffortLogItem, PilotEffortOutcome } from "../types/answer";
import { StatusBadge } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

const MAX_EFFORT_SECONDS = 7200;
const MAX_REWORK_MINUTES = 120;

export interface EffortBarProps {
  taskId: string;
  answerPackageId?: string | null;
  timerStore?: EffortTimerStore;
  lookupSeconds?: number;
  verifySeconds?: number;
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

const VI_GROUPED_NUMBER_RE = /^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$/;
const DECIMAL_NUMBER_RE = /^-?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/;

function parseReworkDraft(draft: string): number | null {
  const trimmed = draft.trim();
  if (trimmed === "") return 0;
  let normalized: string;
  if (VI_GROUPED_NUMBER_RE.test(trimmed)) {
    normalized = trimmed.replace(/\./g, "").replace(",", ".");
  } else if (DECIMAL_NUMBER_RE.test(trimmed)) {
    normalized = trimmed.replace(",", ".");
  } else {
    return null;
  }
  const parsed = Number(normalized);
  return Number.isFinite(parsed) ? parsed : null;
}

function EffortClockDisplay({
  lookupSeconds,
  verifySeconds,
}: {
  lookupSeconds: number;
  verifySeconds: number;
}) {
  const safeLookup = clampSeconds(lookupSeconds);
  const safeVerify = clampSeconds(verifySeconds);
  const totalSeconds = safeLookup + safeVerify;

  return (
    <VStack gap={0.5}>
      <HStack align="center" gap={2}>
        <StatusDot variant="accent" label="Đang tính giờ" isPulsing />
        <Code style={{ fontVariantNumeric: "tabular-nums" }}>
          Đang tính giờ ca tra cứu · {formatDurationMmSs(totalSeconds)}
        </Code>
      </HStack>
      <Text type="supporting" color="secondary" hasTabularNumbers>
        Tra cứu {formatDurationMmSs(safeLookup)} · Đối chiếu {formatDurationMmSs(safeVerify)}
      </Text>
    </VStack>
  );
}

function LiveEffortClockReadout({ timerStore }: { timerStore: EffortTimerStore }) {
  const { lookupSeconds, verifySeconds } = useEffortTimerSeconds(timerStore);
  return <EffortClockDisplay lookupSeconds={lookupSeconds} verifySeconds={verifySeconds} />;
}

function EffortClockReadout({
  timerStore,
  fallbackLookup,
  fallbackVerify,
}: {
  timerStore?: EffortTimerStore;
  fallbackLookup: number;
  fallbackVerify: number;
}) {
  if (timerStore) {
    return <LiveEffortClockReadout timerStore={timerStore} />;
  }
  return <EffortClockDisplay lookupSeconds={fallbackLookup} verifySeconds={fallbackVerify} />;
}

/** Compact pilot effort logging bar docked under the /chat answer workspace. */
export function EffortBar({
  taskId,
  answerPackageId = null,
  timerStore,
  lookupSeconds = 0,
  verifySeconds = 0,
  logged = false,
  isStale = false,
  pilotArm = "arm_b_ckpa",
  onBeforeSubmit,
  onLogged,
  onResetCase,
}: EffortBarProps) {
  const { showToast } = useToast();
  const [extrasOpen, setExtrasOpen] = useState(false);
  const [reworkValue, setReworkValue] = useState<number | null>(null);
  const [reworkDraft, setReworkDraft] = useState("");
  const [reworkEntryError, setReworkEntryError] = useState<NumberInputEntryError | null>(null);
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState<PilotEffortOutcome | null>(null);
  const [savedLog, setSavedLog] = useState<PilotEffortLogItem | null>(null);
  const committedReworkRef = useRef<number | null>(null);
  const reworkEntryErrorRef = useRef<NumberInputEntryError | null>(null);
  const submittingRef = useRef(false);
  const caseSeqRef = useRef(0);

  useEffect(() => {
    caseSeqRef.current += 1;
    submittingRef.current = false;
    committedReworkRef.current = null;
    reworkEntryErrorRef.current = null;
    setSavedLog(null);
    setExtrasOpen(false);
    setReworkValue(null);
    setReworkDraft("");
    setReworkEntryError(null);
    setNote("");
    setSubmitting(null);
  }, [taskId, answerPackageId]);

  const piiHits = note.trim() ? detectSuspectedPii(note) : [];
  const hasPii = piiHits.length > 0;
  const trimmedRework = reworkDraft.trim();
  const parsedRework = parseReworkDraft(reworkDraft);
  const reworkInvalid =
    reworkEntryError !== null ||
    (trimmedRework !== "" &&
      (parsedRework === null || parsedRework < 0 || parsedRework > MAX_REWORK_MINUTES));
  const isSaved = Boolean(savedLog) || logged;

  const syncDraftFromCommitted = useCallback(() => {
    if (reworkEntryErrorRef.current !== null) return;
    const committed = committedReworkRef.current;
    setReworkDraft(committed === null ? "" : String(committed));
  }, []);

  function handleReworkChange(nextVal: number | null) {
    committedReworkRef.current = nextVal;
    setReworkValue(nextVal);
    setReworkDraft(nextVal === null ? "" : String(nextVal));
  }

  const handleReworkEntryErrorChange = useCallback((nextErr: NumberInputEntryError | null) => {
    reworkEntryErrorRef.current = nextErr;
    setReworkEntryError(nextErr);
  }, []);

  function handleReworkInput(event: FormEvent<HTMLElement>) {
    const target = event.target;
    if (target instanceof HTMLInputElement) {
      setReworkDraft(target.value);
    }
  }

  function handleReworkBlur() {
    syncDraftFromCommitted();
  }

  function handleReworkEnter() {
    syncDraftFromCommitted();
  }

  function handleReworkKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (
      event.defaultPrevented ||
      event.nativeEvent.isComposing ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
    ) {
      return;
    }
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      // NumberInput runs caller onKeyDown before stepValue(); sync after stepValue commits.
      const seq = caseSeqRef.current;
      queueMicrotask(() => {
        if (seq !== caseSeqRef.current) return;
        syncDraftFromCommitted();
      });
    }
  }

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

    const effectiveReworkMinutes = parsedRework ?? 0;
    const manualReworkSeconds =
      Number.isFinite(effectiveReworkMinutes) && effectiveReworkMinutes > 0
        ? clampSeconds(effectiveReworkMinutes * 60)
        : 0;

    setSubmitting(outcome);
    try {
      const flushed = onBeforeSubmit?.() ?? timerStore?.flushAndReadSeconds();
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
        message: `Đã ghi nhận ca (${EFFORT_OUTCOME_LABELS_VI[outcome]}) · ${formatDurationMmSs(saved.total_seconds)}.`,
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
    const liveSnap = timerStore?.getTickSnapshot();
    const displaySeconds =
      savedLog?.total_seconds ??
      clampSeconds(liveSnap?.lookupSeconds ?? lookupSeconds) +
        clampSeconds(liveSnap?.verifySeconds ?? verifySeconds);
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
            <Code style={{ fontVariantNumeric: "tabular-nums" }}>
              Đã ghi nhận ca · {formatDurationMmSs(displaySeconds)}
            </Code>
            {savedLog && (
              <StatusBadge
                tone="ok"
                label={EFFORT_OUTCOME_LABELS_VI[savedLog.outcome]}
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

  return (
    <Card
      padding={4}
      aria-label="Ghi nhận thời lượng ca tra cứu"
      data-testid="effort-bar"
    >
      <VStack gap={3}>
        <EffortClockReadout
          timerStore={timerStore}
          fallbackLookup={lookupSeconds}
          fallbackVerify={verifySeconds}
        />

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
            label={submitting === "resolved" ? "Đang lưu..." : EFFORT_OUTCOME_LABELS_VI.resolved}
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
            label={
              submitting === "needs_referral"
                ? "Đang lưu..."
                : EFFORT_OUTCOME_LABELS_VI.needs_referral
            }
            variant="secondary"
            size="sm"
            isLoading={submitting === "needs_referral"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("needs_referral")}
          />
          <Button
            label={
              submitting === "manual_lookup_needed"
                ? "Đang lưu..."
                : EFFORT_OUTCOME_LABELS_VI.manual_lookup_needed
            }
            variant="secondary"
            size="sm"
            isLoading={submitting === "manual_lookup_needed"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("manual_lookup_needed")}
          />
          <Button
            label={
              submitting === "unused_or_abandoned"
                ? "Đang lưu..."
                : EFFORT_OUTCOME_LABELS_VI.unused_or_abandoned
            }
            variant="ghost"
            size="sm"
            isLoading={submitting === "unused_or_abandoned"}
            isDisabled={Boolean(submitting) || hasPii || reworkInvalid}
            onClick={() => void handleSubmit("unused_or_abandoned")}
          />
        </HStack>

        <Collapsible
          isOpen={extrasOpen}
          onOpenChange={setExtrasOpen}
          trigger={extrasOpen ? "Ẩn ghi chú" : "Thêm thời gian tra tay / ghi chú"}
        >
          <VStack gap={3} style={{ paddingTop: "var(--spacing-2)" }}>
            <Grid columns={{ minWidth: 220 }} gap={3}>
              <NumberInput
                key={`${taskId}:${answerPackageId ?? ""}`}
                label="Phút tra tay thêm (0–120)"
                value={reworkValue}
                min={0}
                max={MAX_REWORK_MINUTES}
                step={1}
                hasClear
                placeholder="0"
                isDisabled={Boolean(submitting)}
                onChange={handleReworkChange}
                onEntryErrorChange={handleReworkEntryErrorChange}
                onInput={handleReworkInput}
                onBlur={handleReworkBlur}
                onEnter={handleReworkEnter}
                onKeyDown={handleReworkKeyDown}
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
                role={reworkEntryError ? "note" : "alert"}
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
        </Collapsible>
      </VStack>
    </Card>
  );
}

export default EffortBar;
