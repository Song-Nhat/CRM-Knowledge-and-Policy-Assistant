"use client";

/**
 * Chat Workspace (/chat) — Centered Single-Column AI Assistant Canvas (Astryx, Icon-First).
 * Preserves INV-02 (fail-closed clear), INV-03 (non-streaming 3-step verification),
 * INV-06 (shared 60s + focus/visibility revalidation), and 3-Layer RFP AnswerPackage.
 */

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { ChatComposer } from "@astryxdesign/core/Chat";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import AnswerPackageRenderer from "../../components/AnswerPackageRenderer";
import { ChatDatePopover } from "../../components/chat/ChatDatePopover";
import {
  ChatScopePopover,
  type ScopeDimensionOption,
  type ScopeDimKey,
} from "../../components/chat/ChatScopePopover";
import { SyncVerificationStepper } from "../../components/chat/SyncVerificationStepper";
import EffortBar from "../../components/EffortBar";
import EvidenceDrawer from "../../components/EvidenceDrawer";
import { PlusIcon, RefreshIcon } from "../../components/icons";
import { useToast } from "../../components/ui/ToastProvider";
import { useEffortTimer } from "../../hooks/useEffortTimer";
import { useStaleRevalidation, type RevalidationContext } from "../../hooks/useStaleRevalidation";
import {
  ApiError,
  askFollowUpQuestion,
  askPolicyQuestion,
  createLocalReferral,
  formatApiError,
  getSelectionScopeOptions,
  getStoredUserProfile,
  regenerateAnswerPackage,
  submitKNW01Flag,
  subscribeAuthChange,
  verifyAnswerCurrentState,
  type UserProfile,
} from "../../lib/api";
import {
  detectSuspectedPii,
  formatScopeValueVi,
  formatVnDate,
  normalizeVi,
  SCOPE_DIMENSION_LABELS_VI,
} from "../../lib/format";
import type { AnswerPackage, FeedbackReason, PolicyFamily } from "../../types/answer";

const FUTURE_PREVIEW_ROLES = new Set(["administrator", "steward", "policy_owner"]);

const STALE_GUIDANCE_MESSAGE =
  "Nội dung hướng dẫn trước đó đã bị vô hiệu hóa vì nguồn chính sách vừa thay đổi hoặc bị thu hồi. Vui lòng tạo lại câu trả lời để kiểm tra nguồn hiệu lực hiện tại.";

const DEFAULT_SCOPE_DIMS: Record<ScopeDimKey, string> = {
  company: "SN",
  branch: "all",
  role: "all",
  customer_category: "all",
  product: "all",
  transaction_scope: "all",
};

const SCOPE_DIM_KEYS: ScopeDimKey[] = [
  "company",
  "branch",
  "role",
  "customer_category",
  "product",
  "transaction_scope",
];

const DEFAULT_SCOPE = SCOPE_DIM_KEYS.map((k) => `${k}:${DEFAULT_SCOPE_DIMS[k]}`).join(";");

/** Minimal fallback option lists until GET /api/v1/selection/scope-options hydrates. */
function buildFallbackScopeDimensions(): ScopeDimensionOption[] {
  return SCOPE_DIM_KEYS.map((key) => {
    const def = DEFAULT_SCOPE_DIMS[key];
    const baseValues = key === "company" ? ["SN", "all"] : ["all"];
    return {
      key,
      label: SCOPE_DIMENSION_LABELS_VI[key] ?? key,
      defaultValue: def,
      options: baseValues.map((val) => ({ value: val, label: formatScopeValueVi(val) })),
    };
  });
}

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

function parseScope(scopeStr: string): Record<ScopeDimKey, string> {
  const result: Record<ScopeDimKey, string> = { ...DEFAULT_SCOPE_DIMS };
  for (const part of scopeStr.split(";")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const sepIdx = trimmed.indexOf(":");
    if (sepIdx <= 0) continue;
    const key = trimmed.slice(0, sepIdx).trim() as ScopeDimKey;
    const val = trimmed.slice(sepIdx + 1).trim();
    if (key in result && val) {
      result[key] = val;
    }
  }
  return result;
}

