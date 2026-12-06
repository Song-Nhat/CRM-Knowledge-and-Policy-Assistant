"use client";

/**
 * CKPA-91 · G2-AC01 · feat/CKPA-91-answer-pkg-o1-flag-fields
 * Chat (Workspace Nhân viên) — AnswerPackageRenderer + Non-streaming + STALE check
 */

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import AnswerPackageRenderer from "../../components/AnswerPackageRenderer";
import EvidenceDrawer from "../../components/EvidenceDrawer";
import {
  ApiError,
  askFollowUpQuestion,
  askPolicyQuestion,
  createLocalReferral,
  formatApiError,
  regenerateAnswerPackage,
  submitKNW01Flag,
  verifyAnswerCurrentState,
} from "../../lib/api";
import type { AnswerPackage, FeedbackReason, PolicyFamily } from "../../types/answer";

/** Lightweight authoritative status check (0 LLM tokens / 0 AnswerPackage quota). */
const STALE_POLL_INTERVAL_MS = 60_000;

const DEFAULT_SCOPE =
  "company:SN;branch:all;role:sales;customer_category:all;product:all;transaction_scope:all";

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
    options: ["sales", "cs", "warranty", "manager", "all"],
    defaultValue: "sales",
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
    options: ["all", "software", "hardware", "service"],
    defaultValue: "all",
  },
  {
    key: "transaction_scope",
    label: "Phạm vi GD",
    options: ["all", "quote", "discount", "warranty", "data_export"],
    defaultValue: "all",
  },
];

const SCOPE_OPTION_LABELS: Record<string, string> = {
  all: "Tất cả",
  sales: "Kinh doanh",
  cs: "Chăm sóc KH",
  warranty: "Bảo hành",
  manager: "Quản lý",
  software: "Phần mềm",
  hardware: "Phần cứng",
  service: "Dịch vụ",
  quote: "Báo giá",
  discount: "Chiết khấu",
  data_export: "Xuất dữ liệu",
};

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

function detectClientPii(text: string): string[] {
  const hits: string[] = [];
  if (/(?:\+84|0)(?:3|5|7|8|9)\d{8}\b/.test(text)) hits.push("SĐT");
  if (/\b[\w.+-]+@[\w-]+\.[\w.-]+\b/.test(text)) hits.push("Email");
  if (/\b\d{9}(?:\d{3})?\b/.test(text)) hits.push("CCCD/CMND");
  return hits;
}

const SAMPLE_QUESTIONS: { label: string; query: string }[] = [
  {
    label: "Chiết khấu 12% B2B",
    query: "Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?",
  },
  {
    label: "Bảo hành 7 ngày",
    query: "Quy trình bảo hành đổi trả sản phẩm lỗi trong 7 ngày như thế nào?",
  },
  {
    label: "Bảo mật TTKH",
    query: "Nhân viên bán hàng cần lưu ý gì khi xử lý thông tin cá nhân khách hàng?",
  },
];

const LOADING_STEPS = [
  "1. Kiểm tra quyền & phạm vi",
  "2. Truy xuất nguồn hiệu lực",
  "3. Trích xuất thông tin trọng yếu",
  "4. Kiểm chứng câu trả lời",
];

