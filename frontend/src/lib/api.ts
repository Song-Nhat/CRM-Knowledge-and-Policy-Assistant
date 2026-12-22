/**
 * CKPA-91 · G2-AC01 — API client synced with FastAPI /api/v1 endpoints.
 * Assignee: [S3] Phạm Lương Yến Nhi
 */
import type {
  AdminOpsSummary,
  AnnexBHandlingResult,
  AnnexBReferralRequest,
  AnswerPackage,
  AnswerTelemetry,
  AuditLogItem,
  AuthorityEntryResponse,
  ChangeImpactReportItem,
  CostMeterSummary,
  CriticalFieldItem,
  CsvValidationReport,
  CurationExportResponse,
  CustomerContextO1,
  DevUserItem,
  DocumentLineageResponse,
  EmergencyDisableState,
  EvalPartition,
  EvaluationCaseResultResponse,
  EvaluationRunCreateRequest,
  EvaluationRunResponse,
  FeedbackCandidateItem,
  FeedbackReason,
  HealthLiveResponse,
  HealthReadyResponse,
  IamEnvironmentStatusResponse,
  IdentityUserCreateRequest,
  IdentityUserItem,
  IdentityUserListResponse,
  IdentityUserRolesUpdateRequest,
  IdentityUserStatusRequest,
  IdentityUserUpdateRequest,
  InstantWithdrawalResponse,
  KNW01FlagRequest,
  LifecycleTransitionResponse,
  ManualCsvFallbackDataset,
  OpenExportBundle,
  PassageSummary,
  PermissionCheckResponse,
  PilotArm,
  PilotEffortCreateRequest,
  PilotEffortListResponse,
  PilotEffortLogItem,
  PilotEffortOutcome,
  PolicyFamily,
  PolicyLifecycleStatus,
  QuarantineItem,
  ReferralItem,
  ReferralStatus,
  RetrievalSearchRequest,
  RetrievalSearchResponse,
  ScopeOptionsResponse,
  SelectionHealthResponse,
  SelectionResult,
  SelectionRunRequest,
  SnapshotAgeResponse,
  SystemUserRole,
  ThresholdCheckRequest,
  ThresholdCheckResponse,
  UnansweredTopicCount,
  UptimeProbeResponse,
  VectorReindexResponse,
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

function clearStoredAuth(reason?: "expired"): void {
  invalidateEmergencyDisableCache();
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

const DEFAULT_REQUEST_TIMEOUT_MS = 45_000;
const UPLOAD_REQUEST_TIMEOUT_MS = 60_000;

export interface ApiErrorOptions {
  errorCode?: string | null;
  requestId?: string | null;
  isNetworkError?: boolean;
  isTimeout?: boolean;
  isAborted?: boolean;
}

export class ApiError extends Error {
  status: number;
  errorCode: string | null;
  requestId: string | null;
  isNetworkError: boolean;
  isTimeout: boolean;
  isAborted: boolean;

  constructor(status: number, message: string, options?: ApiErrorOptions) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.errorCode = options?.errorCode ?? null;
    this.requestId = options?.requestId ?? null;
    this.isNetworkError = Boolean(options?.isNetworkError);
    this.isTimeout = Boolean(options?.isTimeout);
    this.isAborted = Boolean(options?.isAborted);
  }
}

function withSupportRef(message: string, requestId: string | null): string {
  return requestId ? `${message} (Mã tra cứu: ${requestId})` : message;
}

function extractErrorMeta(
  rawText: string,
  response: Response
): { errorCode: string | null; requestId: string | null } {
  const headerReqId = response.headers?.get?.("X-Request-ID")?.trim() || null;
  let errorCode: string | null = null;
  let requestId: string | null = headerReqId;
  if (rawText.trim()) {
    try {
      const parsed = JSON.parse(rawText) as {
        error_code?: unknown;
        request_id?: unknown;
        detail?: unknown;
      };
      if (typeof parsed.error_code === "string" && parsed.error_code.trim()) {
        errorCode = parsed.error_code.trim();
      }
      if (typeof parsed.request_id === "string" && parsed.request_id.trim()) {
        requestId = parsed.request_id.trim();
      }
      if (!errorCode && parsed.detail && typeof parsed.detail === "object" && !Array.isArray(parsed.detail)) {
        const nested = parsed.detail as Record<string, unknown>;
        if (typeof nested.error_code === "string" && nested.error_code.trim()) {
          errorCode = nested.error_code.trim();
        }
      }
    } catch {
      // Non-JSON error body (e.g., proxy 502/504 HTML): rely on header metadata only
    }
  }
  return { errorCode, requestId };
}

/** Execute fetch with bounded timeout while preserving caller AbortError semantics. */
export async function fetchWithTimeout(
  url: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<Response> {
  const callerSignal = init?.signal ?? undefined;
  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = () => {
    controller.abort(callerSignal?.reason);
  };
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort(callerSignal.reason);
    } else {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }

  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;

  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (err) {
    if (timedOut) {
      throw new ApiError(0, "Request timeout", {
        errorCode: "REQUEST_TIMEOUT",
        isTimeout: true,
      });
    }
    if (callerSignal?.aborted || (err instanceof Error && err.name === "AbortError")) {
      throw err;
    }
    throw new ApiError(0, "Network error", {
      errorCode: "NETWORK_ERROR",
      isNetworkError: true,
    });
  } finally {
    if (timer !== null) {
      clearTimeout(timer);
    }
    if (callerSignal) {
      callerSignal.removeEventListener("abort", onCallerAbort);
    }
  }
}

async function parseJsonResponse<T>(response: Response): Promise<T> {
  const requestId = response.headers?.get?.("X-Request-ID")?.trim() || null;
  const raw = await response.text();
  if (!raw.trim()) {
    throw new ApiError(response.status, "Empty JSON response", {
      errorCode: "INVALID_RESPONSE",
      requestId,
    });
  }
  try {
    return JSON.parse(raw) as T;
  } catch {
    throw new ApiError(response.status, "Invalid JSON response", {
      errorCode: "INVALID_RESPONSE",
      requestId,
    });
  }
}

/** Format API errors into clean, user-friendly Vietnamese messages without raw JSON dumps. */
export function formatApiError(
  err: unknown,
  fallback = "Đã có lỗi xảy ra. Vui lòng thử lại."
): string {
  if (err instanceof ApiError) {
    if (err.isAborted) {
      return "Yêu cầu đã được hủy.";
    }
    const rawBody = err.message.replace(/^API \d+:\s*/, "").trim();
    let parsedDetail: string | null = null;
    let errorCode: string | null = err.errorCode;
    let requestId: string | null = err.requestId;
    if (rawBody) {
      try {
        const parsed = JSON.parse(rawBody) as {
          detail?: unknown;
          error_code?: unknown;
          request_id?: unknown;
          message?: unknown;
          reason?: unknown;
          error?: unknown;
        };
        if (!errorCode && typeof parsed.error_code === "string" && parsed.error_code.trim()) {
          errorCode = parsed.error_code.trim();
        }
        if (!requestId && typeof parsed.request_id === "string" && parsed.request_id.trim()) {
          requestId = parsed.request_id.trim();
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

    if (err.isTimeout || codeUpper === "REQUEST_TIMEOUT") {
      return "Yêu cầu quá thời gian chờ phản hồi từ máy chủ. Vui lòng thử lại hoặc tra cứu thủ công tại Kho nguồn.";
    }
    if (err.isNetworkError || codeUpper === "NETWORK_ERROR") {
      return "Không thể kết nối tới máy chủ hệ thống. Vui lòng kiểm tra kết nối mạng hoặc dùng Kho nguồn / Chuyển xử lý.";
    }
    if (codeUpper === "INVALID_RESPONSE") {
      return withSupportRef(
        "Máy chủ trả về phản hồi không hợp lệ. Vui lòng thử lại sau.",
        requestId
      );
    }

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
    if (err.status === 404 || codeUpper === "POLICY_NOT_FOUND" || codeUpper === "NOT_FOUND") {
      return parsedDetail
        ? `Không tìm thấy dữ liệu yêu cầu: ${parsedDetail}`
        : "Không tìm thấy tài liệu hoặc bản ghi yêu cầu.";
    }
    if (err.status === 413 || codeUpper === "PAYLOAD_TOO_LARGE") {
      return "Tệp tải lên vượt quá dung lượng tối đa cho phép (10 MB).";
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
      if (codeUpper === "STALE_ANSWER_BLOCKED") {
        return "Câu trả lời đã lỗi thời do chính sách thay đổi hoặc bị thu hồi. Vui lòng tạo lại câu trả lời.";
      }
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
      if (codeUpper === "IDEMPOTENCY_CONFLICT") {
        return parsedDetail
          ? `Xung đột dữ liệu nhập (khóa trùng lặp): ${parsedDetail}`
          : "Xung đột dữ liệu nhập: khóa định danh (idempotency key) đã được sử dụng cho nội dung khác.";
      }
      if (codeUpper === "STALE_BATCH_REJECTED") {
        return parsedDetail
          ? `Xung đột dữ liệu nhập (lô cũ hơn bản hiện hành): ${parsedDetail}`
          : "Xung đột dữ liệu: lô CSV cũ hơn dữ liệu đang áp dụng.";
      }
      return parsedDetail
        ? `Xung đột dữ liệu hoặc trạng thái: ${parsedDetail}`
        : "Xảy ra xung đột dữ liệu hoặc trạng thái tài liệu. Vui lòng kiểm tra lại.";
    }
    if (err.status === 422) {
      if (codeUpper === "CORPUS_CEILING_EXCEEDED") {
        return parsedDetail
          ? `Vượt giới hạn kho tri thức Phạm vi chuẩn: ${parsedDetail}`
          : "Vượt giới hạn kho tri thức Phạm vi chuẩn (tối đa 500 đoạn / 50 tài liệu).";
      }
      if (codeUpper === "INSUFFICIENT_EVIDENCE") {
        return "Không đủ nguồn chính sách đã duyệt để trả lời chắc chắn. Vui lòng tra cứu tại Kho nguồn hoặc tạo phiếu Chuyển xử lý.";
      }
      if (codeUpper === "CITATION_INVALID") {
        return "Trích dẫn nguồn không vượt qua bước xác thực cuối. Vui lòng kiểm tra trực tiếp tại Kho nguồn.";
      }
      if (codeUpper === "CRITICAL_FIELD_MISSING") {
        return "Thiếu tham số trường trọng yếu bắt buộc để xác định quy định áp dụng.";
      }
      if (codeUpper === "VALIDATION_ERROR" || codeUpper === "INVALID_INPUT") {
        return parsedDetail
          ? `Dữ liệu đầu vào không hợp lệ: ${parsedDetail}`
          : "Dữ liệu đầu vào không hợp lệ. Vui lòng kiểm tra lại các trường bắt buộc.";
      }
    }
    if (
      err.status === 503 ||
      codeUpper === "AUTHORITY_UNAVAILABLE" ||
      codeUpper === "EXTERNAL_SERVICE_UNAVAILABLE"
    ) {
      const msg = parsedDetail
        ? `Dịch vụ tạm ngưng (fail-closed): ${parsedDetail}. Vui lòng dùng Kho nguồn hoặc Chuyển xử lý.`
        : "Hệ thống tạm ngưng hoặc đang khóa khẩn cấp (fail-closed). Vui lòng tra cứu tại Kho nguồn hoặc tạo phiếu Chuyển xử lý.";
      return withSupportRef(msg, requestId);
    }
    if (
      err.status >= 500 ||
      codeUpper === "INTERNAL_SERVER_ERROR" ||
      codeUpper === "CONFIGURATION_ERROR"
    ) {
      return withSupportRef(
        "Hệ thống gặp sự cố xử lý tạm thời. Vui lòng thử lại hoặc dùng Kho nguồn / Chuyển xử lý.",
        requestId
      );
    }
    if (parsedDetail) {
      return parsedDetail;
    }
    return fallback;
  }
  if (err instanceof Error) {
    if (err.name === "AbortError") {
      return "Yêu cầu đã được hủy.";
    }
    if (/failed to fetch|networkerror|load failed/i.test(err.message)) {
      return "Không thể kết nối tới máy chủ hệ thống. Vui lòng kiểm tra kết nối mạng hoặc dùng Kho nguồn / Chuyển xử lý.";
    }
    if (err.message) {
      return err.message;
    }
  }
  return fallback;
}

function parseOptionalInt(raw: string | null): number | null {
  if (raw === null) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const parsed = Number.parseInt(trimmed, 10);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseOptionalFloat(raw: string | null): number | null {
  if (raw === null) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const parsed = Number.parseFloat(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseOptionalBool(raw: string | null): boolean | null {
  if (raw === null) return null;
  const normalized = raw.trim().toLowerCase();
  if (normalized === "true") return true;
  if (normalized === "false") return false;
  return null;
}

function parseStageTimingsHeader(raw: string | null): Record<string, number> | null {
  if (!raw || !raw.trim()) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    const result: Record<string, number> = {};
    for (const [key, val] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof val === "number" && Number.isFinite(val)) {
        result[key] = val;
      }
    }
    return Object.keys(result).length > 0 ? result : null;
  } catch {
    return null;
  }
}

/**
 * Extract all 9 X-CKPA-* telemetry headers + X-Request-ID from /answer* HTTP responses.
 * Fails gracefully to null / empty arrays when headers are omitted or malformed.
 */
export function parseAnswerTelemetryHeaders(headers: Headers): AnswerTelemetry {
  const get = (name: string): string | null => headers?.get?.(name) ?? null;
  const droppedRaw = get("X-CKPA-Dropped-Passages") ?? "";
  const dropped_passages = droppedRaw
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);

  const promptVersion = get("X-CKPA-Prompt-Version")?.trim() || null;
  const guidanceStatus = get("X-CKPA-Guidance-Length-Status")?.trim() || null;
  const requestId = get("X-Request-ID")?.trim() || null;

  return {
    input_tokens: parseOptionalInt(get("X-CKPA-Input-Tokens")),
    output_tokens: parseOptionalInt(get("X-CKPA-Output-Tokens")),
    stage_timings_ms: parseStageTimingsHeader(get("X-CKPA-Stage-Timings-Ms")),
    silent_truncation: parseOptionalBool(get("X-CKPA-Silent-Truncation")),
    prompt_version: promptVersion,
    dropped_passages,
    guidance_length_status: guidanceStatus,
    repair_attempted: parseOptionalBool(get("X-CKPA-Repair-Attempted")),
    estimated_cost_vnd: parseOptionalFloat(get("X-CKPA-Estimated-Cost-Vnd")),
    request_id: requestId,
  };
}

async function requestJsonWithResponse<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<{ data: T; response: Response }> {
  const token = path === "/identity/token" ? null : getStoredAccessToken();
  const response = await fetchWithTimeout(
    `${API_BASE}/api/v1${path}`,
    {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init?.headers ?? {}),
      },
    },
    timeoutMs
  );

  if (response.status === 401 && path !== "/identity/token" && path !== "/identity/logout") {
    if (!token || token === getStoredAccessToken()) {
      clearStoredAuth("expired");
    }
  }
  if (!response.ok) {
    const text = await response.text();
    const meta = extractErrorMeta(text, response);
    throw new ApiError(response.status, `API ${response.status}: ${text}`, meta);
  }
  const data = await parseJsonResponse<T>(response);
  return { data, response };
}

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<T> {
  const { data } = await requestJsonWithResponse<T>(path, init, timeoutMs);
  return data;
}

async function requestRootJson<T>(
  rootPath: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<T> {
  const response = await fetchWithTimeout(
    `${API_BASE}${rootPath}`,
    {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    },
    timeoutMs
  );
  if (!response.ok) {
    const text = await response.text();
    const meta = extractErrorMeta(text, response);
    throw new ApiError(response.status, `API ${response.status}: ${text}`, meta);
  }
  return await parseJsonResponse<T>(response);
}

/** Best-effort backend revocation without mutating local storage (avoids clearing a newer token on 401). */
async function revokeTokenBestEffort(token: string): Promise<void> {
  try {
    await fetchWithTimeout(
      `${API_BASE}/api/v1/identity/logout`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
      },
      5_000
    );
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
    const profile = await getMyProfile();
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

/** Fetch current authenticated profile from backend (internal helper). */
async function getMyProfile(): Promise<UserProfile> {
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
  const { data, response } = await requestJsonWithResponse<AnswerPackage>("/answer", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
  return {
    ...data,
    telemetry: parseAnswerTelemetryHeaders(response.headers),
  };
}

/** Clarified follow-up preserving original task_id. */
export async function askFollowUpQuestion(
  payload: AnswerQueryPayload,
  signal?: AbortSignal
): Promise<AnswerPackage> {
  const { data, response } = await requestJsonWithResponse<AnswerPackage>("/answer/follow-up", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
  return {
    ...data,
    telemetry: parseAnswerTelemetryHeaders(response.headers),
  };
}

/** Regenerate AnswerPackage preserving task_id after source updates/clarification. */
export async function regenerateAnswerPackage(
  payload: AnswerQueryPayload,
  signal?: AbortSignal
): Promise<AnswerPackage> {
  const { data, response } = await requestJsonWithResponse<AnswerPackage>("/answer/regenerate", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
  return {
    ...data,
    telemetry: parseAnswerTelemetryHeaders(response.headers),
  };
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

export interface ListReferralsParams {
  status?: ReferralStatus | "";
  task_id?: string;
}

export async function listLocalReferrals(params?: ListReferralsParams): Promise<ReferralItem[]> {
  const qs = new URLSearchParams();
  if (params?.status) {
    qs.set("status", params.status);
  }
  if (params?.task_id?.trim()) {
    qs.set("task_id", params.task_id.trim());
  }
  const suffix = qs.toString();
  return requestJson<ReferralItem[]>(`/referral${suffix ? `?${suffix}` : ""}`);
}

/** Fetch a single local referral record by ID (KNW 05). */
export async function getReferralDetail(referralId: string): Promise<ReferralItem> {
  return requestJson<ReferralItem>(`/referral/${encodeURIComponent(referralId)}`);
}

/** Evaluate and persist an Annex B escalation referral (SC-01..SC-09). */
export async function createAnnexBReferral(
  payload: AnnexBReferralRequest
): Promise<AnnexBHandlingResult> {
  return requestJson<AnnexBHandlingResult>("/referral/annex-b", {
    method: "POST",
    body: JSON.stringify(payload),
  });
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

let emergencyStateEpoch = 0;
let emergencyStateInFlight: {
  epoch: number;
  token: string | null;
  promise: Promise<EmergencyDisableState>;
} | null = null;

function invalidateEmergencyDisableCache(): void {
  emergencyStateEpoch += 1;
  emergencyStateInFlight = null;
}

/** Inspect OPS 05 emergency disable & manual fallback state (in-flight dedupe only; never serves stale cached state). */
export async function getEmergencyDisableState(options?: {
  bypassCache?: boolean;
}): Promise<EmergencyDisableState> {
  const token = getStoredAccessToken();
  const bypass = Boolean(options?.bypassCache);
  const epoch = emergencyStateEpoch;
  if (
    !bypass &&
    emergencyStateInFlight &&
    emergencyStateInFlight.epoch === epoch &&
    emergencyStateInFlight.token === token
  ) {
    return emergencyStateInFlight.promise;
  }
  const promise = requestJson<EmergencyDisableState>("/admin/emergency-disable").finally(() => {
    if (emergencyStateInFlight?.promise === promise) {
      emergencyStateInFlight = null;
    }
  });
  if (!bypass) {
    emergencyStateInFlight = { epoch, token, promise };
  }
  return promise;
}

/** Toggle OPS 05 emergency assistant disable mode while preserving manual CSV fallback. */
export async function setEmergencyDisable(payload: {
  disabled: boolean;
  reason: string;
}): Promise<EmergencyDisableState> {
  invalidateEmergencyDisableCache();
  try {
    return await requestJson<EmergencyDisableState>("/admin/emergency-disable", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  } finally {
    invalidateEmergencyDisableCache();
  }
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
): Promise<InstantWithdrawalResponse> {
  return requestJson<InstantWithdrawalResponse>(
    `/admin/policies/${encodeURIComponent(policyVersionId)}/withdraw`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    }
  );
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
): Promise<RetrievalSearchResponse> {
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

  return requestJson<RetrievalSearchResponse>("/retrieval/search", {
    method: "POST",
    body: JSON.stringify(body),
  });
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

/** KNW 01 / KNW 06 feedback candidates queue (optional reason filter). */
export async function listFeedbackCandidates(
  reasonOrParams?: FeedbackReason | "" | { reason?: FeedbackReason | "" }
): Promise<FeedbackCandidateItem[]> {
  const reason =
    typeof reasonOrParams === "string" ? reasonOrParams : reasonOrParams?.reason;
  const qs = new URLSearchParams();
  if (reason) {
    qs.set("reason", reason);
  }
  const suffix = qs.toString();
  return requestJson<FeedbackCandidateItem[]>(
    `/feedback/candidates${suffix ? `?${suffix}` : ""}`
  );
}

/** Anonymous aggregated unanswered topics (suppressed until k=5). */
export async function listUnansweredTopics(): Promise<UnansweredTopicCount[]> {
  return requestJson<UnansweredTopicCount[]>("/feedback/unanswered-topics");
}

/** Export PII-redacted feedback candidates & k>=5 unanswered topics for manual curation (KNW 06). */
export async function downloadFeedbackCurationExport(
  reason?: FeedbackReason | ""
): Promise<CurationExportResponse> {
  const qs = new URLSearchParams();
  if (reason) {
    qs.set("reason", reason);
  }
  const suffix = qs.toString();
  return requestJson<CurationExportResponse>(
    `/feedback/curation-export${suffix ? `?${suffix}` : ""}`
  );
}

/** Monthly usage & cost meter (OPS 06) with optional YYYY-MM month_key selector. */
export async function getMonthlyCostMeter(monthKey?: string): Promise<CostMeterSummary> {
  const qs = new URLSearchParams();
  if (monthKey?.trim()) {
    qs.set("month_key", monthKey.trim());
  }
  const suffix = qs.toString();
  return requestJson<CostMeterSummary>(`/audit/cost-meter${suffix ? `?${suffix}` : ""}`);
}

async function requestBlobResponse(
  path: string,
  timeoutMs = UPLOAD_REQUEST_TIMEOUT_MS
): Promise<Response> {
  const token = getStoredAccessToken();
  const response = await fetchWithTimeout(
    `${API_BASE}/api/v1${path}`,
    {
      method: "GET",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    },
    timeoutMs
  );
  if (response.status === 401 && (!token || token === getStoredAccessToken())) {
    clearStoredAuth("expired");
  }
  if (!response.ok) {
    const text = await response.text();
    const meta = extractErrorMeta(text, response);
    throw new ApiError(response.status, `API ${response.status}: ${text}`, meta);
  }
  return response;
}

function parseContentDispositionFilename(
  headerValue: string | null,
  fallback: string
): string {
  if (!headerValue) return fallback;
  const utf8Match = /filename\*\s*=\s*UTF-8''([^;\s]+)/i.exec(headerValue);
  if (utf8Match?.[1]) {
    try {
      const decoded = decodeURIComponent(utf8Match[1]).replace(/["']/g, "").trim();
      const base = decoded.split(/[\\/]/).pop()?.trim();
      if (base) return base;
    } catch {
      // fall through to ASCII filename=
    }
  }
  const plainMatch = /filename\s*=\s*"?([^";]+)"?/i.exec(headerValue);
  if (plainMatch?.[1]) {
    const base = plainMatch[1].trim().split(/[\\/]/).pop()?.trim();
    if (base) return base;
  }
  return fallback;
}

async function computeBlobSha256Hex(blob: Blob): Promise<string | null> {
  try {
    if (typeof globalThis.crypto?.subtle?.digest !== "function") {
      return null;
    }
    const buf = await blob.arrayBuffer();
    const hashBuffer = await globalThis.crypto.subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(hashBuffer), (b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    return null;
  }
}

export interface OpenExportBundleDownload {
  blob: Blob;
  filename: string;
  sha256: string | null;
  sizeBytes: number;
}

/** Open non-proprietary exit/handover bundle metadata preview (OPS 08). */
async function exportOpenHandover(): Promise<OpenExportBundle> {
  return requestJson<OpenExportBundle>("/audit/export-open");
}

/** Alias for Open Handover manifest preview (GET /api/v1/audit/export-open). */
export const previewOpenHandoverManifest = exportOpenHandover;

/** Download OPS 08 open-format ZIP v2.0 handover bundle with SHA-256 verification metadata. */
export async function downloadOpenExportBundle(): Promise<OpenExportBundleDownload> {
  const response = await requestBlobResponse("/audit/export-open/bundle");
  const blob = await response.blob();
  const contentDisposition = response.headers?.get?.("Content-Disposition") ?? null;
  const filename = parseContentDispositionFilename(
    contentDisposition,
    "ckpa-open-exit-bundle.zip"
  );
  const headerSha256 = response.headers?.get?.("X-CKPA-Export-SHA256")?.trim() || null;
  const sha256 = headerSha256 ?? (await computeBlobSha256Hex(blob));
  return {
    blob,
    filename,
    sha256,
    sizeBytes: blob.size,
  };
}

/** Quarantined CSV rows awaiting steward remediation. */
export async function listQuarantineItems(unresolvedOnly?: boolean): Promise<QuarantineItem[]> {
  const qs = new URLSearchParams();
  if (typeof unresolvedOnly === "boolean") {
    qs.set("unresolved_only", String(unresolvedOnly));
  }
  const suffix = qs.toString();
  return requestJson<QuarantineItem[]>(`/ingestion/quarantine${suffix ? `?${suffix}` : ""}`);
}

export interface ValidateCsvParams {
  sourceType: "passages" | "critical_fields";
  batchType?: "full_snapshot" | "delta";
  expectedRows?: number;
  file: File;
  manifestFile?: File | null;
}

/** Dry-run validate a UTF-8 CSV batch with optional manifest reconciliation (DAT 08). */
export async function validateCsv(params: ValidateCsvParams): Promise<CsvValidationReport> {
  const qs = new URLSearchParams({
    source_type: params.sourceType,
    batch_type: params.batchType ?? "delta",
  });
  if (typeof params.expectedRows === "number" && Number.isFinite(params.expectedRows)) {
    qs.set("expected_rows", String(params.expectedRows));
  }
  const form = new FormData();
  form.append("file", params.file);
  if (params.manifestFile) {
    form.append("manifest_file", params.manifestFile);
  }

  const token = getStoredAccessToken();
  const response = await fetchWithTimeout(
    `${API_BASE}/api/v1/ingestion/csv/validate?${qs.toString()}`,
    {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      body: form,
    },
    UPLOAD_REQUEST_TIMEOUT_MS
  );
  if (response.status === 401 && (!token || token === getStoredAccessToken())) {
    clearStoredAuth("expired");
  }
  if (!response.ok) {
    const text = await response.text();
    const meta = extractErrorMeta(text, response);
    throw new ApiError(response.status, `API ${response.status}: ${text}`, meta);
  }
  return await parseJsonResponse<CsvValidationReport>(response);
}

/** Upload CSV + manifest for Base Scope 2-CSV ingestion. */
export async function importCsvBatch(params: {
  sourceType: "passages" | "critical_fields";
  batchType: "full_snapshot" | "delta";
  idempotencyKey: string;
  file: File;
  manifestFile: File;
  expectedRows?: number;
  batchTimestamp?: string;
}): Promise<CsvValidationReport> {
  const qs = new URLSearchParams({
    source_type: params.sourceType,
    batch_type: params.batchType,
    idempotency_key: params.idempotencyKey,
  });
  if (typeof params.expectedRows === "number" && Number.isFinite(params.expectedRows)) {
    qs.set("expected_rows", String(params.expectedRows));
  }
  if (params.batchTimestamp?.trim()) {
    qs.set("batch_timestamp", params.batchTimestamp.trim());
  }
  const form = new FormData();
  form.append("file", params.file);
  form.append("manifest_file", params.manifestFile);

  const token = getStoredAccessToken();
  const response = await fetchWithTimeout(
    `${API_BASE}/api/v1/ingestion/csv/import?${qs.toString()}`,
    {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      body: form,
    },
    UPLOAD_REQUEST_TIMEOUT_MS
  );
  if (response.status === 401 && (!token || token === getStoredAccessToken())) {
    clearStoredAuth("expired");
  }
  if (!response.ok) {
    const text = await response.text();
    const meta = extractErrorMeta(text, response);
    throw new ApiError(response.status, `API ${response.status}: ${text}`, meta);
  }
  return await parseJsonResponse<CsvValidationReport>(response);
}

/** Probe Base Scope hard-lock (HTTP 403 O1_OPTION_DISABLED_IN_BASE_SCOPE) on O1 context import. */
export async function probeO1ContextImport(): Promise<Record<string, string>> {
  return requestJson<Record<string, string>>("/ingestion/o1/context/import", {
    method: "POST",
  });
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
  const response = await requestBlobResponse(`/audit/effort-logs/export.csv${qs}`);
  return await response.blob();
}

/** Dev/test-only active DB user accounts for quick login (404 in staging/production). */
export async function listDevUsers(): Promise<DevUserItem[]> {
  return requestJson<DevUserItem[]>("/identity/dev-users");
}

export interface ListIdentityUsersParams {
  include_inactive?: boolean;
  search?: string;
  role?: SystemUserRole | "";
}

/** List DB-backed named users and RBAC grants (administrator / privacy_security_owner). */
export async function listIdentityUsers(
  params?: ListIdentityUsersParams
): Promise<IdentityUserListResponse> {
  const qs = new URLSearchParams();
  if (typeof params?.include_inactive === "boolean") {
    qs.set("include_inactive", String(params.include_inactive));
  }
  if (params?.search?.trim()) {
    qs.set("search", params.search.trim());
  }
  if (params?.role) {
    qs.set("role", params.role);
  }
  const suffix = qs.toString();
  return requestJson<IdentityUserListResponse>(`/identity/users${suffix ? `?${suffix}` : ""}`);
}

/** Create a new named user + RBAC roles in PostgreSQL (administrator only). */
export async function createIdentityUser(
  payload: IdentityUserCreateRequest
): Promise<IdentityUserItem> {
  return requestJson<IdentityUserItem>("/identity/users", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Update organizational profile metadata for an existing user (administrator only). */
export async function updateIdentityUser(
  userId: string,
  payload: IdentityUserUpdateRequest
): Promise<IdentityUserItem> {
  return requestJson<IdentityUserItem>(`/identity/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Replace RBAC roles & audiences and revoke active tokens immediately (administrator only). */
export async function updateIdentityUserRoles(
  userId: string,
  payload: IdentityUserRolesUpdateRequest
): Promise<IdentityUserItem> {
  return requestJson<IdentityUserItem>(`/identity/users/${encodeURIComponent(userId)}/roles`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

/** Soft-deactivate or reactivate a named user without deleting audit logs (administrator only). */
export async function setIdentityUserStatus(
  userId: string,
  payload: IdentityUserStatusRequest
): Promise<IdentityUserItem> {
  return requestJson<IdentityUserItem>(`/identity/users/${encodeURIComponent(userId)}/status`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Canonical 6-dimension scope options synced from active G1 corpus. */
export async function getSelectionScopeOptions(): Promise<ScopeOptionsResponse> {
  return requestJson<ScopeOptionsResponse>("/selection/scope-options");
}

/** Trigger manual pgvector embedding re-index for active passages (optional force=true). */
export async function reindexEmbeddings(force = false): Promise<VectorReindexResponse> {
  const qs = force ? "?force=true" : "";
  return requestJson<VectorReindexResponse>(`/admin/reindex-embeddings${qs}`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// Additional 60/60 BE Route Clients (Wave 0 — 022-frontend-ai-assistant-redesign)
// ---------------------------------------------------------------------------

/** Root liveness probe (GET /health). */
export async function getHealthLive(): Promise<HealthLiveResponse> {
  return requestRootJson<HealthLiveResponse>("/health");
}

/** Root readiness probe (GET /ready). */
export async function getHealthReady(): Promise<HealthReadyResponse> {
  return requestRootJson<HealthReadyResponse>("/ready");
}

/** Root readiness probe alias (GET /health/ready). */
export async function getHealthReadyAlias(): Promise<HealthReadyResponse> {
  return requestRootJson<HealthReadyResponse>("/health/ready");
}

/** SEC 06 Test/Prod isolation, SEC 04 training lock, and IAM telemetry. */
export async function getIamStatus(): Promise<IamEnvironmentStatusResponse> {
  return requestJson<IamEnvironmentStatusResponse>("/identity/iam-status");
}

/** Verify whether the authenticated user may access a policy audience tag list. */
export async function checkIdentityPermission(
  requiredAudiences: string[]
): Promise<PermissionCheckResponse> {
  return requestJson<PermissionCheckResponse>("/identity/check-permission", {
    method: "POST",
    body: JSON.stringify({ required_audiences: requiredAudiences }),
  });
}

/** Fetch configured organizational policy owners and authority tiers (DAT 03). */
export async function getAuthorityMatrix(): Promise<AuthorityEntryResponse[]> {
  return requestJson<AuthorityEntryResponse[]>("/policy/authority-matrix");
}

/** Fetch deterministic critical policy parameters for a policy version. */
export async function listPolicyCriticalFields(
  policyVersionId: string,
  allowHistorical = false
): Promise<CriticalFieldItem[]> {
  const qs = allowHistorical ? "?allow_historical=true" : "";
  return requestJson<CriticalFieldItem[]>(
    `/policy/versions/${encodeURIComponent(policyVersionId)}/critical-fields${qs}`
  );
}

/** Execute a deterministic numeric threshold comparison outside the LLM (OPS 04). */
export async function checkPolicyThreshold(
  payload: ThresholdCheckRequest
): Promise<ThresholdCheckResponse> {
  return requestJson<ThresholdCheckResponse>("/policy/threshold-check", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Execute the 0%-LLM deterministic Selection pipeline (SUB14). */
export async function runDeterministicSelection(
  payload: SelectionRunRequest
): Promise<SelectionResult> {
  return requestJson<SelectionResult>("/selection/run", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Selection layer health confirmation. */
export async function getSelectionHealth(): Promise<SelectionHealthResponse> {
  return requestJson<SelectionHealthResponse>("/selection/health");
}

/** Access-restricted audit trail (SEC 08, privacy_security_owner / administrator). */
export async function listAuditLogs(limit = 100): Promise<AuditLogItem[]> {
  const qs = new URLSearchParams({ limit: String(limit) });
  return requestJson<AuditLogItem[]>(`/audit/logs?${qs.toString()}`);
}

export interface ManualCsvFallbackDownload {
  blob: Blob;
  filename: string;
  sizeBytes: number;
}

/** Download RBAC-filtered manual CSV fallback dataset (OPS 05). */
export async function downloadManualCsvFallback(
  dataset: ManualCsvFallbackDataset = "passages"
): Promise<ManualCsvFallbackDownload> {
  const qs = new URLSearchParams({ dataset });
  const response = await requestBlobResponse(`/admin/manual-csv-fallback?${qs.toString()}`);
  const blob = await response.blob();
  const contentDisposition = response.headers?.get?.("Content-Disposition") ?? null;
  const filename = parseContentDispositionFilename(contentDisposition, `${dataset}.csv`);
  return {
    blob,
    filename,
    sizeBytes: blob.size,
  };
}

/** Execute OPS 06 uptime SLA probe (>=99.5% during 08:00-17:00 VN). */
export async function getUptimeProbe(recordSample = true): Promise<UptimeProbeResponse> {
  const qs = new URLSearchParams({ record_sample: String(recordSample) });
  return requestJson<UptimeProbeResponse>(`/admin/uptime-probe?${qs.toString()}`);
}

/** Record a Chinese-Wall-isolated evaluation run against Section 8 thresholds. */
export async function createEvaluationRun(
  payload: EvaluationRunCreateRequest
): Promise<EvaluationRunResponse> {
  return requestJson<EvaluationRunResponse>("/evaluation/runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** List evaluation runs for a partition (enforces Chinese Wall on sealed_100). */
export async function listEvaluationRuns(
  partition: EvalPartition
): Promise<EvaluationRunResponse[]> {
  const qs = new URLSearchParams({ partition });
  return requestJson<EvaluationRunResponse[]>(`/evaluation/runs?${qs.toString()}`);
}

/** Read per-case evaluation diagnostics for a run under Chinese Wall isolation. */
export async function listEvaluationRunCases(
  runId: string
): Promise<EvaluationCaseResultResponse[]> {
  return requestJson<EvaluationCaseResultResponse[]>(
    `/evaluation/runs/${encodeURIComponent(runId)}/cases`
  );
}
