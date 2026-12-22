/**
 * CKPA-91 · G2-AC01 · feat/CKPA-91-answer-pkg-o1-flag-fields
 * Answer Package TypeScript types synced 1:1 with FastAPI Pydantic schemas.
 * RFP: ANS 01, ANS 03, ANS 04, KNW 01, KNW 02, KNW 07, VN 01, VN 03
 * Assignee: [S3] Phạm Lương Yến Nhi
 */

// ---------------------------------------------------------------------------
// Enums & Literals (aligned with backend/src/shared/enums.py)
// ---------------------------------------------------------------------------

export type StatusTone = "ok" | "warn" | "err" | "crit" | "neutral";

export type StatusBadgeVariant =
  | "draft"
  | "owner_reviewed"
  | "approved"
  | "scheduled"
  | "effective"
  | "superseded"
  | "withdrawn"
  | "hold"
  | "conflict";

export type AnswerStatus =
  | "answered"
  | "answered_with_conditions"
  | "hold_and_refer"
  | "hold"
  | "clarification_required"
  | "referred"
  | "stale"
  | "refused_out_of_scope";

/** Exact 5 standardized KNW 07 / KNW 01 feedback categories in FeedbackReason. */
export type FeedbackReason =
  | "missing_source"
  | "outdated_rule"
  | "wrong_scope"
  | "missing_exception"
  | "rejected";

export type ReferralStatus = "referred" | "owner_responded" | "closed";

export type PolicyFamily =
  | "commercial_quoting_approval"
  | "customer_info_handling"
  | "service_warranty_routing";

export type AuthorityTier =
  | "policy"
  | "sop"
  | "manufacturer_terms"
  | "customer_contract"
  | "staff_note";

export type PolicyLifecycleStatus =
  | "draft"
  | "owner_reviewed"
  | "approved"
  | "scheduled"
  | "effective"
  | "superseded"
  | "withdrawn"
  | "feedback_candidate"
  | "quarantined";

// ---------------------------------------------------------------------------
// Citation (Part 4) — hộp nguyên văn trích dẫn
// ---------------------------------------------------------------------------

export interface AnswerCitation {
  document_id: string;
  document_version_id: string;
  passage_id: string;
  title: string;
  page_number: number;
  clause_ref: string;
  quoted_text: string;
  evidence_url: string;
  effective_date?: string | null;
  owner?: string | null;
}

// ---------------------------------------------------------------------------
// Critical Field (Part 5) — Deterministic, 0% LLM
// ---------------------------------------------------------------------------

export type CriticalFieldType =
  | "number"
  | "currency"
  | "duration"
  | "role"
  | "document_list"
  | "boolean"
  | "text_rule";

export type ComparisonOperator =
  | "<="
  | "<"
  | ">="
  | ">"
  | "=="
  | "in"
  | "between"
  | "required";

export interface CriticalFieldItem {
  field_id: string;
  policy_id: string;
  policy_version_id: string;
  document_version_id: string;
  field_name: string;
  field_type: CriticalFieldType;
  operator: ComparisonOperator;
  value: string;
  unit?: string | null;
  currency?: string | null;
  approval_role: string;
  time_limit?: string | null;
  exception_condition?: string | null;
  required_documents: string[];
  source_clause: string;
  status: PolicyLifecycleStatus;
}

// ---------------------------------------------------------------------------
// Option O1 Selected CRM Context (aligned with selection/o1_context.py)
// ---------------------------------------------------------------------------

export interface CustomerContextO1 {
  customer_id: string;
  customer_tier: string;
  industry_code?: string | null;
  assigned_branch?: string | null;
  assigned_company?: string | null;
}

// ---------------------------------------------------------------------------
// Answer Package — 7 phần bắt buộc (G2-AC01, ANS 01, ANS 03, ANS 04)
// ---------------------------------------------------------------------------

