"use client";

/**
 * ReferralCreateDialog (T021 — US4)
 * Astryx Dialog supporting:
 * - Standard local referral (POST /api/v1/referral)
 * - Annex B escalation SC-01..SC-09 (POST /api/v1/referral/annex-b)
 * - Authority Matrix owner/tier/SLA picker (GET /api/v1/policy/authority-matrix)
 */

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import {
  createAnnexBReferral,
  createLocalReferral,
  formatApiError,
  getAuthorityMatrix,
} from "../../lib/api";
import {
  detectSuspectedPii,
  formatOwnerLabel,
  normalizeVi,
  POLICY_FAMILY_LABEL,
} from "../../lib/format";
import type {
  AnnexBHandlingResult,
  AuthorityEntryResponse,
  AuthorityTier,
  PolicyFamily,
  ReferralItem,
} from "../../types/answer";
import { RefreshIcon } from "../icons";
import { StatusBadge } from "../ui/StatusBadge";

type CreateMode = "standard" | "annex_b";
type ValidationFieldKey =
  | "task_id"
  | "target_owner"
  | "question_summary"
  | "annex_task_id"
  | "annex_question";

interface FieldValidationEntry {
  key: ValidationFieldKey;
  elementId: string;
  label: string;
  message: string;
}

interface AnnexBScenarioMeta {
  caseId: string;
  matrixId: string;
  label: string;
  policyFamily: PolicyFamily;
  defaultHoldReason: string;
  defaultOwnerRole: string;
}

const ANNEX_B_SCENARIOS: AnnexBScenarioMeta[] = [
  {
    caseId: "SC-01",
    matrixId: "B-01",
    label: "SC-01 (B-01) · Câu hỏi CRM tổng quát",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_ANS06",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-02",
    matrixId: "B-02",
    label: "SC-02 (B-02) · Ngoại lệ thương mại",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_ANS07",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-03",
    matrixId: "B-03",
    label: "SC-03 (B-03) · Giao dịch theo ngày hiệu lực",
    policyFamily: "service_warranty_routing",
    defaultHoldReason: "HOLD_ANS06",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-04",
    matrixId: "B-04",
    label: "SC-04 (B-04) · Thay thế chính sách theo lịch",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_DAT05",
    defaultOwnerRole: "steward",
  },
  {
    caseId: "SC-05",
    matrixId: "B-05",
    label: "SC-05 (B-05) · Xung đột hợp đồng khách hàng",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_DAT05",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-06",
    matrixId: "B-06",
    label: "SC-06 (B-06) · Ghi chú CRM cũ (Staff Note)",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_ANS07",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-07",
    matrixId: "B-07",
    label: "SC-07 (B-07) · Thiếu chú thích / phụ lục bắt buộc",
    policyFamily: "commercial_quoting_approval",
    defaultHoldReason: "HOLD_DAT08",
    defaultOwnerRole: "steward",
  },
  {
    caseId: "SC-08",
    matrixId: "B-08",
    label: "SC-08 (B-08) · Điều chỉnh dữ liệu pháp lý",
    policyFamily: "customer_info_handling",
    defaultHoldReason: "HOLD_ANS07",
    defaultOwnerRole: "policy_owner",
  },
  {
    caseId: "SC-09",
    matrixId: "B-09",
    label: "SC-09 (B-09) · Thu hồi nguồn giữa lúc trả lời",
    policyFamily: "service_warranty_routing",
    defaultHoldReason: "HOLD_SEC05",
    defaultOwnerRole: "policy_owner",
  },
];

const ANNEX_B_CASE_OPTIONS = ANNEX_B_SCENARIOS.map((item) => ({
  value: item.caseId,
  label: item.label,
}));

const ANNEX_B_STATUS_OPTIONS = [
  { value: "hold", label: "Tạm dừng (hold)" },
  { value: "clarification_required", label: "Cần làm rõ (clarification_required)" },
  { value: "referred", label: "Chuyển xử lý (referred)" },
  { value: "stale", label: "Dữ liệu cũ / thu hồi (stale)" },
  { value: "refused_out_of_scope", label: "Ngoài phạm vi (refused_out_of_scope)" },
];

