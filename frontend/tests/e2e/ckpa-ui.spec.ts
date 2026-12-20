import crypto from "node:crypto";

import { expect, test, type Locator, type Page } from "@playwright/test";

const MOCK_HANDOVER_ZIP_BYTES = Buffer.from([
  0x50, 0x4b, 0x05, 0x06, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
]);
const MOCK_HANDOVER_SHA256 = crypto
  .createHash("sha256")
  .update(MOCK_HANDOVER_ZIP_BYTES)
  .digest("hex");

/** Open an Astryx Selector popover and choose an option by visible label. */
async function selectAstryxOption(
  page: Page,
  trigger: Locator,
  optionName: string | RegExp
) {
  await trigger.click();
  await page
    .getByRole("option", { name: optionName, exact: typeof optionName === "string" })
    .click();
}

/** Return the Astryx ChatComposer editable textbox (contenteditable role="textbox"). */
function getChatComposerInput(page: Page): Locator {
  return page.getByRole("textbox", { name: "Message input" });
}

/** Submit the current question inside Astryx ChatComposer. */
async function submitChatComposer(page: Page) {
  const sendBtn = page.getByRole("button", { name: /^Send$/i });
  if ((await sendBtn.count()) > 0) {
    await sendBtn.first().click();
    return;
  }
  const composerInput = getChatComposerInput(page);
  await composerInput.focus();
  await page.keyboard.press("Control+Enter");
}

import type {
  AdminOpsSummary,
  AnswerPackage,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  DocumentLineageResponse,
  EmergencyDisableState,
  FeedbackCandidateItem,
  InstantWithdrawalResponse,
  LifecycleTransitionResponse,
  PassageSummary,
  PilotEffortCreateRequest,
  PilotEffortListResponse,
  PilotEffortLogItem,
  PilotEffortOutcome,
  PolicyLifecycleStatus,
  ReferralItem,
  SnapshotAgeResponse,
  UnansweredTopicCount,
} from "../../src/types/answer";

const MOCK_ANSWER_TELEMETRY_HEADERS = {
  "X-Request-ID": "req-e2e-001",
  "X-CKPA-Input-Tokens": "1420",
  "X-CKPA-Output-Tokens": "310",
  "X-CKPA-Estimated-Cost-Vnd": "125.5",
  "X-CKPA-Prompt-Version": "v2.4-vi",
  "X-CKPA-Guidance-Length-Status": "within_range",
  "X-CKPA-Silent-Truncation": "false",
  "X-CKPA-Repair-Attempted": "false",
  "X-CKPA-Dropped-Passages": "",
  "X-CKPA-Stage-Timings-Ms": JSON.stringify({ retrieval: 85, llm: 920, verify: 42 }),
  "Access-Control-Expose-Headers": [
    "X-Request-ID",
    "X-CKPA-Input-Tokens",
    "X-CKPA-Output-Tokens",
    "X-CKPA-Estimated-Cost-Vnd",
    "X-CKPA-Prompt-Version",
    "X-CKPA-Guidance-Length-Status",
    "X-CKPA-Silent-Truncation",
    "X-CKPA-Repair-Attempted",
    "X-CKPA-Dropped-Passages",
    "X-CKPA-Stage-Timings-Ms",
  ].join(", "),
};

const MOCK_PASSAGE: PassageSummary = {
  passage_id: "PSG-001",
  document_id: "DOC-001",
  document_version_id: "DVER-001",
  title: "Chính sách Chiết khấu Thương mại B2B",
  content:
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt trong vòng 24 giờ làm việc.",
  source_ref: "POL-B2B-2026#dieu-4-2",
  page_number: 4,
  clause_ref: "Điều 4.2",
  language: "vi",
  scope: "company:SN;branch:all;role:sales;customer_category:B2B;product:all;transaction_scope:all",
  audience: ["sales", "steward"],
  status: "effective",
  has_essential_attachments: false,
  effective_from: "2026-01-01",
  effective_to: null,
  supersedes: null,
  is_tombstoned: false,
};

const MOCK_WITHDRAWN_PASSAGE: PassageSummary = {
  ...MOCK_PASSAGE,
  passage_id: "PSG-WITHDRAWN-000",
  document_version_id: "DVER-000",
  clause_ref: "Điều 4.1 (bản cũ)",
  status: "withdrawn",
  effective_from: "2025-01-01",
  effective_to: "2025-12-31",
  is_tombstoned: true,
};

const MOCK_SUPERSEDED_PASSAGE: PassageSummary = {
  ...MOCK_PASSAGE,
  passage_id: "PSG-SUPERSEDED-2025",
  document_version_id: "DVER-2025",
  clause_ref: "Điều 4.0 (phiên bản 2025)",
  content:
    "Phiên bản lịch sử 2025: Chiết khấu từ 8% đến 12% cho khách hàng B2B phải được Trưởng phòng Kinh doanh phê duyệt.",
  status: "superseded",
  effective_from: "2025-01-01",
  effective_to: "2025-12-31",
  is_tombstoned: false,
};

const MOCK_LINEAGE: DocumentLineageResponse = {
  document_id: "DOC-001",
  title: "Chính sách Chiết khấu Thương mại B2B",
  policy_family: "commercial_quoting_approval",
  authority_tier: "policy",
  owner: "Giám đốc Kinh doanh",
  versions: [
    {
      document_version_id: "DVER-001",
      status: "effective",
      recorded_at: "2026-01-01T08:00:00+07:00",
      effective_from: "2026-01-01",
      effective_to: null,
      supersedes: "DVER-000",
    },
    {
      document_version_id: "DVER-000",
      status: "withdrawn",
      recorded_at: "2025-01-01T08:00:00+07:00",
      effective_from: "2025-01-01",
      effective_to: "2025-12-31",
      supersedes: null,
    },
  ],
};

const MOCK_SNAPSHOT_AGE: SnapshotAgeResponse = {
  last_successful_import_at: "2026-12-03T04:00:00+07:00",
  snapshot_age_hours: 2,
  snapshot_age_seconds: 7200,
  staleness_threshold_hours: 25,
  is_stale: false,
};

const MOCK_ANSWER_PACKAGE: AnswerPackage = {
  answer_id: "ANS-001",
  task_id: "TASK-001",
  status: "answered",
  original_question: "Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?",
  governing_date: "2026-12-03",
  timezone: "Asia/Ho_Chi_Minh",
  scope: "company:SN;branch:HCM;role:sales;customer_category:B2B;product:all;transaction_scope:all",
  is_historical: false,
  is_future_preview: false,
  guidance_text:
    "Đối với báo giá chiết khấu 12% áp dụng cho nhóm khách hàng B2B, nhân viên kinh doanh cần trình Giám đốc Kinh doanh phê duyệt trước khi phát hành báo giá chính thức.",
  guidance_word_count: 32,
  verbatim_quotes: [
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt trong vòng 24 giờ làm việc.",
  ],
  citations: [
    {
      document_id: "DOC-001",
      document_version_id: "DVER-001",
      passage_id: "PSG-001",
      title: "Chính sách Chiết khấu Thương mại B2B",
      page_number: 4,
      clause_ref: "Điều 4.2",
      quoted_text:
        "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt.",
      evidence_url: "/evidence?passage_id=PSG-001",
      effective_date: "2026-01-01",
      owner: "Giám đốc Kinh doanh",
    },
  ],
  critical_fields: [
    {
      field_id: "CF-DISC-12",
      policy_id: "POL-001",
      policy_version_id: "PVER-001",
      document_version_id: "DVER-001",
      field_name: "Mức chiết khấu B2B",
      field_type: "number",
      operator: "<=",
      value: "15",
      unit: "%",
      currency: null,
      approval_role: "Giám đốc Kinh doanh",
      time_limit: "24 giờ",
      exception_condition: null,
      required_documents: ["Phiếu đề xuất báo giá"],
      source_clause: "Điều 4.2",
      status: "effective",
    },
  ],
  missing_facts: [],
  hold_reason: null,
  uncertainty_note: null,
  referral_target: null,
  internal_use_warning:
    "Hướng dẫn nội bộ — kiểm tra nguồn hiện hành và thẩm quyền trước khi thực thi.",
  o1_enabled: false,
  o1_record: null,
  snapshot_age_hours: 2,
  llm_calls_used: 1,
};

const MOCK_HOLD_ANSWER_PACKAGE: AnswerPackage = {
  ...MOCK_ANSWER_PACKAGE,
  answer_id: "ANS-HOLD-001",
  task_id: "TASK-HOLD-001",
  status: "hold_and_refer",
  original_question: "Báo giá chiết khấu ngoại lệ 25% cho khách B2B cần hồ sơ gì?",
  guidance_text:
    "Chưa đủ căn cứ chính sách hiệu lực cho mức chiết khấu 25%; hệ thống tạm dừng kết luận và đề nghị chuyển Chủ sở hữu chính sách.",
  guidance_word_count: 24,
  verbatim_quotes: [],
  citations: [],
  critical_fields: [],
  missing_facts: ["Phê duyệt ngoại lệ của Ban Giám đốc"],
  hold_reason: "Mức chiết khấu 25% vượt ngưỡng tối đa 15% trong chính sách hiện hành.",
  uncertainty_note: "Không suy đoán ngoại lệ ngoài phạm vi văn bản hiệu lực.",
  referral_target: "policy_owner",
};

const MOCK_REFERRALS: ReferralItem[] = [
  {
    id: "REF-001",
    task_id: "TASK-001",
    answer_package_id: "ANS-001",
    requester_id: "sales-01",
    owner_role: "policy_owner",
    target_owner: "Giám đốc Kinh doanh",
    policy_family: "commercial_quoting_approval",
    question_summary: "Xin ngoại lệ chiết khấu 18% cho hợp đồng B2B năm 2026.",
    hold_reason: "Mức chiết khấu vượt ngưỡng tối đa 15%.",
    status: "referred",
    owner_response: null,
    owner_responded_at: null,
    responded_by: null,
    resolution_note: null,
    closed_at: null,
    closed_by: null,
    created_at: "2026-12-03T08:30:00+07:00",
  },
];

const MOCK_FEEDBACK_CANDIDATES: FeedbackCandidateItem[] = [
  {
    id: "FBC-001",
    task_id: "TASK-001",
    answer_package_id: "ANS-001",
    reporter_id: "sales-02",
    reason: "missing_exception",
    unanswered_topic: "Chiết khấu thanh toán sớm",
    comment: "Thiếu ngoại lệ cho khách hàng thanh toán trước hạn 100%.",
    candidate_status: "feedback_candidate",
    auto_applied: false,
    created_at: "2026-12-03T09:00:00+07:00",
  },
];

const MOCK_UNANSWERED_TOPICS: UnansweredTopicCount[] = [
  { topic: "Chiết khấu thanh toán sớm", count: 6 },
];

