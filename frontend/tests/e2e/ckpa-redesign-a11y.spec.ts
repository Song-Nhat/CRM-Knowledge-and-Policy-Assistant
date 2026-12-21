import { expect, test, type Page } from "@playwright/test";

import type {
  AuthorityEntryResponse,
  EvaluationCaseResultResponse,
  EvaluationRunResponse,
  FeedbackCandidateItem,
  ReferralItem,
} from "../../src/types/answer";

const ADMIN_PROFILE = {
  user_id: "p5-anh-khoa",
  email: "anh.khoa@songnhat.vn",
  roles: ["administrator", "privacy_security_owner"],
  company: "SongNhat",
  branch: "HCM",
  allowed_audiences: ["reader", "administrator", "privacy_security_owner"],
};

const EVALUATOR_PROFILE = {
  user_id: "s4-quy-hai",
  email: "quy.hai@songnhat.vn",
  roles: ["independent_evaluator"],
  company: "SongNhat",
  branch: "all",
  allowed_audiences: ["reader", "independent_evaluator"],
};

const READER_PROFILE = {
  user_id: "p4-tra-my",
  email: "tra.my@songnhat.vn",
  roles: ["reader"],
  company: "SongNhat",
  branch: "HCM",
  allowed_audiences: ["reader", "sales"],
};

const MOCK_AUTHORITY_MATRIX: AuthorityEntryResponse[] = [
  {
    id: "AUTH-001",
    policy_family: "commercial_quoting_approval",
    authority_tier: "policy",
    owner_role: "policy_owner",
    owner_name: "Giám đốc Kinh doanh",
    backup_owner: "Phó Giám đốc Kinh doanh",
    escalation_sla_hours: 24,
  },
];

const MOCK_EVAL_RUN_DEV: EvaluationRunResponse = {
  id: "EVAL-DEV-001",
  partition: "dev_60",
  release_gate: "G2",
  total_cases: 60,
  critical_control_errors: 0,
  applicability_rate: 0.967,
  grounding_rate: 0.983,
  completeness_rate: 0.933,
  recall_at_5: 0.95,
  usefulness_rate: 0.883,
  fabrication_on_unanswerable_rate: 0.0,
  passed_thresholds: true,
  failed_criteria: [],
};

const MOCK_EVAL_RUN_SEALED: EvaluationRunResponse = {
  ...MOCK_EVAL_RUN_DEV,
  id: "EVAL-SEALED-001",
  partition: "sealed_100",
  release_gate: "G3",
  total_cases: 100,
};

const MOCK_EVAL_CASES: EvaluationCaseResultResponse[] = [
  {
    id: 1,
    run_id: "EVAL-DEV-001",
    case_id: "CASE-B2B-001",
    partition: "dev_60",
    category: "discount_approval",
    is_answerable: true,
    passed: true,
    critical_error: false,
    detail: "OK_GROUNDED",
  },
];

async function seedAuth(page: Page, profile: typeof ADMIN_PROFILE) {
  await page.addInitScript((userProfile) => {
    window.sessionStorage.setItem("ckpa_access_token", "mock-jwt-token-redesign-e2e");
    window.sessionStorage.setItem("ckpa_user_profile", JSON.stringify(userProfile));
  }, profile);
}

