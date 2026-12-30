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

import type {
  AdminOpsSummary,
  AdminPolicyVersionItem,
  AnswerPackage,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  DocumentLineageResponse,
  EmergencyDisableState,
  FeedbackCandidateItem,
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
  has_essential_attachments: true,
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
};

const MOCK_ADMIN_POLICIES: AdminPolicyVersionItem[] = [
  {
    policy_version_id: "PV-DRAFT-01",
    policy_id: "POL-001",
    document_id: "DOC-001",
    document_version_id: "DOC-001:DOC001-VER-003-DRAFT",
    title: "Dự thảo chính sách chiết khấu thanh toán sớm",
    policy_family: "commercial_quoting_approval",
    authority_tier: "policy",
    status: "draft",
    effective_from: "2026-12-15T00:00:00+07:00",
    effective_to: null,
    owner: "policy_owner",
    approver: null,
    scope: "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:early_payment_discount",
    audience: ["reader", "sales"],
    allowed_next_statuses: ["owner_reviewed", "withdrawn"],
    passage_count: 2,
    critical_field_count: 1,
  },
  {
    policy_version_id: "PVER-001",
    policy_id: "POL-001",
    document_id: "DOC-001",
    document_version_id: "DVER-001",
    title: "Chính sách Chiết khấu Thương mại B2B",
    policy_family: "commercial_quoting_approval",
    authority_tier: "policy",
    status: "owner_reviewed",
    effective_from: "2026-01-01T00:00:00+07:00",
    effective_to: null,
    owner: "policy_owner",
    approver: null,
    scope: "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:standard_discount",
    audience: ["reader", "sales"],
    allowed_next_statuses: ["draft", "approved", "withdrawn"],
    passage_count: 5,
    critical_field_count: 3,
  },
  {
    policy_version_id: "PV-EFF-01",
    policy_id: "POL-002",
    document_id: "DOC-002",
    document_version_id: "DOC-002:VER-001",
    title: "Chính sách Quản lý Thông tin Khách hàng CRM",
    policy_family: "customer_info_handling",
    authority_tier: "policy",
    status: "effective",
    effective_from: "2026-01-01T00:00:00+07:00",
    effective_to: null,
    owner: "policy_owner",
    approver: "director",
    scope: "company:SN;branch:all;role:crm;customer_group:b2b;product:all;transaction_scope:contact_update",
    audience: ["reader", "crm"],
    allowed_next_statuses: ["superseded", "withdrawn"],
    passage_count: 10,
    critical_field_count: 9,
  },
  {
    policy_version_id: "PV-WD-01",
    policy_id: "POL-001",
    document_id: "DOC-001",
    document_version_id: "DOC-001:DOC001-VER-001-WD",
    title: "Thông báo khuyến mãi đã thu hồi",
    policy_family: "commercial_quoting_approval",
    authority_tier: "policy",
    status: "withdrawn",
    effective_from: "2025-01-01T00:00:00+07:00",
    effective_to: "2025-12-31T23:59:59+07:00",
    owner: "policy_owner",
    approver: "director",
    scope: "company:SN;branch:all;role:sales;customer_group:b2b;product:industrial;transaction_scope:promo_discount",
    audience: ["reader", "sales"],
    allowed_next_statuses: [],
    passage_count: 1,
    critical_field_count: 1,
  },
];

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
    if (method === "POST" && path.endsWith("/api/v1/answer")) {
      return route.fulfill({ json: MOCK_ANSWER_PACKAGE });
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
        statuses?: PolicyLifecycleStatus[];
        governing_date?: string;
        allow_historical?: boolean;
      };
      const pool: PassageSummary[] = [MOCK_PASSAGE, MOCK_WITHDRAWN_PASSAGE];
      if (body.governing_date || (Array.isArray(body.statuses) && body.statuses.includes("superseded"))) {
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
    if (method === "GET" && path.endsWith("/api/v1/referral")) {
      return route.fulfill({ json: referralsState });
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
      return route.fulfill({ json: MOCK_FEEDBACK_CANDIDATES });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/unanswered-topics")) {
      return route.fulfill({ json: MOCK_UNANSWERED_TOPICS });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/cost-meter")) {
      return route.fulfill({ json: MOCK_COST_METER });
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
    if (method === "GET" && path.endsWith("/api/v1/admin/ops-summary")) {
      return route.fulfill({ json: MOCK_ADMIN_SUMMARY });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/policies")) {
      const statusParam = url.searchParams.get("status");
      const familyParam = url.searchParams.get("policy_family");
      const includeWithdrawn = url.searchParams.get("include_withdrawn") !== "false";
      const limitParam = Number(url.searchParams.get("limit") ?? "100");
      const filtered = MOCK_ADMIN_POLICIES.filter((item) => {
        if (statusParam && item.status !== statusParam) return false;
        if (familyParam && item.policy_family !== familyParam) return false;
        if (!includeWithdrawn && item.status === "withdrawn") return false;
        return true;
      }).slice(0, Number.isFinite(limitParam) && limitParam > 0 ? limitParam : 100);
      return route.fulfill({ json: filtered });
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
    if (method === "POST" && path.endsWith("/api/v1/ingestion/csv/import")) {
      return route.fulfill({ json: MOCK_CSV_REPORT });
    }
    if (method === "GET" && path.endsWith("/api/v1/ingestion/quarantine")) {
      return route.fulfill({ json: [] });
    }
    if (method === "POST" && /\/api\/v1\/admin\/policies\/.+\/withdraw$/.test(path)) {
      return route.fulfill({
        json: { status: "withdrawn", stale_answers_marked: 3 },
      });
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

test("Login page exchanges SSO assertion and redirects to Chat workspace", async ({ page }) => {
  await page.goto("/login");

  await expect(page.getByRole("heading", { name: "Đăng nhập SongNhat CKPA" })).toBeVisible();
  await page.getByLabel("Mã xác thực SSO / OIDC").fill("sso:songnhat:p5-anh-khoa");
  await page.getByRole("button", { name: "Đăng nhập" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByText(MOCK_USER_PROFILE.email)).toBeVisible();
});

test("Home page renders AppShell sidebar links, manual fallback banner, and 4 launch cards", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/");

  const sidebar = page.getByLabel("Điều hướng chính");
  await expect(sidebar.getByRole("link", { name: "Tra cứu" })).toHaveAttribute("href", "/chat");
  await expect(sidebar.getByRole("link", { name: "Kho nguồn" })).toHaveAttribute("href", "/evidence");
  await expect(sidebar.getByRole("link", { name: "Chuyển xử lý" })).toHaveAttribute(
    "href",
    "/referrals"
  );
  await expect(sidebar.getByRole("link", { name: "Quản trị" })).toHaveAttribute("href", "/admin");

  const opsButton = page.getByRole("button", { name: "Tài liệu dự phòng" });
  await expect(opsButton).toHaveAttribute("aria-expanded", "false");
  await opsButton.click();
  await expect(opsButton).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByText("Tài liệu dự phòng thủ công:")).toBeVisible();

  await expect(page.getByTestId("home-card-chat").locator('a[href="/chat"]')).toBeVisible();
  await expect(page.getByTestId("home-card-evidence").locator('a[href="/evidence"]')).toBeVisible();
  await expect(page.getByTestId("home-card-referrals").locator('a[href="/referrals"]')).toBeVisible();
  await expect(page.getByTestId("home-card-admin").locator('a[href="/admin"]')).toBeVisible();
});

test("Chat workspace tests 6-dim scope, PII guard, 3-layer Answer Package, copy, EvidenceDrawer highlight, and EffortBar", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seedAuthSession(page);
  await page.goto("/chat");

  // 1. 6-dim Astryx Selector dropdowns inside scope-grid
  const scopeGrid = page.getByTestId("scope-grid");
  await expect(scopeGrid.getByRole("combobox")).toHaveCount(6);
  const branchSelect = scopeGrid.getByRole("combobox", { name: "Chi nhánh" });
  const customerSelect = scopeGrid.getByRole("combobox", { name: "Nhóm KH" });
  await selectAstryxOption(page, branchSelect, "TP. HCM");
  await selectAstryxOption(page, customerSelect, "B2B");
  await expect(branchSelect).toContainText("TP. HCM");
  await expect(customerSelect).toContainText("B2B");

  // 2. Client PII warning triggers on phone/email input
  const questionInput = page.locator("form textarea").first();
  await questionInput.fill("Khách hàng 0912345678 email khach@songnhat.vn hỏi chiết khấu");
  await expect(page.getByTestId("client-pii-warning")).toBeVisible();

  // 3. Click sample chip (clears PII) & submit mocked POST /api/v1/answer
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await expect(page.getByTestId("client-pii-warning")).toBeHidden();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();

  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(page.getByTestId("o1-panel-locked")).toBeVisible();
  await expect(page.getByTestId("guidance-word-count")).toContainText("32 từ");
  await expect(page.getByRole("table")).toContainText("Mức chiết khấu B2B");

  // 4. Copy internal summary button
  const copyButton = page.getByTestId("copy-internal-summary");
  await expect(copyButton).toBeVisible();
  await expect(copyButton).toContainText("Sao chép tham khảo nội bộ");
  await copyButton.click();

  // 5. Open EvidenceDrawer -> verify passage content, <mark> highlight & Esc close
  await page.getByTestId("open-evidence-drawer").click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText(MOCK_PASSAGE.content);
  await expect(drawer.locator("mark").first()).toContainText(
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt"
  );
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  // 6. EffortBar client PII guard blocks submit, then clean note logs to POST /api/v1/audit/effort-logs
  const effortBar = page.getByTestId("effort-bar");
  await expect(effortBar).toBeVisible();
  await effortBar.getByRole("button", { name: "Thêm thời gian tra tay / ghi chú" }).click();
  const effortNoteInput = effortBar.getByLabel("Ghi chú ngắn (tối đa 300 ký tự)");
  await effortNoteInput.fill("Liên hệ 0912345678 hoặc khach@songnhat.vn");
  await expect(page.getByTestId("effort-pii-warning")).toBeVisible();
  await expect(effortBar.getByRole("button", { name: "Giải quyết được" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Cần chuyển Referral" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Phải tra tay thêm" })).toBeDisabled();

  await effortNoteInput.fill("Đã đối chiếu quy định B2B");
  await expect(page.getByTestId("effort-pii-warning")).toBeHidden();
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
  await expect(page.getByTestId("effort-bar-saved")).toContainText("Đã ghi nhận ca");
});

test("Referrals page filters by status chips, updates via PATCH, and switches to Feedback Candidates tab", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/referrals");

  await expect(page.getByText("REF-001", { exact: true })).toBeVisible();
  await expect(page.getByText(MOCK_REFERRALS[0].question_summary)).toBeVisible();

  // Verify status filter chips
  await page.getByRole("button", { name: "Đã đóng" }).click();
  await expect(page.getByText("REF-001", { exact: true })).toBeHidden();
  await page.getByRole("button", { name: /Tất cả/ }).click();
  await expect(page.getByText("REF-001", { exact: true })).toBeVisible();

  // Smooth PATCH update
  await page.getByLabel("Phản hồi xử lý cho REF-001").fill("Đã duyệt ngoại lệ chiết khấu 18%");
  await page.getByRole("button", { name: "Cập nhật" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Đã cập nhật trạng thái phiếu REF-001." }).first()
  ).toBeVisible();
  await expect(page.getByText("Phản hồi xử lý: Đã duyệt ngoại lệ chiết khấu 18%")).toBeVisible();

  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(page.getByText("FBC-001")).toBeVisible();
  await expect(page.getByText(MOCK_FEEDBACK_CANDIDATES[0].comment)).toBeVisible();
  await expect(page.getByText("Chiết khấu thanh toán sớm", { exact: true })).toBeVisible();
});

test("Admin page exercises all 4 tabs, 2-step ConfirmDialogs, and Pilot Effort CSV export", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/admin");

  // --- Tab 1: Độ mới dữ liệu & Vận hành ---
  await expect(page.getByTestId("admin-tab-ops")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("snapshot-age-card")).toBeVisible();
  await expect(page.getByTestId("snapshot-age-status")).toHaveText("Dữ liệu mới");

  await page.getByRole("button", { name: "Tải cấu hình vận hành" }).click();
  await expect(page.getByRole("main").getByText("Asia/Ho_Chi_Minh")).toBeVisible();
  await expect(page.getByText("30 tài liệu · 300 đoạn")).toBeVisible();

  // CSV import defaults to full_snapshot, Manifest CSV label, and supports real drag-and-drop
  await expect(page.getByRole("combobox", { name: "Chế độ nhập dữ liệu" })).toContainText(
    "Toàn bộ (Snapshot)"
  );
  await expect(page.getByText("Tệp đối chiếu nguồn (Manifest CSV)")).toBeVisible();

  await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.items.add(new File(["passage_id\nPAS-1"], "passages.csv", { type: "text/csv" }));
    const zone = document.querySelector('[data-testid="csv-dropzone"]');
    if (!zone) throw new Error("Missing csv-dropzone");
    zone.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer: dt }));
    zone.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt }));
    zone.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
  });
  await expect(page.getByTestId("csv-dropzone")).toContainText("passages.csv");

  // Lifecycle transition
  await page.getByLabel("Mã phiên bản chuyển trạng thái").fill("PVER-001");
  await selectAstryxOption(
    page,
    page.getByRole("combobox", { name: "Trạng thái đích" }),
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

  // Change impacts
  await page.getByRole("button", { name: "Tải báo cáo tác động" }).click();
  await expect(page.getByText("lifecycle_effective")).toBeVisible();
  await expect(page.getByText("Phát hành chính sách chiết khấu B2B năm 2026")).toBeVisible();

  // Instant Withdraw via 2-step ConfirmDialog
  await page.getByLabel("Mã phiên bản chính sách").fill("PVER-001");
  await page.getByLabel("Lý do thu hồi bắt buộc").fill("Cập nhật biểu phí mới");
  await page.getByRole("button", { name: /Thu hồi ngay/ }).click();

  const withdrawDialog = page.getByRole("dialog", { name: "Xác nhận thu hồi khẩn cấp chính sách" });
  await expect(withdrawDialog).toBeVisible();
  const withdrawConfirmBtn = withdrawDialog.getByRole("button", { name: "Xác nhận thu hồi" });
  await expect(withdrawConfirmBtn).toBeDisabled();
  await withdrawDialog.getByRole("checkbox").check();
  await expect(withdrawConfirmBtn).toBeEnabled();
  await withdrawConfirmBtn.click();
  await expect(withdrawDialog).toBeHidden();
  await expect(
    page
      .getByRole("status")
      .filter({
        hasText:
          "Đã thu hồi ngay phiên bản PVER-001 (đánh dấu hết hiệu lực 3 câu trả lời liên quan).",
      })
      .first()
  ).toBeVisible();

  // --- Tab 2: Định mức & Chi phí ---
  await page.getByTestId("admin-tab-cost").click();
  await expect(page.getByText("120 / 500")).toBeVisible();
  await expect(page.getByText("85 / 1000")).toBeVisible();
  const progressBars = page.getByRole("progressbar");
  await expect(progressBars).toHaveCount(2);
  await expect(progressBars.nth(0)).toHaveAttribute("aria-valuenow", "120");
  await expect(progressBars.nth(1)).toHaveAttribute("aria-valuenow", "85");

  // --- Tab 3: Tạm khóa khẩn cấp ---
  await page.getByTestId("admin-tab-emergency").click();
  await expect(page.getByTestId("emergency-status-badge")).toHaveText("Đang hoạt động");
  await page.getByLabel("Lý do tạm khóa khẩn cấp").fill("Bảo trì khẩn cấp hệ thống");
  await page.getByRole("button", { name: "Bật tạm khóa" }).click();

  const emergencyDialog = page.getByRole("dialog", { name: "Xác nhận bật tạm khóa khẩn cấp" });
  await expect(emergencyDialog).toBeVisible();
  const emergencyConfirmBtn = emergencyDialog.getByRole("button", { name: "Xác nhận tạm khóa" });
  await expect(emergencyConfirmBtn).toBeDisabled();
  await emergencyDialog.getByRole("checkbox").check();
  await expect(emergencyConfirmBtn).toBeEnabled();
  await emergencyConfirmBtn.click();
  await expect(emergencyDialog).toBeHidden();

  await expect(page.getByTestId("emergency-status-badge")).toHaveText("Đang tạm khóa");
  await expect(page.getByRole("button", { name: "Tắt tạm khóa" })).toBeVisible();

  // --- Tab 4: Nhật ký nỗ lực Pilot ---
  await page.getByTestId("admin-tab-effort").click();
  await expect(page.getByTestId("effort-kpi-grid")).toBeVisible();
  await expect(page.getByTestId("effort-kpi-tasks")).toHaveText("1");
  await expect(page.getByTestId("effort-kpi-resolved")).toHaveText("100%");
  const effortTable = page.getByTestId("effort-logs-table");
  await expect(effortTable).toContainText("TASK-001");
  await expect(effortTable).toContainText("Giải quyết được");

  const csvRequestPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/effort-logs/export.csv")
  );
  await page.getByTestId("export-effort-csv").click();
  await csvRequestPromise;
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8)." })
      .first()
  ).toBeVisible();
});

