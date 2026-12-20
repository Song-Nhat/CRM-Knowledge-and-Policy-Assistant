import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";

const distRoot = process.env.CKPA_UNIT_DIST;
if (!distRoot) {
  throw new Error("CKPA_UNIT_DIST is required; run via `npm test`.");
}

const require = createRequire(import.meta.url);
const apiMod = require(path.join(distRoot, "lib", "api.js"));
const formatMod = require(path.join(distRoot, "lib", "format.js"));
const staleMod = require(path.join(distRoot, "hooks", "useStaleRevalidation.js"));

const {
  askPolicyQuestion,
  askFollowUpQuestion,
  regenerateAnswerPackage,
  parseAnswerTelemetryHeaders,
  listLocalReferrals,
  listFeedbackCandidates,
  downloadFeedbackCurationExport,
  getMonthlyCostMeter,
  listQuarantineItems,
  reindexEmbeddings,
  listChangeImpacts,
  listPolicyCriticalFields,
  getUptimeProbe,
  listEvaluationRuns,
  downloadManualCsvFallback,
  getHealthLive,
  getHealthReady,
  getHealthReadyAlias,
} = apiMod;

const { attachStaleRevalidationListeners, ACTIVE_VIEW_REFRESH_INTERVAL_MS } = staleMod;

test("format.ts removed unused dead exports SCOPE_VALUE_LABELS_VI and SCOPE_LABELS_VI", () => {
  assert.equal("SCOPE_VALUE_LABELS_VI" in formatMod, false);
  assert.equal("SCOPE_LABELS_VI" in formatMod, false);
  assert.equal(typeof formatMod.formatScopeValueVi, "function");
  assert.equal(formatMod.formatScopeValueVi("HCM"), "TP. HCM");
});

test("api.ts hid internal auth/timeout exports", () => {
  assert.equal("getMyProfile" in apiMod, false);
  assert.equal("clearStoredAuth" in apiMod, false);
  assert.equal("DEFAULT_REQUEST_TIMEOUT_MS" in apiMod, false);
  assert.equal("UPLOAD_REQUEST_TIMEOUT_MS" in apiMod, false);
});

test("parseAnswerTelemetryHeaders extracts all 9 X-CKPA-* headers and X-Request-ID", () => {
  const headers = new Headers({
    "X-CKPA-Input-Tokens": "1420",
    "X-CKPA-Output-Tokens": "312",
    "X-CKPA-Stage-Timings-Ms": '{"retrieval":120.5,"llm":840,"validation":15.2}',
    "X-CKPA-Silent-Truncation": "false",
    "X-CKPA-Prompt-Version": "v2.4-vi",
    "X-CKPA-Dropped-Passages": "PSG-01, PSG-02 , ",
    "X-CKPA-Guidance-Length-Status": "within_target",
    "X-CKPA-Repair-Attempted": "true",
    "X-CKPA-Estimated-Cost-Vnd": "42.75",
    "X-Request-ID": "req-tel-001",
  });

  const parsed = parseAnswerTelemetryHeaders(headers);
  assert.deepEqual(parsed, {
    input_tokens: 1420,
    output_tokens: 312,
    stage_timings_ms: { retrieval: 120.5, llm: 840, validation: 15.2 },
    silent_truncation: false,
    prompt_version: "v2.4-vi",
    dropped_passages: ["PSG-01", "PSG-02"],
    guidance_length_status: "within_target",
    repair_attempted: true,
    estimated_cost_vnd: 42.75,
    request_id: "req-tel-001",
  });
});

test("parseAnswerTelemetryHeaders degrades safely on missing or malformed headers", () => {
  const empty = parseAnswerTelemetryHeaders(new Headers());
  assert.deepEqual(empty, {
    input_tokens: null,
    output_tokens: null,
    stage_timings_ms: null,
    silent_truncation: null,
    prompt_version: null,
    dropped_passages: [],
    guidance_length_status: null,
    repair_attempted: null,
    estimated_cost_vnd: null,
    request_id: null,
  });

  const malformed = parseAnswerTelemetryHeaders(
    new Headers({
      "X-CKPA-Input-Tokens": "not-a-number",
      "X-CKPA-Stage-Timings-Ms": "{invalid-json",
      "X-CKPA-Silent-Truncation": "maybe",
      "X-CKPA-Estimated-Cost-Vnd": "NaN",
    })
  );
  assert.equal(malformed.input_tokens, null);
  assert.equal(malformed.stage_timings_ms, null);
  assert.equal(malformed.silent_truncation, null);
  assert.equal(malformed.estimated_cost_vnd, null);
});

