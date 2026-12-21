"use client";

/**
 * Referrals & Feedback Workspace (/referrals) — T023 (US4)
 * - Server-side status & task_id filtering on GET /api/v1/referral
 * - Deep-link (?id=) into ReferralDetailDrawer (GET /api/v1/referral/{id})
 * - ReferralCreateDialog (Standard + Annex B SC-01..SC-09 + Authority Matrix)
 * - Condensed card metadata + icon-triggered inline 3-state update (SoD guarded)
 * - Feedback submission (submitKNW01Flag), reason filter, and PII-redacted curation-export
 */

import { motion, useReducedMotion } from "motion/react";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import {
  EditIcon,
  ExternalLinkIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  XIcon,
} from "../../components/icons";
import ReferralCreateDialog from "../../components/referrals/ReferralCreateDialog";
import ReferralDetailDrawer, {
  ReferralLifecycleTracker,
} from "../../components/referrals/ReferralDetailDrawer";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import {
  StatusBadge,
  type StatusBadgeVariant,
  type StatusTone,
} from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { AnimatedNumber, PrecisionFade, SPRING_SNAPPY } from "../../lib/motion";
import {
  ApiError,
  downloadFeedbackCurationExport,
  formatApiError,
  getStoredUserProfile,
  listFeedbackCandidates,
  listLocalReferrals,
  listUnansweredTopics,
  submitKNW01Flag,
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
type FeedbackReasonFilter = "all" | FeedbackReason;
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
    variant: StatusBadgeVariant;
    priorityCue?: string;
    priorityTone?: StatusTone;
  }
> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    variant: "hold",
    priorityCue: "Cần xử lý",
    priorityTone: "warn",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    variant: "owner_reviewed",
    priorityCue: "Chờ xác nhận đóng",
    priorityTone: "crit",
  },
  closed: {
    label: "Đã đóng",
    tone: "ok",
    variant: "effective",
  },
};

const STATUS_FILTER_LABEL: Record<StatusFilter, string> = {
  all: "Tất cả",
  referred: "Chờ xử lý",
  owner_responded: "Chủ chính sách đã phản hồi",
  closed: "Đã đóng",
};

const VALID_REFERRAL_STATUS_FILTERS = new Set<StatusFilter>(STATUS_FILTERS);

function parseTabFromUrl(raw: string | null): TabKey {
  return raw === "feedback" ? "feedback" : "referrals";
}

function parseStatusFromUrl(raw: string | null): StatusFilter {
  return raw && VALID_REFERRAL_STATUS_FILTERS.has(raw as StatusFilter)
    ? (raw as StatusFilter)
    : "all";
}

/** Exact 5 standardized KNW-07 feedback categories with distinct semantic tokens. */
const FEEDBACK_REASON_META: Record<
  FeedbackReason,
  { label: string; tone: StatusTone; variant: StatusBadgeVariant }
> = {
  missing_source: { label: "Thiếu nguồn", tone: "warn", variant: "hold" },
  outdated_rule: { label: "Quy định lỗi thời", tone: "err", variant: "withdrawn" },
  wrong_scope: { label: "Sai phạm vi", tone: "crit", variant: "conflict" },
  missing_exception: { label: "Bỏ sót ngoại lệ", tone: "crit", variant: "scheduled" },
  rejected: { label: "Từ chối/không dùng được", tone: "neutral", variant: "draft" },
};

function feedbackVariantColors(variant?: StatusBadgeVariant) {
  if (!variant) {
    return {
      bg: "var(--ckpa-accent-soft)",
      fg: "var(--ckpa-accent-text)",
      border: "var(--ckpa-accent-border)",
      dot: "var(--ckpa-accent)",
    };
  }
  const tokenKey = variant === "owner_reviewed" ? "owner-reviewed" : variant;
  return {
    bg: `var(--ckpa-status-${tokenKey}-bg)`,
    fg: `var(--ckpa-status-${tokenKey}-fg)`,
    border: `var(--ckpa-status-${tokenKey}-border)`,
    dot: `var(--ckpa-status-${tokenKey}-fg)`,
  };
}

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
  referral_handler: "Người xử lý chuyển tiếp",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
};