test("Evidence page supports 7-state lifecycle filters, search, VN date formatting, and passage detail", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/evidence");

  const filterGroup = page.getByTestId("evidence-status-filters");
  await expect(filterGroup).toBeVisible();
  // Privileged roles see "Tất cả" + 7 lifecycle filter groups covering all policy states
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
  await page.getByTestId("search-result-card-PSG-001").click();

  await expect(page.locator("blockquote")).toContainText(MOCK_PASSAGE.content);
  await expect(page.getByRole("main")).toContainText("01/01/2026");
  await expect(page.locator("#lineage-table")).toContainText("DVER-001");

  // Withdrawn search result stays fail-closed while rendering red Withdrawn Banner + lineage jump button
  await filterGroup.getByRole("button", { name: "Đã thu hồi" }).click();
  await expect(page.getByText("Điều 4.1 (bản cũ)")).toBeVisible();
  await page.getByTestId("search-result-card-PSG-WITHDRAWN-000").click();

  const withdrawnBanner = page.getByTestId("evidence-withdrawn-banner");
  await expect(withdrawnBanner).toBeVisible();
  await expect(withdrawnBanner).toContainText("Tài liệu này đã bị thu hồi");
  await expect(withdrawnBanner).toContainText("Điều 4.1 (bản cũ)");
  await expect(withdrawnBanner).toContainText("01/01/2025");
  await withdrawnBanner.getByRole("button", { name: /Mở bản đang hiệu lực \(DVER-001\)/ }).click();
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
  await expect(page.getByTestId("admin-tab-effort")).toHaveCount(0);
  await expect(page.getByLabel("Điều hướng chính").getByRole("link", { name: "Quản trị" })).toHaveCount(0);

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

test("RBAC: independent_evaluator lands directly on Pilot Effort tab without ops fetches and exports CSV", async ({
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
  await expect(page.getByTestId("admin-tab-effort")).toBeVisible();
  await expect(page.getByTestId("admin-tab-effort")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("admin-tab-ops")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-cost")).toHaveCount(0);
  await expect(page.getByTestId("admin-tab-emergency")).toHaveCount(0);

  await expect(page.getByTestId("effort-kpi-grid")).toBeVisible();
  await expect(page.getByTestId("effort-kpi-grid")).toContainText("Nỗ lực phát sinh thêm");
  await expect(page.getByTestId("effort-kpi-grid")).toContainText(
    "Ca cần chuyển Referral, tra tay thêm hoặc chưa sử dụng"
  );

  const csvRequestPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/effort-logs/export.csv")
  );
  await page.getByTestId("export-effort-csv").click();
  await csvRequestPromise;
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8)." })
      .first()
  ).toBeVisible();
  expect(skippedOpsCalls).toEqual([]);
});

test("Responsive layouts (Desktop & Mobile), A11y checks, and Hold/Stale states on /chat", async ({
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

  // 1. Desktop (1280x800, 1440x900) and Mobile (390x844) viewport checks on /chat & /admin
  const viewports = [
    { width: 1280, height: 800 },
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ];
  for (const vp of viewports) {
    await page.setViewportSize(vp);
    for (const routePath of ["/chat", "/admin"]) {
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
    await route.fulfill({ json: { ...MOCK_HOLD_ANSWER_PACKAGE, guidance_text: "" } });
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();

  await expect(page.getByTestId("answer-status-badge")).toHaveText("Tạm dừng & Chuyển xử lý");
  await expect(page.getByTestId("ai-guidance-box")).toContainText(
    MOCK_HOLD_ANSWER_PACKAGE.hold_reason!
  );
  await expect(page.getByTestId("no-citations-notice")).toBeVisible();
  await expect(page.getByText(MOCK_HOLD_ANSWER_PACKAGE.hold_reason!).first()).toBeVisible();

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
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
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

test("Hardening: keyboard dropzone clear, withdrawn snippet fail-closed, and independent_evaluator SoD on /chat", async ({
  page,
}) => {
  // (a) Keyboard "Bỏ chọn" (Enter / Space) on CSV dropzone clears file without opening file chooser
  await seedAuthSession(page);
  await page.goto("/admin");
  await expect(page.getByTestId("csv-dropzone")).toBeVisible();

  let fileChooserOpened = false;
  page.on("filechooser", () => {
    fileChooserOpened = true;
  });

  const dropCsv = async () => {
    await page.evaluate(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(["passage_id\nPAS-1"], "passages.csv", { type: "text/csv" }));
      const zone = document.querySelector('[data-testid="csv-dropzone"]');
      if (!zone) throw new Error("Missing csv-dropzone");
      zone.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
    });
    await expect(page.getByTestId("csv-dropzone")).toContainText("passages.csv");
  };

  await dropCsv();
  const clearCsvBtn = page.getByRole("button", {
    name: /Xóa Tệp dữ liệu CSV|Bỏ chọn tệp dữ liệu CSV/i,
  });
  await clearCsvBtn.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("csv-dropzone")).not.toContainText("passages.csv");
  expect(fileChooserOpened).toBe(false);

  await dropCsv();
  await clearCsvBtn.focus();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("csv-dropzone")).not.toContainText("passages.csv");
  expect(fileChooserOpened).toBe(false);

  // (b) Withdrawn item in /evidence search results hides content snippet fail-closed
  await page.goto("/evidence");
  await page.getByTestId("evidence-status-filters").getByRole("button", { name: "Đã thu hồi" }).click();
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();
  const withdrawnCard = page.getByTestId("search-result-card-PSG-WITHDRAWN-000");
  await expect(withdrawnCard).toBeVisible();
  await expect(withdrawnCard).not.toContainText(MOCK_WITHDRAWN_PASSAGE.content);
  await expect(page.getByTestId("search-result-restricted-PSG-WITHDRAWN-000")).toContainText(
    "Nội dung đã bị thu hồi hoặc vô hiệu hóa — không hiển thị trích đoạn."
  );

  // (c) independent_evaluator does not see active EffortBar submit controls on /chat
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "eval-s4",
    email: "evaluator@songnhat.vn",
    roles: ["independent_evaluator"],
    allowed_audiences: ["sales"],
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(page.getByTestId("effort-bar")).toHaveCount(0);
  await expect(page.getByTestId("effort-bar-sod-notice")).toBeVisible();
  await expect(page.getByRole("button", { name: "Giải quyết được" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Cần chuyển Referral" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Phải tra tay thêm" })).toHaveCount(0);
});

test("INV-06 active-view containment: EvidenceDrawer 409 & stale close, and /evidence 409 searchResults redaction + polling stop", async ({
  page,
}) => {
  await seedAuthSession(page);

  // (a) EvidenceDrawer open on /chat: 409 on focus immediately clears passage content fail-closed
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
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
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
  await expect(page.getByTestId("effort-bar").getByRole("button", { name: "Giải quyết được" })).toBeDisabled();
  await expect(page.getByTestId("effort-stale-notice")).toBeVisible();
  await expect(page.getByTestId("effort-bar").getByRole("button", { name: "Chưa sử dụng" })).toBeEnabled();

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
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đã xác thực nguồn");

  // Load valid answer first, then open drawer
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  // Next query fails with 503 -> prior answer must be wiped fail-closed
  await page.route("**/api/v1/answer", async (route) => {
    await route.fulfill({
      status: 503,
      json: { detail: "AUTHORITY_UNAVAILABLE: Redis down" },
    });
  });
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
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
  // 1. Reader checks across /chat, /evidence (historical date), /referrals (zero 403), and /login?reason=expired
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
  await expect(page.getByLabel("Xem trước sắp hiệu lực")).toHaveCount(0);

  // EffortBar rework validation [0, 120] + 4th outcome unused_or_abandoned
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  const effortBar = page.getByTestId("effort-bar");
  await effortBar.getByRole("button", { name: "Thêm thời gian tra tay / ghi chú" }).click();
  await effortBar.getByLabel("Phút tra tay thêm (0–120)").fill("150");
  await expect(page.getByTestId("effort-rework-error")).toBeVisible();
  await expect(effortBar.getByRole("button", { name: "Chưa sử dụng" })).toBeDisabled();
  await effortBar.getByLabel("Phút tra tay thêm (0–120)").fill("0");
  await expect(page.getByTestId("effort-rework-error")).toHaveCount(0);
  const abandonedReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/audit/effort-logs")
  );
  await effortBar.getByRole("button", { name: "Chưa sử dụng" }).click();
  const abandonedReq = await abandonedReqPromise;
  expect(abandonedReq.postDataJSON()).toMatchObject({ outcome: "unused_or_abandoned" });

  // Reader historical superseded date lookup on /evidence
  await page.goto("/evidence");
  await page.getByTestId("evidence-status-filters").getByRole("button", { name: "Đã thay thế" }).click();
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

test("RBAC: steward sees read-only Emergency Disable metadata on /admin Tab 3", async ({ page }) => {
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p3-chi-kha",
    email: "chi.kha@songnhat.vn",
    roles: ["steward"],
    allowed_audiences: ["reader", "steward"],
  });
  await page.goto("/admin");
  await page.getByTestId("admin-tab-emergency").click();
  await expect(page.getByTestId("emergency-status-badge")).toHaveText("Đang hoạt động");
  await expect(page.getByTestId("emergency-readonly-notice")).toBeVisible();
  await expect(page.getByRole("button", { name: "Bật tạm khóa" })).toHaveCount(0);
});

