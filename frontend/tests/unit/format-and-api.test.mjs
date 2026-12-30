import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";

const distRoot = process.env.CKPA_UNIT_DIST;
if (!distRoot) {
  throw new Error("CKPA_UNIT_DIST is required; run via `npm test`.");
}

const require = createRequire(import.meta.url);
const formatMod = require(path.join(distRoot, "lib", "format.js"));
const apiMod = require(path.join(distRoot, "lib", "api.js"));
const { createLatestDebouncedLoader } = require(path.join(distRoot, "lib", "latestLoader.js"));

const { detectSuspectedPii, buildInternalCopyText } = formatMod;
const { ApiError, fetchWithTimeout, formatApiError, getSnapshotAge, resolveApiBase } = apiMod;

test("detectSuspectedPii matches VN mobile, 024/028 landlines, email, and 9/12-digit IDs", () => {
  assert.deepEqual(detectSuspectedPii("Liên hệ 0912345678"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("Số quốc tế +84 912 345 678"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("Đầu số 84912345678"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("Máy bàn Hà Nội 024-3825-1234"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("Máy bàn HCM 028 3822 1234"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("Email khach.hang@songnhat.vn"), ["Email"]);
  assert.deepEqual(detectSuspectedPii("CMND cũ 123456789"), ["CCCD/MST"]);
  assert.deepEqual(detectSuspectedPii("CCCD mới 079090001234"), ["CCCD/MST"]);
});

test("detectSuspectedPii does NOT false-flag 10-digit or 11-digit VND currency figures", () => {
  assert.deepEqual(detectSuspectedPii("Hạn mức công nợ 1000000000 VND cho B2B"), []);
  assert.deepEqual(detectSuspectedPii("Giá trị hợp đồng 15000000000 đồng"), []);
  assert.deepEqual(detectSuspectedPii("Hạn mức doanh thu 5000000000"), []);
  assert.deepEqual(detectSuspectedPii("Chiết khấu 12% cho khách B2B theo Điều 4.2"), []);
});

test("detectSuspectedPii catches 10-digit, branch, and labeled MST while respecting Vietnamese đ boundary", () => {
  // Standalone non-round 10-digit MST (does not start with VN phone prefix 0/84)
  assert.deepEqual(detectSuspectedPii("Tra cứu hồ sơ 3123456789 giúp tôi"), ["CCCD/MST"]);

  // 13-character branch MST (10-3) must be classified as CCCD/MST, not SĐT
  assert.deepEqual(detectSuspectedPii("Chi nhánh có mã 0312345678-001"), ["CCCD/MST"]);

  // Labeled MST variants including round 10-digit MST and NFC/NFD Vietnamese labels
  assert.deepEqual(detectSuspectedPii("MST: 0312345678"), ["CCCD/MST"]);
  assert.deepEqual(detectSuspectedPii("MST: 0100000000"), ["CCCD/MST"]);
  assert.deepEqual(detectSuspectedPii("Mã số thuế: 0312345678-001"), ["CCCD/MST"]);
  const nfdLabeledMst = "Mã số thuế: 0312345678-001".normalize("NFD");
  assert.deepEqual(detectSuspectedPii(nfdLabeledMst), ["CCCD/MST"]);
  assert.deepEqual(detectSuspectedPii("MÃ SỐ THUẾ: 0312345678"), ["CCCD/MST"]);

  // Mixed phone + labeled MST returns both categories in deterministic order
  assert.deepEqual(
    detectSuspectedPii("Liên hệ 0912345678 và MST: 0312345678"),
    ["SĐT", "CCCD/MST"]
  );

  // Vietnamese currency "đ" suffix must NOT false-flag, while word starting with "đ" MUST flag
  assert.deepEqual(detectSuspectedPii("Tổng tiền 1234567890 đ"), []);
  assert.deepEqual(detectSuspectedPii("Tổng tiền 1234567890đ."), []);
  assert.deepEqual(detectSuspectedPii("Mã 1234567890 điều 4"), ["CCCD/MST"]);

  // Non-round 10-digit figures followed by explicit currency/scale units stay allowed
  assert.deepEqual(detectSuspectedPii("Doanh số 1234567890 VND"), []);
  assert.deepEqual(detectSuspectedPii("Doanh số 1234567890 VNĐ"), []);
  assert.deepEqual(detectSuspectedPii("Doanh số 1234567890 đồng"), []);
  assert.deepEqual(detectSuspectedPii("Ngưỡng 1234567890 tỷ"), []);
});

test("buildInternalCopyText refuses stale packages and preserves both unit and currency", () => {
  const basePkg = {
    answer_id: "ANS-1",
    task_id: "TASK-1",
    status: "answered",
    original_question: "Hạn mức công nợ B2B?",
    governing_date: "2026-12-08",
    timezone: "Asia/Ho_Chi_Minh",
    scope: "company:SN",
    is_historical: false,
    is_future_preview: false,
    guidance_text: "Áp dụng theo quy định thương mại.",
    verbatim_quotes: [],
    citations: [],
    critical_fields: [
      {
        field_id: "CF-1",
        policy_id: "POL-1",
        policy_version_id: "PVER-1",
        document_version_id: "DVER-1",
        field_name: "Phí phạt trễ hạn",
        field_type: "currency",
        operator: "<=",
        value: "500000",
        unit: "/ngày",
        currency: "VND",
        approval_role: "Giám đốc Kinh doanh",
        required_documents: [],
        source_clause: "Điều 5.1",
        status: "effective",
      },
    ],
    missing_facts: [],
    internal_use_warning: "Chỉ dùng nội bộ.",
    llm_calls_used: 1,
  };

  const text = buildInternalCopyText(basePkg);
  assert.match(text, /<= 500000 \/ngày VND/);

  const staleText = buildInternalCopyText({ ...basePkg, status: "stale" });
  assert.equal(staleText, "");
});

test("formatApiError parses JSON detail/error_code before formatting 401/403/409/429/503", () => {
  // 401 with detail vs without detail
  const err401Detail = new ApiError(401, 'API 401: {"detail":"Invalid OIDC assertion"}');
  assert.match(formatApiError(err401Detail), /Invalid OIDC assertion/);
  const err401Empty = new ApiError(401, "API 401: ");
  assert.match(formatApiError(err401Empty), /hết hạn/i);

  // 403 preserves specific RBAC / SoD reasons
  const err403Future = new ApiError(
    403,
    'API 403: {"error_code":"FUTURE_PREVIEW_FORBIDDEN","detail":"Future preview requires steward/owner/admin"}'
  );
  assert.match(formatApiError(err403Future), /xem trước chính sách sắp hiệu lực/i);

  const err403Self = new ApiError(
    403,
    'API 403: {"detail":"Self-approval is prohibited: requester cannot respond"}'
  );
  assert.match(formatApiError(err403Self), /Không được tự phê duyệt/i);

  const err403O1 = new ApiError(
    403,
    'API 403: {"error_code":"O1_OPTION_DISABLED_IN_BASE_SCOPE","detail":"Option O1 disabled"}'
  );
  assert.match(formatApiError(err403O1), /Option O1/i);

  // 409 distinguishes POLICY_WITHDRAWN vs CSV idempotency conflict
  const err409Withdraw = new ApiError(
    409,
    'API 409: {"error_code":"POLICY_WITHDRAWN","detail":"Policy withdrawn"}'
  );
  assert.match(formatApiError(err409Withdraw), /thu hồi/i);

  const err409Csv = new ApiError(
    409,
    'API 409: {"detail":"Idempotency key already used with different payload"}'
  );
  assert.match(formatApiError(err409Csv), /Xung đột dữ liệu/);
  assert.doesNotMatch(formatApiError(err409Csv), /thu hồi/i);

  // 429 distinguishes QUOTA_EXCEEDED vs concurrent sessions vs generic rate-limit (Nginx/API)
  const err429Quota = new ApiError(
    429,
    'API 429: {"error_code":"QUOTA_EXCEEDED","detail":"Monthly AnswerPackage quota reached"}'
  );
  assert.match(formatApiError(err429Quota), /hạn mức ngân sách|hạn mức gói/i);

  const err429Session = new ApiError(
    429,
    'API 429: {"detail":"Concurrent session limit (5) reached"}'
  );
  assert.match(formatApiError(err429Session), /phiên đồng thời/i);

  const err429SessionCode = new ApiError(429, "API 429: {}", {
    errorCode: "PILOT_SESSION_LIMIT",
  });
  assert.match(formatApiError(err429SessionCode), /phiên đồng thời/i);

  const err429NginxHtml = new ApiError(
    429,
    "API 429: <html><head><title>429 Too Many Requests</title></head><body><h1>429 Too Many Requests</h1></body></html>"
  );
  assert.match(formatApiError(err429NginxHtml), /Tốc độ gửi yêu cầu quá nhanh \(HTTP 429\)/);
  assert.doesNotMatch(formatApiError(err429NginxHtml), /phiên đồng thời|<html>/i);

  const err429Empty = new ApiError(429, "API 429: ");
  assert.match(formatApiError(err429Empty), /Tốc độ gửi yêu cầu quá nhanh \(HTTP 429\)/);
  assert.doesNotMatch(formatApiError(err429Empty), /phiên đồng thời/i);

  const err429RateDetail = new ApiError(
    429,
    'API 429: {"detail":"Rate limit exceeded: 30 requests per minute"}'
  );
  assert.match(
    formatApiError(err429RateDetail),
    /Tốc độ gửi yêu cầu vượt giới hạn tạm thời \(HTTP 429\): Rate limit exceeded: 30 requests per minute/
  );
  assert.doesNotMatch(formatApiError(err429RateDetail), /phiên đồng thời/i);

  // 503 fail-closed guidance
  const err503 = new ApiError(
    503,
    'API 503: {"detail":"AUTHORITY_UNAVAILABLE: Redis down"}'
  );
  assert.match(formatApiError(err503), /fail-closed/i);
  assert.match(formatApiError(err503), /Kho nguồn/);
});

test("formatApiError handles Spec 005 error codes, network/timeout, and support requestId", () => {
  // Structured errorCode + requestId on 503 & 500
  const err503WithId = new ApiError(
    503,
    'API 503: {"error_code":"AUTHORITY_UNAVAILABLE","detail":"DB offline","request_id":"req-abc123"}',
    { errorCode: "AUTHORITY_UNAVAILABLE", requestId: "req-abc123" }
  );
  assert.match(formatApiError(err503WithId), /Mã tra cứu: req-abc123/);

  const err500 = new ApiError(
    500,
    'API 500: {"error_code":"INTERNAL_SERVER_ERROR","detail":"internal","request_id":"req-500xyz"}',
    { errorCode: "INTERNAL_SERVER_ERROR", requestId: "req-500xyz" }
  );
  assert.match(formatApiError(err500), /sự cố xử lý tạm thời/i);
  assert.match(formatApiError(err500), /Mã tra cứu: req-500xyz/);
  assert.doesNotMatch(formatApiError(err500), /internal/);

  // Non-JSON proxy 502 HTML never leaks raw markup
  const err502Html = new ApiError(502, "API 502: <html><body>Bad Gateway</body></html>", {
    requestId: "req-proxy502",
  });
  assert.doesNotMatch(formatApiError(err502Html), /<html>/);
  assert.match(formatApiError(err502Html), /Mã tra cứu: req-proxy502/);

  // 422 domain & validation codes
  const err422Val = new ApiError(
    422,
    'API 422: {"error_code":"VALIDATION_ERROR","detail":[{"loc":["body","question"],"msg":"Field required","type":"missing"}]}'
  );
  assert.match(formatApiError(err422Val), /Dữ liệu đầu vào không hợp lệ: Field required/);

  const err422Ceiling = new ApiError(
    422,
    'API 422: {"error_code":"CORPUS_CEILING_EXCEEDED","detail":"Limit 300 passages exceeded"}'
  );
  assert.match(formatApiError(err422Ceiling), /giới hạn kho tri thức/i);

  const err422CeilingDefault = new ApiError(422, "API 422: {}", {
    errorCode: "CORPUS_CEILING_EXCEEDED",
  });
  assert.match(
    formatApiError(err422CeilingDefault),
    /300 đoạn \/ 30 tài liệu \/ 50 trường trọng yếu/
  );

  const err422Evidence = new ApiError(422, "API 422: {}", { errorCode: "INSUFFICIENT_EVIDENCE" });
  assert.match(formatApiError(err422Evidence), /Không đủ nguồn chính sách/i);

  const err422Citation = new ApiError(422, "API 422: {}", { errorCode: "CITATION_INVALID" });
  assert.match(formatApiError(err422Citation), /Trích dẫn nguồn không vượt qua/i);

  // 409 STALE_ANSWER_BLOCKED & IDEMPOTENCY_CONFLICT
  const err409Stale = new ApiError(409, "API 409: {}", { errorCode: "STALE_ANSWER_BLOCKED" });
  assert.match(formatApiError(err409Stale), /lỗi thời/i);

  const err409Idem = new ApiError(
    409,
    'API 409: {"error_code":"IDEMPOTENCY_CONFLICT","detail":"Key reused"}'
  );
  assert.match(formatApiError(err409Idem), /Xung đột dữ liệu nhập/);

  // 404 & 413
  const err404 = new ApiError(404, 'API 404: {"error_code":"POLICY_NOT_FOUND","detail":"Missing"}');
  assert.match(formatApiError(err404), /Không tìm thấy dữ liệu yêu cầu/);

  const err413 = new ApiError(413, 'API 413: {"error_code":"PAYLOAD_TOO_LARGE","detail":"Too big"}');
  assert.match(formatApiError(err413), /10 MB/);

  // Transport: timeout, network error, abort, raw browser TypeError
  const errTimeout = new ApiError(0, "Request timeout", {
    errorCode: "REQUEST_TIMEOUT",
    isTimeout: true,
  });
  assert.match(formatApiError(errTimeout), /quá thời gian chờ/i);

  const errNet = new ApiError(0, "Network error", {
    errorCode: "NETWORK_ERROR",
    isNetworkError: true,
  });
  assert.match(formatApiError(errNet), /Không thể kết nối tới máy chủ/i);

  const errRawFetch = new TypeError("Failed to fetch");
  assert.match(formatApiError(errRawFetch), /Không thể kết nối tới máy chủ/i);
});

test("fetchWithTimeout distinguishes internal timeout vs caller AbortError vs network failure", async () => {
  const originalFetch = globalThis.fetch;
  try {
    // 1) Internal timeout produces ApiError(isTimeout=true)
    globalThis.fetch = (_url, init) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          const e = new Error("Aborted");
          e.name = "AbortError";
          reject(e);
        });
      });

    await assert.rejects(
      () => fetchWithTimeout("http://127.0.0.1:9999/test", {}, 25),
      (err) => err instanceof ApiError && err.isTimeout === true && err.errorCode === "REQUEST_TIMEOUT"
    );

    // 2) Caller-initiated abort preserves AbortError (never misclassified as timeout)
    const caller = new AbortController();
    setTimeout(() => caller.abort(), 10);
    await assert.rejects(
      () => fetchWithTimeout("http://127.0.0.1:9999/test", { signal: caller.signal }, 5000),
      (err) => err instanceof Error && err.name === "AbortError" && !(err instanceof ApiError)
    );

    // 3) Network error produces ApiError(isNetworkError=true)
    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    await assert.rejects(
      () => fetchWithTimeout("http://127.0.0.1:9999/test", {}, 5000),
      (err) => err instanceof ApiError && err.isNetworkError === true && err.errorCode === "NETWORK_ERROR"
    );

    // 4) Non-JSON 200 OK proxy body yields INVALID_RESPONSE with X-Request-ID
    globalThis.fetch = async () =>
      new Response("<html>proxy splash</html>", {
        status: 200,
        headers: { "X-Request-ID": "req-html-200" },
      });
    await assert.rejects(
      () => getSnapshotAge(),
      (err) =>
        err instanceof ApiError &&
        err.errorCode === "INVALID_RESPONSE" &&
        err.requestId === "req-html-200"
    );

    // 5) Non-JSON 502 error preserves X-Request-ID header on ApiError
    globalThis.fetch = async () =>
      new Response("<html>502 Bad Gateway</html>", {
        status: 502,
        headers: { "X-Request-ID": "req-hdr-502" },
      });
    await assert.rejects(
      () => getSnapshotAge(),
      (err) => err instanceof ApiError && err.status === 502 && err.requestId === "req-hdr-502"
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("G4-15 createLatestDebouncedLoader debounces rapid queries, drops stale responses, and cancels on cleanup", async () => {
  const applied = [];
  const calls = [];
  const resolvers = new Map();

  const loader = createLatestDebouncedLoader({
    delayMs: 30,
    run: (query) =>
      new Promise((resolve) => {
        calls.push(query);
        resolvers.set(query, resolve);
      }),
    onSuccess: (result) => {
      applied.push(result);
    },
  });

  // 1) Rapid typing within 30ms coalesces into a single scheduled network call ("tra")
  loader.schedule("t");
  loader.schedule("tr");
  loader.schedule("tra");
  await new Promise((r) => setTimeout(r, 45));
  assert.deepEqual(calls, ["tra"]);

  // 2) Immediate load ("tra-my") fires right away while slower "tra" is still in flight
  const pNewest = loader.runImmediate("tra-my");
  assert.deepEqual(calls, ["tra", "tra-my"]);

  // Resolve newer request first, then older request — stale "tra" must NOT overwrite "tra-my"
  resolvers.get("tra-my")("RESULT:tra-my");
  await pNewest;
  resolvers.get("tra")("RESULT:tra-STALE");
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(applied, ["RESULT:tra-my"]);

  // 3) Unmount / dispose clears pending timer and invalidates in-flight results
  loader.schedule("orphan");
  loader.dispose();
  await new Promise((r) => setTimeout(r, 45));
  assert.deepEqual(calls, ["tra", "tra-my"]);
});

// ---------------------------------------------------------------------------
// Slice 2 (T015) — Formatters, AbortSignal, FormData/Blob Auth, RBAC,
// LatestLoader AbortController, and Isolated EffortTimer Store
// ---------------------------------------------------------------------------

const { createHash } = require("node:crypto");
const {
  formatCriticalFieldValue,
  parseScopePairs,
  POLICY_FAMILY_LABELS_VI,
  OWNER_ROLE_LABELS_VI,
  formatOwnerRoleVi,
  EFFORT_OUTCOME_LABELS_VI,
} = formatMod;
const {
  canAccessAdminConsole,
  canManageKnowledgeOps,
  canGovernUsers,
  consumeSessionExpiredFlag,
  downloadOpenExportBundle,
  exchangeToken,
  getDocumentLineage,
  getPassageById,
  getStoredAccessToken,
  getStoredUserProfile,
  importCsvBatch,
  listIdentityUsers,
  logoutSession,
  searchPassages,
  subscribeAuthChange,
} = apiMod;
const { createEffortTimerStore } = require(path.join(distRoot, "hooks", "useEffortTimer.js"));

async function withMockWindow(initialEntries, fn) {
  const prevWindow = globalThis.window;
  const storage = new Map(Object.entries(initialEntries));
  const events = new EventTarget();
  const mockWindow = {
    sessionStorage: {
      getItem: (key) => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => {
        storage.set(key, String(value));
      },
      removeItem: (key) => {
        storage.delete(key);
      },
      clear: () => {
        storage.clear();
      },
    },
    addEventListener: events.addEventListener.bind(events),
    removeEventListener: events.removeEventListener.bind(events),
    dispatchEvent: events.dispatchEvent.bind(events),
  };
  globalThis.window = mockWindow;
  try {
    return await fn({ storage, mockWindow });
  } finally {
    if (prevWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = prevWindow;
    }
  }
}

function makeAbortError(message = "Aborted") {
  const err = new Error(message);
  err.name = "AbortError";
  return err;
}

test("T015-01 formatCriticalFieldValue deduplicates suffixes, prefers uppercase, handles %, NFC, and empty fallback", () => {
  // Identical suffixes collapse to a single VND
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000", unit: "VND", currency: "VND" }),
    "<= 500000 VND"
  );

  // Case-insensitive duplicates prefer uppercase in either order
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000", unit: "vnd", currency: "VND" }),
    "<= 500000 VND"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000", unit: "VND", currency: "vnd" }),
    "<= 500000 VND"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000", unit: "Vnd", currency: "VND" }),
    "<= 500000 VND"
  );

  // Value already ending with suffix does not append duplicate suffix
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000 VND", currency: "VND" }),
    "<= 500000 VND"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000 vnd", unit: "VND", currency: "VND" }),
    "<= 500000 vnd"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "", value: "VND", currency: "VND" }),
    "VND"
  );

  // Percent suffix deduplication when value ends with % vs bare number
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "12%", unit: "%" }),
    "<= 12%"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "12", unit: "%" }),
    "<= 12 %"
  );

  // Distinct unit + currency are both preserved, with NFD Vietnamese normalized to NFC
  assert.equal(
    formatCriticalFieldValue({ operator: "<=", value: "500000", unit: "/ngày", currency: "VND" }),
    "<= 500000 /ngày VND"
  );
  assert.equal(
    formatCriticalFieldValue({
      operator: "<=",
      value: "500000",
      unit: "/nga\u0300y",
      currency: "VND",
    }),
    "<= 500000 /ngày VND"
  );

  // Empty / whitespace / null fields fall back to em dash
  assert.equal(
    formatCriticalFieldValue({ operator: "", value: "", unit: null, currency: null }),
    "—"
  );
  assert.equal(
    formatCriticalFieldValue({ operator: "  ", value: "   ", unit: " ", currency: "" }),
    "—"
  );
});

