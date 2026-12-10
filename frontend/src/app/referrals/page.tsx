"use client";

/**
 * Referrals & Feedback Workspace (/referrals) — Local Referral 3-state queue (KNW 05),
 * Feedback submission (KNW 07), and privileged Feedback Candidates / Unanswered Topics (Astryx).
 */

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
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
    priorityTone?: StatusTone;
  }
> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    priorityCue: "Cần xử lý",
    priorityTone: "warn",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    priorityCue: "Chờ xác nhận đóng",
    priorityTone: "crit",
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

const POLICY_FAMILY_OPTIONS = POLICY_FAMILIES.map((family) => ({
  value: family,
  label: POLICY_FAMILY_LABEL[family],
}));

const FEEDBACK_REASON_OPTIONS = Object.entries(FEEDBACK_REASON_META).map(([reason, meta]) => ({
  value: reason,
  label: meta.label,
}));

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

  function handleToggleCreateForm() {
    if (activeTab !== "referrals") {
      setActiveTab("referrals");
      setShowCreateForm(true);
      return;
    }
    setShowCreateForm((current) => !current);
  }

  async function handleCreateReferral(event: FormEvent<HTMLElement>) {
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

  async function handleSubmitFeedback(event: FormEvent<HTMLElement>) {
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
  const referralCreatePiiHits = referralForm.question_summary.trim()
    ? detectSuspectedPii(referralForm.question_summary)
    : [];
  const feedbackCreatePiiHits = detectSuspectedPii(
    `${feedbackForm.comment} ${feedbackForm.unanswered_topic}`
  );

  return (
    <VStack gap={4}>
      <Card padding={4}>
        <VStack gap={4}>
          <HStack as="header" justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={1}>Chuyển xử lý &amp; Phản hồi</Heading>
              <Text as="p" type="supporting" color="secondary">
                Ưu tiên phiếu cần xử lý trước (Chờ xử lý → Chủ chính sách đã phản hồi → Đã đóng) và
                tiếp nhận góp ý cải thiện tài liệu nội bộ.
              </Text>
            </VStack>

            <HStack align="center" wrap="wrap" gap={2}>
              <Button
                label={isFormExpanded ? "Đóng biểu mẫu" : "Tạo phiếu mới"}
                variant={isFormExpanded ? "secondary" : "primary"}
                onClick={handleToggleCreateForm}
                aria-expanded={isFormExpanded}
                aria-controls="create-referral-form"
              />
              <Button
                label={loading ? "Đang tải..." : "Tải lại"}
                variant="secondary"
                isDisabled={loading}
                isLoading={loading}
                onClick={() => void loadTab(activeTab)}
              />
            </HStack>
          </HStack>

          <TabList
            value={activeTab}
            onChange={(val) => setActiveTab(val as TabKey)}
            role="tablist"
            aria-label="Danh mục chuyển xử lý và phản hồi"
            hasDivider
          >
            <Tab
              value="referrals"
              panelId="panel-referrals"
              label={`Phiếu chuyển xử lý (${referrals.length})`}
            />
            <Tab
              value="feedback"
              panelId="panel-feedback"
              label="Hàng đợi phản hồi & Chủ đề chưa trả lời"
            />
          </TabList>
        </VStack>
      </Card>

      {error && (
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Không thể thực hiện"
          description={error}
        />
      )}

      {notice && (
        <Banner
          status="success"
          collapsible={false}
          role="status"
          title={notice}
        />
      )}

      {activeTab === "referrals" ? (
        <VStack id="panel-referrals" role="tabpanel" gap={3}>
          {showCreateForm && (
            <Card padding={4} elevation="low">
              <VStack
                id="create-referral-form"
                as="form"
                gap={3}
                onSubmit={handleCreateReferral}
              >
                <HStack justify="between" align="center" gap={2}>
                  <Heading level={2}>Tạo phiếu chuyển xử lý</Heading>
                  <Button
                    label="Hủy"
                    variant="ghost"
                    size="sm"
                    onClick={() => setShowCreateForm(false)}
                  />
                </HStack>

                <Grid columns={{ minWidth: 190 }} gap={3}>
                  <TextInput
                    label="Mã yêu cầu"
                    placeholder="Ví dụ: TASK-2026-001"
                    isRequired
                    value={referralForm.task_id}
                    onChange={(val) =>
                      setReferralForm((current) => ({ ...current, task_id: val.slice(0, 64) }))
                    }
                  />
                  <TextInput
                    label="Người xử lý"
                    placeholder="Ví dụ: Chủ sở hữu chính sách hoặc email phụ trách"
                    isRequired
                    value={referralForm.target_owner}
                    onChange={(val) =>
                      setReferralForm((current) => ({
                        ...current,
                        target_owner: val.slice(0, 128),
                      }))
                    }
                  />
                  <Selector
                    label="Nhóm chính sách"
                    options={POLICY_FAMILY_OPTIONS}
                    value={referralForm.policy_family}
                    onChange={(val) => {
                      if (val) {
                        setReferralForm((current) => ({
                          ...current,
                          policy_family: val as PolicyFamily,
                        }));
                      }
                    }}
                  />
                </Grid>

                <TextArea
                  label="Tóm tắt câu hỏi"
                  placeholder="Mô tả ngắn gọn tình huống cần hỗ trợ (không nhập thông tin cá nhân khách hàng)"
                  isRequired
                  maxLength={2000}
                  rows={3}
                  value={referralForm.question_summary}
                  onChange={(val) =>
                    setReferralForm((current) => ({ ...current, question_summary: val }))
                  }
                />

                {referralCreatePiiHits.length > 0 && (
                  <Banner
                    status="warning"
                    collapsible={false}
                    role="alert"
                    data-testid="referral-create-pii-warning"
                    title={`Cảnh báo bảo mật dữ liệu (SEC 02): phát hiện ${referralCreatePiiHits.join(", ")}`}
                    description="Vui lòng ẩn danh thông tin nhạy cảm trước khi gửi phiếu."
                  />
                )}

                <HStack gap={2} align="center">
                  <Button
                    type="submit"
                    label={creatingReferral ? "Đang gửi..." : "Tạo phiếu"}
                    variant="primary"
                    isLoading={creatingReferral}
                    isDisabled={creatingReferral}
                  />
                </HStack>
              </VStack>
            </Card>
          )}

          <HStack
            role="group"
            aria-label="Lọc phiếu theo trạng thái"
            wrap="wrap"
            gap={2}
            align="center"
          >
            {STATUS_FILTERS.map((status) => (
              <ToggleButton
                key={status}
                size="sm"
                label={`${STATUS_FILTER_LABEL[status]} (${statusCounts[status]})`}
                isPressed={statusFilter === status}
                onPressedChange={() => setStatusFilter(status)}
              />
            ))}
          </HStack>

          {loading && referrals.length === 0 ? (
            <VStack gap={3}>
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
              <SkeletonCard lines={2} label="Đang tải danh sách phiếu chuyển xử lý" />
            </VStack>
          ) : filteredReferrals.length === 0 ? (
            <Card padding={6}>
              {statusFilter !== "all" && referrals.length > 0 ? (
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
              )}
            </Card>
          ) : (
            <VStack gap={3}>
              {filteredReferrals.map((ref) => {
                const statusMeta = REFERRAL_STATUS_META[ref.status] ?? {
                  label: ref.status,
                  tone: "neutral" as StatusTone,
                };
                const isUpdating = updatingReferralId === ref.id;
                const canUpdateThis =
                  ref.status !== "closed" &&
                  isReferralHandler &&
                  Boolean(profile) &&
                  ref.requester_id !== profile?.user_id;
                const draft = canUpdateThis ? getReferralDraft(ref) : null;
                const draftText = draft
                  ? draft.status === "owner_responded"
                    ? draft.owner_response
                    : draft.resolution_note
                  : "";
                const draftPiiHits = draftText.trim() ? detectSuspectedPii(draftText) : [];
                const nextStatusOptions =
                  ref.status === "referred"
                    ? [{ value: "owner_responded", label: "Chủ chính sách đã phản hồi" }]
                    : [{ value: "closed", label: "Đã đóng" }];

                return (
                  <Card key={ref.id} padding={4} aria-busy={isUpdating || undefined}>
                    <VStack as="article" gap={2}>
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <HStack align="center" wrap="wrap" gap={2}>
                          <Code>{ref.id}</Code>
                          <Token
                            label={POLICY_FAMILY_LABEL[ref.policy_family] ?? ref.policy_family}
                            size="sm"
                          />
                          {statusMeta.priorityCue && statusMeta.priorityTone && (
                            <StatusBadge
                              tone={statusMeta.priorityTone}
                              label={statusMeta.priorityCue}
                              dot={false}
                            />
                          )}
                        </HStack>
                        <StatusBadge tone={statusMeta.tone} label={statusMeta.label} />
                      </HStack>

                      <Text as="p">{normalizeVi(ref.question_summary)}</Text>

                      <HStack align="center" wrap="wrap" gap={3}>
                        <Text type="supporting" color="secondary">
                          Người xử lý:{" "}
                          <Text weight="semibold" color="primary">
                            {formatOwnerLabel(ref.target_owner)}
                          </Text>
                        </Text>
                        {ref.owner_role && ref.owner_role !== ref.target_owner && (
                          <Text type="supporting" color="secondary">
                            Vai trò phụ trách:{" "}
                            <Text weight="semibold" color="primary">
                              {formatOwnerLabel(ref.owner_role)}
                            </Text>
                          </Text>
                        )}
                        <HStack align="center" gap={1}>
                          <Text type="supporting" color="secondary">
                            Mã yêu cầu:
                          </Text>
                          <Code color="secondary">{ref.task_id}</Code>
                        </HStack>
                        <Text type="supporting" color="secondary">
                          Tạo lúc: {formatVnDateTime(ref.created_at)}
                        </Text>
                      </HStack>

                      {ref.hold_reason && (
                        <Banner
                          status="warning"
                          collapsible={false}
                          title="Lý do tạm dừng"
                          description={normalizeVi(ref.hold_reason)}
                        />
                      )}

                      {ref.owner_response && (
                        <Card variant="muted" padding={3}>
                          <VStack gap={1}>
                            <Text as="p" type="supporting">
                              Phản hồi xử lý: {normalizeVi(ref.owner_response)}
                            </Text>
                            {(ref.responded_by || ref.owner_responded_at) && (
                              <Code
                                color="secondary"
                                data-testid={`referral-responded-audit-${ref.id}`}
                              >
                                {ref.responded_by ? `Người phản hồi: ${ref.responded_by}` : ""}
                                {ref.responded_by && ref.owner_responded_at ? " · " : ""}
                                {ref.owner_responded_at
                                  ? `Lúc: ${formatVnDateTime(ref.owner_responded_at)}`
                                  : ""}
                              </Code>
                            )}
                          </VStack>
                        </Card>
                      )}

                      {(ref.resolution_note || ref.closed_by || ref.closed_at) && (
                        <VStack gap={1}>
                          {ref.resolution_note && (
                            <Text as="p" type="supporting" color="secondary">
                              Ghi chú đóng phiếu: {normalizeVi(ref.resolution_note)}
                            </Text>
                          )}
                          {(ref.closed_by || ref.closed_at) && (
                            <Code
                              color="secondary"
                              data-testid={`referral-closed-audit-${ref.id}`}
                            >
                              {ref.closed_by ? `Người đóng phiếu: ${ref.closed_by}` : ""}
                              {ref.closed_by && ref.closed_at ? " · " : ""}
                              {ref.closed_at ? `Đóng lúc: ${formatVnDateTime(ref.closed_at)}` : ""}
                            </Code>
                          )}
                        </VStack>
                      )}

                      {canUpdateThis && draft && (
                        <VStack gap={2}>
                          <Divider />
                          <HStack gap={2} wrap="wrap" align="end">
                            <Selector
                              label={`Trạng thái mới cho ${ref.id}`}
                              isLabelHidden
                              size="sm"
                              options={nextStatusOptions}
                              value={draft.status}
                              isDisabled={isUpdating}
                              onChange={(val) => {
                                if (val === "owner_responded" || val === "closed") {
                                  setReferralDraft(ref, { status: val });
                                }
                              }}
                            />

                            {draft.status === "owner_responded" ? (
                              <TextInput
                                label={`Phản hồi xử lý cho ${ref.id}`}
                                isLabelHidden
                                size="sm"
                                placeholder="Phản hồi của người xử lý (tối thiểu 3 ký tự)..."
                                value={draft.owner_response}
                                isDisabled={isUpdating}
                                onChange={(val) => setReferralDraft(ref, { owner_response: val })}
                                containerStyle={{ flex: "1 1 auto" }}
                              />
                            ) : (
                              <TextInput
                                label={`Ghi chú đóng phiếu cho ${ref.id}`}
                                isLabelHidden
                                size="sm"
                                placeholder="Ghi chú đóng phiếu (tùy chọn)..."
                                value={draft.resolution_note}
                                isDisabled={isUpdating}
                                onChange={(val) => setReferralDraft(ref, { resolution_note: val })}
                                containerStyle={{ flex: "1 1 auto" }}
                              />
                            )}

                            <Button
                              label={isUpdating ? "Đang lưu..." : "Cập nhật"}
                              variant="secondary"
                              size="sm"
                              isLoading={isUpdating}
                              isDisabled={isUpdating}
                              onClick={() => void handleUpdateReferral(ref)}
                            />
                          </HStack>

                          {draftPiiHits.length > 0 && (
                            <Banner
                              status="warning"
                              collapsible={false}
                              role="alert"
                              data-testid={`referral-update-pii-warning-${ref.id}`}
                              title={`Cảnh báo SEC 02: phát hiện ${draftPiiHits.join(", ")}`}
                              description="Vui lòng ẩn danh thông tin nhạy cảm trước khi lưu phản hồi."
                            />
                          )}
                        </VStack>
                      )}
                    </VStack>
                  </Card>
                );
              })}
            </VStack>
          )}
        </VStack>
      ) : (
        <VStack id="panel-feedback" role="tabpanel" gap={4}>
          <Card padding={4}>
            <VStack as="form" gap={3} onSubmit={handleSubmitFeedback}>
              <Heading level={2}>Gửi phản hồi mới</Heading>

              <Grid columns={{ minWidth: 190 }} gap={3}>
                <TextInput
                  label="Mã yêu cầu"
                  placeholder="Ví dụ: TASK-2026-001"
                  isRequired
                  value={feedbackForm.task_id}
                  onChange={(val) =>
                    setFeedbackForm((current) => ({ ...current, task_id: val.slice(0, 64) }))
                  }
                />
                <Selector
                  label="Phân loại phản hồi"
                  options={FEEDBACK_REASON_OPTIONS}
                  value={feedbackForm.reason}
                  onChange={(val) => {
                    if (val) {
                      setFeedbackForm((current) => ({
                        ...current,
                        reason: val as FeedbackReason,
                      }));
                    }
                  }}
                />
              </Grid>

              <TextArea
                label="Nội dung phản hồi"
                placeholder="Mô tả điểm cần bổ sung hoặc điều chỉnh (không nhập thông tin cá nhân khách hàng)"
                isRequired
                maxLength={2000}
                rows={3}
                value={feedbackForm.comment}
                onChange={(val) => setFeedbackForm((current) => ({ ...current, comment: val }))}
              />

              <TextInput
                label="Chủ đề chưa trả lời"
                isOptional
                placeholder="Ghi tên chủ đề nếu hệ thống chưa có tài liệu hướng dẫn"
                value={feedbackForm.unanswered_topic}
                onChange={(val) =>
                  setFeedbackForm((current) => ({
                    ...current,
                    unanswered_topic: val.slice(0, 255),
                  }))
                }
              />

              {feedbackCreatePiiHits.length > 0 && (
                <Banner
                  status="warning"
                  collapsible={false}
                  role="alert"
                  data-testid="feedback-create-pii-warning"
                  title={`Cảnh báo bảo mật dữ liệu (SEC 02): phát hiện ${feedbackCreatePiiHits.join(", ")}`}
                  description="Vui lòng ẩn danh thông tin nhạy cảm trước khi gửi phản hồi."
                />
              )}

              <HStack>
                <Button
                  type="submit"
                  label={submittingFeedback ? "Đang gửi..." : "Gửi phản hồi"}
                  variant="primary"
                  isLoading={submittingFeedback}
                  isDisabled={submittingFeedback}
                />
              </HStack>
            </VStack>
          </Card>

          {feedbackAccessDenied && (
            <Banner
              status="info"
              collapsible={false}
              role="note"
              data-testid="feedback-queue-restricted-note"
              title="Phạm vi hiển thị hàng đợi phản hồi"
              description="Bạn vẫn có thể gửi phản hồi ở biểu mẫu phía trên. Danh sách hàng đợi rà soát nội bộ chỉ hiển thị với Quản trị viên, Quản trị tri thức (Steward) hoặc Chủ sở hữu chính sách."
            />
          )}

          {!feedbackAccessDenied && (
            <VStack gap={4}>
              <VStack as="section" gap={3}>
                <Heading level={2}>Hàng đợi phản hồi chờ rà soát ({candidates.length})</Heading>
                {loading && candidates.length === 0 ? (
                  <VStack gap={3}>
                    <SkeletonCard lines={3} label="Đang tải hàng đợi phản hồi" />
                    <SkeletonCard lines={2} label="Đang tải hàng đợi phản hồi" />
                  </VStack>
                ) : candidates.length === 0 ? (
                  <Card padding={6}>
                    <EmptyState
                      icon="document"
                      title="Chưa có phản hồi chờ rà soát"
                      description="Các góp ý về thiếu nguồn căn cứ, quy định đã cũ hoặc trường hợp ngoại lệ sẽ hiển thị tại đây để bộ phận quản trị tri thức kiểm tra."
                    />
                  </Card>
                ) : (
                  <VStack gap={3}>
                    {candidates.map((item) => {
                      const reasonMeta = FEEDBACK_REASON_META[item.reason] ?? {
                        label: item.reason,
                        tone: "neutral" as StatusTone,
                      };
                      return (
                        <Card key={item.id} padding={4}>
                          <VStack as="article" gap={2}>
                            <HStack justify="between" align="center" wrap="wrap" gap={2}>
                              <HStack align="center" wrap="wrap" gap={2}>
                                <Code>{item.id}</Code>
                                <Token
                                  label={
                                    CANDIDATE_STATUS_LABEL[item.candidate_status] ??
                                    item.candidate_status
                                  }
                                  size="sm"
                                />
                              </HStack>
                              <StatusBadge tone={reasonMeta.tone} label={reasonMeta.label} />
                            </HStack>

                            <Text as="p">{normalizeVi(item.comment)}</Text>

                            <HStack align="center" wrap="wrap" gap={2}>
                              <HStack align="center" gap={1}>
                                <Text type="supporting" color="secondary">
                                  Mã yêu cầu:
                                </Text>
                                <Code color="secondary">{item.task_id}</Code>
                              </HStack>
                              <Text type="supporting" color="secondary">
                                Người báo:{" "}
                                <Text weight="semibold" color="primary">
                                  {item.reporter_id}
                                </Text>
                              </Text>
                              <Text type="supporting" color="secondary">
                                Gửi lúc: {formatVnDateTime(item.created_at)}
                              </Text>
                              {item.unanswered_topic && (
                                <Text type="supporting" color="secondary">
                                  Chủ đề: {normalizeVi(item.unanswered_topic)}
                                </Text>
                              )}
                            </HStack>
                          </VStack>
                        </Card>
                      );
                    })}
                  </VStack>
                )}
              </VStack>

              <VStack as="section" gap={3}>
                <Heading level={2}>Chủ đề chưa trả lời (từ 5 lượt trở lên)</Heading>
                {loading && unansweredTopics.length === 0 ? (
                  <SkeletonCard lines={2} label="Đang tải chủ đề chưa trả lời" />
                ) : unansweredTopics.length === 0 ? (
                  <Card padding={6}>
                    <EmptyState
                      icon="clock"
                      title="Chưa có chủ đề đạt ngưỡng hiển thị ẩn danh"
                      description="Hệ thống chỉ tổng hợp và hiển thị các chủ đề chưa có hướng dẫn khi ghi nhận từ 5 lượt phản hồi trở lên."
                    />
                  </Card>
                ) : (
                  <Card padding={2}>
                    <List hasDividers>
                      {unansweredTopics.map((topic) => (
                        <ListItem
                          key={topic.topic}
                          label={normalizeVi(topic.topic)}
                          endContent={
                            <StatusBadge
                              tone="warn"
                              dot={false}
                              label={`${topic.count} lượt`}
                            />
                          }
                        />
                      ))}
                    </List>
                  </Card>
                )}
              </VStack>
            </VStack>
          )}
        </VStack>
      )}
    </VStack>
  );
}