const MOCK_COST_METER: CostMeterSummary = {
  month_key: "2026-12",
  total_packages: 120,
  package_quota: 500,
  total_llm_calls: 85,
  llm_call_quota: 1000,
  total_input_tokens: 42000,
  total_output_tokens: 15000,
  total_estimated_cost_vnd: 245000,
  hold_count: 4,
  error_count: 1,
};

const MOCK_ADMIN_SUMMARY: AdminOpsSummary = {
  timezone: "Asia/Ho_Chi_Minh",
  answer_streaming_enabled: false,
  snapshot_staleness_threshold_hours: 25,
  cache_withdrawal_max_seconds: 300,
  pilot_max_named_users: 20,
  pilot_max_concurrent_sessions: 5,
  corpus_max_documents: 30,
  corpus_max_passages: 300,
  corpus_max_critical_fields: 50,
  indexed_passages_count: 280,
  active_passages_count: 300,
  embedding_provider_configured: true,
};

const MOCK_USER_PROFILE = {
  user_id: "p5-anh-khoa",
  email: "anh.khoa@songnhat.vn",
  roles: ["administrator", "privacy_security_owner"],
  company: "SongNhat",
  branch: "HCM",
  allowed_audiences: ["reader", "administrator", "privacy_security_owner"],
};

const MOCK_CSV_REPORT: CsvValidationReport = {
  batch_type: "full_snapshot",
  source_type: "passages",
  expected_rows: 10,
  received_rows: 10,
  accepted_rows: 10,
  rejected_rows: 0,
  quarantined_rows: 0,
  batch_id: "BATCH-2026-12-06",
  imported_rows: 10,
  snapshot_age_seconds: 5,
};

const MOCK_CHANGE_IMPACTS: ChangeImpactReportItem[] = [
  {
    id: "CIR-001",
    event_type: "lifecycle_effective",
    source_type: "policy_version",
    source_id: "PVER-001",
    document_version_id: "DVER-001",
    policy_version_id: "PVER-001",
    actor_id: "p5-anh-khoa",
    reason: "Phát hành chính sách chiết khấu B2B năm 2026",
    stale_answers_marked: 2,
    active_view_refresh_interval_seconds: 60,
    created_at: "2026-12-06T09:00:00+07:00",
  },
];

const INITIAL_EFFORT_LOGS: PilotEffortLogItem[] = [
  {
    id: "EFF-001",
    task_id: "TASK-001",
    answer_package_id: "ANS-001",
    actor_id: MOCK_USER_PROFILE.user_id,
    pilot_arm: "arm_b_ckpa",
    outcome: "resolved",
    lookup_seconds: 12,
    verify_seconds: 18,
    manual_rework_seconds: 0,
    total_seconds: 30,
    is_lost_effort: false,
    note: "Đã đối chiếu điều khoản chiết khấu B2B",
    created_at: "2026-12-06T09:30:00+07:00",
  },
];

const EFFORT_NOTE_PHONE_RE = /(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){8,10}(?!\d)/;
const EFFORT_NOTE_EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;

function buildEffortListResponse(items: PilotEffortLogItem[]): PilotEffortListResponse {
  const byOutcome: Record<PilotEffortOutcome, number> = {
    resolved: 0,
    needs_referral: 0,
    manual_lookup_needed: 0,
    unused_or_abandoned: 0,
  };
  let totalSeconds = 0;
  let lostEffortCount = 0;
  let totalLostSeconds = 0;

  for (const item of items) {
    byOutcome[item.outcome] = (byOutcome[item.outcome] ?? 0) + 1;
    totalSeconds += item.total_seconds;
    if (item.is_lost_effort) {
      lostEffortCount += 1;
      totalLostSeconds += item.total_seconds;
    }
  }

  return {
    timezone: "Asia/Ho_Chi_Minh",
    summary: {
      distinct_tasks: new Set(items.map((item) => item.task_id)).size,
      total_logs: items.length,
      avg_total_seconds: items.length > 0 ? totalSeconds / items.length : 0,
      resolved_count: byOutcome.resolved,
      resolved_rate: items.length > 0 ? byOutcome.resolved / items.length : 0,
      lost_effort_count: lostEffortCount,
      total_lost_seconds: totalLostSeconds,
      by_outcome: byOutcome,
    },
    items,
  };
}

function buildEffortCsv(items: PilotEffortLogItem[]): string {
  const headers = [
    "id",
    "task_id",
    "answer_package_id",
    "actor_id",
    "pilot_arm",
    "outcome",
    "lookup_seconds",
    "verify_seconds",
    "manual_rework_seconds",
    "total_seconds",
    "is_lost_effort",
    "note",
    "created_at_vn",
  ];
  const rows = items.map((item) =>
    [
      item.id,
      item.task_id,
      item.answer_package_id ?? "",
      item.actor_id,
      item.pilot_arm,
      item.outcome,
      item.lookup_seconds,
      item.verify_seconds,
      item.manual_rework_seconds,
      item.total_seconds,
      item.is_lost_effort ? "true" : "false",
      `"${(item.note ?? "").replace(/"/g, '""')}"`,
      item.created_at,
    ].join(",")
  );
  return `\uFEFF${headers.join(",")}\n${rows.join("\n")}\n`;
}

async function seedAuthSession(
  page: Page,
  profile: typeof MOCK_USER_PROFILE = MOCK_USER_PROFILE
) {
  await page.addInitScript((userProfile) => {
    window.sessionStorage.setItem("ckpa_access_token", "mock-jwt-token-for-e2e-tests");
    window.sessionStorage.setItem("ckpa_user_profile", JSON.stringify(userProfile));
  }, profile);
}