test("T015-02 buildInternalCopyText emits single-suffix critical fields with zero VND VND duplication", () => {
  const pkg = {
    answer_id: "ANS-DEDUP",
    task_id: "TASK-DEDUP",
    status: "answered",
    original_question: "Hạn mức chiết khấu và phí phạt?",
    governing_date: "2026-12-08",
    timezone: "Asia/Ho_Chi_Minh",
    scope: "company:SN",
    is_historical: false,
    is_future_preview: false,
    guidance_text: "Áp dụng theo quy định thương mại.",
    verbatim_quotes: [],
    citations: [],
    critical_fields: [
      {
        field_id: "CF-1",
        policy_id: "POL-1",
        policy_version_id: "PVER-1",
        document_version_id: "DVER-1",
        field_name: "Hạn mức duyệt",
        field_type: "currency",
        operator: "<=",
        value: "500000",
        unit: "VND",
        currency: "VND",
        approval_role: "Giám đốc Kinh doanh",
        required_documents: [],
        source_clause: "Điều 3.1",
        status: "effective",
      },
      {
        field_id: "CF-2",
        policy_id: "POL-1",
        policy_version_id: "PVER-1",
        document_version_id: "DVER-1",
        field_name: "Đặt cọc tối thiểu",
        field_type: "currency",
        operator: ">=",
        value: "1000000 VND",
        unit: "vnd",
        currency: "VND",
        approval_role: "Trưởng phòng KD",
        required_documents: [],
        source_clause: "Điều 3.2",
        status: "effective",
      },
      {
        field_id: "CF-3",
        policy_id: "POL-1",
        policy_version_id: "PVER-1",
        document_version_id: "DVER-1",
        field_name: "Chiết khấu tối đa",
        field_type: "number",
        operator: "<=",
        value: "12%",
        unit: "%",
        currency: null,
        approval_role: "Giám đốc Kinh doanh",
        required_documents: [],
        source_clause: "Điều 3.3",
        status: "effective",
      },
    ],
    missing_facts: [],
    internal_use_warning: "Chỉ dùng nội bộ.",
    llm_calls_used: 1,
  };

  const text = buildInternalCopyText(pkg);
  assert.match(text, /Hạn mức duyệt: <= 500000 VND \|/);
  assert.match(text, /Đặt cọc tối thiểu: >= 1000000 VND \|/);
  assert.match(text, /Chiết khấu tối đa: <= 12% \|/);
  assert.doesNotMatch(text, /VND\s+VND/i);
  assert.doesNotMatch(text, /%\s*%/);
});

