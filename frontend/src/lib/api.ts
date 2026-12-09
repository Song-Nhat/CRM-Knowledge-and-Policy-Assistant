/**
 * CKPA-91 · G2-AC01 — API client synced with FastAPI /api/v1 endpoints.
 * Assignee: [S3] Phạm Lương Yến Nhi
 */
import type {
  AdminOpsSummary,
  AnswerPackage,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  CustomerContextO1,
  DocumentLineageResponse,
  EmergencyDisableState,
  FeedbackCandidateItem,
  KNW01FlagRequest,
  LifecycleTransitionResponse,
  OpenExportBundle,
  PassageSummary,
  PilotArm,
  PilotEffortCreateRequest,
  PilotEffortListResponse,
  PilotEffortLogItem,
  PilotEffortOutcome,
  PolicyFamily,
  PolicyLifecycleStatus,
  QuarantineItem,
  ReferralItem,
  RetrievalSearchRequest,
  SnapshotAgeResponse,
  UnansweredTopicCount,
} from "../types/answer";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://127.0.0.1:8000";

const AUTH_TOKEN_KEY = "ckpa_access_token";
const AUTH_PROFILE_KEY = "ckpa_user_profile";
const AUTH_EXPIRED_KEY = "ckpa_session_expired";
const AUTH_EVENT_NAME = "ckpa-auth-change";

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
}

export interface UserProfile {
  user_id: string;
  email: string;
  roles: string[];
  company: string;
  branch: string;
  allowed_audiences: string[];
}

function notifyAuthChange(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_EVENT_NAME));
  }
}

export function getStoredAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function getStoredUserProfile(): UserProfile | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(AUTH_PROFILE_KEY);
    return raw ? (JSON.parse(raw) as UserProfile) : null;
  } catch {
    return null;
  }
}

export function clearStoredAuth(reason?: "expired"): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(AUTH_TOKEN_KEY);
    window.sessionStorage.removeItem(AUTH_PROFILE_KEY);
    if (reason === "expired") {
      window.sessionStorage.setItem(AUTH_EXPIRED_KEY, "1");
    } else {
      window.sessionStorage.removeItem(AUTH_EXPIRED_KEY);
    }
  } catch {
    // ignore storage errors
  }
  notifyAuthChange();
}

export function consumeSessionExpiredFlag(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const expired = window.sessionStorage.getItem(AUTH_EXPIRED_KEY) === "1";
    if (expired) {
      window.sessionStorage.removeItem(AUTH_EXPIRED_KEY);
    }
    return expired;
  } catch {
    return false;
  }
}

