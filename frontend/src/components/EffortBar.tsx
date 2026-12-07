"use client";

import { useEffect, useRef, useState } from "react";

import { createPilotEffortLog, formatApiError } from "../lib/api";
import { detectSuspectedPii, formatDurationMmSs } from "../lib/format";
import styles from "../styles/Workspace.module.css";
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
      <section className={styles.effortSaved} aria-label="Kết quả ghi nhận ca tra cứu" data-testid="effort-bar-saved">
        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.3"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="10" />
            <path d="m9 12 2 2 4-4" />
          </svg>
          <span className="mono">
            Đã ghi nhận ca · {formatDurationMmSs(displaySeconds)}
          </span>
          {savedLog && (
            <StatusBadge tone="ok" label={OUTCOME_LABELS[savedLog.outcome]} dot={false} />
          )}
        </div>
        {onResetCase && (
          <button
            type="button"
            onClick={onResetCase}
            className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
          >
            Ca mới
          </button>
        )}
      </section>
    );
  }

  return (
    <section className={styles.effortBar} aria-label="Ghi nhận thời lượng ca tra cứu" data-testid="effort-bar">
      <div className={styles.effortTop}>
        <div style={{ display: "grid", gap: 2 }}>
          <div className={styles.effortTimer}>
            <span className={styles.effortTimerDot} aria-hidden="true" />
            <span className="mono">
              Đang tính giờ ca tra cứu · {formatDurationMmSs(totalSeconds)}
            </span>
          </div>
          <span className={`${styles.effortMeta} mono`}>
            Tra cứu {formatDurationMmSs(lookupSeconds)} · Đối chiếu {formatDurationMmSs(verifySeconds)}
          </span>
        </div>

        <button
          type="button"
          onClick={() => setExtrasOpen((open) => !open)}
          aria-expanded={extrasOpen}
          className={styles.effortExtraToggle}
        >
          {extrasOpen ? "Ẩn ghi chú" : "Thêm thời gian tra tay / ghi chú"}
        </button>
      </div>

      {isStale && (
        <div
          role="note"
          data-testid="effort-stale-notice"
          style={{ fontSize: 12, color: "var(--warn-fg)", lineHeight: 1.45 }}
        >
          Câu trả lời đã hết hiệu lực — không thể ghi nhận kết quả &ldquo;Giải quyết được&rdquo;.
          Hãy chọn kết quả phản ánh đúng thực tế xử lý hoặc tạo lại câu trả lời mới.
        </div>
      )}

      <div className={styles.effortActions}>
        <button
          type="button"
          onClick={() => void handleSubmit("resolved")}
          disabled={Boolean(submitting) || hasPii || reworkInvalid || isStale}
          title={
            isStale
              ? "Không thể ghi nhận giải quyết được khi câu trả lời đã hết hiệu lực."
              : undefined
          }
          className={`${styles.effortBtn} ${styles.effortBtnOk}`}
        >
          {submitting === "resolved" ? "Đang lưu..." : "Giải quyết được"}
        </button>
        <button
          type="button"
          onClick={() => void handleSubmit("needs_referral")}
          disabled={Boolean(submitting) || hasPii || reworkInvalid}
          className={`${styles.effortBtn} ${styles.effortBtnWarn}`}
        >
          {submitting === "needs_referral" ? "Đang lưu..." : "Cần chuyển Referral"}
        </button>
        <button
          type="button"
          onClick={() => void handleSubmit("manual_lookup_needed")}
          disabled={Boolean(submitting) || hasPii || reworkInvalid}
          className={styles.effortBtn}
        >
          {submitting === "manual_lookup_needed" ? "Đang lưu..." : "Phải tra tay thêm"}
        </button>
        <button
          type="button"
          onClick={() => void handleSubmit("unused_or_abandoned")}
          disabled={Boolean(submitting) || hasPii || reworkInvalid}
          className={styles.effortBtn}
        >
          {submitting === "unused_or_abandoned" ? "Đang lưu..." : "Chưa sử dụng"}
        </button>
      </div>

      {extrasOpen && (
        <div className={styles.effortExtraPanel}>
          <label className={styles.effortField}>
            <span>Phút tra tay thêm (0–120)</span>
            <input
              type="number"
              min={0}
              max={120}
              step={0.5}
              inputMode="decimal"
              aria-invalid={reworkInvalid}
              value={reworkMinutes}
              onChange={(event) => setReworkMinutes(event.target.value)}
              placeholder="0"
              disabled={Boolean(submitting)}
              className="ckpa-input"
            />
          </label>
          <label className={styles.effortField}>
            <span>Ghi chú ngắn (tối đa 300 ký tự)</span>
            <input
              type="text"
              maxLength={300}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Ví dụ: Đã đối chiếu lại điều khoản ngoại lệ..."
              disabled={Boolean(submitting)}
              className="ckpa-input"
            />
          </label>
          {reworkInvalid && (
            <div role="alert" className={styles.effortPiiAlert} data-testid="effort-rework-error">
              Thời gian tra tay thêm phải nằm trong khoảng từ 0 đến 120 phút.
            </div>
          )}
          {hasPii && (
            <div role="alert" className={styles.effortPiiAlert} data-testid="effort-pii-warning">
              Phát hiện thông tin nhạy cảm ({piiHits.join(", ")}) trong ghi chú. Vui lòng xóa SĐT,
              email hoặc số CCCD/MST trước khi lưu.
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default EffortBar;
