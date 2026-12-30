"use client";

/**
 * Chat Workspace (/chat) — Synchronous Policy Lookup, 3-Step Verification Progress,
 * 3-Layer Answer Package, Pilot Effort Bar, and Verbatim Evidence Drawer (Astryx).
 * Invariants: non-streaming (INV-03), no client persistence (INV-06), 60s STALE verification.
 */

import dynamic from "next/dynamic";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Selector } from "@astryxdesign/core/Selector";
import { Step, Stepper } from "@astryxdesign/core/Stepper";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { useActiveViewGuard, type ActiveViewGuardContext } from "../../hooks/useActiveViewGuard";
import { useEffortTimer } from "../../hooks/useEffortTimer";
import {
  ApiError,
  askFollowUpQuestion,
  askPolicyQuestion,
  canManageKnowledgeOps,
  createLocalReferral,
  formatApiError,
  getSelectionScopeOptions,
  regenerateAnswerPackage,
  submitKNW01Flag,
  useAuthSession,
  verifyAnswerCurrentState,
} from "../../lib/api";
import {
  detectSuspectedPii,
  formatScopeValueVi,
  normalizeVi,
  parseScopePairs,
  toIsoDateString,
} from "../../lib/format";
import type { AnswerPackage, FeedbackReason, PolicyFamily } from "../../types/answer";
import styles from "./chat.module.css";

const AnswerPackageRenderer = dynamic(
  () => import("../../components/AnswerPackageRenderer"),
  { ssr: false }
);
const EffortBar = dynamic(() => import("../../components/EffortBar"), {
  ssr: false,
});
const EvidenceDrawer = dynamic(
  () => import("../../components/EvidenceDrawer"),
  { ssr: false }
);

const STALE_GUIDANCE_MESSAGE =
  "Nội dung hướng dẫn trước đó đã bị vô hiệu hóa vì nguồn chính sách vừa thay đổi hoặc bị thu hồi. Vui lòng tạo lại câu trả lời để kiểm tra nguồn hiệu lực hiện tại.";

const DEFAULT_SCOPE =
  "company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all";

type ScopeDimKey =
  | "company"
  | "branch"
  | "role"
  | "customer_category"
  | "product"
  | "transaction_scope";

const SCOPE_DIMENSIONS: {
  key: ScopeDimKey;
  label: string;
  options: string[];
  defaultValue: string;
}[] = [
  { key: "company", label: "Công ty", options: ["SN", "all"], defaultValue: "SN" },
  { key: "branch", label: "Chi nhánh", options: ["all", "HCM", "HN", "DN"], defaultValue: "all" },
  {
    key: "role",
    label: "Vai trò",
    options: ["all", "sales", "crm", "cskh", "cs", "warranty", "manager"],
    defaultValue: "all",
  },
  {
    key: "customer_category",
    label: "Nhóm KH",
    options: ["all", "B2B", "B2C", "VIP"],
    defaultValue: "all",
  },
  {
    key: "product",
    label: "Sản phẩm",
    options: ["all", "industrial", "software", "hardware", "service"],
    defaultValue: "all",
  },
  {
    key: "transaction_scope",
    label: "Phạm vi GD",
    options: [
      "all",
      "all_commercial",
      "standard_quotation",
      "standard_discount",
      "warranty",
      "data_export",
      "quote",
      "discount",
    ],
    defaultValue: "all",
  },
];

const SAMPLE_QUESTIONS: { label: string; query: string }[] = [
  {
    label: "Chiết khấu 12% B2B",
    query: "Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?",
  },
  {
    label: "Đổi mới lỗi 7 ngày",
    query: "Quy trình bảo hành đổi trả sản phẩm lỗi trong 7 ngày đầu cần chứng từ và thẩm quyền nào?",
  },
  {
    label: "Xuất dữ liệu KH",
    query: "Nhân viên kinh doanh cần điều kiện và phê duyệt gì khi xuất dữ liệu khách hàng từ CRM?",
  },
  {
    label: "Ngoại lệ báo giá VIP",
    query: "Trường hợp xin ngoại lệ thời hạn thanh toán cho khách hàng VIP cần chuyển đầu mối nào xử lý?",
  },
];

const VERIFICATION_STEPS = [
  "1. Kiểm tra quyền & phạm vi",
  "2. Tra cứu văn bản hiệu lực & thông số trọng yếu",
  "3. Kiểm định trích dẫn & trạng thái thu hồi",
] as const;