test("Admin: 2-step ConfirmDialog for lifecycle -> withdrawn (inline error) & Tab 4 pilot_arm filter", async ({
  page,
}) => {
  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin");
  await page.getByLabel("Mã phiên bản chuyển trạng thái").fill("PVER-001");
  await selectAstryxOption(
    page,
    page.getByRole("combobox", { name: "Trạng thái đích" }),
    "Đã thu hồi (withdrawn)"
  );
  await page.getByLabel("Lý do chuyển trạng thái").fill("Thu hồi do thay đổi biểu phí");
  await page.getByRole("button", { name: "Chuyển trạng thái" }).click();

  const lifecycleWithdrawDialog = page.getByRole("dialog", {
    name: "Xác nhận chuyển phiên bản sang trạng thái thu hồi",
  });
  await expect(lifecycleWithdrawDialog).toBeVisible();
  await lifecycleWithdrawDialog.getByRole("checkbox").check();

  // Simulate 409 error inside ConfirmDialog -> error shows inline inside modal
  await page.route("**/api/v1/admin/policies/PVER-001/transition", async (route) => {
    await route.fulfill({
      status: 409,
      json: { detail: "Illegal lifecycle transition" },
    });
  });
  await lifecycleWithdrawDialog.getByRole("button", { name: "Xác nhận chuyển thu hồi" }).click();
  await expect(lifecycleWithdrawDialog.getByTestId("confirm-dialog-error")).toContainText(
    "Illegal lifecycle transition"
  );
  await page.keyboard.press("Escape");
  await expect(lifecycleWithdrawDialog).toBeHidden();

  // Tab 4 pilot_arm filter forwards pilot_arm query param
  await page.getByTestId("admin-tab-effort").click();
  await expect(page.getByTestId("effort-logs-table")).toContainText("Nhánh B (CKPA)");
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
  await page.getByRole("button", { name: "Áp dụng bộ lọc" }).click();
  await armReqPromise;
});

test("Login page displays expired-session alert when redirected with ?reason=expired", async ({
  page,
}) => {
  await page.goto("/login?reason=expired");
  await expect(page.getByTestId("session-expired-banner")).toBeVisible();
  await expect(page.getByTestId("session-expired-banner")).toContainText(/hết hạn|thu hồi/i);
});

test("Admin Users (/admin/users): lists DB users, creates user, checks SoD & soft-deactivates via 2-step ConfirmDialog, and blocks reader", async ({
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

  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin/users");

  await expect(page.getByTestId("active-users-kpi")).toContainText("2 / 20");
  await expect(page.getByTestId("iam-users-table")).toContainText("Phạm Trà My");

  // Create new user & verify client SoD check
  await page.getByTestId("create-user-button").click();
  const createDialog = page.getByRole("dialog", { name: "Tạo tài khoản IAM mới" });
  await expect(createDialog).toBeVisible();
  await createDialog.getByLabel(/Mã tài khoản/).fill("sales-dn-01");
  await createDialog.getByLabel(/Email doanh nghiệp/).fill("sales.dn01@songnhat.vn");
  await createDialog.getByLabel(/Họ và tên/).fill("Trần Kinh Doanh DN");

  // Trigger SoD warning by adding independent_evaluator alongside reader
  await createDialog.getByRole("checkbox", { name: /independent_evaluator/ }).check();
  await expect(createDialog).toContainText("RULE-11-05");
  await expect(createDialog.getByRole("button", { name: "Tạo tài khoản" })).toBeDisabled();
  await createDialog.getByRole("checkbox", { name: /independent_evaluator/ }).uncheck();

  await createDialog.getByRole("button", { name: "Tạo tài khoản" }).click();
  await expect(createDialog).toBeHidden();
  await expect(page.getByTestId("iam-users-table")).toContainText("sales-dn-01");

  // 2-step ConfirmDialog deactivate user
  const readerRow = page.getByTestId("user-row-p4-tra-my");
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
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đã xác thực nguồn");
  expect(emergencyPollCount).toBe(1);

  // Immediately (<5s after mount) toggle hidden -> visible: NEW-01 ensures immediate refresh with no 5s cooldown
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

  // Periodic 15s polling while visible picks up updates without focus/event
  emergencyDisabled = false;
  await page.clock.runFor(15_000);
  await expect(page.getByTestId("topbar-system-status")).toHaveText("Đã xác thực nguồn");
  expect(emergencyPollCount).toBe(3);

  // Hide document -> periodic polling stops cleanly across 30s
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.clock.runFor(30_000);
  expect(emergencyPollCount).toBe(3);

  // Return to visible -> immediate check and 15s polling resumes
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

test("Wave 2 PR #3 UX: deduplicated VND unit/currency, full hold_reason referral, bottom-right non-blocking toast, and Ca mới full reset", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await seedAuthSession(page);

  const longHoldReason =
    "Mức chiết khấu 25% vượt ngưỡng tối đa 15% trong chính sách hiện hành và cần Giám đốc Kinh doanh phê duyệt ngoại lệ thương mại.";
  let answerCallCount = 0;

  await page.route("**/api/v1/answer", async (route) => {
    answerCallCount += 1;
    if (answerCallCount === 1) {
      return route.fulfill({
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
      json: {
        ...MOCK_ANSWER_PACKAGE,
        answer_id: "ANS-FRESH-002",
        task_id: "TASK-FRESH-002",
      },
    });
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/chat");

  // Populate input, governing_date, future-preview checkbox, and 6D scope
  const questionInput = page.locator("form textarea").first();
  await questionInput.fill("Báo giá chiết khấu ngoại lệ 25% cho khách B2B cần hồ sơ gì?");
  await page.getByLabel("Ngày hiệu lực").fill("2025-06-15");
  await page.getByLabel("Xem trước sắp hiệu lực").check();
  await selectAstryxOption(
    page,
    page.getByTestId("scope-grid").getByRole("combobox", { name: "Chi nhánh" }),
    "TP. HCM"
  );

  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();

  // UX-POLISH-01: case-insensitive deduplication ("VND" + "vnd" -> "VND", "/ngày" + "VND" -> "/ngày VND")
  const cfTable = page.getByRole("table");
  await expect(cfTable).toContainText(">= 1000000000 VND");
  await expect(cfTable).not.toContainText(/VND\s+VND/i);
  await expect(cfTable).toContainText("<= 500000 /ngày VND");

  // UX-BUG-01: full >64-char Vietnamese hold_reason transmits cleanly without truncation or 422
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

  // UX-POLISH-02 (Toast): bottom-right non-blocking stack does not overlap top-right controls/badges
  const toastEl = page.locator("[data-toast-id]").first();
  await expect(toastEl).toBeVisible();
  await expect(toastEl).toContainText("Đã tạo phiếu chuyển xử lý nội bộ");

  const geometry = await page.evaluate(() => {
    const toast = document.querySelector("[data-toast-id]");
    const vp = toast?.parentElement;
    const latencyBadge = document.querySelector('[data-testid="workspace-latency-badge"]');
    const copyBtn = document.querySelector('[data-testid="copy-internal-summary"]');
    const topStatus = document.querySelector('[data-testid="topbar-system-status"]');
    const newCaseBtn = Array.from(document.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Ca mới")
    );
    const rect = (el: Element | null | undefined) =>
      el ? el.getBoundingClientRect().toJSON() : null;
    return {
      vw: window.innerWidth,
      vh: window.innerHeight,
      vpPointerEvents: vp ? getComputedStyle(vp).pointerEvents : null,
      toast: rect(toast),
      latencyBadge: rect(latencyBadge),
      copyBtn: rect(copyBtn),
      topStatus: rect(topStatus),
      newCaseBtn: rect(newCaseBtn),
    };
  });

  expect(geometry.vpPointerEvents).toBe("none");
  expect(geometry.toast).not.toBeNull();
  expect(geometry.toast!.top).toBeGreaterThan(geometry.vh / 2);
  expect(geometry.toast!.left).toBeGreaterThan(geometry.vw / 2);

  for (const blocker of [
    geometry.latencyBadge,
    geometry.copyBtn,
    geometry.topStatus,
    geometry.newCaseBtn,
  ]) {
    if (!blocker) continue;
    const overlaps =
      geometry.toast!.left < blocker.right &&
      geometry.toast!.right > blocker.left &&
      geometry.toast!.top < blocker.bottom &&
      geometry.toast!.bottom > blocker.top;
    expect(overlaps).toBe(false);
  }

  // UX-POLISH-02 ("Ca mới"): resets active answer, effort, referral, and input controls cleanly
  await page.getByRole("button", { name: "Ca mới" }).first().click();

  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("effort-bar")).toHaveCount(0);
  await expect(page.getByTestId("workspace-latency-badge")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Ca mới" })).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Sẵn sàng tra cứu chính sách nội bộ" })
  ).toBeVisible();
  await expect(questionInput).toHaveValue("");
  await expect(questionInput).toBeFocused();
  await expect(page.getByLabel("Ngày hiệu lực")).toHaveValue("");
  await expect(page.getByLabel("Xem trước sắp hiệu lực")).not.toBeChecked();
  await expect(page.getByTestId("scope-grid").getByRole("combobox", { name: "Chi nhánh" })).toContainText(
    "Tất cả"
  );

  // Fresh query starts a clean case after reset
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(
    page.getByRole("article", { name: "Chi tiết câu trả lời" }).getByText("Mã ca: TASK-FRESH-002")
  ).toBeVisible();
});

test("OPS 08 Admin Handover ZIP v2.0 downloads /api/v1/audit/export-open/bundle with SHA-256 summary", async ({
  page,
}) => {
  const legacyExportCalls: string[] = [];
  page.on("request", (req) => {
    const urlPath = new URL(req.url()).pathname;
    if (urlPath.endsWith("/api/v1/audit/export-open")) {
      legacyExportCalls.push(urlPath);
    }
  });

  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin");
  await page.getByTestId("admin-tab-cost").click();

  const exportBtn = page.getByTestId("export-open-handover");
  await expect(exportBtn).toBeVisible();
  await expect(exportBtn).toHaveText("Xuất dữ liệu bàn giao");

  const bundleReqPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/audit/export-open/bundle")
  );
  const downloadPromise = page.waitForEvent("download");
  await exportBtn.click();
  const [bundleReq, download] = await Promise.all([bundleReqPromise, downloadPromise]);

  expect(bundleReq.url()).toContain("/api/v1/audit/export-open/bundle");
  expect(download.suggestedFilename()).toBe("ckpa-open-exit-bundle.zip");
  expect(legacyExportCalls).toEqual([]);

  const summary = page.getByTestId("handover-export-summary");
  await expect(summary).toBeVisible();
  await expect(summary).toContainText("2.0");
  await expect(summary).toContainText("ckpa-open-exit-bundle.zip");
  await expect(page.getByTestId("handover-export-sha256")).toHaveText(MOCK_HANDOVER_SHA256);
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Đã xuất gói bàn giao ZIP v2.0 (ckpa-open-exit-bundle.zip)." })
      .first()
  ).toBeVisible();
});