export default function ChatWorkspacePage() {
  const [question, setQuestion] = useState("");
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const [governingDate, setGoverningDate] = useState("");
  const [scope, setScope] = useState(DEFAULT_SCOPE);
  const [showRawScope, setShowRawScope] = useState(false);
  const [allowFuture, setAllowFuture] = useState(false);
  const [drawerPassageId, setDrawerPassageId] = useState<string | null>(null);

  const [answer, setAnswer] = useState<AnswerPackage | null>(null);
  const [loading, setLoading] = useState(false);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);

  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const answerRef = useRef<AnswerPackage | null>(null);
  const reqSeqRef = useRef(0);
  answerRef.current = answer;

  const checkCitedPassagesStillValid = useCallback(async () => {
    const current = answerRef.current;
    if (!current || current.status === "stale" || current.citations.length === 0) {
      return;
    }
    try {
      const verification = await verifyAnswerCurrentState(current);
      if (!verification.is_valid || verification.stale) {
        setAnswer((prev) =>
          prev
            ? {
                ...prev,
                status: "stale",
                citations: [],
                verbatim_quotes: [],
                critical_fields: [],
                hold_reason:
                  verification.errors.join(" ") ||
                  "Nguồn chính sách đã thay đổi trong lúc trang đang mở.",
              }
            : null
        );
        setStatusNote(
          "Cảnh báo: Nguồn chính sách hoặc quyền truy cập đã thay đổi. Không sử dụng hướng dẫn cũ."
        );
      }
    } catch (err) {
      const message =
        err instanceof ApiError && err.status === 409
          ? "Nguồn chính sách vừa bị thu hồi (HTTP 409)."
          : "Không thể xác minh trạng thái nguồn hiện tại.";
      setAnswer((prev) =>
        prev
          ? {
              ...prev,
              status: "stale",
              citations: [],
              verbatim_quotes: [],
              critical_fields: [],
              hold_reason: message,
            }
          : null
      );
      setStatusNote(`Cảnh báo: ${message} Tạm ngưng sử dụng hướng dẫn cũ.`);
    }
  }, []);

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
    window.addEventListener("focus", onFocus);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      window.removeEventListener("focus", onFocus);
    };
  }, [answer, checkCitedPassagesStillValid]);

  async function runQuery(mode: "ask" | "follow_up" | "regenerate") {
    if (!question.trim()) return;
    const reqId = ++reqSeqRef.current;
    setLoading(true);
    setStatusNote(null);
    const startedAt = performance.now();
    const payload = {
      question,
      task_id: mode === "ask" ? undefined : taskId,
      governing_date: governingDate || undefined,
      scope,
      allow_future_preview: allowFuture,
    };
    try {
      const pkg =
        mode === "follow_up"
          ? await askFollowUpQuestion(payload)
          : mode === "regenerate"
          ? await regenerateAnswerPackage(payload)
          : await askPolicyQuestion(payload);
      if (reqId !== reqSeqRef.current) return;
      setLastLatencyMs(Math.round(performance.now() - startedAt));
      setAnswer(pkg);
      setTaskId(pkg.task_id);
    } catch (err) {
      if (reqId !== reqSeqRef.current) return;
      setLastLatencyMs(Math.round(performance.now() - startedAt));
      setStatusNote(formatApiError(err, "Không thể kết nối máy chủ kiểm chứng."));
    } finally {
      if (reqId === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    void runQuery("ask");
  }

  const handleReferral = useCallback(async () => {
    const current = answerRef.current;
    if (!current) return;
    const policyFamily = detectPolicyFamily(current);
    try {
      const ticket = await createLocalReferral({
        task_id: current.task_id,
        answer_package_id: current.answer_id,
        target_owner: current.referral_target ?? "policy_owner",
        policy_family: policyFamily,
        question_summary: current.original_question.slice(0, 200),
      });
      setStatusNote(`Đã tạo phiếu chuyển xử lý nội bộ: ${ticket.id}`);
    } catch (err) {
      setStatusNote(formatApiError(err, "Lỗi tạo phiếu chuyển xử lý."));
    }
  }, []);

  const handleKNW01Flag = useCallback(async (reason: FeedbackReason, comment: string) => {
    const current = answerRef.current;
    if (!current) return;
    await submitKNW01Flag({
      task_id: current.task_id,
      answer_package_id: current.answer_id,
      reason,
      comment,
    });
    setStatusNote("Đã gửi phản hồi tới quản lý tri thức.");
  }, []);

  function handleNewQuestion() {
    reqSeqRef.current += 1;
    if (pollRef.current) clearInterval(pollRef.current);
    setLoading(false);
    setAnswer(null);
    setTaskId(undefined);
    setQuestion("");
    setStatusNote(null);
    setLastLatencyMs(null);
  }

  const isStatusError =
    statusNote != null &&
    (statusNote.includes("Cảnh báo") ||
      statusNote.includes("STALE") ||
      statusNote.includes("Lỗi") ||
      statusNote.startsWith("API ") ||
      statusNote.includes("Không thể") ||
      statusNote.includes("Bạn không có quyền") ||
      statusNote.includes("Phiên đăng nhập") ||
      statusNote.includes("Hệ thống đang đạt giới hạn"));
  const piiMatches = detectClientPii(question);
  const scopeDims = parseScope(scope);

  return (
    <div className="ckpa-split">
      {/* Left: Query Composer */}
      <aside className="ckpa-card" style={{ display: "grid", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h1 style={{ fontSize: 15, fontWeight: 700, margin: 0 }}>Tra cứu chính sách</h1>
          {taskId && (
            <span className="ckpa-chip mono" style={{ fontSize: 11 }}>
              {taskId}
            </span>
          )}
        </div>

        {/* PII Notice */}
        <div
          role="note"
          style={{
            fontSize: 12,
            color: "var(--warn-fg)",
            background: "var(--warn-bg)",
            border: "1px solid var(--warn-border)",
            borderRadius: "var(--radius-sm)",
            padding: "6px 10px",
          }}
        >
          <strong>Bảo mật thông tin:</strong> Không nhập SĐT, email, CCCD/MST, STK ngân hàng vào câu
          hỏi.
        </div>

        {/* 3 Sample Question Chips */}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          {SAMPLE_QUESTIONS.map((sample) => (
            <button
              key={sample.label}
              type="button"
              className="ckpa-chip"
              onClick={() => setQuestion(sample.query)}
              style={{ borderColor: "var(--border-subtle)" }}
            >
              {sample.label}
            </button>
          ))}
        </div>

        <form onSubmit={handleAsk} style={{ display: "grid", gap: 10 }}>
          <label style={LABEL_STYLE}>
            <span style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Câu hỏi</span>
              <span className="mono" style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                {question.length}/2000
              </span>
            </span>
            <textarea
              className="ckpa-input"
              rows={4}
              placeholder="Ví dụ: Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              style={{ resize: "vertical" }}
              required
              maxLength={2000}
            />
          </label>

          {piiMatches.length > 0 && (
            <div
              role="alert"
              data-testid="client-pii-warning"
              style={{
                fontSize: 12,
                color: "var(--danger-fg)",
                background: "var(--danger-bg)",
                border: "1px solid var(--danger-border)",
                borderRadius: "var(--radius-sm)",
                padding: "6px 10px",
              }}
            >
              Phát hiện dữ liệu nhạy cảm ({piiMatches.join(", ")}). Vui lòng ẩn danh trước khi gửi.
            </div>
          )}

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <label style={LABEL_STYLE}>
              <span>Ngày chi phối</span>
              <input
                className="ckpa-input"
                type="date"
                value={governingDate}
                onChange={(e) => setGoverningDate(e.target.value)}
              />
            </label>

            <label
              style={{
                ...LABEL_STYLE,
                display: "flex",
                flexDirection: "row",
                alignItems: "center",
                gap: 6,
                alignSelf: "end",
                paddingBottom: 8,
                fontWeight: 500,
              }}
            >
              <input
                type="checkbox"
                checked={allowFuture}
                onChange={(e) => setAllowFuture(e.target.checked)}
              />
              <span>Xem trước tương lai</span>
            </label>
          </div>

          <div style={{ display: "grid", gap: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--text-secondary)" }}>
                Phạm vi tra cứu (6 tiêu chí)
              </span>
              <button
                type="button"
                className="ckpa-chip"
                onClick={() => setShowRawScope((prev) => !prev)}
                style={{ cursor: "pointer", fontSize: 11 }}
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
                aria-label="Phạm vi tra cứu (6 tiêu chí)"
                style={{ fontSize: 11.5 }}
              />
            ) : (
              <div className="ckpa-scope-grid">
                {SCOPE_DIMENSIONS.map((dim) => (
                  <label key={dim.key} style={LABEL_STYLE}>
                    <span style={{ fontSize: 11 }}>{dim.label}</span>
                    <select
                      className="ckpa-input"
                      value={scopeDims[dim.key]}
                      onChange={(e) =>
                        setScope(buildScope({ ...scopeDims, [dim.key]: e.target.value }))
                      }
                      style={{ fontSize: 12, padding: "5px 8px" }}
                    >
                      {dim.options.map((opt) => (
                        <option key={opt} value={opt}>
                          {SCOPE_OPTION_LABELS[opt] ?? opt}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
            )}
          </div>

          <div style={{ display: "grid", gap: 6, marginTop: 2 }}>
            <button type="submit" disabled={loading} className="ckpa-btn ckpa-btn-primary">
              {loading ? "Đang kiểm chứng..." : "Tra cứu chính sách"}
            </button>

            {answer && taskId && (
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                <button
                  type="button"
                  onClick={() => void runQuery("follow_up")}
                  disabled={loading}
                  className="ckpa-btn ckpa-btn-secondary"
                >
                  Hỏi tiếp
                </button>
                <button
                  type="button"
                  onClick={() => void runQuery("regenerate")}
                  disabled={loading}
                  className="ckpa-btn ckpa-btn-secondary"
                >
                  Tạo lại
                </button>
              </div>
            )}

            {answer && (
              <button
                type="button"
                onClick={handleNewQuestion}
                className="ckpa-btn ckpa-btn-secondary"
              >
                Câu hỏi mới
              </button>
            )}
          </div>
        </form>

        {loading && (
          <div
            role="status"
            style={{
              padding: "8px 10px",
              borderRadius: "var(--radius-sm)",
              background: "var(--info-bg)",
              border: "1px solid var(--info-border)",
              color: "var(--info-fg)",
              fontSize: 12,
              display: "grid",
              gap: 2,
            }}
          >
            {LOADING_STEPS.map((step) => (
              <div key={step}>{step}</div>
            ))}
          </div>
        )}

        {statusNote && (
          <p
            role="status"
            style={{
              margin: 0,
              padding: "8px 10px",
              background: isStatusError ? "var(--danger-bg)" : "var(--ok-bg)",
              border: `1px solid ${isStatusError ? "var(--danger-border)" : "var(--ok-border)"}`,
              color: isStatusError ? "var(--danger-fg)" : "var(--ok-fg)",
              borderRadius: "var(--radius-sm)",
              fontSize: 12.5,
            }}
          >
            {statusNote}
          </p>
        )}

        <p
          style={{
            margin: 0,
            paddingTop: 10,
            borderTop: "1px solid var(--border-subtle)",
            fontSize: 11.5,
            color: "var(--text-muted)",
          }}
        >
          <strong>Lưu ý:</strong> Hướng dẫn nội bộ — kiểm tra nguồn hiện hành và thẩm quyền trước
          khi thực thi.
        </p>
      </aside>

      {/* Right: Answer Package */}
      <section style={{ minWidth: 0, display: "grid", gap: 10 }}>
        {lastLatencyMs !== null && (
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <span
              data-testid="workspace-latency-badge"
              className="ckpa-pill mono"
              style={{
                background: lastLatencyMs <= 25_000 ? "var(--ok-bg)" : "var(--danger-bg)",
                color: lastLatencyMs <= 25_000 ? "var(--ok-fg)" : "var(--danger-fg)",
              }}
            >
              Thời gian xử lý: {(lastLatencyMs / 1000).toFixed(2)}s (mục tiêu ≤ 25s)
            </span>
          </div>
        )}
        {!answer ? (
          <div
            className="ckpa-card"
            style={{
              borderStyle: "dashed",
              borderColor: "var(--border-strong)",
              background: "var(--bg-surface)",
              padding: "40px 24px",
              textAlign: "center",
              color: "var(--text-muted)",
            }}
          >
            Nhập câu hỏi hoặc chọn mẫu bên trái để xem câu trả lời kèm trích dẫn nguồn.
          </div>
        ) : (
          <AnswerPackageRenderer
            pkg={answer}
            onKNW01Flag={handleKNW01Flag}
            onReferral={handleReferral}
            onOpenEvidence={setDrawerPassageId}
          />
        )}
      </section>

      <EvidenceDrawer
        passageId={drawerPassageId}
        allowHistorical={answer?.is_historical}
        onClose={() => setDrawerPassageId(null)}
      />
    </div>
  );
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

const LABEL_STYLE: React.CSSProperties = {
  display: "grid",
  gap: 4,
  fontSize: 12.5,
  fontWeight: 600,
  color: "var(--text-secondary)",
};