test("answer endpoints attach parsed telemetry headers without breaking AnswerPackage shape", async () => {
  const originalFetch = globalThis.fetch;
  const calledPaths = [];
  try {
    globalThis.fetch = async (url) => {
      calledPaths.push(String(url));
      return new Response(
        JSON.stringify({
          answer_id: "ANS-1",
          task_id: "TASK-1",
          status: "answered",
          original_question: "Test?",
          governing_date: "2026-12-18",
          timezone: "Asia/Ho_Chi_Minh",
          scope: "company:SN",
          is_historical: false,
          is_future_preview: false,
          guidance_text: "OK",
          verbatim_quotes: [],
          citations: [],
          critical_fields: [],
          missing_facts: [],
          internal_use_warning: "Nội bộ",
          llm_calls_used: 1,
        }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-CKPA-Input-Tokens": "500",
            "X-CKPA-Output-Tokens": "100",
            "X-CKPA-Prompt-Version": "v3",
            "X-CKPA-Estimated-Cost-Vnd": "12.50",
            "X-Request-ID": "req-ans-99",
          },
        }
      );
    };

    const a1 = await askPolicyQuestion({ question: "Q1" });
    const a2 = await askFollowUpQuestion({ question: "Q2", task_id: "TASK-1" });
    const a3 = await regenerateAnswerPackage({ question: "Q1", task_id: "TASK-1" });

    assert.equal(a1.telemetry.input_tokens, 500);
    assert.equal(a2.telemetry.output_tokens, 100);
    assert.equal(a3.telemetry.estimated_cost_vnd, 12.5);
    assert.equal(a3.telemetry.request_id, "req-ans-99");
    assert.ok(calledPaths[0].endsWith("/api/v1/answer"));
    assert.ok(calledPaths[1].endsWith("/api/v1/answer/follow-up"));
    assert.ok(calledPaths[2].endsWith("/api/v1/answer/regenerate"));
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("new and upgraded API clients build exact URLs and query parameters", async () => {
  const originalFetch = globalThis.fetch;
  const captured = [];
  try {
    globalThis.fetch = async (url, init) => {
      captured.push({ url: String(url), method: init?.method ?? "GET" });
      if (String(url).includes("/admin/manual-csv-fallback")) {
        return new Response("col1,col2\nv1,v2\n", {
          status: 200,
          headers: {
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": 'attachment; filename="approved_passages.csv"',
          },
        });
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    await listLocalReferrals({ status: "owner_responded", task_id: "TASK-42" });
    await listFeedbackCandidates({ reason: "outdated_rule" });
    await downloadFeedbackCurationExport("wrong_scope");
    await getMonthlyCostMeter("2026-12");
    await listQuarantineItems(false);
    await reindexEmbeddings(true);
    await listChangeImpacts("PV-9", 25);
    await listPolicyCriticalFields("PV-9", true);
    await getUptimeProbe(false);
    await listEvaluationRuns("sealed_100");
    const fallback = await downloadManualCsvFallback("critical_fields");
    await getHealthLive();
    await getHealthReady();
    await getHealthReadyAlias();

    assert.equal(fallback.filename, "approved_passages.csv");
    assert.ok(fallback.sizeBytes > 0);

    const urls = captured.map((c) => `${c.method} ${c.url.replace(/^https?:\/\/[^/]+/, "")}`);
    assert.deepEqual(urls, [
      "GET /api/v1/referral?status=owner_responded&task_id=TASK-42",
      "GET /api/v1/feedback/candidates?reason=outdated_rule",
      "GET /api/v1/feedback/curation-export?reason=wrong_scope",
      "GET /api/v1/audit/cost-meter?month_key=2026-12",
      "GET /api/v1/ingestion/quarantine?unresolved_only=false",
      "POST /api/v1/admin/reindex-embeddings?force=true",
      "GET /api/v1/admin/change-impacts?limit=25&policy_version_id=PV-9",
      "GET /api/v1/policy/versions/PV-9/critical-fields?allow_historical=true",
      "GET /api/v1/admin/uptime-probe?record_sample=false",
      "GET /api/v1/evaluation/runs?partition=sealed_100",
      "GET /api/v1/admin/manual-csv-fallback?dataset=critical_fields",
      "GET /health",
      "GET /ready",
      "GET /health/ready",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("attachStaleRevalidationListeners handles 60s timer, focus, visibility, overlap guard, and cleanup", async () => {
  assert.equal(ACTIVE_VIEW_REFRESH_INTERVAL_MS, 60_000);

  const winListeners = new Map();
  const docListeners = new Map();
  let intervalCallback = null;
  let intervalMsRecorded = null;
  let intervalCleared = false;

  const fakeWindow = {
    addEventListener: (type, fn) => winListeners.set(type, fn),
    removeEventListener: (type) => winListeners.delete(type),
  };
  const fakeDocument = {
    visibilityState: "visible",
    addEventListener: (type, fn) => docListeners.set(type, fn),
    removeEventListener: (type) => docListeners.delete(type),
  };

  let callCount = 0;
  let lastCtx = null;
  let resolvePending = null;

  const detach = attachStaleRevalidationListeners({
    enabled: true,
    targetWindow: fakeWindow,
    targetDocument: fakeDocument,
    setIntervalFn: (cb, ms) => {
      intervalCallback = cb;
      intervalMsRecorded = ms;
      return 123;
    },
    clearIntervalFn: (id) => {
      if (id === 123) intervalCleared = true;
    },
    onRevalidate: (ctx) => {
      callCount += 1;
      lastCtx = ctx;
      return new Promise((resolve) => {
        resolvePending = resolve;
      });
    },
  });

  assert.equal(intervalMsRecorded, 60_000);
  assert.ok(winListeners.has("focus"));
  assert.ok(docListeners.has("visibilitychange"));

  // 1) Interval fires once; second trigger while in-flight is ignored by overlap guard.
  intervalCallback();
  await Promise.resolve();
  assert.equal(callCount, 1);
  assert.equal(lastCtx.isCancelled(), false);

  winListeners.get("focus")();
  await Promise.resolve();
  assert.equal(callCount, 1);

  // Finish first run, then focus triggers run #2
  resolvePending();
  await new Promise((r) => setTimeout(r, 0));
  winListeners.get("focus")();
  await Promise.resolve();
  assert.equal(callCount, 2);
  resolvePending();
  await new Promise((r) => setTimeout(r, 0));

  // 2) Hidden visibilitychange does NOT trigger; visible triggers run #3
  fakeDocument.visibilityState = "hidden";
  docListeners.get("visibilitychange")();
  await Promise.resolve();
  assert.equal(callCount, 2);

  fakeDocument.visibilityState = "visible";
  docListeners.get("visibilitychange")();
  await Promise.resolve();
  assert.equal(callCount, 3);

  // 3) Detach cleans up interval + listeners and marks ctx cancelled
  detach();
  assert.equal(intervalCleared, true);
  assert.equal(winListeners.size, 0);
  assert.equal(docListeners.size, 0);
  assert.equal(lastCtx.isCancelled(), true);

  resolvePending();
  await new Promise((r) => setTimeout(r, 0));

  // 4) Disabled mode attaches nothing
  let disabledCalls = 0;
  const noopDetach = attachStaleRevalidationListeners({
    enabled: false,
    targetWindow: fakeWindow,
    targetDocument: fakeDocument,
    onRevalidate: () => {
      disabledCalls += 1;
    },
  });
  noopDetach();
  assert.equal(winListeners.size, 0);
  assert.equal(disabledCalls, 0);
});