test("Slice 1: vi-VN Astryx labels, ConfirmDialog Cancel autofocus + reset, and StatusBadge keyboard Tooltip", async ({
  page,
}) => {
  await page.route("**/api/v1/identity/users**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "GET" && url.pathname.endsWith("/api/v1/identity/users")) {
      return route.fulfill({
        json: {
          items: [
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
          ],
          total: 1,
          active_count: 1,
          max_named_users: 20,
        },
      });
    }
    return route.fallback();
  });

  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin/users");

  // (a) 2-step ConfirmDialog: Cancel autofocus, Vietnamese Close ARIA label, Step 1 unchecked + Esc reset
  const deactivateBtn = page
    .getByTestId("user-row-p4-tra-my")
    .getByRole("button", { name: "Vô hiệu hóa" });
  await deactivateBtn.click();

  const dialog = page.getByRole("dialog", { name: /Vô hiệu hóa tài khoản p4-tra-my/ });
  await expect(dialog).toBeVisible();

  const cancelBtn = dialog.getByRole("button", { name: "Hủy", exact: true });
  await expect(cancelBtn).toHaveAttribute("data-autofocus", "");
  await expect(cancelBtn).toBeFocused();

  await expect(dialog.getByRole("button", { name: "Đóng", exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: /^(Close|Dismiss)$/i })).toHaveCount(0);
  await expect(dialog.locator('[aria-label="Close"], [aria-label="Dismiss"]')).toHaveCount(0);

  const step1Checkbox = dialog.getByRole("checkbox");
  await expect(step1Checkbox).not.toBeChecked();
  await step1Checkbox.check();
  await expect(step1Checkbox).toBeChecked();

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(deactivateBtn).toBeFocused();

  await deactivateBtn.click();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("checkbox")).not.toBeChecked();
  await expect(dialog.getByRole("button", { name: "Hủy", exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  // (b) StatusBadge with title on /evidence: tabindex="0", no native title attr, keyboard-focus Astryx Tooltip
  await page.goto("/evidence");
  const freshnessBadge = page
    .locator('[tabindex="0"]')
    .filter({ hasText: "Dữ liệu cập nhật 2 giờ trước" });
  await expect(freshnessBadge).toBeVisible();
  await expect(freshnessBadge).toHaveAttribute("tabindex", "0");
  expect(await freshnessBadge.getAttribute("title")).toBeNull();
  await expect(freshnessBadge.locator("[title]")).toHaveCount(0);

  const backLink = page.getByRole("link", { name: "Quay lại Tra cứu" });
  await backLink.focus();
  await page.keyboard.press("Shift+Tab");
  await expect(freshnessBadge).toBeFocused();

  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toBeVisible();
  await expect(tooltip).toContainText("Lần nhập gần nhất: 03/12/2026 04:00 (VN)");
});

test("Slice 3: SEC 02 hard client PII submit lock on /chat composer and KNW 01 flag panel", async ({
  page,
}) => {
  let answerPostCount = 0;
  let followUpPostCount = 0;
  let regeneratePostCount = 0;
  let feedbackPostCount = 0;

  page.on("request", (req) => {
    if (req.method() !== "POST") return;
    const pathname = new URL(req.url()).pathname;
    if (pathname.endsWith("/api/v1/answer")) answerPostCount += 1;
    if (pathname.endsWith("/api/v1/answer/follow-up")) followUpPostCount += 1;
    if (pathname.endsWith("/api/v1/answer/regenerate")) regeneratePostCount += 1;
    if (pathname.endsWith("/api/v1/feedback")) feedbackPostCount += 1;
  });

  await seedAuthSession(page);
  await page.goto("/chat");

  const questionInput = page.locator("form textarea").first();
  const submitBtn = page.getByRole("button", { name: "Tra cứu chính sách" });

  // 1. Composer PII lock blocks primary submit button and Ctrl+Enter shortcut
  await questionInput.fill("Khách hàng 0912345678 email khach@example.com hỏi chiết khấu B2B?");
  await expect(page.getByTestId("client-pii-warning")).toBeVisible();
  await expect(submitBtn).toBeDisabled();

  await questionInput.focus();
  await page.keyboard.press("Control+Enter");
  await expect(page.getByTestId("verification-stepper")).toHaveCount(0);
  expect(answerPostCount).toBe(0);

  // 2. Sanitize via sample chip -> submit succeeds cleanly
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await expect(page.getByTestId("client-pii-warning")).toBeHidden();
  await expect(submitBtn).toBeEnabled();
  await submitBtn.click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  expect(answerPostCount).toBe(1);

  // 3. Post-answer composer PII lock disables primary, follow-up, and regenerate buttons
  await questionInput.fill("Hỏi tiếp cho số 0912345678 email khach@example.com về chiết khấu");
  await expect(page.getByTestId("client-pii-warning")).toBeVisible();
  await expect(submitBtn).toBeDisabled();
  await expect(page.getByRole("button", { name: "Hỏi tiếp" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Tạo lại" })).toBeDisabled();

  await questionInput.focus();
  await page.keyboard.press("Control+Enter");
  expect(answerPostCount).toBe(1);
  expect(followUpPostCount).toBe(0);
  expect(regeneratePostCount).toBe(0);

  // 4. KNW 01 flag panel: Escape closes open reason Selector without closing panel, and PII locks submit
  await page.getByTestId("knw01-flag-button").click();
  const flagReasonSelect = page.getByRole("combobox", { name: "Lý do phản hồi" });
  const flagComment = page.getByLabel("Mô tả chi tiết (tối thiểu 3 ký tự)");
  const sendFlagBtn = page.getByRole("button", { name: "Gửi phản hồi" });

  await flagReasonSelect.click();
  await expect(flagReasonSelect).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(flagReasonSelect).toHaveAttribute("aria-expanded", "false");
  await expect(flagComment).toBeVisible();
  await expect(sendFlagBtn).toBeVisible();

  await flagComment.fill("Thiếu ngoại lệ cho khách 0912345678 và khach@example.com");
  await expect(page.getByTestId("flag-pii-warning")).toBeVisible();
  await expect(sendFlagBtn).toBeDisabled();
  expect(feedbackPostCount).toBe(0);

  // Clearing PII re-enables the submit button without auto-submitting
  await flagComment.fill("Thiếu ngoại lệ cho khách hàng thanh toán trước hạn");
  await expect(page.getByTestId("flag-pii-warning")).toHaveCount(0);
  await expect(sendFlagBtn).toBeEnabled();
  expect(feedbackPostCount).toBe(0);
});

test("Slice 3: INV-03 interruptible synchronous cancel via button and Escape preserves draft and ignores late response", async ({
  page,
}) => {
  await seedAuthSession(page);

  let routeHitCount = 0;
  let delayInitialAnswer = true;
  const capturedPayloads: { question?: string; governing_date?: string; scope?: string }[] = [];
  const lateSettledPromises: Promise<void>[] = [];

  await page.route("**/api/v1/answer", async (route) => {
    routeHitCount += 1;
    capturedPayloads.push(
      (route.request().postDataJSON() ?? {}) as {
        question?: string;
        governing_date?: string;
        scope?: string;
      }
    );
    if (!delayInitialAnswer) {
      await route.fulfill({ json: MOCK_ANSWER_PACKAGE });
      return;
    }
    let resolveSettled!: () => void;
    lateSettledPromises.push(
      new Promise<void>((resolve) => {
        resolveSettled = resolve;
      })
    );
    try {
      await new Promise((resolve) => setTimeout(resolve, 1800));
      try {
        await route.fulfill({
          json: {
            ...MOCK_ANSWER_PACKAGE,
            answer_id: "ANS-LATE-IGNORED",
            task_id: "TASK-LATE-IGNORED",
          },
        });
      } catch {
        // Expected when the browser already aborted the in-flight request.
      }
    } finally {
      resolveSettled();
    }
  });

  let followUpHitCount = 0;
  const followUpSettledPromises: Promise<void>[] = [];
  await page.route("**/api/v1/answer/follow-up", async (route) => {
    followUpHitCount += 1;
    let resolveSettled!: () => void;
    followUpSettledPromises.push(
      new Promise<void>((resolve) => {
        resolveSettled = resolve;
      })
    );
    try {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      try {
        await route.fulfill({
          json: {
            ...MOCK_ANSWER_PACKAGE,
            answer_id: "ANS-FOLLOWUP-LATE-IGNORED",
          },
        });
      } catch {
        // Expected when the browser already aborted the in-flight follow-up request.
      }
    } finally {
      resolveSettled();
    }
  });

  await page.goto("/chat");

  const draftQuestion = "Kiểm tra hủy tra cứu đồng bộ chiết khấu B2B tại chi nhánh TP. HCM";
  const questionInput = page.locator("form textarea").first();
  const dateInput = page.getByRole("combobox", { name: "Ngày hiệu lực", exact: true });
  const branchSelect = page.getByTestId("scope-grid").getByRole("combobox", { name: "Chi nhánh" });
  const submitBtn = page.getByRole("button", { name: "Tra cứu chính sách" });
  const stepper = page.getByTestId("verification-stepper");
  const cancelBtn = page.getByTestId("cancel-lookup-button");

  await expect(questionInput).toBeVisible();
  await questionInput.fill(draftQuestion);
  await dateInput.fill("2025-07-01");
  await selectAstryxOption(page, branchSelect, "TP. HCM");
  await expect(branchSelect).toContainText("TP. HCM");
  await expect(dateInput).toHaveValue("1 tháng 7, 2025");

  // (a) Cancel via "Hủy tra cứu" button
  await submitBtn.click();
  await expect(stepper).toBeVisible();
  await expect(cancelBtn).toBeVisible();
  await expect.poll(() => routeHitCount).toBe(1);
  expect(capturedPayloads[0]).toMatchObject({
    question: draftQuestion,
    governing_date: "2025-07-01",
  });
  expect(capturedPayloads[0].scope).toContain("branch:HCM");

  await cancelBtn.click();

  await expect(stepper).toBeHidden({ timeout: 800 });
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("chat-fail-closed-panel")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: "Lỗi tra cứu" })).toHaveCount(0);
  await expect(questionInput).toHaveValue(draftQuestion);
  await expect(dateInput).toHaveValue("1 tháng 7, 2025");
  await expect(branchSelect).toContainText("TP. HCM");
  await expect(questionInput).toBeFocused();

  await lateSettledPromises[0];
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("chat-fail-closed-panel")).toHaveCount(0);
  await expect(questionInput).toHaveValue(draftQuestion);
  await expect(dateInput).toHaveValue("1 tháng 7, 2025");
  await expect(branchSelect).toContainText("TP. HCM");

  // (b) Layered Escape: 1st Escape closes open "Chi nhánh" Selector without canceling; 2nd Escape cancels lookup
  await submitBtn.click();
  await expect(stepper).toBeVisible();
  await expect(cancelBtn).toBeVisible();
  await expect.poll(() => routeHitCount).toBe(2);
  expect(capturedPayloads[1]).toMatchObject({
    question: draftQuestion,
    governing_date: "2025-07-01",
  });
  expect(capturedPayloads[1].scope).toContain("branch:HCM");

  await branchSelect.click();
  await expect(branchSelect).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(branchSelect).toHaveAttribute("aria-expanded", "false");
  await expect(stepper).toBeVisible();

  await page.keyboard.press("Escape");

  await expect(stepper).toBeHidden({ timeout: 800 });
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("chat-fail-closed-panel")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: "Lỗi tra cứu" })).toHaveCount(0);
  await expect(questionInput).toHaveValue(draftQuestion);
  await expect(dateInput).toHaveValue("1 tháng 7, 2025");
  await expect(branchSelect).toContainText("TP. HCM");
  await expect(questionInput).toBeFocused();

  await lateSettledPromises[1];
  await expect(page.getByTestId("answer-status-badge")).toHaveCount(0);
  await expect(page.getByTestId("chat-fail-closed-panel")).toHaveCount(0);
  await expect(questionInput).toHaveValue(draftQuestion);

  // (c) Canceling a follow-up after an already-logged answer preserves effort-bar-saved state
  delayInitialAnswer = false;
  await submitBtn.click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  const effortBar = page.getByTestId("effort-bar");
  await expect(effortBar).toBeVisible();
  await effortBar.getByRole("button", { name: "Giải quyết được" }).click();
  const effortSaved = page.getByTestId("effort-bar-saved");
  await expect(effortSaved).toBeVisible();
  await expect(effortSaved).toContainText("Đã ghi nhận ca");

  await page.getByRole("button", { name: "Hỏi tiếp" }).click();
  await expect(stepper).toBeVisible();
  await expect(cancelBtn).toBeVisible();
  await expect.poll(() => followUpHitCount).toBe(1);
  await page.keyboard.press("Escape");

  await expect(stepper).toBeHidden({ timeout: 800 });
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
  await expect(effortSaved).toBeVisible();
  await expect(effortSaved).toContainText("Đã ghi nhận ca");
  await expect(page.getByTestId("effort-bar")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Giải quyết được" })).toHaveCount(0);

  await followUpSettledPromises[0];
  await expect(effortSaved).toBeVisible();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");
});

test("Slice 3: Desktop 1440x900 asymmetric layout, collapsible 6D scope, and Layer 2 clause trigger opens non-modal EvidenceDrawer", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.route("**/api/v1/answer", async (route) => {
    await route.fulfill({
      json: {
        ...MOCK_ANSWER_PACKAGE,
        critical_fields: [
          {
            ...MOCK_ANSWER_PACKAGE.critical_fields[0],
            value: "12%",
            unit: "%",
            currency: null,
          },
        ],
      },
    });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/chat");

  // Wait for client hydration before measuring desktop workspace geometry
  const scopeGrid = page.getByTestId("scope-grid");
  await expect(scopeGrid).toBeVisible();

  // Asymmetric 2-column desktop workspace: 360px query rail beside wider answer pane
  const layoutBoxes = await page.evaluate(() => {
    const rail = document.querySelector('[aria-label="Khung đặt câu hỏi tra cứu"]');
    const pane = document.querySelector('[aria-label="Kết quả tra cứu chính sách"]');
    return {
      rail: rail?.getBoundingClientRect().toJSON() ?? null,
      pane: pane?.getBoundingClientRect().toJSON() ?? null,
    };
  });
  expect(layoutBoxes.rail).not.toBeNull();
  expect(layoutBoxes.pane).not.toBeNull();
  expect(layoutBoxes.rail!.width).toBeGreaterThanOrEqual(340);
  expect(layoutBoxes.rail!.width).toBeLessThanOrEqual(380);
  expect(layoutBoxes.pane!.left).toBeGreaterThanOrEqual(layoutBoxes.rail!.right);
  expect(layoutBoxes.pane!.width).toBeGreaterThan(layoutBoxes.rail!.width);

  // Configure non-default 6D scope before querying
  await selectAstryxOption(page, scopeGrid.getByRole("combobox", { name: "Chi nhánh" }), "TP. HCM");
  await selectAstryxOption(page, scopeGrid.getByRole("combobox", { name: "Nhóm KH" }), "B2B");

  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  // 6D scope collapses post-answer while showing active summary, and toggles cleanly
  const scopeTrigger = page
    .getByTestId("scope-collapsible")
    .getByRole("button", { name: /Phạm vi tra cứu \(6 chiều\)/ });
  await expect(scopeTrigger).toHaveAttribute("aria-expanded", "false");
  await expect(scopeTrigger).toContainText("Chi nhánh: TP. HCM");
  await expect(scopeTrigger).toContainText("Nhóm KH: B2B");
  await expect(scopeGrid).toBeHidden();

  await scopeTrigger.click();
  await expect(scopeTrigger).toHaveAttribute("aria-expanded", "true");
  await expect(scopeGrid).toBeVisible();
  await scopeTrigger.click();
  await expect(scopeTrigger).toHaveAttribute("aria-expanded", "false");
  await expect(scopeGrid).toBeHidden();

  // Layer 2: right-aligned tabular-nums single-suffix value and Layer 3-only open-evidence-drawer count
  const cfTable = page.getByRole("table", { name: "Bảng thông số trọng yếu chuẩn hóa" });
  const valueCell = cfTable.locator("tbody tr").first().locator("td").nth(1);
  await expect(valueCell).toHaveText("<= 12%");
  await expect(valueCell).not.toContainText(/%\s*%/);
  const valueTypography = await valueCell.evaluate((td) => {
    const inner = td.querySelector("span") ?? td;
    return {
      cellTextAlign: getComputedStyle(td).textAlign,
      fontVariantNumeric: getComputedStyle(inner).fontVariantNumeric,
    };
  });
  expect(["end", "right"]).toContain(valueTypography.cellTextAlign);
  expect(valueTypography.fontVariantNumeric).toContain("tabular-nums");
  await expect(page.getByTestId("open-evidence-drawer")).toHaveCount(1);

  // Layer 2 clause trigger opens non-modal desktop EvidenceDrawer with amber <mark> and Esc focus return
  const clauseTrigger = page.locator('[data-testid^="cf-clause-trigger-"]').first();
  await expect(clauseTrigger).toBeVisible();
  await expect(clauseTrigger).toHaveText("Điều 4.2");
  await clauseTrigger.click();

  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toHaveAttribute("popover", "manual");
  expect(await drawer.getAttribute("aria-modal")).toBeNull();
  expect(await drawer.evaluate((el) => el.matches(":popover-open"))).toBe(true);
  await expect(page.locator('[role="dialog"][aria-modal="true"]')).toHaveCount(0);

  const mark = drawer.locator("mark").first();
  await expect(mark).toBeVisible();
  await expect(mark).toContainText(
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt"
  );
  const markStyle = await mark.evaluate((el) => ({
    inlineBg: el.style.backgroundColor,
    computedBg: getComputedStyle(el).backgroundColor,
  }));
  expect(markStyle.inlineBg).toContain("--color-warning-muted");
  expect(markStyle.computedBg).not.toBe("rgba(0, 0, 0, 0)");

  // Layer 2 table stays visible beside the non-modal drawer
  await expect(cfTable).toBeVisible();

  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(clauseTrigger).toBeFocused();

  // Zero viewport horizontal overflow at 1440x900
  const desktopOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth
  );
  expect(desktopOverflow).toBeLessThanOrEqual(0);

  // "Ca mới" resets the workspace and re-expands 6D scope-grid
  await page.getByRole("button", { name: "Ca mới" }).first().click();
  await expect(scopeTrigger).toHaveAttribute("aria-expanded", "true");
  await expect(scopeGrid).toBeVisible();
});

