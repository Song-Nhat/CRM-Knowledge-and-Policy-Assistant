"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import {
  ApiError,
  createLocalReferral,
  listFeedbackCandidates,
  listLocalReferrals,
  listUnansweredTopics,
  submitFeedback,
} from "../../lib/api";
import type {
  FeedbackCandidateItem,
  FeedbackReason,
  PolicyFamily,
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

const FEEDBACK_REASON_LABEL: Record<FeedbackReason, string> = {
  missing_source: "missing source",
  outdated_rule: "obsolete rule",
  wrong_scope: "wrong scope",
  missing_exception: "omitted exception",
  rejected: "rejection",
};

const POLICY_FAMILIES: PolicyFamily[] = [
  "commercial_quoting_approval",
  "customer_info_handling",
  "service_warranty_routing",
];

const INITIAL_REFERRAL = {
  task_id: "",
  target_owner: "",
  policy_family: "commercial_quoting_approval" as PolicyFamily,
  question_summary: "",
};

const INITIAL_FEEDBACK = {
  task_id: "",
  reason: "missing_source" as FeedbackReason,
  comment: "",
  unanswered_topic: "",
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
  const [creatingReferral, setCreatingReferral] = useState(false);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [referralForm, setReferralForm] = useState(INITIAL_REFERRAL);
  const [feedbackForm, setFeedbackForm] = useState(INITIAL_FEEDBACK);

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

  async function handleCreateReferral(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const payload = {
      ...referralForm,
      task_id: referralForm.task_id.trim(),
      target_owner: referralForm.target_owner.trim(),
      question_summary: referralForm.question_summary.trim(),
    };
    if (!payload.task_id || !payload.target_owner || payload.question_summary.length < 5) {
      setError("Vui lòng nhập Task ID, chủ sở hữu và tóm tắt hợp lệ.");
      return;
    }
    setCreatingReferral(true);
    setError(null);
    setNotice(null);
    try {
      const referral = await createLocalReferral(payload);
      setReferralForm(INITIAL_REFERRAL);
      setNotice(`Đã tạo phiếu chuyển xử lý ${referral.id}.`);
      await loadTab("referrals");
    } catch (err) {
      setError(formatApiError(err, "Không thể tạo phiếu chuyển xử lý."));
    } finally {
      setCreatingReferral(false);
    }
  }

  async function handleSubmitFeedback(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const taskId = feedbackForm.task_id.trim();
    const comment = feedbackForm.comment.trim();
    if (!taskId || comment.length < 3) {
      setError("Vui lòng nhập Task ID và nội dung phản hồi hợp lệ.");
      return;
    }
    setSubmittingFeedback(true);
    setError(null);
    setNotice(null);
    try {
      await submitFeedback({
        task_id: taskId,
        reason: feedbackForm.reason,
        comment,
        unanswered_topic: feedbackForm.unanswered_topic.trim() || undefined,
      });
      setFeedbackForm(INITIAL_FEEDBACK);
      setNotice("Đã đưa phản hồi vào hàng đợi review; không tự động áp dụng hoặc huấn luyện.");
      await loadTab("feedback");
    } catch (err) {
      setError(formatApiError(err, "Không thể gửi phản hồi."));
    } finally {
      setSubmittingFeedback(false);
    }
  }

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
      {notice && (
        <div
          role="status"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--ok-bg)",
            borderColor: "var(--ok-border)",
            color: "var(--ok-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {notice}
        </div>
      )}

      {activeTab === "referrals" ? (
        <div style={{ display: "grid", gap: 12 }}>
          <form
            onSubmit={handleCreateReferral}
            className="ckpa-card"
            style={{ display: "grid", gap: 10 }}
          >
            <div style={{ fontWeight: 600, fontSize: 14 }}>Tạo phiếu chuyển xử lý</div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 10,
              }}
            >
              <input
                className="ckpa-input"
                aria-label="Task ID phiếu chuyển xử lý"
                placeholder="Task ID"
                required
                maxLength={64}
                value={referralForm.task_id}
                onChange={(event) =>
                  setReferralForm((current) => ({ ...current, task_id: event.target.value }))
                }
              />
              <input
                className="ckpa-input"
                aria-label="Chủ sở hữu mục tiêu"
                placeholder="Target owner"
                required
                maxLength={128}
                value={referralForm.target_owner}
                onChange={(event) =>
                  setReferralForm((current) => ({ ...current, target_owner: event.target.value }))
                }
              />
              <select
                className="ckpa-input"
                aria-label="Nhóm chính sách"
                value={referralForm.policy_family}
                onChange={(event) =>
                  setReferralForm((current) => ({
                    ...current,
                    policy_family: event.target.value as PolicyFamily,
                  }))
                }
              >
                {POLICY_FAMILIES.map((family) => (
                  <option key={family} value={family}>
                    {family}
                  </option>
                ))}
              </select>
            </div>
            <textarea
              className="ckpa-input"
              aria-label="Tóm tắt câu hỏi chuyển xử lý"
              placeholder="Tóm tắt câu hỏi (không nhập dữ liệu PII)"
              required
              minLength={5}
              maxLength={2000}
              rows={3}
              value={referralForm.question_summary}
              onChange={(event) =>
                setReferralForm((current) => ({
                  ...current,
                  question_summary: event.target.value,
                }))
              }
            />
            <div>
              <button
                type="submit"
                disabled={creatingReferral}
                className="ckpa-btn ckpa-btn-primary"
              >
                {creatingReferral ? "Đang gửi..." : "Tạo phiếu"}
              </button>
            </div>
          </form>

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
            <form
              onSubmit={handleSubmitFeedback}
              className="ckpa-card"
              style={{ display: "grid", gap: 10 }}
            >
              <div style={{ fontWeight: 600, fontSize: 14 }}>Gửi phản hồi KNW 07</div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: 10,
                }}
              >
                <input
                  className="ckpa-input"
                  aria-label="Task ID phản hồi"
                  placeholder="Task ID"
                  required
                  maxLength={64}
                  value={feedbackForm.task_id}
                  onChange={(event) =>
                    setFeedbackForm((current) => ({ ...current, task_id: event.target.value }))
                  }
                />
                <select
                  className="ckpa-input"
                  aria-label="Nhãn phản hồi"
                  value={feedbackForm.reason}
                  onChange={(event) =>
                    setFeedbackForm((current) => ({
                      ...current,
                      reason: event.target.value as FeedbackReason,
                    }))
                  }
                >
                  {Object.entries(FEEDBACK_REASON_LABEL).map(([reason, label]) => (
                    <option key={reason} value={reason}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              <textarea
                className="ckpa-input"
                aria-label="Nội dung phản hồi"
                placeholder="Mô tả phản hồi (không nhập dữ liệu PII)"
                required
                minLength={3}
                maxLength={2000}
                rows={3}
                value={feedbackForm.comment}
                onChange={(event) =>
                  setFeedbackForm((current) => ({ ...current, comment: event.target.value }))
                }
              />
              <input
                className="ckpa-input"
                aria-label="Chủ đề chưa trả lời"
                placeholder="Chủ đề chưa trả lời (nếu có)"
                maxLength={255}
                value={feedbackForm.unanswered_topic}
                onChange={(event) =>
                  setFeedbackForm((current) => ({
                    ...current,
                    unanswered_topic: event.target.value,
                  }))
                }
              />
              <div>
                <button
                  type="submit"
                  disabled={submittingFeedback}
                  className="ckpa-btn ckpa-btn-primary"
                >
                  {submittingFeedback ? "Đang gửi..." : "Gửi vào hàng đợi"}
                </button>
              </div>
            </form>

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
                      <span
                        className="ckpa-pill"
                        style={{ backgroundColor: rs.bg, color: rs.fg }}
                        title={item.reason}
                      >
                        {FEEDBACK_REASON_LABEL[item.reason]}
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
