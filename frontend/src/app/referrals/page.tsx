"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import {
  ApiError,
  createLocalReferral,
  formatApiError,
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

const STATUS_LABEL: Record<ReferralStatus, string> = {
  referred: "Đã chuyển",
  owner_responded: "Đã phản hồi",
  closed: "Đã đóng",
};

const REASON_STYLE: Record<FeedbackReason, { bg: string; fg: string }> = {
  missing_source: { bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
  outdated_rule: { bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
  wrong_scope: { bg: "var(--violet-bg)", fg: "var(--violet-fg)" },
  missing_exception: { bg: "var(--info-bg)", fg: "var(--info-fg)" },
  rejected: { bg: "var(--danger-bg)", fg: "var(--danger-fg)" },
};

const FEEDBACK_REASON_LABEL: Record<FeedbackReason, string> = {
  missing_source: "Thiếu nguồn căn cứ",
  outdated_rule: "Quy định đã cũ",
  wrong_scope: "Sai phạm vi áp dụng",
  missing_exception: "Thiếu trường hợp ngoại lệ",
  rejected: "Không phù hợp / Từ chối",
};

const POLICY_FAMILY_LABEL: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

const CANDIDATE_STATUS_LABEL: Record<string, string> = {
  feedback_candidate: "Chờ rà soát",
  owner_reviewed: "Đã rà soát",
  approved: "Đã phê duyệt",
  rejected: "Đã từ chối",
};

const OWNER_LABEL: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản trị tri thức (Steward)",
  knowledge_steward: "Quản trị tri thức (Steward)",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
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

function formatOwnerLabel(owner: string): string {
  return OWNER_LABEL[owner] ?? owner;
}

export default function ReferralsTrackerPage() {
  const [activeTab, setActiveTab] = useState<TabKey>("referrals");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [referrals, setReferrals] = useState<ReferralItem[]>([]);
  const [candidates, setCandidates] = useState<FeedbackCandidateItem[]>([]);
  const [unansweredTopics, setUnansweredTopics] = useState<UnansweredTopicCount[]>([]);
  const [feedbackAccessDenied, setFeedbackAccessDenied] = useState(false);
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
    if (tab === "feedback") {
      setFeedbackAccessDenied(false);
    }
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
        setFeedbackAccessDenied(false);
      }
    } catch (err) {
      if (tab === "feedback" && err instanceof ApiError && err.status === 403) {
        setFeedbackAccessDenied(true);
        setCandidates([]);
        setUnansweredTopics([]);
        setError(
          "Bạn không có quyền xem hàng đợi phản hồi nội bộ. Chỉ Quản trị viên, Steward hoặc Chủ sở hữu chính sách mới có quyền truy cập danh sách này."
        );
      } else {
        setError(formatApiError(err, "Không thể tải dữ liệu."));
      }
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
      setError("Vui lòng nhập Mã yêu cầu, Người xử lý và tóm tắt hợp lệ (tối thiểu 5 ký tự).");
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
      setError("Vui lòng nhập Mã yêu cầu và nội dung phản hồi hợp lệ (tối thiểu 3 ký tự).");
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
      setNotice("Đã gửi phản hồi vào hàng đợi rà soát; hệ thống không tự động thay đổi quy định.");
      if (!feedbackAccessDenied) {
        await loadTab("feedback");
      }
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
            Chuyển xử lý &amp; Hàng đợi phản hồi
          </div>
          <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
            Theo dõi vòng đời phiếu chuyển xử lý (Đã chuyển → Đã phản hồi → Đã đóng) và tiếp nhận
            phản hồi cải thiện tài liệu.
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <div className="ckpa-tabs" role="tablist" aria-label="Danh mục chuyển xử lý và phản hồi">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "referrals"}
              className={`ckpa-tab${activeTab === "referrals" ? " is-active" : ""}`}
              onClick={() => setActiveTab("referrals")}
            >
              Phiếu chuyển xử lý
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "feedback"}
              className={`ckpa-tab${activeTab === "feedback" ? " is-active" : ""}`}
              onClick={() => setActiveTab("feedback")}
            >
              Hàng đợi phản hồi &amp; Chủ đề chưa trả lời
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
            style={{ display: "grid", gap: 12 }}
          >
            <div style={{ fontWeight: 600, fontSize: 14 }}>Tạo phiếu chuyển xử lý</div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 10,
              }}
            >
              <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>Mã yêu cầu</span>
                <input
                  className="ckpa-input"
                  placeholder="Ví dụ: TASK-2026-001"
                  required
                  maxLength={64}
                  value={referralForm.task_id}
                  onChange={(event) =>
                    setReferralForm((current) => ({ ...current, task_id: event.target.value }))
                  }
                />
              </label>
              <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>Người xử lý</span>
                <input
                  className="ckpa-input"
                  placeholder="Ví dụ: Chủ sở hữu chính sách hoặc email phụ trách"
                  required
                  maxLength={128}
                  value={referralForm.target_owner}
                  onChange={(event) =>
                    setReferralForm((current) => ({ ...current, target_owner: event.target.value }))
                  }
                />
              </label>
              <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                  Nhóm chính sách
                </span>
                <select
                  className="ckpa-input"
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
                      {POLICY_FAMILY_LABEL[family]}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
              <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                Tóm tắt câu hỏi
              </span>
              <textarea
                className="ckpa-input"
                placeholder="Mô tả ngắn gọn tình huống cần hỗ trợ (không nhập thông tin cá nhân khách hàng)"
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
            </label>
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
                {status === "all" ? `Tất cả (${referrals.length})` : STATUS_LABEL[status]}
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
                        <span className="ckpa-chip">
                          {POLICY_FAMILY_LABEL[ref.policy_family] ?? ref.policy_family}
                        </span>
                      </div>
                      <span className="ckpa-pill" style={{ backgroundColor: st.bg, color: st.fg }}>
                        {STATUS_LABEL[ref.status] ?? ref.status}
                      </span>
                    </div>
                    <div style={{ fontSize: 13.5, color: "var(--text-primary)" }}>
                      {ref.question_summary}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      Người xử lý: <strong>{formatOwnerLabel(ref.target_owner)}</strong>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div style={{ display: "grid", gap: 16 }}>
          <form
            onSubmit={handleSubmitFeedback}
            className="ckpa-card"
            style={{ display: "grid", gap: 12 }}
          >
            <div style={{ fontWeight: 600, fontSize: 14 }}>Gửi phản hồi mới</div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 10,
              }}
            >
              <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>Mã yêu cầu</span>
                <input
                  className="ckpa-input"
                  placeholder="Ví dụ: TASK-2026-001"
                  required
                  maxLength={64}
                  value={feedbackForm.task_id}
                  onChange={(event) =>
                    setFeedbackForm((current) => ({ ...current, task_id: event.target.value }))
                  }
                />
              </label>
              <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                  Phân loại phản hồi
                </span>
                <select
                  className="ckpa-input"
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
              </label>
            </div>
            <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
              <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                Nội dung phản hồi
              </span>
              <textarea
                className="ckpa-input"
                placeholder="Mô tả điểm cần bổ sung hoặc điều chỉnh (không nhập thông tin cá nhân khách hàng)"
                required
                minLength={3}
                maxLength={2000}
                rows={3}
                value={feedbackForm.comment}
                onChange={(event) =>
                  setFeedbackForm((current) => ({ ...current, comment: event.target.value }))
                }
              />
            </label>
            <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
              <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                Chủ đề chưa trả lời (tùy chọn)
              </span>
              <input
                className="ckpa-input"
                placeholder="Ghi tên chủ đề nếu hệ thống chưa có tài liệu hướng dẫn"
                maxLength={255}
                value={feedbackForm.unanswered_topic}
                onChange={(event) =>
                  setFeedbackForm((current) => ({
                    ...current,
                    unanswered_topic: event.target.value,
                  }))
                }
              />
            </label>
            <div>
              <button
                type="submit"
                disabled={submittingFeedback}
                className="ckpa-btn ckpa-btn-primary"
              >
                {submittingFeedback ? "Đang gửi..." : "Gửi phản hồi"}
              </button>
            </div>
          </form>

          {!feedbackAccessDenied && (
            <>
              <section style={{ display: "grid", gap: 10 }}>
                <div style={{ fontWeight: 600, fontSize: 14 }}>
                  Hàng đợi phản hồi chờ rà soát ({candidates.length})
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
                            <span className="ckpa-chip">
                              {CANDIDATE_STATUS_LABEL[item.candidate_status] ??
                                item.candidate_status}
                            </span>
                          </div>
                          <span
                            className="ckpa-pill"
                            style={{ backgroundColor: rs.bg, color: rs.fg }}
                          >
                            {FEEDBACK_REASON_LABEL[item.reason] ?? item.reason}
                          </span>
                        </div>
                        <div style={{ fontSize: 13.5, color: "var(--text-primary)" }}>
                          {item.comment}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          Mã yêu cầu: <code className="mono">{item.task_id}</code> · Người báo:{" "}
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
                  Chủ đề chưa trả lời (từ 5 lượt trở lên)
                </div>
                {unansweredTopics.length === 0 ? (
                  <div
                    className="ckpa-card"
                    style={{ color: "var(--text-muted)", textAlign: "center", padding: 24 }}
                  >
                    Chưa có chủ đề nào đạt ngưỡng hiển thị ẩn danh (từ 5 lượt trở lên).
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
            </>
          )}
        </div>
      )}
    </div>
  );
}