test("Slice 3: Mobile 390x844 responsive geometry and modal EvidenceDrawer", async ({ page }) => {
  await seedAuthSession(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "Tra cứu chính sách", exact: true })).toBeVisible();

  const initialOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth
  );
  expect(initialOverflow).toBeLessThanOrEqual(0);

  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  const answerOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth
  );
  expect(answerOverflow).toBeLessThanOrEqual(0);

  const clauseTrigger = page.locator('[data-testid^="cf-clause-trigger-"]').first();
  await expect(clauseTrigger).toBeVisible();
  await clauseTrigger.click();

  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toHaveAttribute("aria-modal", "true");
  expect(await drawer.getAttribute("popover")).toBeNull();
  const modalState = await drawer.evaluate((el) => ({
    tagName: el.tagName,
    open: (el as HTMLDialogElement).open,
    matchesModal: el.matches(":modal"),
  }));
  expect(modalState).toEqual({ tagName: "DIALOG", open: true, matchesModal: true });

  const mark = drawer.locator("mark").first();
  await expect(mark).toBeVisible();
  await expect(mark).toContainText(
    "Chiết khấu từ 10% đến 15% cho khách hàng B2B phải được Giám đốc Kinh doanh phê duyệt"
  );

  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(clauseTrigger).toBeFocused();
});

test("Slice 4: AppShell Ctrl+K CommandPalette (INV-06 zero history, RBAC gating, layered Esc focus return) and /admin/users nav hygiene", async ({
  page,
}) => {
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p4-tra-my",
    email: "tra.my@songnhat.vn",
    roles: ["reader"],
    allowed_audiences: ["reader", "sales"],
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");

  await expect(page.getByTestId("home-card-chat")).toBeVisible();
  await expect(page.getByTestId("home-card-admin")).toHaveCount(0);

  const paletteTrigger = page.getByTestId("command-palette-trigger");
  await expect(paletteTrigger).toBeVisible();

  const expectedReaderCommands = [
    "Tổng quan",
    "Tra cứu chính sách",
    "Kho nguồn & Phiên bản",
    "Chuyển xử lý & Phản hồi",
    "Tài liệu dự phòng",
    "Chiết khấu 12% B2B",
    "Đổi mới lỗi 7 ngày",
    "Xuất dữ liệu KH",
    "Ngoại lệ báo giá VIP",
  ];

  // Ctrl+K opens CommandPalette with RBAC-filtered static commands only (0 user history per INV-06)
  await page.keyboard.press("Control+k");
  const palette = page.getByTestId("command-palette");
  await expect(palette).toBeVisible();
  await expect(palette.getByRole("option")).toHaveText(expectedReaderCommands);
  await expect(palette).not.toContainText("Quản trị & Thu hồi");
  await expect(palette).not.toContainText("Tài khoản & Quyền");

  await page.keyboard.press("Escape");
  await expect(palette).toBeHidden();

  // Layered Escape: closing CommandPalette returns focus to trigger while keeping fallback banner open
  await page.getByRole("button", { name: "Tài liệu dự phòng" }).click();
  await expect(page.getByText("Tài liệu dự phòng thủ công:")).toBeVisible();

  await paletteTrigger.click();
  await expect(palette).toBeVisible();

  await page.keyboard.press("Escape");
  await expect(palette).toBeHidden();
  await expect(paletteTrigger).toBeFocused();
  await expect(page.getByText("Tài liệu dự phòng thủ công:")).toBeVisible();

  // Dismiss fallback banner cleanly before navigating via CommandPalette
  await page.getByRole("button", { name: "Đóng", exact: true }).click();
  await expect(page.getByText("Tài liệu dự phòng thủ công:")).toBeHidden();

  // Sample prompt from / navigates to /chat, prefills textarea, strips ?q= from URL, and focuses textarea
  await paletteTrigger.click();
  await expect(palette).toBeVisible();
  await palette.getByRole("option", { name: "Chiết khấu 12% B2B" }).click();
  await expect(palette).toBeHidden();

  await expect(page).toHaveURL(/\/chat$/);
  const questionInput = page.locator("form textarea").first();
  await expect(questionInput).toHaveValue("Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?");
  await expect(questionInput).toBeFocused();

  // INV-06: submitting a custom query never persists user query history into CommandPalette or storage
  const customMarker = "INV06-CUSTOM-QUERY-NEVER-PERSIST";
  await questionInput.fill(`Kiểm tra chính sách chiết khấu ${customMarker}`);
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  await page.keyboard.press("Control+k");
  await expect(palette).toBeVisible();
  await expect(palette.getByRole("option")).toHaveText(expectedReaderCommands);
  await expect(palette).not.toContainText(customMarker);
  const hasPersistedQuery = await page.evaluate((marker) => {
    const localDump = Object.entries(window.localStorage)
      .map(([k, v]) => `${k}:${v}`)
      .join("\n");
    const sessionDump = Object.entries(window.sessionStorage)
      .map(([k, v]) => `${k}:${v}`)
      .join("\n");
    return localDump.includes(marker) || sessionDump.includes(marker);
  }, customMarker);
  expect(hasPersistedQuery).toBe(false);
  await page.keyboard.press("Escape");
  await expect(palette).toBeHidden();

  // /admin/users nav hygiene as administrator: exact selection & SVG icon without selecting /admin
  await page.route("**/api/v1/identity/users**", async (route) => {
    if (route.request().method() === "GET") {
      return route.fulfill({
        json: { items: [], total: 0, active_count: 0, max_named_users: 20 },
      });
    }
    return route.fallback();
  });
  await seedAuthSession(page, MOCK_USER_PROFILE);
  await page.goto("/admin/users");

  const sidebar = page.getByLabel("Điều hướng chính");
  const usersNavLink = sidebar.getByRole("link", { name: "Tài khoản & Quyền" });
  const adminNavLink = sidebar.getByRole("link", { name: "Quản trị" });
  await expect(usersNavLink).toBeVisible();
  await expect(adminNavLink).toBeVisible();
  expect(await usersNavLink.locator("svg").count()).toBeGreaterThanOrEqual(1);
  await expect(usersNavLink).toHaveAttribute("aria-current", "page");
  await expect(adminNavLink).not.toHaveAttribute("aria-current", "page");

  await page.keyboard.press("Control+k");
  await expect(palette).toBeVisible();
  await expect(palette.getByRole("option", { name: "Quản trị & Thu hồi" })).toBeVisible();
  await expect(palette.getByRole("option", { name: "Tài khoản & Quyền" })).toBeVisible();
});

test("Slice 4: /login SEC 01 zero password fields, 5 CCU notice, zero pre-login emergency poll, deduplicated alert, and collapsible dev accounts", async ({
  page,
}) => {
  const emergencyRequests: string[] = [];
  const devUserRequests: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/api/v1/admin/emergency-disable")) {
      emergencyRequests.push(req.url());
    }
    if (req.url().includes("/api/v1/identity/dev-users")) {
      devUserRequests.push(req.url());
    }
  });

  await page.route("**/api/v1/identity/token", async (route) => {
    await route.fulfill({
      status: 401,
      json: { detail: "Mã xác thực SSO không hợp lệ hoặc đã hết hạn." },
    });
  });

  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Đăng nhập SongNhat CKPA" })).toBeVisible();
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await expect(page.getByText(/5\s*phiên/)).toBeVisible();
  await page.keyboard.press("Control+k");
  await expect(page.getByTestId("command-palette")).toHaveCount(0);
  // Scope to main landmark to exclude Next.js's built-in root <next-route-announcer role="alert">
  const loginAlerts = page.getByRole("main").getByRole("alert");
  await expect(loginAlerts).toHaveCount(0);

  const devCollapsible = page.getByTestId("dev-accounts-collapsible");
  if ((await devCollapsible.count()) > 0) {
    const devTrigger = devCollapsible.getByRole("button", {
      name: /Tài khoản thử nghiệm môi trường phát triển/,
    });
    await expect(devTrigger).toHaveAttribute("aria-expanded", "false");
    await expect(
      devCollapsible.getByRole("button", { name: "reader (Nhân viên tra cứu)" })
    ).toBeHidden();
    await devTrigger.click();
    await expect(devTrigger).toHaveAttribute("aria-expanded", "true");
    await expect(
      devCollapsible.getByRole("button", { name: "reader (Nhân viên tra cứu)" })
    ).toBeVisible();
    await expect(devCollapsible.getByRole("button", { name: /Phạm Trà My/ })).toBeVisible();
  } else {
    // Production build with NEXT_PUBLIC_ENABLE_DEV_LOGIN unset must hide dev quick-login controls
    await expect(
      page.getByRole("button", { name: "reader (Nhân viên tra cứu)" })
    ).toHaveCount(0);
    expect(devUserRequests).toEqual([]);
  }

  // Boundary (<16 disabled) + invalid >=16 token returning 401 renders exactly 1 [role="alert"]
  const tokenInput = page.getByLabel("Mã xác thực SSO / OIDC");
  const submitButton = page.getByRole("button", { name: "Đăng nhập" });
  await expect(tokenInput).toHaveAttribute("type", "text");
  await tokenInput.fill("short-token-123");
  await expect(submitButton).toBeDisabled();

  await tokenInput.fill("sso:songnhat:invalid-token-401");
  await expect(submitButton).toBeEnabled();
  await submitButton.click();

  await expect(loginAlerts).toHaveCount(1);
  await expect(loginAlerts.first()).toContainText("Xác thực không thành công");
  await expect(loginAlerts.first()).toContainText("Mã xác thực SSO không hợp lệ hoặc đã hết hạn.");
  expect(emergencyRequests).toEqual([]);
});

