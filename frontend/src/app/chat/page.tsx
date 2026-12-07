"use client";

/**
 * Chat Workspace (/chat) — Synchronous Policy Lookup, 3-Step Verification Progress,
 * 3-Layer Answer Package, Pilot Effort Bar, and Verbatim Evidence Drawer.
 * Invariants: non-streaming (INV-03), no client persistence (INV-06), 60s STALE verification.
 */

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import AnswerPackageRenderer from "../../components/AnswerPackageRenderer";
import EffortBar from "../../components/EffortBar";
import EvidenceDrawer from "../../components/EvidenceDrawer";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { useToast } from "../../components/ui/ToastProvider";
import { useEffortTimer } from "../../hooks/useEffortTimer";
import {
  ApiError,
  askFollowUpQuestion,
  askPolicyQuestion,
  createLocalReferral,
  formatApiError,
  getStoredUserProfile,
  regenerateAnswerPackage,
  submitKNW01Flag,
  subscribeAuthChange,
  verifyAnswerCurrentState,
  type UserProfile,
} from "../../lib/api";
import { detectSuspectedPii, formatScopeValueVi } from "../../lib/format";
import styles from "../../styles/Workspace.module.css";
import type { AnswerPackage, FeedbackReason, PolicyFamily } from "../../types/answer";

/** Lightweight authoritative status check (0 LLM tokens / 0 AnswerPackage quota). */
const STALE_POLL_INTERVAL_MS = 60_000;

