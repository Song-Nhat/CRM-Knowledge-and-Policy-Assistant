"use client";

import { useEffect, useId, useRef, useState } from "react";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "danger" | "primary";
  requireCheckLabel?: string;
  requireReason?: boolean;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  reasonMinLength?: number;
  initialReason?: string;
  busy?: boolean;
  errorMessage?: string | null;
  onCancel: () => void;
  onConfirm: (reason: string) => void | Promise<void>;
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';

/** Accessible 2-step confirmation dialog with focus trap, Esc close, and focus restoration. */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Xác nhận",
  cancelLabel = "Hủy",
  tone = "danger",
  requireCheckLabel,
  requireReason = false,
  reasonLabel = "Lý do thực hiện",
  reasonPlaceholder = "Nhập lý do cụ thể...",
  reasonMinLength = 5,
  initialReason = "",
  busy = false,
  errorMessage = null,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const titleId = useId();
  const descId = useId();
  const reasonInputId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const initialReasonRef = useRef(initialReason);
  initialReasonRef.current = initialReason;
  const [checked, setChecked] = useState(false);
  const [reason, setReason] = useState(initialReason);

  useEffect(() => {
    if (!open) return;
    setChecked(false);
    setReason(initialReasonRef.current);
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const frame = window.requestAnimationFrame(() => {
      const container = dialogRef.current;
      if (!container) return;
      const firstFocusable = container.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      firstFocusable?.focus();
    });

    return () => {
      window.cancelAnimationFrame(frame);
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener && opener.isConnected) {
        opener.focus();
      }
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (!busy) {
          event.preventDefault();
          onCancel();
        }
        return;
      }
      if (event.key !== "Tab") return;

      const container = dialogRef.current;
      if (!container) return;
      const focusables = Array.from(
        container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      ).filter((el) => el.offsetParent !== null);
      if (focusables.length === 0) {
        event.preventDefault();
        return;
      }

      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || !container.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !container.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, busy, onCancel]);

  if (!open) return null;

  const trimmedReason = reason.trim();
  const reasonValid = !requireReason || trimmedReason.length >= reasonMinLength;
  const checkValid = !requireCheckLabel || checked;
  const canSubmit = !busy && reasonValid && checkValid;

  async function handleConfirmClick() {
    if (!canSubmit) return;
    await onConfirm(trimmedReason);
  }

  return (
    <div
      className="ckpa-modal-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget && !busy) {
          onCancel();
        }
      }}
    >
      <div
        ref={dialogRef}
        className="ckpa-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
      >
        <div className="ckpa-modal-header">
          <h2 id={titleId} className="ckpa-modal-title">
            {title}
          </h2>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="ckpa-btn ckpa-btn-ghost ckpa-btn-sm"
            aria-label="Đóng hộp thoại"
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>

        <div className="ckpa-modal-body">
          <p id={descId} style={{ margin: 0 }}>
            {description}
          </p>

          {requireReason && (
            <label
              htmlFor={reasonInputId}
              style={{ display: "grid", gap: 6, fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}
            >
              <span>{reasonLabel}</span>
              <textarea
                id={reasonInputId}
                rows={3}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                placeholder={reasonPlaceholder}
                disabled={busy}
                className="ckpa-textarea"
              />
              {!reasonValid && (
                <span style={{ fontSize: 12, fontWeight: 500, color: "var(--text-muted)" }}>
                  Cần tối thiểu {reasonMinLength} ký tự.
                </span>
              )}
            </label>
          )}

          {requireCheckLabel && (
            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: 8,
                fontSize: 13,
                color: "var(--text-primary)",
                cursor: busy ? "not-allowed" : "pointer",
              }}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={(event) => setChecked(event.target.checked)}
                disabled={busy}
                style={{ marginTop: 3 }}
              />
              <span>{requireCheckLabel}</span>
            </label>
          )}

          {errorMessage && (
            <div
              role="alert"
              data-testid="confirm-dialog-error"
              style={{
                padding: "9px 11px",
                background: "var(--err-bg)",
                border: "1px solid var(--err-border)",
                color: "var(--err-fg)",
                borderRadius: "var(--radius-sm)",
                fontSize: 12.5,
                lineHeight: 1.45,
              }}
            >
              {errorMessage}
            </div>
          )}
        </div>

        <div className="ckpa-modal-footer">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="ckpa-btn ckpa-btn-secondary"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            onClick={() => void handleConfirmClick()}
            disabled={!canSubmit}
            className={`ckpa-btn ${tone === "danger" ? "ckpa-btn-danger" : "ckpa-btn-primary"}`}
          >
            {busy ? "Đang xử lý..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export default ConfirmDialog;