/** Mandatory 7-part verified response returned post-validation (SRS-FR-06.1, G2-AC01). */
export interface AnswerPackage {
  answer_id: string;
  task_id: string;
  status: AnswerStatus;

  // Part 1: Original question
  original_question: string;

  // Part 2: Governing date (Asia/Ho_Chi_Minh) & 6-dimension scope
  governing_date: string;
  timezone: string;
  scope: string;
  scope_matched_dimensions?: Record<string, string>;
  is_historical: boolean;
  is_future_preview: boolean;

  // Part 3: Concise Vietnamese explanation (normally 100-250 words) & verbatim quotes
  guidance_text: string;
  guidance_word_count?: number;
  verbatim_quotes: string[];

  // Part 4: Grounded source citations (<= 8 entries)
  citations: AnswerCitation[];

  // Part 5: Deterministic structured critical fields (<= 8 entries / <= 6000 Unicode chars)
  critical_fields: CriticalFieldItem[];
  critical_field_cap_warning?: string | null;

  // Part 6: Missing facts, Hold reason & uncertainty/clarification guidance
  missing_facts: string[];
  hold_reason?: string | null;
  uncertainty_note?: string | null;

  // Part 7: Local referral target & mandatory internal-use disclaimer (KNW 02)
  referral_target?: string | null;
  internal_use_warning: string;

  // Option O1 (only populated when ENABLE_O1_CONTEXT_IMPORT is True)
  o1_enabled?: boolean;
  o1_record?: CustomerContextO1 | null;

  // Governance telemetry
  pii_warning?: string | null;
  snapshot_age_hours?: number | null;
  llm_calls_used: number;

  // Response header telemetry (parsed from X-CKPA-* & X-Request-ID headers)
  telemetry?: AnswerTelemetry;
}

export interface AnswerTelemetry {
  input_tokens: number | null;
  output_tokens: number | null;
  stage_timings_ms: Record<string, number> | null;
  silent_truncation: boolean | null;
  prompt_version: string | null;
  dropped_passages: string[];
  guidance_length_status: string | null;
  repair_attempted: boolean | null;
  estimated_cost_vnd: number | null;
  request_id: string | null;
}

// ---------------------------------------------------------------------------
// KNW 01 / KNW 07 Feedback Request
// ---------------------------------------------------------------------------

export interface KNW01FlagRequest {
  task_id: string;
  answer_package_id?: string;
  reason: FeedbackReason;
  comment: string;
  unanswered_topic?: string;
}

// ---------------------------------------------------------------------------
// Knowledge & Lineage types (aligned with backend/src/modules/knowledge/schemas.py)
// ---------------------------------------------------------------------------

export interface PassageSummary {
  passage_id: string;
  document_id: string;
  document_version_id: string;
  title: string;
  content: string;
  source_ref: string;
  page_number: number;
  clause_ref: string;
  language: string;
  scope: string;
  audience: string[];
  status: PolicyLifecycleStatus;
  has_essential_attachments: boolean;
  effective_from: string;
  effective_to?: string | null;
  supersedes?: string | null;
  is_tombstoned: boolean;
}

export interface DocumentLineageVersion {
  document_version_id: string;
  status: PolicyLifecycleStatus;
  recorded_at: string;
  effective_from: string;
  effective_to?: string | null;
  supersedes?: string | null;
}

export interface DocumentLineageResponse {
  document_id: string;
  title: string;
  policy_family: PolicyFamily;
  authority_tier: AuthorityTier;
  owner: string;
  versions: DocumentLineageVersion[];
}

export interface SnapshotAgeResponse {
  last_successful_import_at?: string | null;
  snapshot_age_hours?: number | null;
  snapshot_age_seconds?: number | null;
  staleness_threshold_hours: number;
  is_stale: boolean;
}

// ---------------------------------------------------------------------------
// Admin & Referral shared types
// ---------------------------------------------------------------------------