async function setupApiMocks(page: Page) {
  let referralsState: ReferralItem[] = MOCK_REFERRALS.map((item) => ({ ...item }));
  let effortLogsState: PilotEffortLogItem[] = INITIAL_EFFORT_LOGS.map((item) => ({ ...item }));
  let emergencyState: EmergencyDisableState = {
    disabled: false,
    reason: null,
    fallback_mode: "normal",
    actor_id: null,
    updated_at_vn: null,
    source: "redis",
  };

  // Root health probes used by AppShell and DiagnosticsHealthPanel
  await page.route("**/health/ready", async (route) => {
    await route.fulfill({
      json: {
        status: "ready",
        onnx_prewarm: "ready",
        dependencies: { postgres: "ok", redis: "ok" },
      },
    });
  });
  await page.route("**/ready", async (route) => {
    await route.fulfill({
      json: {
        status: "ready",
        onnx_prewarm: "ready",
        dependencies: { postgres: "ok", redis: "ok" },
      },
    });
  });
  await page.route("**/health", async (route) => {
    await route.fulfill({
      json: {
        status: "ok",
        version: "1.0.0",
        mounted_modules: 12,
        streaming_enabled: false,
        timezone: "Asia/Ho_Chi_Minh",
      },
    });
  });

  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    const path = url.pathname;

    if (method === "POST" && path.endsWith("/api/v1/identity/token")) {
      return route.fulfill({
        json: {
          access_token: "mock-jwt-token-for-e2e-tests",
          token_type: "bearer",
          expires_in_seconds: 3600,
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/identity/me")) {
      return route.fulfill({ json: MOCK_USER_PROFILE });
    }
    if (method === "POST" && path.endsWith("/api/v1/identity/logout")) {
      return route.fulfill({ json: { status: "logged_out" } });
    }
    if (method === "GET" && path.endsWith("/api/v1/identity/iam-status")) {
      return route.fulfill({
        json: {
          app_env: "pilot",
          isolated_from_production: true,
          isolation_layers: { db: true, redis: true, auth: true },
          llm_allow_training: false,
          llm_zero_data_retention: true,
          llm_telemetry_enabled: false,
          core_system_roles: [
            "reader",
            "policy_owner",
            "steward",
            "referral_handler",
            "administrator",
            "privacy_security_owner",
            "independent_evaluator",
          ],
          named_users_count: 10,
          max_named_users: 20,
          active_sessions_count: 2,
          max_concurrent_sessions: 5,
          audit_events_count: 42,
        },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/identity/check-permission")) {
      const body = (route.request().postDataJSON() ?? {}) as { required_audiences?: string[] };
      return route.fulfill({
        json: {
          allowed: true,
          user_id: MOCK_USER_PROFILE.user_id,
          effective_roles: MOCK_USER_PROFILE.roles,
          required_audiences: body.required_audiences ?? ["reader"],
        },
      });
    }
    if (
      method === "POST" &&
      (path.endsWith("/api/v1/answer") ||
        path.endsWith("/api/v1/answer/follow-up") ||
        path.endsWith("/api/v1/answer/regenerate"))
    ) {
      return route.fulfill({
        headers: MOCK_ANSWER_TELEMETRY_HEADERS,
        json: MOCK_ANSWER_PACKAGE,
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/validation/verify")) {
      return route.fulfill({
        json: {
          is_valid: true,
          stale: false,
          verified_citations_count: 1,
          errors: [],
          active_view_refresh_interval_seconds: 60,
        },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/retrieval/search")) {
      const body = (route.request().postDataJSON() ?? {}) as {
        query?: string;
        statuses?: PolicyLifecycleStatus[];
        governing_date?: string;
        allow_historical?: boolean;
      };
      const pool: PassageSummary[] = [MOCK_PASSAGE, MOCK_WITHDRAWN_PASSAGE];
      if (
        body.governing_date ||
        (Array.isArray(body.statuses) && body.statuses.includes("superseded"))
      ) {
        if (body.governing_date) {
          pool.push(MOCK_SUPERSEDED_PASSAGE);
        }
      }
      const filtered =
        Array.isArray(body.statuses) && body.statuses.length > 0
          ? pool.filter((item) => body.statuses!.includes(item.status))
          : pool;
      return route.fulfill({
        json: {
          passages: filtered,
          total_candidates_filtered: filtered.length,
          normalized_query: (body.query ?? "").toLowerCase(),
          expanded_terms: ["báo giá", "b2b"],
          preserved_negations: [],
        },
      });
    }
    if (method === "GET" && path.includes("/api/v1/knowledge/passages/")) {
      if (path.endsWith(`/${MOCK_WITHDRAWN_PASSAGE.passage_id}`)) {
        return route.fulfill({
          status: 409,
          json: { error_code: "POLICY_WITHDRAWN", detail: "Tài liệu đã bị thu hồi." },
        });
      }
      if (path.endsWith(`/${MOCK_SUPERSEDED_PASSAGE.passage_id}`)) {
        return route.fulfill({ json: MOCK_SUPERSEDED_PASSAGE });
      }
      return route.fulfill({ json: MOCK_PASSAGE });
    }
    if (
      method === "GET" &&
      path.includes("/api/v1/knowledge/documents/") &&
      path.endsWith("/lineage")
    ) {
      return route.fulfill({ json: MOCK_LINEAGE });
    }
    if (method === "GET" && path.endsWith("/api/v1/knowledge/snapshot-age")) {
      return route.fulfill({ json: MOCK_SNAPSHOT_AGE });
    }
    if (method === "GET" && /\/api\/v1\/policy\/versions\/[^/]+\/critical-fields$/.test(path)) {
      return route.fulfill({ json: MOCK_ANSWER_PACKAGE.critical_fields });
    }
    if (method === "POST" && path.endsWith("/api/v1/policy/threshold-check")) {
      const body = (route.request().postDataJSON() ?? {}) as {
        operator?: string;
        actual_value?: string;
        threshold_value?: string;
      };
      return route.fulfill({
        json: {
          satisfied: true,
          operator: body.operator ?? "<=",
          actual_value: body.actual_value ?? "12",
          threshold_value: body.threshold_value ?? "15",
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/policy/authority-matrix")) {
      return route.fulfill({
        json: [
          {
            id: "AUTH-001",
            policy_family: "commercial_quoting_approval",
            authority_tier: "policy",
            owner_role: "policy_owner",
            owner_name: "Giám đốc Kinh doanh",
            backup_owner: "Phó Giám đốc Kinh doanh",
            escalation_sla_hours: 24,
          },
        ],
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/referral")) {
      const statusParam = url.searchParams.get("status");
      const taskIdParam = url.searchParams.get("task_id");
      const filtered = referralsState.filter(
        (item) =>
          (!statusParam || item.status === statusParam) &&
          (!taskIdParam || item.task_id === taskIdParam)
      );
      return route.fulfill({ json: filtered });
    }
    if (method === "GET" && /\/api\/v1\/referral\/[^/]+$/.test(path)) {
      const referralId = decodeURIComponent(path.split("/").pop() ?? "");
      const found = referralsState.find((item) => item.id === referralId) ?? referralsState[0];
      return route.fulfill({ json: found });
    }
    if (method === "POST" && path.endsWith("/api/v1/referral")) {
      const body = route.request().postDataJSON() as {
        task_id: string;
        answer_package_id?: string | null;
        owner_role?: string | null;
        target_owner: string;
        policy_family: ReferralItem["policy_family"];
        question_summary: string;
        hold_reason?: string | null;
        minimal_context?: Record<string, unknown>;
      };
      if (body.hold_reason && body.hold_reason.length > 512) {
        return route.fulfill({
          status: 422,
          json: {
            error_code: "VALIDATION_ERROR",
            detail: [{ loc: ["body", "hold_reason"], msg: "String should have at most 512 characters" }],
          },
        });
      }
      const created: ReferralItem = {
        id: `REF-${String(referralsState.length + 1).padStart(3, "0")}`,
        task_id: body.task_id,
        answer_package_id: body.answer_package_id ?? null,
        requester_id: MOCK_USER_PROFILE.user_id,
        owner_role: body.owner_role ?? "policy_owner",
        target_owner: body.target_owner,
        policy_family: body.policy_family,
        question_summary: body.question_summary,
        hold_reason: body.hold_reason ?? null,
        minimal_context: body.minimal_context ?? {},
        status: "referred",
        owner_response: null,
        owner_responded_at: null,
        responded_by: null,
        resolution_note: null,
        closed_at: null,
        closed_by: null,
        created_at: "2026-12-06T11:00:00+07:00",
      };
      referralsState = [created, ...referralsState];
      return route.fulfill({ status: 201, json: created });
    }
    if (method === "POST" && path.endsWith("/api/v1/referral/annex-b")) {
      const body = (route.request().postDataJSON() ?? {}) as {
        case_id?: string;
        task_id?: string;
        question?: string;
      };
      const created: ReferralItem = {
        id: `REF-ANXB-${String(referralsState.length + 1).padStart(3, "0")}`,
        task_id: body.task_id ?? "TASK-ANXB-001",
        answer_package_id: null,
        requester_id: MOCK_USER_PROFILE.user_id,
        owner_role: "policy_owner",
        target_owner: "Giám đốc Kinh doanh",
        policy_family: "commercial_quoting_approval",
        question_summary: body.question ?? "Ngoại lệ Annex B",
        hold_reason: "HOLD_ANS07",
        minimal_context: { case_id: body.case_id ?? "SC-02" },
        status: "referred",
        owner_response: null,
        owner_responded_at: null,
        responded_by: null,
        resolution_note: null,
        closed_at: null,
        closed_by: null,
        created_at: "2026-12-06T11:30:00+07:00",
      };
      referralsState = [created, ...referralsState];
      return route.fulfill({
        status: 201,
        json: {
          case_id: body.case_id ?? "SC-02",
          matrix_id: "B-02",
          hold_reason: "HOLD_ANS07",
          referral_created: true,
          referral: created,
        },
      });
    }
    if (method === "PATCH" && /\/api\/v1\/referral\/[^/]+$/.test(path)) {
      const referralId = decodeURIComponent(path.split("/").pop() ?? "");
      const body = route.request().postDataJSON() as {
        status: ReferralItem["status"];
        owner_response?: string;
        resolution_note?: string;
      };
      referralsState = referralsState.map((item) =>
        item.id === referralId
          ? {
              ...item,
              status: body.status,
              owner_response: body.owner_response ?? item.owner_response,
              responded_by:
                body.status === "owner_responded"
                  ? MOCK_USER_PROFILE.user_id
                  : item.responded_by,
              owner_responded_at:
                body.status === "owner_responded"
                  ? "2026-12-06T10:00:00+07:00"
                  : item.owner_responded_at,
              resolution_note: body.resolution_note ?? item.resolution_note,
              closed_by: body.status === "closed" ? MOCK_USER_PROFILE.user_id : item.closed_by,
              closed_at:
                body.status === "closed" ? "2026-12-06T10:30:00+07:00" : item.closed_at,
            }
          : item
      );
      const updated = referralsState.find((item) => item.id === referralId) ?? referralsState[0];
      return route.fulfill({ json: updated });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/candidates")) {
      const reasonParam = url.searchParams.get("reason");
      const filtered = reasonParam
        ? MOCK_FEEDBACK_CANDIDATES.filter((item) => item.reason === reasonParam)
        : MOCK_FEEDBACK_CANDIDATES;
      return route.fulfill({ json: filtered });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/unanswered-topics")) {
      return route.fulfill({ json: MOCK_UNANSWERED_TOPICS });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/curation-export")) {
      return route.fulfill({
        json: {
          exported_at: "2026-12-06T10:00:00+07:00",
          pii_redacted: true,
          auto_applied: false,
          total_candidates: MOCK_FEEDBACK_CANDIDATES.length,
          candidates: MOCK_FEEDBACK_CANDIDATES,
        },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/feedback/flag")) {
      return route.fulfill({ status: 201, json: MOCK_FEEDBACK_CANDIDATES[0] });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/cost-meter")) {
      return route.fulfill({ json: MOCK_COST_METER });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/logs")) {
      return route.fulfill({
        json: [
          {
            id: "AUD-001",
            created_at: "2026-12-06T09:45:00+07:00",
            actor_id: "p5-anh-khoa",
            action: "policy.withdraw",
            resource_type: "policy_version",
            resource_id: "PVER-001",
            outcome: "allowed",
            detail: "Rút hồi chính sách cũ",
          },
        ],
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/export-open")) {
      return route.fulfill({
        json: {
          format: "ckpa-open-exit",
          schema_version: "2.0",
          timezone: "Asia/Ho_Chi_Minh",
          included_datasets: ["passages", "critical_fields", "audit_logs"],
          record_counts: { passages: 300, critical_fields: 50, audit_logs: 12 },
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/export-open/bundle")) {
      return route.fulfill({
        status: 200,
        contentType: "application/zip",
        headers: {
          "Content-Disposition": 'attachment; filename="ckpa-open-exit-bundle.zip"',
          "X-CKPA-Export-SHA256": MOCK_HANDOVER_SHA256,
          "Access-Control-Expose-Headers": "Content-Disposition, X-CKPA-Export-SHA256",
        },
        body: MOCK_HANDOVER_ZIP_BYTES,
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/audit/effort-logs")) {
      const body = route.request().postDataJSON() as PilotEffortCreateRequest;
      const note = body.note?.trim() ?? "";
      if (note && (EFFORT_NOTE_PHONE_RE.test(note) || EFFORT_NOTE_EMAIL_RE.test(note))) {
        return route.fulfill({
          status: 422,
          json: {
            detail: "Ghi chú chứa dữ liệu nhạy cảm (SĐT/Email). Vui lòng ẩn danh trước khi lưu.",
          },
        });
      }
      const lookupSeconds = Math.max(0, Math.round(body.lookup_seconds ?? 0));
      const verifySeconds = Math.max(0, Math.round(body.verify_seconds ?? 0));
      const reworkSeconds = Math.max(0, Math.round(body.manual_rework_seconds ?? 0));
      const created: PilotEffortLogItem = {
        id: `EFF-${String(effortLogsState.length + 1).padStart(3, "0")}`,
        task_id: body.task_id,
        answer_package_id: body.answer_package_id ?? null,
        actor_id: MOCK_USER_PROFILE.user_id,
        pilot_arm: body.pilot_arm ?? "arm_b_ckpa",
        outcome: body.outcome,
        lookup_seconds: lookupSeconds,
        verify_seconds: verifySeconds,
        manual_rework_seconds: reworkSeconds,
        total_seconds: lookupSeconds + verifySeconds + reworkSeconds,
        is_lost_effort: body.outcome !== "resolved" || reworkSeconds > 0,
        note: note || null,
        created_at: "2026-12-06T10:15:00+07:00",
      };
      effortLogsState = [created, ...effortLogsState];
      return route.fulfill({ status: 201, json: created });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/effort-logs/export.csv")) {
      const outcomeFilter = url.searchParams.get("outcome") as PilotEffortOutcome | null;
      const pilotArmFilter = url.searchParams.get("pilot_arm");
      const filtered = effortLogsState.filter(
        (item) =>
          (!outcomeFilter || item.outcome === outcomeFilter) &&
          (!pilotArmFilter || item.pilot_arm === pilotArmFilter)
      );
      return route.fulfill({
        status: 200,
        contentType: "text/csv; charset=utf-8",
        headers: {
          "Content-Disposition": 'attachment; filename="ckpa-pilot-effort.csv"',
        },
        body: buildEffortCsv(filtered),
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/effort-logs")) {
      const outcomeFilter = url.searchParams.get("outcome") as PilotEffortOutcome | null;
      const pilotArmFilter = url.searchParams.get("pilot_arm");
      const filtered = effortLogsState.filter(
        (item) =>
          (!outcomeFilter || item.outcome === outcomeFilter) &&
          (!pilotArmFilter || item.pilot_arm === pilotArmFilter)
      );
      return route.fulfill({ json: buildEffortListResponse(filtered) });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/manual-csv-fallback")) {
      const dataset = url.searchParams.get("dataset") ?? "passages";
      return route.fulfill({
        status: 200,
        contentType: "text/csv; charset=utf-8",
        headers: {
          "Content-Disposition": `attachment; filename="${dataset}.csv"`,
          "Access-Control-Expose-Headers": "Content-Disposition",
        },
        body: "\uFEFFpassage_id,title\nPSG-001,Chính sách B2B\n",
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/ops-summary")) {
      return route.fulfill({ json: MOCK_ADMIN_SUMMARY });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/uptime-probe")) {
      return route.fulfill({
        json: {
          uptime_percent: 99.95,
          target_sla_percent: 99.5,
          sla_met: true,
          healthy_probes: 199,
          total_probes: 200,
          within_support_window: true,
          support_hours_start: "08:00",
          support_hours_end: "17:00",
          timezone: "Asia/Ho_Chi_Minh",
          checked_at_vn: "2026-12-08T10:00:00+07:00",
          components: { api: true, postgres: true, redis: true },
        },
      });
    }
    if (method === "POST" && /\/api\/v1\/admin\/policies\/.+\/transition$/.test(path)) {
      const segments = path.split("/");
      const policyVersionId = decodeURIComponent(segments[segments.length - 2] ?? "PVER-001");
      const body = route.request().postDataJSON() as {
        target_status: LifecycleTransitionResponse["current_status"];
        reason: string;
      };
      const transitionResponse: LifecycleTransitionResponse = {
        policy_version_id: policyVersionId,
        previous_status: "draft",
        current_status: body.target_status,
        actor_id: MOCK_USER_PROFILE.user_id,
        change_impact_report_id: "CIR-001",
      };
      return route.fulfill({ json: transitionResponse });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/emergency-disable")) {
      return route.fulfill({ json: emergencyState });
    }
    if (method === "POST" && path.endsWith("/api/v1/admin/emergency-disable")) {
      const body = route.request().postDataJSON() as { disabled: boolean; reason: string };
      emergencyState = {
        disabled: body.disabled,
        reason: body.reason,
        fallback_mode: body.disabled ? "manual_search_and_referral" : "normal",
        actor_id: MOCK_USER_PROFILE.user_id,
        updated_at_vn: "2026-12-08T02:45:00+07:00",
        source: "redis",
      };
      return route.fulfill({ json: emergencyState });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/change-impacts")) {
      return route.fulfill({ json: MOCK_CHANGE_IMPACTS });
    }
    if (method === "POST" && path.endsWith("/api/v1/ingestion/csv/validate")) {
      return route.fulfill({ json: MOCK_CSV_REPORT });
    }
    if (method === "POST" && path.endsWith("/api/v1/ingestion/csv/import")) {
      return route.fulfill({ json: MOCK_CSV_REPORT });
    }
    if (method === "GET" && path.endsWith("/api/v1/ingestion/quarantine")) {
      return route.fulfill({ json: [] });
    }
    if (method === "POST" && path.endsWith("/api/v1/ingestion/o1/context/import")) {
      return route.fulfill({
        status: 403,
        json: {
          error_code: "O1_OPTION_DISABLED_IN_BASE_SCOPE",
          detail: "Option O1 bị khóa cứng fail-closed ở Base Scope.",
        },
      });
    }
    if (method === "POST" && /\/api\/v1\/admin\/policies\/.+\/withdraw$/.test(path)) {
      const segments = path.split("/");
      const policyVersionId = decodeURIComponent(segments[segments.length - 2] ?? "PVER-001");
      const withdrawRes: InstantWithdrawalResponse = {
        policy_version_id: policyVersionId,
        status: "withdrawn",
        stale_answers_marked: 3,
        cache_purge_deadline_seconds: 300,
        cache_purge_duration_seconds: 0.42,
        worker_duration_seconds: 0.18,
        end_to_end_duration_seconds: 0.65,
        cache_purge_source: "redis_pubsub",
        cache_purge_completed_at: "2026-12-08T02:45:01+07:00",
        change_impact_report_id: "CIR-WITHDRAW-001",
      };
      return route.fulfill({ json: withdrawRes });
    }
    if (method === "GET" && path.endsWith("/api/v1/identity/dev-users")) {
      return route.fulfill({
        json: [
          {
            user_id: "s5-ngoc-duy",
            email: "ngoc.duy@songnhat.vn",
            full_name: "Ngô Ngọc Duy",
            roles: ["administrator"],
          },
          {
            user_id: "p4-tra-my",
            email: "tra.my@songnhat.vn",
            full_name: "Phạm Trà My",
            roles: ["reader"],
          },
        ],
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/selection/health")) {
      return route.fulfill({
        json: { status: "ok", module: "selection", sub: "deterministic" },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/selection/run")) {
      return route.fulfill({
        json: {
          task_id: "SEL-E2E-001",
          governing_date: "2026-12-08",
          selected_policy_version_ids: ["PVER-001"],
          excluded_count: 0,
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/selection/scope-options")) {
      return route.fulfill({
        json: {
          dimensions: [
            {
              key: "company",
              label_vi: "Công ty",
              options: [
                { value: "SN", label_vi: "SongNhat" },
                { value: "all", label_vi: "Tất cả" },
              ],
            },
            {
              key: "branch",
              label_vi: "Chi nhánh",
              options: [
                { value: "all", label_vi: "Tất cả" },
                { value: "HCM", label_vi: "TP. HCM" },
                { value: "HN", label_vi: "Hà Nội" },
              ],
            },
            {
              key: "role",
              label_vi: "Vai trò",
              options: [
                { value: "all", label_vi: "Tất cả" },
                { value: "sales", label_vi: "Kinh doanh" },
                { value: "cskh", label_vi: "Chăm sóc KH / Bảo hành" },
              ],
            },
            {
              key: "customer_category",
              label_vi: "Nhóm KH",
              options: [
                { value: "all", label_vi: "Tất cả" },
                { value: "b2b", label_vi: "B2B" },
                { value: "b2c", label_vi: "B2C" },
              ],
            },
            {
              key: "product",
              label_vi: "Sản phẩm",
              options: [
                { value: "all", label_vi: "Tất cả" },
                { value: "industrial", label_vi: "Thiết bị công nghiệp" },
              ],
            },
            {
              key: "transaction_scope",
              label_vi: "Phạm vi GD",
              options: [
                { value: "all", label_vi: "Tất cả" },
                { value: "standard_discount", label_vi: "Chiết khấu tiêu chuẩn" },
              ],
            },
          ],
          source: "corpus_db",
        },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/admin/reindex-embeddings")) {
      return route.fulfill({
        status: 202,
        json: {
          dispatched_versions: 11,
          unindexed_passages_before: 12,
          embedding_provider_configured: true,
          message: "Đã gửi 11 phiên bản tài liệu vào hàng đợi lập chỉ mục pgvector.",
        },
      });
    }

    return route.fulfill({ status: 404, json: { detail: `Unmocked ${method} ${path}` } });
  });
}

test.beforeEach(async ({ page }) => {
  await setupApiMocks(page);
});

test("Login page exchanges SSO assertion, supports collapsed Dev Accounts, and redirects to /chat", async ({
  page,
}) => {
  await page.goto("/login");

  await expect(page.getByRole("heading", { name: "Đăng nhập SongNhat CKPA" })).toBeVisible();
  // Dev accounts are collapsed by default in dev builds and intentionally hidden in production builds (SEC 06)
  const devAccountsTrigger = page.getByText("Tài khoản thử nghiệm (Dev / Pilot)");
  if (await devAccountsTrigger.isVisible()) {
    await expect(page.getByTestId("dev-login-reader")).toBeHidden();
    await devAccountsTrigger.click();
    await expect(page.getByTestId("dev-login-reader")).toBeVisible();
  }

  await page.getByLabel("Mã xác thực SSO / OIDC").fill("sso:songnhat:p5-anh-khoa");
  await page.getByRole("button", { name: "Đăng nhập" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  await page.getByTestId("topbar-user-menu-trigger").click();
  await expect(page.getByText(MOCK_USER_PROFILE.email, { exact: true }).first()).toBeVisible();
});

test("Root / redirects to /chat, AppShell renders grouped SideNav, and ManualCsvFallbackPopover downloads CSV", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/");
  await expect(page).toHaveURL(/\/chat$/);

  const sidebar = page.getByLabel("Điều hướng chính");
  await expect(sidebar.getByRole("link", { name: "Tra cứu AI" })).toHaveAttribute("href", "/chat");
  await expect(sidebar.getByRole("link", { name: "Kho nguồn" })).toHaveAttribute(
    "href",
    "/evidence"
  );
  await expect(sidebar.getByRole("link", { name: /Chuyển xử lý/ })).toHaveAttribute(
    "href",
    "/referrals"
  );
  await expect(sidebar.getByRole("link", { name: "Đánh giá độc lập" })).toHaveAttribute(
    "href",
    "/evaluation"
  );
  await expect(sidebar.getByRole("link", { name: "Quản trị vận hành" })).toHaveAttribute(
    "href",
    "/admin"
  );
  await expect(sidebar.getByRole("link", { name: "Tài khoản & Quyền" })).toHaveAttribute(
    "href",
    "/admin/users"
  );

  // ManualCsvFallbackPopover trigger -> 4 datasets -> live CSV download
  const fallbackTrigger = page.getByTestId("manual-csv-fallback-trigger");
  await expect(fallbackTrigger).toBeVisible();
  await fallbackTrigger.click();
  const popover = page.getByTestId("manual-csv-fallback-popover");
  await expect(popover).toBeVisible();
  await expect(popover.getByTestId("manual-csv-download-passages")).toBeVisible();
  await expect(popover.getByTestId("manual-csv-download-critical_fields")).toBeVisible();
  await expect(popover.getByTestId("manual-csv-download-passages_template")).toBeVisible();
  await expect(popover.getByTestId("manual-csv-download-critical_fields_template")).toBeVisible();

  const csvReqPromise = page.waitForRequest(
    (req) =>
      req.method() === "GET" &&
      req.url().includes("/api/v1/admin/manual-csv-fallback") &&
      req.url().includes("dataset=passages")
  );
  const downloadPromise = page.waitForEvent("download");
  await popover.getByTestId("manual-csv-download-passages").click();
  const [, download] = await Promise.all([csvReqPromise, downloadPromise]);
  expect(download.suggestedFilename()).toBe("passages.csv");
});

test("Chat workspace tests 6-dim ChatScopePopover, PII guard, 3-layer Answer Package, 9 X-CKPA-* telemetry, EvidenceDrawer, and EffortBar", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seedAuthSession(page);
  await page.goto("/chat");

  // 1. 6-dim Astryx Selector dropdowns inside ChatScopePopover
  await page.getByTestId("chat-scope-popover-trigger").click();
  const scopeGrid = page.getByTestId("scope-grid");
  await expect(scopeGrid.getByRole("combobox")).toHaveCount(6);
  const branchSelect = scopeGrid.getByRole("combobox", { name: "Chi nhánh" });
  const customerSelect = scopeGrid.getByRole("combobox", { name: "Nhóm KH" });
  await selectAstryxOption(page, branchSelect, "TP. HCM");
  await selectAstryxOption(page, customerSelect, "B2B");
  await expect(branchSelect).toContainText("TP. HCM");
  await expect(customerSelect).toContainText("B2B");
  await page.keyboard.press("Escape");

  // 2. Client PII warning triggers on phone/email input
  const questionInput = getChatComposerInput(page);
  await questionInput.fill("Khách hàng 0912345678 email khach@songnhat.vn hỏi chiết khấu");
  await expect(page.getByTestId("client-pii-warning")).toBeVisible();

  // 3. Click sample chip (clears PII) & submit mocked POST /api/v1/answer
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await expect(page.getByTestId("client-pii-warning")).toBeHidden();
  await submitChatComposer(page);

  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  // O1CompactStrip is hidden when O1 is OFF
  await expect(page.getByTestId("o1-panel-active")).toHaveCount(0);
  await expect(page.getByTestId("guidance-word-count")).toContainText("32 từ");
  await expect(page.getByRole("table")).toContainText("Mức chiết khấu B2B");

  // 3b. Expand collapsible telemetry strip and verify X-CKPA-* headers
  const telemetryCollapsible = page.getByTestId("answer-telemetry-collapsible");
  await telemetryCollapsible.getByText("Thông số kỹ thuật & Telemetry (X-CKPA-*)").click();
  await expect(telemetryCollapsible).toContainText("v2.4-vi");
  await expect(telemetryCollapsible).toContainText("within_range");
  await expect(telemetryCollapsible).toContainText("req-e2e-001");

  // 4. Copy internal summary IconButton (Icon-First aria-label)
  const copyButton = page.getByTestId("copy-internal-summary");
  await expect(copyButton).toBeVisible();
  await expect(copyButton).toHaveAccessibleName("Sao chép tóm tắt tham khảo nội bộ");
  await copyButton.click();

  // 5. Open EvidenceDrawer -> verify passage content, header icon actions, <mark> highlight & Esc close
  await page.getByTestId("open-evidence-drawer").click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByTestId("evidence-drawer-copy")).toBeVisible();
  await expect(drawer.getByTestId("evidence-drawer-open-full")).toBeVisible();
  await expect(drawer).toContainText(MOCK_PASSAGE.content);
  await expect(drawer.locator("mark").first()).toContainText(
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt"
  );
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  // 6. EffortBar client PII guard blocks submit, then clean note logs to POST /api/v1/audit/effort-logs
  const effortBar = page.getByTestId("effort-bar");
  await expect(effortBar).toBeVisible();
  await effortBar.getByTestId("effort-extras-trigger").click();
  const effortNoteInput = page.getByLabel("Ghi chú ngắn (tối đa 300 ký tự)");
  await effortNoteInput.fill("Liên hệ 0912345678 hoặc khach@songnhat.vn");
  await expect(page.getByTestId("effort-pii-warning")).toBeVisible();
  await expect(effortBar.getByRole("button", { name: "Giải quyết được" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Cần chuyển Referral" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Phải tra tay thêm" })).toBeDisabled();

  await effortNoteInput.fill("Đã đối chiếu quy định B2B");
  await expect(page.getByTestId("effort-pii-warning")).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(effortBar.getByRole("button", { name: "Giải quyết được" })).toBeEnabled();

  const effortRequestPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/audit/effort-logs")
  );
  await effortBar.getByRole("button", { name: "Giải quyết được" }).click();
  const effortRequest = await effortRequestPromise;
  expect(effortRequest.postDataJSON()).toMatchObject({
    task_id: "TASK-001",
    outcome: "resolved",
    note: "Đã đối chiếu quy định B2B",
  });
  await expect(page.getByTestId("effort-bar-saved")).toBeVisible();
  await expect(page.getByTestId("effort-bar-saved")).toContainText("Đã ghi nhận");
});

test("Referrals page filters by status, updates via icon-triggered PATCH, opens detail drawer, and switches to Feedback Candidates tab", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/referrals");

  await expect(page.getByText("REF-001", { exact: true })).toBeVisible();
  await expect(page.getByText(MOCK_REFERRALS[0].question_summary)).toBeVisible();

  // Verify server-side status filter chips
  await page.getByRole("button", { name: "Đã đóng" }).click();
  await expect(page.getByText("REF-001", { exact: true })).toBeHidden();
  await page.getByRole("button", { name: /^Tất cả$/ }).click();
  await expect(page.getByText("REF-001", { exact: true })).toBeVisible();

  // Expand inline PATCH form via IconButton and submit
  await page.getByRole("button", { name: "Cập nhật trạng thái phiếu REF-001" }).click();
  await page.getByLabel("Phản hồi xử lý cho REF-001").fill("Đã duyệt ngoại lệ chiết khấu 18%");
  await page.getByRole("button", { name: "Cập nhật", exact: true }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Đã cập nhật trạng thái phiếu REF-001." }).first()
  ).toBeVisible();
  await expect(page.getByText("Phản hồi xử lý: Đã duyệt ngoại lệ chiết khấu 18%")).toBeVisible();

  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(page.getByText("FBC-001")).toBeVisible();
  await expect(page.getByText(MOCK_FEEDBACK_CANDIDATES[0].comment)).toBeVisible();
  await expect(page.getByText("Chiết khấu thanh toán sớm", { exact: true }).first()).toBeVisible();
});

test("Admin page exercises all 5 modular tabs, 2-step ConfirmDialogs, Instant Withdrawal SLA, and Pilot Effort CSV export", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/admin");

  // --- Tab 1: Vận hành & Vòng đời (OpsLifecyclePanel) ---
  await expect(page.getByTestId("admin-tab-ops")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("ops-lifecycle-panel")).toBeVisible();
  await expect(page.getByTestId("ops-summary-card")).toContainText("30 tài liệu · 300 đoạn");
  await expect(page.getByTestId("ops-summary-card")).toContainText("Asia/Ho_Chi_Minh");

  // Lifecycle transition
  await page.getByLabel("Mã phiên bản chính sách (policy_version_id)").fill("PVER-001");
  await selectAstryxOption(
    page,
    page.getByRole("combobox", { name: "Trạng thái đích (7+2)" }),
    "Đã phê duyệt (approved)"
  );
  await page.getByLabel("Lý do chuyển trạng thái").fill("Phê duyệt chính sách mới");
  await page.getByRole("button", { name: "Chuyển trạng thái" }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã chuyển phiên bản PVER-001 từ draft sang approved." })
      .first()
  ).toBeVisible();

  // Change impacts table already populated
  await expect(page.getByText("lifecycle_effective")).toBeVisible();
  await expect(page.getByText("Phát hành chính sách chiết khấu B2B năm 2026")).toBeVisible();

  // Instant Withdraw via 2-step ConfirmDialog + 6 SLA fields
  await page.getByLabel("Mã phiên bản chính sách cần rút hồi").fill("PVER-001");
  await page.getByLabel("Lý do rút hồi khẩn cấp").fill("Cập nhật biểu phí mới");
  await page.getByTestId("instant-withdraw-btn").click();

  const withdrawDialog = page.getByRole("dialog", { name: "Rút hồi tức thì: PVER-001" });
  await expect(withdrawDialog).toBeVisible();
  const withdrawConfirmBtn = withdrawDialog.getByRole("button", { name: "Xác nhận rút hồi tức thì" });
  await expect(withdrawConfirmBtn).toBeDisabled();
  await withdrawDialog.getByRole("checkbox").check();
  await expect(withdrawConfirmBtn).toBeEnabled();
  await withdrawConfirmBtn.click();
  await expect(withdrawDialog).toBeHidden();
  await expect(page.getByTestId("withdraw-sla-card")).toBeVisible();
  await expect(page.getByTestId("withdraw-sla-card")).toContainText("300s");
  await expect(page.getByTestId("withdraw-sla-card")).toContainText("redis_pubsub");

  // Emergency Disable 2-step ConfirmDialog inside OpsLifecyclePanel
  const emergencyCard = page.getByTestId("emergency-disable-card");
  await expect(emergencyCard).toContainText("Hoạt động bình thường");
  await page.getByLabel("Lý do bật/tắt tạm khóa khẩn cấp").fill("Bảo trì khẩn cấp hệ thống");
  await page.getByTestId("emergency-toggle-btn").click();

  const emergencyDialog = page.getByRole("dialog", {
    name: "Bật chế độ tạm khóa khẩn cấp (OPS 05)",
  });
  await expect(emergencyDialog).toBeVisible();
  const emergencyConfirmBtn = emergencyDialog.getByRole("button", { name: "Kích hoạt tạm khóa" });
  await expect(emergencyConfirmBtn).toBeDisabled();
  await emergencyDialog.getByRole("checkbox").check();
  await expect(emergencyConfirmBtn).toBeEnabled();
  await emergencyConfirmBtn.click();
  await expect(emergencyDialog).toBeHidden();
  await expect(emergencyCard).toContainText("Đang tạm khóa");

  // --- Tab 2: Nhập liệu CSV (IngestionPanel) ---
  await page.getByTestId("admin-tab-ingestion").click();
  await expect(page.getByTestId("ingestion-panel")).toBeVisible();
  await expect(page.getByTestId("o1-lock-card")).toBeVisible();
  await page.getByTestId("probe-o1-lock-btn").click();
  await expect(page.getByTestId("o1-lock-card")).toContainText("HTTP 403");

  // --- Tab 3: Bảo mật & Kiểm toán (SecurityAuditPanel) ---
  await page.getByTestId("admin-tab-security").click();
  await expect(page.getByTestId("security-audit-panel")).toBeVisible();
  await expect(page.getByTestId("iam-status-card")).toContainText("Cô lập an toàn");
  await expect(page.getByTestId("security-audit-panel")).toContainText("policy.withdraw");

  // --- Tab 4: Chi phí & Bàn giao (CostHandoverPanel) ---
  await page.getByTestId("admin-tab-cost").click();
  await expect(page.getByTestId("cost-handover-panel")).toBeVisible();
  await expect(page.getByTestId("cost-meter-card")).toContainText("120 / 500");
  await expect(page.getByTestId("cost-meter-card")).toContainText("85 / 1000");
  await expect(page.getByTestId("cost-meter-vnd")).toContainText("245.000");

  const csvRequestPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/effort-logs/export.csv")
  );
  await page.getByTestId("export-effort-csv-btn").click();
  await csvRequestPromise;
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8)." })
      .first()
  ).toBeVisible();

  // --- Tab 5: Hệ thống & Chẩn đoán (DiagnosticsHealthPanel) ---
  await page.getByTestId("admin-tab-diagnostics").click();
  await expect(page.getByTestId("diagnostics-health-panel")).toBeVisible();
  await expect(page.getByTestId("health-probes-card")).toContainText("OFF (INV-03)");
  await expect(page.getByTestId("uptime-probe-card")).toContainText("99.95%");
});

test("Evidence page supports master-detail, 7-state lifecycle filters, CriticalFieldsTab, ThresholdCheckPopover, and withdrawn fail-closed", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/evidence");

  await expect(page.getByTestId("evidence-master-detail")).toBeVisible();
  await expect(page.getByTestId("evidence-freshness-chip")).toBeVisible();

  const filterGroup = page.getByTestId("evidence-status-filters");
  await expect(filterGroup).toBeVisible();
  await expect(filterGroup.getByRole("button")).toHaveCount(8);

  const effectiveChip = filterGroup.getByRole("button", { name: "Đang hiệu lực" });
  await effectiveChip.click();
  await expect(effectiveChip).toHaveAttribute("aria-pressed", "true");

  const searchRequestPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/retrieval/search")
  );
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();
  const searchReq = await searchRequestPromise;
  expect(searchReq.postDataJSON()).toMatchObject({
    query: "chiết khấu B2B",
    statuses: ["effective"],
  });

  await expect(page.getByText("Tìm thấy 1 trích đoạn phù hợp")).toBeVisible();
  await expect(page.getByTestId("evidence-query-diagnostics")).toBeVisible();
  await page.getByTestId("search-result-card-PSG-001").click();

  await expect(page.locator("blockquote")).toContainText(MOCK_PASSAGE.content);
  await expect(page.getByRole("main")).toContainText("01/01/2026");
  await expect(page.locator("#lineage-table")).toContainText("DVER-001");

  // Switch to CriticalFieldsTab & run ThresholdCheckPopover
  await page.getByRole("button", { name: "Trường trọng yếu" }).click();
  await expect(page.getByTestId("critical-fields-table")).toContainText("Mức chiết khấu B2B");

  await page.getByTestId("threshold-check-trigger").click();
  const thresholdForm = page.getByTestId("threshold-check-form");
  await expect(thresholdForm).toBeVisible();
  await thresholdForm.getByLabel(/Giá trị thực tế/).fill("12");
  await thresholdForm.getByLabel(/Giá trị ngưỡng/).fill("15");
  await thresholdForm.getByRole("button", { name: "Kiểm tra ngưỡng", exact: true }).click();
  await expect(page.getByTestId("threshold-check-result")).toContainText("Đạt ngưỡng cho phép");
  await page.keyboard.press("Escape");

  // Withdrawn search result stays fail-closed while rendering red Withdrawn Banner + lineage jump button
  await filterGroup.getByRole("button", { name: "Đã thu hồi" }).click();
  await expect(page.getByText("Điều 4.1 (bản cũ)")).toBeVisible();
  await page.getByTestId("search-result-card-PSG-WITHDRAWN-000").click();

  const withdrawnBanner = page.getByTestId("evidence-withdrawn-banner");
  await expect(withdrawnBanner).toBeVisible();
  await expect(withdrawnBanner).toContainText("Tài liệu này đã bị thu hồi");
  await withdrawnBanner.getByRole("button", { name: "Mở DVER-001" }).click();
  await expect(page.locator("blockquote")).toContainText(MOCK_PASSAGE.content);
});

test("RBAC: reader sees 403 on /admin and 3 non-privileged filter chips on /evidence", async ({
  page,
}) => {
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "reader-01",
    email: "reader@songnhat.vn",
    roles: ["reader"],
    allowed_audiences: ["sales"],
  });

  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Không có quyền truy cập" })).toBeVisible();
  await expect(page.getByTestId("admin-tab-ops")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-cost")).toHaveCount(0);
  await expect(
    page.getByLabel("Điều hướng chính").getByRole("link", { name: "Quản trị vận hành" })
  ).toHaveCount(0);

  await page.goto("/evidence");
  const filterGroup = page.getByTestId("evidence-status-filters");
  await expect(filterGroup).toBeVisible();
  const chips = filterGroup.getByRole("button");
  await expect(chips).toHaveCount(3);
  await expect(chips.nth(0)).toHaveAccessibleName("Tất cả");
  await expect(chips.nth(1)).toHaveAccessibleName("Đang hiệu lực");
  await expect(chips.nth(2)).toHaveAccessibleName("Đã thay thế");
  await expect(filterGroup.getByRole("button", { name: "Đã thu hồi" })).toHaveCount(0);
  await expect(filterGroup.getByRole("button", { name: "Bản nháp" })).toHaveCount(0);
});

test("RBAC: independent_evaluator lands directly on Cost/Effort tab without ops fetches and exports CSV", async ({
  page,
}) => {
  const skippedOpsCalls: string[] = [];
  page.on("request", (req) => {
    const reqUrl = req.url();
    if (
      reqUrl.includes("/api/v1/admin/ops-summary") ||
      reqUrl.includes("/api/v1/ingestion/quarantine") ||
      reqUrl.includes("/api/v1/knowledge/snapshot-age")
    ) {
      skippedOpsCalls.push(reqUrl);
    }
  });

  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "eval-s4",
    email: "evaluator@songnhat.vn",
    roles: ["independent_evaluator"],
    allowed_audiences: ["sales"],
  });

  await page.goto("/admin");
  await expect(page.getByTestId("admin-tab-cost")).toBeVisible();
  await expect(page.getByTestId("admin-tab-cost")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("admin-tab-ops")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-ingestion")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-security")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-diagnostics")).toHaveCount(0);

  await expect(page.getByTestId("pilot-effort-card")).toBeVisible();
  await expect(page.getByTestId("cost-meter-card")).toHaveCount(0);

  const csvRequestPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/effort-logs/export.csv")
  );
  await page.getByTestId("export-effort-csv-btn").click();
  await csvRequestPromise;
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8)." })
      .first()
  ).toBeVisible();
  expect(skippedOpsCalls).toEqual([]);
});

test("Responsive layouts (Desktop & Mobile), zero horizontal overflow at 1280px, and Hold/Stale states on /chat", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const apiErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(err.message));
  page.on("response", (res) => {
    if (res.url().includes("/api/v1/") && res.status() >= 400) {
      apiErrors.push(`${res.status()} ${res.url()}`);
    }
  });

  await seedAuthSession(page);

  // 1. Desktop (1280x800, 1440x900) and Mobile (390x844) viewport checks
  const viewports = [
    { width: 1280, height: 800 },
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ];
  for (const vp of viewports) {
    await page.setViewportSize(vp);
    for (const routePath of ["/chat", "/evidence", "/referrals", "/admin"]) {
      await page.goto(routePath);
      await expect(page.locator("h1").first()).toBeVisible();
      const hasOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1
      );
      expect(
        hasOverflow,
        `Horizontal overflow detected on ${routePath} at ${vp.width}x${vp.height}`
      ).toBe(false);
    }
  }

  // 2. HOLD state on /chat (including empty guidance_text defense-in-depth fallback)
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.route("**/api/v1/answer", async (route) => {
    await route.fulfill({
      headers: MOCK_ANSWER_TELEMETRY_HEADERS,
      json: { ...MOCK_HOLD_ANSWER_PACKAGE, guidance_text: "" },
    });
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);

  await expect(page.getByTestId("answer-status-badge")).toHaveText("Tạm dừng & Chuyển xử lý");
  await expect(page.getByTestId("ai-guidance-box")).toContainText(
    MOCK_HOLD_ANSWER_PACKAGE.hold_reason!
  );
  await expect(page.getByTestId("no-citations-notice")).toBeVisible();

  // 3. STALE state on /chat via active-view verification returning stale: true
  await page.unroute("**/api/v1/answer");
  await page.route("**/api/v1/validation/verify", async (route) => {
    await route.fulfill({
      json: {
        is_valid: false,
        stale: true,
        verified_citations_count: 0,
        errors: ["Nguồn chính sách đã bị thu hồi trong lúc đang xem."],
        active_view_refresh_interval_seconds: 60,
      },
    });
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  await expect(page.getByTestId("open-evidence-drawer")).toHaveCount(1);

  const verifyPromise = page.waitForResponse(
    (res) => res.url().includes("/api/v1/validation/verify") && res.status() === 200
  );
  await page.evaluate(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await verifyPromise;

  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã hết hiệu lực");
  await expect(
    page.getByRole("alert").filter({ hasText: /Hết hiệu lực|thu hồi/i }).first()
  ).toBeVisible();
  await expect(page.getByTestId("open-evidence-drawer")).toHaveCount(0);
  await expect(page.getByTestId("no-citations-notice")).toBeVisible();

  expect(consoleErrors, `Unexpected console errors: ${consoleErrors.join("; ")}`).toEqual([]);
  expect(pageErrors, `Unexpected page errors: ${pageErrors.join("; ")}`).toEqual([]);
  expect(apiErrors, `Unexpected API >=400 errors: ${apiErrors.join("; ")}`).toEqual([]);
});

test("Hardening: withdrawn snippet fail-closed on /evidence and independent_evaluator SoD on /chat", async ({
  page,
}) => {
  await seedAuthSession(page);

  // (a) Withdrawn item in /evidence search results hides content snippet fail-closed
  await page.goto("/evidence");
  await page
    .getByTestId("evidence-status-filters")
    .getByRole("button", { name: "Đã thu hồi" })
    .click();
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();
  const withdrawnCard = page.getByTestId("search-result-card-PSG-WITHDRAWN-000");
  await expect(withdrawnCard).toBeVisible();
  await expect(withdrawnCard).not.toContainText(MOCK_WITHDRAWN_PASSAGE.content);
  await expect(page.getByTestId("search-result-restricted-PSG-WITHDRAWN-000")).toContainText(
    "Nội dung đã bị thu hồi hoặc vô hiệu hóa — không hiển thị trích đoạn."
  );

  // (b) independent_evaluator does not see active EffortBar submit controls on /chat
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "eval-s4",
    email: "evaluator@songnhat.vn",
    roles: ["independent_evaluator"],
    allowed_audiences: ["sales"],
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(page.getByTestId("effort-bar")).toHaveCount(0);
  await expect(page.getByTestId("effort-bar-sod-notice")).toBeVisible();
  await expect(page.getByRole("button", { name: "Giải quyết được" })).toHaveCount(0);
});

test("INV-06 active-view containment: EvidenceDrawer 409 & stale close, and /evidence 409 searchResults redaction + polling stop", async ({
  page,
}) => {
  await seedAuthSession(page);

  let passageWithdrawn = false;
  await page.route("**/api/v1/knowledge/passages/PSG-001*", async (route) => {
    if (passageWithdrawn) {
      return route.fulfill({
        status: 409,
        json: { error_code: "POLICY_WITHDRAWN", detail: "Chính sách vừa bị thu hồi." },
      });
    }
    return route.fulfill({ json: MOCK_PASSAGE });
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  await page.getByTestId("open-evidence-drawer").click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText(MOCK_PASSAGE.content);

  passageWithdrawn = true;
  const drawer409 = page.waitForResponse(
    (res) => res.url().includes("/api/v1/knowledge/passages/PSG-001") && res.status() === 409
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await drawer409;
  await expect(drawer).not.toContainText(MOCK_PASSAGE.content);
  await expect(drawer.getByRole("alert")).toContainText(/thu hồi/i);
  await page.keyboard.press("Escape");

  // (b) When /chat verify returns stale:true while drawer is open, drawer closes & Copy/fields/citations vanish
  passageWithdrawn = false;
  await page.getByTestId("open-evidence-drawer").click();
  await expect(drawer).toBeVisible();
  await page.route("**/api/v1/validation/verify", async (route) => {
    await route.fulfill({
      json: {
        is_valid: false,
        stale: true,
        verified_citations_count: 0,
        errors: ["Nguồn chính sách đã bị thu hồi."],
        active_view_refresh_interval_seconds: 60,
      },
    });
  });
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(drawer).toBeHidden();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã hết hiệu lực");
  await expect(page.getByTestId("copy-internal-summary")).toHaveCount(0);
  await expect(
    page.getByTestId("effort-bar").getByRole("button", { name: "Giải quyết được" })
  ).toBeDisabled();
  await expect(page.getByTestId("effort-stale-notice")).toBeVisible();
  await expect(
    page.getByTestId("effort-bar").getByRole("button", { name: "Chưa sử dụng" })
  ).toBeEnabled();

  // (c) /evidence: clicking a search card that turns 409 redacts matching searchResults card immediately
  await page.goto("/evidence");
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();
  const activeCard = page.getByTestId("search-result-card-PSG-001");
  await expect(activeCard).toContainText(MOCK_PASSAGE.content);

  passageWithdrawn = true;
  await activeCard.click();
  await expect(page.getByTestId("evidence-withdrawn-banner")).toBeVisible();
  await expect(page.getByTestId("search-result-restricted-PSG-001")).toBeVisible();
  await expect(activeCard).not.toContainText(MOCK_PASSAGE.content);

  // (d) Direct 409 passage URL stops background polling on focus
  let direct409Count = 0;
  await page.route("**/api/v1/knowledge/passages/PSG-DIRECT-409*", async (route) => {
    direct409Count += 1;
    return route.fulfill({
      status: 409,
      json: { error_code: "POLICY_WITHDRAWN", detail: "Tài liệu đã bị thu hồi." },
    });
  });
  await page.goto("/evidence?passage_id=PSG-DIRECT-409");
  await expect(
    page.getByRole("main").getByRole("alert").filter({ hasText: /thu hồi/i }).first()
  ).toBeVisible();
  expect(direct409Count).toBe(1);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.waitForTimeout(200);
  expect(direct409Count).toBe(1);
});

test("INV-02 fail-closed 503 clears prior /chat answer & OPS 05 Emergency Disable renders live Topbar badge", async ({
  page,
}) => {
  await seedAuthSession(page);

  await page.goto("/chat");
  await expect(page.getByTestId("topbar-system-status")).toHaveAccessibleName("Đã xác thực nguồn");

  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  // Next query fails with 503 -> prior answer must be wiped fail-closed
  await page.route("**/api/v1/answer**", async (route) => {
    await route.fulfill({
      status: 503,
      json: { detail: "AUTHORITY_UNAVAILABLE: Redis down" },
    });
  });
  await getChatComposerInput(page).fill("Hỏi tiếp chiết khấu B2B?");
  await submitChatComposer(page);
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  const failClosedPanel = page.getByTestId("chat-fail-closed-panel");
  await expect(failClosedPanel).toBeVisible();
  await expect(failClosedPanel).toContainText(/fail-closed/i);
  await expect(failClosedPanel.getByRole("link", { name: "Mở Kho nguồn" })).toBeVisible();
  await expect(failClosedPanel.getByRole("link", { name: "Tạo phiếu Chuyển xử lý" })).toBeVisible();

  // Emergency Disable live status updates Topbar badge + persistent banner
  await page.route("**/api/v1/admin/emergency-disable", async (route) => {
    await route.fulfill({
      json: {
        disabled: true,
        reason: "Sự cố đồng bộ dữ liệu chính sách",
        fallback_mode: "manual_search_and_referral",
        actor_id: "s5-ngoc-duy",
        updated_at_vn: "2026-12-08T02:45:00+07:00",
        source: "redis",
      },
    });
  });
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đang tạm khóa khẩn cấp");
  const banner = page.getByTestId("emergency-disable-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("Sự cố đồng bộ dữ liệu chính sách");
});

test("RBAC & Gate G3: reader future-preview hidden, EffortBar 4th outcome & rework guard, historical superseded date, and zero 403 on /referrals", async ({
  page,
}) => {
  const feedbackAdminCalls: string[] = [];
  page.on("request", (req) => {
    if (
      req.url().includes("/api/v1/feedback/candidates") ||
      req.url().includes("/api/v1/feedback/unanswered-topics")
    ) {
      feedbackAdminCalls.push(req.url());
    }
  });

  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p4-tra-my",
    email: "tra.my@songnhat.vn",
    roles: ["reader"],
    allowed_audiences: ["reader", "sales"],
  });

  await page.goto("/chat");
  await page.getByTestId("chat-scope-popover-trigger").click();
  await expect(page.getByLabel("Xem trước chính sách sắp hiệu lực")).toHaveCount(0);
  await page.keyboard.press("Escape");

  // EffortBar rework validation [0, 120] + 4th outcome unused_or_abandoned
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  const effortBar = page.getByTestId("effort-bar");
  await effortBar.getByTestId("effort-extras-trigger").click();
  await page.getByLabel("Phút tra tay thêm (0–120)").fill("150");
  await expect(page.getByTestId("effort-rework-error")).toBeVisible();
  await expect(effortBar.getByRole("button", { name: "Chưa sử dụng" })).toBeDisabled();
  await page.getByLabel("Phút tra tay thêm (0–120)").fill("0");
  await expect(page.getByTestId("effort-rework-error")).toHaveCount(0);
  await page.keyboard.press("Escape");

  const abandonedReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/audit/effort-logs")
  );
  await effortBar.getByRole("button", { name: "Chưa sử dụng" }).click();
  const abandonedReq = await abandonedReqPromise;
  expect(abandonedReq.postDataJSON()).toMatchObject({ outcome: "unused_or_abandoned" });

  // Reader historical superseded date lookup on /evidence
  await page.goto("/evidence");
  await page
    .getByTestId("evidence-status-filters")
    .getByRole("button", { name: "Đã thay thế" })
    .click();
  await expect(page.getByTestId("evidence-historical-date")).toBeVisible();
  await page.getByTestId("evidence-historical-date").fill("2025-06-15");
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  const histSearchPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/retrieval/search")
  );
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();
  const histReq = await histSearchPromise;
  expect(histReq.postDataJSON()).toMatchObject({
    statuses: ["superseded"],
    governing_date: "2025-06-15",
    allow_historical: true,
  });
  await expect(page.getByText("Điều 4.0 (phiên bản 2025)")).toBeVisible();

  // Reader switches to Feedback tab on /referrals -> zero 403 admin fetches
  await page.goto("/referrals");
  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(page.getByTestId("feedback-queue-restricted-note")).toBeVisible();
  expect(feedbackAdminCalls).toEqual([]);
});

test("RBAC: steward sees read-only Emergency Disable metadata on /admin Ops tab", async ({
  page,
}) => {
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p3-chi-kha",
    email: "chi.kha@songnhat.vn",
    roles: ["steward"],
    allowed_audiences: ["reader", "steward"],
  });
  await page.goto("/admin");
  const emergencyCard = page.getByTestId("emergency-disable-card");
  await expect(emergencyCard).toContainText("Hoạt động bình thường");
  await expect(emergencyCard).toContainText("Chế độ chỉ đọc");
  await expect(page.getByTestId("emergency-toggle-btn")).toHaveCount(0);
});

test("Admin: 2-step ConfirmDialog for lifecycle -> withdrawn (inline error) & Cost tab pilot_arm filter", async ({
  page,
}) => {
  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin");
  await page.getByLabel("Mã phiên bản chính sách (policy_version_id)").fill("PVER-001");
  await selectAstryxOption(
    page,
    page.getByRole("combobox", { name: "Trạng thái đích (7+2)" }),
    "Đã thu hồi (withdrawn)"
  );
  await page.getByLabel("Lý do chuyển trạng thái").fill("Thu hồi do thay đổi biểu phí");
  await page.getByRole("button", { name: "Chuyển trạng thái" }).click();

  const lifecycleWithdrawDialog = page.getByRole("dialog", {
    name: "Xác nhận thu hồi: PVER-001",
  });
  await expect(lifecycleWithdrawDialog).toBeVisible();
  await lifecycleWithdrawDialog.getByRole("checkbox").check();

  await page.route("**/api/v1/admin/policies/PVER-001/transition", async (route) => {
    await route.fulfill({
      status: 409,
      json: { detail: "Illegal lifecycle transition" },
    });
  });
  await lifecycleWithdrawDialog
    .getByRole("button", { name: "Xác nhận chuyển sang withdrawn" })
    .click();
  await expect(lifecycleWithdrawDialog.getByTestId("confirm-dialog-error")).toContainText(
    "Illegal lifecycle transition"
  );
  await page.keyboard.press("Escape");
  await expect(lifecycleWithdrawDialog).toBeHidden();

  // Cost tab pilot_arm filter forwards pilot_arm query param
  await page.getByTestId("admin-tab-cost").click();
  await expect(page.getByTestId("pilot-effort-card")).toContainText("Nhánh B (CKPA)");
  await selectAstryxOption(
    page,
    page.getByTestId("effort-pilot-arm-filter"),
    "Nhánh A (Tra cứu thủ công)"
  );
  const armReqPromise = page.waitForRequest(
    (req) =>
      req.method() === "GET" &&
      req.url().includes("/api/v1/audit/effort-logs") &&
      req.url().includes("pilot_arm=arm_a_manual")
  );
  await page.getByRole("button", { name: "Lọc", exact: true }).click();
  await armReqPromise;
});

test("Login page displays expired-session alert when redirected with ?reason=expired", async ({
  page,
}) => {
  await page.goto("/login?reason=expired");
  await expect(page.getByTestId("session-expired-banner")).toBeVisible();
  await expect(page.getByTestId("session-expired-banner")).toContainText(/hết hạn|thu hồi/i);
});

test("Admin Users (/admin/users): lists DB users, icon-only row actions, creates user, checks SoD, soft-deactivates via 2-step ConfirmDialog, and blocks reader", async ({
  page,
}) => {
  const usersState = [
    {
      user_id: "s5-ngoc-duy",
      email: "ngoc.duy@songnhat.vn",
      full_name: "Ngô Ngọc Duy",
      company: "SN",
      branch: "all",
      department: "ops",
      is_active: true,
      roles: ["administrator"],
      allowed_audiences: ["reader", "administrator"],
    },
    {
      user_id: "p4-tra-my",
      email: "tra.my@songnhat.vn",
      full_name: "Phạm Trà My",
      company: "SN",
      branch: "HCM",
      department: "sales",
      is_active: true,
      roles: ["reader"],
      allowed_audiences: ["reader", "sales"],
    },
  ];

  await page.route("**/api/v1/identity/users**", async (route) => {
    const req = route.request();
    const method = req.method();
    const url = new URL(req.url());
    const path = url.pathname;
    if (method === "GET" && path.endsWith("/api/v1/identity/users")) {
      return route.fulfill({
        json: {
          items: usersState,
          total: usersState.length,
          active_count: usersState.filter((u) => u.is_active).length,
          max_named_users: 20,
        },
      });
    }
    if (method === "POST" && path.endsWith("/api/v1/identity/users")) {
      const body = req.postDataJSON() as {
        user_id: string;
        email: string;
        full_name: string;
        company: string;
        branch: string;
        department: string;
        roles: string[];
        allowed_audiences: string[];
      };
      const created = { ...body, is_active: true };
      usersState.push(created);
      return route.fulfill({ status: 201, json: created });
    }
    if (method === "POST" && /\/api\/v1\/identity\/users\/.+\/status$/.test(path)) {
      const targetId = path.split("/").slice(-2)[0];
      const body = req.postDataJSON() as { is_active: boolean };
      const idx = usersState.findIndex((u) => u.user_id === targetId);
      if (idx >= 0) {
        usersState[idx] = { ...usersState[idx], is_active: body.is_active };
        return route.fulfill({ json: usersState[idx] });
      }
    }
    return route.fallback();
  });

  await page.setViewportSize({ width: 1280, height: 800 });
  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin/users");

  await expect(page.getByTestId("active-users-kpi")).toContainText("2 / 20");
  await expect(page.getByTestId("iam-users-table")).toContainText("Phạm Trà My");

  // Zero horizontal overflow at 1280px with 3 icon-only row actions
  const hasOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1
  );
  expect(hasOverflow).toBe(false);

  const readerRow = page.getByTestId("user-row-p4-tra-my");
  await expect(readerRow.getByRole("button", { name: "Sửa tài khoản" })).toBeVisible();
  await expect(readerRow.getByRole("button", { name: "Phân quyền vai trò" })).toBeVisible();
  await expect(readerRow.getByRole("button", { name: "Vô hiệu hóa" })).toBeVisible();

  // Create new user & verify client SoD check
  await page.getByTestId("create-user-button").click();
  const createDialog = page.getByRole("dialog", { name: "Tạo tài khoản IAM mới" });
  await expect(createDialog).toBeVisible();
  await createDialog.getByLabel(/Mã tài khoản/).fill("sales-dn-01");
  await createDialog.getByLabel(/Email doanh nghiệp/).fill("sales.dn01@songnhat.vn");
  await createDialog.getByLabel(/Họ và tên/).fill("Trần Kinh Doanh DN");

  await createDialog.getByRole("checkbox", { name: /independent_evaluator/ }).check();
  await expect(createDialog).toContainText("RULE-11-05");
  await expect(createDialog.getByRole("button", { name: "Tạo tài khoản" })).toBeDisabled();
  await createDialog.getByRole("checkbox", { name: /independent_evaluator/ }).uncheck();

  await createDialog.getByRole("button", { name: "Tạo tài khoản" }).click();
  await expect(createDialog).toBeHidden();
  await expect(page.getByTestId("iam-users-table")).toContainText("sales-dn-01");

  // 2-step ConfirmDialog deactivate user via icon-only button
  await readerRow.getByRole("button", { name: "Vô hiệu hóa" }).click();
  const deactivateDialog = page.getByRole("dialog", { name: /Vô hiệu hóa tài khoản p4-tra-my/ });
  await expect(deactivateDialog).toBeVisible();
  await deactivateDialog.getByRole("checkbox").check();
  await deactivateDialog.getByLabel(/Lý do kiểm toán/).fill("Nhân viên chuyển công tác");
  await deactivateDialog.getByRole("button", { name: "Xác nhận vô hiệu hóa" }).click();
  await expect(deactivateDialog).toBeHidden();

  // Reader role gets 403 block notice
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p4-tra-my",
    email: "tra.my@songnhat.vn",
    roles: ["reader"],
    allowed_audiences: ["reader", "sales"],
  });
  await page.goto("/admin/users");
  await expect(page.getByTestId("admin-users-forbidden")).toBeVisible();
});

test("NEW-01 & SEC MED-03: AppShell refreshes immediately on visibilitychange and polls every 15s only while visible", async ({
  page,
}) => {
  await page.clock.install();
  await seedAuthSession(page);

  let emergencyPollCount = 0;
  let emergencyDisabled = false;
  await page.route("**/api/v1/admin/emergency-disable", async (route) => {
    emergencyPollCount += 1;
    await route.fulfill({
      json: {
        disabled: emergencyDisabled,
        reason: emergencyDisabled ? "Tạm khóa định kỳ từ tab khác" : null,
        fallback_mode: emergencyDisabled ? "manual_search_and_referral" : "normal",
        actor_id: emergencyDisabled ? "s5-ngoc-duy" : null,
        updated_at_vn: emergencyDisabled ? "2026-12-08T02:50:00+07:00" : null,
        source: "redis",
      },
    });
  });

  await page.goto("/chat");
  await expect(page.getByTestId("topbar-system-status")).toHaveAccessibleName("Đã xác thực nguồn");
  expect(emergencyPollCount).toBe(1);

  emergencyDisabled = true;
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đang tạm khóa khẩn cấp");
  expect(emergencyPollCount).toBe(2);

  emergencyDisabled = false;
  await page.clock.runFor(15_000);
  await expect(page.getByTestId("topbar-system-status")).toHaveAccessibleName("Đã xác thực nguồn");
  expect(emergencyPollCount).toBe(3);

  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.clock.runFor(30_000);
  expect(emergencyPollCount).toBe(3);

  emergencyDisabled = true;
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đang tạm khóa khẩn cấp");
  await expect(page.getByTestId("emergency-disable-banner")).toContainText(
    "Tạm khóa định kỳ từ tab khác"
  );
  expect(emergencyPollCount).toBe(4);

  await page.clock.runFor(15_000);
  await expect.poll(() => emergencyPollCount).toBe(5);
});

test("Wave 2 UX: deduplicated VND unit/currency, full hold_reason referral, Alt+N / Ca mới reset", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seedAuthSession(page);

  const longHoldReason =
    "Mức chiết khấu 25% vượt ngưỡng tối đa 15% trong chính sách hiện hành và cần Giám đốc Kinh doanh phê duyệt ngoại lệ thương mại.";
  let answerCallCount = 0;

  await page.route("**/api/v1/answer**", async (route) => {
    answerCallCount += 1;
    if (answerCallCount === 1) {
      return route.fulfill({
        headers: MOCK_ANSWER_TELEMETRY_HEADERS,
        json: {
          ...MOCK_HOLD_ANSWER_PACKAGE,
          status: "hold_and_refer",
          hold_reason: longHoldReason,
          citations: [],
          critical_fields: [
            {
              ...MOCK_ANSWER_PACKAGE.critical_fields[0],
              field_id: "CF-003",
              field_name: "Ngưỡng đơn hàng giá trị lớn",
              field_type: "currency",
              operator: ">=",
              value: "1000000000",
              unit: "VND",
              currency: "vnd",
            },
            {
              ...MOCK_ANSWER_PACKAGE.critical_fields[0],
              field_id: "CF-004",
              field_name: "Phí phạt trễ hạn",
              field_type: "currency",
              operator: "<=",
              value: "500000",
              unit: "/ngày",
              currency: "VND",
            },
          ],
        },
      });
    }
    return route.fulfill({
      headers: MOCK_ANSWER_TELEMETRY_HEADERS,
      json: {
        ...MOCK_ANSWER_PACKAGE,
        answer_id: "ANS-FRESH-002",
        task_id: "TASK-FRESH-002",
      },
    });
  });

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/chat");

  const questionInput = getChatComposerInput(page);
  await questionInput.fill("Báo giá chiết khấu ngoại lệ 25% cho khách B2B cần hồ sơ gì?");

  // Governing date via ChatDatePopover
  await page.getByTestId("chat-date-popover-trigger").click();
  await page.getByRole("combobox", { name: "Ngày hiệu lực (UTC+7)" }).fill("2025-06-15");
  await page.keyboard.press("Escape");

  // Scope + future preview via ChatScopePopover
  await page.getByTestId("chat-scope-popover-trigger").click();
  await page.getByLabel("Xem trước chính sách sắp hiệu lực").check();
  await selectAstryxOption(
    page,
    page.getByTestId("scope-grid").getByRole("combobox", { name: "Chi nhánh" }),
    "TP. HCM"
  );
  await page.keyboard.press("Escape");

  await submitChatComposer(page);

  const cfTable = page.getByRole("table");
  await expect(cfTable).toContainText(">= 1000000000 VND");
  await expect(cfTable).not.toContainText(/VND\s+VND/i);
  await expect(cfTable).toContainText("<= 500000 /ngày VND");

  const referralReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/referral")
  );
  await page.getByTestId("inline-referral-button").click();
  const referralReq = await referralReqPromise;
  expect(referralReq.postDataJSON()).toMatchObject({
    task_id: "TASK-HOLD-001",
    answer_package_id: "ANS-HOLD-001",
    hold_reason: longHoldReason,
  });

  // Alt+N keyboard shortcut resets case cleanly
  await page.keyboard.press("Alt+n");
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("effort-bar")).toHaveCount(0);
  await expect(page.getByTestId("workspace-latency-badge")).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Sẵn sàng tra cứu chính sách nội bộ" })
  ).toBeVisible();
  await expect(questionInput).toHaveText("");

  // Fresh query starts a clean case after reset
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await submitChatComposer(page);
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(page.getByText("Ca: TASK-FRESH-002", { exact: true })).toBeVisible();
});

test("OPS 08 Admin Handover ZIP v2.0 & Manifest preview on CostHandoverPanel", async ({ page }) => {
  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin");
  await page.getByTestId("admin-tab-cost").click();

  // Preview JSON manifest
  await page.getByTestId("preview-open-manifest-btn").click();
  await expect(page.getByTestId("open-manifest-preview")).toBeVisible();
  await expect(page.getByTestId("open-manifest-preview")).toContainText("ckpa-open-exit");

  // Download ZIP bundle with SHA-256
  const exportBtn = page.getByTestId("open-export-bundle-btn");
  await expect(exportBtn).toBeVisible();
  const bundleReqPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/export-open/bundle")
  );
  const downloadPromise = page.waitForEvent("download");
  await exportBtn.click();
  const [bundleReq, download] = await Promise.all([bundleReqPromise, downloadPromise]);

  expect(bundleReq.url()).toContain("/api/v1/audit/export-open/bundle");
  expect(download.suggestedFilename()).toBe("ckpa-open-exit-bundle.zip");

  await expect(page.getByTestId("handover-download-summary")).toContainText(
    "ckpa-open-exit-bundle.zip"
  );
  await expect(page.getByTestId("handover-sha256")).toContainText(MOCK_HANDOVER_SHA256);
});
