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
const { ApiError, formatApiError } = apiMod;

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