export interface AdminOpsSummary {
  timezone: string;
  answer_streaming_enabled: boolean;
  snapshot_staleness_threshold_hours: number;
  cache_withdrawal_max_seconds: number;
  pilot_max_named_users: number;
  pilot_max_concurrent_sessions: number;
  corpus_max_documents: number;
  corpus_max_passages: number;
  corpus_max_critical_fields: number;
  active_passages_count?: number;
  indexed_passages_count?: number;
  embedding_provider_configured?: boolean;
}

export interface ReferralItem {
  id: string;
  task_id: string;
  answer_package_id?: string | null;
  requester_id: string;
  owner_role?: string | null;
  target_owner: string;
  policy_family: PolicyFamily;
  question_summary: string;
  minimal_context?: Record<string, unknown>;
  hold_reason?: string | null;
  status: ReferralStatus;
  owner_response?: string | null;
  owner_responded_at?: string | null;
  responded_by?: string | null;
  resolution_note?: string | null;
  closed_at?: string | null;
  closed_by?: string | null;
  created_at: string;
}

export interface FeedbackCandidateItem {
  id: string;
  task_id: string;
  answer_package_id?: string | null;
  reporter_id: string;
  reason: FeedbackReason;
  unanswered_topic?: string | null;
  comment: string;
  candidate_status: string;
  auto_applied: boolean;
  created_at: string;
}

export interface UnansweredTopicCount {
  topic: string;
  count: number;
}

export interface CostMeterSummary {
  month_key: string;
  total_packages: number;
  package_quota: number;
  total_llm_calls: number;
  llm_call_quota: number;
  total_input_tokens: number;
  total_output_tokens: number;
  hold_count: number;
  error_count: number;
  total_estimated_cost_vnd?: number;
}

export interface OpenExportBundle {
  format: string;
  schema_version: string;
  timezone: string;
  included_datasets: string[];
  record_counts: Record<string, number>;
}

export interface QuarantineItem {
  id: number;
  batch_id: string;
  row_number: number;
  record_id?: string | null;
  reason_code: string;
  reason_detail: string;
  resolved: boolean;
}

export interface QuarantineIssue {
  row_number: number;
  record_id?: string | null;
  reason_code: string;
  reason_detail: string;
}

export interface CsvValidationReport {
  batch_type: "full_snapshot" | "delta";
  source_type: string;
  expected_rows: number;
  received_rows: number;
  accepted_rows: number;
  rejected_rows: number;
  quarantined_rows: number;
  batch_id?: string | null;
  imported_rows: number;
  snapshot_age_seconds?: number | null;
  quarantine_issues?: QuarantineIssue[];
}

export interface LifecycleTransitionResponse {
  policy_version_id: string;
  previous_status: PolicyLifecycleStatus;
  current_status: PolicyLifecycleStatus;
  actor_id: string;
  change_impact_report_id?: string | null;
}

export interface EmergencyDisableState {
  disabled: boolean;
  reason?: string | null;
  fallback_mode: "manual_search_and_referral" | "normal" | string;
  actor_id?: string | null;
  updated_at_vn?: string | null;
  manual_search_endpoint?: string;
  referral_endpoint?: string;
  source?: string;
}