test("T015-03 parseScopePairs and Vietnamese domain label maps resolve canonical labels and skip malformed segments", () => {
  const parsed = parseScopePairs(
    "company=SN; branch:HCM; role = technical_sales ; customer_category: b2b_key_account; product=motor_3phase; transaction_scope:standard_discount"
  );
  assert.deepEqual(parsed, [
    { key: "company", value: "SN", label: "Công ty", valueLabel: "SongNhat" },
    { key: "branch", value: "HCM", label: "Chi nhánh", valueLabel: "TP. HCM" },
    { key: "role", value: "technical_sales", label: "Vai trò", valueLabel: "Kinh doanh Kỹ thuật" },
    {
      key: "customer_category",
      value: "b2b_key_account",
      label: "Nhóm KH",
      valueLabel: "B2B Key Account",
    },
    { key: "product", value: "motor_3phase", label: "Sản phẩm", valueLabel: "Động cơ 3 pha" },
    {
      key: "transaction_scope",
      value: "standard_discount",
      label: "Phạm vi GD",
      valueLabel: "Chiết khấu tiêu chuẩn",
    },
  ]);

  // Malformed, empty, and unknown segments; earliest delimiter wins when value contains ':'
  const edgeParsed = parseScopePairs(
    " ; orphan ; =missing_key ; :missing_key2 ; branch= ; company:   ; custom_dim = CustomVal ; transaction_scope=contract:v2 ; "
  );
  assert.deepEqual(edgeParsed, [
    { key: "custom_dim", value: "CustomVal", label: "custom_dim", valueLabel: "CustomVal" },
    {
      key: "transaction_scope",
      value: "contract:v2",
      label: "Phạm vi GD",
      valueLabel: "contract:v2",
    },
  ]);

  // Real G1 corpus alias (customer_group -> customer_category) and mixed-case key normalization
  assert.deepEqual(parseScopePairs("customer_group:b2b"), [
    { key: "customer_category", value: "b2b", label: "Nhóm KH", valueLabel: "B2B" },
  ]);
  assert.deepEqual(parseScopePairs("COMPANY:SN; Customer_Group=VIP"), [
    { key: "company", value: "SN", label: "Công ty", valueLabel: "SongNhat" },
    { key: "customer_category", value: "VIP", label: "Nhóm KH", valueLabel: "VIP" },
  ]);

  assert.deepEqual(parseScopePairs(null), []);
  assert.deepEqual(parseScopePairs(undefined), []);
  assert.deepEqual(parseScopePairs("  ; ; "), []);

  // Policy family labels (3 SongNhat families)
  assert.deepEqual(POLICY_FAMILY_LABELS_VI, {
    commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
    customer_info_handling: "Quản lý thông tin khách hàng",
    service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
  });

  // Owner role labels + formatOwnerRoleVi trimming, fallback, and NFC normalization
  assert.equal(OWNER_ROLE_LABELS_VI.policy_owner, "Chủ sở hữu chính sách");
  assert.equal(OWNER_ROLE_LABELS_VI.steward, "Quản trị tri thức (Steward)");
  assert.equal(OWNER_ROLE_LABELS_VI.knowledge_steward, "Quản trị tri thức (Steward)");
  assert.equal(OWNER_ROLE_LABELS_VI.administrator, "Quản trị viên hệ thống");
  assert.equal(OWNER_ROLE_LABELS_VI.privacy_security_owner, "Phụ trách Bảo mật & Dữ liệu");
  assert.equal(formatOwnerRoleVi("  steward  "), "Quản trị tri thức (Steward)");
  assert.equal(formatOwnerRoleVi("privacy_security_owner"), "Phụ trách Bảo mật & Dữ liệu");
  assert.equal(formatOwnerRoleVi("custom_owner"), "custom_owner");
  assert.equal(formatOwnerRoleVi("Gia\u0301m \u0111\u00f4\u0301c"), "Giám đốc");

  // Pilot effort outcome labels (4 canonical outcomes)
  assert.deepEqual(EFFORT_OUTCOME_LABELS_VI, {
    resolved: "Giải quyết được",
    needs_referral: "Cần chuyển Referral",
    manual_lookup_needed: "Phải tra tay thêm",
    unused_or_abandoned: "Chưa sử dụng",
  });
});