function parseScope(scopeStr: string): Record<ScopeDimKey, string> {
  const result = Object.fromEntries(
    SCOPE_DIMENSIONS.map((d) => [d.key, d.defaultValue])
  ) as Record<ScopeDimKey, string>;

  for (const pair of parseScopePairs(scopeStr)) {
    if (pair.key in result && pair.value) {
      result[pair.key as ScopeDimKey] = pair.value;
    }
  }
  return result;
}

function buildScope(dims: Record<ScopeDimKey, string>): string {
  return SCOPE_DIMENSIONS.map((d) => `${d.key}:${dims[d.key]}`).join(";");
}

function markAnswerStale(prev: AnswerPackage, reason: string): AnswerPackage {
  return {
    ...prev,
    status: "stale",
    guidance_text: STALE_GUIDANCE_MESSAGE,
    citations: [],
    verbatim_quotes: [],
    critical_fields: [],
    critical_field_cap_warning: null,
    missing_facts: [],
    uncertainty_note: null,
    o1_record: null,
    hold_reason: reason,
  };
}

function hasOpenOverlayOrListbox(): boolean {
  if (
    document.querySelector(
      '[role="dialog"][aria-modal="true"], dialog[open], [role="combobox"][aria-expanded="true"]'
    )
  ) {
    return true;
  }
  try {
    return Boolean(
      document.querySelector(
        'dialog:popover-open, [role="dialog"]:popover-open, :popover-open [role="listbox"]'
      )
    );
  } catch {
    return false;
  }
}

function detectPolicyFamily(pkg: AnswerPackage): PolicyFamily {
  const q = pkg.original_question.toLowerCase();
  if (q.includes("báo giá") || q.includes("chiết khấu") || q.includes("duyệt")) {
    return "commercial_quoting_approval";
  }
  if (q.includes("bảo hành") || q.includes("sửa chữa") || q.includes("warranty")) {
    return "service_warranty_routing";
  }
  return "customer_info_handling";
}