export interface ChangeImpactReportItem {
  id: string;
  event_type: string;
  source_type: string;
  source_id?: string | null;
  document_version_id?: string | null;
  policy_version_id?: string | null;
  actor_id?: string | null;
  reason: string;
  stale_answers_marked: number;
  active_view_refresh_interval_seconds: number;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Retrieval Search Request (7-state filter support)
// ---------------------------------------------------------------------------

export interface RetrievalSearchRequest {
  query: string;
  governing_date?: string | null;
  scope_filter?: string | null;
  allow_historical?: boolean;
  allow_future_preview?: boolean;
  statuses?: PolicyLifecycleStatus[];
  top_k?: number;
}

// ---------------------------------------------------------------------------
// Pilot Effort Log (synced 1:1 with backend/src/modules/audit/schemas.py)
// ---------------------------------------------------------------------------

export type PilotEffortOutcome =
  | "resolved"
  | "needs_referral"
  | "manual_lookup_needed"
  | "unused_or_abandoned";

export type PilotArm = "arm_b_ckpa" | "arm_a_manual";

export interface PilotEffortCreateRequest {
  task_id: string;
  answer_package_id?: string | null;
  pilot_arm?: PilotArm;
  outcome: PilotEffortOutcome;
  lookup_seconds: number;
  verify_seconds?: number;
  manual_rework_seconds?: number;
  note?: string | null;
}

export interface PilotEffortLogItem {
  id: string;
  task_id: string;
  answer_package_id: string | null;
  actor_id: string;
  pilot_arm: PilotArm;
  outcome: PilotEffortOutcome;
  lookup_seconds: number;
  verify_seconds: number;
  manual_rework_seconds: number;
  total_seconds: number;
  is_lost_effort: boolean;
  note: string | null;
  created_at: string;
}

export interface PilotEffortSummary {
  distinct_tasks: number;
  total_logs: number;
  avg_total_seconds: number;
  resolved_count: number;
  resolved_rate: number;
  lost_effort_count: number;
  total_lost_seconds: number;
  by_outcome: Record<PilotEffortOutcome, number>;
}

export interface PilotEffortListResponse {
  timezone: string;
  summary: PilotEffortSummary;
  items: PilotEffortLogItem[];
}

// ---------------------------------------------------------------------------
// DB-Backed IAM Directory & RBAC Governance (synced 1:1 with identity/schemas.py)
// ---------------------------------------------------------------------------

export type SystemUserRole =
  | "reader"
  | "policy_owner"
  | "steward"
  | "referral_handler"
  | "administrator"
  | "privacy_security_owner"
  | "independent_evaluator";

export interface IdentityUserItem {
  user_id: string;
  email: string;
  full_name: string;
  company: string;
  branch: string;
  department: string;
  is_active: boolean;
  roles: SystemUserRole[];
  allowed_audiences: string[];
  created_at?: string | null;
  updated_at?: string | null;
}

export interface IdentityUserListResponse {
  items: IdentityUserItem[];
  total: number;
  active_count: number;
  max_named_users: number;
}

export interface IdentityUserCreateRequest {
  user_id: string;
  email: string;
  full_name: string;
  company: string;
  branch: string;
  department: string;
  roles: SystemUserRole[];
  allowed_audiences: string[];
  reason?: string | null;
}

export interface IdentityUserUpdateRequest {
  email?: string | null;
  full_name?: string | null;
  company?: string | null;
  branch?: string | null;
  department?: string | null;
  reason?: string | null;
}

export interface IdentityUserRolesUpdateRequest {
  roles: SystemUserRole[];
  allowed_audiences?: string[] | null;
  reason?: string | null;
}

export interface IdentityUserStatusRequest {
  is_active: boolean;
  reason: string;
}

export interface DevUserItem {
  user_id: string;
  email: string;
  full_name: string;
  roles: SystemUserRole[];
}

export interface ScopeOptionItem {
  value: string;
  label_vi: string;
}

export interface ScopeDimensionOptions {
  key: "company" | "branch" | "role" | "customer_category" | "product" | "transaction_scope";
  label_vi: string;
  options: ScopeOptionItem[];
}

export interface ScopeOptionsResponse {
  dimensions: ScopeDimensionOptions[];
  source: string;
}

export interface VectorReindexResponse {
  dispatched_versions: number;
  unindexed_passages_before: number;
  embedding_provider_configured: boolean;
  message: string;
}

// ---------------------------------------------------------------------------
// Extended 60/60 BE Route Contracts (Wave 0 — 022-frontend-ai-assistant-redesign)
// ---------------------------------------------------------------------------

export interface RetrievalSearchResponse {
  normalized_query: string;
  expanded_terms: string[];
  preserved_negations: string[];
  passages: PassageSummary[];
  total_candidates_filtered: number;
}

export interface InstantWithdrawalResponse {
  policy_version_id: string;
  status: PolicyLifecycleStatus;
  stale_answers_marked: number;
  cache_purge_deadline_seconds: number;
  change_impact_report_id: string;
  cache_purge_duration_seconds?: number | null;
  cache_purge_completed_at?: string | null;
  worker_duration_seconds?: number | null;
  end_to_end_duration_seconds?: number | null;
  cache_purge_source?: string | null;
}

export interface HealthLiveResponse {
  status: "ok" | "degraded" | string;
  version: string;
  timezone: string;
  streaming_enabled: boolean;
  mounted_modules: number;
  dependencies: Record<string, string>;
  error_code?: string;
  detail?: string;
  request_id?: string;
}

export interface HealthReadyResponse {
  status: "ready" | "degraded" | string;
  dependencies: Record<string, string>;
  onnx_prewarm: string;
  error_code?: string;
  detail?: string;
  request_id?: string;
}

export interface SelectionHealthResponse {
  status: string;
  module: string;
  sub: string;
}

export interface IamEnvironmentStatusResponse {
  app_env: string;
  isolated_from_production: boolean;
  isolation_layers: Record<string, boolean>;
  llm_allow_training: boolean;
  llm_zero_data_retention: boolean;
  llm_telemetry_enabled: boolean;
  core_system_roles: SystemUserRole[];
  named_users_count: number;
  max_named_users: number;
  active_sessions_count: number;
  max_concurrent_sessions: number;
  audit_events_count: number;
}

export interface PermissionCheckResponse {
  allowed: boolean;
  user_id: string;
  effective_roles: SystemUserRole[];
}

export interface AuthorityEntryResponse {
  id: string;
  authority_tier: AuthorityTier;
  policy_family: PolicyFamily;
  owner_name: string;
  owner_role: string;
  backup_owner?: string | null;
  escalation_sla_hours: number;
}

export interface ThresholdCheckRequest {
  operator: ComparisonOperator;
  actual_value: number | string;
  threshold_value: string;
}

export interface ThresholdCheckResponse {
  satisfied: boolean;
  operator: ComparisonOperator;
  actual_value: number | string;
  threshold_value: string;
}

export interface ScopeDimensionsInput {
  company?: string | null;
  branch?: string | null;
  role?: string | null;
  customer_category?: string | null;
  product?: string | null;
  transaction_scope?: string | null;
}

export interface ApplicabilityCandidate {
  version_id: string;
  policy_id?: string | null;
  authority_tier: AuthorityTier;
  status: PolicyLifecycleStatus;
  effective_from: string;
  effective_to?: string | null;
  scope: string;
}

export interface SelectionRunRequest {
  task_id?: string | null;
  requested_date?: string | null;
  dimensions: ScopeDimensionsInput;
  candidates?: ApplicabilityCandidate[];
  critical_fields?: CriticalFieldItem[];
  missing_tables_or_attachments?: boolean;
  missing_attachment_detail?: string | null;
  allow_historical?: boolean;
  allow_future_preview?: boolean;
}

export interface ScopeMatchResult {
  version_id: string;
  matched: boolean;
  unmatched_dimensions: string[];
}

export interface GoverningDateResult {
  governing_date: string;
  timezone: string;
  is_historical: boolean;
  is_future_preview: boolean;
  resolved_from: "request" | "system_now";
}

export interface CriticalFieldLookupResult {
  version_id: string;
  fields_found: number;
  fields: Record<string, unknown>[];
  has_missing_annotations: boolean;
  missing_annotation_detail?: string | null;
}

export interface HoldTrigger {
  code:
    | "DAT04_NO_GOVERNING_DATE"
    | "DAT04_NO_APPLICABLE_VERSION"
    | "DAT05_SOURCE_CONFLICT"
    | "DAT08_MISSING_TABLE_OR_ANNOTATION"
    | "OPS03_MANDATORY_HOLD";
  reason_vi: string;
}

export interface SelectionHoldDecision {
  must_hold: boolean;
  triggers: HoldTrigger[];
  combined_reason_vi?: string | null;
}

export interface SelectionResult {
  task_id: string;
  governing_date_result: GoverningDateResult;
  scope_matches: ScopeMatchResult[];
  applicable_version_ids: string[];
  critical_field_lookups: CriticalFieldLookupResult[];
  hold_decision: SelectionHoldDecision;
  llm_used: boolean;
  resolved_at?: string | null;
}

export interface AnnexBReferralRequest {
  case_id: string;
  task_id: string;
  answer_package_id?: string | null;
  question: string;
  scope?: string;
  governing_date?: string | null;
  answer_status?: string;
  hold_reason?: string | null;
  missing_facts?: string[];
  source_refs?: string[];
  has_essential_attachments?: boolean;
  has_contract_conflict?: boolean;
  is_staff_note_rule_request?: boolean;
  is_crm_writeback_request?: boolean;
  is_auto_approve_request?: boolean;
  is_withdrawn?: boolean;
}

export interface AnnexBHandlingResult {
  case_id: string;
  matrix_id: string;
  rfp_map_id: string;
  referral_created: boolean;
  hold_reason?: string | null;
  owner_role: string;
  target_owner: string;
  referral?: ReferralItem | null;
  crm_writeback_count: number;
  messages_dispatched: number;
  auto_approved: boolean;
}

export interface CurationExportResponse {
  exported_at_vn: string;
  auto_applied: false;
  total_candidates: number;
  k_anonymity_threshold: number;
  candidates: FeedbackCandidateItem[];
  unanswered_topics: UnansweredTopicCount[];
}

export interface AuditLogItem {
  id: number;
  actor_id: string;
  actor_role: string;
  action: string;
  resource_type: string;
  resource_id: string;
  outcome: string;
  detail?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export type ManualCsvFallbackDataset =
  | "passages"
  | "critical_fields"
  | "passages_template"
  | "critical_fields_template";

export interface UptimeProbeResponse {
  timezone: string;
  support_hours_start: string;
  support_hours_end: string;
  within_support_window: boolean;
  target_sla_percent: number;
  healthy: boolean;
  components: Record<string, boolean>;
  total_probes: number;
  healthy_probes: number;
  uptime_percent: number;
  sla_met: boolean;
  checked_at_vn: string;
}

export type EvalPartition = "dev_60" | "val_40" | "sealed_100" | "challenges_80";

export type ReleaseGate = "G0" | "G1" | "G2" | "G3" | "G4";

export interface EvaluationRunCreateRequest {
  release_gate: ReleaseGate;
  partition: EvalPartition;
  total_cases: number;
  critical_control_errors: number;
  applicability_rate: number;
  grounding_rate: number;
  completeness_rate: number;
  recall_at_5: number;
  usefulness_rate: number;
  fabrication_on_unanswerable_rate: number;
  notes?: string | null;
}

export interface EvaluationRunResponse {
  id: string;
  release_gate: ReleaseGate;
  partition: EvalPartition;
  total_cases: number;
  critical_control_errors: number;
  applicability_rate: number;
  grounding_rate: number;
  completeness_rate: number;
  recall_at_5: number;
  usefulness_rate: number;
  fabrication_on_unanswerable_rate: number;
  passed_thresholds: boolean;
  failed_criteria: string[];
}

export interface EvaluationCaseResultResponse {
  id: number;
  run_id: string;
  case_id: string;
  partition: EvalPartition;
  category: string;
  is_answerable: boolean;
  passed: boolean;
  critical_error: boolean;
  detail?: string | null;
}
