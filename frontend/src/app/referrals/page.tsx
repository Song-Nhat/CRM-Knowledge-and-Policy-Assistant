"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge, type StatusTone } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  ApiError,
  createLocalReferral,
  formatApiError,
  getStoredUserProfile,
  listFeedbackCandidates,
  listLocalReferrals,
  listUnansweredTopics,
  submitFeedback,
  subscribeAuthChange,
  updateLocalReferral,
  type UserProfile,
} from "../../lib/api";
import { detectSuspectedPii, formatVnDateTime, normalizeVi } from "../../lib/format";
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
type ReferralUpdateDraft = {
  status: "owner_responded" | "closed";
  owner_response: string;
  resolution_note: string;
};

const TAB_ORDER: TabKey[] = ["referrals", "feedback"];
const STATUS_FILTERS: StatusFilter[] = ["all", "referred", "owner_responded", "closed"];

const STATUS_PRIORITY: Record<ReferralStatus, number> = {
  referred: 0,
  owner_responded: 1,
  closed: 2,
};

const REFERRAL_STATUS_META: Record<
  ReferralStatus,
  {
    label: string;
    tone: StatusTone;
    priorityCue?: string;
    cueStyle?: { bg: string; fg: string; border: string };
    accentBorder?: string;
  }
> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    priorityCue: "Cần xử lý",
    cueStyle: {
      bg: "var(--warn-bg)",
      fg: "var(--warn-fg)",
      border: "var(--warn-border)",
    },
    accentBorder: "3px solid var(--warn-dot)",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    priorityCue: "Chờ xác nhận đóng",
    cueStyle: {
      bg: "var(--crit-bg)",
      fg: "var(--crit-fg)",
      border: "var(--crit-border)",
    },
    accentBorder: "3px solid var(--crit-dot)",
  },
  closed: {
    label: "Đã đóng",
    tone: "ok",
  },
};

const STATUS_FILTER_LABEL: Record<StatusFilter, string> = {
  all: "Tất cả",
  referred: "Chờ xử lý",
  owner_responded: "Chủ chính sách đã phản hồi",
  closed: "Đã đóng",
};

