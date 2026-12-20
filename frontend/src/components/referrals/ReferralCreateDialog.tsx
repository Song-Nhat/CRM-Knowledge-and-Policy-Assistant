"use client";

/**
 * ReferralCreateDialog (T021 — US4)
 * Astryx Dialog supporting:
 * - Standard local referral (POST /api/v1/referral)
 * - Annex B escalation SC-01..SC-09 (POST /api/v1/referral/annex-b)
 * - Authority Matrix owner/tier/SLA picker (GET /api/v1/policy/authority-matrix)
 */

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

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
import { detectSuspectedPii, normalizeVi } from "../../lib/format";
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

const POLICY_FAMILY_LABEL: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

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

const OWNER_ROLE_LABEL: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản trị tri thức (Steward)",
  knowledge_steward: "Quản trị tri thức (Steward)",
  referral_handler: "Người xử lý chuyển tiếp",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
};

function formatOwnerRole(role: string): string {
  return OWNER_ROLE_LABEL[role] ?? role;
}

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
  const [mode, setMode] = useState<CreateMode>("standard");
  const [standardForm, setStandardForm] = useState(INITIAL_STANDARD);
  const [annexBForm, setAnnexBForm] = useState(INITIAL_ANNEX_B);
  const [selectedAuthorityId, setSelectedAuthorityId] = useState<string>("");

  const [authorityMatrix, setAuthorityMatrix] = useState<AuthorityEntryResponse[]>([]);
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [matrixError, setMatrixError] = useState<string | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const loadAuthorityMatrix = useCallback(async () => {
    setLoadingMatrix(true);
    setMatrixError(null);
    try {
      const entries = await getAuthorityMatrix();
      setAuthorityMatrix(entries);
    } catch (err) {
      setMatrixError(formatApiError(err, "Không thể tải Ma trận Thẩm quyền."));
    } finally {
      setLoadingMatrix(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    setFormError(null);
    if (authorityMatrix.length === 0 && !loadingMatrix) {
      void loadAuthorityMatrix();
    }
  }, [isOpen, authorityMatrix.length, loadingMatrix, loadAuthorityMatrix]);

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
  }

  function resetForms() {
    setStandardForm(INITIAL_STANDARD);
    setAnnexBForm(INITIAL_ANNEX_B);
    setSelectedAuthorityId("");
    setFormError(null);
  }

  async function handleSubmit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    setFormError(null);

    if (mode === "standard") {
      const taskId = standardForm.task_id.trim();
      const targetOwner = standardForm.target_owner.trim();
      const questionSummary = standardForm.question_summary.trim();
      if (!taskId || !targetOwner || questionSummary.length < 5) {
        setFormError(
          "Vui lòng nhập Mã yêu cầu, Người xử lý và tóm tắt hợp lệ (tối thiểu 5 ký tự)."
        );
        return;
      }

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
        setSubmitting(false);
      }
      return;
    }

    // Annex B escalation mode (SC-01..SC-09)
    const taskId = annexBForm.task_id.trim();
    const question = annexBForm.question.trim();
    if (!taskId || question.length < 5) {
      setFormError("Vui lòng nhập Mã yêu cầu và nội dung câu hỏi Annex B (tối thiểu 5 ký tự).");
      return;
    }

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
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!submitting) onOpenChange(nextOpen);
      }}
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
            title="Tạo phiếu chuyển xử lý"
            subtitle="Chuyển xử lý nội bộ (KNW 05) hoặc leo thang chuẩn Phụ lục B (SC-01..SC-09)."
            hasDivider
            onOpenChange={(nextOpen) => {
              if (!submitting) onOpenChange(nextOpen);
            }}
            endContent={
              <InfoTip
                label="Nguyên tắc chuyển xử lý nội bộ"
                content="Hệ thống chỉ tạo phiếu nội bộ theo Ma trận Thẩm quyền; tuyệt đối không ghi ngược CRM, không gửi thông điệp ra ngoài và không tự động phê duyệt."
              />
            }
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack id={FORM_ID} as="form" gap={4} onSubmit={handleSubmit}>
              <SegmentedControl
                label="Chế độ tạo phiếu chuyển xử lý"
                value={mode}
                layout="fill"
                onChange={(val) => {
                  setMode(val as CreateMode);
                  setFormError(null);
                }}
              >
                <SegmentedControlItem value="standard" label="Chuyển xử lý thường" />
                <SegmentedControlItem value="annex_b" label="Leo thang Annex B (SC-01..09)" />
              </SegmentedControl>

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
                        <HStack align="center" gap={1.5}>
                          <Text weight="semibold" type="supporting">
                            Ma trận Thẩm quyền (DAT 03)
                          </Text>
                          <InfoTip
                            label="Thông tin Ma trận Thẩm quyền"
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
                              ? "Đang tải Ma trận Thẩm quyền..."
                              : "Chọn chủ sở hữu theo tầng thẩm quyền..."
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
                        <HStack wrap="wrap" gap={1.5} align="center">
                          <Token
                            label={
                              AUTHORITY_TIER_LABEL[selectedAuthority.authority_tier] ??
                              selectedAuthority.authority_tier
                            }
                            size="sm"
                          />
                          <Token label={formatOwnerRole(selectedAuthority.owner_role)} size="sm" />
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
                      label="Mã yêu cầu"
                      placeholder="Ví dụ: TASK-2026-001"
                      isRequired
                      value={standardForm.task_id}
                      onChange={(val) =>
                        setStandardForm((current) => ({ ...current, task_id: val.slice(0, 64) }))
                      }
                    />
                    <TextInput
                      label="Người xử lý"
                      placeholder="Tên chủ sở hữu hoặc mã người phụ trách"
                      isRequired
                      value={standardForm.target_owner}
                      onChange={(val) =>
                        setStandardForm((current) => ({
                          ...current,
                          target_owner: val.slice(0, 128),
                        }))
                      }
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
                      label="Lý do tạm dừng (Hold reason)"
                      isOptional
                      placeholder="Ví dụ: HOLD_ANS07"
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
                    label="Tóm tắt câu hỏi"
                    placeholder="Mô tả ngắn gọn tình huống cần hỗ trợ (không nhập thông tin cá nhân khách hàng)"
                    isRequired
                    maxLength={2000}
                    rows={3}
                    value={standardForm.question_summary}
                    onChange={(val) =>
                      setStandardForm((current) => ({ ...current, question_summary: val }))
                    }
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
                        <HStack align="center" gap={1.5} wrap="wrap">
                          <Code>{activeScenario.caseId}</Code>
                          <Token label={activeScenario.matrixId} size="sm" />
                          <Token
                            label={POLICY_FAMILY_LABEL[activeScenario.policyFamily]}
                            size="sm"
                          />
                        </HStack>
                        <StatusBadge
                          tone="warn"
                          dot={false}
                          label={activeScenario.defaultHoldReason}
                        />
                      </HStack>

                      {matchingAnnexBAuthorities.length > 0 ? (
                        <VStack gap={1}>
                          <Text type="supporting" color="secondary">
                            Chủ sở hữu theo Ma trận Thẩm quyền:
                          </Text>
                          <HStack wrap="wrap" gap={1.5}>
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
                            {formatOwnerRole(activeScenario.defaultOwnerRole)}
                          </Text>
                        </Text>
                      )}
                    </VStack>
                  </Card>

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      label="Mã yêu cầu"
                      placeholder="Ví dụ: TASK-ANXB-001"
                      isRequired
                      value={annexBForm.task_id}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({ ...current, task_id: val.slice(0, 64) }))
                      }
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
                    label="Nội dung câu hỏi / tình huống leo thang"
                    placeholder="Mô tả rõ tình huống ngoại lệ (tối thiểu 5 ký tự, không nhập PII khách hàng)"
                    isRequired
                    maxLength={2000}
                    rows={3}
                    value={annexBForm.question}
                    onChange={(val) =>
                      setAnnexBForm((current) => ({ ...current, question: val }))
                    }
                  />

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      label="Ngày hiệu lực áp dụng"
                      isOptional
                      placeholder="YYYY-MM-DD (UTC+7)"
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
                      placeholder={`Mặc định: ${activeScenario.defaultHoldReason}`}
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
                    label="Phạm vi áp dụng (Scope)"
                    isOptional
                    placeholder="Để trống để dùng phạm vi chuẩn của kịch bản"
                    value={annexBForm.scope}
                    onChange={(val) =>
                      setAnnexBForm((current) => ({ ...current, scope: val.slice(0, 500) }))
                    }
                  />

                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <TextInput
                      label="Thông tin còn thiếu (cách nhau bởi dấu phẩy)"
                      isOptional
                      placeholder="Ví dụ: ngày giao dịch, mã chi nhánh"
                      value={annexBForm.missing_facts_csv}
                      onChange={(val) =>
                        setAnnexBForm((current) => ({ ...current, missing_facts_csv: val }))
                      }
                    />
                    <TextInput
                      label="Mã nguồn tham chiếu (cách nhau bởi dấu phẩy)"
                      isOptional
                      placeholder="Ví dụ: DOC-001, PAS-012"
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