const POLICY_FAMILY_OPTIONS: Array<{ value: PolicyFamily; label: string }> = [
  { value: "commercial_quoting_approval", label: POLICY_FAMILY_LABEL.commercial_quoting_approval },
  { value: "customer_info_handling", label: POLICY_FAMILY_LABEL.customer_info_handling },
  { value: "service_warranty_routing", label: POLICY_FAMILY_LABEL.service_warranty_routing },
];

const AUTHORITY_TIER_LABEL: Record<AuthorityTier, string> = {
  policy: "Chính sách (Policy)",
  sop: "Quy trình chuẩn (SOP)",
  manufacturer_terms: "Điều khoản hãng SX",
  customer_contract: "Hợp đồng khách hàng",
  staff_note: "Ghi chú nhân viên",
};

function splitCommaList(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export interface ReferralCreateDialogProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  onCreated: (referral: ReferralItem | null, summaryMessage: string, annexB?: AnnexBHandlingResult) => void;
}

const INITIAL_STANDARD = {
  task_id: "",
  target_owner: "",
  owner_role: "policy_owner",
  policy_family: "commercial_quoting_approval" as PolicyFamily,
  hold_reason: "",
  question_summary: "",
};

const INITIAL_ANNEX_B = {
  case_id: "SC-02",
  task_id: "",
  question: "",
  scope: "",
  governing_date: "",
  answer_status: "hold",
  hold_reason: "",
  missing_facts_csv: "",
  source_refs_csv: "",
  has_essential_attachments: true,
  has_contract_conflict: false,
  is_staff_note_rule_request: false,
  is_crm_writeback_request: false,
  is_auto_approve_request: false,
  is_withdrawn: false,
};

const FORM_ID = "referral-create-dialog-form";