const FEEDBACK_REASON_META: Record<FeedbackReason, { label: string; tone: StatusTone }> = {
  missing_source: { label: "Thiếu nguồn căn cứ", tone: "warn" },
  outdated_rule: { label: "Quy định đã cũ", tone: "err" },
  wrong_scope: { label: "Sai phạm vi áp dụng", tone: "crit" },
  missing_exception: { label: "Thiếu trường hợp ngoại lệ", tone: "crit" },
  rejected: { label: "Không phù hợp / Từ chối", tone: "err" },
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

const REFERRAL_HANDLER_ROLES = new Set([
  "policy_owner",
  "referral_handler",
  "steward",
  "administrator",
]);

const FEEDBACK_QUEUE_ROLES = new Set(["steward", "policy_owner", "administrator"]);

function formatOwnerLabel(owner: string): string {
  return normalizeVi(OWNER_LABEL[owner] ?? owner);
}

function parseTimestampMs(iso?: string | null): number {
  if (!iso) return 0;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? 0 : ms;
}

export default function ReferralsTrackerPage() {
  const { showToast } = useToast();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>("referrals");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [referrals, setReferrals] = useState<ReferralItem[]>([]);
  const [candidates, setCandidates] = useState<FeedbackCandidateItem[]>([]);
  const [unansweredTopics, setUnansweredTopics] = useState<UnansweredTopicCount[]>([]);
  const [feedbackAccessDenied, setFeedbackAccessDenied] = useState(false);
  const [loading, setLoading] = useState(false);
  const [creatingReferral, setCreatingReferral] = useState(false);
  const [updatingReferralId, setUpdatingReferralId] = useState<string | null>(null);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [referralForm, setReferralForm] = useState(INITIAL_REFERRAL);
  const [referralDrafts, setReferralDrafts] = useState<Record<string, ReferralUpdateDraft>>({});
  const [feedbackForm, setFeedbackForm] = useState(INITIAL_FEEDBACK);

  const tabRefs = useRef<Record<TabKey, HTMLButtonElement | null>>({
    referrals: null,
    feedback: null,
  });
  const requestSeqRef = useRef(0);

  useEffect(() => {
    const syncProfile = () => {
      setProfile(getStoredUserProfile());
      setAuthReady(true);
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  const isReferralHandler = Boolean(
    profile?.roles.some((role) => REFERRAL_HANDLER_ROLES.has(role))
  );
  const canViewFeedbackQueue = Boolean(
    profile?.roles.some((role) => FEEDBACK_QUEUE_ROLES.has(role))
  );

  const loadTab = useCallback(
    async (tab: TabKey) => {
      const reqId = ++requestSeqRef.current;
      setError(null);
      if (tab === "feedback" && !canViewFeedbackQueue) {
        setFeedbackAccessDenied(true);
        setCandidates([]);
        setUnansweredTopics([]);
        setLoading(false);
        return;
      }

      setLoading(true);
      if (tab === "feedback") {
        setFeedbackAccessDenied(false);
      }
      try {
        if (tab === "referrals") {
          const items = await listLocalReferrals();
          if (reqId !== requestSeqRef.current) return;
          setReferrals(items);
        } else {
          const [fbItems, topicItems] = await Promise.all([
            listFeedbackCandidates(),
            listUnansweredTopics(),
          ]);
          if (reqId !== requestSeqRef.current) return;
          setCandidates(fbItems);
          setUnansweredTopics(topicItems.filter((t) => t.count >= 5));
          setFeedbackAccessDenied(false);
        }
      } catch (err) {
        if (reqId !== requestSeqRef.current) return;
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
        if (reqId === requestSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [canViewFeedbackQueue]
  );

  useEffect(() => {
    if (!authReady) return;
    void loadTab(activeTab);
  }, [authReady, activeTab, loadTab]);

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, currentTab: TabKey) {
    const currentIndex = TAB_ORDER.indexOf(currentTab);
    if (currentIndex === -1) return;

    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % TAB_ORDER.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + TAB_ORDER.length) % TAB_ORDER.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = TAB_ORDER.length - 1;
    }

    if (nextIndex !== null) {
      event.preventDefault();
      const nextTab = TAB_ORDER[nextIndex];
      setActiveTab(nextTab);
      tabRefs.current[nextTab]?.focus();
    }
  }

  function handleToggleCreateForm() {
    if (activeTab !== "referrals") {
      setActiveTab("referrals");
      setShowCreateForm(true);
      return;
    }
    setShowCreateForm((current) => !current);
  }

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
      setReferrals((current) => [referral, ...current.filter((item) => item.id !== referral.id)]);
      setReferralForm(INITIAL_REFERRAL);
      setShowCreateForm(false);
      const message = `Đã tạo phiếu chuyển xử lý ${referral.id}.`;
      setNotice(message);
      showToast({ message, tone: "success" });
    } catch (err) {
      const errMsg = formatApiError(err, "Không thể tạo phiếu chuyển xử lý.");
      setError(errMsg);
      showToast({ message: errMsg, tone: "error" });
    } finally {
      setCreatingReferral(false);
    }
  }

  function getReferralDraft(
    ref: ReferralItem,
    drafts: Record<string, ReferralUpdateDraft> = referralDrafts
  ): ReferralUpdateDraft {
    return (
      drafts[ref.id] ?? {
        status: ref.status === "owner_responded" ? "closed" : "owner_responded",
        owner_response: ref.owner_response ?? "",
        resolution_note: ref.resolution_note ?? "",
      }
    );
  }

  function setReferralDraft(ref: ReferralItem, patch: Partial<ReferralUpdateDraft>) {
    setReferralDrafts((current) => ({
      ...current,
      [ref.id]: {
        ...getReferralDraft(ref, current),
        ...patch,
      },
    }));
  }

  async function handleUpdateReferral(ref: ReferralItem) {
    if (updatingReferralId === ref.id) return;

    const draft = getReferralDraft(ref);
    const ownerResponse = draft.owner_response.trim();
    const resolutionNote = draft.resolution_note.trim();

    if (draft.status === "owner_responded" && ownerResponse.length < 3) {
      setError("Nội dung phản hồi của người xử lý phải có ít nhất 3 ký tự.");
      return;
    }

    setUpdatingReferralId(ref.id);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateLocalReferral(ref.id, {
        status: draft.status,
        owner_response: draft.status === "owner_responded" ? ownerResponse : undefined,
        resolution_note: draft.status === "closed" && resolutionNote ? resolutionNote : undefined,
      });
      setReferrals((current) =>
        current.map((item) => (item.id === ref.id ? updated : item))
      );
      setReferralDrafts((current) => {
        const next = { ...current };
        delete next[ref.id];
        return next;
      });
      const message = `Đã cập nhật trạng thái phiếu ${updated.id}.`;
      setNotice(message);
      showToast({ message, tone: "success" });
    } catch (err) {
      const errMsg = formatApiError(err, "Không thể cập nhật phiếu chuyển xử lý.");
      setError(errMsg);
      showToast({ message: errMsg, tone: "error" });
    } finally {
      setUpdatingReferralId(null);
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
      const message =
        "Đã gửi phản hồi vào hàng đợi rà soát; hệ thống không tự động thay đổi quy định.";
      setNotice(message);
      showToast({ message, tone: "success" });
      if (!feedbackAccessDenied) {
        await loadTab("feedback");
      }
    } catch (err) {
      const errMsg = formatApiError(err, "Không thể gửi phản hồi.");
      setError(errMsg);
      showToast({ message: errMsg, tone: "error" });
    } finally {
      setSubmittingFeedback(false);
    }
  }

  const statusCounts = useMemo(() => {
    const counts: Record<StatusFilter, number> = {
      all: referrals.length,
      referred: 0,
      owner_responded: 0,
      closed: 0,
    };
    for (const item of referrals) {
      if (item.status in counts) {
        counts[item.status] += 1;
      }
    }
    return counts;
  }, [referrals]);

  const sortedReferrals = useMemo(() => {
    return [...referrals].sort((a, b) => {
      const priorityDiff = (STATUS_PRIORITY[a.status] ?? 99) - (STATUS_PRIORITY[b.status] ?? 99);
      if (priorityDiff !== 0) return priorityDiff;
      return parseTimestampMs(b.created_at) - parseTimestampMs(a.created_at);
    });
  }, [referrals]);

  const filteredReferrals = useMemo(
    () =>
      statusFilter === "all"
        ? sortedReferrals
        : sortedReferrals.filter((item) => item.status === statusFilter),
    [sortedReferrals, statusFilter]
  );

  const isFormExpanded = activeTab === "referrals" && showCreateForm;

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <header
        className="ckpa-card"
        style={{
          display: "grid",
          gap: 14,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div style={{ display: "grid", gap: 4 }}>
            <h1
              style={{
                margin: 0,
                fontSize: 20,
                fontWeight: 700,
                color: "var(--brand-primary)",
                letterSpacing: "-0.015em",
                lineHeight: 1.3,
              }}
            >
              Chuyển xử lý &amp; Phản hồi
            </h1>
            <p style={{ margin: 0, fontSize: 13, color: "var(--text-muted)" }}>
              Ưu tiên phiếu cần xử lý trước (Chờ xử lý → Chủ chính sách đã phản hồi → Đã đóng) và
              tiếp nhận góp ý cải thiện tài liệu nội bộ.
            </p>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={handleToggleCreateForm}
              aria-expanded={isFormExpanded}
              aria-controls="create-referral-form"
              className={`ckpa-btn ${isFormExpanded ? "ckpa-btn-secondary" : "ckpa-btn-primary"}`}
            >
              {isFormExpanded ? "Đóng biểu mẫu" : "Tạo phiếu mới"}
            </button>
            <button
              type="button"
              onClick={() => void loadTab(activeTab)}
              disabled={loading}
              className="ckpa-btn ckpa-btn-secondary"
            >
              {loading ? "Đang tải..." : "Tải lại"}
            </button>
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
          <div
            className="ckpa-tabs"
            role="tablist"
            aria-label="Danh mục chuyển xử lý và phản hồi"
          >
            <button
              ref={(el) => {
                tabRefs.current.referrals = el;
              }}
              id="tab-referrals"
              type="button"
              role="tab"
              aria-selected={activeTab === "referrals"}
              aria-controls="panel-referrals"
              tabIndex={activeTab === "referrals" ? 0 : -1}
              className={`ckpa-tab${activeTab === "referrals" ? " is-active" : ""}`}
              onClick={() => setActiveTab("referrals")}
              onKeyDown={(event) => handleTabKeyDown(event, "referrals")}
            >
              Phiếu chuyển xử lý ({referrals.length})
            </button>
            <button
              ref={(el) => {
                tabRefs.current.feedback = el;
              }}
              id="tab-feedback"
              type="button"
              role="tab"
              aria-selected={activeTab === "feedback"}
              aria-controls="panel-feedback"
              tabIndex={activeTab === "feedback" ? 0 : -1}
              className={`ckpa-tab${activeTab === "feedback" ? " is-active" : ""}`}
              onClick={() => setActiveTab("feedback")}
              onKeyDown={(event) => handleTabKeyDown(event, "feedback")}
            >
              Hàng đợi phản hồi &amp; Chủ đề chưa trả lời
            </button>
          </div>
        </div>
      </header>

      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--err-bg)",
            borderColor: "var(--err-border)",
            color: "var(--err-fg)",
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
        <div
          id="panel-referrals"
          role="tabpanel"
          aria-labelledby="tab-referrals"
          style={{ display: "grid", gap: 12 }}
        >
          {showCreateForm && (
            <form
              id="create-referral-form"
              onSubmit={handleCreateReferral}
              className="ckpa-card"
              style={{
                display: "grid",
                gap: 12,
                borderColor: "var(--brand-accent)",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 8,
                }}
              >
                <h2 style={{ margin: 0, fontWeight: 600, fontSize: 15, color: "var(--brand-primary)" }}>
                  Tạo phiếu chuyển xử lý
                </h2>
                <button
                  type="button"
                  onClick={() => setShowCreateForm(false)}
                  className="ckpa-btn ckpa-btn-ghost ckpa-btn-sm"
                >
                  Hủy
                </button>
              </div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: 10,
                }}
              >
                <label style={{ display: "grid", gap: 4, fontSize: 12.5 }}>
                  <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                    Mã yêu cầu
                  </span>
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
                  <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                    Người xử lý
                  </span>
                  <input
                    className="ckpa-input"
                    placeholder="Ví dụ: Chủ sở hữu chính sách hoặc email phụ trách"
                    required
                    maxLength={128}
                    value={referralForm.target_owner}
                    onChange={(event) =>
                      setReferralForm((current) => ({
                        ...current,
                        target_owner: event.target.value,
                      }))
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
              {(() => {
                const piiHits = referralForm.question_summary.trim()
                  ? detectSuspectedPii(referralForm.question_summary)
                  : [];
                if (piiHits.length === 0) return null;
                return (
                  <div
                    role="alert"
                    data-testid="referral-create-pii-warning"
                    style={{
                      padding: "8px 10px",
                      borderRadius: "var(--radius-sm)",
                      background: "var(--warn-bg)",
                      border: "1px solid var(--warn-border)",
                      color: "var(--warn-fg)",
                      fontSize: 12.5,
                    }}
                  >
                    <strong>Cảnh báo bảo mật dữ liệu (SEC 02):</strong> Phát hiện thông tin nhạy
                    cảm ({piiHits.join(", ")}). Vui lòng ẩn danh trước khi gửi phiếu.
                  </div>
                );
              })()}
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <button
                  type="submit"
                  disabled={creatingReferral}
                  className="ckpa-btn ckpa-btn-primary"
                >
                  {creatingReferral ? "Đang gửi..." : "Tạo phiếu"}
                </button>
              </div>
            </form>
          )}

          <div
            role="group"
            aria-label="Lọc phiếu theo trạng thái"
            style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}
          >
            {STATUS_FILTERS.map((status) => {
              const active = statusFilter === status;
              return (
                <button
                  key={status}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setStatusFilter(status)}
                  className="ckpa-chip"
                  style={{
                    cursor: "pointer",
                    backgroundColor: active ? "var(--brand-accent-soft)" : "var(--bg-subtle)",
                    color: active ? "var(--brand-accent)" : "var(--text-secondary)",
                    borderColor: active ? "var(--brand-accent)" : "var(--border-subtle)",
                    fontWeight: active ? 600 : 500,
                  }}
                >
                  <span>{STATUS_FILTER_LABEL[status]}</span>
                  <span className="mono">({statusCounts[status]})</span>
                </button>
              );
            })}
          </div>

          {loading && referrals.length === 0 ? (
            <div style={{ display: "grid", gap: 10 }}>
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
              <SkeletonCard lines={2} label="Đang tải danh sách phiếu chuyển xử lý" />
            </div>
          ) : filteredReferrals.length === 0 ? (
            statusFilter !== "all" && referrals.length > 0 ? (
              <EmptyState
                icon="search"
                title={`Không có phiếu ở trạng thái "${STATUS_FILTER_LABEL[statusFilter]}"`}
                description="Chọn lại bộ lọc Tất cả để xem toàn bộ danh sách phiếu chuyển xử lý hiện có."
                actionLabel="Xem tất cả phiếu"
                onAction={() => setStatusFilter("all")}
              />
            ) : (
              <EmptyState
                icon="inbox"
                title="Chưa có phiếu chuyển xử lý nào"
                description="Khi gặp tình huống ngoài phạm vi tài liệu hoặc cần duyệt ngoại lệ, hãy tạo phiếu để chuyển trực tiếp tới chủ sở hữu chính sách."
                actionLabel="Tạo phiếu mới"
                onAction={() => setShowCreateForm(true)}
              />
            )
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              {filteredReferrals.map((ref) => {
                const statusMeta = REFERRAL_STATUS_META[ref.status] ?? {
                  label: ref.status,
                  tone: "neutral" as StatusTone,
                };
                const isUpdating = updatingReferralId === ref.id;
                return (
                  <article
                    key={ref.id}
                    className="ckpa-card"
                    aria-busy={isUpdating || undefined}
                    style={{
                      display: "grid",
                      gap: 8,
                      padding: "14px 16px",
                      borderLeft: statusMeta.accentBorder,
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
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <code className="mono" style={{ fontWeight: 600 }}>
                          {ref.id}
                        </code>
                        <span className="ckpa-chip">
                          {POLICY_FAMILY_LABEL[ref.policy_family] ?? ref.policy_family}
                        </span>
                        {statusMeta.priorityCue && statusMeta.cueStyle && (
                          <span
                            className="ckpa-pill"
                            style={{
                              backgroundColor: statusMeta.cueStyle.bg,
                              color: statusMeta.cueStyle.fg,
                              border: `1px solid ${statusMeta.cueStyle.border}`,
                              fontSize: 11.5,
                            }}
                          >
                            {statusMeta.priorityCue}
                          </span>
                        )}
                      </div>
                      <StatusBadge tone={statusMeta.tone} label={statusMeta.label} />
                    </div>

                    <div style={{ fontSize: 13.5, color: "var(--text-primary)", lineHeight: 1.5 }}>
                      {normalizeVi(ref.question_summary)}
                    </div>

                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: "4px 12px",
                        fontSize: 12,
                        color: "var(--text-muted)",
                      }}
                    >
                      <span>
                        Người xử lý: <strong>{formatOwnerLabel(ref.target_owner)}</strong>
                      </span>
                      {ref.owner_role && ref.owner_role !== ref.target_owner && (
                        <span>
                          Vai trò phụ trách: <strong>{formatOwnerLabel(ref.owner_role)}</strong>
                        </span>
                      )}
                      <span>
                        Mã yêu cầu: <code className="mono">{ref.task_id}</code>
                      </span>
                      <span>Tạo lúc: {formatVnDateTime(ref.created_at)}</span>
                    </div>

                    {ref.hold_reason && (
                      <div style={{ fontSize: 12.5, color: "var(--warn-fg)" }}>
                        Lý do tạm dừng: {normalizeVi(ref.hold_reason)}
                      </div>
                    )}

                    {ref.owner_response && (
                      <div
                        style={{
                          fontSize: 12.5,
                          color: "var(--text-secondary)",
                          backgroundColor: "var(--bg-subtle)",
                          borderRadius: "var(--radius-sm)",
                          padding: "8px 10px",
                          display: "grid",
                          gap: 4,
                        }}
                      >
                        <div>Phản hồi xử lý: {normalizeVi(ref.owner_response)}</div>
                        {(ref.responded_by || ref.owner_responded_at) && (
                          <div
                            data-testid={`referral-responded-audit-${ref.id}`}
                            className="mono"
                            style={{ fontSize: 11.5, color: "var(--text-muted)" }}
                          >
                            {ref.responded_by ? `Người phản hồi: ${ref.responded_by}` : ""}
                            {ref.responded_by && ref.owner_responded_at ? " · " : ""}
                            {ref.owner_responded_at
                              ? `Lúc: ${formatVnDateTime(ref.owner_responded_at)}`
                              : ""}
                          </div>
                        )}
                      </div>
                    )}
                    {(ref.resolution_note || ref.closed_by || ref.closed_at) && (
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)", display: "grid", gap: 2 }}>
                        {ref.resolution_note && (
                          <div>Ghi chú đóng phiếu: {normalizeVi(ref.resolution_note)}</div>
                        )}
                        {(ref.closed_by || ref.closed_at) && (
                          <div
                            data-testid={`referral-closed-audit-${ref.id}`}
                            className="mono"
                            style={{ fontSize: 11.5, color: "var(--text-muted)" }}
                          >
                            {ref.closed_by ? `Người đóng phiếu: ${ref.closed_by}` : ""}
                            {ref.closed_by && ref.closed_at ? " · " : ""}
                            {ref.closed_at ? `Đóng lúc: ${formatVnDateTime(ref.closed_at)}` : ""}
                          </div>
                        )}
                      </div>
                    )}

                    {ref.status !== "closed" &&
                      isReferralHandler &&
                      profile &&
                      ref.requester_id !== profile.user_id &&
                      (() => {
                        const draft = getReferralDraft(ref);
                        const draftText =
                          draft.status === "owner_responded"
                            ? draft.owner_response
                            : draft.resolution_note;
                        const draftPiiHits = draftText.trim()
                          ? detectSuspectedPii(draftText)
                          : [];
                        return (
                          <div style={{ display: "grid", gap: 6, marginTop: 4, paddingTop: 10, borderTop: "1px solid var(--border-subtle)" }}>
                            <div
                              style={{
                                display: "flex",
                                gap: 8,
                                flexWrap: "wrap",
                                alignItems: "center",
                              }}
                            >
                              <select
                                className="ckpa-input"
                                aria-label={`Trạng thái mới cho ${ref.id}`}
                                value={draft.status}
                                disabled={isUpdating}
                                onChange={(event) =>
                                  setReferralDraft(ref, {
                                    status: event.target.value as "owner_responded" | "closed",
                                  })
                                }
                                style={{ width: "auto", minWidth: 160 }}
                              >
                                {ref.status === "referred" && (
                                  <option value="owner_responded">Chủ chính sách đã phản hồi</option>
                                )}
                                {ref.status === "owner_responded" && (
                                  <option value="closed">Đã đóng</option>
                                )}
                              </select>

                              {draft.status === "owner_responded" ? (
                                <input
                                  type="text"
                                  className="ckpa-input"
                                  aria-label={`Phản hồi xử lý cho ${ref.id}`}
                                  placeholder="Phản hồi của người xử lý (tối thiểu 3 ký tự)..."
                                  value={draft.owner_response}
                                  disabled={isUpdating}
                                  onChange={(event) =>
                                    setReferralDraft(ref, { owner_response: event.target.value })
                                  }
                                  style={{ flex: "1 1 220px" }}
                                />
                              ) : (
                                <input
                                  type="text"
                                  className="ckpa-input"
                                  aria-label={`Ghi chú đóng phiếu cho ${ref.id}`}
                                  placeholder="Ghi chú đóng phiếu (tùy chọn)..."
                                  value={draft.resolution_note}
                                  disabled={isUpdating}
                                  onChange={(event) =>
                                    setReferralDraft(ref, { resolution_note: event.target.value })
                                  }
                                  style={{ flex: "1 1 220px" }}
                                />
                              )}

                              <button
                                type="button"
                                disabled={isUpdating}
                                onClick={() => void handleUpdateReferral(ref)}
                                className="ckpa-btn ckpa-btn-secondary"
                              >
                                {isUpdating ? "Đang lưu..." : "Cập nhật"}
                              </button>
                            </div>
                            {draftPiiHits.length > 0 && (
                              <div
                                role="alert"
                                data-testid={`referral-update-pii-warning-${ref.id}`}
                                style={{
                                  padding: "6px 10px",
                                  borderRadius: "var(--radius-sm)",
                                  background: "var(--warn-bg)",
                                  border: "1px solid var(--warn-border)",
                                  color: "var(--warn-fg)",
                                  fontSize: 12,
                                }}
                              >
                                <strong>Cảnh báo SEC 02:</strong> Phát hiện thông tin nhạy cảm (
                                {draftPiiHits.join(", ")}). Vui lòng ẩn danh trước khi lưu phản hồi.
                              </div>
                            )}
                          </div>
                        );
                      })()}
                  </article>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div
          id="panel-feedback"
          role="tabpanel"
          aria-labelledby="tab-feedback"
          style={{ display: "grid", gap: 16 }}
        >
          <form
            onSubmit={handleSubmitFeedback}
            className="ckpa-card"
            style={{ display: "grid", gap: 12 }}
          >
            <h2 style={{ margin: 0, fontWeight: 600, fontSize: 15, color: "var(--brand-primary)" }}>
              Gửi phản hồi mới
            </h2>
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
                  {Object.entries(FEEDBACK_REASON_META).map(([reason, meta]) => (
                    <option key={reason} value={reason}>
                      {meta.label}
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
            {(() => {
              const fbPiiHits = detectSuspectedPii(
                `${feedbackForm.comment} ${feedbackForm.unanswered_topic}`
              );
              if (fbPiiHits.length === 0) return null;
              return (
                <div
                  role="alert"
                  data-testid="feedback-create-pii-warning"
                  style={{
                    padding: "8px 10px",
                    borderRadius: "var(--radius-sm)",
                    background: "var(--warn-bg)",
                    border: "1px solid var(--warn-border)",
                    color: "var(--warn-fg)",
                    fontSize: 12.5,
                  }}
                >
                  <strong>Cảnh báo bảo mật dữ liệu (SEC 02):</strong> Phát hiện thông tin nhạy cảm
                  ({fbPiiHits.join(", ")}). Vui lòng ẩn danh trước khi gửi phản hồi.
                </div>
              );
            })()}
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

          {feedbackAccessDenied && (
            <section
              role="note"
              data-testid="feedback-queue-restricted-note"
              className="ckpa-card"
              style={{
                background: "var(--bg-subtle)",
                color: "var(--text-secondary)",
                fontSize: 13,
                padding: "12px 16px",
              }}
            >
              Bạn vẫn có thể gửi phản hồi ở biểu mẫu phía trên. Danh sách hàng đợi rà soát nội bộ
              chỉ hiển thị với Quản trị viên, Quản trị tri thức (Steward) hoặc Chủ sở hữu chính sách.
            </section>
          )}

          {!feedbackAccessDenied && (
            <>
              <section style={{ display: "grid", gap: 10 }}>
                <h2 style={{ margin: 0, fontWeight: 600, fontSize: 15, color: "var(--brand-primary)" }}>
                  Hàng đợi phản hồi chờ rà soát ({candidates.length})
                </h2>
                {loading && candidates.length === 0 ? (
                  <div style={{ display: "grid", gap: 10 }}>
                    <SkeletonCard lines={3} label="Đang tải hàng đợi phản hồi" />
                    <SkeletonCard lines={2} label="Đang tải hàng đợi phản hồi" />
                  </div>
                ) : candidates.length === 0 ? (
                  <EmptyState
                    icon="document"
                    title="Chưa có phản hồi chờ rà soát"
                    description="Các góp ý về thiếu nguồn căn cứ, quy định đã cũ hoặc trường hợp ngoại lệ sẽ hiển thị tại đây để bộ phận quản trị tri thức kiểm tra."
                  />
                ) : (
                  candidates.map((item) => {
                    const reasonMeta = FEEDBACK_REASON_META[item.reason] ?? {
                      label: item.reason,
                      tone: "neutral" as StatusTone,
                    };
                    return (
                      <article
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
                          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                            <code className="mono" style={{ fontWeight: 600 }}>
                              {item.id}
                            </code>
                            <span className="ckpa-chip">
                              {CANDIDATE_STATUS_LABEL[item.candidate_status] ??
                                item.candidate_status}
                            </span>
                          </div>
                          <StatusBadge tone={reasonMeta.tone} label={reasonMeta.label} />
                        </div>
                        <div style={{ fontSize: 13.5, color: "var(--text-primary)" }}>
                          {normalizeVi(item.comment)}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          Mã yêu cầu: <code className="mono">{item.task_id}</code> · Người báo:{" "}
                          <strong>{item.reporter_id}</strong> · Gửi lúc:{" "}
                          {formatVnDateTime(item.created_at)}
                          {item.unanswered_topic
                            ? ` · Chủ đề: ${normalizeVi(item.unanswered_topic)}`
                            : ""}
                        </div>
                      </article>
                    );
                  })
                )}
              </section>

              <section style={{ display: "grid", gap: 10 }}>
                <h2 style={{ margin: 0, fontWeight: 600, fontSize: 15, color: "var(--brand-primary)" }}>
                  Chủ đề chưa trả lời (từ 5 lượt trở lên)
                </h2>
                {loading && unansweredTopics.length === 0 ? (
                  <SkeletonCard lines={2} label="Đang tải chủ đề chưa trả lời" />
                ) : unansweredTopics.length === 0 ? (
                  <EmptyState
                    icon="clock"
                    title="Chưa có chủ đề đạt ngưỡng hiển thị ẩn danh"
                    description="Hệ thống chỉ tổng hợp và hiển thị các chủ đề chưa có hướng dẫn khi ghi nhận từ 5 lượt phản hồi trở lên."
                  />
                ) : (
                  <div
                    className="ckpa-card"
                    style={{ display: "grid", gap: 8, padding: "12px 16px" }}
                  >
                    {unansweredTopics.map((topic, index) => (
                      <div
                        key={topic.topic}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 12,
                          padding: "6px 0",
                          borderBottom:
                            index < unansweredTopics.length - 1
                              ? "1px solid var(--border-subtle)"
                              : "none",
                        }}
                      >
                        <span style={{ fontSize: 13.5 }}>{normalizeVi(topic.topic)}</span>
                        <StatusBadge tone="warn" dot={false} label={`${topic.count} lượt`} />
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