test("Slice 4: EffortBar leaf 1Hz live clock ticks and NumberInput rework validation (0-120)", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/chat");

  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  const effortBar = page.getByTestId("effort-bar");
  await expect(effortBar).toBeVisible();

  // Leaf 1Hz clock readout ticks live with tabular-nums
  const clockCode = effortBar.locator("code").first();
  await expect(clockCode).toContainText(/Đang tính giờ ca tra cứu · \d{2}:\d{2}/);
  const clockFontVariantNumeric = await clockCode.evaluate(
    (el) => getComputedStyle(el).fontVariantNumeric
  );
  expect(clockFontVariantNumeric).toContain("tabular-nums");

  const parseMmSs = (text: string): number => {
    const match = text.match(/(\d{2}):(\d{2})/);
    expect(match).not.toBeNull();
    return Number(match![1]) * 60 + Number(match![2]);
  };

  const initialClockText = (await clockCode.textContent()) ?? "";
  const initialSeconds = parseMmSs(initialClockText);

  await expect(clockCode).not.toHaveText(initialClockText, { timeout: 3500 });
  const tickedClockText = (await clockCode.textContent()) ?? "";
  expect(parseMmSs(tickedClockText)).toBeGreaterThan(initialSeconds);

  // NumberInput boundary validation: 150 -> single alert + all 4 outcome buttons disabled; 5 -> 300s payload
  await effortBar.getByRole("button", { name: "Thêm thời gian tra tay / ghi chú" }).click();
  const reworkInput = effortBar.getByRole("spinbutton", { name: "Phút tra tay thêm (0–120)" });
  await expect(reworkInput).toBeVisible();

  const activeEffortAlerts = effortBar.getByRole("alert").filter({ hasText: /\S/ });
  const resolvedButton = effortBar.getByRole("button", { name: "Giải quyết được" });

  await reworkInput.fill("150");
  await expect(effortBar.getByTestId("effort-rework-error")).toBeVisible();
  await expect(activeEffortAlerts).toHaveCount(1);
  await expect(resolvedButton).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Cần chuyển Referral" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Phải tra tay thêm" })).toBeDisabled();
  await expect(effortBar.getByRole("button", { name: "Chưa sử dụng" })).toBeDisabled();

  // vi-VN thousands grouping ("1.500") flags invalid until blur clamps to 120
  await reworkInput.fill("1.500");
  await expect(effortBar.getByTestId("effort-rework-error")).toBeVisible();
  await expect(resolvedButton).toBeDisabled();
  await reworkInput.blur();
  await expect(reworkInput).toHaveValue("120");
  await expect(effortBar.getByTestId("effort-rework-error")).toHaveCount(0);
  await expect(resolvedButton).toBeEnabled();

  // Commit 0, fill "-5", press ArrowDown -> clears invalid draft without false lockout
  await reworkInput.fill("0");
  await reworkInput.blur();
  await expect(reworkInput).toHaveValue("0");
  await reworkInput.fill("-5");
  await expect(effortBar.getByTestId("effort-rework-error")).toBeVisible();
  await expect(resolvedButton).toBeDisabled();
  await reworkInput.press("ArrowDown");
  await expect(effortBar.getByTestId("effort-rework-error")).toHaveCount(0);
  await expect(resolvedButton).toBeEnabled();

  // Unreadable "abc" + blur -> error banner uses role="note" with strictly 1 [role="alert"] in effort-bar
  await reworkInput.fill("abc");
  await reworkInput.blur();
  await expect(effortBar.getByTestId("effort-rework-error")).toBeVisible();
  await expect(effortBar.getByTestId("effort-rework-error")).toHaveAttribute("role", "note");
  await expect(effortBar.locator('[role="alert"]')).toHaveCount(1);
  await expect(resolvedButton).toBeDisabled();

  await reworkInput.fill("5");
  await expect(effortBar.getByTestId("effort-rework-error")).toHaveCount(0);
  await expect(activeEffortAlerts).toHaveCount(0);
  await expect(resolvedButton).toBeEnabled();

  const effortReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/audit/effort-logs")
  );
  await resolvedButton.click();
  const effortReq = await effortReqPromise;
  const effortBody = effortReq.postDataJSON() as PilotEffortCreateRequest;
  expect(effortBody).toMatchObject({
    task_id: MOCK_ANSWER_PACKAGE.task_id,
    answer_package_id: MOCK_ANSWER_PACKAGE.answer_id,
    outcome: "resolved",
    manual_rework_seconds: 300,
  });
  expect(effortBody.verify_seconds).toBeGreaterThanOrEqual(1);
  await expect(page.getByTestId("effort-bar-saved")).toBeVisible();
});

test("Slice 5: /evidence single snapshot-age, non-blocking lineage, Master-Detail URL Back/Forward, and reader URL coercion", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await seedAuthSession(page);

  let snapshotAgeCalls = 0;
  await page.route("**/api/v1/knowledge/snapshot-age", async (route) => {
    snapshotAgeCalls += 1;
    await route.fulfill({ json: MOCK_SNAPSHOT_AGE });
  });

  let lineageCalls = 0;
  let lineageResolved = false;
  await page.route("**/api/v1/knowledge/documents/DOC-001/lineage", async (route) => {
    lineageCalls += 1;
    if (lineageCalls === 1) {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      lineageResolved = true;
    }
    await route.fulfill({ json: MOCK_LINEAGE });
  });

  await page.goto(
    "/evidence?passage_id=PSG-001&q=chi%E1%BA%BFt+kh%E1%BA%A5u+B2B&status=effective"
  );

  // Passage content renders immediately before 1200ms delayed lineage resolves (SC-006)
  const blockquote = page.locator("blockquote");
  await expect(blockquote).toContainText(MOCK_PASSAGE.content);
  expect(lineageResolved).toBe(false);
  await expect(page.locator("#lineage-table")).not.toContainText("DVER-001");

  // Lineage resolves non-blockingly and populates #lineage-table
  await expect(page.locator("#lineage-table")).toContainText("DVER-001");
  expect(lineageResolved).toBe(true);
  expect(snapshotAgeCalls).toBe(1);

  // Master-Detail split renders side-by-side at 1440x900
  const listBox = await page.getByLabel("Tìm kiếm và danh sách trích đoạn").boundingBox();
  const detailBox = await page.getByLabel("Chi tiết trích đoạn nguồn").boundingBox();
  expect(listBox).not.toBeNull();
  expect(detailBox).not.toBeNull();
  expect(detailBox!.x).toBeGreaterThan(listBox!.x);

  // Switch filter to "Tất cả" to reveal withdrawn card, click -> pushState -> Back -> Forward
  await expect(page.getByTestId("search-result-card-PSG-001")).toBeVisible();
  await page
    .getByTestId("evidence-status-filters")
    .getByRole("button", { name: "Tất cả" })
    .click();
  const withdrawnCard = page.getByTestId("search-result-card-PSG-WITHDRAWN-000");
  await expect(withdrawnCard).toBeVisible();
  await withdrawnCard.click();

  await expect(page).toHaveURL(/passage_id=PSG-WITHDRAWN-000/);
  await expect(page.getByTestId("evidence-withdrawn-banner")).toBeVisible();
  await expect(blockquote).toHaveCount(0);

  await page.goBack();
  await expect(page).toHaveURL(/passage_id=PSG-001/);
  await expect(blockquote).toContainText(MOCK_PASSAGE.content);
  await expect(page.getByTestId("evidence-withdrawn-banner")).toHaveCount(0);

  await page.goForward();
  await expect(page).toHaveURL(/passage_id=PSG-WITHDRAWN-000/);
  await expect(page.getByTestId("evidence-withdrawn-banner")).toBeVisible();
  await expect(blockquote).toHaveCount(0);
  expect(snapshotAgeCalls).toBe(1);

  // Reader RBAC: privileged ?status=withdrawn is coerced out of URL and excluded from search payload
  const readerSearchBodies: Array<{ statuses?: PolicyLifecycleStatus[] }> = [];
  page.on("request", (req) => {
    if (req.method() === "POST" && req.url().includes("/api/v1/retrieval/search")) {
      readerSearchBodies.push(
        (req.postDataJSON() ?? {}) as { statuses?: PolicyLifecycleStatus[] }
      );
    }
  });
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "reader-s5",
    email: "reader.s5@songnhat.vn",
    roles: ["reader"],
    allowed_audiences: ["reader", "sales"],
  });

  await page.goto("/evidence?q=chi%E1%BA%BFt+kh%E1%BA%A5u&status=withdrawn");
  await expect(page).toHaveURL(
    (url) =>
      url.pathname === "/evidence" &&
      !url.searchParams.has("status") &&
      url.searchParams.get("q") === "chiết khấu"
  );
  await expect(page.getByTestId("search-result-card-PSG-001")).toBeVisible();
  await expect(
    page.getByTestId("evidence-status-filters").getByRole("button", { name: "Tất cả" })
  ).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.getByTestId("evidence-status-filters").getByRole("button", { name: "Đã thu hồi" })
  ).toHaveCount(0);
  expect(readerSearchBodies.length).toBeGreaterThanOrEqual(1);
  for (const body of readerSearchBodies) {
    expect(body.statuses ?? []).not.toContain("withdrawn");
  }
});

