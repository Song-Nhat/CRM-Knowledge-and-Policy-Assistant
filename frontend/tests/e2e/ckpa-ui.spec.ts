import { expect, test, type Page } from "@playwright/test";

import type {
  AdminOpsSummary,
  AnswerPackage,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  DocumentLineageResponse,
  EmergencyDisableState,
  FeedbackCandidateItem,
  LifecycleTransitionResponse,
  PassageSummary,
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
  has_essential_attachments: false,
  effective_from: "2026-01-01",
  effective_to: null,
  supersedes: null,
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
      field_type: "threshold",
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
  internal_use_warning: "Hướng dẫn nội bộ — kiểm tra nguồn hiện hành và thẩm quyền trước khi thực thi.",
  o1_enabled: false,
  o1_record: null,
  snapshot_age_hours: 2,
  llm_calls_used: 1,
};

const MOCK_REFERRALS: ReferralItem[] = [
  {
    id: "REF-001",
    task_id: "TASK-001",
    answer_package_id: "ANS-001",
    requester_id: "sales-01",
    target_owner: "Giám đốc Kinh doanh",
    policy_family: "commercial_quoting_approval",
    question_summary: "Xin ngoại lệ chiết khấu 18% cho hợp đồng B2B năm 2026.",
    status: "referred",
    owner_response: null,
    resolution_note: null,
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
  pilot_max_named_users: 50,
  pilot_max_concurrent_sessions: 10,
  corpus_max_documents: 30,
  corpus_max_passages: 2000,
  corpus_max_critical_fields: 500,
};

const MOCK_USER_PROFILE = {
  user_id: "p5-anh-khoa",
  email: "anh.khoa@songnhat.vn",
  roles: ["administrator", "policy_owner"],
  company: "SongNhat",
  branch: "HCM",
  allowed_audiences: ["sales", "steward", "administrator"],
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

async function seedAuthSession(page: Page) {
  await page.addInitScript((profile) => {
    window.sessionStorage.setItem("ckpa_access_token", "mock-jwt-token-for-e2e-tests");
    window.sessionStorage.setItem("ckpa_user_profile", JSON.stringify(profile));
  }, MOCK_USER_PROFILE);
}

async function setupApiMocks(page: Page) {
  let referralsState: ReferralItem[] = MOCK_REFERRALS.map((item) => ({ ...item }));
  let emergencyState: EmergencyDisableState = {
    disabled: false,
    reason: null,
    fallback_mode: "normal",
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
    if (method === "GET" && path.includes("/api/v1/knowledge/passages/")) {
      return route.fulfill({ json: MOCK_PASSAGE });
    }
    if (method === "GET" && path.includes("/api/v1/knowledge/documents/") && path.endsWith("/lineage")) {
      return route.fulfill({ json: MOCK_LINEAGE });
    }
    if (method === "GET" && path.endsWith("/api/v1/knowledge/snapshot-age")) {
      return route.fulfill({ json: MOCK_SNAPSHOT_AGE });
    }
    if (method === "GET" && path.endsWith("/api/v1/referral")) {
      return route.fulfill({ json: referralsState });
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
              resolution_note: body.resolution_note ?? item.resolution_note,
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
    if (method === "GET" && path.endsWith("/api/v1/admin/ops-summary")) {
      return route.fulfill({ json: MOCK_ADMIN_SUMMARY });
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

    return route.fulfill({ status: 404, json: { detail: `Unmocked ${method} ${path}` } });
  });
}

test.beforeEach(async ({ page }) => {
  await setupApiMocks(page);
});

test("Login page exchanges SSO assertion and redirects to Chat workspace", async ({ page }) => {
  await page.goto("/login");

  await expect(page.getByRole("heading", { name: "Đăng nhập SongNhat CKPA" })).toBeVisible();
  await page.getByLabel("Mã xác thực SSO / OIDC").fill("sso:songnhat:g1:p5-anh-khoa");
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

  await expect(page.locator('a[href="/chat"].ckpa-card')).toBeVisible();
  await expect(page.locator('a[href="/evidence"].ckpa-card')).toBeVisible();
  await expect(page.locator('a[href="/referrals"].ckpa-card')).toBeVisible();
  await expect(page.locator('a[href="/admin"].ckpa-card')).toBeVisible();
});

test("Chat workspace tests 6-dim scope selects, PII warning, Answer Package, and EvidenceDrawer", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/chat");

  // 1. 6-dim <select> dropdowns inside .ckpa-scope-grid
  const scopeGrid = page.locator(".ckpa-scope-grid");
  await expect(scopeGrid.locator("select")).toHaveCount(6);
  const branchSelect = scopeGrid.getByLabel("Chi nhánh");
  const customerSelect = scopeGrid.getByLabel("Nhóm KH");
  await branchSelect.selectOption("HCM");
  await customerSelect.selectOption("B2B");
  await expect(branchSelect).toHaveValue("HCM");
  await expect(customerSelect).toHaveValue("B2B");

  // 2. Client PII warning triggers on phone/email input
  const questionInput = page.getByPlaceholder("Ví dụ: Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?");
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

  // 4. Open EvidenceDrawer with mocked GET /api/v1/knowledge/passages/...
  await page.getByTestId("open-evidence-drawer").click();
  const drawer = page.locator(".ckpa-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText(MOCK_PASSAGE.content);
});

test("Referrals page updates referral status via PATCH and switches to Feedback Candidates tab", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/referrals");

  await expect(page.getByText("REF-001")).toBeVisible();
  await expect(page.getByText(MOCK_REFERRALS[0].question_summary)).toBeVisible();

  await page.getByLabel("Phản hồi xử lý cho REF-001").fill("Đã duyệt ngoại lệ chiết khấu 18%");
  await page.getByRole("button", { name: "Cập nhật" }).click();
  await expect(page.getByRole("status")).toContainText("Đã cập nhật trạng thái phiếu REF-001.");
  await expect(page.getByText("Phản hồi xử lý: Đã duyệt ngoại lệ chiết khấu 18%")).toBeVisible();

  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  await expect(page.getByText("FBC-001")).toBeVisible();
  await expect(page.getByText(MOCK_FEEDBACK_CANDIDATES[0].comment)).toBeVisible();
  await expect(page.getByText("Chiết khấu thanh toán sớm", { exact: true })).toBeVisible();
});

test("Admin page aligns CSV full_snapshot contract and exercises WP05 governance panels", async ({
  page,
}) => {
  await seedAuthSession(page);
  await page.goto("/admin");

  await page.getByRole("button", { name: "Tải định mức" }).click();
  await expect(page.getByText("120 / 500")).toBeVisible();
  await expect(page.getByText("85 / 1000")).toBeVisible();

  await page.getByRole("button", { name: "Tải cấu hình vận hành" }).click();
  await expect(page.getByRole("main").getByText("Asia/Ho_Chi_Minh")).toBeVisible();
  await expect(page.getByText("30 tài liệu · 2000 đoạn")).toBeVisible();

  // Verify CSV import defaults to full_snapshot and Manifest CSV label
  await expect(page.getByLabel("Chế độ nhập dữ liệu")).toHaveValue("full_snapshot");
  await expect(page.getByText("Tệp đối chiếu nguồn (Manifest CSV)")).toBeVisible();

  // 1. Lifecycle transition panel
  await page.getByLabel("Mã phiên bản chuyển trạng thái").fill("PVER-001");
  await page.getByLabel("Trạng thái đích").selectOption("approved");
  await page.getByLabel("Lý do chuyển trạng thái").fill("Phê duyệt chính sách mới");
  await page.getByRole("button", { name: "Chuyển trạng thái" }).click();
  await expect(page.getByRole("status")).toContainText(
    "Đã chuyển phiên bản PVER-001 từ draft sang approved."
  );

  // 2. Emergency disable panel
  await expect(page.getByText("Đang hoạt động")).toBeVisible();
  await page.getByLabel("Lý do tạm khóa khẩn cấp").fill("Bảo trì khẩn cấp hệ thống");
  await page.getByRole("button", { name: "Bật tạm khóa" }).click();
  await expect(page.getByText("Đang tạm khóa")).toBeVisible();
  await expect(page.getByRole("button", { name: "Tắt tạm khóa" })).toBeVisible();

  // 3. Change impacts panel
  await page.getByRole("button", { name: "Tải báo cáo tác động" }).click();
  await expect(page.getByText("lifecycle_effective")).toBeVisible();
  await expect(page.getByText("Phát hành chính sách chiết khấu B2B năm 2026")).toBeVisible();

  // 4. Instant withdrawal panel
  await page.getByLabel("Mã phiên bản chính sách").fill("PVER-001");
  await page.getByLabel("Lý do thu hồi bắt buộc").fill("Cập nhật biểu phí mới");
  await page.getByRole("button", { name: /Thu hồi ngay/ }).click();

  await expect(page.getByRole("status")).toContainText(
    "Đã thu hồi ngay phiên bản PVER-001 (đánh dấu hết hiệu lực 3 câu trả lời liên quan)."
  );
});