export function subscribeAuthChange(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(AUTH_EVENT_NAME, listener);
  return () => window.removeEventListener(AUTH_EVENT_NAME, listener);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** Format API errors into clean, user-friendly Vietnamese messages without raw JSON dumps. */
export function formatApiError(
  err: unknown,
  fallback = "Đã có lỗi xảy ra. Vui lòng thử lại."
): string {
  if (err instanceof ApiError) {
    const rawBody = err.message.replace(/^API \d+:\s*/, "").trim();
    let parsedDetail: string | null = null;
    let errorCode: string | null = null;
    if (rawBody) {
      try {
        const parsed = JSON.parse(rawBody) as {
          detail?: unknown;
          error_code?: unknown;
          message?: unknown;
          reason?: unknown;
          error?: unknown;
        };
        if (typeof parsed.error_code === "string" && parsed.error_code.trim()) {
          errorCode = parsed.error_code.trim();
        }
        const detail = parsed.detail !== undefined ? parsed.detail : parsed;
        if (typeof detail === "string" && detail.trim()) {
          parsedDetail = detail.trim();
        } else if (Array.isArray(detail)) {
          const messages = detail
            .map((item) => {
              if (typeof item === "string" && item.trim()) return item.trim();
              if (item && typeof item === "object") {
                const obj = item as Record<string, unknown>;
                for (const key of ["msg", "message", "reason", "error"] as const) {
                  if (typeof obj[key] === "string" && obj[key].trim()) {
                    return obj[key].trim();
                  }
                }
              }
              return null;
            })
            .filter((msg): msg is string => Boolean(msg));
          if (messages.length > 0) {
            parsedDetail = messages.join("; ");
          }
        } else if (detail && typeof detail === "object") {
          const obj = detail as Record<string, unknown>;
          if (!errorCode && typeof obj.error_code === "string" && obj.error_code.trim()) {
            errorCode = obj.error_code.trim();
          }
          for (const key of ["message", "reason", "error", "detail"] as const) {
            if (typeof obj[key] === "string" && obj[key].trim()) {
              parsedDetail = obj[key].trim();
              break;
            }
          }
        }
      } catch {
        // Non-JSON error body: do not expose raw payloads
      }
    }

    const detailLower = (parsedDetail ?? "").toLowerCase();
    const codeUpper = (errorCode ?? "").toUpperCase();

    if (err.status === 401) {
      if (parsedDetail) {
        return `Xác thực không thành công: ${parsedDetail}`;
      }
      return "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.";
    }
    if (err.status === 403) {
      if (codeUpper === "FUTURE_PREVIEW_FORBIDDEN" || detailLower.includes("future_preview")) {
        return "Chỉ Quản trị viên, Quản trị tri thức hoặc Chủ chính sách mới được xem trước chính sách sắp hiệu lực.";
      }
      if (detailLower.includes("self-approval")) {
        return "Không được tự phê duyệt hoặc tự đóng phiếu chuyển xử lý do chính bạn tạo.";
      }
      if (codeUpper === "O1_OPTION_DISABLED_IN_BASE_SCOPE" || detailLower.includes("o1_option")) {
        return "Tùy chọn nhập ngữ cảnh CRM (Option O1) đang tắt trong Phạm vi chuẩn (Base Scope).";
      }
      return parsedDetail
        ? `Không đủ quyền thực hiện thao tác: ${parsedDetail}`
        : "Bạn không có quyền thực hiện thao tác này.";
    }
    if (err.status === 429) {
      const isQuota =
        codeUpper === "QUOTA_EXCEEDED" ||
        /\b(quota|package|llm|token|budget)\b|ngân sách|hạn mức tháng/i.test(parsedDetail ?? "");
      if (isQuota) {
        return parsedDetail
          ? `Đã vượt hạn mức ngân sách/sử dụng tháng: ${parsedDetail}`
          : "Hệ thống đã đạt hạn mức gói trả lời hoặc ngân sách LLM trong tháng. Vui lòng liên hệ Quản trị viên.";
      }
      return parsedDetail
        ? `Đã đạt giới hạn phiên đồng thời: ${parsedDetail}`
        : "Hệ thống đang đạt giới hạn phiên đồng thời. Vui lòng đăng xuất bớt phiên khác hoặc thử lại sau.";
    }
    if (err.status === 409) {
      const isWithdrawn =
        codeUpper === "POLICY_WITHDRAWN" ||
        /withdrawn|tombston|thu hồi/i.test(parsedDetail ?? "");
      if (isWithdrawn) {
        if (parsedDetail && /^tài liệu đã bị thu hồi/i.test(parsedDetail)) {
          return parsedDetail;
        }
        return parsedDetail
          ? `Tài liệu đã bị thu hồi: ${parsedDetail}`
          : "Tài liệu đã bị thu hồi và không còn hiệu lực. Vui lòng kiểm tra lại nguồn hiện hành.";
      }
      return parsedDetail
        ? `Xung đột dữ liệu hoặc trạng thái: ${parsedDetail}`
        : "Xảy ra xung đột dữ liệu hoặc trạng thái tài liệu. Vui lòng kiểm tra lại.";
    }
    if (err.status === 503) {
      return parsedDetail
        ? `Dịch vụ tạm ngưng (fail-closed): ${parsedDetail}. Vui lòng dùng Kho nguồn hoặc Chuyển xử lý.`
        : "Hệ thống tạm ngưng hoặc đang khóa khẩn cấp (fail-closed). Vui lòng tra cứu tại Kho nguồn hoặc tạo phiếu Chuyển xử lý.";
    }
    if (parsedDetail) {
      return parsedDetail;
    }
    return fallback;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const token = path === "/identity/token" ? null : getStoredAccessToken();
  const response = await fetch(`${API_BASE}/api/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (response.status === 401 && path !== "/identity/token" && path !== "/identity/logout") {
    if (!token || token === getStoredAccessToken()) {
      clearStoredAuth("expired");
    }
  }
  if (!response.ok) {
    const text = await response.text();
    throw new ApiError(response.status, `API ${response.status}: ${text}`);
  }
  return (await response.json()) as T;
}

/** Best-effort backend revocation without mutating local storage (avoids clearing a newer token on 401). */
async function revokeTokenBestEffort(token: string): Promise<void> {
  try {
    await fetch(`${API_BASE}/api/v1/identity/logout`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
    });
  } catch {
    // Ignore network/expiry errors on best-effort revocation
  }
}

/** Exchange an OIDC/SSO assertion for an env-bound JWT and load user profile (SEC 01). */
export async function exchangeToken(idToken: string): Promise<UserProfile> {
  const previousToken = getStoredAccessToken();
  const payload = JSON.stringify({ id_token: idToken.trim() });
  const postToken = () =>
    requestJson<AuthTokenResponse>("/identity/token", {
      method: "POST",
      body: payload,
    });

  let tokenRes: AuthTokenResponse;
  let previousRevoked = false;
  try {
    tokenRes = await postToken();
  } catch (err) {
    if (err instanceof ApiError && err.status === 429 && previousToken) {
      await revokeTokenBestEffort(previousToken);
      previousRevoked = true;
      try {
        tokenRes = await postToken();
      } catch (retryErr) {
        clearStoredAuth();
        throw retryErr;
      }
    } else {
      throw err;
    }
  }

  if (typeof window !== "undefined") {
    window.sessionStorage.setItem(AUTH_TOKEN_KEY, tokenRes.access_token);
    window.sessionStorage.removeItem(AUTH_EXPIRED_KEY);
  }
  if (previousToken && !previousRevoked && previousToken !== tokenRes.access_token) {
    await revokeTokenBestEffort(previousToken);
  }
  try {
    const profile = await requestJson<UserProfile>("/identity/me");
    if (typeof window !== "undefined") {
      window.sessionStorage.setItem(AUTH_PROFILE_KEY, JSON.stringify(profile));
    }
    notifyAuthChange();
    return profile;
  } catch (err) {
    await logoutSession();
    throw err;
  }
}

/** Fetch current authenticated profile from backend. */
export async function getMyProfile(): Promise<UserProfile> {
  return requestJson<UserProfile>("/identity/me");
}

/** Revoke active JWT and release session slot on backend, then clear local storage. */
export async function logoutSession(): Promise<void> {
  try {
    if (getStoredAccessToken()) {
      await requestJson<{ status?: string }>("/identity/logout", { method: "POST" });
    }
  } catch {
    // Always clear client token even if backend token already expired
  } finally {
    clearStoredAuth();
  }
}

export interface AnswerQueryPayload {
  question: string;
  task_id?: string;
  governing_date?: string;
  scope?: string;
  allow_future_preview?: boolean;
  o1_context?: CustomerContextO1 | null;
}

/** Synchronous verified Q&A endpoint; never streams unverified LLM tokens. */
export async function askPolicyQuestion(
  payload: AnswerQueryPayload,
  signal?: AbortSignal
): Promise<AnswerPackage> {
  return requestJson<AnswerPackage>("/answer", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

/** Clarified follow-up preserving original task_id. */
export async function askFollowUpQuestion(
  payload: AnswerQueryPayload,
  signal?: AbortSignal
): Promise<AnswerPackage> {
  return requestJson<AnswerPackage>("/answer/follow-up", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

/** Regenerate AnswerPackage preserving task_id after source updates/clarification. */
export async function regenerateAnswerPackage(
  payload: AnswerQueryPayload,
  signal?: AbortSignal
): Promise<AnswerPackage> {
  return requestJson<AnswerPackage>("/answer/regenerate", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

/**
 * KNW 01 — Gắn cờ báo lỗi câu trả lời (sai/thiếu ngoại lệ/thiếu căn cứ).
 * Queued as feedback_candidate for Steward & Owner review (never auto-updates rules, KNW 06).
 */
export async function submitKNW01Flag(payload: KNW01FlagRequest): Promise<FeedbackCandidateItem> {
  return requestJson<FeedbackCandidateItem>("/feedback", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Alias kept for backward compatibility. */
export const submitFeedback = submitKNW01Flag;

export async function createLocalReferral(payload: {
  task_id: string;
  answer_package_id?: string;
  owner_role?: string | null;
  target_owner: string;
  policy_family: PolicyFamily;
  question_summary: string;
  minimal_context?: Record<string, string>;
  hold_reason?: string | null;
}): Promise<ReferralItem> {
  return requestJson<ReferralItem>("/referral", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listLocalReferrals(): Promise<ReferralItem[]> {
  return requestJson<ReferralItem[]>("/referral");
}

/** Update a local referral status with owner response or closure note (KNW 05). */
export async function updateLocalReferral(
  referralId: string,
  payload: {
    status: "referred" | "owner_responded" | "closed";
    owner_response?: string;
    resolution_note?: string;
  }
): Promise<ReferralItem> {
  return requestJson<ReferralItem>(`/referral/${encodeURIComponent(referralId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function getAdminOpsSummary(): Promise<AdminOpsSummary> {
  return requestJson<AdminOpsSummary>("/admin/ops-summary");
}

/** Execute an auditable KNW 03 policy lifecycle state transition. */
export async function transitionPolicyLifecycle(
  policyVersionId: string,
  payload: { target_status: PolicyLifecycleStatus; reason: string }
): Promise<LifecycleTransitionResponse> {
  return requestJson<LifecycleTransitionResponse>(
    `/admin/policies/${encodeURIComponent(policyVersionId)}/transition`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Inspect OPS 05 emergency disable & manual fallback state. */
export async function getEmergencyDisableState(): Promise<EmergencyDisableState> {
  return requestJson<EmergencyDisableState>("/admin/emergency-disable");
}

/** Toggle OPS 05 emergency assistant disable mode while preserving manual CSV fallback. */
export async function setEmergencyDisable(payload: {
  disabled: boolean;
  reason: string;
}): Promise<EmergencyDisableState> {
  return requestJson<EmergencyDisableState>("/admin/emergency-disable", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** List KNW 04 source/lifecycle change impact reports and stale-answer counts. */
export async function listChangeImpacts(
  policyVersionId?: string,
  limit = 50
): Promise<ChangeImpactReportItem[]> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (policyVersionId?.trim()) {
    qs.set("policy_version_id", policyVersionId.trim());
  }
  return requestJson<ChangeImpactReportItem[]>(`/admin/change-impacts?${qs.toString()}`);
}

export async function withdrawPolicyImmediately(
  policyVersionId: string,
  reason: string
): Promise<{ status: PolicyLifecycleStatus; stale_answers_marked: number }> {
  return requestJson(`/admin/policies/${encodeURIComponent(policyVersionId)}/withdraw`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/**
 * Evidence Viewer — Fetch passage guarded by RBAC audience & withdrawal checks (403/409).
 */
export async function getPassageById(
  passageId: string,
  allowHistorical = false
): Promise<PassageSummary> {
  const qs = allowHistorical ? "?allow_historical=true" : "";
  return requestJson<PassageSummary>(`/knowledge/passages/${encodeURIComponent(passageId)}${qs}`);
}

export interface SearchPassagesOptions {
  topK?: number;
  statuses?: PolicyLifecycleStatus[];
  governingDate?: string;
  scopeFilter?: string;
  allowHistorical?: boolean;
  allowFuturePreview?: boolean;
}

/** Search curated knowledge passages for direct lookup in the Evidence Viewer (supports 7-state filtering). */
export async function searchPassages(
  query: string,
  topKOrOptions: number | SearchPassagesOptions = 8,
  statuses?: PolicyLifecycleStatus[]
): Promise<{ passages: PassageSummary[]; total_candidates_filtered: number }> {
  const opts: SearchPassagesOptions =
    typeof topKOrOptions === "number"
      ? { topK: topKOrOptions, statuses }
      : { ...topKOrOptions, statuses: topKOrOptions.statuses ?? statuses };

  const body: RetrievalSearchRequest = {
    query,
    top_k: opts.topK ?? 8,
    ...(opts.statuses && opts.statuses.length > 0 ? { statuses: opts.statuses } : {}),
    ...(opts.governingDate ? { governing_date: opts.governingDate } : {}),
    ...(opts.scopeFilter ? { scope_filter: opts.scopeFilter } : {}),
    ...(opts.allowHistorical !== undefined ? { allow_historical: opts.allowHistorical } : {}),
    ...(opts.allowFuturePreview !== undefined
      ? { allow_future_preview: opts.allowFuturePreview }
      : {}),
  };

  return requestJson<{ passages: PassageSummary[]; total_candidates_filtered: number }>(
    "/retrieval/search",
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
}

export async function verifyAnswerCurrentState(answer: AnswerPackage): Promise<{
  is_valid: boolean;
  stale: boolean;
  verified_citations_count: number;
  errors: string[];
  active_view_refresh_interval_seconds: number;
}> {
  return requestJson<{
    is_valid: boolean;
    stale: boolean;
    verified_citations_count: number;
    errors: string[];
    active_view_refresh_interval_seconds: number;
  }>("/validation/verify", {
    method: "POST",
    body: JSON.stringify({
      answer_id: answer.answer_id,
      citations: answer.citations.map((citation) => ({
        passage_id: citation.passage_id,
        document_id: citation.document_id,
        document_version_id: citation.document_version_id,
        quoted_text: citation.quoted_text,
      })),
      allow_historical: answer.is_historical,
      allow_future_preview: answer.is_future_preview,
    }),
  });
}

/**
 * Document version lineage guarded by audience & unpublished status filtering.
 */
export async function getDocumentLineage(documentId: string): Promise<DocumentLineageResponse> {
  return requestJson<DocumentLineageResponse>(
    `/knowledge/documents/${encodeURIComponent(documentId)}/lineage`
  );
}

/** Current corpus snapshot freshness telemetry. */
export async function getSnapshotAge(): Promise<SnapshotAgeResponse> {
  return requestJson<SnapshotAgeResponse>("/knowledge/snapshot-age");
}

/** KNW 01 / KNW 06 feedback candidates queue. */
export async function listFeedbackCandidates(): Promise<FeedbackCandidateItem[]> {
  return requestJson<FeedbackCandidateItem[]>("/feedback/candidates");
}

/** Anonymous aggregated unanswered topics (suppressed until k=5). */
export async function listUnansweredTopics(): Promise<UnansweredTopicCount[]> {
  return requestJson<UnansweredTopicCount[]>("/feedback/unanswered-topics");
}

/** Monthly usage & cost meter (OPS 06). */
export async function getMonthlyCostMeter(): Promise<CostMeterSummary> {
  return requestJson<CostMeterSummary>("/audit/cost-meter");
}

/** Open non-proprietary exit/handover bundle metadata (OPS 08). */
export async function exportOpenHandover(): Promise<OpenExportBundle> {
  return requestJson<OpenExportBundle>("/audit/export-open");
}

/** Quarantined CSV rows awaiting steward remediation. */
export async function listQuarantineItems(): Promise<QuarantineItem[]> {
  return requestJson<QuarantineItem[]>("/ingestion/quarantine");
}

/** Upload CSV + manifest for Base Scope 2-CSV ingestion. */
export async function importCsvBatch(params: {
  sourceType: "passages" | "critical_fields";
  batchType: "full_snapshot" | "delta";
  idempotencyKey: string;
  file: File;
  manifestFile: File;
}): Promise<CsvValidationReport> {
  const qs = new URLSearchParams({
    source_type: params.sourceType,
    batch_type: params.batchType,
    idempotency_key: params.idempotencyKey,
  });
  const form = new FormData();
  form.append("file", params.file);
  form.append("manifest_file", params.manifestFile);

  const token = getStoredAccessToken();
  const response = await fetch(`${API_BASE}/api/v1/ingestion/csv/import?${qs.toString()}`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    body: form,
  });
  if (response.status === 401 && (!token || token === getStoredAccessToken())) {
    clearStoredAuth("expired");
  }
  if (!response.ok) {
    const text = await response.text();
    throw new ApiError(response.status, `API ${response.status}: ${text}`);
  }
  return (await response.json()) as CsvValidationReport;
}

export interface PilotEffortFilterParams {
  date_from?: string;
  date_to?: string;
  outcome?: PilotEffortOutcome;
  pilot_arm?: PilotArm;
  limit?: number;
}

function buildEffortQueryString(params?: PilotEffortFilterParams): string {
  if (!params) return "";
  const qs = new URLSearchParams();
  if (params.date_from?.trim()) qs.set("date_from", params.date_from.trim());
  if (params.date_to?.trim()) qs.set("date_to", params.date_to.trim());
  if (params.outcome) qs.set("outcome", params.outcome);
  if (params.pilot_arm) qs.set("pilot_arm", params.pilot_arm);
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  const serialized = qs.toString();
  return serialized ? `?${serialized}` : "";
}

/** Log pilot lookup/verify/rework effort for a single policy lookup case. */
export async function createPilotEffortLog(
  payload: PilotEffortCreateRequest
): Promise<PilotEffortLogItem> {
  return requestJson<PilotEffortLogItem>("/audit/effort-logs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** List pilot effort logs and aggregated KPI summary. */
export async function listPilotEffortLogs(
  params?: PilotEffortFilterParams
): Promise<PilotEffortListResponse> {
  const qs = buildEffortQueryString(params);
  return requestJson<PilotEffortListResponse>(`/audit/effort-logs${qs}`);
}

/** Download pilot effort logs as UTF-8 CSV using the active Bearer token. */
export async function downloadPilotEffortCsv(
  params?: Omit<PilotEffortFilterParams, "limit">
): Promise<Blob> {
  const qs = buildEffortQueryString(params);
  const token = getStoredAccessToken();
  const response = await fetch(`${API_BASE}/api/v1/audit/effort-logs/export.csv${qs}`, {
    method: "GET",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  if (response.status === 401 && (!token || token === getStoredAccessToken())) {
    clearStoredAuth("expired");
  }
  if (!response.ok) {
    const text = await response.text();
    throw new ApiError(response.status, `API ${response.status}: ${text}`);
  }
  return await response.blob();
}