test("T015-04 searchPassages, listIdentityUsers, getPassageById, and getDocumentLineage propagate caller AbortSignal as AbortError", async () => {
  const originalFetch = globalThis.fetch;
  try {
    const cases = [
      {
        name: "searchPassages (options.signal)",
        invoke: (signal) => searchPassages("chiết khấu B2B", { topK: 5, signal }),
      },
      {
        name: "searchPassages (positional signal)",
        invoke: (signal) => searchPassages("chiết khấu B2B", { topK: 5 }, signal),
      },
      {
        name: "listIdentityUsers",
        invoke: (signal) => listIdentityUsers({ search: "nhi", include_inactive: false }, signal),
      },
      {
        name: "getPassageById",
        invoke: (signal) => getPassageById("PSG-001", false, signal),
      },
      {
        name: "getDocumentLineage",
        invoke: (signal) => getDocumentLineage("DOC-001", signal),
      },
    ];

    // 1) Mid-flight caller abort propagates to fetch signal and rejects with AbortError (never ApiError)
    for (const tc of cases) {
      let seenSignal = null;
      let startedFetch;
      const fetchStarted = new Promise((resolve) => {
        startedFetch = resolve;
      });

      globalThis.fetch = (_url, init) =>
        new Promise((_resolve, reject) => {
          seenSignal = init?.signal ?? null;
          startedFetch();
          if (seenSignal?.aborted) {
            reject(makeAbortError());
            return;
          }
          seenSignal?.addEventListener("abort", () => reject(makeAbortError()), { once: true });
        });

      const caller = new AbortController();
      const pending = tc.invoke(caller.signal);
      await fetchStarted;
      assert.ok(seenSignal instanceof AbortSignal, `${tc.name}: fetch should receive AbortSignal`);
      assert.equal(seenSignal.aborted, false, `${tc.name}: signal starts active`);

      caller.abort();
      assert.equal(seenSignal.aborted, true, `${tc.name}: caller abort propagates to fetch signal`);

      await assert.rejects(
        () => pending,
        (err) =>
          err instanceof Error &&
          err.name === "AbortError" &&
          !(err instanceof ApiError) &&
          err.errorCode !== "REQUEST_TIMEOUT" &&
          err.errorCode !== "NETWORK_ERROR",
        `${tc.name}: must reject with AbortError, not timeout/network ApiError`
      );
    }

    // 2) Already-aborted caller signal forwards aborted state immediately without misclassifying
    let preAbortedSeen = false;
    globalThis.fetch = (_url, init) => {
      preAbortedSeen = Boolean(init?.signal?.aborted);
      return Promise.reject(makeAbortError("Already aborted"));
    };
    const preAborted = new AbortController();
    preAborted.abort();
    await assert.rejects(
      () => getPassageById("PSG-002", true, preAborted.signal),
      (err) => err instanceof Error && err.name === "AbortError" && !(err instanceof ApiError)
    );
    assert.equal(preAbortedSeen, true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("T015-05 requestAuthorizedResponse omits JSON Content-Type on FormData/Blob, attaches Bearer token, and enforces 401 expiry guard", async () => {
  const originalFetch = globalThis.fetch;
  try {
    await withMockWindow(
      {
        ckpa_access_token: "tok-steward-1",
        ckpa_user_profile: JSON.stringify({
          user_id: "u-steward",
          email: "steward@songnhat.vn",
          roles: ["steward"],
          company: "SN",
          branch: "HCM",
          allowed_audiences: ["internal"],
        }),
      },
      async ({ storage }) => {
        const csvFile = new File(["passage_id,text\nPSG-1,Noi dung\n"], "passages.csv", {
          type: "text/csv",
        });
        const manifestFile = new File(['{"batch":"2026-12"}'], "manifest.json", {
          type: "application/json",
        });

        // 1) importCsvBatch attaches Authorization and NEVER forces Content-Type on FormData
        let capturedUrl = "";
        let capturedInit = null;
        globalThis.fetch = async (url, init) => {
          capturedUrl = String(url);
          capturedInit = init;
          return new Response(
            JSON.stringify({
              batch_id: "BATCH-1",
              rows_total: 1,
              rows_accepted: 1,
              rows_quarantined: 0,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        };

        const report = await importCsvBatch({
          sourceType: "passages",
          batchType: "delta",
          idempotencyKey: "idem-001",
          file: csvFile,
          manifestFile,
        });
        assert.equal(report.batch_id, "BATCH-1");
        assert.match(capturedUrl, /\/api\/v1\/ingestion\/csv\/import\?/);
        assert.equal(capturedInit.method, "POST");
        assert.ok(capturedInit.body instanceof FormData);
        assert.equal(capturedInit.headers.Authorization, "Bearer tok-steward-1");
        assert.equal(
          Object.keys(capturedInit.headers).some((k) => k.toLowerCase() === "content-type"),
          false,
          "FormData upload must not set Content-Type header"
        );

        // 2) downloadOpenExportBundle attaches Authorization without forcing JSON Content-Type
        let blobInit = null;
        const zipBytes = new TextEncoder().encode("PK\x03\x04ckpa-open-exit-v2");
        const expectedSha = createHash("sha256").update(zipBytes).digest("hex");
        globalThis.fetch = async (_url, init) => {
          blobInit = init;
          return new Response(zipBytes, {
            status: 200,
            headers: {
              "Content-Disposition": "attachment; filename*=UTF-8''ckpa-exit-2026.zip",
            },
          });
        };

        const download = await downloadOpenExportBundle();
        assert.equal(blobInit.method, "GET");
        assert.equal(blobInit.headers.Authorization, "Bearer tok-steward-1");
        assert.equal(
          Object.keys(blobInit.headers).some((k) => k.toLowerCase() === "content-type"),
          false,
          "Blob download must not force Content-Type header"
        );
        assert.equal(download.filename, "ckpa-exit-2026.zip");
        assert.equal(download.sizeBytes, zipBytes.byteLength);
        assert.equal(download.sha256, expectedSha);
        assert.ok(download.blob instanceof Blob);

        // 3) 401 on importCsvBatch triggers session expiry cleanup + auth-change notification
        let authEvents = 0;
        const unsubAuth = subscribeAuthChange(() => {
          authEvents += 1;
        });
        globalThis.fetch = async () =>
          new Response(JSON.stringify({ detail: "Token expired" }), {
            status: 401,
            headers: { "Content-Type": "application/json" },
          });

        await assert.rejects(
          () =>
            importCsvBatch({
              sourceType: "passages",
              batchType: "delta",
              idempotencyKey: "idem-401",
              file: csvFile,
              manifestFile,
            }),
          (err) => err instanceof ApiError && err.status === 401
        );
        unsubAuth();

        assert.equal(getStoredAccessToken(), null);
        assert.equal(getStoredUserProfile(), null);
        assert.equal(authEvents, 1);
        assert.equal(consumeSessionExpiredFlag(), true);
        assert.equal(consumeSessionExpiredFlag(), false);

        // 4) Stale 401 from an older token must NOT wipe a newer rotated token
        storage.set("ckpa_access_token", "tok-old");
        globalThis.fetch = async () => {
          storage.set("ckpa_access_token", "tok-new");
          return new Response(JSON.stringify({ detail: "Old token expired" }), { status: 401 });
        };
        await assert.rejects(
          () =>
            importCsvBatch({
              sourceType: "passages",
              batchType: "delta",
              idempotencyKey: "idem-stale-401",
              file: csvFile,
              manifestFile,
            }),
          (err) => err instanceof ApiError && err.status === 401
        );
        assert.equal(getStoredAccessToken(), "tok-new");
        assert.equal(consumeSessionExpiredFlag(), false);

        // 5) exchangeToken (/identity/token, skipAuth: true) omits Authorization even with stored token and never sets expired flag on 401
        let tokenExchangeInit = null;
        globalThis.fetch = async (_url, init) => {
          tokenExchangeInit = init;
          return new Response(JSON.stringify({ detail: "Invalid OIDC assertion" }), {
            status: 401,
            headers: { "Content-Type": "application/json" },
          });
        };
        await assert.rejects(
          () => exchangeToken("bad-oidc-token"),
          (err) => err instanceof ApiError && err.status === 401
        );
        assert.equal(
          Object.keys(tokenExchangeInit?.headers ?? {}).some(
            (k) => k.toLowerCase() === "authorization"
          ),
          false,
          "/identity/token must omit Authorization header when skipAuth is true"
        );
        assert.equal(storage.get("ckpa_session_expired"), undefined);
        assert.equal(consumeSessionExpiredFlag(), false);
        assert.equal(getStoredAccessToken(), "tok-new");

        // 6) 401 on /identity/logout clears auth cleanly without setting ckpa_session_expired = "1"
        const expiredFlagsDuringLogout = [];
        const unsubLogout = subscribeAuthChange(() => {
          expiredFlagsDuringLogout.push(storage.get("ckpa_session_expired"));
        });
        globalThis.fetch = async () =>
          new Response(JSON.stringify({ detail: "Already revoked" }), {
            status: 401,
            headers: { "Content-Type": "application/json" },
          });
        await logoutSession();
        unsubLogout();

        assert.equal(getStoredAccessToken(), null);
        assert.deepEqual(expiredFlagsDuringLogout, [undefined]);
        assert.equal(storage.get("ckpa_session_expired"), undefined);
        assert.equal(consumeSessionExpiredFlag(), false);
      }
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("T015-06 canonical RBAC predicates enforce exact 7-role SoD matrix and fail closed on invalid inputs", () => {
  const roleMatrix = [
    { role: "reader", admin: false, knowledgeOps: false, governUsers: false },
    { role: "referral_handler", admin: false, knowledgeOps: false, governUsers: false },
    { role: "steward", admin: true, knowledgeOps: true, governUsers: false },
    { role: "policy_owner", admin: true, knowledgeOps: true, governUsers: false },
    { role: "administrator", admin: true, knowledgeOps: true, governUsers: true },
    { role: "privacy_security_owner", admin: true, knowledgeOps: false, governUsers: true },
    { role: "independent_evaluator", admin: true, knowledgeOps: false, governUsers: false },
  ];

  for (const row of roleMatrix) {
    assert.equal(
      canAccessAdminConsole([row.role]),
      row.admin,
      `canAccessAdminConsole([${row.role}])`
    );
    assert.equal(
      canManageKnowledgeOps([row.role]),
      row.knowledgeOps,
      `canManageKnowledgeOps([${row.role}])`
    );
    assert.equal(canGovernUsers([row.role]), row.governUsers, `canGovernUsers([${row.role}])`);
  }

  // Negative & adversarial inputs fail closed
  for (const invalid of [null, undefined, [], [""], ["ADMIN"], ["superadmin"], ["administrator "]]) {
    assert.equal(canAccessAdminConsole(invalid), false);
    assert.equal(canManageKnowledgeOps(invalid), false);
    assert.equal(canGovernUsers(invalid), false);
  }

  // Multi-role union preserves SoD isolation
  assert.equal(canAccessAdminConsole(["reader", "independent_evaluator"]), true);
  assert.equal(canManageKnowledgeOps(["reader", "independent_evaluator"]), false);
  assert.equal(canGovernUsers(["reader", "independent_evaluator"]), false);

  assert.equal(canAccessAdminConsole(["reader", "privacy_security_owner"]), true);
  assert.equal(canManageKnowledgeOps(["reader", "privacy_security_owner"]), false);
  assert.equal(canGovernUsers(["reader", "privacy_security_owner"]), true);
});

test("T015-07 createLatestDebouncedLoader aborts superseded, cancelled, and disposed in-flight signals without firing callbacks", async () => {
  const signals = new Map();
  const rejectors = new Map();
  const resolvers = new Map();
  const events = [];
  let waitForRun = null;

  const loader = createLatestDebouncedLoader({
    delayMs: 15,
    run: (arg, signal) =>
      new Promise((resolve, reject) => {
        assert.ok(signal instanceof AbortSignal);
        assert.equal(signal.aborted, false);
        signals.set(arg, signal);
        resolvers.set(arg, resolve);
        rejectors.set(arg, reject);
        signal.addEventListener(
          "abort",
          () => {
            reject(makeAbortError(`aborted:${arg}`));
          },
          { once: true }
        );
        waitForRun?.(arg);
      }),
    onSuccess: (res) => events.push(`success:${res}`),
    onError: (err) => events.push(`error:${err instanceof Error ? err.message : String(err)}`),
    onSettled: () => events.push("settled"),
  });

  // 1) runImmediate("first") superseded by runImmediate("second") aborts first signal immediately
  const p1 = loader.runImmediate("first");
  assert.equal(signals.get("first").aborted, false);

  const p2 = loader.runImmediate("second");
  assert.equal(signals.get("first").aborted, true);
  await p1;
  assert.deepEqual(events, [], "Aborted superseded request must fire zero callbacks");

  // 2) schedule("third") immediately aborts in-flight "second" and later resolves "third"
  const thirdStarted = new Promise((resolve) => {
    waitForRun = (arg) => {
      if (arg === "third") resolve();
    };
  });
  loader.schedule("third");
  assert.equal(signals.get("second").aborted, true);
  await p2;
  assert.deepEqual(events, [], "Request aborted by schedule() must fire zero callbacks");

  await thirdStarted;
  waitForRun = null;
  resolvers.get("third")("OK:third");
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(events, ["success:OK:third", "settled"]);

  // 3) Active non-abort error fires onError + onSettled
  events.length = 0;
  const pErr = loader.runImmediate("boom");
  rejectors.get("boom")(new Error("server-500"));
  await pErr;
  assert.deepEqual(events, ["error:server-500", "settled"]);

  // 4) cancelPending() aborts active in-flight signal + cancels queued timer, while keeping loader reusable
  events.length = 0;
  const pCancel = loader.runImmediate("in-flight-cancel");
  loader.cancelPending();
  assert.equal(signals.get("in-flight-cancel").aborted, true);
  await pCancel;
  assert.deepEqual(events, []);

  loader.schedule("queued-cancel");
  loader.cancelPending();
  await new Promise((r) => setTimeout(r, 35));
  assert.equal(signals.has("queued-cancel"), false);

  const pAfterCancel = loader.runImmediate("reusable");
  resolvers.get("reusable")("OK:reusable");
  await pAfterCancel;
  assert.deepEqual(events, ["success:OK:reusable", "settled"]);

  // 5) dispose() aborts active in-flight signal and permanently ignores subsequent calls
  events.length = 0;
  const pDispose = loader.runImmediate("in-flight-dispose");
  loader.dispose();
  assert.equal(signals.get("in-flight-dispose").aborted, true);
  await pDispose;
  assert.deepEqual(events, []);

  loader.schedule("after-dispose");
  await loader.runImmediate("immediate-after-dispose");
  await new Promise((r) => setTimeout(r, 35));
  assert.equal(signals.has("after-dispose"), false);
  assert.equal(signals.has("immediate-after-dispose"), false);
});

test("T015-08 createEffortTimerStore isolates subscribeState from 1Hz ticks and preserves tick snapshot identity", () => {
  let now = 10_000;
  const store = createEffortTimerStore({ now: () => now });

  let stateNotifications = 0;
  let tickNotifications = 0;
  const unsubState = store.subscribeState(() => {
    stateNotifications += 1;
  });
  const unsubTicks = store.subscribeTicks(() => {
    tickNotifications += 1;
  });

  // Idle ticks emit nothing
  now += 5_000;
  store.tick();
  assert.equal(stateNotifications, 0);
  assert.equal(tickNotifications, 0);

  // startLookup triggers subscribeState once, subscribeTicks zero times (still 0s)
  const taskId = store.startLookup("TASK-ISO-1");
  assert.equal(taskId, "TASK-ISO-1");
  assert.equal(stateNotifications, 1);
  assert.equal(tickNotifications, 0);
  assert.deepEqual(store.getStateSnapshot(), { taskId: "TASK-ISO-1", phase: "lookup" });

  // Sub-second tick keeps getTickSnapshot() referentially identical (React 19 useSyncExternalStore safety)
  const snap0 = store.getTickSnapshot();
  now += 650;
  store.tick();
  const snap0Again = store.getTickSnapshot();
  assert.equal(snap0Again, snap0);
  assert.equal(stateNotifications, 1);
  assert.equal(tickNotifications, 0);

  // Repeated 1Hz ticks notify ONLY subscribeTicks; subscribeState stays at 0 extra calls (SC-002)
  const stateCountBeforeTicks = stateNotifications;
  now += 400; // 1.05s total -> 1s
  store.tick();
  const snap1 = store.getTickSnapshot();
  assert.deepEqual(snap1, { lookupSeconds: 1, verifySeconds: 0 });
  assert.notEqual(snap1, snap0);

  now += 300; // 1.35s total -> still 1s (referentially stable)
  store.tick();
  assert.equal(store.getTickSnapshot(), snap1);

  now += 2_000; // 3.35s total -> 3s
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 3, verifySeconds: 0 });

  assert.equal(
    stateNotifications,
    stateCountBeforeTicks,
    "subscribeState must fire 0 times across tick() calls"
  );
  assert.equal(tickNotifications, 2);

  // markAnswerArrived transitions to verify; verify ticks still never notify subscribeState
  now += 700; // 4.05s lookup flushed -> 4s
  store.markAnswerArrived("TASK-SRV-1");
  assert.deepEqual(store.getStateSnapshot(), { taskId: "TASK-SRV-1", phase: "verify" });
  assert.equal(stateNotifications, 2);
  assert.equal(tickNotifications, 3);

  const stateBeforeVerifyTicks = stateNotifications;
  now += 2_200; // 2.2s verify -> 2s
  store.tick();
  now += 1_100; // 3.3s verify -> 3s
  store.tick();
  assert.equal(stateNotifications, stateBeforeVerifyTicks);
  assert.equal(tickNotifications, 5);
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 4, verifySeconds: 3 });

  // markLogged fires subscribeState and stops further ticks
  store.markLogged();
  assert.equal(stateNotifications, 3);
  assert.equal(store.getStateSnapshot().phase, "logged");
  now += 10_000;
  store.tick();
  assert.equal(tickNotifications, 5);
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 4, verifySeconds: 3 });

  // resetCase fires both listeners; repeated resetCase is a no-op
  store.resetCase();
  assert.equal(stateNotifications, 4);
  assert.equal(tickNotifications, 6);
  assert.deepEqual(store.getStateSnapshot(), { taskId: null, phase: "idle" });
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 0, verifySeconds: 0 });

  store.resetCase();
  assert.equal(stateNotifications, 4);
  assert.equal(tickNotifications, 6);

  // Unsubscribe stops further notifications
  unsubState();
  unsubTicks();
  store.startLookup("TASK-UNSUB");
  now += 2_000;
  store.tick();
  assert.equal(stateNotifications, 4);
  assert.equal(tickNotifications, 6);
});

test("T015-09 createEffortTimerStore handles visibility pauses, 0..7200s clamping, and follow-up vs post-logged lifecycle", () => {
  let now = 50_000;
  const store = createEffortTimerStore({ now: () => now });

  // 1) setVisible(false) flushes sub-second ms and pauses accumulation until setVisible(true)
  store.startLookup("TASK-CASE-1");
  now += 3_400; // 3.4s active
  store.setVisible(false);
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 3, verifySeconds: 0 });

  now += 60_000; // 60s hidden must not accumulate
  store.tick();
  assert.deepEqual(store.flushAndReadSeconds(), { lookupSeconds: 3, verifySeconds: 0 });

  store.setVisible(true);
  now += 600; // 3400ms + 600ms = 4000ms -> 4s (proves sub-second ms flushed cleanly)
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 4, verifySeconds: 0 });

  // 2) Follow-up startLookup() while in "verify" preserves taskId and accumulated seconds
  store.markAnswerArrived();
  now += 5_000; // 5s verify
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 4, verifySeconds: 5 });

  const followUpTaskId = store.startLookup();
  assert.equal(followUpTaskId, "TASK-CASE-1");
  assert.deepEqual(store.getStateSnapshot(), { taskId: "TASK-CASE-1", phase: "lookup" });
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 4, verifySeconds: 5 });

  now += 2_000;
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 6, verifySeconds: 5 });

  // 3) Starting after "logged" resets seconds to 0 and allocates a fresh taskId
  store.markLogged();
  const nextCaseId = store.startLookup();
  assert.notEqual(nextCaseId, "TASK-CASE-1");
  assert.match(nextCaseId, /^TASK-/);
  assert.deepEqual(store.getStateSnapshot(), { taskId: nextCaseId, phase: "lookup" });
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 0, verifySeconds: 0 });

  // 4) Negative clock skew clamps to 0; > 7200s clamps to 7200 for both lookup and verify
  now -= 5_000;
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 0, verifySeconds: 0 });

  now += 7_199_000; // 7199s elapsed from recovered segmentStart
  store.tick();
  assert.equal(store.getTickSnapshot().lookupSeconds, 7199);

  now += 1_000; // 7200s exact boundary
  store.tick();
  const capSnap = store.getTickSnapshot();
  assert.equal(capSnap.lookupSeconds, 7200);

  now += 500_000; // 7700s -> clamped at 7200, snapshot remains referentially identical
  store.tick();
  assert.equal(store.getTickSnapshot(), capSnap);
  assert.equal(store.getTickSnapshot().lookupSeconds, 7200);

  store.markAnswerArrived();
  now += 9_000_000; // 9000s verify -> clamped at 7200
  store.tick();
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 7200, verifySeconds: 7200 });

  // 5) resetCase() clears back to idle, null taskId, and 0s
  store.resetCase();
  assert.deepEqual(store.getStateSnapshot(), { taskId: null, phase: "idle" });
  assert.deepEqual(store.getTickSnapshot(), { lookupSeconds: 0, verifySeconds: 0 });
});

