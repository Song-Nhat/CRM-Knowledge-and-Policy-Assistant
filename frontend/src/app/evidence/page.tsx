"use client";

/**
 * CKPA-91 · G2-AC01 · feat/CKPA-91-answer-pkg-o1-flag-fields
 * Evidence Viewer — Tải PassageSummary + DocumentLineageResponse + SnapshotAge thật từ API
 *
 * Assignee: [S3] Phạm Lương Yến Nhi
 */

import Link from "next/link";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  formatApiError,
  getDocumentLineage,
  getPassageById,
  getSnapshotAge,
  searchPassages,
} from "../../lib/api";
import type {
  AuthorityTier,
  DocumentLineageResponse,
  PassageSummary,
  PolicyFamily,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../types/answer";

const STATUS_STYLES: Record<
  PolicyLifecycleStatus,
  { label: string; bg: string; fg: string }
> = {
  draft: { label: "Nháp", bg: "var(--bg-muted)", fg: "var(--text-muted)" },
  owner_reviewed: { label: "Đã rà soát", bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  approved: { label: "Đã phê duyệt", bg: "var(--info-bg)", fg: "var(--info-fg)" },
  scheduled: { label: "Hẹn giờ", bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  effective: { label: "Hiệu lực", bg: "var(--ok-bg)", fg: "var(--ok-fg)" },
  superseded: { label: "Đã thay thế", bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  withdrawn: { label: "Đã thu hồi", bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
  feedback_candidate: { label: "Chờ rà soát", bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  quarantined: { label: "Cách ly", bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
};

const POLICY_FAMILY_LABELS: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

const AUTHORITY_TIER_LABELS: Record<AuthorityTier, string> = {
  policy: "Chính sách",
  sop: "Quy trình chuẩn",
  manufacturer_terms: "Quy định nhà sản xuất",
  customer_contract: "Hợp đồng khách hàng",
  staff_note: "Ghi chú nội bộ",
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

  const [searchQuery, setSearchQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<PassageSummary[]>([]);
  const [hasSearched, setHasSearched] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    setPassageId(params.get("passage_id"));
    setAllowHistorical(params.get("allow_historical") === "true");
    void getSnapshotAge()
      .then((snap) => setSnapshotAge(snap))
      .catch(() => null);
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
        if (snap) setSnapshotAge(snap);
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
          setError(formatApiError(err, "Không thể tải trích đoạn tài liệu."));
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
          setLineage(null);
          setError(formatApiError(err, "Không thể xác minh trạng thái tài liệu hiện tại."));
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

  async function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = searchQuery.trim();
    if (!trimmed) return;
    setSearching(true);
    setError(null);
    setHasSearched(true);
    try {
      const res = await searchPassages(trimmed, 8);
      setSearchResults(res.passages);
    } catch (err) {
      setSearchResults([]);
      setError(formatApiError(err, "Không thể tìm kiếm trích đoạn tài liệu."));
    } finally {
      setSearching(false);
    }
  }

  function handleSelectPassage(selected: PassageSummary) {
    setPassageId(selected.passage_id);
    setAllowHistorical(false);
    setError(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("passage_id", selected.passage_id);
      url.searchParams.delete("allow_historical");
      window.history.replaceState({}, "", url.toString());
    }
  }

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
          Hệ thống tự động kiểm tra quyền xem và hiệu lực tài liệu khi bạn mở lại trang hoặc mỗi 60
          giây.
        </span>
        {snapshotAge?.snapshot_age_hours != null && (
          <span
            className="ckpa-pill"
            style={{
              backgroundColor: snapshotAge.is_stale ? "var(--danger-bg)" : "var(--ok-bg)",
              color: snapshotAge.is_stale ? "var(--danger-fg)" : "var(--ok-fg)",
            }}
          >
            Dữ liệu cập nhật: {snapshotAge.snapshot_age_hours} giờ trước
            {snapshotAge.is_stale ? " · Cần cập nhật" : ""}
          </span>
        )}
      </div>

      {!passageId && (
        <section className="ckpa-card" style={{ display: "grid", gap: 14, padding: 20 }}>
          <div style={{ display: "grid", gap: 4 }}>
            <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>
              Tra cứu trích đoạn tài liệu
            </h2>
            <p style={{ margin: 0, fontSize: 13, color: "var(--text-muted)" }}>
              Nhập từ khóa chính sách, điều khoản hoặc quy trình để mở trực tiếp nguyên văn trích
              dẫn, hoặc quay lại trang Tra cứu.
            </p>
          </div>

          <form
            onSubmit={handleSearch}
            style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}
          >
            <input
              type="text"
              className="ckpa-input"
              aria-label="Từ khóa tìm trích đoạn"
              placeholder="Ví dụ: chiết khấu B2B, bảo hành, phê duyệt báo giá..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{ flex: "1 1 260px" }}
            />
            <button
              type="submit"
              disabled={searching || !searchQuery.trim()}
              className="ckpa-btn ckpa-btn-primary"
            >
              {searching ? "Đang tìm..." : "Tìm trích đoạn"}
            </button>
            <Link href="/chat" className="ckpa-btn ckpa-btn-secondary">
              Quay lại Tra cứu
            </Link>
          </form>

          {hasSearched && !searching && searchResults.length === 0 && !error && (
            <div style={{ fontSize: 13, color: "var(--text-muted)", padding: "8px 0" }}>
              Không tìm thấy trích đoạn phù hợp với từ khóa &ldquo;{searchQuery.trim()}&rdquo;.
            </div>
          )}

          {searchResults.length > 0 && (
            <div style={{ display: "grid", gap: 10 }}>
              {searchResults.map((item) => (
                <button
                  key={item.passage_id}
                  type="button"
                  onClick={() => handleSelectPassage(item)}
                  className="ckpa-card"
                  style={{
                    textAlign: "left",
                    cursor: "pointer",
                    background: "var(--bg-canvas)",
                    display: "grid",
                    gap: 6,
                    padding: "12px 14px",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                    }}
                  >
                    <span style={{ fontWeight: 600, fontSize: 14, color: "var(--text-primary)" }}>
                      {item.title}
                    </span>
                    <StatusTag status={item.status} />
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    {item.clause_ref} (tr. {item.page_number}) · Hiệu lực từ {item.effective_from}
                  </div>
                  <div
                    style={{
                      fontSize: 13,
                      color: "var(--text-secondary)",
                      lineHeight: 1.5,
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                    }}
                  >
                    {item.content.normalize("NFC")}
                  </div>
                </button>
              ))}
            </div>
          )}
        </section>
      )}

      {passageId && loading && (
        <div className="ckpa-card" style={{ color: "var(--text-muted)" }}>
          Đang tải nội dung trích đoạn…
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
          <strong>Không thể xác minh tài liệu:</strong> {error}
        </div>
      )}

      {passageId && (
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <button
            type="button"
            className="ckpa-btn ckpa-btn-secondary"
            onClick={() => {
              setPassageId(null);
              setPassage(null);
              setLineage(null);
              setError(null);
              if (typeof window !== "undefined") {
                const url = new URL(window.location.href);
                url.searchParams.delete("passage_id");
                url.searchParams.delete("allow_historical");
                window.history.replaceState({}, "", url.toString());
              }
            }}
          >
            Tìm trích đoạn khác
          </button>
          <Link href="/chat" className="ckpa-btn ckpa-btn-secondary">
            Quay lại Tra cứu
          </Link>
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
                ? "đã bị thu hồi"
                : "đã được thay thế bởi phiên bản mới"}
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
                Thông tin tài liệu nguồn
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
                <dt style={{ color: "var(--text-muted)" }}>Mã trích đoạn</dt>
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
                <dt style={{ color: "var(--text-muted)" }}>Đối tượng áp dụng</dt>
                <dd style={{ margin: 0 }}>{passage.audience.join(", ") || "—"}</dd>
                <dt style={{ color: "var(--text-muted)" }}>Phụ lục</dt>
                <dd style={{ margin: 0 }}>
                  {passage.has_essential_attachments ? "Đầy đủ" : "Thiếu phụ lục"}
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Nguồn gốc</dt>
                <dd style={{ margin: 0, wordBreak: "break-all" }}>
                  <code>{passage.source_ref}</code>
                </dd>
                {lineage && (
                  <>
                    <dt style={{ color: "var(--text-muted)" }}>Đơn vị phụ trách</dt>
                    <dd style={{ margin: 0 }}>
                      {lineage.owner} ·{" "}
                      {AUTHORITY_TIER_LABELS[lineage.authority_tier] ?? lineage.authority_tier} (
                      {POLICY_FAMILY_LABELS[lineage.policy_family] ?? lineage.policy_family})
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
                      {snapshotAge.is_stale && " (Cần cập nhật)"}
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