function buildScope(dims: Record<ScopeDimKey, string>): string {
  return SCOPE_DIM_KEYS.map((key) => `${key}:${dims[key]}`).join(";");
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
    taskId: effortTaskId,
    phase: effortPhase,
    lookupSeconds,
    verifySeconds,
    startLookup,
    markAnswerArrived,
    markLogged,
    flushAndReadSeconds,
    resetCase,
  } = useEffortTimer();
  const effortPhaseRef = useRef(effortPhase);
  const effortTaskIdRef = useRef(effortTaskId);
  effortPhaseRef.current = effortPhase;
  effortTaskIdRef.current = effortTaskId;

  const [question, setQuestion] = useState("");
  const [submittedQuestion, setSubmittedQuestion] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const [followUpMode, setFollowUpMode] = useState(false);
  const [governingDate, setGoverningDate] = useState("");
  const [scope, setScope] = useState(DEFAULT_SCOPE);
  const [scopeDimensions, setScopeDimensions] = useState<ScopeDimensionOption[]>(() =>
    buildFallbackScopeDimensions()
  );
  const [showRawScope, setShowRawScope] = useState(false);
  const [allowFuture, setAllowFuture] = useState(false);

  const [drawerPassageId, setDrawerPassageId] = useState<string | null>(null);
  const [drawerHighlightText, setDrawerHighlightText] = useState<string | null>(null);

  const [answer, setAnswer] = useState<AnswerPackage | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);
  const [referralSubmitting, setReferralSubmitting] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);

  const answerRef = useRef<AnswerPackage | null>(null);
  const reqSeqRef = useRef(0);
  const caseResetSeqRef = useRef(0);
  const queryBusyRef = useRef(false);
  const referralBusyRef = useRef(false);
  const activeAbortRef = useRef<AbortController | null>(null);
  answerRef.current = answer;

  useEffect(() => {
    const syncAuth = () => setProfile(getStoredUserProfile());
    syncAuth();
    return subscribeAuthChange(syncAuth);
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
        // Keep minimal fallback if scope-options endpoint is unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const canPreviewFuture = Boolean(
    profile?.roles.some((role) => FUTURE_PREVIEW_ROLES.has(role))
  );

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

  // Advance 3-step INV-03 synchronous verification progress indicator smoothly over elapsed time.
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

  // Shared INV-06 active-view stale revalidation (60s + focus + visibilitychange).
  const checkCitedPassagesStillValid = useCallback(
    async (ctx: RevalidationContext) => {
      const current = answerRef.current;
      if (!current || current.status === "stale" || current.citations.length === 0) {
        return;
      }
      try {
        const verification = await verifyAnswerCurrentState(current);
        if (ctx.isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        if (!verification.is_valid || verification.stale) {
          const reason =
            verification.errors.join(" ") ||
            "Nguồn chính sách đã thay đổi trong lúc trang đang mở.";
          setDrawerPassageId(null);
          setDrawerHighlightText(null);
          setAnswer((prev) =>
            prev && prev.answer_id === current.answer_id
              ? {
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
                }
              : prev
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
        if (ctx.isCancelled() || answerRef.current?.answer_id !== current.answer_id) return;
        const message =
          err instanceof ApiError && err.status === 409
            ? "Nguồn chính sách vừa bị thu hồi (HTTP 409)."
            : "Không thể xác minh trạng thái nguồn hiện tại.";
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setAnswer((prev) =>
          prev && prev.answer_id === current.answer_id
            ? {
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
                hold_reason: message,
              }
            : prev
        );
        setErrorMessage(`${message} Tạm ngưng sử dụng hướng dẫn cũ và tra cứu lại.`);
      }
    },
    [showToast]
  );

  useStaleRevalidation({
    enabled: Boolean(answer && answer.status !== "stale" && answer.citations.length > 0),
    onRevalidate: checkCitedPassagesStillValid,
  });

  const runQuery = useCallback(
    async (mode: "ask" | "follow_up" | "regenerate", explicitQuestion?: string) => {
      const rawText = explicitQuestion !== undefined ? explicitQuestion : question;
      const trimmedQuestion = rawText.trim().slice(0, 2000);
      if (trimmedQuestion.length < 2 || queryBusyRef.current) return;
      queryBusyRef.current = true;

      const reqId = ++reqSeqRef.current;
      const continuingTaskId =
        mode === "ask"
          ? undefined
          : taskId ?? answerRef.current?.task_id ?? effortTaskIdRef.current ?? undefined;

      if (mode === "ask" && effortPhaseRef.current === "verify") {
        resetCase();
      }
      startLookup(continuingTaskId);

      setSubmittedQuestion(trimmedQuestion);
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
        setAnswer(pkg);
        setTaskId(pkg.task_id);
        setFollowUpMode(true);
        setQuestion("");
        markAnswerArrived(pkg.task_id);
      } catch (err) {
        if ((err instanceof Error && err.name === "AbortError") || controller.signal.aborted) {
          return;
        }
        if (reqId !== reqSeqRef.current) return;
        setLastLatencyMs(Math.round(performance.now() - startedAt));
        const friendlyError = formatApiError(
          err,
          "Không thể kết nối máy chủ kiểm định chính sách. Vui lòng thử lại."
        );
        // INV-02 fail-closed: clear prior answer and open drawer whenever a query fails.
        setAnswer(null);
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
        setErrorMessage(friendlyError);
        setFollowUpMode(false);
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

  const handleStopQuery = useCallback(() => {
    activeAbortRef.current?.abort();
    activeAbortRef.current = null;
    queryBusyRef.current = false;
    setLoading(false);
    setLoadingStep(0);
  }, []);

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
    setSubmittedQuestion(null);
    setTaskId(undefined);
    setFollowUpMode(false);
    setQuestion("");
    setGoverningDate("");
    setAllowFuture(false);
    setScope(DEFAULT_SCOPE);
    setShowRawScope(false);
    setErrorMessage(null);
    setLastLatencyMs(null);
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
    effortPhaseRef.current = "idle";
    effortTaskIdRef.current = null;
    resetCase();
  }, [resetCase]);

  // Global keyboard shortcuts: Alt+N (new case), Esc (close EvidenceDrawer).
  useEffect(() => {
    const onGlobalKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.altKey && !event.ctrlKey && !event.metaKey && event.key.toLowerCase() === "n") {
        event.preventDefault();
        handleNewCase();
        return;
      }
      if (event.key === "Escape" && drawerPassageId) {
        setDrawerPassageId(null);
        setDrawerHighlightText(null);
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [drawerPassageId, handleNewCase]);

  const handleComposerSubmit = useCallback(
    (value: string) => {
      const mode = followUpMode && Boolean(taskId ?? answerRef.current?.task_id) ? "follow_up" : "ask";
      void runQuery(mode, value);
    },
    [followUpMode, runQuery, taskId]
  );

  const handleComposerKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        if (!loading && question.trim().length >= 2) {
          handleComposerSubmit(question);
        }
      }
    },
    [handleComposerSubmit, loading, question]
  );

  const handleOpenEvidence = useCallback((passageId: string, quotedText?: string) => {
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

  const handleRegenerate = useCallback(() => {
    const current = answerRef.current;
    const regenQuestion = question.trim() || current?.original_question || submittedQuestion || "";
    if (regenQuestion.trim().length < 2) return;
    void runQuery("regenerate", regenQuestion);
  }, [question, runQuery, submittedQuestion]);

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

  const scopeDims = useMemo(() => parseScope(scope), [scope]);
  const nonDefaultScopeChips = useMemo(
    () =>
      SCOPE_DIM_KEYS.filter((key) => scopeDims[key] !== DEFAULT_SCOPE_DIMS[key]).map((key) => ({
        key,
        label: `${SCOPE_DIMENSION_LABELS_VI[key] ?? key}: ${formatScopeValueVi(scopeDims[key])}`,
      })),
    [scopeDims]
  );

  const piiMatches = detectSuspectedPii(question);
  const activeTaskId = answer?.task_id ?? taskId ?? effortTaskId ?? undefined;
  const hasActiveCase = Boolean(answer || activeTaskId || errorMessage || loading);
  const isIndependentEvaluator = Boolean(profile?.roles.includes("independent_evaluator"));
  const displayedUserQuestion = answer?.original_question ?? submittedQuestion;

  const hasDrawerChips =
    nonDefaultScopeChips.length > 0 ||
    Boolean(governingDate) ||
    allowFuture ||
    (followUpMode && Boolean(activeTaskId)) ||
    piiMatches.length > 0;

  const isIdle = !loading && !answer && !errorMessage;

  const commandBar = (
    <VStack onKeyDown={handleComposerKeyDown} width="100%">
      <ChatComposer
        value={question}
        onChange={(val) => setQuestion(val.slice(0, 2000))}
        onSubmit={handleComposerSubmit}
        onStop={handleStopQuery}
        isStopShown={loading}
        elevation="low"
        placeholder={
          followUpMode && activeTaskId
            ? "Đặt câu hỏi làm rõ tiếp theo cho ca hiện tại..."
            : "Nhập câu hỏi chính sách cần đối chiếu (ví dụ: Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?)"
        }
        drawer={
          hasDrawerChips ? (
            <VStack gap={2}>
              {piiMatches.length > 0 && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid="client-pii-warning"
                  title={`Phát hiện dữ liệu nhạy cảm (${piiMatches.join(", ")})`}
                  description="Vui lòng ẩn danh SĐT, email hoặc CCCD/MST trước khi gửi câu hỏi (SEC 02)."
                />
              )}

              <HStack wrap="wrap" align="center" gap={1.5}>
                {followUpMode && activeTaskId && (
                  <Token
                    label={`Hỏi tiếp ca: ${activeTaskId}`}
                    size="sm"
                    color="blue"
                    onRemove={() => setFollowUpMode(false)}
                  />
                )}
                {governingDate && (
                  <Token
                    label={`Ngày: ${formatVnDate(governingDate)}`}
                    size="sm"
                    color="teal"
                    onRemove={() => setGoverningDate("")}
                  />
                )}
                {allowFuture && (
                  <Token
                    label="Xem trước hiệu lực"
                    size="sm"
                    color="orange"
                    onRemove={() => setAllowFuture(false)}
                  />
                )}
                {nonDefaultScopeChips.map((chip) => (
                  <Token
                    key={chip.key}
                    label={chip.label}
                    size="sm"
                    onRemove={() =>
                      setScope(
                        buildScope({
                          ...scopeDims,
                          [chip.key]: DEFAULT_SCOPE_DIMS[chip.key],
                        })
                      )
                    }
                  />
                ))}
              </HStack>
            </VStack>
          ) : undefined
        }
        footerActions={
          <HStack align="center" gap={1}>
            <ChatScopePopover
              scope={scope}
              defaultScope={DEFAULT_SCOPE}
              scopeDims={scopeDims}
              scopeDimensions={scopeDimensions}
              showRawScope={showRawScope}
              onChangeScope={setScope}
              onChangeDimension={(key, value) =>
                setScope(buildScope({ ...scopeDims, [key]: value }))
              }
              onToggleRawScope={setShowRawScope}
              canPreviewFuture={canPreviewFuture}
              allowFuture={allowFuture}
              onChangeAllowFuture={setAllowFuture}
              onResetScope={() => {
                setScope(DEFAULT_SCOPE);
                setAllowFuture(false);
                setShowRawScope(false);
              }}
              activeFilterCount={nonDefaultScopeChips.length}
              isDisabled={loading}
            />

            <ChatDatePopover
              governingDate={governingDate}
              onChangeGoverningDate={setGoverningDate}
              isDisabled={loading}
            />

            <InfoTip
              label="Quy định bảo mật thông tin khách hàng (SEC 02)"
              content="Không nhập SĐT, email, CCCD/MST hoặc số tài khoản ngân hàng vào câu hỏi. Kết quả chỉ hiển thị sau khi đối soát đồng bộ nguồn hiệu lực (stream=false)."
            />

            {answer && activeTaskId && !loading && (
              <IconButton
                icon={<Icon icon={RefreshIcon} size="sm" />}
                variant="ghost"
                size="sm"
                label="Tạo lại câu trả lời với nguồn mới nhất"
                tooltip="Tạo lại câu trả lời hiện tại"
                onClick={handleRegenerate}
              />
            )}
          </HStack>
        }
        sendActions={
          <HStack align="center" gap={1.5}>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {question.length}/2000
            </Text>
            <Kbd keys="Ctrl+Enter" />
          </HStack>
        }
      />
    </VStack>
  );

  return (
    <VStack
      maxWidth={isIdle ? 840 : 1040}
      width="100%"
      gap={4}
      style={{ marginInline: "auto", paddingTop: isIdle ? "var(--spacing-6)" : undefined }}
    >
      <style>{`
        @media (prefers-reduced-motion: no-preference) {
          @keyframes ckpaTurnEnter {
            from {
              opacity: 0;
              transform: translateY(8px);
            }
            to {
              opacity: 1;
              transform: translateY(0);
            }
          }
          .ckpa-turn-enter {
            animation: ckpaTurnEnter var(--duration-medium, 220ms) var(--ease-entrance, ease-out) both;
          }
        }
      `}</style>

      {isIdle ? (
        /* Centered Perplexity-style Intelligent Policy Assistant Hero */
        <VStack gap={5} width="100%" as="section" aria-label="Tra cứu chính sách nội bộ">
          <VStack gap={1.5} align="center" style={{ textAlign: "center" }}>
            <Heading level={1}>Trợ lý chính sách nội bộ</Heading>
            <Text as="p" type="supporting" color="secondary">
              Đối soát đồng bộ kho văn bản hiệu lực · Kết luận 3 lớp kèm trích dẫn gốc
            </Text>
          </VStack>

          {commandBar}

          <VStack gap={2} align="center">
            <Text type="supporting" color="secondary">
              Tình huống tra cứu nhanh
            </Text>
            <HStack justify="center" wrap="wrap" gap={2}>
              {SAMPLE_QUESTIONS.map((sample) => (
                <Button
                  key={sample.label}
                  label={sample.label}
                  variant="secondary"
                  size="sm"
                  icon={<Icon icon="search" size="xsm" />}
                  isDisabled={loading}
                  onClick={() => {
                    setQuestion(sample.query);
                    setErrorMessage(null);
                  }}
                />
              ))}
            </HStack>
          </VStack>
        </VStack>
      ) : (
        /* Active Decision Dossier Workspace: Command Bar on Top -> 3-Layer Dossier Below */
        <>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack align="center" wrap="wrap" gap={2}>
              <Heading level={1}>Trợ lý chính sách</Heading>
              {activeTaskId && <Token label={`Ca: ${activeTaskId}`} size="sm" />}
            </HStack>

            <HStack align="center" wrap="wrap" gap={1.5}>
              {lastLatencyMs !== null && (
                <Tooltip
                  content={`Thời gian phản hồi đồng bộ: ${(lastLatencyMs / 1000).toFixed(2)}s (mục tiêu ≤ 25s, không streaming)`}
                >
                  <Token
                    label={`${(lastLatencyMs / 1000).toFixed(1)}s`}
                    size="sm"
                    color={lastLatencyMs <= 25_000 ? "green" : "red"}
                    icon={<Icon icon="clock" size="xsm" />}
                    data-testid="workspace-latency-badge"
                  />
                </Tooltip>
              )}
              {hasActiveCase && (
                <Button
                  label="Ca mới"
                  variant="secondary"
                  size="sm"
                  icon={<Icon icon={PlusIcon} size="sm" />}
                  tooltip="Bắt đầu ca tra cứu mới (Alt+N)"
                  onClick={handleNewCase}
                />
              )}
            </HStack>
          </HStack>

          {commandBar}

          <VStack
            gap={3}
            as="section"
            aria-label="Hồ sơ kết quả đối soát chính sách"
            className="ckpa-turn-enter"
          >
            {loading ? (
              <Card padding={4}>
                <VStack gap={3}>
                  {displayedUserQuestion && (
                    <Text type="supporting" color="secondary">
                      Đang đối soát: {normalizeVi(displayedUserQuestion)}
                    </Text>
                  )}
                  <SyncVerificationStepper activeStep={loadingStep} />
                </VStack>
              </Card>
            ) : errorMessage && !answer ? (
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
                      Kết quả trước đó (nếu có) đã được gỡ khỏi màn hình để tránh áp dụng
                      thông tin chưa xác minh. Bạn có thể tra cứu trực tiếp tại Kho nguồn
                      hoặc tạo phiếu chuyển xử lý nội bộ.
                    </Text>
                  </VStack>
                  <HStack wrap="wrap" gap={2}>
                    <Button
                      label="Mở Kho nguồn"
                      variant="secondary"
                      size="sm"
                      href="/evidence"
                    />
                    <Button
                      label="Tạo phiếu Chuyển xử lý"
                      variant="primary"
                      size="sm"
                      href="/referrals"
                    />
                  </HStack>
                </VStack>
              </Card>
            ) : answer ? (
              <VStack gap={3}>
                {errorMessage && (
                  <Banner
                    status="warning"
                    collapsible={false}
                    role="alert"
                    title="Cảnh báo trạng thái nguồn"
                    description={errorMessage}
                  />
                )}

                <AnswerPackageRenderer
                  pkg={answer}
                  onKNW01Flag={handleKNW01Flag}
                  onReferral={handleReferral}
                  onRegenerate={handleRegenerate}
                  referralSubmitting={referralSubmitting}
                  regenerating={loading}
                  onOpenEvidence={handleOpenEvidence}
                />

                <EffortBar
                  taskId={answer.task_id || effortTaskId || ""}
                  answerPackageId={answer.answer_id}
                  lookupSeconds={lookupSeconds}
                  verifySeconds={verifySeconds}
                  logged={effortPhase === "logged"}
                  isStale={answer.status === "stale"}
                  isIndependentEvaluator={isIndependentEvaluator}
                  onBeforeSubmit={flushAndReadSeconds}
                  onLogged={markLogged}
                  onResetCase={handleNewCase}
                />
              </VStack>
            ) : null}
          </VStack>
        </>
      )}

      <EvidenceDrawer
        passageId={drawerPassageId}
        highlightText={drawerHighlightText}
        allowHistorical={answer?.is_historical}
        onClose={handleCloseEvidence}
      />
    </VStack>
  );
}