export default function ChatWorkspacePage() {
  const { showToast } = useToast();
  const {
    store: effortStore,
    taskId: effortTaskId,
    phase: effortPhase,
    startLookup,
    markAnswerArrived,
    markLogged,
    flushAndReadSeconds,
    resetCase,
  } = useEffortTimer();
  const { profile } = useAuthSession();
  const effortPhaseRef = useRef(effortPhase);
  const effortTaskIdRef = useRef(effortTaskId);
  const preLookupEffortPhaseRef = useRef(effortPhase);

  const [question, setQuestion] = useState("");
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const [governingDate, setGoverningDate] = useState("");
  const [scope, setScope] = useState(DEFAULT_SCOPE);
  const [scopeDimensions, setScopeDimensions] = useState<
    { key: ScopeDimKey; label: string; options: { value: string; label: string }[]; defaultValue: string }[]
  >(() =>
    SCOPE_DIMENSIONS.map((d) => ({
      key: d.key,
      label: d.label,
      options: d.options.map((opt) => ({ value: opt, label: formatScopeValueVi(opt) })),
      defaultValue: d.defaultValue,
    }))
  );
  const [scopeExpanded, setScopeExpanded] = useState(true);
  const [showRawScope, setShowRawScope] = useState(false);
  const [allowFuture, setAllowFuture] = useState(false);

  const [drawerPassageId, setDrawerPassageId] = useState<string | null>(null);
  const [drawerHighlightText, setDrawerHighlightText] = useState<string | null>(null);
  const [drawerHasOpened, setDrawerHasOpened] = useState(false);

  const [answer, setAnswer] = useState<AnswerPackage | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);
  const [referralSubmitting, setReferralSubmitting] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const answerRef = useRef<AnswerPackage | null>(null);
  const reqSeqRef = useRef(0);
  const caseResetSeqRef = useRef(0);
  const queryBusyRef = useRef(false);
  const referralBusyRef = useRef(false);
  const activeAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    effortPhaseRef.current = effortPhase;
    effortTaskIdRef.current = effortTaskId;
  }, [effortPhase, effortTaskId]);

  useEffect(() => {
    answerRef.current = answer;
  }, [answer]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    const initialQuery = url.searchParams.get("q")?.trim();
    if (initialQuery) {
      setQuestion(initialQuery.slice(0, 2000));
      setErrorMessage(null);
      url.searchParams.delete("q");
      window.history.replaceState(
        window.history.state,
        "",
        `${url.pathname}${url.search}${url.hash}`
      );
      window.requestAnimationFrame(() => {
        textareaRef.current?.focus();
      });
    }

    const handlePrefillEvent = (event: Event) => {
      const detail = (event as CustomEvent<unknown>).detail;
      if (typeof detail !== "string" || !detail.trim()) return;
      setQuestion(detail.trim().slice(0, 2000));
      setErrorMessage(null);
      window.requestAnimationFrame(() => {
        textareaRef.current?.focus();
      });
    };
    window.addEventListener("ckpa-chat-prefill", handlePrefillEvent);
    return () => window.removeEventListener("ckpa-chat-prefill", handlePrefillEvent);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void getSelectionScopeOptions()
      .then((res) => {
        if (cancelled || !Array.isArray(res?.dimensions) || res.dimensions.length === 0) return;
        setScopeDimensions((prev) =>
          prev.map((dim) => {
            const remote = res.dimensions.find((item) => item.key === dim.key);
            if (!remote || !Array.isArray(remote.options) || remote.options.length === 0) {
              return dim;
            }
            return {
              key: dim.key,
              label: remote.label_vi || dim.label,
              options: remote.options.map((opt) => ({
                value: opt.value,
                label: opt.label_vi || formatScopeValueVi(opt.value),
              })),
              defaultValue: dim.defaultValue,
            };
          })
        );
      })
      .catch(() => {
        // Keep deterministic static fallback if scope-options endpoint is unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const canPreviewFuture = canManageKnowledgeOps(profile?.roles);

  useEffect(() => {
    if (!canPreviewFuture && allowFuture) {
      setAllowFuture(false);
    }
  }, [canPreviewFuture, allowFuture]);

  useEffect(() => {
    return () => {
      activeAbortRef.current?.abort();
      activeAbortRef.current = null;
    };
  }, []);

  // Advance 3-step synchronous verification progress indicator smoothly over elapsed time.
  useEffect(() => {
    if (!loading) {
      setLoadingStep(0);
      return;
    }
    setLoadingStep(0);
    const stepTwoTimer = setTimeout(() => setLoadingStep(1), 850);
    const stepThreeTimer = setTimeout(() => setLoadingStep(2), 2300);
    return () => {
      clearTimeout(stepTwoTimer);
      clearTimeout(stepThreeTimer);
    };
  }, [loading]);

  const checkCitedPassagesStillValid = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      const current = answerRef.current;
      if (!current || current.status === "stale" || current.citations.length === 0) {
        return;
      }
      try {
        const verification = await verifyAnswerCurrentState(current);
        if (isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        if (!verification.is_valid || verification.stale) {
          const reason =
            verification.errors.join(" ") ||
            "Nguồn chính sách đã thay đổi trong lúc trang đang mở.";
          setDrawerPassageId(null);
          setDrawerHighlightText(null);
          setAnswer((prev) =>
            prev && prev.answer_id === current.answer_id ? markAnswerStale(prev, reason) : prev
          );
          setErrorMessage(
            "Nguồn chính sách hoặc quyền truy cập vừa thay đổi. Không sử dụng hướng dẫn cũ; vui lòng tra cứu lại."
          );
          showToast({
            tone: "warning",
            message: "Nguồn chính sách liên quan đã thay đổi — kết quả được đánh dấu hết hiệu lực.",
          });
        }
      } catch (err) {
        if (isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        const message =
          err instanceof ApiError && err.status === 409
            ? "Nguồn chính sách vừa bị thu hồi (HTTP 409)."
            : "Không thể xác minh trạng thái nguồn hiện tại.";
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setAnswer((prev) =>
          prev && prev.answer_id === current.answer_id ? markAnswerStale(prev, message) : prev
        );
        setErrorMessage(`${message} Tạm ngưng sử dụng hướng dẫn cũ và tra cứu lại.`);
      }
    },
    [showToast]
  );

  useActiveViewGuard({
    enabled: Boolean(answer && answer.status !== "stale" && answer.citations.length > 0),
    onRevalidate: checkCitedPassagesStillValid,
    resetKey: answer?.answer_id ?? null,
  });

  const runQuery = useCallback(
    async (mode: "ask" | "follow_up" | "regenerate") => {
      const trimmedQuestion = question.trim();
      if (trimmedQuestion.length < 2 || queryBusyRef.current) return;
      if (detectSuspectedPii(trimmedQuestion).length > 0) return;
      queryBusyRef.current = true;

      const reqId = ++reqSeqRef.current;
      const continuingTaskId =
        mode === "ask"
          ? undefined
          : taskId ?? answerRef.current?.task_id ?? effortTaskIdRef.current ?? undefined;

      preLookupEffortPhaseRef.current = effortPhaseRef.current;
      if (mode === "ask" && effortPhaseRef.current === "verify") {
        resetCase();
      }
      startLookup(continuingTaskId);

      setLoading(true);
      setErrorMessage(null);
      const startedAt = performance.now();

      const payload = {
        question: trimmedQuestion,
        task_id: continuingTaskId,
        governing_date: governingDate || undefined,
        scope,
        allow_future_preview: canPreviewFuture ? allowFuture : false,
      };

      activeAbortRef.current?.abort();
      const controller = new AbortController();
      activeAbortRef.current = controller;

      try {
        const pkg =
          mode === "follow_up"
            ? await askFollowUpQuestion(payload, controller.signal)
            : mode === "regenerate"
              ? await regenerateAnswerPackage(payload, controller.signal)
              : await askPolicyQuestion(payload, controller.signal);

        if (reqId !== reqSeqRef.current) return;
        setLastLatencyMs(Math.round(performance.now() - startedAt));
        answerRef.current = pkg;
        setAnswer(pkg);
        setTaskId(pkg.task_id);
        setScopeExpanded(false);
        markAnswerArrived(pkg.task_id);
      } catch (err) {
        if (
          (err instanceof Error && err.name === "AbortError") ||
          (err instanceof ApiError && err.isAborted) ||
          controller.signal.aborted
        ) {
          return;
        }
        if (reqId !== reqSeqRef.current) return;
        setLastLatencyMs(Math.round(performance.now() - startedAt));
        const friendlyError = formatApiError(
          err,
          "Không thể kết nối máy chủ kiểm định chính sách. Vui lòng thử lại."
        );
        // INV-02 fail-closed: clear prior answer and open drawer whenever a query fails.
        answerRef.current = null;
        setAnswer(null);
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setErrorMessage(friendlyError);
        resetCase();
      } finally {
        if (activeAbortRef.current === controller) {
          activeAbortRef.current = null;
        }
        if (reqId === reqSeqRef.current) {
          queryBusyRef.current = false;
          setLoading(false);
        }
      }
    },
    [
      allowFuture,
      canPreviewFuture,
      governingDate,
      markAnswerArrived,
      question,
      resetCase,
      scope,
      startLookup,
      taskId,
    ]
  );

  const handleCancelLookup = useCallback(() => {
    if (!activeAbortRef.current && !queryBusyRef.current) return;
    activeAbortRef.current?.abort();
    activeAbortRef.current = null;
    reqSeqRef.current += 1;
    queryBusyRef.current = false;
    setLoading(false);
    setLoadingStep(0);
    const existingAnswer = answerRef.current;
    if (existingAnswer) {
      markAnswerArrived(existingAnswer.task_id);
      if (preLookupEffortPhaseRef.current === "logged") {
        markLogged();
      }
    } else {
      resetCase();
    }
    textareaRef.current?.focus();
  }, [markAnswerArrived, markLogged, resetCase]);

  useEffect(() => {
    if (!loading) return;
    let overlayOpenOnEscape = false;
    const handleEscapeCapture = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      overlayOpenOnEscape = hasOpenOverlayOrListbox();
    };
    const handleEscapeCancel = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const hadOpenOverlay = overlayOpenOnEscape;
      overlayOpenOnEscape = false;
      if (
        event.defaultPrevented ||
        event.isComposing ||
        hadOpenOverlay ||
        hasOpenOverlayOrListbox()
      ) {
        return;
      }
      event.preventDefault();
      handleCancelLookup();
    };
    window.addEventListener("keydown", handleEscapeCapture, true);
    window.addEventListener("keydown", handleEscapeCancel);
    return () => {
      window.removeEventListener("keydown", handleEscapeCapture, true);
      window.removeEventListener("keydown", handleEscapeCancel);
    };
  }, [loading, handleCancelLookup]);

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    void runQuery("ask");
  }

  function handleFormKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.nativeEvent.isComposing) return;
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      if (!loading && question.trim().length >= 2 && !hasPii) {
        void runQuery("ask");
      }
    }
  }

  function handleSelectSample(query: string) {
    setQuestion(query);
    setErrorMessage(null);
    textareaRef.current?.focus();
  }

  const handleOpenEvidence = useCallback((passageId: string, quotedText?: string) => {
    setDrawerHasOpened(true);
    setDrawerPassageId(passageId);
    setDrawerHighlightText(quotedText ?? null);
  }, []);

  const handleCloseEvidence = useCallback(() => {
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
  }, []);

  const handleReferral = useCallback(async () => {
    const current = answerRef.current;
    if (!current || referralBusyRef.current) return;

    const startResetSeq = caseResetSeqRef.current;
    referralBusyRef.current = true;
    setReferralSubmitting(true);
    setErrorMessage(null);

    try {
      const safeTaskId = current.task_id.trim().slice(0, 64) || "TASK-UNKNOWN";
      const rawSummary = normalizeVi(current.original_question).trim().slice(0, 2000);
      const safeSummary =
        rawSummary.length >= 5
          ? rawSummary
          : `Yêu cầu chính sách: ${rawSummary || safeTaskId}`;
      const rawTarget = current.referral_target?.trim() || "policy_owner";
      const normalizedHoldReason = current.hold_reason
        ? normalizeVi(current.hold_reason).trim()
        : "";
      const ticket = await createLocalReferral({
        task_id: safeTaskId,
        answer_package_id: current.answer_id.trim() || undefined,
        owner_role: rawTarget.slice(0, 64),
        target_owner: rawTarget.slice(0, 128),
        policy_family: detectPolicyFamily(current),
        question_summary: safeSummary,
        hold_reason: normalizedHoldReason ? normalizedHoldReason.slice(0, 512) : undefined,
        minimal_context: {
          governing_date: current.governing_date,
          scope: current.scope,
          status: current.status,
        },
      });
      if (startResetSeq !== caseResetSeqRef.current) return;
      showToast({
        tone: "success",
        message: `Đã tạo phiếu chuyển xử lý nội bộ (${ticket.id}).`,
      });
    } catch (err) {
      if (startResetSeq !== caseResetSeqRef.current) return;
      const msg = formatApiError(err, "Không thể tạo phiếu chuyển xử lý. Vui lòng thử lại.");
      setErrorMessage(msg);
      showToast({ tone: "error", message: msg });
    } finally {
      if (startResetSeq === caseResetSeqRef.current) {
        referralBusyRef.current = false;
        setReferralSubmitting(false);
      }
    }
  }, [showToast]);

  const handleKNW01Flag = useCallback(
    async (reason: FeedbackReason, comment: string) => {
      const current = answerRef.current;
      if (!current) return;
      await submitKNW01Flag({
        task_id: current.task_id,
        answer_package_id: current.answer_id,
        reason,
        comment,
      });
      showToast({
        tone: "success",
        message: "Đã ghi nhận phản hồi và chuyển tới Quản lý tri thức.",
      });
    },
    [showToast]
  );

  const handleNewCase = useCallback(() => {
    activeAbortRef.current?.abort();
    activeAbortRef.current = null;
    reqSeqRef.current += 1;
    caseResetSeqRef.current += 1;
    queryBusyRef.current = false;
    referralBusyRef.current = false;
    setReferralSubmitting(false);
    setLoading(false);
    setLoadingStep(0);
    answerRef.current = null;
    setAnswer(null);
    setTaskId(undefined);
    setQuestion("");
    setGoverningDate("");
    setAllowFuture(false);
    setScope(DEFAULT_SCOPE);
    setScopeExpanded(true);
    setShowRawScope(false);
    setErrorMessage(null);
    setLastLatencyMs(null);
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
    effortPhaseRef.current = "idle";
    effortTaskIdRef.current = null;
    preLookupEffortPhaseRef.current = "idle";
    resetCase();
    textareaRef.current?.focus();
  }, [resetCase]);

  const piiMatches = detectSuspectedPii(question);
  const hasPii = piiMatches.length > 0;
  const scopeDims = parseScope(scope);
  const activeScopeSummary = scopeDimensions
    .map((dim) => {
      const val = scopeDims[dim.key];
      if (!val || val === "all") return null;
      const matchedOption = dim.options.find((opt) => opt.value === val);
      return `${dim.label}: ${matchedOption?.label ?? formatScopeValueVi(val)}`;
    })
    .filter((item): item is string => Boolean(item));
  const activeTaskId = answer?.task_id ?? taskId ?? effortTaskId ?? undefined;
  const hasActiveCase = Boolean(answer || activeTaskId || errorMessage);
  const isIndependentEvaluator = Boolean(profile?.roles.includes("independent_evaluator"));

  return (
    <VStack gap={4}>
      <HStack justify="between" align="center" wrap="wrap" gap={2}>
        <HStack align="center" wrap="wrap" gap={2}>
          <Heading level={1}>Tra cứu chính sách</Heading>
          {activeTaskId && <Token label={`Mã ca: ${activeTaskId}`} size="sm" />}
        </HStack>

        <HStack
          align="center"
          wrap="wrap"
          gap={2}
          style={{ fontVariantNumeric: "tabular-nums" }}
        >
          {lastLatencyMs !== null && (
            <StatusBadge
              tone={lastLatencyMs <= 25_000 ? "ok" : "err"}
              label={`Thời gian xử lý: ${(lastLatencyMs / 1000).toFixed(2)}s (mục tiêu ≤ 25s)`}
              dot={false}
              data-testid="workspace-latency-badge"
            />
          )}
          {hasActiveCase && (
            <Button label="Ca mới" variant="secondary" size="sm" onClick={handleNewCase} />
          )}
        </HStack>
      </HStack>

      <div className={styles.workspaceGrid}>
        <Card
          padding={4}
          aria-label="Khung đặt câu hỏi tra cứu"
          className={styles.queryRail}
        >
          <VStack gap={4}>
            <Banner
              status="warning"
              collapsible={false}
              role="note"
              title="Bảo mật thông tin khách hàng"
              description="Không nhập SĐT, email, CCCD/MST hoặc số tài khoản ngân hàng vào câu hỏi."
            />

            <VStack gap={2}>
              <Text type="supporting" weight="semibold" color="secondary">
                Tình huống mẫu thường gặp
              </Text>
              <HStack wrap="wrap" gap={1.5}>
                {SAMPLE_QUESTIONS.map((sample) => (
                  <Button
                    key={sample.label}
                    label={sample.label}
                    variant="secondary"
                    size="sm"
                    isDisabled={loading}
                    onClick={() => handleSelectSample(sample.query)}
                  />
                ))}
              </HStack>
            </VStack>

            <VStack as="form" gap={3} onSubmit={handleAsk} onKeyDown={handleFormKeyDown}>
              <VStack gap={1}>
                <TextArea
                  ref={textareaRef}
                  label="Câu hỏi nghiệp vụ"
                  rows={4}
                  placeholder="Ví dụ: Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?"
                  value={question}
                  onChange={(val) => setQuestion(val)}
                  isRequired
                  maxLength={2000}
                />
                <HStack align="center" gap={1} wrap="wrap">
                  <Text type="supporting" color="secondary">
                    Nhấn
                  </Text>
                  <Kbd keys="Ctrl+Enter" />
                  <Text type="supporting" color="secondary">
                    để tra cứu nhanh.
                  </Text>
                </HStack>
              </VStack>

              {hasPii && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid="client-pii-warning"
                  title={`Phát hiện dữ liệu nhạy cảm (${piiMatches.join(", ")})`}
                  description="Vui lòng ẩn danh trước khi gửi câu hỏi."
                />
              )}

              <Grid columns={{ minWidth: 160 }} gap={3} align="end">
                <DateInput
                  label="Ngày hiệu lực"
                  value={toIsoDateString(governingDate)}
                  onChange={(val) => setGoverningDate(val ?? "")}
                  hasClear
                  placeholder="Chọn ngày"
                />

                {canPreviewFuture && (
                  <CheckboxInput
                    label="Xem trước sắp hiệu lực"
                    value={allowFuture}
                    onChange={(nextChecked) => setAllowFuture(nextChecked)}
                  />
                )}
              </Grid>

              <Collapsible
                isOpen={scopeExpanded}
                onOpenChange={setScopeExpanded}
                data-testid="scope-collapsible"
                trigger={
                  <span
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "flex-start",
                      gap: "2px",
                      textAlign: "start",
                    }}
                  >
                    <Text as="span" type="label" weight="semibold" color="secondary">
                      Phạm vi tra cứu (6 chiều)
                    </Text>
                    {!scopeExpanded && (
                      <Text as="span" type="supporting" color="secondary">
                        {activeScopeSummary.length > 0
                          ? activeScopeSummary.join(" · ")
                          : "Mặc định (Tất cả chi nhánh & nhóm KH)"}
                      </Text>
                    )}
                  </span>
                }
              >
                <VStack gap={2} style={{ paddingTop: "var(--spacing-2)" }}>
                  <HStack justify="end">
                    <Button
                      label={showRawScope ? "Bộ chọn" : "Nhập mã"}
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowRawScope((prev) => !prev)}
                    />
                  </HStack>

                  {showRawScope ? (
                    <TextInput
                      label="Phạm vi tra cứu (6 chiều)"
                      isLabelHidden
                      value={scope}
                      onChange={(val) => setScope(val)}
                      placeholder={DEFAULT_SCOPE}
                    />
                  ) : (
                    <Grid columns={{ minWidth: 140 }} gap={2} data-testid="scope-grid">
                      {scopeDimensions.map((dim) => {
                        const currentVal = scopeDims[dim.key];
                        const hasCurrent = dim.options.some((opt) => opt.value === currentVal);
                        const options = hasCurrent
                          ? dim.options
                          : [
                              ...dim.options,
                              { value: currentVal, label: formatScopeValueVi(currentVal) },
                            ];
                        return (
                          <Selector
                            key={dim.key}
                            label={dim.label}
                            size="sm"
                            options={options}
                            value={currentVal}
                            onChange={(nextVal) => {
                              if (nextVal) {
                                setScope(buildScope({ ...scopeDims, [dim.key]: nextVal }));
                              }
                            }}
                          />
                        );
                      })}
                    </Grid>
                  )}
                </VStack>
              </Collapsible>

              <VStack gap={2}>
                <Button
                  type="submit"
                  label={loading ? "Đang kiểm định..." : "Tra cứu chính sách"}
                  variant="primary"
                  width="100%"
                  isLoading={loading}
                  isDisabled={loading || question.trim().length < 2 || hasPii}
                />

                {answer && activeTaskId && (
                  <Grid columns={2} gap={2}>
                    <Button
                      label="Hỏi tiếp"
                      variant="secondary"
                      width="100%"
                      isDisabled={loading || question.trim().length < 2 || hasPii}
                      onClick={() => void runQuery("follow_up")}
                    />
                    <Button
                      label="Tạo lại"
                      variant="secondary"
                      width="100%"
                      isDisabled={loading || question.trim().length < 2 || hasPii}
                      onClick={() => void runQuery("regenerate")}
                    />
                  </Grid>
                )}
              </VStack>
            </VStack>

            {errorMessage && (
              <Banner
                status="error"
                collapsible={false}
                role="alert"
                title="Lỗi tra cứu"
                description={errorMessage}
              />
            )}

            <Divider />

            <Text type="supporting" color="secondary">
              <Text weight="semibold" color="primary">
                Lưu ý nội bộ:
              </Text>{" "}
              Kết quả chỉ hiển thị sau khi hoàn tất đối soát nguồn hiệu lực (không phát trực tiếp
              từng chữ). Kiểm tra thẩm quyền trước khi thực thi.
            </Text>
          </VStack>
        </Card>

        <VStack
          gap={4}
          as="section"
          aria-label="Kết quả tra cứu chính sách"
          className={styles.answerPane}
        >
          {loading ? (
            <VStack gap={4}>
              <Card
                padding={4}
                aria-live="polite"
                aria-label="Tiến trình kiểm định đồng bộ"
                data-testid="verification-stepper"
              >
                <VStack gap={3}>
                  <HStack justify="between" align="center" wrap="wrap" gap={2}>
                    <Text weight="semibold">
                      Đang kiểm định câu trả lời từ kho chính sách hiệu lực...
                    </Text>
                    <HStack align="center" gap={2}>
                      <Token
                        label={`Bước ${loadingStep + 1}/${VERIFICATION_STEPS.length}`}
                        size="sm"
                        style={{ fontVariantNumeric: "tabular-nums" }}
                      />
                      <Button
                        label="Hủy tra cứu"
                        variant="secondary"
                        size="sm"
                        data-testid="cancel-lookup-button"
                        onClick={handleCancelLookup}
                      />
                    </HStack>
                  </HStack>
                  <Stepper
                    activeStep={loadingStep}
                    orientation="vertical"
                    density="compact"
                    label="Tiến trình kiểm định đồng bộ"
                  >
                    {VERIFICATION_STEPS.map((stepLabel, idx) => (
                      <Step
                        key={stepLabel}
                        step={idx}
                        label={stepLabel}
                        status={idx < loadingStep ? "success" : idx === loadingStep ? "accent" : undefined}
                      />
                    ))}
                  </Stepper>
                </VStack>
              </Card>
              <SkeletonCard lines={4} label="Đang tải tóm tắt hướng dẫn" />
              <SkeletonCard lines={3} label="Đang tải thông số trọng yếu và trích dẫn" />
            </VStack>
          ) : !answer ? (
            errorMessage ? (
              <Card
                variant="red"
                padding={4}
                role="alert"
                data-testid="chat-fail-closed-panel"
              >
                <VStack gap={3}>
                  <VStack gap={1}>
                    <Heading level={2}>
                      Không thể hiển thị kết quả tra cứu (Chế độ an toàn fail-closed)
                    </Heading>
                    <Text as="p">{errorMessage}</Text>
                    <Text as="p" type="supporting" color="secondary">
                      Kết quả trước đó (nếu có) đã được gỡ khỏi màn hình để tránh áp dụng thông tin
                      chưa xác minh. Bạn có thể tra cứu trực tiếp văn bản nguồn, dùng bộ CSV dự
                      phòng hoặc tạo phiếu chuyển xử lý nội bộ.
                    </Text>
                  </VStack>
                  <HStack wrap="wrap" gap={2}>
                    <Button label="Mở Kho nguồn" variant="secondary" size="sm" href="/evidence" />
                    <Button
                      label="Tạo phiếu Chuyển xử lý"
                      variant="primary"
                      size="sm"
                      href="/referrals"
                    />
                  </HStack>
                </VStack>
              </Card>
            ) : (
              <Card padding={6}>
                <EmptyState
                  icon="search"
                  title="Sẵn sàng tra cứu chính sách nội bộ"
                  description="Nhập câu hỏi nghiệp vụ ở khung bên trái hoặc chọn một tình huống mẫu để nhận hướng dẫn kèm thông số chuẩn hóa và trích dẫn nguyên văn."
                  actionLabel="Nhập câu hỏi ngay"
                  onAction={() => textareaRef.current?.focus()}
                />
              </Card>
            )
          ) : (
            <VStack gap={4}>
              <AnswerPackageRenderer
                pkg={answer}
                onKNW01Flag={handleKNW01Flag}
                onReferral={handleReferral}
                referralSubmitting={referralSubmitting}
                onOpenEvidence={handleOpenEvidence}
              />

              {isIndependentEvaluator ? (
                <Card
                  variant="muted"
                  padding={3}
                  aria-label="Phân tách nhiệm vụ đánh giá độc lập"
                  data-testid="effort-bar-sod-notice"
                >
                  <Text type="supporting" color="secondary">
                    Tài khoản Đánh giá độc lập (SoD): chỉ xem kết quả tra cứu, không ghi nhận nhật
                    ký nỗ lực ca.
                  </Text>
                </Card>
              ) : (
                <EffortBar
                  taskId={answer.task_id || effortTaskId || ""}
                  answerPackageId={answer.answer_id}
                  timerStore={effortStore}
                  logged={effortPhase === "logged"}
                  isStale={answer.status === "stale"}
                  onBeforeSubmit={flushAndReadSeconds}
                  onLogged={markLogged}
                  onResetCase={handleNewCase}
                />
              )}
            </VStack>
          )}
        </VStack>
      </div>

      {drawerHasOpened ? (
        <EvidenceDrawer
          passageId={drawerPassageId}
          highlightText={drawerHighlightText}
          allowHistorical={answer?.is_historical}
          onClose={handleCloseEvidence}
        />
      ) : null}
    </VStack>
  );
}
