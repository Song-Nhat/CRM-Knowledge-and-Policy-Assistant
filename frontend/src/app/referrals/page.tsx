"use client";

/**
 * Referrals & Feedback Workspace (/referrals) — Local Referral 3-state queue (KNW 05),
 * Feedback submission (KNW 01 / KNW 07), and privileged Feedback Candidates / Unanswered Topics.
 */

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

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
import { StackItem } from "@astryxdesign/core/Stack";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge, type StatusBadgeTone } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  ApiError,
  canManageKnowledgeOps,
  formatApiError,
  listFeedbackCandidates,
  listLocalReferrals,
  listUnansweredTopics,
  submitKNW01Flag,
  updateLocalReferral,
  useAuthSession,
} from "../../lib/api";
import {
  detectSuspectedPii,
  formatOwnerRoleVi,
  formatVnDateTime,
  normalizeVi,
  POLICY_FAMILY_LABELS_VI,
} from "../../lib/format";
import type {
  FeedbackCandidateItem,
  FeedbackReason,
  ReferralItem,
  ReferralStatus,
  StatusTone,
  UnansweredTopicCount,
} from "../../types/answer";

const ReferralCreateDialog = dynamic(() => import("./_components/ReferralCreateDialog"), {
  ssr: false,
});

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
    tone: StatusBadgeTone;
    priorityCue?: string;
    priorityTone?: StatusBadgeTone;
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
    priorityTone: "urgent",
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

const CANDIDATE_STATUS_LABEL: Record<string, string> = {
  feedback_candidate: "Chờ rà soát",
  owner_reviewed: "Đã rà soát",
  approved: "Đã phê duyệt",
  rejected: "Đã từ chối",
};

const FEEDBACK_REASON_OPTIONS = Object.entries(FEEDBACK_REASON_META).map(([reason, meta]) => ({
  value: reason,
  label: meta.label,
}));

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

function parseTabParam(raw: string | null): TabKey {
  return raw === "feedback" ? "feedback" : "referrals";
}

function parseStatusParam(raw: string | null): StatusFilter {
  return raw === "referred" || raw === "owner_responded" || raw === "closed" ? raw : "all";
}

function parseTimestampMs(iso?: string | null): number {
  if (!iso) return 0;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? 0 : ms;
}

function ReferralsTrackerContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { authReady, profile } = useAuthSession();

  const urlTab = parseTabParam(searchParams.get("tab"));
  const urlStatus = parseStatusParam(searchParams.get("status"));

  const [activeTab, setActiveTab] = useState<TabKey>(urlTab);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(urlStatus);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [createDialogMounted, setCreateDialogMounted] = useState(false);
  const [referrals, setReferrals] = useState<ReferralItem[]>([]);
  const [candidates, setCandidates] = useState<FeedbackCandidateItem[]>([]);
  const [unansweredTopics, setUnansweredTopics] = useState<UnansweredTopicCount[]>([]);
  const [feedbackAccessDenied, setFeedbackAccessDenied] = useState(false);
  const [loading, setLoading] = useState(false);
  const updatingIdsRef = useRef<Set<string>>(new Set());
  const [updatingReferralIds, setUpdatingReferralIds] = useState<Set<string>>(() => new Set());
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [referralDrafts, setReferralDrafts] = useState<Record<string, ReferralUpdateDraft>>({});
  const [feedbackForm, setFeedbackForm] = useState(INITIAL_FEEDBACK);

  const requestSeqRef = useRef(0);

  useEffect(() => {
    setActiveTab(urlTab);
    setStatusFilter(urlStatus);
  }, [urlTab, urlStatus]);

  const syncUrlParams = useCallback(
    (nextTab: TabKey, nextStatus: StatusFilter) => {
      const params = new URLSearchParams(searchParams.toString());
      if (nextTab === "referrals") {
        params.delete("tab");
      } else {
        params.set("tab", nextTab);
      }
      if (nextStatus === "all") {
        params.delete("status");
      } else {
        params.set("status", nextStatus);
      }
      const nextQs = params.toString();
      const nextUrl = nextQs ? `${pathname}?${nextQs}` : pathname;
      const currentQs = searchParams.toString();
      const currentUrl = currentQs ? `${pathname}?${currentQs}` : pathname;
      if (nextUrl !== currentUrl) {
        router.replace(nextUrl, { scroll: false });
      }
    },
    [pathname, router, searchParams]
  );

  const isReferralHandler = Boolean(
    profile?.roles.some((role) => REFERRAL_HANDLER_ROLES.has(role))
  );
  const canViewFeedbackQueue = canManageKnowledgeOps(profile?.roles);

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

  function handleTabChange(nextTab: TabKey) {
    setActiveTab(nextTab);
    syncUrlParams(nextTab, statusFilter);
  }

  function handleStatusFilterChange(nextStatus: StatusFilter) {
    setStatusFilter(nextStatus);
    syncUrlParams(activeTab, nextStatus);
  }

  function handleOpenCreateDialog() {
    if (activeTab !== "referrals") {
      setActiveTab("referrals");
      syncUrlParams("referrals", statusFilter);
    }
    setCreateDialogMounted(true);
    setCreateDialogOpen(true);
  }

  function handleReferralCreated(referral: ReferralItem) {
    setReferrals((current) => [referral, ...current.filter((item) => item.id !== referral.id)]);
    setError(null);
    showToast({ message: `Đã tạo phiếu chuyển xử lý ${referral.id}.`, tone: "success" });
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
    if (updatingIdsRef.current.has(ref.id)) return;

    const draft = getReferralDraft(ref);
    const ownerResponse = draft.owner_response.trim();
    const resolutionNote = draft.resolution_note.trim();
    const draftContent = draft.status === "owner_responded" ? ownerResponse : resolutionNote;
    const draftPiiHits = draftContent ? detectSuspectedPii(draftContent) : [];

    if (draftPiiHits.length > 0) {
      setError(
        `Phát hiện thông tin cá nhân (${draftPiiHits.join(", ")}). Vui lòng ẩn danh trước khi lưu phản hồi.`
      );
      return;
    }

    if (draft.status === "owner_responded" && ownerResponse.length < 3) {
      setError("Nội dung phản hồi của người xử lý phải có ít nhất 3 ký tự.");
      return;
    }

    updatingIdsRef.current.add(ref.id);
    setUpdatingReferralIds((prev) => {
      const next = new Set(prev);
      next.add(ref.id);
      return next;
    });
    setError(null);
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
      showToast({
        message: `Đã cập nhật trạng thái phiếu ${updated.id}.`,
        tone: "success",
      });
    } catch (err) {
      setError(formatApiError(err, "Không thể cập nhật phiếu chuyển xử lý."));
    } finally {
      updatingIdsRef.current.delete(ref.id);
      setUpdatingReferralIds((prev) => {
        if (!prev.has(ref.id)) return prev;
        const next = new Set(prev);
        next.delete(ref.id);
        return next;
      });
    }
  }

  const feedbackCreatePiiHits = detectSuspectedPii(
    `${feedbackForm.task_id} ${feedbackForm.comment} ${feedbackForm.unanswered_topic}`
  );
  const canSubmitFeedback =
    !submittingFeedback &&
    feedbackForm.task_id.trim().length > 0 &&
    feedbackForm.comment.trim().length >= 3 &&
    feedbackForm.comment.trim().length <= 2000 &&
    feedbackCreatePiiHits.length === 0;

  async function handleSubmitFeedback(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    if (submittingFeedback) return;
    if (feedbackCreatePiiHits.length > 0) {
      setError(
        `Phát hiện thông tin cá nhân (${feedbackCreatePiiHits.join(", ")}). Vui lòng ẩn danh trước khi gửi phản hồi.`
      );
      return;
    }
    const taskId = feedbackForm.task_id.trim();
    const comment = feedbackForm.comment.trim();
    if (!taskId || comment.length < 3) {
      setError("Vui lòng nhập Mã yêu cầu và nội dung phản hồi hợp lệ (tối thiểu 3 ký tự).");
      return;
    }
    if (comment.length > 2000) {
      setError("Nội dung phản hồi không được vượt quá 2.000 ký tự.");
      return;
    }
    setSubmittingFeedback(true);
    setError(null);
    try {
      await submitKNW01Flag({
        task_id: taskId,
        reason: feedbackForm.reason,
        comment,
        unanswered_topic: feedbackForm.unanswered_topic.trim() || undefined,
      });
      setFeedbackForm(INITIAL_FEEDBACK);
      showToast({
        message:
          "Đã gửi phản hồi vào hàng đợi rà soát; hệ thống không tự động thay đổi quy định.",
        tone: "success",
      });
      if (canViewFeedbackQueue && !feedbackAccessDenied) {
        await loadTab("feedback");
      }
    } catch (err) {
      setError(formatApiError(err, "Không thể gửi phản hồi."));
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

  return (
    <VStack gap={4}>
      <Card padding={4}>
        <VStack gap={4}>
          <HStack as="header" justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={1} textWrap="balance">
                Chuyển xử lý &amp; Phản hồi
              </Heading>
              <Text as="p" type="supporting" color="secondary" textWrap="pretty">
                Ưu tiên phiếu cần xử lý trước (Chờ xử lý → Chủ chính sách đã phản hồi → Đã đóng) và
                tiếp nhận góp ý cải thiện tài liệu nội bộ.
              </Text>
            </VStack>

            <HStack align="center" wrap="wrap" gap={2}>
              <Button
                label="Tạo phiếu mới"
                variant="primary"
                aria-haspopup="dialog"
                onClick={handleOpenCreateDialog}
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
            onChange={(val) => handleTabChange(val as TabKey)}
            role="tablist"
            aria-label="Danh mục chuyển xử lý và phản hồi"
            hasDivider
          >
            <Tab
              id="tab-referrals"
              value="referrals"
              panelId="panel-referrals"
              label={`Phiếu chuyển xử lý (${referrals.length})`}
            />
            <Tab
              id="tab-feedback"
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

      {activeTab === "referrals" ? (
        <VStack id="panel-referrals" role="tabpanel" aria-labelledby="tab-referrals" gap={3}>
          <HStack
            role="group"
            aria-label="Lọc phiếu theo trạng thái"
            wrap="wrap"
            gap={2}
            align="center"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {STATUS_FILTERS.map((status) => (
              <ToggleButton
                key={status}
                size="sm"
                label={`${STATUS_FILTER_LABEL[status]} (${statusCounts[status]})`}
                isPressed={statusFilter === status}
                onPressedChange={() => handleStatusFilterChange(status)}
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
                  onAction={() => handleStatusFilterChange("all")}
                />
              ) : (
                <EmptyState
                  icon="inbox"
                  title="Chưa có phiếu chuyển xử lý nào"
                  description="Khi gặp tình huống ngoài phạm vi tài liệu hoặc cần duyệt ngoại lệ, hãy tạo phiếu để chuyển trực tiếp tới chủ sở hữu chính sách."
                  actionLabel="Tạo phiếu mới"
                  onAction={handleOpenCreateDialog}
                />
              )}
            </Card>
          ) : (
            <VStack gap={3}>
              {filteredReferrals.map((ref) => {
                const statusMeta = REFERRAL_STATUS_META[ref.status] ?? {
                  label: ref.status,
                  tone: "neutral" as StatusBadgeTone,
                };
                const isUpdating = updatingReferralIds.has(ref.id);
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
                          <Code style={{ fontVariantNumeric: "tabular-nums" }}>{ref.id}</Code>
                          <Token
                            label={POLICY_FAMILY_LABELS_VI[ref.policy_family] ?? ref.policy_family}
                            size="sm"
                          />
                          {statusMeta.priorityCue && statusMeta.priorityTone && (
                            <StatusBadge
                              tone={statusMeta.priorityTone}
                              label={statusMeta.priorityCue}
                              dot={statusMeta.priorityTone === "urgent"}
                            />
                          )}
                        </HStack>
                        <StatusBadge tone={statusMeta.tone} label={statusMeta.label} />
                      </HStack>

                      <Text as="p" textWrap="pretty">
                        {normalizeVi(ref.question_summary)}
                      </Text>

                      <HStack align="center" wrap="wrap" gap={3}>
                        <Text type="supporting" color="secondary">
                          Người xử lý:{" "}
                          <Text weight="semibold" color="primary">
                            {formatOwnerRoleVi(ref.target_owner)}
                          </Text>
                        </Text>
                        {ref.owner_role && ref.owner_role !== ref.target_owner && (
                          <Text type="supporting" color="secondary">
                            Vai trò phụ trách:{" "}
                            <Text weight="semibold" color="primary">
                              {formatOwnerRoleVi(ref.owner_role)}
                            </Text>
                          </Text>
                        )}
                        <HStack align="center" gap={1}>
                          <Text type="supporting" color="secondary">
                            Mã yêu cầu:
                          </Text>
                          <Code color="secondary">{ref.task_id}</Code>
                        </HStack>
                        <Text type="supporting" color="secondary" hasTabularNumbers>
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
                            <Text as="p" type="supporting" textWrap="pretty">
                              Phản hồi xử lý: {normalizeVi(ref.owner_response)}
                            </Text>
                            {(ref.responded_by || ref.owner_responded_at) && (
                              <Code
                                color="secondary"
                                style={{ fontVariantNumeric: "tabular-nums" }}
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
                            <Text as="p" type="supporting" color="secondary" textWrap="pretty">
                              Ghi chú đóng phiếu: {normalizeVi(ref.resolution_note)}
                            </Text>
                          )}
                          {(ref.closed_by || ref.closed_at) && (
                            <Code
                              color="secondary"
                              style={{ fontVariantNumeric: "tabular-nums" }}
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

                            <StackItem size="fill" style={{ minWidth: "min(220px, 100%)" }}>
                              {draft.status === "owner_responded" ? (
                                <TextInput
                                  label={`Phản hồi xử lý cho ${ref.id}`}
                                  isLabelHidden
                                  size="sm"
                                  width="100%"
                                  placeholder="Phản hồi của người xử lý (tối thiểu 3 ký tự)..."
                                  value={draft.owner_response}
                                  isDisabled={isUpdating}
                                  onChange={(val) =>
                                    setReferralDraft(ref, { owner_response: val })
                                  }
                                />
                              ) : (
                                <TextInput
                                  label={`Ghi chú đóng phiếu cho ${ref.id}`}
                                  isLabelHidden
                                  size="sm"
                                  width="100%"
                                  placeholder="Ghi chú đóng phiếu (tùy chọn)..."
                                  value={draft.resolution_note}
                                  isDisabled={isUpdating}
                                  onChange={(val) =>
                                    setReferralDraft(ref, { resolution_note: val })
                                  }
                                />
                              )}
                            </StackItem>

                            <Button
                              label={isUpdating ? "Đang lưu..." : "Cập nhật"}
                              variant="secondary"
                              size="sm"
                              isLoading={isUpdating}
                              isDisabled={isUpdating || draftPiiHits.length > 0}
                              onClick={() => void handleUpdateReferral(ref)}
                            />
                          </HStack>

                          {draftPiiHits.length > 0 && (
                            <Banner
                              status="error"
                              collapsible={false}
                              role="alert"
                              data-testid={`referral-update-pii-warning-${ref.id}`}
                              title={`Cảnh báo SEC 02: phát hiện ${draftPiiHits.join(", ")}`}
                              description="Vui lòng ẩn danh thông tin cá nhân khách hàng trước khi lưu phản hồi."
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
        <VStack id="panel-feedback" role="tabpanel" aria-labelledby="tab-feedback" gap={4}>
          <Card padding={4}>
            <VStack as="form" gap={3} onSubmit={handleSubmitFeedback}>
              <Heading level={2}>Gửi phản hồi mới</Heading>

              <Grid columns={{ minWidth: 190 }} gap={3}>
                <TextInput
                  label="Mã yêu cầu"
                  placeholder="Ví dụ: TASK-2026-001"
                  isRequired
                  isDisabled={submittingFeedback}
                  value={feedbackForm.task_id}
                  onChange={(val) =>
                    setFeedbackForm((current) => ({ ...current, task_id: val.slice(0, 64) }))
                  }
                />
                <Selector
                  label="Phân loại phản hồi"
                  options={FEEDBACK_REASON_OPTIONS}
                  value={feedbackForm.reason}
                  isDisabled={submittingFeedback}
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
                isDisabled={submittingFeedback}
                value={feedbackForm.comment}
                onChange={(val) => setFeedbackForm((current) => ({ ...current, comment: val }))}
              />

              <TextInput
                label="Chủ đề chưa trả lời"
                isOptional
                isDisabled={submittingFeedback}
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
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid="feedback-create-pii-warning"
                  title={`Cảnh báo bảo mật dữ liệu (SEC 02): phát hiện ${feedbackCreatePiiHits.join(", ")}`}
                  description="Vui lòng ẩn danh thông tin cá nhân khách hàng trước khi gửi phản hồi."
                />
              )}

              <HStack>
                <Button
                  type="submit"
                  label={submittingFeedback ? "Đang gửi..." : "Gửi phản hồi"}
                  variant="primary"
                  isLoading={submittingFeedback}
                  isDisabled={!canSubmitFeedback}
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
                <Heading level={2} style={{ fontVariantNumeric: "tabular-nums" }}>
                  Hàng đợi phản hồi chờ rà soát ({candidates.length})
                </Heading>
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
                                <Code style={{ fontVariantNumeric: "tabular-nums" }}>
                                  {item.id}
                                </Code>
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

                            <Text as="p" textWrap="pretty">
                              {normalizeVi(item.comment)}
                            </Text>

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
                              <Text type="supporting" color="secondary" hasTabularNumbers>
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
                <VStack gap={1}>
                  <Heading level={2} style={{ fontVariantNumeric: "tabular-nums" }}>
                    Chủ đề chưa trả lời (từ 5 người dùng khác nhau trở lên)
                  </Heading>
                  <Text size="sm" color="secondary" textWrap="pretty">
                    Hệ thống chỉ tổng hợp và hiển thị các chủ đề chưa có hướng dẫn khi có ít nhất 5
                    người dùng khác nhau phản hồi.
                  </Text>
                </VStack>
                {loading && unansweredTopics.length === 0 ? (
                  <SkeletonCard lines={2} label="Đang tải chủ đề chưa trả lời" />
                ) : unansweredTopics.length === 0 ? (
                  <Card padding={6}>
                    <EmptyState
                      icon="clock"
                      title="Chưa có chủ đề đạt ngưỡng hiển thị ẩn danh"
                      description="Các chủ đề chưa đủ ngưỡng ẩn danh (k ≥ 5) sẽ tiếp tục được ẩn cho tới khi có thêm người dùng khác nhau phản hồi."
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
                            <HStack style={{ fontVariantNumeric: "tabular-nums" }}>
                              <StatusBadge
                                tone="warn"
                                dot={false}
                                label={`${topic.count} người dùng`}
                              />
                            </HStack>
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

      {createDialogMounted && (
        <ReferralCreateDialog
          open={createDialogOpen}
          onClose={() => setCreateDialogOpen(false)}
          onCreated={handleReferralCreated}
        />
      )}
    </VStack>
  );
}

export default function ReferralsTrackerPage() {
  return (
    <Suspense fallback={<SkeletonCard lines={4} label="Đang tải danh sách chuyển xử lý" />}>
      <ReferralsTrackerContent />
    </Suspense>
  );
}
