"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ApiError, getPassageById } from "../lib/api";
import type { PassageSummary } from "../types/answer";

export interface EvidenceDrawerProps {
  passageId: string | null;
  allowHistorical?: boolean;
  onClose: () => void;
}

/**
 * Slide-over drawer for quick inspection of a cited policy passage.
 */
export default function EvidenceDrawer({
  passageId,
  allowHistorical = false,
  onClose,
}: EvidenceDrawerProps) {
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
            setError("Không có quyền truy cập đoạn chứng cứ này (HTTP 403).");
          } else if (err.status === 409) {
            setError("Đoạn chính sách này đã bị thu hồi hoặc hết hiệu lực (HTTP 409).");
          } else {
            setError(err.message);
          }
        } else {
          setError(err instanceof Error ? err.message : "Không thể tải đoạn chứng cứ.");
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

  useEffect(() => {
    if (!passageId) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [passageId, onClose]);

  if (!passageId) return null;

  return (
    <div
      className="ckpa-drawer-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        className="ckpa-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Xem nhanh chứng cứ"
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            paddingBottom: 10,
            borderBottom: "1px solid var(--border-subtle)",
          }}
        >
          <strong style={{ fontSize: 14 }}>Xem nhanh chứng cứ</strong>
          <button
            type="button"
            className="ckpa-btn ckpa-btn-secondary"
            onClick={onClose}
            aria-label="Đóng"
            style={{ padding: "4px 10px", fontSize: 12 }}
          >
            Đóng (Esc)
          </button>
        </div>

        {loading && (
          <p role="status" style={{ margin: 0, fontSize: 13, color: "var(--text-muted)" }}>
            Đang tải nội dung chứng cứ...
          </p>
        )}

        {error && (
          <div
            role="alert"
            style={{
              padding: "10px 12px",
              borderRadius: "var(--radius-sm)",
              background: "var(--danger-bg)",
              border: "1px solid var(--danger-border)",
              color: "var(--danger-fg)",
              fontSize: 13,
            }}
          >
            {error}
          </div>
        )}

        {passage && (
          <>
            <div style={{ display: "grid", gap: 8 }}>
              <h2 style={{ margin: 0, fontSize: 15, fontWeight: 700 }}>{passage.title}</h2>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                <span
                  className="ckpa-chip"
                  style={{
                    background:
                      passage.status === "effective" ? "var(--ok-bg)" : "var(--warn-bg)",
                    borderColor:
                      passage.status === "effective" ? "var(--ok-border)" : "var(--warn-border)",
                    color: passage.status === "effective" ? "var(--ok-fg)" : "var(--warn-fg)",
                    fontWeight: 600,
                  }}
                >
                  {passage.status}
                </span>
                <span className="ckpa-chip mono">{passage.document_id}</span>
                <span className="ckpa-chip mono">v:{passage.document_version_id}</span>
                <span className="ckpa-chip mono">
                  {passage.clause_ref} · tr.{passage.page_number}
                </span>
              </div>
            </div>

            <div
              style={{
                padding: "12px 14px",
                borderRadius: "var(--radius-sm)",
                border: "1px solid var(--border-subtle)",
                background: "var(--bg-canvas)",
                fontSize: 13,
                lineHeight: 1.6,
                whiteSpace: "pre-wrap",
                color: "var(--text-primary)",
              }}
            >
              {passage.content}
            </div>
          </>
        )}

        <div
          style={{
            paddingTop: 10,
            borderTop: "1px solid var(--border-subtle)",
            display: "flex",
            justifyContent: "flex-end",
          }}
        >
          <Link
            href={`/evidence?passage_id=${encodeURIComponent(passageId)}`}
            style={{ color: "var(--accent-primary)", fontWeight: 600, fontSize: 13 }}
          >
            Mở toàn trang →
          </Link>
        </div>
      </aside>
    </div>
  );
}