test("Slice 5: /evidence resilient INV-06 search polling retains results on 502 and clears fail-closed on 409", async ({
  page,
}) => {
  await seedAuthSession(page);

  let searchMode: "ok" | "502" | "409" = "ok";
  await page.route("**/api/v1/retrieval/search", async (route) => {
    if (searchMode === "502") {
      return route.fulfill({
        status: 502,
        contentType: "text/html",
        body: "<html><body>502 Bad Gateway</body></html>",
      });
    }
    if (searchMode === "409") {
      return route.fulfill({
        status: 409,
        json: { error_code: "POLICY_WITHDRAWN", detail: "Tài liệu đã bị thu hồi." },
      });
    }
    return route.fallback();
  });

  await page.goto("/evidence");
  await page.getByLabel("Từ khóa tìm trích đoạn").fill("chiết khấu B2B");
  await page.getByRole("button", { name: "Tìm trích đoạn", exact: true }).click();

  const activeCard = page.getByTestId("search-result-card-PSG-001");
  await expect(activeCard).toBeVisible();
  await expect(activeCard).toContainText(MOCK_PASSAGE.content);

  // Transient 502 on focus keeps verified search results and shows stale-check warning
  searchMode = "502";
  const transient502 = page.waitForResponse(
    (res) => res.url().includes("/api/v1/retrieval/search") && res.status() === 502
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await transient502;

  const staleWarning = page.getByTestId("evidence-stale-check-warning");
  await expect(activeCard).toBeVisible();
  await expect(staleWarning).toBeVisible();

  // Restore 200 OK and manually retry via "Kiểm tra lại" -> warning disappears
  searchMode = "ok";
  const retry200 = page.waitForResponse(
    (res) => res.url().includes("/api/v1/retrieval/search") && res.status() === 200
  );
  await staleWarning.getByRole("button", { name: "Kiểm tra lại" }).click();
  await retry200;

  await expect(staleWarning).toHaveCount(0);
  await expect(activeCard).toBeVisible();

  // Authoritative 409 POLICY_WITHDRAWN on focus clears visible results fail-closed
  searchMode = "409";
  const authoritative409 = page.waitForResponse(
    (res) => res.url().includes("/api/v1/retrieval/search") && res.status() === 409
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await authoritative409;

  await expect(activeCard).toHaveCount(0);
  await expect(staleWarning).toHaveCount(0);
});

test("Slice 5: /referrals Create Dialog keyboard/PII locks, SoD hide, urgent badge, URL sync, and Feedback SEC 02 lock", async ({
  page,
}) => {
  await seedAuthSession(page);

  let referralPostCount = 0;
  let referralPatchCount = 0;
  let feedbackPostCount = 0;
  page.on("request", (req) => {
    const url = req.url();
    if (req.method() === "POST" && /\/api\/v1\/referral\/?$/.test(url)) {
      referralPostCount += 1;
    }
    if (req.method() === "PATCH" && /\/api\/v1\/referral\/[^/]+$/.test(url)) {
      referralPatchCount += 1;
    }
    if (req.method() === "POST" && /\/api\/v1\/feedback\/?$/.test(url)) {
      feedbackPostCount += 1;
    }
  });

  await page.goto("/referrals");
  await expect(page.getByText("REF-001", { exact: true })).toBeVisible();

  // 1. Open Create Dialog -> autofocus on "Mã yêu cầu" -> Esc closes and returns focus to trigger
  const openCreateBtn = page.getByRole("button", { name: "Tạo phiếu mới" });
  await openCreateBtn.click();

  const createDialog = page.getByTestId("referral-create-dialog");
  await expect(createDialog).toBeVisible();
  const taskIdInput = createDialog.getByLabel("Mã yêu cầu");
  await expect(taskIdInput).toBeFocused();

  await page.keyboard.press("Escape");
  await expect(createDialog).toBeHidden();
  await expect(openCreateBtn).toBeFocused();

  // 2. Reopen -> SEC 02 PII lock blocks submit (0 POST calls) -> valid sanitized submit via Enter + SoD hide
  await openCreateBtn.click();
  await expect(createDialog).toBeVisible();

  const summaryInput = createDialog.getByLabel("Tóm tắt câu hỏi");
  const submitCreateBtn = createDialog.getByRole("button", { name: "Tạo phiếu", exact: true });
  await taskIdInput.fill("TASK-S5-001");
  await summaryInput.fill("Khách hàng 0912345678 hỏi ngoại lệ chiết khấu B2B");

  await expect(createDialog.getByTestId("referral-create-pii-warning")).toBeVisible();
  await expect(submitCreateBtn).toBeDisabled();
  await taskIdInput.focus();
  await page.keyboard.press("Enter");
  expect(referralPostCount).toBe(0);

  await selectAstryxOption(
    page,
    createDialog.getByRole("combobox", { name: "Nhóm chính sách" }),
    "Dịch vụ & Điều phối bảo hành"
  );
  await selectAstryxOption(
    page,
    createDialog.getByRole("combobox", { name: "Người xử lý" }),
    "Quản trị tri thức (Steward)"
  );
  await summaryInput.fill("Đề nghị làm rõ thẩm quyền duyệt ngoại lệ bảo hành mở rộng B2B.");
  await expect(createDialog.getByTestId("referral-create-pii-warning")).toHaveCount(0);
  await expect(submitCreateBtn).toBeEnabled();

  const createReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && /\/api\/v1\/referral\/?$/.test(req.url())
  );
  await taskIdInput.focus();
  await page.keyboard.press("Enter");
  const createReq = await createReqPromise;
  expect(createReq.postDataJSON()).toMatchObject({
    task_id: "TASK-S5-001",
    policy_family: "service_warranty_routing",
    target_owner: "steward",
  });
  expect(referralPostCount).toBe(1);
  await expect(createDialog).toBeHidden();

  // Newly created referral (requester_id === current user) appears with inline update controls hidden per SoD
  const createdCard = page.locator("article").filter({ hasText: "TASK-S5-001" });
  await expect(createdCard).toBeVisible();
  await expect(createdCard).toContainText("REF-002");
  await expect(createdCard.getByRole("button", { name: "Cập nhật" })).toHaveCount(0);
  await expect(page.getByLabel("Phản hồi xử lý cho REF-002")).toHaveCount(0);

  // 3. Handler inline PATCH PII lock on REF-001 (0 PATCH calls), then clean PATCH -> owner_responded urgent orange badge
  const ref001Card = page.locator("article").filter({ hasText: "REF-001" });
  const ref001ResponseInput = ref001Card.getByLabel("Phản hồi xử lý cho REF-001");
  const ref001UpdateBtn = ref001Card.getByRole("button", { name: "Cập nhật" });

  await ref001ResponseInput.fill("Liên hệ khách 0912345678 để xác nhận đơn");
  await expect(page.getByTestId("referral-update-pii-warning-REF-001")).toBeVisible();
  await expect(ref001UpdateBtn).toBeDisabled();
  expect(referralPatchCount).toBe(0);

  await ref001ResponseInput.fill("Đã duyệt ngoại lệ chiết khấu B2B theo thẩm quyền nội bộ.");
  await expect(page.getByTestId("referral-update-pii-warning-REF-001")).toHaveCount(0);
  await expect(ref001UpdateBtn).toBeEnabled();

  const patchRespPromise = page.waitForResponse(
    (res) =>
      res.request().method() === "PATCH" &&
      res.url().includes("/api/v1/referral/REF-001") &&
      res.status() === 200
  );
  await ref001UpdateBtn.click();
  await patchRespPromise;
  expect(referralPatchCount).toBe(1);

  const urgentBadge = ref001Card.getByText("Chờ xác nhận đóng", { exact: true });
  await expect(urgentBadge).toBeVisible();
  const urgentMeta = await urgentBadge.evaluate((el) => {
    const badgeEl = el.parentElement;
    if (!badgeEl) return { hasIcon: false, isOrangeTone: false };
    const hasIcon = Boolean(badgeEl.querySelector("svg"));
    const color = getComputedStyle(badgeEl).color;
    const rgb = color.match(/\d+/g)?.map(Number) ?? [];
    // Orange text token (--color-text-orange) has red > green > blue
    const isOrangeTone = rgb.length >= 3 && rgb[0] > rgb[1] && rgb[1] > rgb[2];
    return { hasIcon, isOrangeTone };
  });
  expect(urgentMeta).toEqual({ hasIcon: true, isOrangeTone: true });

  // 4. Status filter "Đã đóng" syncs ?status=closed to URL and persists across reload
  const statusGroup = page.getByRole("group", { name: "Lọc phiếu theo trạng thái" });
  const closedFilterBtn = statusGroup.getByRole("button", { name: /Đã đóng/ });
  await closedFilterBtn.click();
  await expect(page).toHaveURL((url) => url.searchParams.get("status") === "closed");
  await expect(closedFilterBtn).toHaveAttribute("aria-pressed", "true");

  await page.reload();
  await expect(page).toHaveURL((url) => url.searchParams.get("status") === "closed");
  await expect(
    page
      .getByRole("group", { name: "Lọc phiếu theo trạng thái" })
      .getByRole("button", { name: /Đã đóng/ })
  ).toHaveAttribute("aria-pressed", "true");

  // 5. Feedback tab syncs ?tab=feedback, links aria-labelledby="tab-feedback", and locks KNW 01 PII submit
  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(page).toHaveURL((url) => url.searchParams.get("tab") === "feedback");
  const feedbackPanel = page.getByRole("tabpanel");
  await expect(feedbackPanel).toHaveAttribute("id", "panel-feedback");
  await expect(feedbackPanel).toHaveAttribute("aria-labelledby", "tab-feedback");

  await feedbackPanel.getByLabel("Mã yêu cầu").fill("TASK-FB-S5-001");
  await feedbackPanel
    .getByLabel("Nội dung phản hồi")
    .fill("Khách hàng 0912345678 cần bổ sung ngoại lệ bảo hành");
  await expect(feedbackPanel.getByTestId("feedback-create-pii-warning")).toBeVisible();
  await expect(feedbackPanel.getByRole("button", { name: "Gửi phản hồi" })).toBeDisabled();
  expect(feedbackPostCount).toBe(0);
});

test("Slice 6: /admin URL tab/filter sync, [S4] SoD coercion with zero ops/cost/emergency fetches, policy_owner reindex guard, and single-suffix VND KPI", async ({
  page,
}) => {
  // Override cost-meter mock with a non-zero VND estimate to verify vi-VN formatting & single VND suffix
  await page.route("**/api/v1/audit/cost-meter", async (route) => {
    await route.fulfill({
      json: {
        ...MOCK_COST_METER,
        total_estimated_cost_vnd: 1254500,
      },
    });
  });

  // 1. Administrator: URL tab persistence (?tab=cost), single-suffix VND KPI, exact 2 progressbars, and Tab 4 filter sync
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    roles: ["administrator"],
    allowed_audiences: ["reader", "administrator"],
  });
  await page.goto("/admin");

  await expect(page.getByTestId("admin-tab-ops")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("reindex-embeddings-button")).toBeVisible();

  await page.getByTestId("admin-tab-cost").click();
  await expect(page).toHaveURL((url) => url.searchParams.get("tab") === "cost");
  await expect(page.getByTestId("cost-estimated-vnd")).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL((url) => url.searchParams.get("tab") === "cost");
  await expect(page.getByTestId("admin-tab-cost")).toHaveAttribute("aria-selected", "true");

  const costPanel = page.locator("#admin-panel-cost");
  const costKpi = page.getByTestId("cost-estimated-vnd");
  await expect(costKpi).toHaveText(/^1[.,]254[.,]500 VND$/);
  await expect(costPanel).not.toContainText(/VND\s+VND/i);
  await expect(costPanel.getByRole("progressbar")).toHaveCount(2);

  await page.getByTestId("admin-tab-effort").click();
  await expect(page).toHaveURL((url) => url.searchParams.get("tab") === "effort");
  await expect(page.getByTestId("effort-kpi-grid")).toBeVisible();

  await selectAstryxOption(
    page,
    page.getByTestId("effort-pilot-arm-filter"),
    "Nhánh A (Tra cứu thủ công)"
  );
  const armFilterReq = page.waitForRequest(
    (req) =>
      req.method() === "GET" &&
      req.url().includes("/api/v1/audit/effort-logs") &&
      req.url().includes("pilot_arm=arm_a_manual")
  );
  await page.getByRole("button", { name: "Áp dụng bộ lọc" }).click();
  await armFilterReq;
  await expect(page).toHaveURL(
    (url) =>
      url.searchParams.get("tab") === "effort" &&
      url.searchParams.get("pilot_arm") === "arm_a_manual"
  );

  const reloadArmReq = page.waitForRequest(
    (req) =>
      req.method() === "GET" &&
      req.url().includes("/api/v1/audit/effort-logs") &&
      req.url().includes("pilot_arm=arm_a_manual")
  );
  await page.reload();
  await reloadArmReq;
  await expect(page).toHaveURL(
    (url) =>
      url.searchParams.get("tab") === "effort" &&
      url.searchParams.get("pilot_arm") === "arm_a_manual"
  );
  await expect(page.getByTestId("admin-tab-effort")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("effort-pilot-arm-filter")).toContainText(
    "Nhánh A (Tra cứu thủ công)"
  );

  // 2. [S4] SoD strict isolation (independent_evaluator): direct /admin?tab=ops, ?tab=cost & ?tab=emergency coercion
  const forbiddenRequests: string[] = [];
  let emergencyGetCount = 0;
  let trackingS4 = false;

  const isForbiddenForS4 = (method: string, urlStr: string): boolean => {
    const { pathname } = new URL(urlStr);
    if (
      pathname.includes("/api/v1/ops/") ||
      pathname.endsWith("/api/v1/admin/ops-summary") ||
      pathname.endsWith("/api/v1/admin/quarantine") ||
      pathname.endsWith("/api/v1/ingestion/quarantine") ||
      pathname.endsWith("/api/v1/admin/snapshot-age") ||
      pathname.endsWith("/api/v1/knowledge/snapshot-age") ||
      pathname.endsWith("/api/v1/admin/cost-meter") ||
      pathname.endsWith("/api/v1/audit/cost-meter") ||
      pathname.endsWith("/api/v1/audit/export-open/bundle") ||
      pathname.endsWith("/api/v1/admin/change-impacts") ||
      pathname.endsWith("/api/v1/admin/reindex-embeddings")
    ) {
      return true;
    }
    if (pathname.endsWith("/api/v1/admin/emergency-disable") && method !== "GET") {
      return true;
    }
    return false;
  };

  page.on("request", (req) => {
    if (!trackingS4) return;
    const urlStr = req.url();
    if (isForbiddenForS4(req.method(), urlStr)) {
      forbiddenRequests.push(`${req.method()} ${urlStr}`);
    }
    if (
      req.method() === "GET" &&
      new URL(urlStr).pathname.endsWith("/api/v1/admin/emergency-disable")
    ) {
      emergencyGetCount += 1;
    }
  });

  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "s4-independent-eval",
    email: "eval.s4@songnhat.vn",
    roles: ["independent_evaluator"],
    allowed_audiences: ["reader", "independent_evaluator"],
  });

  trackingS4 = true;
  for (const blockedTab of ["ops", "cost", "emergency"] as const) {
    emergencyGetCount = 0;
    const effortResp = page.waitForResponse(
      (res) =>
        res.request().method() === "GET" &&
        res.url().includes("/api/v1/audit/effort-logs") &&
        res.status() === 200
    );
    await page.goto(`/admin?tab=${blockedTab}`);
    await effortResp;

    await expect(page.getByTestId("admin-tab-effort")).toBeVisible();
    await expect(page.getByTestId("admin-tab-effort")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("admin-tab-ops")).toHaveCount(0);
    await expect(page.getByTestId("admin-tab-cost")).toHaveCount(0);
    await expect(page.getByTestId("admin-tab-emergency")).toHaveCount(0);
    await expect(page).toHaveURL((url) => url.searchParams.get("tab") === "effort");
    // Only AppShell's single global OPS-05 banner status check may fire per full page load; AdminEmergencyTab fires 0
    expect(emergencyGetCount).toBeLessThanOrEqual(1);
  }
  trackingS4 = false;
  expect(forbiddenRequests).toEqual([]);

  // 3. policy_owner reindex guard: sees Tab 1 Ops, strictly cannot see reindex-embeddings-button
  await seedAuthSession(page, {
    ...MOCK_USER_PROFILE,
    user_id: "p2-policy-owner",
    email: "policy.owner@songnhat.vn",
    roles: ["policy_owner"],
    allowed_audiences: ["reader", "policy_owner"],
  });
  await page.goto("/admin");
  await expect(page.getByTestId("admin-tab-ops")).toBeVisible();
  await expect(page.getByTestId("admin-tab-ops")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("snapshot-age-card")).toBeVisible();
  await expect(page.getByTestId("vector-coverage-value")).toBeVisible();
  await expect(page.getByTestId("reindex-embeddings-button")).toHaveCount(0);
});

