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

const { detectSuspectedPii, buildInternalCopyText } = formatMod;
const { ApiError, fetchWithTimeout, formatApiError, getSnapshotAge } = apiMod;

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
  assert.deepEqual(detectSuspectedPii("Chiết khấu 12% cho khách B2B theo Điều 4.2"), []);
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

  // 429 distinguishes QUOTA_EXCEEDED vs concurrent sessions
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
    'API 422: {"error_code":"CORPUS_CEILING_EXCEEDED","detail":"Limit 500 passages exceeded"}'
  );
  assert.match(formatApiError(err422Ceiling), /giới hạn kho tri thức/i);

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
  const { createLatestDebouncedLoader } = require(path.join(distRoot, "lib", "latestLoader.js"));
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
