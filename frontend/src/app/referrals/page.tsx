"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ApiError,
  listFeedbackCandidates,
  listLocalReferrals,
  listUnansweredTopics,
} from "../../lib/api";
import type {
  FeedbackCandidateItem,
  FeedbackReason,
  ReferralItem,
  ReferralStatus,
  UnansweredTopicCount,
} from "../../types/answer";

type TabKey = "referrals" | "feedback";
type StatusFilter = "all" | ReferralStatus;

const STATUS_STYLE: Record<ReferralStatus, { bg: string; fg: string }> = {
  referred: { bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  owner_responded: { bg: "var(--info-bg)", fg: "var(--info-fg)" },
  closed: { bg: "var(--ok-bg)", fg: "var(--ok-fg)" },
};

const REASON_STYLE: Record<FeedbackReason, { bg: string; fg: string }> = {
  missing_source: { bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  outdated_rule: { bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
  wrong_scope: { bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  missing_exception: { bg: "var(--info-bg)", fg: "var(--info-fg)" },
  rejected: { bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
};

function formatApiError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `Không có quyền truy cập (${err.status}). Vui lòng đăng nhập với vai trò Steward/Owner.`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : fallback;
}

export default function ReferralsTrackerPage() {
  const [activeTab, setActiveTab] = useState<TabKey>("referrals");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [referrals, setReferrals] = useState<ReferralItem[]>([]);
  const [candidates, setCandidates] = useState<FeedbackCandidateItem[]>([]);
  const [unansweredTopics, setUnansweredTopics] = useState<UnansweredTopicCount[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadTab = useCallback(async (tab: TabKey) => {
    setLoading(true);
    setError(null);
    try {
      if (tab === "referrals") {
        const items = await listLocalReferrals();
        setReferrals(items);
      } else {
        const [fbItems, topicItems] = await Promise.all([
          listFeedbackCandidates(),
          listUnansweredTopics(),
        ]);
        setCandidates(fbItems);
        setUnansweredTopics(topicItems.filter((t) => t.count >= 5));
      }
    } catch (err) {
      setError(formatApiError(err, "Không thể tải dữ liệu."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTab(activeTab);
  }, [activeTab, loadTab]);

  const filteredReferrals = useMemo(
    () =>
      statusFilter === "all"
        ? referrals
        : referrals.filter((item) => item.status === statusFilter),
    [referrals, statusFilter]
  );

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <div
        className="ckpa-card"
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div style={{ display: "grid", gap: 4 }}>
          <div style={{ fontWeight: 600, fontSize: 15 }}>
            Chuyển xử lý &amp; Hàng đợi Steward
          </div>
          <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
            Vòng đời <code>referred → owner_responded → closed</code> ·{" "}
            <code>feedback_candidate</code> (KNW 01 / KNW 06).
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <div className="ckpa-tabs" role="tablist" aria-label="Phân hệ Steward">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "referrals"}
              className={`ckpa-tab${activeTab === "referrals" ? " is-active" : ""}`}
              onClick={() => setActiveTab("referrals")}
            >
              Chuyển xử lý (Local Referrals)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "feedback"}
              className={`ckpa-tab${activeTab === "feedback" ? " is-active" : ""}`}
              onClick={() => setActiveTab("feedback")}
            >
              Hàng đợi KNW 01 &amp; Chủ đề chưa trả lời
            </button>
          </div>

          <button
            type="button"
            onClick={() => void loadTab(activeTab)}
            disabled={loading}
            className="ckpa-btn ckpa-btn-primary"
          >
            {loading ? "Đang tải..." : "Tải lại"}
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--danger-bg)",
            borderColor: "var(--danger-border)",
            color: "var(--danger-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {error}
        </div>
      )}

      {activeTab === "referrals" ? (
        <div style={{ display: "grid", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            {(["all", "referred", "owner_responded", "closed"] as const).map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setStatusFilter(status)}
                className="ckpa-chip"
                style={{
                  cursor: "pointer",
                  backgroundColor:
                    statusFilter === status ? "var(--accent-soft)" : "var(--bg-muted)",
                  color:
                    statusFilter === status ? "var(--accent-primary)" : "var(--text-secondary)",
                  borderColor:
                    statusFilter === status ? "var(--accent-primary)" : "transparent",
                }}
              >
                {status === "all" ? `Tất cả (${referrals.length})` : status}
              </button>
            ))}
          </div>

          {filteredReferrals.length === 0 ? (
            <div
              className="ckpa-card"
              style={{ color: "var(--text-muted)", textAlign: "center", padding: 28 }}
            >
              Không có phiếu chuyển xử lý phù hợp.
            </div>
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              {filteredReferrals.map((ref) => {
                const st = STATUS_STYLE[ref.status] ?? {
                  bg: "var(--bg-muted)",
                  fg: "var(--text-secondary)",
                };
                return (
                  <div
                    key={ref.id}
                    className="ckpa-card"
                    style={{ display: "grid", gap: 6, padding: "12px 16px" }}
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
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <code className="mono" style={{ fontWeight: 600 }}>
                          {ref.id}
                        </code>
                        <span className="ckpa-chip">{ref.policy_family}</span>
                      </div>
                      <span className="ckpa-pill" style={{ backgroundColor: st.bg, color: st.fg }}>
                        {ref.status}
                      </span>
                    </div>
                    <div style={{ fontSize: 13.5, color: "var(--text-primary)" }}>
                      {ref.question_summary}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      Chủ sở hữu: <strong>{ref.target_owner}</strong>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div style={{ display: "grid", gap: 16 }}>
          <section style={{ display: "grid", gap: 10 }}>
            <div style={{ fontWeight: 600, fontSize: 14 }}>
              Hàng đợi KNW 01 ({candidates.length})
            </div>
            {candidates.length === 0 ? (
              <div
                className="ckpa-card"
                style={{ color: "var(--text-muted)", textAlign: "center", padding: 24 }}
              >
                Chưa có phản hồi gắn cờ nào.
              </div>
            ) : (
              candidates.map((item) => {
                const rs = REASON_STYLE[item.reason] ?? {
                  bg: "var(--bg-muted)",
                  fg: "var(--text-secondary)",
                };
                return (
                  <div
                    key={item.id}
                    className="ckpa-card"
                    style={{ display: "grid", gap: 6, padding: "12px 16px" }}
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
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <code className="mono" style={{ fontWeight: 600 }}>
                          {item.id}
                        </code>
                        <span className="ckpa-chip">{item.candidate_status}</span>
                      </div>
                      <span className="ckpa-pill" style={{ backgroundColor: rs.bg, color: rs.fg }}>
                        {item.reason}
                      </span>
                    </div>
                    <div style={{ fontSize: 13.5, color: "var(--text-primary)" }}>
                      {item.comment}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      Task: <code className="mono">{item.task_id}</code> · Người báo:{" "}
                      <strong>{item.reporter_id}</strong>
                      {item.unanswered_topic ? ` · Chủ đề: ${item.unanswered_topic}` : ""}
                    </div>
                  </div>
                );
              })
            )}
          </section>

          <section style={{ display: "grid", gap: 10 }}>
            <div style={{ fontWeight: 600, fontSize: 14 }}>
              Chủ đề chưa trả lời (ngưỡng ≥ 5 lượt)
            </div>
            {unansweredTopics.length === 0 ? (
              <div
                className="ckpa-card"
                style={{ color: "var(--text-muted)", textAlign: "center", padding: 24 }}
              >
                Chưa có chủ đề nào đạt ngưỡng hiển thị ẩn danh (count ≥ 5).
              </div>
            ) : (
              <div
                className="ckpa-card"
                style={{ display: "grid", gap: 8, padding: "12px 16px" }}
              >
                {unansweredTopics.map((topic) => (
                  <div
                    key={topic.topic}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 12,
                      padding: "6px 0",
                      borderBottom: "1px solid var(--border-subtle)",
                    }}
                  >
                    <span style={{ fontSize: 13.5 }}>{topic.topic}</span>
                    <span
                      className="ckpa-pill mono"
                      style={{ backgroundColor: "var(--warn-bg)", color: "var(--warn-fg)" }}
                    >
                      {topic.count} lượt
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