// ---------------------------------------------------------------------------
// Spec 027 (PR-3, T007) — Dot-Grouped Currency PII Guard, Storage Rollback,
// and Bounded-Timeout Best-Effort Token Revocation
// ---------------------------------------------------------------------------

test("T007-01 detectSuspectedPii ignores dot-grouped VND currency while matching spaced/dotted VN phones", () => {
  // Dot-grouped and comma-grouped VND amounts must NOT be false-flagged
  assert.deepEqual(detectSuspectedPii("Ngân sách 1.000.000.000 đồng cho chiến dịch"), []);
  assert.deepEqual(detectSuspectedPii("Giá trị hợp đồng 2.500.000.000 VND"), []);
  assert.deepEqual(detectSuspectedPii("Hạn mức 1,000,000,000 đồng"), []);

  // VN mobile and landline numbers with spaces, hyphens, or dots MUST be flagged
  assert.deepEqual(detectSuspectedPii("+84 912 345 678"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("0 912 345 678"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("024-3825-1234"), ["SĐT"]);
  assert.deepEqual(detectSuspectedPii("028.1234.5678"), ["SĐT"]);

  // Currency figure alongside a real phone still flags the phone
  assert.deepEqual(
    detectSuspectedPii("Ngân sách 1.000.000.000 đồng, liên hệ 028.1234.5678"),
    ["SĐT"]
  );
});

test("T007-02 exchangeToken revokes minted token and throws STORAGE_UNAVAILABLE when sessionStorage.setItem fails", async () => {
  const originalFetch = globalThis.fetch;
  try {
    for (const errName of ["QuotaExceededError", "SecurityError"]) {
      const mintedToken = `tok-minted-${errName}`;
      const calls = [];

      await withMockWindow({}, async ({ mockWindow }) => {
        mockWindow.sessionStorage.setItem = () => {
          const storageErr = new Error(`Storage blocked: ${errName}`);
          storageErr.name = errName;
          throw storageErr;
        };

        globalThis.fetch = async (url, init) => {
          const urlStr = String(url);
          calls.push({ url: urlStr, method: init?.method, headers: init?.headers, signal: init?.signal });
          if (urlStr.endsWith("/api/v1/identity/token")) {
            return new Response(
              JSON.stringify({
                access_token: mintedToken,
                token_type: "bearer",
                expires_in_seconds: 3600,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } }
            );
          }
          if (urlStr.endsWith("/api/v1/identity/logout")) {
            return new Response(JSON.stringify({ status: "revoked" }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            });
          }
          throw new Error(`Unexpected fetch URL: ${urlStr}`);
        };

        let caught = null;
        try {
          await exchangeToken("oidc-assertion-valid");
        } catch (err) {
          caught = err;
        }

        assert.ok(caught instanceof ApiError, `${errName}: must reject with ApiError`);
        assert.equal(caught.status, 0);
        assert.equal(caught.errorCode, "STORAGE_UNAVAILABLE");

        const formatted = formatApiError(caught);
        assert.match(formatted, /sessionStorage/i);
        assert.doesNotMatch(formatted, /\{|QuotaExceededError|SecurityError/);

        const logoutCall = calls.find((c) => c.url.endsWith("/api/v1/identity/logout"));
        assert.ok(logoutCall, `${errName}: must revoke minted token via /identity/logout`);
        assert.equal(logoutCall.method, "POST");
        assert.equal(logoutCall.headers?.Authorization, `Bearer ${mintedToken}`);
        assert.ok(logoutCall.signal instanceof AbortSignal);

        const meCall = calls.find((c) => c.url.endsWith("/api/v1/identity/me"));
        assert.equal(meCall, undefined, `${errName}: must not fetch /identity/me after storage failure`);
        assert.equal(getStoredAccessToken(), null);
      });
    }

    // Also verify rollback when AUTH_TOKEN_KEY succeeds but AUTH_PROFILE_KEY write throws QuotaExceededError
    const profileToken = "tok-minted-profile-quota";
    const profileCalls = [];
    await withMockWindow({}, async ({ storage, mockWindow }) => {
      const origSetItem = mockWindow.sessionStorage.setItem;
      mockWindow.sessionStorage.setItem = (key, value) => {
        if (key === "ckpa_user_profile") {
          const storageErr = new Error("Quota exceeded on profile");
          storageErr.name = "QuotaExceededError";
          throw storageErr;
        }
        origSetItem(key, value);
      };

      globalThis.fetch = async (url, init) => {
        const urlStr = String(url);
        profileCalls.push({ url: urlStr, method: init?.method, headers: init?.headers });
        if (urlStr.endsWith("/api/v1/identity/token")) {
          return new Response(
            JSON.stringify({
              access_token: profileToken,
              token_type: "bearer",
              expires_in_seconds: 3600,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (urlStr.endsWith("/api/v1/identity/me")) {
          return new Response(
            JSON.stringify({
              user_id: "u-1",
              email: "sales@songnhat.vn",
              roles: ["reader"],
              company: "SN",
              branch: "HCM",
              allowed_audiences: ["internal"],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (urlStr.endsWith("/api/v1/identity/logout")) {
          return new Response(JSON.stringify({ status: "revoked" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        throw new Error(`Unexpected fetch URL: ${urlStr}`);
      };

      await assert.rejects(
        () => exchangeToken("oidc-assertion-profile"),
        (err) => err instanceof ApiError && err.errorCode === "STORAGE_UNAVAILABLE"
      );

      const logoutCall = profileCalls.find((c) => c.url.endsWith("/api/v1/identity/logout"));
      assert.ok(logoutCall, "profile setItem failure must trigger logoutSession revocation");
      assert.equal(logoutCall.headers?.Authorization, `Bearer ${profileToken}`);
      assert.equal(storage.get("ckpa_access_token"), undefined);
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("T007-03 revokeTokenBestEffort passes bounded fetchWithTimeout AbortSignal and does not hang exchangeToken", async () => {
  const originalFetch = globalThis.fetch;
  const originalSetTimeout = globalThis.setTimeout;
  const scheduledTimeouts = [];
  let logoutSignal = null;
  let logoutAborted = false;
  let logoutAuthHeader = null;

  try {
    // Accelerate only the 5_000ms revokeTokenBestEffort timeout so the test is deterministic and fast
    globalThis.setTimeout = (fn, ms, ...args) => {
      scheduledTimeouts.push(ms);
      const effectiveMs = ms === 5_000 ? 5 : ms;
      return originalSetTimeout(fn, effectiveMs, ...args);
    };

    await withMockWindow({ ckpa_access_token: "tok-existing-prev" }, async () => {
      globalThis.fetch = (url, init) => {
        const urlStr = String(url);
        if (urlStr.endsWith("/api/v1/identity/token")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                access_token: "tok-fresh-next",
                token_type: "bearer",
                expires_in_seconds: 3600,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } }
            )
          );
        }
        if (urlStr.endsWith("/api/v1/identity/logout")) {
          logoutSignal = init?.signal ?? null;
          logoutAuthHeader = init?.headers?.Authorization ?? null;
          // Hang until aborted by fetchWithTimeout's AbortSignal
          return new Promise((_resolve, reject) => {
            init?.signal?.addEventListener(
              "abort",
              () => {
                logoutAborted = true;
                reject(makeAbortError("Logout timeout abort"));
              },
              { once: true }
            );
          });
        }
        if (urlStr.endsWith("/api/v1/identity/me")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                user_id: "u-rotate",
                email: "rotate@songnhat.vn",
                roles: ["reader"],
                company: "SN",
                branch: "HCM",
                allowed_audiences: ["internal"],
              }),
              { status: 200, headers: { "Content-Type": "application/json" } }
            )
          );
        }
        return Promise.reject(new Error(`Unexpected fetch URL: ${urlStr}`));
      };

      const profile = await exchangeToken("oidc-assertion-rotate");
      assert.equal(profile.user_id, "u-rotate");
      assert.equal(getStoredAccessToken(), "tok-fresh-next");
      assert.equal(logoutAuthHeader, "Bearer tok-existing-prev");
      assert.ok(logoutSignal instanceof AbortSignal, "revokeTokenBestEffort must pass an AbortSignal");
      assert.equal(logoutSignal.aborted, true, "hanging /identity/logout must be aborted by timeout signal");
      assert.equal(logoutAborted, true);
      assert.ok(
        scheduledTimeouts.includes(5_000),
        "revokeTokenBestEffort must schedule a bounded 5000ms timeout via fetchWithTimeout"
      );
    });
  } finally {
    globalThis.setTimeout = originalSetTimeout;
    globalThis.fetch = originalFetch;
  }
});

test("resolveApiBase defaults to same-origin in production when unset and trims trailing slashes", () => {
  assert.equal(resolveApiBase(undefined, true), "");
  assert.equal(resolveApiBase(undefined, false), "http://127.0.0.1:8000");
  assert.equal(resolveApiBase("", true), "");
  assert.equal(resolveApiBase("https://api.songnhat.vn/", true), "https://api.songnhat.vn");
});
