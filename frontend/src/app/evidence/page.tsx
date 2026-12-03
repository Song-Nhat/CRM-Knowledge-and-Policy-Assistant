"use client";

/**
 * CKPA-91 · G2-AC01 · feat/CKPA-91-answer-pkg-o1-flag-fields
 * Evidence Viewer — Tải PassageSummary + DocumentLineageResponse + SnapshotAge thật từ API
 *
 * Assignee: [S3] Phạm Lương Yến Nhi
 */

import { useEffect, useState } from "react";

import { getDocumentLineage, getPassageById, getSnapshotAge } from "../../lib/api";
import type {
  DocumentLineageResponse,
  PassageSummary,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../types/answer";

const STATUS_STYLES: Record<
  PolicyLifecycleStatus,
  { label: string; bg: string; fg: string }
> = {
  draft: { label: "Nháp", bg: "var(--bg-muted)", fg: "var(--text-muted)" },
  owner_reviewed: { label: "Owner đã xem", bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  approved: { label: "Đã phê duyệt", bg: "var(--info-bg)", fg: "var(--info-fg)" },
  scheduled: { label: "Hẹn giờ", bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  effective: { label: "Hiệu lực", bg: "var(--ok-bg)", fg: "var(--ok-fg)" },
  superseded: { label: "Đã thay thế", bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  withdrawn: { label: "Đã thu hồi", bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
  feedback_candidate: { label: "Chờ Steward", bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  quarantined: { label: "Cách ly", bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
};

const ACTIVE_VIEW_REFRESH_INTERVAL_MS = 60_000;

function StatusTag({ status }: { status: PolicyLifecycleStatus }) {
  const cfg = STATUS_STYLES[status] ?? {
    label: status,
    bg: "var(--bg-muted)",
    fg: "var(--text-secondary)",
  };
  return (
    <span className="ckpa-pill" style={{ backgroundColor: cfg.bg, color: cfg.fg }}>
      {cfg.label}
    </span>
  );
}

export default function EvidenceViewerPage() {
  const [passageId, setPassageId] = useState<string | null>(null);
  const [allowHistorical, setAllowHistorical] = useState(false);
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [lineage, setLineage] = useState<DocumentLineageResponse | null>(null);
  const [snapshotAge, setSnapshotAge] = useState<SnapshotAgeResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    setPassageId(params.get("passage_id"));
    setAllowHistorical(params.get("allow_historical") === "true");
  }, []);

  useEffect(() => {
    if (!passageId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);

    Promise.all([getPassageById(passageId, allowHistorical), getSnapshotAge().catch(() => null)])
      .then(async ([p, snap]) => {
        if (cancelled) return;
        setPassage(p);
        setSnapshotAge(snap);
        try {
          const lin = await getDocumentLineage(p.document_id);
          if (!cancelled) setLineage(lin);
        } catch {
          if (!cancelled) setLineage(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setPassage(null);
          setLineage(null);
          setError(err instanceof Error ? err.message : "Không thể tải trích đoạn.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [passageId, allowHistorical]);

  useEffect(() => {
    if (!passageId) return;
    let cancelled = false;
    const refreshPassage = async () => {
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (!cancelled) {
          setPassage(latest);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setPassage(null);
          setError(err instanceof Error ? err.message : "Không thể xác minh nguồn hiện tại.");
        }
      }
    };
    const onFocus = () => void refreshPassage();
    const intervalId = window.setInterval(
      () => void refreshPassage(),
      ACTIVE_VIEW_REFRESH_INTERVAL_MS
    );
    window.addEventListener("focus", onFocus);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
      window.removeEventListener("focus", onFocus);
    };
  }, [passageId, allowHistorical]);

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div
        role="note"
        className="ckpa-card"
        style={{
          background: "var(--warn-bg)",
          borderColor: "var(--warn-border)",
          color: "var(--warn-fg)",
          padding: "10px 14px",
          fontSize: 12.5,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <span>
          <strong>KNW 02:</strong> Kiểm tra trực tiếp <code>audience</code> và trạng thái vòng đời
          (tự làm mới khi focus &amp; mỗi 60s).
        </span>
        {snapshotAge?.snapshot_age_hours != null && (
          <span
            className="ckpa-pill"
            style={{
              backgroundColor: snapshotAge.is_stale ? "var(--danger-bg)" : "var(--ok-bg)",
              color: snapshotAge.is_stale ? "var(--danger-fg)" : "var(--ok-fg)",
            }}
          >
            Snapshot: {snapshotAge.snapshot_age_hours}h{snapshotAge.is_stale ? " · Cũ" : ""}
          </span>
        )}
      </div>

      {!passageId && (
        <div
          className="ckpa-card"
          style={{
            borderStyle: "dashed",
            color: "var(--text-muted)",
            textAlign: "center",
            padding: 28,
          }}
        >
          Chưa có <code>passage_id</code>. Mở từ nút &ldquo;Mở Evidence Viewer&rdquo; trong trang Tra cứu.
        </div>
      )}

      {passageId && loading && (
        <div className="ckpa-card" style={{ color: "var(--text-muted)" }}>
          Đang tải trích đoạn <code className="mono">{passageId}</code>…
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--danger-bg)",
            borderColor: "var(--danger-border)",
            color: "var(--danger-fg)",
          }}
        >
          <strong>Fail-Closed:</strong> {error}
        </div>
      )}

      {passage && (
        <>
          {(passage.status === "withdrawn" ||
            passage.status === "superseded" ||
            passage.is_tombstoned) && (
            <div
              role="alert"
              className="ckpa-card"
              style={{
                backgroundColor: "var(--danger-bg)",
                borderColor: "var(--danger-border)",
                color: "var(--danger-fg)",
                fontWeight: 600,
              }}
            >
              Tài liệu này{" "}
              {passage.status === "withdrawn" || passage.is_tombstoned
                ? "đã bị thu hồi (withdrawn)"
                : "đã bị thay thế (superseded)"}
              . Không dùng làm căn cứ cho giao dịch hiện tại.
            </div>
          )}

          <div className="ckpa-evidence-grid">
            <section className="ckpa-card" style={{ display: "grid", gap: 12 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "flex-start",
                  gap: 10,
                  flexWrap: "wrap",
                }}
              >
                <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>{passage.title}</h2>
                <StatusTag status={passage.status} />
              </div>

              <blockquote
                style={{
                  margin: 0,
                  padding: "12px 14px",
                  borderLeft: "3px solid var(--accent-primary)",
                  backgroundColor: "var(--accent-soft)",
                  borderRadius: "0 8px 8px 0",
                  whiteSpace: "pre-wrap",
                  lineHeight: 1.7,
                  fontSize: 13.5,
                  color: "var(--text-primary)",
                }}
              >
                {passage.content.normalize("NFC")}
              </blockquote>
            </section>

            <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
              <h3 style={{ margin: 0, fontSize: 13.5, fontWeight: 600, color: "var(--text-muted)" }}>
                Thuộc tính nguồn
              </h3>
              <dl
                style={{
                  display: "grid",
                  gridTemplateColumns: "auto 1fr",
                  gap: "6px 12px",
                  margin: 0,
                  fontSize: 12.5,
                }}
              >
                <dt style={{ color: "var(--text-muted)" }}>Passage</dt>
                <dd style={{ margin: 0 }}>
                  <code>{passage.passage_id}</code>
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Tài liệu</dt>
                <dd style={{ margin: 0 }}>
                  <code>{passage.document_id}</code> · <code>{passage.document_version_id}</code>
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Điều khoản</dt>
                <dd style={{ margin: 0 }}>
                  {passage.clause_ref} (tr. {passage.page_number})
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Hiệu lực</dt>
                <dd style={{ margin: 0 }}>
                  {passage.effective_from} → {passage.effective_to ?? "Không giới hạn"}
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Audience</dt>
                <dd style={{ margin: 0 }}>{passage.audience.join(", ") || "—"}</dd>
                <dt style={{ color: "var(--text-muted)" }}>Phụ lục</dt>
                <dd style={{ margin: 0 }}>
                  {passage.has_essential_attachments ? "Đầy đủ (DAT 08)" : "Thiếu phụ lục"}
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Nguồn gốc</dt>
                <dd style={{ margin: 0, wordBreak: "break-all" }}>
                  <code>{passage.source_ref}</code>
                </dd>
                {lineage && (
                  <>
                    <dt style={{ color: "var(--text-muted)" }}>Chủ sở hữu</dt>
                    <dd style={{ margin: 0 }}>
                      {lineage.owner} · <code>{lineage.authority_tier}</code> ({lineage.policy_family})
                    </dd>
                  </>
                )}
                {snapshotAge?.snapshot_age_hours != null && (
                  <>
                    <dt style={{ color: "var(--text-muted)" }}>Độ tuổi bản dữ liệu</dt>
                    <dd
                      style={{
                        margin: 0,
                        color: snapshotAge.is_stale ? "var(--danger-fg)" : "var(--ok-fg)",
                      }}
                    >
                      {snapshotAge.snapshot_age_hours} giờ
                      {snapshotAge.is_stale && " (Cảnh báo cũ)"}
                    </dd>
                  </>
                )}
              </dl>
            </section>
          </div>

          {lineage && lineage.versions.length > 0 && (
            <section className="ckpa-card" style={{ display: "grid", gap: 10, overflowX: "auto" }}>
              <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Lịch sử phiên bản</h3>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12.5 }}>
                <thead>
                  <tr style={{ backgroundColor: "var(--bg-muted)", textAlign: "left" }}>
                    {["Phiên bản", "Trạng thái", "Hiệu lực từ", "Đến", "Ghi nhận", "Thay thế"].map(
                      (h) => (
                        <th
                          key={h}
                          style={{
                            padding: "8px 10px",
                            fontWeight: 600,
                            borderBottom: "1px solid var(--border-subtle)",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {h}
                        </th>
                      )
                    )}
                  </tr>
                </thead>
                <tbody>
                  {lineage.versions.map((entry) => {
                    const isCurrent = entry.document_version_id === passage.document_version_id;
                    return (
                      <tr
                        key={entry.document_version_id}
                        style={{
                          backgroundColor: isCurrent ? "var(--ok-bg)" : "transparent",
                        }}
                      >
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          <code>{entry.document_version_id}</code>
                          {isCurrent && (
                            <span
                              className="ckpa-chip"
                              style={{ marginLeft: 6, padding: "1px 6px", fontSize: 11 }}
                            >
                              hiện tại
                            </span>
                          )}
                        </td>
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          <StatusTag status={entry.status} />
                        </td>
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          {entry.effective_from}
                        </td>
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          {entry.effective_to ?? "—"}
                        </td>
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          {entry.recorded_at}
                        </td>
                        <td
                          style={{
                            padding: "8px 10px",
                            borderBottom: "1px solid var(--border-subtle)",
                          }}
                        >
                          {entry.supersedes ? <code>{entry.supersedes}</code> : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </section>
          )}
        </>
      )}
    </div>
  );
}