export default function ReferralCreateDialog({
  isOpen,
  onOpenChange,
  onCreated,
}: ReferralCreateDialogProps) {
  const dialogTitleId = useId();
  const fieldIdPrefix = useId();
  const taskIdFieldId = `${fieldIdPrefix}-task-id`;
  const targetOwnerFieldId = `${fieldIdPrefix}-target-owner`;
  const questionSummaryFieldId = `${fieldIdPrefix}-question-summary`;
  const annexTaskIdFieldId = `${fieldIdPrefix}-annex-task-id`;
  const annexQuestionFieldId = `${fieldIdPrefix}-annex-question`;

  const [mode, setMode] = useState<CreateMode>("standard");
  const [standardForm, setStandardForm] = useState(INITIAL_STANDARD);
  const [annexBForm, setAnnexBForm] = useState(INITIAL_ANNEX_B);
  const [selectedAuthorityId, setSelectedAuthorityId] = useState<string>("");

  const [authorityMatrix, setAuthorityMatrix] = useState<AuthorityEntryResponse[]>([]);
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [matrixError, setMatrixError] = useState<string | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<ValidationFieldKey, string>>>({});
  const [errorSummaryEntries, setErrorSummaryEntries] = useState<FieldValidationEntry[]>([]);
  const [errorSummaryFocusTick, setErrorSummaryFocusTick] = useState(0);

  const errorSummaryRef = useRef<HTMLDivElement>(null);
  const hasFetchedMatrixRef = useRef(false);
  const matrixReqSeqRef = useRef(0);
  const submittingRef = useRef(false);
  const taskIdInputRef = useRef<HTMLInputElement>(null);
  const targetOwnerInputRef = useRef<HTMLInputElement>(null);
  const questionSummaryInputRef = useRef<HTMLTextAreaElement>(null);
  const annexTaskIdInputRef = useRef<HTMLInputElement>(null);
  const annexQuestionInputRef = useRef<HTMLTextAreaElement>(null);

  const loadAuthorityMatrix = useCallback(async () => {
    hasFetchedMatrixRef.current = true;
    const reqId = ++matrixReqSeqRef.current;
    setLoadingMatrix(true);
    setMatrixError(null);
    try {
      const entries = await getAuthorityMatrix();
      if (reqId !== matrixReqSeqRef.current) return;
      setAuthorityMatrix(entries);
    } catch (err) {
      if (reqId !== matrixReqSeqRef.current) return;
      setMatrixError(formatApiError(err, "Không thể tải Ma trận Thẩm quyền."));
    } finally {
      if (reqId === matrixReqSeqRef.current) {
        setLoadingMatrix(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!isOpen) {
      hasFetchedMatrixRef.current = false;
      return;
    }
    setFormError(null);
    setFieldErrors({});
    setErrorSummaryEntries([]);
    if (!hasFetchedMatrixRef.current) {
      void loadAuthorityMatrix();
    }
  }, [isOpen, loadAuthorityMatrix]);

  useEffect(() => {
    if (errorSummaryFocusTick === 0 || errorSummaryEntries.length === 0) return;
    const raf = window.requestAnimationFrame(() => {
      errorSummaryRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(raf);
  }, [errorSummaryFocusTick, errorSummaryEntries.length]);

  const authorityOptions = useMemo(
    () =>
      authorityMatrix.map((entry) => ({
        value: entry.id,
        label: `${normalizeVi(entry.owner_name)} · ${AUTHORITY_TIER_LABEL[entry.authority_tier] ?? entry.authority_tier} · SLA ${entry.escalation_sla_hours}h`,
      })),
    [authorityMatrix]
  );

  const selectedAuthority = useMemo(
    () => authorityMatrix.find((item) => item.id === selectedAuthorityId) ?? null,
    [authorityMatrix, selectedAuthorityId]
  );

  const activeScenario = useMemo(
    () =>
      ANNEX_B_SCENARIOS.find((item) => item.caseId === annexBForm.case_id) ?? ANNEX_B_SCENARIOS[0],
    [annexBForm.case_id]
  );

  const matchingAnnexBAuthorities = useMemo(
    () => authorityMatrix.filter((entry) => entry.policy_family === activeScenario.policyFamily),
    [authorityMatrix, activeScenario.policyFamily]
  );

  const piiText =
    mode === "standard"
      ? `${standardForm.question_summary} ${standardForm.hold_reason}`
      : `${annexBForm.question} ${annexBForm.missing_facts_csv}`;
  const piiHits = piiText.trim() ? detectSuspectedPii(piiText) : [];

  function clearFieldError(key: ValidationFieldKey) {
    setFieldErrors((current) => {
      if (!current[key]) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
    setErrorSummaryEntries((current) => {
      const next = current.filter((entry) => entry.key !== key);
      return next.length === current.length ? current : next;
    });
  }

  function focusInvalidField(key: ValidationFieldKey) {
    const refMap: Record<ValidationFieldKey, HTMLInputElement | HTMLTextAreaElement | null> = {
      task_id: taskIdInputRef.current,
      target_owner: targetOwnerInputRef.current,
      question_summary: questionSummaryInputRef.current,
      annex_task_id: annexTaskIdInputRef.current,
      annex_question: annexQuestionInputRef.current,
    };
    const target = refMap[key];
    if (!target) return;
    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    target.scrollIntoView({
      behavior: prefersReducedMotion ? "auto" : "smooth",
      block: "center",
    });
    target.focus();
  }

  function handleSelectAuthority(entryId: string) {
    setSelectedAuthorityId(entryId);
    const entry = authorityMatrix.find((item) => item.id === entryId);
    if (!entry) return;
    setStandardForm((current) => ({
      ...current,
      target_owner: entry.owner_name,
      owner_role: entry.owner_role,
      policy_family: entry.policy_family,
    }));
    clearFieldError("target_owner");
  }

  function resetForms() {
    setStandardForm(INITIAL_STANDARD);
    setAnnexBForm(INITIAL_ANNEX_B);
    setSelectedAuthorityId("");
    setFormError(null);
    setFieldErrors({});
    setErrorSummaryEntries([]);
  }

  async function handleSubmit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    if (submittingRef.current) return;
    setFormError(null);

    if (mode === "standard") {
      const taskId = standardForm.task_id.trim();
      const targetOwner = standardForm.target_owner.trim();
      const questionSummary = standardForm.question_summary.trim();
      const entries: FieldValidationEntry[] = [];
      const nextFieldErrors: Partial<Record<ValidationFieldKey, string>> = {};

      if (!taskId) {
        const message = "Vui lòng nhập Mã yêu cầu.";
        nextFieldErrors.task_id = message;
        entries.push({ key: "task_id", elementId: taskIdFieldId, label: "Mã yêu cầu", message });
      }
      if (!targetOwner) {
        const message = "Vui lòng nhập hoặc chọn Người xử lý.";
        nextFieldErrors.target_owner = message;
        entries.push({
          key: "target_owner",
          elementId: targetOwnerFieldId,
          label: "Người xử lý",
          message,
        });
      }
      if (questionSummary.length < 5) {
        const message = "Tóm tắt câu hỏi phải có tối thiểu 5 ký tự.";
        nextFieldErrors.question_summary = message;
        entries.push({
          key: "question_summary",
          elementId: questionSummaryFieldId,
          label: "Tóm tắt câu hỏi",
          message,
        });
      }

      if (entries.length > 0) {
        setFieldErrors(nextFieldErrors);
        setErrorSummaryEntries(entries);
        setErrorSummaryFocusTick((tick) => tick + 1);
        return;
      }

      setFieldErrors({});
      setErrorSummaryEntries([]);
      submittingRef.current = true;
      setSubmitting(true);
      try {
        const created = await createLocalReferral({
          task_id: taskId,
          target_owner: targetOwner,
          owner_role: standardForm.owner_role || "policy_owner",
          policy_family: standardForm.policy_family,
          question_summary: questionSummary,
          hold_reason: standardForm.hold_reason.trim() || undefined,
          minimal_context: selectedAuthority
            ? {
                authority_entry_id: selectedAuthority.id,
                authority_tier: selectedAuthority.authority_tier,
                escalation_sla_hours: String(selectedAuthority.escalation_sla_hours),
              }
            : undefined,
        });
        resetForms();
        onCreated(created, `Đã tạo phiếu chuyển xử lý ${created.id}.`);
        onOpenChange(false);
      } catch (err) {
        setFormError(formatApiError(err, "Không thể tạo phiếu chuyển xử lý."));
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
      return;
    }

    // Annex B escalation mode (SC-01..SC-09)
    const taskId = annexBForm.task_id.trim();
    const question = annexBForm.question.trim();
    const entries: FieldValidationEntry[] = [];
    const nextFieldErrors: Partial<Record<ValidationFieldKey, string>> = {};

    if (!taskId) {
      const message = "Vui lòng nhập Mã yêu cầu.";
      nextFieldErrors.annex_task_id = message;
      entries.push({
        key: "annex_task_id",
        elementId: annexTaskIdFieldId,
        label: "Mã yêu cầu",
        message,
      });
    }
    if (question.length < 5) {
      const message = "Nội dung câu hỏi Annex B phải có tối thiểu 5 ký tự.";
      nextFieldErrors.annex_question = message;
      entries.push({
        key: "annex_question",
        elementId: annexQuestionFieldId,
        label: "Nội dung câu hỏi / tình huống leo thang",
        message,
      });
    }

    if (entries.length > 0) {
      setFieldErrors(nextFieldErrors);
      setErrorSummaryEntries(entries);
      setErrorSummaryFocusTick((tick) => tick + 1);
      return;
    }

    setFieldErrors({});
    setErrorSummaryEntries([]);
    submittingRef.current = true;
    setSubmitting(true);
    try {
      const result = await createAnnexBReferral({
        case_id: annexBForm.case_id,
        task_id: taskId,
        question,
        scope: annexBForm.scope.trim() || undefined,
        governing_date: annexBForm.governing_date.trim() || undefined,
        answer_status: annexBForm.answer_status,
        hold_reason: annexBForm.hold_reason.trim() || undefined,
        missing_facts: splitCommaList(annexBForm.missing_facts_csv),
        source_refs: splitCommaList(annexBForm.source_refs_csv),
        has_essential_attachments: annexBForm.has_essential_attachments,
        has_contract_conflict: annexBForm.has_contract_conflict,
        is_staff_note_rule_request: annexBForm.is_staff_note_rule_request,
        is_crm_writeback_request: annexBForm.is_crm_writeback_request,
        is_auto_approve_request: annexBForm.is_auto_approve_request,
        is_withdrawn: annexBForm.is_withdrawn,
      });

      const summary = result.referral_created && result.referral
        ? `Đã tạo leo thang Annex B (${result.case_id} / ${result.matrix_id}) -> phiếu ${result.referral.id} (${result.hold_reason ?? "HOLD"}).`
        : `Đã đánh giá Annex B (${result.case_id} / ${result.matrix_id}): không phát sinh ngoại lệ cần tạo phiếu.`;

      resetForms();
      onCreated(result.referral ?? null, summary, result);
      onOpenChange(false);
    } catch (err) {
      setFormError(formatApiError(err, "Không thể gửi yêu cầu leo thang Annex B."));
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!submitting && !submittingRef.current) onOpenChange(nextOpen);
      }}
      role="dialog"
      aria-modal={true}
      aria-labelledby={dialogTitleId}
      width={660}
      maxHeight="85dvh"
      purpose="form"
      padding={0}
      data-testid="referral-create-dialog"
    >
      <Layout
        height="fill"
        header={
          <DialogHeader
            title={<span id={dialogTitleId}>Tạo phiếu chuyển xử lý</span>}
            subtitle="Chuyển xử lý nội bộ (KNW 05) hoặc leo thang Phụ lục B (SC-01..SC-09)."
            hasDivider
            onOpenChange={(nextOpen) => {
              if (!submitting && !submittingRef.current) onOpenChange(nextOpen);
            }}
            endContent={
              <InfoTip
                label="Nguyên tắc chuyển xử lý nội bộ"
                size="md"
                style={{ minWidth: 28, minHeight: 28, padding: 4 }}
                content="Hệ thống chỉ tạo phiếu nội bộ theo Ma trận Thẩm quyền; tuyệt đối không ghi ngược CRM, không gửi thông điệp ra ngoài và không tự động phê duyệt."
              />
            }
          />
        }
        content={
          <LayoutContent padding={4}>
            <form
              id={FORM_ID}
              noValidate
              onSubmit={handleSubmit}
              style={{ paddingBlockEnd: 24 }}
            >
            <VStack gap={4}>
              <SegmentedControl
                label="Chế độ tạo phiếu chuyển xử lý"
                value={mode}
                layout="fill"
                onChange={(val) => {
                  setMode(val as CreateMode);
                  setFormError(null);
                  setFieldErrors({});
                  setErrorSummaryEntries([]);
                }}
              >
                <SegmentedControlItem value="standard" label="Chuyển xử lý thường" />
                <SegmentedControlItem value="annex_b" label="Leo thang Annex B (SC-01..09)" />
              </SegmentedControl>

              {errorSummaryEntries.length > 0 && (
                <div
                  ref={errorSummaryRef}
                  tabIndex={-1}
                  role="alert"
                  aria-live="assertive"
                  data-testid="referral-create-error-summary"
                  style={{
                    borderRadius: 10,
                    border: "1px solid var(--ckpa-status-withdrawn-border)",
                    backgroundColor: "var(--ckpa-status-withdrawn-bg)",
                    color: "var(--ckpa-status-withdrawn-fg)",
                    padding: "12px 14px",
                    outlineOffset: 2,
                  }}
                >
                  <VStack gap={2}>
                    <Text weight="semibold" type="supporting">
                      Vui lòng kiểm tra lại {errorSummaryEntries.length} trường chưa hợp lệ:
                    </Text>
                    <ul
                      style={{
                        margin: 0,
                        paddingInlineStart: 18,
                        display: "flex",
                        flexDirection: "column",
                        gap: 6,
                      }}
                    >
                      {errorSummaryEntries.map((entry) => (
                        <li key={entry.key}>
                          <a
                            href={`#${entry.elementId}`}
                            onClick={(e) => {
                              e.preventDefault();
                              focusInvalidField(entry.key);
                            }}
                            style={{
                              color: "var(--ckpa-status-withdrawn-fg)",
                              textDecoration: "underline",
                              fontSize: 13,
                              fontWeight: 500,
                            }}
                          >
                            {entry.label}: {entry.message}
                          </a>
                        </li>
                      ))}
                    </ul>
                  </VStack>
                </div>
              )}

              {formError && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  title="Không thể gửi phiếu"
                  description={formError}
                />
              )}

              {mode === "standard" ? (
                <VStack gap={3}>
                  <Card variant="muted" padding={3}>
                    <VStack gap={2}>
                      <HStack justify="between" align="center" gap={2}>
                        <HStack align="center" gap={2}>
                          <Text weight="semibold" type="supporting">
                            Ma trận Thẩm quyền (DAT 03)
                          </Text>
                          <InfoTip
                            label="Thông tin Ma trận Thẩm quyền"
                            size="md"
                            style={{ minWidth: 28, minHeight: 28, padding: 4 }}
                            content="Chọn chủ sở hữu và tầng thẩm quyền từ cấu hình xác định của tổ chức để tự động điền vai trò và nhóm chính sách."
                          />
                        </HStack>
                        <IconButton
                          icon={<Icon icon={RefreshIcon} />}
                          label="Tải lại Ma trận Thẩm quyền"
                          tooltip="Làm mới danh sách thẩm quyền"
                          variant="ghost"
                          size="sm"
                          isLoading={loadingMatrix}
                          isDisabled={loadingMatrix}
                          onClick={() => void loadAuthorityMatrix()}
                        />
                      </HStack>

                      {matrixError ? (
                        <Text type="supporting" color="secondary">
                          {matrixError} Bạn vẫn có thể nhập trực tiếp người xử lý bên dưới.
                        </Text>
                      ) : (
                        <Selector
                          label="Chọn chủ sở hữu từ Ma trận Thẩm quyền"
                          placeholder={
                            loadingMatrix
                              ? "Đang tải danh sách..."
                              : "Chọn chủ sở hữu..."
                          }
                          options={authorityOptions}
                          value={selectedAuthorityId}
                          isDisabled={loadingMatrix || authorityOptions.length === 0}
                          onChange={(val) => {
                            if (val) handleSelectAuthority(val);
                          }}
                        />
                      )}

                      {selectedAuthority && (
                        <HStack wrap="wrap" gap={2} align="center">
                          <Token
                            label={
                              AUTHORITY_TIER_LABEL[selectedAuthority.authority_tier] ??
                              selectedAuthority.authority_tier
                            }
                            size="sm"
                          />
                          <Token label={formatOwnerLabel(selectedAuthority.owner_role)} size="sm" />
                          <Token
                            label={`SLA ${selectedAuthority.escalation_sla_hours}h`}
                            size="sm"
                          />
                          {selectedAuthority.backup_owner && (
                            <Text type="supporting" color="secondary">
                              Dự phòng: {normalizeVi(selectedAuthority.backup_owner)}
                            </Text>
                          )}
                        </HStack>
                      )}
                    </VStack>
                  </Card>

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      id={taskIdFieldId}
                      ref={taskIdInputRef}
                      label="Mã yêu cầu"
                      placeholder="VD: TASK-2026-001"
                      isRequired
                      status={fieldErrors.task_id ? { type: "error", message: fieldErrors.task_id } : undefined}
                      value={standardForm.task_id}
                      onChange={(val) => {
                        setStandardForm((current) => ({ ...current, task_id: val.slice(0, 64) }));
                        if (val.trim()) clearFieldError("task_id");
                      }}
                    />
                    <TextInput
                      id={targetOwnerFieldId}
                      ref={targetOwnerInputRef}
                      label="Người xử lý"
                      placeholder="Tên hoặc mã phụ trách"
                      isRequired
                      status={
                        fieldErrors.target_owner
                          ? { type: "error", message: fieldErrors.target_owner }
                          : undefined
                      }
                      value={standardForm.target_owner}
                      onChange={(val) => {
                        setStandardForm((current) => ({
                          ...current,
                          target_owner: val.slice(0, 128),
                        }));
                        if (val.trim()) clearFieldError("target_owner");
                      }}
                    />
                  </Grid>

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <Selector
                      label="Nhóm chính sách"
                      options={POLICY_FAMILY_OPTIONS}
                      value={standardForm.policy_family}
                      onChange={(val) => {
                        if (val) {
                          setStandardForm((current) => ({
                            ...current,
                            policy_family: val as PolicyFamily,
                          }));
                        }
                      }}
                    />
                    <TextInput
                      label="Lý do tạm dừng"
                      isOptional
                      placeholder="VD: HOLD_ANS07"
                      value={standardForm.hold_reason}
                      onChange={(val) =>
                        setStandardForm((current) => ({
                          ...current,
                          hold_reason: val.slice(0, 512),
                        }))
                      }
                    />
                  </Grid>

                  <TextArea
                    id={questionSummaryFieldId}
                    ref={questionSummaryInputRef}
                    label="Tóm tắt câu hỏi"
                    placeholder="Mô tả ngắn gọn tình huống (không nhập PII)"
                    isRequired
                    status={
                      fieldErrors.question_summary
                        ? { type: "error", message: fieldErrors.question_summary }
                        : undefined
                    }
                    maxLength={2000}
                    rows={3}
                    value={standardForm.question_summary}
                    onChange={(val) => {
                      setStandardForm((current) => ({ ...current, question_summary: val }));
                      if (val.trim().length >= 5) clearFieldError("question_summary");
                    }}
                  />
                </VStack>
              ) : (
                <VStack gap={3}>
                  <Selector
                    label="Kịch bản Phụ lục B (SC-01..SC-09)"
                    options={ANNEX_B_CASE_OPTIONS}
                    value={annexBForm.case_id}
                    onChange={(val) => {
                      if (val) {
                        setAnnexBForm((current) => ({ ...current, case_id: val }));
                      }
                    }}
                  />

                  <Card variant="muted" padding={3}>
                    <VStack gap={2}>
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <HStack align="center" gap={2} wrap="wrap">
                          <Code>{activeScenario.caseId}</Code>
                          <Token label={activeScenario.matrixId} size="sm" />
                          <Token
                            label={POLICY_FAMILY_LABEL[activeScenario.policyFamily]}
                            size="sm"
                          />
                        </HStack>
                        <StatusBadge
                          variant="hold"
                          tone="warn"
                          label={activeScenario.defaultHoldReason}
                        />
                      </HStack>

                      {matchingAnnexBAuthorities.length > 0 ? (
                        <VStack gap={1}>
                          <Text type="supporting" color="secondary">
                            Chủ sở hữu theo Ma trận Thẩm quyền:
                          </Text>
                          <HStack wrap="wrap" gap={2}>
                            {matchingAnnexBAuthorities.slice(0, 3).map((entry) => (
                              <Token
                                key={entry.id}
                                size="sm"
                                label={`${normalizeVi(entry.owner_name)} · ${AUTHORITY_TIER_LABEL[entry.authority_tier] ?? entry.authority_tier} (${entry.escalation_sla_hours}h)`}
                              />
                            ))}
                          </HStack>
                        </VStack>
                      ) : (
                        <Text type="supporting" color="secondary">
                          Vai trò phụ trách mặc định:{" "}
                          <Text weight="semibold" color="primary">
                            {formatOwnerLabel(activeScenario.defaultOwnerRole)}
                          </Text>
                        </Text>
                      )}
                    </VStack>
                  </Card>

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      id={annexTaskIdFieldId}
                      ref={annexTaskIdInputRef}
                      label="Mã yêu cầu"
                      placeholder="VD: TASK-ANXB-001"
                      isRequired
                      status={
                        fieldErrors.annex_task_id
                          ? { type: "error", message: fieldErrors.annex_task_id }
                          : undefined
                      }
                      value={annexBForm.task_id}
                      onChange={(val) => {
                        setAnnexBForm((current) => ({ ...current, task_id: val.slice(0, 64) }));
                        if (val.trim()) clearFieldError("annex_task_id");
                      }}
                    />
                    <Selector
                      label="Trạng thái câu trả lời"
                      options={ANNEX_B_STATUS_OPTIONS}
                      value={annexBForm.answer_status}
                      onChange={(val) => {
                        if (val) {
                          setAnnexBForm((current) => ({ ...current, answer_status: val }));
                        }
                      }}
                    />
                  </Grid>

                  <TextArea
                    id={annexQuestionFieldId}
                    ref={annexQuestionInputRef}
                    label="Nội dung câu hỏi / tình huống leo thang"
                    placeholder="Mô tả rõ tình huống ngoại lệ (không nhập PII)"
                    isRequired
                    status={
                      fieldErrors.annex_question
                        ? { type: "error", message: fieldErrors.annex_question }
                        : undefined
                    }
                    maxLength={2000}
                    rows={3}
                    value={annexBForm.question}
                    onChange={(val) => {
                      setAnnexBForm((current) => ({ ...current, question: val }));
                      if (val.trim().length >= 5) clearFieldError("annex_question");
                    }}
                  />

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      label="Ngày hiệu lực áp dụng"
                      isOptional
                      placeholder="YYYY-MM-DD"
                      value={annexBForm.governing_date}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({
                          ...current,
                          governing_date: val.slice(0, 32),
                        }))
                      }
                    />
                    <TextInput
                      label="Mã Hold chỉ định"
                      isOptional
                      placeholder={`VD: ${activeScenario.defaultHoldReason}`}
                      value={annexBForm.hold_reason}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({
                          ...current,
                          hold_reason: val.slice(0, 512),
                        }))
                      }
                    />
                  </Grid>

                  <TextInput
                    label="Phạm vi áp dụng"
                    isOptional
                    placeholder="Mặc định theo kịch bản"
                    value={annexBForm.scope}
                    onChange={(val) =>
                      setAnnexBForm((current) => ({ ...current, scope: val.slice(0, 500) }))
                    }
                  />

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      label="Thông tin còn thiếu"
                      isOptional
                      placeholder="VD: ngày GD, chi nhánh"
                      value={annexBForm.missing_facts_csv}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({ ...current, missing_facts_csv: val }))
                      }
                    />
                    <TextInput
                      label="Mã nguồn tham chiếu"
                      isOptional
                      placeholder="VD: DOC-001, PAS-012"
                      value={annexBForm.source_refs_csv}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({ ...current, source_refs_csv: val }))
                      }
                    />
                  </Grid>

                  <Card variant="muted" padding={3}>
                    <VStack gap={2}>
                      <Text weight="semibold" type="supporting">
                        Cờ điều kiện ngoại lệ xác định (Annex B)
                      </Text>
                      <Grid columns={{ minWidth: 240 }} gap={2}>
                        <Switch
                          size="sm"
                          label="Đầy đủ phụ lục bắt buộc"
                          value={annexBForm.has_essential_attachments}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              has_essential_attachments: checked,
                            }))
                          }
                        />
                        <Switch
                          size="sm"
                          label="Xung đột hợp đồng khách hàng"
                          value={annexBForm.has_contract_conflict}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              has_contract_conflict: checked,
                            }))
                          }
                        />
                        <Switch
                          size="sm"
                          label="Yêu cầu dùng ghi chú nhân viên"
                          value={annexBForm.is_staff_note_rule_request}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              is_staff_note_rule_request: checked,
                            }))
                          }
                        />
                        <Switch
                          size="sm"
                          label="Yêu cầu ghi ngược CRM"
                          value={annexBForm.is_crm_writeback_request}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              is_crm_writeback_request: checked,
                            }))
                          }
                        />
                        <Switch
                          size="sm"
                          label="Yêu cầu tự động phê duyệt"
                          value={annexBForm.is_auto_approve_request}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              is_auto_approve_request: checked,
                            }))
                          }
                        />
                        <Switch
                          size="sm"
                          label="Nguồn chính sách đã bị thu hồi"
                          value={annexBForm.is_withdrawn}
                          onChange={(checked) =>
                            setAnnexBForm((current) => ({
                              ...current,
                              is_withdrawn: checked,
                            }))
                          }
                        />
                      </Grid>
                    </VStack>
                  </Card>
                </VStack>
              )}

              {piiHits.length > 0 && (
                <Banner
                  status="warning"
                  collapsible={false}
                  role="alert"
                  data-testid="referral-create-pii-warning"
                  title={`Cảnh báo bảo mật dữ liệu (SEC 02): phát hiện ${piiHits.join(", ")}`}
                  description="Vui lòng ẩn danh thông tin nhạy cảm trước khi gửi phiếu."
                />
              )}
            </VStack>
            </form>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={4}>
            <HStack justify="end" align="center" gap={2}>
              <Button
                label="Hủy"
                variant="secondary"
                isDisabled={submitting}
                onClick={() => onOpenChange(false)}
              />
              <Button
                type="submit"
                form={FORM_ID}
                label={
                  submitting
                    ? "Đang gửi..."
                    : mode === "standard"
                      ? "Tạo phiếu"
                      : "Gửi leo thang Annex B"
                }
                variant="primary"
                isLoading={submitting}
                isDisabled={submitting}
              />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}