const FUTURE_PREVIEW_ROLES = new Set(["administrator", "steward", "policy_owner"]);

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
  return SCOPE_DIMENSIONS.map((d) => `${d.key}:${dims[d.key]}`).join(";");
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
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const [governingDate, setGoverningDate] = useState("");
  const [scope, setScope] = useState(DEFAULT_SCOPE);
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

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const answerRef = useRef<AnswerPackage | null>(null);
  const reqSeqRef = useRef(0);
  const queryBusyRef = useRef(false);
  const referralBusyRef = useRef(false);
  const activeAbortRef = useRef<AbortController | null>(null);
  answerRef.current = answer;

  useEffect(() => {
    const syncAuth = () => setProfile(getStoredUserProfile());
    syncAuth();
    return subscribeAuthChange(syncAuth);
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

  const checkCitedPassagesStillValid = useCallback(async () => {
    const current = answerRef.current;
    if (!current || current.status === "stale" || current.citations.length === 0) {
      return;
    }
    try {
      const verification = await verifyAnswerCurrentState(current);
      if (answerRef.current?.answer_id !== current.answer_id) return;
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
      if (answerRef.current?.answer_id !== current.answer_id) return;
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
  }, [showToast]);

  useEffect(() => {
    if (pollRef.current) clearInterval(pollRef.current);
    if (answer && answer.status !== "stale" && answer.citations.length > 0) {
      pollRef.current = setInterval(() => {
        void checkCitedPassagesStillValid();
      }, STALE_POLL_INTERVAL_MS);
    }
    const onFocus = () => {
      void checkCitedPassagesStillValid();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void checkCitedPassagesStillValid();
      }
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [answer, checkCitedPassagesStillValid]);

  const runQuery = useCallback(
    async (mode: "ask" | "follow_up" | "regenerate") => {
      const trimmedQuestion = question.trim();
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
    [allowFuture, canPreviewFuture, governingDate, markAnswerArrived, question, resetCase, scope, startLookup, taskId]
  );

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    void runQuery("ask");
  }

  function handleTextareaKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      if (!loading && question.trim().length >= 2) {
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

    referralBusyRef.current = true;
    setReferralSubmitting(true);
    setErrorMessage(null);

    try {
      const rawSummary = current.original_question.trim().slice(0, 200);
      const safeSummary =
        rawSummary.length >= 5
          ? rawSummary
          : `Yêu cầu chính sách: ${rawSummary || current.task_id}`;
      const ownerTarget = current.referral_target ?? "policy_owner";
      const ticket = await createLocalReferral({
        task_id: current.task_id,
        answer_package_id: current.answer_id,
        owner_role: ownerTarget,
        target_owner: ownerTarget,
        policy_family: detectPolicyFamily(current),
        question_summary: safeSummary,
        hold_reason: current.hold_reason ?? undefined,
        minimal_context: {
          governing_date: current.governing_date,
          scope: current.scope,
          status: current.status,
        },
      });
      showToast({
        tone: "success",
        message: `Đã tạo phiếu chuyển xử lý nội bộ (${ticket.id}).`,
      });
    } catch (err) {
      const msg = formatApiError(err, "Không thể tạo phiếu chuyển xử lý. Vui lòng thử lại.");
      setErrorMessage(msg);
      showToast({ tone: "error", message: msg });
    } finally {
      referralBusyRef.current = false;
      setReferralSubmitting(false);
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
    queryBusyRef.current = false;
    if (pollRef.current) clearInterval(pollRef.current);
    setLoading(false);
    setAnswer(null);
    setTaskId(undefined);
    setQuestion("");
    setErrorMessage(null);
    setLastLatencyMs(null);
    setDrawerPassageId(null);
    setDrawerHighlightText(null);
    resetCase();
    textareaRef.current?.focus();
  }, [resetCase]);

  const piiMatches = detectSuspectedPii(question);
  const scopeDims = parseScope(scope);
  const activeTaskId = answer?.task_id ?? taskId ?? effortTaskId ?? undefined;
  const hasActiveCase = Boolean(answer || activeTaskId);
  const isIndependentEvaluator = Boolean(profile?.roles.includes("independent_evaluator"));

  return (
    <div className={styles.workspace}>
      {/* Compact Workspace Header */}
      <header className={styles.panelHeader}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <h1
            style={{
              margin: 0,
              fontSize: 18,
              fontWeight: 700,
              color: "var(--brand-primary)",
              letterSpacing: "-0.01em",
            }}
          >
            Tra cứu chính sách
          </h1>
          {activeTaskId && (
            <span className="ckpa-chip mono" style={{ fontSize: 11.5 }}>
              Mã ca: {activeTaskId}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {lastLatencyMs !== null && (
            <span
              data-testid="workspace-latency-badge"
              className="ckpa-pill mono"
              style={{
                background: lastLatencyMs <= 25_000 ? "var(--ok-bg)" : "var(--err-bg)",
                color: lastLatencyMs <= 25_000 ? "var(--ok-fg)" : "var(--err-fg)",
                border: `1px solid ${lastLatencyMs <= 25_000 ? "var(--ok-border)" : "var(--err-border)"}`,
              }}
            >
              Thời gian xử lý: {(lastLatencyMs / 1000).toFixed(2)}s (mục tiêu ≤ 25s)
            </span>
          )}
          {hasActiveCase && (
            <button
              type="button"
              onClick={handleNewCase}
              className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
            >
              Ca mới
            </button>
          )}
        </div>
      </header>

      <div className={styles.splitGrid}>
        {/* Left Pane: Query Composer */}
        <aside className={`ckpa-card ${styles.leftPane}`}>
          {/* PII Reminder */}
          <div
            role="note"
            style={{
              fontSize: 12,
              color: "var(--warn-fg)",
              background: "var(--warn-bg)",
              border: "1px solid var(--warn-border)",
              borderRadius: "var(--radius-sm)",
              padding: "8px 10px",
              lineHeight: 1.45,
            }}
          >
            <strong>Bảo mật thông tin khách hàng:</strong> Không nhập SĐT, email, CCCD/MST hoặc
            số tài khoản ngân hàng vào câu hỏi.
          </div>

          {/* Quick Prompt Chips */}
          <div style={{ display: "grid", gap: 6 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>
              Tình huống mẫu thường gặp
            </span>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {SAMPLE_QUESTIONS.map((sample) => (
                <button
                  key={sample.label}
                  type="button"
                  className="ckpa-chip"
                  disabled={loading}
                  onClick={() => handleSelectSample(sample.query)}
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  {sample.label}
                </button>
              ))}
            </div>
          </div>

          <form onSubmit={handleAsk} style={{ display: "grid", gap: 12 }}>
            <label style={LABEL_STYLE}>
              <span style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span>Câu hỏi nghiệp vụ</span>
                <span className="mono" style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11.5 }}>
                  {question.length}/2000
                </span>
              </span>
              <textarea
                ref={textareaRef}
                className="ckpa-textarea"
                rows={4}
                placeholder="Ví dụ: Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={handleTextareaKeyDown}
                style={{ resize: "vertical" }}
                required
                minLength={2}
                maxLength={2000}
              />
              <span style={{ fontSize: 11.5, color: "var(--text-muted)", fontWeight: 400 }}>
                Nhấn <kbd className="mono">Ctrl+Enter</kbd> (hoặc <kbd className="mono">⌘+Enter</kbd>) để tra cứu nhanh.
              </span>
            </label>

            {piiMatches.length > 0 && (
              <div
                role="alert"
                data-testid="client-pii-warning"
                style={{
                  fontSize: 12,
                  color: "var(--err-fg)",
                  background: "var(--err-bg)",
                  border: "1px solid var(--err-border)",
                  borderRadius: "var(--radius-sm)",
                  padding: "8px 10px",
                  lineHeight: 1.45,
                }}
              >
                Phát hiện dữ liệu nhạy cảm ({piiMatches.join(", ")}). Vui lòng ẩn danh trước khi gửi
                câu hỏi.
              </div>
            )}

            <div
              style={{
                display: "grid",
                gridTemplateColumns: canPreviewFuture ? "1fr 1fr" : "1fr",
                gap: 8,
              }}
            >
              <label style={LABEL_STYLE}>
                <span>Ngày hiệu lực</span>
                <input
                  className="ckpa-input"
                  type="date"
                  value={governingDate}
                  onChange={(e) => setGoverningDate(e.target.value)}
                />
              </label>

              {canPreviewFuture && (
                <label
                  style={{
                    ...LABEL_STYLE,
                    display: "flex",
                    flexDirection: "row",
                    alignItems: "center",
                    gap: 6,
                    alignSelf: "end",
                    paddingBottom: 9,
                    fontWeight: 500,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={allowFuture}
                    onChange={(e) => setAllowFuture(e.target.checked)}
                  />
                  <span>Xem trước sắp hiệu lực</span>
                </label>
              )}
            </div>

            {/* 6-Dimension Scope Grid (exact 6 native <select> elements) */}
            <div style={{ display: "grid", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--text-secondary)" }}>
                  Phạm vi tra cứu (6 chiều)
                </span>
                <button
                  type="button"
                  className="ckpa-chip"
                  onClick={() => setShowRawScope((prev) => !prev)}
                  style={{ fontSize: 11 }}
                >
                  {showRawScope ? "Bộ chọn" : "Nhập mã"}
                </button>
              </div>

              {showRawScope ? (
                <input
                  className="ckpa-input mono"
                  type="text"
                  value={scope}
                  onChange={(e) => setScope(e.target.value)}
                  placeholder={DEFAULT_SCOPE}
                  aria-label="Phạm vi tra cứu (6 chiều)"
                  style={{ fontSize: 11.5 }}
                />
              ) : (
                <div className="ckpa-scope-grid">
                  {SCOPE_DIMENSIONS.map((dim) => {
                    const currentVal = scopeDims[dim.key];
                    const options = dim.options.includes(currentVal)
                      ? dim.options
                      : [...dim.options, currentVal];
                    return (
                      <label key={dim.key} style={LABEL_STYLE}>
                        <span style={{ fontSize: 11.5 }}>{dim.label}</span>
                        <select
                          className="ckpa-select"
                          value={currentVal}
                          onChange={(e) =>
                            setScope(buildScope({ ...scopeDims, [dim.key]: e.target.value }))
                          }
                          style={{ fontSize: 12.5, padding: "6px 8px" }}
                        >
                          {options.map((opt) => (
                            <option key={opt} value={opt}>
                              {formatScopeValueVi(opt)}
                            </option>
                          ))}
                        </select>
                      </label>
                    );
                  })}
                </div>
              )}
            </div>

            <div style={{ display: "grid", gap: 8, marginTop: 2 }}>
              <button
                type="submit"
                disabled={loading || question.trim().length < 2}
                className="ckpa-btn ckpa-btn-primary"
              >
                {loading ? "Đang kiểm định..." : "Tra cứu chính sách"}
              </button>

              {answer && activeTaskId && (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <button
                    type="button"
                    onClick={() => void runQuery("follow_up")}
                    disabled={loading || question.trim().length < 2}
                    className="ckpa-btn ckpa-btn-secondary"
                  >
                    Hỏi tiếp
                  </button>
                  <button
                    type="button"
                    onClick={() => void runQuery("regenerate")}
                    disabled={loading || question.trim().length < 2}
                    className="ckpa-btn ckpa-btn-secondary"
                  >
                    Tạo lại
                  </button>
                </div>
              )}
            </div>
          </form>

          {errorMessage && (
            <div
              role="alert"
              style={{
                padding: "9px 11px",
                background: "var(--err-bg)",
                border: "1px solid var(--err-border)",
                color: "var(--err-fg)",
                borderRadius: "var(--radius-sm)",
                fontSize: 12.5,
                lineHeight: 1.45,
              }}
            >
              {errorMessage}
            </div>
          )}

          <p
            style={{
              margin: 0,
              paddingTop: 10,
              borderTop: "1px solid var(--border-subtle)",
              fontSize: 11.5,
              color: "var(--text-muted)",
              lineHeight: 1.5,
            }}
          >
            <strong>Lưu ý nội bộ:</strong> Kết quả chỉ hiển thị sau khi hoàn tất đối soát nguồn hiệu
            lực (không phát trực tiếp từng chữ). Kiểm tra thẩm quyền trước khi thực thi.
          </p>
        </aside>

        {/* Right Pane: Loading Stepper + Skeleton, EmptyState, or 3-Layer Answer + EffortBar */}
        <section className={styles.rightPane} aria-label="Kết quả tra cứu chính sách">
          {loading ? (
            <>
              <div
                className={styles.stepper}
                aria-live="polite"
                aria-label="Tiến trình kiểm định đồng bộ"
                data-testid="verification-stepper"
              >
                <div className={styles.panelHeader}>
                  <span style={{ fontSize: 13, fontWeight: 700, color: "var(--brand-primary)" }}>
                    Đang kiểm định câu trả lời từ kho chính sách hiệu lực...
                  </span>
                  <span className="ckpa-chip mono" style={{ fontSize: 11.5 }}>
                    Bước {loadingStep + 1}/{VERIFICATION_STEPS.length}
                  </span>
                </div>
                <ol className={styles.stepperList}>
                  {VERIFICATION_STEPS.map((label, idx) => {
                    const isDone = idx < loadingStep;
                    const isActive = idx === loadingStep;
                    const itemClass = [
                      styles.stepItem,
                      isDone ? styles.stepDone : "",
                      isActive ? styles.stepActive : "",
                    ]
                      .filter(Boolean)
                      .join(" ");
                    return (
                      <li
                        key={label}
                        className={itemClass}
                        aria-current={isActive ? "step" : undefined}
                      >
                        <span className={styles.stepDot} aria-hidden="true" />
                        <span>{label}</span>
                      </li>
                    );
                  })}
                </ol>
              </div>
              <SkeletonCard lines={4} label="Đang tải tóm tắt hướng dẫn" />
              <SkeletonCard lines={3} label="Đang tải thông số trọng yếu và trích dẫn" />
            </>
          ) : !answer ? (
            errorMessage ? (
              <section
                role="alert"
                data-testid="chat-fail-closed-panel"
                className="ckpa-card"
                style={{
                  display: "grid",
                  gap: 12,
                  background: "var(--err-bg)",
                  borderColor: "var(--err-border)",
                  color: "var(--err-fg)",
                }}
              >
                <div style={{ display: "grid", gap: 4 }}>
                  <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700 }}>
                    Không thể hiển thị kết quả tra cứu (Chế độ an toàn fail-closed)
                  </h2>
                  <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.5 }}>{errorMessage}</p>
                  <p style={{ margin: 0, fontSize: 12.5, lineHeight: 1.5 }}>
                    Kết quả trước đó (nếu có) đã được gỡ khỏi màn hình để tránh áp dụng thông tin
                    chưa xác minh. Bạn có thể tra cứu trực tiếp văn bản nguồn, dùng bộ CSV dự phòng
                    hoặc tạo phiếu chuyển xử lý nội bộ.
                  </p>
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  <Link href="/evidence" className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm">
                    Mở Kho nguồn
                  </Link>
                  <Link href="/referrals" className="ckpa-btn ckpa-btn-primary ckpa-btn-sm">
                    Tạo phiếu Chuyển xử lý
                  </Link>
                </div>
              </section>
            ) : (
              <EmptyState
                icon="search"
                title="Sẵn sàng tra cứu chính sách nội bộ"
                description="Nhập câu hỏi nghiệp vụ ở khung bên trái hoặc chọn một tình huống mẫu để nhận hướng dẫn kèm thông số chuẩn hóa và trích dẫn nguyên văn."
                actionLabel="Nhập câu hỏi ngay"
                onAction={() => textareaRef.current?.focus()}
              />
            )
          ) : (
            <>
              <AnswerPackageRenderer
                pkg={answer}
                onKNW01Flag={handleKNW01Flag}
                onReferral={handleReferral}
                referralSubmitting={referralSubmitting}
                onOpenEvidence={handleOpenEvidence}
              />

              {isIndependentEvaluator ? (
                <section
                  className={styles.effortSaved}
                  aria-label="Phân tách nhiệm vụ đánh giá độc lập"
                  data-testid="effort-bar-sod-notice"
                >
                  <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                    Tài khoản Đánh giá độc lập (SoD): chỉ xem kết quả tra cứu, không ghi nhận nhật ký nỗ lực ca.
                  </span>
                </section>
              ) : (
                <EffortBar
                  taskId={answer.task_id || effortTaskId || ""}
                  answerPackageId={answer.answer_id}
                  lookupSeconds={lookupSeconds}
                  verifySeconds={verifySeconds}
                  logged={effortPhase === "logged"}
                  isStale={answer.status === "stale"}
                  onBeforeSubmit={flushAndReadSeconds}
                  onLogged={markLogged}
                  onResetCase={handleNewCase}
                />
              )}
            </>
          )}
        </section>
      </div>

      <EvidenceDrawer
        passageId={drawerPassageId}
        highlightText={drawerHighlightText}
        allowHistorical={answer?.is_historical}
        onClose={handleCloseEvidence}
      />
    </div>
  );
}

const LABEL_STYLE: CSSProperties = {
  display: "grid",
  gap: 4,
  fontSize: 12.5,
  fontWeight: 600,
  color: "var(--text-secondary)",
};