test("Slice 6: /admin/users zero-CLS aria-busy search with URL sync, Enter dialog submit, self-lockout disable, and privacy_security_owner read-only", async ({
  page,
}) => {
  const usersState = [
    {
      user_id: "p5-anh-khoa",
      email: "anh.khoa@songnhat.vn",
      full_name: "Ngô Anh Khoa",
      company: "SN",
      branch: "HCM",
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

  let markStaleStarted!: () => void;
  const staleSearchStarted = new Promise<void>((resolve) => {
    markStaleStarted = resolve;
  });
  let releaseStaleSearch!: () => void;
  const staleSearchGate = new Promise<void>((resolve) => {
    releaseStaleSearch = resolve;
  });

  let markLatestStarted!: () => void;
  const latestSearchStarted = new Promise<void>((resolve) => {
    markLatestStarted = resolve;
  });
  let releaseLatestSearch!: () => void;
  const latestSearchGate = new Promise<void>((resolve) => {
    releaseLatestSearch = resolve;
  });

  let staleHandled = false;
  let latestDeferredOnce = false;
  let staleSearchAborted = false;

  page.on("requestfailed", (req) => {
    if (req.url().includes("/api/v1/identity/users") && req.url().includes("search=stale-query")) {
      staleSearchAborted = true;
    }
  });

  await page.route("**/api/v1/identity/users**", async (route) => {
    const req = route.request();
    const method = req.method();
    const url = new URL(req.url());
    const path = url.pathname;

    if (method === "GET" && path.endsWith("/api/v1/identity/users")) {
      const search = (url.searchParams.get("search") ?? "").trim().toLowerCase();

      if (search === "stale-query" && !staleHandled) {
        staleHandled = true;
        markStaleStarted();
        await staleSearchGate;
        try {
          await route.fulfill({
            json: {
              items: [
                {
                  user_id: "stale-user-01",
                  email: "stale@songnhat.vn",
                  full_name: "Ngô Stale Cũ",
                  company: "SN",
                  branch: "HN",
                  department: "ops",
                  is_active: true,
                  roles: ["reader"],
                  allowed_audiences: ["reader"],
                },
              ],
              total: 1,
              active_count: usersState.filter((u) => u.is_active).length,
              max_named_users: 20,
            },
          });
        } catch {
          // Request already aborted by AbortSignal superseding
        }
        return;
      }

      if (search === "tra.my" && !latestDeferredOnce) {
        latestDeferredOnce = true;
        markLatestStarted();
        await latestSearchGate;
      }

      const filtered = search
        ? usersState.filter(
            (u) =>
              u.user_id.toLowerCase().includes(search) ||
              u.email.toLowerCase().includes(search) ||
              u.full_name.toLowerCase().includes(search)
          )
        : usersState;

      return route.fulfill({
        json: {
          items: filtered,
          total: filtered.length,
          active_count: usersState.filter((u) => u.is_active).length,
          max_named_users: 20,
        },
      });
    }

    if (method === "POST" && path.endsWith("/api/v1/identity/users")) {
      const body = req.postDataJSON() as (typeof usersState)[number];
      const created = { ...body, is_active: true };
      usersState.push(created);
      return route.fulfill({ status: 201, json: created });
    }

    return route.fallback();
  });

  try {
    await seedAuthSession(page, {
      ...MOCK_USER_PROFILE,
      user_id: "p5-anh-khoa",
      roles: ["administrator"],
      allowed_audiences: ["reader", "administrator"],
    });
    await page.goto("/admin/users");

    const usersTable = page.getByTestId("iam-users-table");
    const searchInput = page.getByRole("textbox", { name: "Tìm kiếm tài khoản" });
    await expect(usersTable).toBeVisible();
    await expect(usersTable).not.toHaveAttribute("aria-busy", "true");
    await expect(usersTable).toContainText("Phạm Trà My");

    // 1. Deferred search keeps iam-users-table mounted (zero-CLS, zero skeleton) with aria-busy="true"
    await searchInput.fill("stale-query");
    await staleSearchStarted;

    await expect(usersTable).toHaveCount(1);
    await expect(usersTable).toBeVisible();
    await expect(usersTable).toHaveAttribute("aria-busy", "true");
    await expect(page.getByText("Đang tải danh bạ tài khoản IAM")).toHaveCount(0);

    // 2. Superseding search aborts in-flight stale request via AbortSignal while table remains mounted
    await searchInput.fill("tra.my");
    await expect.poll(() => staleSearchAborted).toBe(true);
    releaseStaleSearch();

    await latestSearchStarted;
    await expect(usersTable).toHaveCount(1);
    await expect(usersTable).toBeVisible();
    await expect(usersTable).toHaveAttribute("aria-busy", "true");

    releaseLatestSearch();
    await expect(usersTable).not.toHaveAttribute("aria-busy", "true");
    await expect(usersTable).toContainText("Phạm Trà My");
    await expect(usersTable).not.toContainText("Ngô Stale Cũ");
    await expect(usersTable).not.toContainText("p5-anh-khoa");
    await expect(page).toHaveURL((url) => url.searchParams.get("q") === "tra.my");

    // Reload preserves ?q=tra.my in URL and search input
    await page.reload();
    await expect(page).toHaveURL((url) => url.searchParams.get("q") === "tra.my");
    await expect(page.getByRole("textbox", { name: "Tìm kiếm tài khoản" })).toHaveValue("tra.my");
    await expect(usersTable).toBeVisible();
    await expect(usersTable).toContainText("Phạm Trà My");

    // Clear search so all users return for self-lockout & create checks
    await page.getByRole("textbox", { name: "Tìm kiếm tài khoản" }).fill("");
    await expect(page).toHaveURL((url) => !url.searchParams.has("q"));
    await expect(page.getByTestId("user-row-p5-anh-khoa")).toBeVisible();

    // 3. IamUserDialogs: autofocus first editable input, SEC 01 zero passwords, Esc focus return, and Enter submit
    const createUserBtn = page.getByTestId("create-user-button");
    await createUserBtn.click();

    const createDialog = page.getByRole("dialog", { name: "Tạo tài khoản IAM mới" });
    await expect(createDialog).toBeVisible();
    await expect(createDialog.locator('input[type="password"]')).toHaveCount(0);
    const userIdInput = createDialog.getByLabel(/Mã tài khoản/);
    await expect(userIdInput).toBeFocused();

    await page.keyboard.press("Escape");
    await expect(createDialog).toBeHidden();
    await expect(createUserBtn).toBeFocused();

    // Reopen, fill valid passwordless fields, focus "Họ và tên", press Enter -> POST /api/v1/identity/users
    await createUserBtn.click();
    await expect(createDialog).toBeVisible();
    await userIdInput.fill("sales-s6-enter");
    await createDialog.getByLabel(/Email doanh nghiệp/).fill("sales.s6@songnhat.vn");
    const fullNameInput = createDialog.getByLabel(/Họ và tên/);
    await fullNameInput.fill("Lê Nhấn Enter");

    const createPostReq = page.waitForRequest(
      (req) =>
        req.method() === "POST" && new URL(req.url()).pathname.endsWith("/api/v1/identity/users")
    );
    await fullNameInput.focus();
    await page.keyboard.press("Enter");
    const postReq = await createPostReq;
    expect(postReq.postDataJSON()).toMatchObject({
      user_id: "sales-s6-enter",
      email: "sales.s6@songnhat.vn",
      full_name: "Lê Nhấn Enter",
      roles: ["reader"],
    });
    await expect(createDialog).toBeHidden();
    await expect(page.getByTestId("user-row-sales-s6-enter")).toBeVisible();

    // 4. Self-lockout protection: logged-in administrator row has "Vô hiệu hóa" disabled, other active user enabled
    await expect(
      page.getByTestId("user-row-p5-anh-khoa").getByRole("button", { name: "Vô hiệu hóa" })
    ).toBeDisabled();
    await expect(
      page.getByTestId("user-row-p4-tra-my").getByRole("button", { name: "Vô hiệu hóa" })
    ).toBeEnabled();

    // 5. privacy_security_owner read-only governance mode
    await seedAuthSession(page, {
      ...MOCK_USER_PROFILE,
      user_id: "p5-privacy-only",
      email: "privacy.owner@songnhat.vn",
      roles: ["privacy_security_owner"],
      allowed_audiences: ["reader", "privacy_security_owner"],
    });
    await page.goto("/admin/users");
    await expect(usersTable).toBeVisible();
    await expect(
      page.getByText("Chế độ giám sát chỉ đọc (privacy_security_owner)")
    ).toBeVisible();
    await expect(page.getByTestId("create-user-button")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Sửa" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Phân quyền" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Vô hiệu hóa" })).toHaveCount(0);
  } finally {
    releaseStaleSearch();
    releaseLatestSearch();
  }
});

test("Spec 032 (CKPA-154): /admin quick-select policy dropdowns, allowed_next_statuses filter, terminal withdrawn guard, manual fallback, and /referrals distinct-user copy", async ({
  page,
}) => {
  await seedAuthSession(page, MOCK_USER_PROFILE);

  const policiesReqPromise = page.waitForRequest(
    (req) => req.method() === "GET" && new URL(req.url()).pathname.endsWith("/api/v1/admin/policies")
  );
  await page.goto("/admin");
  await policiesReqPromise;

  // 1. Quick-select draft policy syncs TextInput, renders metadata, and filters target statuses.
  const lifecycleSelector = page.getByRole("button", {
    name: /^Chọn nhanh phiên bản vòng đời/,
  });
  const lifecycleInput = page.getByLabel("Mã phiên bản chuyển trạng thái");
  const targetStatusSelector = page.getByRole("combobox", { name: "Trạng thái đích" });

  await selectAstryxOption(page, lifecycleSelector, /PV-DRAFT-01/);
  await expect(lifecycleInput).toHaveValue("PV-DRAFT-01");
  const lifecycleMeta = page.getByTestId("lifecycle-policy-meta");
  await expect(lifecycleMeta).toBeVisible();
  await expect(lifecycleMeta).toContainText("Dự thảo chính sách chiết khấu thanh toán sớm");
  await expect(lifecycleMeta).toContainText("2 đoạn · 1 CF");
  await expect(page.getByTestId("lifecycle-terminal-note")).toHaveCount(0);

  // Target status auto-adjusts to first allowed_next_status and exposes only allowed transitions.
  await expect(targetStatusSelector).toContainText("Chủ sở hữu đã rà soát (owner_reviewed)");
  await targetStatusSelector.click();
  await expect(
    page.getByRole("option", { name: "Chủ sở hữu đã rà soát (owner_reviewed)", exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("option", { name: "Đã thu hồi (withdrawn)", exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("option", { name: "Đang hiệu lực (effective)", exact: true })
  ).toHaveCount(0);
  await expect(
    page.getByRole("option", { name: "Đã phê duyệt (approved)", exact: true })
  ).toHaveCount(0);
  await page.keyboard.press("Escape");

  // 2. Selecting terminal withdrawn policy displays terminal guard note.
  await selectAstryxOption(page, lifecycleSelector, /PV-WD-01/);
  await expect(lifecycleInput).toHaveValue("PV-WD-01");
  await expect(page.getByTestId("lifecycle-terminal-note")).toBeVisible();
  await expect(page.getByTestId("lifecycle-terminal-note")).toContainText("trạng thái cuối");
  await expect(page.getByTestId("lifecycle-terminal-note")).toContainText(
    "không còn bước chuyển trạng thái hợp lệ"
  );

  // 3. Withdraw quick-select excludes withdrawn PV-WD-01 and syncs selectable PV-EFF-01.
  const withdrawSelector = page.getByRole("button", {
    name: /^Chọn nhanh phiên bản cần thu hồi/,
  });
  const withdrawInput = page.getByLabel("Mã phiên bản chính sách");
  await withdrawSelector.click();
  await expect(page.getByRole("option", { name: /PV-WD-01/ })).toHaveCount(0);
  await page.getByRole("option", { name: /PV-EFF-01/ }).click();
  await expect(withdrawInput).toHaveValue("PV-EFF-01");
  const withdrawMeta = page.getByTestId("withdraw-policy-meta");
  await expect(withdrawMeta).toBeVisible();
  await expect(withdrawMeta).toContainText("Chính sách Quản lý Thông tin Khách hàng CRM");
  await expect(withdrawMeta).toContainText("10 đoạn · 9 CF");

  // 4. Manual unlisted ID fallback clears matched metadata and restores all 7 lifecycle options.
  await lifecycleInput.fill("PV-MANUAL-UNLISTED-99");
  await expect(lifecycleInput).toHaveValue("PV-MANUAL-UNLISTED-99");
  await expect(page.getByTestId("lifecycle-policy-meta")).toHaveCount(0);
  await targetStatusSelector.click();
  await expect(
    page.getByRole("option", { name: "Đang hiệu lực (effective)", exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("option", { name: "Đã lên lịch (scheduled)", exact: true })
  ).toBeVisible();
  await page.keyboard.press("Escape");

  await withdrawInput.fill("PV-MANUAL-WD-99");
  await expect(withdrawInput).toHaveValue("PV-MANUAL-WD-99");
  await expect(page.getByTestId("withdraw-policy-meta")).toHaveCount(0);

  // 5. /referrals unanswered topics copy reflects distinct users (k >= 5), not raw submissions.
  await page.goto("/referrals");
  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(
    page.getByRole("heading", {
      name: "Chủ đề chưa trả lời (từ 5 người dùng khác nhau trở lên)",
    })
  ).toBeVisible();
  await expect(
    page.getByText("ít nhất 5 người dùng khác nhau phản hồi", { exact: false })
  ).toBeVisible();
  await expect(page.getByText("6 người dùng", { exact: true })).toBeVisible();
  await expect(page.getByText("6 lượt", { exact: true })).toHaveCount(0);

  // Empty-state copy when no topic clears k >= 5 distinct users.
  await page.route("**/api/v1/feedback/unanswered-topics", async (route) => {
    await route.fulfill({ json: [] });
  });
  await page.reload();
  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(
    page.getByRole("heading", { name: "Chưa có chủ đề đạt ngưỡng hiển thị ẩn danh" })
  ).toBeVisible();
  await expect(page.getByText(/k ≥ 5.*người dùng khác nhau/).first()).toBeVisible();
});

test("CKPA-239: EvidenceDrawer fail-closed blocks passages missing DAT 08 attachments or quarantined", async ({
  page,
}) => {
  await seedAuthSession(page);

  let mockedPassage: PassageSummary = {
    ...MOCK_PASSAGE,
    has_essential_attachments: false,
  };
  await page.route("**/api/v1/knowledge/passages/PSG-001*", async (route) => {
    return route.fulfill({ json: mockedPassage });
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("button", { name: "Tra cứu chính sách" }).click();

  // 1. Missing essential attachments (DAT 08) must block verbatim content and show error alert banner.
  await page.getByTestId("open-evidence-drawer").click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).not.toContainText(MOCK_PASSAGE.content);
  await expect(drawer.getByRole("alert")).toBeVisible();
  await expect(drawer.getByRole("alert")).toContainText(/DAT 08|phụ lục bắt buộc/i);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  // 2. Quarantined passage must also block verbatim content and show quarantine fail-closed alert.
  mockedPassage = {
    ...MOCK_PASSAGE,
    status: "quarantined",
    has_essential_attachments: true,
  };
  await page.getByTestId("open-evidence-drawer").click();
  await expect(drawer).toBeVisible();
  await expect(drawer).not.toContainText(MOCK_PASSAGE.content);
  await expect(drawer.getByRole("alert")).toBeVisible();
  await expect(drawer.getByRole("alert")).toContainText(/quarantined|cách ly/i);
});

test("Admin Ops tab disables transition button and shows terminal lifecycle notice for withdrawn policy version", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/admin");

  await expect(page.getByTestId("admin-tab-ops")).toHaveAttribute("aria-selected", "true");

  const versionInput = page.getByLabel("Mã phiên bản chuyển trạng thái");
  await versionInput.fill("PV-WD-01");

  const terminalNote = page.getByTestId("lifecycle-terminal-note");
  await expect(terminalNote).toBeVisible();
  await expect(terminalNote).toContainText("Phiên bản đang ở trạng thái cuối");
  await expect(terminalNote).toContainText("không còn bước chuyển trạng thái hợp lệ");

  await expect(page.getByRole("button", { name: "Chuyển trạng thái" })).toBeDisabled();
  await expect(page.getByRole("combobox", { name: "Trạng thái đích" })).toBeDisabled();
});