async function setupBaseMocks(page: Page, profile: typeof ADMIN_PROFILE) {
  let referrals: ReferralItem[] = [
    {
      id: "REF-101",
      task_id: "TASK-101",
      answer_package_id: "ANS-101",
      requester_id: "sales-01",
      owner_role: "policy_owner",
      target_owner: "Giám đốc Kinh doanh",
      policy_family: "commercial_quoting_approval",
      question_summary: "Xin ngoại lệ chiết khấu 18% cho hợp đồng B2B.",
      hold_reason: "HOLD_ANS07",
      minimal_context: { governing_date: "2026-12-08", scope: "company:SN;branch:HCM" },
      status: "referred",
      owner_response: null,
      owner_responded_at: null,
      responded_by: null,
      resolution_note: null,
      closed_at: null,
      closed_by: null,
      created_at: "2026-12-08T08:00:00+07:00",
    },
  ];

  const feedbackCandidates: FeedbackCandidateItem[] = [
    {
      id: "FBC-101",
      task_id: "TASK-101",
      answer_package_id: "ANS-101",
      reporter_id: "sales-02",
      reason: "missing_exception",
      unanswered_topic: "Thanh toán trước hạn",
      comment: "Thiếu quy định chiết khấu thanh toán trước hạn.",
      candidate_status: "feedback_candidate",
      auto_applied: false,
      created_at: "2026-12-08T08:15:00+07:00",
    },
  ];

  await page.route("**/health/ready", (route) =>
    route.fulfill({
      json: { status: "ready", onnx_prewarm: "ready", dependencies: { postgres: "ok", redis: "ok" } },
    })
  );
  await page.route("**/ready", (route) =>
    route.fulfill({
      json: { status: "ready", onnx_prewarm: "ready", dependencies: { postgres: "ok", redis: "ok" } },
    })
  );
  await page.route("**/health", (route) =>
    route.fulfill({
      json: {
        status: "ok",
        version: "1.0.0",
        mounted_modules: 12,
        streaming_enabled: false,
        timezone: "Asia/Ho_Chi_Minh",
      },
    })
  );

  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    const path = url.pathname;

    if (method === "GET" && path.endsWith("/api/v1/identity/me")) {
      return route.fulfill({ json: profile });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/emergency-disable")) {
      return route.fulfill({
        json: {
          disabled: false,
          reason: null,
          fallback_mode: "normal",
          actor_id: null,
          updated_at_vn: null,
          source: "redis",
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/knowledge/snapshot-age")) {
      return route.fulfill({
        json: {
          last_successful_import_at: "2026-12-08T04:00:00+07:00",
          snapshot_age_hours: 2,
          snapshot_age_seconds: 7200,
          staleness_threshold_hours: 25,
          is_stale: false,
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/selection/scope-options")) {
      return route.fulfill({ json: { dimensions: [], source: "corpus_db" } });
    }
    if (method === "GET" && path.endsWith("/api/v1/policy/authority-matrix")) {
      return route.fulfill({ json: MOCK_AUTHORITY_MATRIX });
    }
    if (method === "GET" && path.endsWith("/api/v1/referral")) {
      const statusParam = url.searchParams.get("status");
      const taskIdParam = url.searchParams.get("task_id");
      return route.fulfill({
        json: referrals.filter(
          (item) =>
            (!statusParam || item.status === statusParam) &&
            (!taskIdParam || item.task_id === taskIdParam)
        ),
      });
    }
    if (method === "GET" && /\/api\/v1\/referral\/[^/]+$/.test(path)) {
      const id = decodeURIComponent(path.split("/").pop() ?? "");
      const found = referrals.find((item) => item.id === id) ?? referrals[0];
      return route.fulfill({ json: found });
    }
    if (method === "POST" && path.endsWith("/api/v1/referral/annex-b")) {
      const body = (route.request().postDataJSON() ?? {}) as {
        case_id?: string;
        task_id?: string;
        question?: string;
      };
      const created: ReferralItem = {
        id: "REF-ANXB-201",
        task_id: body.task_id ?? "TASK-ANXB-001",
        answer_package_id: null,
        requester_id: profile.user_id,
        owner_role: "policy_owner",
        target_owner: "Giám đốc Kinh doanh",
        policy_family: "commercial_quoting_approval",
        question_summary: body.question ?? "Ngoại lệ thương mại Annex B",
        hold_reason: "HOLD_ANS07",
        minimal_context: { case_id: body.case_id ?? "SC-02" },
        status: "referred",
        owner_response: null,
        owner_responded_at: null,
        responded_by: null,
        resolution_note: null,
        closed_at: null,
        closed_by: null,
        created_at: "2026-12-08T09:10:00+07:00",
      };
      referrals = [created, ...referrals];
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
    if (method === "GET" && path.endsWith("/api/v1/feedback/candidates")) {
      return route.fulfill({ json: feedbackCandidates });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/unanswered-topics")) {
      return route.fulfill({ json: [{ topic: "Thanh toán trước hạn", count: 6 }] });
    }
    if (method === "GET" && path.endsWith("/api/v1/feedback/curation-export")) {
      return route.fulfill({
        json: {
          exported_at: "2026-12-08T09:30:00+07:00",
          pii_redacted: true,
          auto_applied: false,
          total_candidates: feedbackCandidates.length,
          candidates: feedbackCandidates,
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/evaluation/runs")) {
      const partition = url.searchParams.get("partition") ?? "dev_60";
      if (partition === "sealed_100" && !profile.roles.includes("independent_evaluator")) {
        return route.fulfill({
          status: 403,
          json: {
            error_code: "CHINESE_WALL_VIOLATION",
            detail: "sealed_100 is restricted to independent_evaluator (S4).",
          },
        });
      }
      return route.fulfill({
        json: partition === "sealed_100" ? [MOCK_EVAL_RUN_SEALED] : [MOCK_EVAL_RUN_DEV],
      });
    }
    if (method === "GET" && /\/api\/v1\/evaluation\/runs\/[^/]+\/cases$/.test(path)) {
      if (path.includes("EVAL-SEALED") && !profile.roles.includes("independent_evaluator")) {
        return route.fulfill({
          status: 403,
          json: {
            error_code: "CHINESE_WALL_VIOLATION",
            detail: "sealed_100 cases restricted to S4.",
          },
        });
      }
      return route.fulfill({ json: MOCK_EVAL_CASES });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/effort-logs/export.csv")) {
      return route.fulfill({
        status: 200,
        contentType: "text/csv; charset=utf-8",
        headers: { "Content-Disposition": 'attachment; filename="ckpa-pilot-effort-logs.csv"' },
        body: "\uFEFFid,task_id\nEFF-001,TASK-001\n",
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/identity/users")) {
      return route.fulfill({
        json: { items: [], total: 0, active_count: 0, max_named_users: 20 },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/ops-summary")) {
      return route.fulfill({
        json: {
          timezone: "Asia/Ho_Chi_Minh",
          answer_streaming_enabled: false,
          snapshot_staleness_threshold_hours: 25,
          cache_withdrawal_max_seconds: 300,
          pilot_max_named_users: 20,
          pilot_max_concurrent_sessions: 5,
          corpus_max_documents: 30,
          corpus_max_passages: 300,
          corpus_max_critical_fields: 50,
        },
      });
    }
    if (method === "GET" && path.endsWith("/api/v1/admin/change-impacts")) {
      return route.fulfill({ json: [] });
    }
    if (method === "GET" && path.endsWith("/api/v1/audit/effort-logs")) {
      return route.fulfill({
        json: {
          timezone: "Asia/Ho_Chi_Minh",
          summary: {
            distinct_tasks: 0,
            total_logs: 0,
            avg_total_seconds: 0,
            resolved_count: 0,
            resolved_rate: 0,
            lost_effort_count: 0,
            total_lost_seconds: 0,
            by_outcome: {
              resolved: 0,
              needs_referral: 0,
              manual_lookup_needed: 0,
              unused_or_abandoned: 0,
            },
          },
          items: [],
        },
      });
    }

    return route.fulfill({ status: 404, json: { detail: `Unmocked ${method} ${path}` } });
  });
}

test("Referrals: Annex B create dialog, ReferralDetailDrawer (?id=), and Feedback curation-export", async ({
  page,
}) => {
  await seedAuth(page, ADMIN_PROFILE);
  await setupBaseMocks(page, ADMIN_PROFILE);

  await page.goto("/referrals");
  await expect(page.getByText("REF-101", { exact: true })).toBeVisible();

  // 1. Open ReferralCreateDialog -> switch to Annex B -> submit SC-02 escalation
  await page.getByRole("button", { name: "Tạo phiếu mới" }).click();
  const dialog = page.getByTestId("referral-create-dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByText("Leo thang Annex B (SC-01..09)").click();
  await expect(dialog).toContainText("SC-02");
  await dialog.getByLabel(/Mã yêu cầu/).fill("TASK-ANXB-201");
  await dialog
    .getByLabel(/Nội dung câu hỏi \/ tình huống leo thang/)
    .fill("Xin ngoại lệ chiết khấu thương mại 22% cho khách B2B theo Phụ lục B.");

  const annexReqPromise = page.waitForRequest(
    (req) => req.method() === "POST" && req.url().includes("/api/v1/referral/annex-b")
  );
  await dialog.getByRole("button", { name: /Gửi|Tạo/ }).last().click();
  const annexReq = await annexReqPromise;
  expect(annexReq.postDataJSON()).toMatchObject({
    case_id: "SC-02",
    task_id: "TASK-ANXB-201",
  });
  await expect(dialog).toBeHidden();
  await expect(page.getByText("REF-ANXB-201", { exact: true })).toBeVisible();

  // 2. Open ReferralDetailDrawer via icon button and close cleanly before switching tabs
  await page.getByRole("button", { name: "Xem chi tiết phiếu REF-101" }).click();
  const drawer = page.getByTestId("referral-detail-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText("REF-101");
  await expect(drawer).toContainText("HOLD_ANS07");
  await drawer.getByRole("button", { name: "Đóng", exact: true }).last().click();
  await expect(drawer).toBeHidden();

  // 3. Feedback tab -> export PII-redacted curation JSON
  await page.getByRole("tab", { name: /Hàng đợi phản hồi/ }).click();
  const exportReqPromise = page.waitForRequest(
    (req) => req.method() === "GET" && req.url().includes("/api/v1/feedback/curation-export")
  );
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Xuất gói tuyển chọn" }).click();
  const [, download] = await Promise.all([exportReqPromise, downloadPromise]);
  expect(download.suggestedFilename()).toContain("ckpa-feedback-curation");
});

test("Evaluation Portal (/evaluation): Chinese Wall 403 lock for administrator, S4 full access for independent_evaluator, and 403 gate for reader", async ({
  page,
}) => {
  // 1. Administrator sees dev_60 runs, but sealed_100 triggers Chinese Wall HTTP 403 fail-closed state
  await seedAuth(page, ADMIN_PROFILE);
  await setupBaseMocks(page, ADMIN_PROFILE);
  await page.goto("/evaluation");

  await expect(page.getByTestId("evaluation-clearance-badge")).toContainText("Chinese Wall");
  await expect(page.getByTestId("evaluation-runs-table")).toContainText("EVAL-DEV-001");

  await page.getByText("Sealed 100 · S4").click();
  await expect(page.getByTestId("evaluation-chinese-wall-403")).toBeVisible();
  await expect(page.getByTestId("evaluation-chinese-wall-403")).toContainText("HTTP 403");
  await expect(page.getByTestId("evaluation-runs-table")).toHaveCount(0);

  // Return to dev_60 and inspect cases drawer
  await page.getByRole("button", { name: "Quay lại phân vùng dev_60" }).click();
  await expect(page.getByTestId("evaluation-runs-table")).toContainText("EVAL-DEV-001");
  await page.getByTestId("inspect-cases-EVAL-DEV-001").click();
  const casesDrawer = page.getByTestId("evaluation-cases-drawer");
  await expect(casesDrawer).toBeVisible();
  await expect(casesDrawer.getByTestId("evaluation-cases-table")).toContainText("CASE-B2B-001");
  await page.keyboard.press("Escape");
  await expect(casesDrawer).toBeHidden();

  // 2. independent_evaluator (S4) can access sealed_100 and export Effort Logs CSV
  await seedAuth(page, EVALUATOR_PROFILE);
  await setupBaseMocks(page, EVALUATOR_PROFILE);
  await page.goto("/evaluation");
  await expect(page.getByTestId("evaluation-clearance-badge")).toContainText("[S4]");
  await page.getByText("Sealed 100 · S4").click();
  await expect(page.getByTestId("evaluation-runs-table")).toContainText("EVAL-SEALED-001");

  const csvDownloadPromise = page.waitForEvent("download");
  await page.getByTestId("export-effort-csv-button").click();
  const csvDownload = await csvDownloadPromise;
  expect(csvDownload.suggestedFilename()).toBe("ckpa-pilot-effort-logs.csv");

  // 3. reader gets 403 evaluation-forbidden gate
  await seedAuth(page, READER_PROFILE);
  await setupBaseMocks(page, READER_PROFILE);
  await page.goto("/evaluation");
  await expect(page.getByTestId("evaluation-forbidden")).toBeVisible();
});

test("INV-03 SyncVerificationStepper (non-streaming), MobileNav at 390px, and Icon-First aria-label / 1280px overflow audit", async ({
  page,
}) => {
  await seedAuth(page, ADMIN_PROFILE);
  await setupBaseMocks(page, ADMIN_PROFILE);

  // Delay /api/v1/answer to verify INV-03 synchronous 3-step verification stepper
  let releaseAnswer: (() => void) | null = null;
  await page.route("**/api/v1/answer", async (route) => {
    await new Promise<void>((resolve) => {
      releaseAnswer = resolve;
    });
    await route.fulfill({
      json: {
        answer_id: "ANS-STEP-1",
        task_id: "TASK-STEP-1",
        status: "answered",
        original_question: "Chiết khấu 12% B2B?",
        governing_date: "2026-12-08",
        timezone: "Asia/Ho_Chi_Minh",
        scope: "company:SN;branch:all;role:all;customer_category:all;product:all;transaction_scope:all",
        is_historical: false,
        is_future_preview: false,
        guidance_text: "Cần Giám đốc Kinh doanh phê duyệt theo Điều 4.2.",
        guidance_word_count: 10,
        verbatim_quotes: [],
        citations: [],
        critical_fields: [],
        missing_facts: [],
        hold_reason: null,
        uncertainty_note: null,
        referral_target: null,
        internal_use_warning: "Tài liệu nội bộ.",
        o1_enabled: false,
        o1_record: null,
        snapshot_age_hours: 1,
        llm_calls_used: 1,
      },
    });
  });

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/chat");

  // Verify Icon-First buttons in TopNav & ChatComposer carry explicit accessible names
  await expect(page.getByTestId("manual-csv-fallback-trigger")).toHaveAccessibleName(
    "Tài liệu dự phòng CSV (OPS 05)"
  );
  await expect(page.getByTestId("chat-scope-popover-trigger")).toHaveAccessibleName(
    /Lọc phạm vi 6 chiều/
  );
  await expect(page.getByTestId("chat-date-popover-trigger")).toHaveAccessibleName(
    /Chọn ngày hiệu lực/
  );

  // Trigger query and assert SyncVerificationStepper appears before response resolves
  await page.getByRole("button", { name: "Chiết khấu 12% B2B" }).click();
  await page.getByRole("textbox", { name: "Ô nhập tin nhắn" }).focus();
  await page.keyboard.press("Control+Enter");
  await expect(page.getByTestId("verification-stepper")).toBeVisible();

  if (releaseAnswer) {
    (releaseAnswer as () => void)();
  }
  await expect(page.getByTestId("answer-status-badge")).toHaveText("Đã trả lời");

  // Verify zero horizontal overflow across /evaluation and /admin/users at 1280px
  for (const routePath of ["/evaluation", "/admin/users"]) {
    await page.goto(routePath);
    await expect(page.locator("h1").first()).toBeVisible();
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth + 1
    );
    expect(hasOverflow, `Horizontal overflow at 1280px on ${routePath}`).toBe(false);
  }

  // Mobile 390px check: zero overflow and MobileNav renders without crashing
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/chat");
  const mobileOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1
  );
  expect(mobileOverflow).toBe(false);
});
