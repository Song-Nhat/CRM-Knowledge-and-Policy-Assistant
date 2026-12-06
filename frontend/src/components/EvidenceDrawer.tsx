"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ApiError, formatApiError, getPassageById } from "../lib/api";
import {
  formatScopeValueVi,
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
} from "../lib/format";
import styles from "../styles/Drawer.module.css";
import type { PassageSummary } from "../types/answer";
import { SkeletonCard } from "./ui/Skeleton";
import { StatusBadge } from "./ui/StatusBadge";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface EvidenceDrawerProps {
  passageId: string | null;
  highlightText?: string | null;
  allowHistorical?: boolean;
  onClose: () => void;
}

function formatEffectiveDate(iso?: string | null): string {
  if (!iso) return "-";
  return iso.includes("T") ? formatVnDateTime(iso) : formatVnDate(iso);
}

/**
 * Safely split NFC-normalized passage content into React nodes, wrapping matching
 * quote spans in `<mark>` without using `dangerouslySetInnerHTML`.
 */
function renderHighlightedContent(
  content: string,
  highlightText: string | null | undefined,
  firstMarkRef: React.RefObject<HTMLElement>
): ReactNode {
  const normalizedContent = normalizeVi(content);
  const rawNeedle = normalizeVi(highlightText ?? "").trim();
  if (!rawNeedle) {
    return normalizedContent;
  }

  const trimmedCore = rawNeedle.replace(/^["'“”«»\s]+|[.…"'“”«»\s]+$/g, "");
  const candidates =
    trimmedCore.length >= 8 && trimmedCore !== rawNeedle
      ? [rawNeedle, trimmedCore]
      : [rawNeedle];

  const lowerContent = normalizedContent.toLocaleLowerCase("vi");
  const canCaseInsensitive = lowerContent.length === normalizedContent.length;

  let matchedNeedle: string | null = null;
  let useLower = false;

  for (const candidate of candidates) {
    if (canCaseInsensitive) {
      const lowerCandidate = candidate.toLocaleLowerCase("vi");
      if (lowerCandidate.length === candidate.length && lowerContent.includes(lowerCandidate)) {
        matchedNeedle = lowerCandidate;
        useLower = true;
        break;
      }
    }
    if (normalizedContent.includes(candidate)) {
      matchedNeedle = candidate;
      useLower = false;
      break;
    }
  }

  if (!matchedNeedle) {
    return normalizedContent;
  }

  const haystack = useLower ? lowerContent : normalizedContent;
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let markCount = 0;

  while (cursor < normalizedContent.length) {
    const idx = haystack.indexOf(matchedNeedle, cursor);
    if (idx === -1) {
      nodes.push(normalizedContent.slice(cursor));
      break;
    }
    if (idx > cursor) {
      nodes.push(normalizedContent.slice(cursor, idx));
    }
    const matchEnd = idx + matchedNeedle.length;
    const isFirst = markCount === 0;
    nodes.push(
      <mark
        key={`hl-${idx}-${markCount}`}
        ref={isFirst ? firstMarkRef : undefined}
        className={styles.highlight}
      >
        {normalizedContent.slice(idx, matchEnd)}
      </mark>
    );
    markCount += 1;
    cursor = matchEnd;
  }

  return nodes;
}

/**
 * Accessible slide-over drawer for inspecting a cited policy passage with safe
 * verbatim quote highlighting and keyboard focus trapping.
 */
export default function EvidenceDrawer({
  passageId,
  highlightText = null,
  allowHistorical = false,
  onClose,
}: EvidenceDrawerProps) {
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const drawerRef = useRef<HTMLElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const firstMarkRef = useRef<HTMLElement | null>(null);

  const isOpen = Boolean(passageId);

  useEffect(() => {
    if (!passageId) {
      setPassage(null);
      setError(null);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);
    setPassage(null);

    getPassageById(passageId, allowHistorical)
      .then((data) => {
        if (!cancelled) {
          setPassage(data);
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError) {
          if (err.status === 403) {
            setError(
              "Bạn không có quyền xem đoạn tài liệu này. Liên hệ quản trị viên nếu cần mở quyền truy cập nhóm đối tượng liên quan."
            );
          } else if (err.status === 409) {
            setError(
              "Đoạn chính sách này đã bị thu hồi hoặc hết hiệu lực. Không sử dụng nội dung cũ; hãy tra cứu lại phiên bản mới nhất."
            );
          } else {
            setError(formatApiError(err, "Không thể tải đoạn chứng cứ. Vui lòng thử lại."));
          }
        } else {
          setError(formatApiError(err, "Không thể tải đoạn chứng cứ. Vui lòng thử lại."));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [passageId, allowHistorical]);

  // Capture opener focus on open, focus close button, and restore focus on close.
  useEffect(() => {
    if (!isOpen) return;
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtnRef.current?.focus();

    return () => {
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener && opener.isConnected) {
        opener.focus();
      }
    };
  }, [isOpen]);

  // Trap Tab / Shift+Tab inside drawer and close on Escape.
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !drawerRef.current) return;

      const focusables = Array.from(
        drawerRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      ).filter((el) => el.offsetParent !== null);

      if (focusables.length === 0) {
        event.preventDefault();
        return;
      }

      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;

      if (event.shiftKey) {
        if (active === first || !drawerRef.current.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !drawerRef.current.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, onClose]);

  // Auto-scroll the first highlighted quote span into center view.
  useEffect(() => {
    if (!passage || !highlightText) return;
    const markEl = firstMarkRef.current;
    if (!markEl) return;
    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    markEl.scrollIntoView({
      block: "center",
      behavior: prefersReducedMotion ? "auto" : "smooth",
    });
  }, [passage, highlightText]);

  if (!passageId) return null;

  const lifecycleMeta = passage ? LIFECYCLE_STATUS_META[passage.status] : null;
  const fullEvidenceHref = `/evidence?passage_id=${encodeURIComponent(passageId)}${
    allowHistorical ? "&allow_historical=true" : ""
  }`;

  return (
    <div
      className={`ckpa-drawer-backdrop ${styles.backdrop}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        ref={drawerRef}
        className={`ckpa-drawer ${styles.drawer}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="ckpa-evidence-drawer-title"
      >
        <div className={styles.header}>
          <h2 id="ckpa-evidence-drawer-title" className={styles.title}>
            Xem nhanh chứng cứ gốc
          </h2>
          <button
            ref={closeBtnRef}
            type="button"
            className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
            onClick={onClose}
            aria-label="Đóng khung xem chứng cứ"
          >
            Đóng (Esc)
          </button>
        </div>

        {loading && (
          <div role="status" aria-label="Đang tải nội dung chứng cứ">
            <SkeletonCard lines={5} label="Đang tải nội dung chứng cứ" />
          </div>
        )}

        {error && (
          <div role="alert" className={styles.errorBox}>
            {error}
          </div>
        )}

        {passage && (
          <>
            <div style={{ display: "grid", gap: 10 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  justifyContent: "space-between",
                  gap: 10,
                  flexWrap: "wrap",
                }}
              >
                <h3
                  style={{
                    margin: 0,
                    fontSize: 15,
                    fontWeight: 700,
                    color: "var(--text-primary)",
                    lineHeight: 1.4,
                  }}
                >
                  {normalizeVi(passage.title)}
                </h3>
                {lifecycleMeta && (
                  <StatusBadge tone={lifecycleMeta.tone} label={lifecycleMeta.label} />
                )}
              </div>

              <div className={styles.metaRow}>
                <span className="ckpa-chip mono">{passage.document_id}</span>
                <span className="ckpa-chip mono">v:{passage.document_version_id}</span>
                <span className="ckpa-chip mono">
                  {normalizeVi(passage.clause_ref)} · tr.{passage.page_number}
                </span>
              </div>

              <dl className={styles.detailGrid} style={{ margin: 0 }}>
                <div>
                  <dt className={styles.detailLabel}>Hiệu lực từ</dt>
                  <dd className={`${styles.detailValue} mono`} style={{ margin: 0 }}>
                    {formatEffectiveDate(passage.effective_from)}
                  </dd>
                </div>
                <div>
                  <dt className={styles.detailLabel}>Hiệu lực đến</dt>
                  <dd className={`${styles.detailValue} mono`} style={{ margin: 0 }}>
                    {passage.effective_to ? formatEffectiveDate(passage.effective_to) : "Đang áp dụng"}
                  </dd>
                </div>
                <div>
                  <dt className={styles.detailLabel}>Mã tham chiếu</dt>
                  <dd className={`${styles.detailValue} mono`} style={{ margin: 0, wordBreak: "break-word" }}>
                    {passage.source_ref || passage.passage_id}
                  </dd>
                </div>
                <div>
                  <dt className={styles.detailLabel}>Nhóm đối tượng xem</dt>
                  <dd className={styles.detailValue} style={{ margin: 0 }}>
                    {passage.audience.length > 0
                      ? passage.audience.map((aud) => formatScopeValueVi(aud)).join(", ")
                      : "Nội bộ"}
                  </dd>
                </div>
              </dl>
            </div>

            <div className={styles.passageBox}>
              {renderHighlightedContent(passage.content, highlightText, firstMarkRef)}
            </div>
          </>
        )}

        <div className={styles.footer}>
          <span className="mono" style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
            {passageId}
          </span>
          <Link
            href={fullEvidenceHref}
            className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
            style={{ color: "var(--brand-accent)", borderColor: "var(--crit-border)" }}
          >
            Mở toàn trang
          </Link>
        </div>
      </aside>
    </div>
  );
}
