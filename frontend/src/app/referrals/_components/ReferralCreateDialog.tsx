"use client";

import { useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { Selector } from "@astryxdesign/core/Selector";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { createLocalReferral, formatApiError } from "../../../lib/api";
import {
  detectSuspectedPii,
  OWNER_ROLE_LABELS_VI,
  POLICY_FAMILY_LABELS_VI,
} from "../../../lib/format";
import type { PolicyFamily, ReferralItem } from "../../../types/answer";

export interface ReferralCreateDialogProps {
  open: boolean;
  onClose: () => void;
  onCreated: (referral: ReferralItem) => void;
}

const POLICY_FAMILIES: PolicyFamily[] = [
  "commercial_quoting_approval",
  "customer_info_handling",
  "service_warranty_routing",
];

const POLICY_FAMILY_OPTIONS = POLICY_FAMILIES.map((family) => ({
  value: family,
  label: POLICY_FAMILY_LABELS_VI[family],
}));

const TARGET_OWNER_ROLES = [
  "policy_owner",
  "steward",
  "administrator",
  "privacy_security_owner",
] as const;

const TARGET_OWNER_OPTIONS = TARGET_OWNER_ROLES.map((role) => ({
  value: role,
  label: OWNER_ROLE_LABELS_VI[role] ?? role,
}));

const DEFAULT_POLICY_FAMILY: PolicyFamily = "commercial_quoting_approval";
const DEFAULT_TARGET_OWNER = "policy_owner";

/** Accessible modal dialog for creating a local referral with hard SEC 02 PII lock. */
export function ReferralCreateDialog({
  open,
  onClose,
  onCreated,
}: ReferralCreateDialogProps) {
  const [taskId, setTaskId] = useState("");
  const [policyFamily, setPolicyFamily] = useState<PolicyFamily>(DEFAULT_POLICY_FAMILY);
  const [targetOwner, setTargetOwner] = useState<string>(DEFAULT_TARGET_OWNER);
  const [summary, setSummary] = useState("");
  const [creating, setCreating] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setTaskId("");
      setPolicyFamily(DEFAULT_POLICY_FAMILY);
      setTargetOwner(DEFAULT_TARGET_OWNER);
      setSummary("");
      setSubmitError(null);
    }
  }, [open]);

  const trimmedTaskId = taskId.trim();
  const trimmedTargetOwner = targetOwner.trim();
  const trimmedSummary = summary.trim();
  const piiHits = detectSuspectedPii(`${taskId} ${summary}`);
  const summaryTooShort = trimmedSummary.length > 0 && trimmedSummary.length < 5;
  const canSubmit =
    !creating &&
    trimmedTaskId.length > 0 &&
    trimmedTargetOwner.length > 0 &&
    trimmedSummary.length >= 5 &&
    trimmedSummary.length <= 2000 &&
    piiHits.length === 0;

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen && !creating) {
      onClose();
    }
  }

  async function handleSubmit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    if (creating) return;
    if (piiHits.length > 0) {
      setSubmitError(
        `Phát hiện thông tin định danh cá nhân (${piiHits.join(", ")}). Vui lòng ẩn danh trước khi gửi phiếu.`
      );
      return;
    }
    if (!trimmedTaskId || !trimmedTargetOwner || trimmedSummary.length < 5) {
      setSubmitError(
        "Vui lòng nhập Mã yêu cầu, Người xử lý và tóm tắt hợp lệ (tối thiểu 5 ký tự)."
      );
      return;
    }
    if (trimmedSummary.length > 2000) {
      setSubmitError("Tóm tắt câu hỏi không được vượt quá 2.000 ký tự.");
      return;
    }

    setCreating(true);
    setSubmitError(null);
    try {
      const referral = await createLocalReferral({
        task_id: trimmedTaskId,
        policy_family: policyFamily,
        target_owner: trimmedTargetOwner,
        owner_role: trimmedTargetOwner,
        question_summary: trimmedSummary,
      });
      onCreated(referral);
      onClose();
    } catch (err) {
      setSubmitError(formatApiError(err, "Không thể tạo phiếu chuyển xử lý."));
    } finally {
      setCreating(false);
    }
  }

  return (
    <Dialog
      isOpen={open}
      onOpenChange={handleOpenChange}
      width="min(560px, calc(100vw - 24px))"
      purpose="form"
      aria-label="Tạo phiếu chuyển xử lý"
      data-testid="referral-create-dialog"
    >
      <Layout
        height="auto"
        header={
          <DialogHeader
            title="Tạo phiếu chuyển xử lý"
            hasDivider
            onOpenChange={creating ? undefined : handleOpenChange}
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack as="form" id="referral-create-form" gap={3} onSubmit={handleSubmit}>
              <TextInput
                label="Mã yêu cầu"
                placeholder="Ví dụ: TASK-2026-001"
                isRequired
                hasAutoFocus
                isDisabled={creating}
                value={taskId}
                onChange={(val) => {
                  setTaskId(val.slice(0, 64));
                  setSubmitError(null);
                }}
              />

              <Grid columns={{ minWidth: 200 }} gap={3}>
                <Selector
                  label="Nhóm chính sách"
                  isRequired
                  options={POLICY_FAMILY_OPTIONS}
                  value={policyFamily}
                  isDisabled={creating}
                  onChange={(val) => {
                    if (val) {
                      setPolicyFamily(val as PolicyFamily);
                      setSubmitError(null);
                    }
                  }}
                />
                <Selector
                  label="Người xử lý"
                  isRequired
                  options={TARGET_OWNER_OPTIONS}
                  value={targetOwner}
                  isDisabled={creating}
                  onChange={(val) => {
                    if (val) {
                      setTargetOwner(val);
                      setSubmitError(null);
                    }
                  }}
                />
              </Grid>

              <TextArea
                label="Tóm tắt câu hỏi"
                placeholder="Mô tả ngắn gọn tình huống cần hỗ trợ (tối thiểu 5 ký tự, không nhập thông tin cá nhân khách hàng)"
                isRequired
                maxLength={2000}
                rows={3}
                isDisabled={creating}
                value={summary}
                onChange={(val) => {
                  setSummary(val);
                  setSubmitError(null);
                }}
                status={
                  summaryTooShort
                    ? {
                        type: "warning",
                        message: "Cần tối thiểu 5 ký tự.",
                      }
                    : undefined
                }
              />

              {piiHits.length > 0 && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid="referral-create-pii-warning"
                  title={`Cảnh báo bảo mật dữ liệu (SEC 02): phát hiện ${piiHits.join(", ")}`}
                  description="Vui lòng ẩn danh thông tin cá nhân khách hàng trước khi gửi phiếu."
                />
              )}

              {submitError && piiHits.length === 0 && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  data-testid="referral-create-error"
                  title="Không thể tạo phiếu chuyển xử lý"
                  description={submitError}
                />
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={4}>
            <HStack justify="end" gap={2}>
              <Button
                label="Hủy"
                variant="secondary"
                isDisabled={creating}
                onClick={onClose}
              />
              <Button
                type="submit"
                form="referral-create-form"
                label={creating ? "Đang gửi…" : "Tạo phiếu"}
                variant="primary"
                isLoading={creating}
                isDisabled={!canSubmit}
              />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}

export default ReferralCreateDialog;