const FEEDBACK_REASON_OPTIONS = Object.entries(FEEDBACK_REASON_META).map(([reason, meta]) => ({
  value: reason,
  label: meta.label,
}));

const FEEDBACK_FILTER_OPTIONS = [
  { value: "all", label: "Tất cả lý do" },
  ...FEEDBACK_REASON_OPTIONS,
];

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

function ReferralsWorkspaceContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const prefersReducedMotion = useReducedMotion();
  const deepLinkedId = searchParams.get("id")?.trim() || null;
  const urlAction = searchParams.get("action");
  const urlTab = parseTabFromUrl(searchParams.get("tab"));
  const urlStatus = parseStatusFromUrl(searchParams.get("status"));

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>(() => (deepLinkedId ? "referrals" : urlTab));

  // Server-side referral filters
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(() => urlStatus);
  const [taskIdInput, setTaskIdInput] = useState("");
  const [appliedTaskId, setAppliedTaskId] = useState("");

  // Dialog & Drawer state
  const [createDialogOpen, setCreateDialogOpen] = useState(() => urlAction === "create");
  const [selectedReferralId, setSelectedReferralId] = useState<string | null>(deepLinkedId);
  const [expandedUpdateId, setExpandedUpdateId] = useState<string | null>(null);

  // Data collections
  const [referrals, setReferrals] = useState<ReferralItem[]>([]);
  const [candidates, setCandidates] = useState<FeedbackCandidateItem[]>([]);
  const [unansweredTopics, setUnansweredTopics] = useState<UnansweredTopicCount[]>([]);
  const [feedbackReasonFilter, setFeedbackReasonFilter] = useState<FeedbackReasonFilter>("all");
  const [feedbackAccessDenied, setFeedbackAccessDenied] = useState(false);

  // Loading & feedback states
  const [loading, setLoading] = useState(false);
  const [updatingReferralId, setUpdatingReferralId] = useState<string | null>(null);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [exportingCuration, setExportingCuration] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [referralDrafts, setReferralDrafts] = useState<Record<string, ReferralUpdateDraft>>({});
  const [feedbackForm, setFeedbackForm] = useState(INITIAL_FEEDBACK);

  const requestSeqRef = useRef(0);
  const tabListWrapRef = useRef<HTMLDivElement | null>(null);

  const updateReferralsUrl = useCallback(
    (patch: Record<string, string | null>) => {
      const params = new URLSearchParams(searchParams.toString());
      for (const [key, val] of Object.entries(patch)) {
        if (val == null || val === "") {
          params.delete(key);
        } else {
          params.set(key, val);
        }
      }
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams]
  );

  // Ensure any Astryx TabList horizontal scroll button has an accessible name & >=28px target.
  useEffect(() => {
    const container = tabListWrapRef.current;
    if (!container) return;
    const labelScrollButtons = () => {
      const buttons = container.querySelectorAll("button.astryx-tab-scroll-button");
      buttons.forEach((btn, idx) => {
        const el = btn as HTMLButtonElement;
        if (!el.getAttribute("aria-label")) {
          el.setAttribute("aria-label", idx === 0 ? "Cuộn tab sang trái" : "Cuộn tab sang phải");
        }
        el.style.minWidth = "28px";
        el.style.minHeight = "28px";
      });
    };
    labelScrollButtons();
    const observer = new MutationObserver(labelScrollButtons);
    observer.observe(container, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const syncProfile = () => {
      setProfile(getStoredUserProfile());
      setAuthReady(true);
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  useEffect(() => {
    setSelectedReferralId(deepLinkedId);
    if (deepLinkedId) {
      setActiveTab("referrals");
    } else {
      setActiveTab(urlTab);
    }
  }, [deepLinkedId, urlTab]);

  useEffect(() => {
    setStatusFilter(urlStatus);
  }, [urlStatus]);

  useEffect(() => {
    if (urlAction === "create") {
      setCreateDialogOpen(true);
    }
  }, [urlAction]);

  const isReferralHandler = Boolean(
    profile?.roles.some((role) => REFERRAL_HANDLER_ROLES.has(role))
  );
  const canViewFeedbackQueue = Boolean(
    profile?.roles.some((role) => FEEDBACK_QUEUE_ROLES.has(role))
  );

  const handleTabChange = useCallback(
    (nextTab: TabKey) => {
      setActiveTab(nextTab);
      updateReferralsUrl({
        tab: nextTab === "referrals" ? null : nextTab,
        id: nextTab === "referrals" ? deepLinkedId : null,
      });
    },
    [deepLinkedId, updateReferralsUrl]
  );

  const handleStatusFilterChange = useCallback(
    (nextStatus: StatusFilter) => {
      setStatusFilter(nextStatus);
      updateReferralsUrl({
        status: nextStatus === "all" ? null : nextStatus,
      });
    },
    [updateReferralsUrl]
  );

  const handleCreateDialogOpenChange = useCallback(
    (nextOpen: boolean) => {
      setCreateDialogOpen(nextOpen);
      if (!nextOpen && urlAction === "create") {
        updateReferralsUrl({ action: null });
      }
    },
    [updateReferralsUrl, urlAction]
  );

  const openReferralDetail = useCallback(
    (id: string) => {
      setSelectedReferralId(id);
      updateReferralsUrl({ id, tab: null });
    },
    [updateReferralsUrl]
  );

  const closeReferralDetail = useCallback(() => {
    setSelectedReferralId(null);
    if (deepLinkedId) {
      updateReferralsUrl({ id: null });
    }
  }, [deepLinkedId, updateReferralsUrl]);

  const loadTab = useCallback(
    async (
      tab: TabKey,
      opts?: {
        status?: StatusFilter;
        taskId?: string;
        feedbackReason?: FeedbackReasonFilter;
      }
    ) => {
      const reqId = ++requestSeqRef.current;
      setError(null);

      if (tab === "feedback" && !canViewFeedbackQueue) {
        setFeedbackAccessDenied(true);
        setCandidates([]);
        setUnansweredTopics([]);
        setLoading(false);
        return;
      }

      const nextStatus = opts?.status ?? statusFilter;
      const nextTaskId = opts?.taskId ?? appliedTaskId;
      const nextReason = opts?.feedbackReason ?? feedbackReasonFilter;

      setLoading(true);
      if (tab === "feedback") {
        setFeedbackAccessDenied(false);
      }
      try {
        if (tab === "referrals") {
          const items = await listLocalReferrals({
            status: nextStatus === "all" ? "" : nextStatus,
            task_id: nextTaskId || undefined,
          });
          if (reqId !== requestSeqRef.current) return;
          setReferrals(items);
        } else {
          const [fbItems, topicItems] = await Promise.all([
            listFeedbackCandidates({
              reason: nextReason === "all" ? "" : nextReason,
            }),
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
    [canViewFeedbackQueue, statusFilter, appliedTaskId, feedbackReasonFilter]
  );

  useEffect(() => {
    if (!authReady) return;
    void loadTab(activeTab);
  }, [authReady, activeTab, loadTab]);

  function handleApplyTaskIdFilter(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    setAppliedTaskId(taskIdInput.trim());
  }

  function handleClearReferralFilters() {
    setStatusFilter("all");
    setTaskIdInput("");
    setAppliedTaskId("");
    updateReferralsUrl({ status: null });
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

  function syncUpdatedReferral(updated: ReferralItem) {
    setReferrals((current) => {
      const exists = current.some((item) => item.id === updated.id);
      const next = exists
        ? current.map((item) => (item.id === updated.id ? updated : item))
        : [updated, ...current];
      return statusFilter === "all"
        ? next
        : next.filter((item) => item.status === statusFilter);
    });
    const message = `Đã cập nhật trạng thái phiếu ${updated.id}.`;
    setNotice(message);
    showToast({ message, tone: "success" });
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
      setReferralDrafts((current) => {
        const next = { ...current };
        delete next[ref.id];
        return next;
      });
      setExpandedUpdateId(null);
      syncUpdatedReferral(updated);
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
      await submitKNW01Flag({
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

  async function handleExportCuration() {
    if (exportingCuration || !canViewFeedbackQueue) return;
    setExportingCuration(true);
    setError(null);
    try {
      const reasonParam = feedbackReasonFilter === "all" ? "" : feedbackReasonFilter;
      const payload = await downloadFeedbackCurationExport(reasonParam);
      const blob = new Blob([JSON.stringify(payload, null, 2)], {
        type: "application/json;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `ckpa-feedback-curation-${reasonParam || "all"}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);

      const message = `Đã xuất gói tuyển chọn đã ẩn danh PII (${payload.total_candidates} phản hồi, không tự động áp dụng).`;
      setNotice(message);
      showToast({ message, tone: "success" });
    } catch (err) {
      const errMsg = formatApiError(err, "Không thể xuất gói tuyển chọn phản hồi.");
      setError(errMsg);
      showToast({ message: errMsg, tone: "error" });
    } finally {
      setExportingCuration(false);
    }
  }

  const sortedReferrals = useMemo(() => {
    return [...referrals].sort((a, b) => {
      const priorityDiff = (STATUS_PRIORITY[a.status] ?? 99) - (STATUS_PRIORITY[b.status] ?? 99);
      if (priorityDiff !== 0) return priorityDiff;
      return parseTimestampMs(b.created_at) - parseTimestampMs(a.created_at);
    });
  }, [referrals]);

  const hasActiveReferralFilters = statusFilter !== "all" || appliedTaskId.length > 0;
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
                Theo dõi 3 bước nội bộ (KNW-05), leo thang Phụ lục B và hàng đợi phản hồi 5 nhóm
                (KNW-07). Không gửi thông điệp ra ngoài hay tạo tác vụ CRM.
              </Text>
            </VStack>

            <HStack align="center" wrap="wrap" gap={2}>
              <Button
                label="Tạo phiếu mới"
                variant="primary"
                icon={<Icon icon={PlusIcon} />}
                onClick={() => setCreateDialogOpen(true)}
              />
              <IconButton
                icon={<Icon icon={RefreshIcon} />}
                label="Tải lại dữ liệu"
                tooltip="Làm mới danh sách từ máy chủ"
                variant="secondary"
                isLoading={loading}
                isDisabled={loading}
                onClick={() => void loadTab(activeTab)}
              />
            </HStack>
          </HStack>

          <div ref={tabListWrapRef} style={{ maxWidth: "100%", overflow: "hidden" }}>
            <TabList
              value={activeTab}
              onChange={(val) => handleTabChange(val as TabKey)}
              role="tablist"
              size="sm"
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
                label="Hàng đợi phản hồi"
              />
            </TabList>
          </div>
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
        <Banner status="success" collapsible={false} role="status" title={notice} />
      )}

      {activeTab === "referrals" ? (
        <VStack id="panel-referrals" role="tabpanel" gap={3}>
          <Card padding={3}>
            <HStack justify="between" align="center" wrap="wrap" gap={3}>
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
                    label={STATUS_FILTER_LABEL[status]}
                    isPressed={statusFilter === status}
                    onPressedChange={() => handleStatusFilterChange(status)}
                  />
                ))}
              </HStack>

              <HStack
                as="form"
                align="center"
                wrap="wrap"
                gap={2}
                onSubmit={handleApplyTaskIdFilter}
              >
                <TextInput
                  label="Lọc theo mã yêu cầu (task_id)"
                  isLabelHidden
                  size="sm"
                  placeholder="Lọc mã yêu cầu..."
                  value={taskIdInput}
                  onChange={(val) => setTaskIdInput(val.slice(0, 64))}
                  containerStyle={{ flex: "1 1 160px", maxWidth: "100%" }}
                />
                <IconButton
                  type="submit"
                  icon={<Icon icon={SearchIcon} />}
                  label="Áp dụng bộ lọc mã yêu cầu"
                  tooltip="Tìm theo mã yêu cầu trên máy chủ"
                  variant="secondary"
                  size="sm"
                  isDisabled={loading}
                />
                {hasActiveReferralFilters && (
                  <IconButton
                    icon={<Icon icon={XIcon} />}
                    label="Xóa toàn bộ bộ lọc"
                    tooltip="Xóa bộ lọc trạng thái & mã yêu cầu"
                    variant="ghost"
                    size="sm"
                    onClick={handleClearReferralFilters}
                  />
                )}
              </HStack>
            </HStack>
          </Card>

          {loading && referrals.length === 0 ? (
            <VStack gap={3}>
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
              <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
            </VStack>
          ) : sortedReferrals.length === 0 ? (
            <Card padding={6}>
              {hasActiveReferralFilters ? (
                <EmptyState
                  icon="search"
                  title="Không có phiếu phù hợp bộ lọc"
                  description="Thử xóa bộ lọc trạng thái hoặc mã yêu cầu để xem toàn bộ danh sách phiếu chuyển xử lý."
                  actionLabel="Xem tất cả phiếu"
                  onAction={handleClearReferralFilters}
                />
              ) : (
                <EmptyState
                  icon="inbox"
                  title="Chưa có phiếu chuyển xử lý nào"
                  description="Khi gặp tình huống ngoài phạm vi tài liệu hoặc cần leo thang Phụ lục B, hãy tạo phiếu chuyển xử lý."
                  actionLabel="Tạo phiếu mới"
                  onAction={() => setCreateDialogOpen(true)}
                />
              )}
            </Card>
          ) : (
            <VStack gap={3}>
              {sortedReferrals.map((ref) => {
                const statusMeta = REFERRAL_STATUS_META[ref.status] ?? {
                  label: ref.status,
                  tone: "neutral" as StatusTone,
                  variant: "draft" as StatusBadgeVariant,
                };
                const isUpdating = updatingReferralId === ref.id;
                const canUpdateThis =
                  ref.status !== "closed" &&
                  isReferralHandler &&
                  Boolean(profile) &&
                  ref.requester_id !== profile?.user_id;
                const isUpdateOpen = canUpdateThis && expandedUpdateId === ref.id;
                const draft = isUpdateOpen ? getReferralDraft(ref) : null;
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
                  <PrecisionFade key={ref.id} y={8} duration={0.28}>
                    <Card padding={4} aria-busy={isUpdating || undefined}>
                      <VStack as="article" gap={3}>
                        <HStack justify="between" align="center" wrap="wrap" gap={2}>
                          <HStack align="center" wrap="wrap" gap={2}>
                            <Code>{ref.id}</Code>
                            <Token
                              label={POLICY_FAMILY_LABEL[ref.policy_family] ?? ref.policy_family}
                              size="sm"
                            />
                            {ref.hold_reason && (
                              <Token label={normalizeVi(ref.hold_reason)} size="sm" />
                            )}
                            <StatusBadge
                              variant={statusMeta.variant}
                              tone={statusMeta.tone}
                              label={statusMeta.label}
                            />
                          </HStack>

                          <HStack align="center" gap={2}>
                            {canUpdateThis && (
                              <IconButton
                                icon={<Icon icon={EditIcon} />}
                                label={`Cập nhật trạng thái phiếu ${ref.id}`}
                                tooltip={
                                  isUpdateOpen ? "Ẩn biểu mẫu cập nhật" : "Phản hồi / Đóng phiếu"
                                }
                                variant={isUpdateOpen ? "secondary" : "ghost"}
                                size="sm"
                                onClick={() =>
                                  setExpandedUpdateId((curr) => (curr === ref.id ? null : ref.id))
                                }
                              />
                            )}
                            <IconButton
                              icon={<Icon icon={ExternalLinkIcon} />}
                              label={`Xem chi tiết phiếu ${ref.id}`}
                              tooltip="Mở ngăn chi tiết phiếu"
                              variant="ghost"
                              size="sm"
                              onClick={() => openReferralDetail(ref.id)}
                            />
                          </HStack>
                        </HStack>

                        <Text as="p">{normalizeVi(ref.question_summary)}</Text>

                        <ReferralLifecycleTracker referral={ref} compact />

                        <HStack align="center" wrap="wrap" gap={2}>
                          <Text type="supporting" color="secondary">
                            {formatOwnerLabel(ref.target_owner)}
                          </Text>
                          <Text type="supporting" color="secondary">
                            ·
                          </Text>
                          <Code color="secondary">{ref.task_id}</Code>
                          <span className="tabular-nums">
                            <Text type="supporting" color="secondary">
                              · {formatVnDateTime(ref.created_at)}
                            </Text>
                          </span>
                        </HStack>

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

                      {isUpdateOpen && draft && (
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
                  </PrecisionFade>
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
                  placeholder="VD: TASK-2026-001"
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
                placeholder="Mô tả điểm cần điều chỉnh (không nhập PII)"
                isRequired
                maxLength={2000}
                rows={3}
                value={feedbackForm.comment}
                onChange={(val) => setFeedbackForm((current) => ({ ...current, comment: val }))}
              />

              <TextInput
                label="Chủ đề chưa trả lời"
                isOptional
                placeholder="VD: chiết khấu thanh toán sớm"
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
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <Heading level={2}>
                    Hàng đợi phản hồi chờ rà soát (
                    <AnimatedNumber value={candidates.length} />
                    )
                  </Heading>

                  <HStack align="center" wrap="wrap" gap={2}>
                    <Selector
                      label="Lọc ứng viên phản hồi theo lý do"
                      isLabelHidden
                      size="sm"
                      options={FEEDBACK_FILTER_OPTIONS}
                      value={feedbackReasonFilter}
                      onChange={(val) => {
                        if (val) {
                          setFeedbackReasonFilter(val as FeedbackReasonFilter);
                        }
                      }}
                    />
                    <Button
                      label={exportingCuration ? "Đang xuất..." : "Xuất gói tuyển chọn"}
                      variant="secondary"
                      size="sm"
                      isLoading={exportingCuration}
                      isDisabled={exportingCuration}
                      onClick={() => void handleExportCuration()}
                    />
                  </HStack>
                </HStack>

                <HStack
                  role="group"
                  aria-label="Phân loại 5 nhóm phản hồi KNW-07"
                  data-testid="feedback-category-chips"
                  wrap="wrap"
                  gap={2}
                  align="center"
                >
                  {(
                    [
                      { key: "all" as FeedbackReasonFilter, label: "Tất cả", variant: undefined },
                      ...(Object.entries(FEEDBACK_REASON_META) as Array<
                        [FeedbackReason, { label: string; tone: StatusTone; variant: StatusBadgeVariant }]
                      >).map(([key, meta]) => ({
                        key: key as FeedbackReasonFilter,
                        label: meta.label,
                        variant: meta.variant,
                      })),
                    ]
                  ).map((chip) => {
                    const isActive = feedbackReasonFilter === chip.key;
                    const palette = feedbackVariantColors(chip.variant);
                    return (
                      <button
                        key={chip.key}
                        type="button"
                        aria-pressed={isActive}
                        onClick={() =>
                          setFeedbackReasonFilter(isActive && chip.key !== "all" ? "all" : chip.key)
                        }
                        style={{
                          position: "relative",
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 6,
                          minHeight: 32,
                          padding: "5px 11px",
                          borderRadius: 999,
                          border: `1px solid ${isActive ? palette.border : "var(--ckpa-border-hairline)"}`,
                          backgroundColor: "transparent",
                          color: isActive ? palette.fg : "var(--ckpa-text-secondary)",
                          fontFamily: "var(--ckpa-font-sans)",
                          fontSize: 12,
                          fontWeight: isActive ? 600 : 500,
                          lineHeight: "16px",
                          cursor: "pointer",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {isActive && (
                          <motion.span
                            layoutId="feedback-reason-active-pill"
                            aria-hidden="true"
                            transition={
                              prefersReducedMotion ? { duration: 0.01 } : SPRING_SNAPPY
                            }
                            style={{
                              position: "absolute",
                              inset: 0,
                              borderRadius: 999,
                              backgroundColor: palette.bg,
                              zIndex: 0,
                            }}
                          />
                        )}
                        {chip.variant && (
                          <span
                            aria-hidden="true"
                            style={{
                              position: "relative",
                              zIndex: 1,
                              width: 7,
                              height: 7,
                              borderRadius: "50%",
                              backgroundColor: palette.dot,
                              flexShrink: 0,
                            }}
                          />
                        )}
                        <span style={{ position: "relative", zIndex: 1 }}>{chip.label}</span>
                      </button>
                    );
                  })}
                </HStack>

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
                      description="Các góp ý về thiếu nguồn, quy định lỗi thời, sai phạm vi, bỏ sót ngoại lệ hoặc từ chối/không dùng được sẽ hiển thị tại đây."
                    />
                  </Card>
                ) : (
                  <VStack gap={3}>
                    {candidates.map((item) => {
                      const reasonMeta = FEEDBACK_REASON_META[item.reason] ?? {
                        label: item.reason,
                        tone: "neutral" as StatusTone,
                        variant: "draft" as StatusBadgeVariant,
                      };
                      return (
                        <PrecisionFade key={item.id} y={6} duration={0.24}>
                          <Card padding={4}>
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
                                <StatusBadge
                                  variant={reasonMeta.variant}
                                  tone={reasonMeta.tone}
                                  label={reasonMeta.label}
                                />
                              </HStack>

                              <Text as="p">{normalizeVi(item.comment)}</Text>

                              <HStack align="center" wrap="wrap" gap={2}>
                                <Code color="secondary">{item.task_id}</Code>
                                <span className="tabular-nums">
                                  <Text type="supporting" color="secondary">
                                    · {item.reporter_id} · {formatVnDateTime(item.created_at)}
                                  </Text>
                                </span>
                                {item.unanswered_topic && (
                                  <Token label={normalizeVi(item.unanswered_topic)} size="sm" />
                                )}
                              </HStack>
                            </VStack>
                          </Card>
                        </PrecisionFade>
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

      <ReferralCreateDialog
        isOpen={createDialogOpen}
        onOpenChange={handleCreateDialogOpenChange}
        onCreated={(created, summaryMessage) => {
          if (created) {
            setReferrals((current) => [
              created,
              ...current.filter((item) => item.id !== created.id),
            ]);
          }
          setNotice(summaryMessage);
          showToast({ message: summaryMessage, tone: "success" });
        }}
      />

      <ReferralDetailDrawer
        referralId={selectedReferralId}
        currentUserId={profile?.user_id ?? null}
        isReferralHandler={isReferralHandler}
        onClose={closeReferralDetail}
        onUpdated={syncUpdatedReferral}
      />
    </VStack>
  );
}

export default function ReferralsTrackerPage() {
  return (
    <Suspense
      fallback={
        <VStack gap={3}>
          <SkeletonCard lines={3} label="Đang tải không gian chuyển xử lý" />
          <SkeletonCard lines={3} label="Đang tải danh sách phiếu chuyển xử lý" />
        </VStack>
      }
    >
      <ReferralsWorkspaceContent />
    </Suspense>
  );
}
