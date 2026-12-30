"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxList, CheckboxListItem } from "@astryxdesign/core/CheckboxList";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";

import {
  createIdentityUser,
  formatApiError,
  updateIdentityUser,
  updateIdentityUserRoles,
} from "../../../../lib/api";
import type { IdentityUserItem, SystemUserRole } from "../../../../types/answer";

const ALL_SYSTEM_ROLES: { value: SystemUserRole; label: string; description: string }[] = [
  { value: "reader", label: "reader · Nhân viên tra cứu", description: "Hỏi đáp chính sách, bằng chứng, chuyển tuyến" },
  { value: "policy_owner", label: "policy_owner · Chủ sở hữu chính sách", description: "Duyệt vòng đời, thu hồi khẩn cấp, xử lý chuyển tuyến" },
  { value: "steward", label: "steward · Quản lý tri thức", description: "Nạp CSV, xử lý Quarantine, xuất curation" },
  { value: "referral_handler", label: "referral_handler · Xử lý chuyển tuyến", description: "Tiếp nhận và đóng phiếu Local & Annex B" },
  { value: "administrator", label: "administrator · Quản trị hệ thống", description: "Quản trị tài khoản, vận hành & OPS 05/06/08" },
  { value: "privacy_security_owner", label: "privacy_security_owner · Quyền riêng tư & Bảo mật", description: "Kiểm toán Audit Log, IAM & xuất bàn giao mở" },
  { value: "independent_evaluator", label: "independent_evaluator · Đánh giá độc lập (S4)", description: "Chạy đánh giá Chinese Wall (không được kiêm vai trò khác)" },
];

const COMPATIBLE_COMBINED_PAIRS: readonly [SystemUserRole, SystemUserRole][] = [
  ["reader", "policy_owner"],
  ["reader", "steward"],
  ["policy_owner", "referral_handler"],
  ["steward", "referral_handler"],
  ["administrator", "privacy_security_owner"],
];

const DIALOG_WIDTH = "min(600px, calc(100vw - 24px))";
const SCROLL_CONTENT_STYLE = { overscrollBehavior: "contain" } as const;

function validateCompatibleRolesClient(roles: SystemUserRole[]): {
  valid: boolean;
  reason?: string;
} {
  const unique = Array.from(new Set(roles));
  if (unique.length === 0) {
    return { valid: false, reason: "Phải chọn ít nhất 1 vai trò RBAC." };
  }
  if (unique.includes("independent_evaluator") && unique.length > 1) {
    return {
      valid: false,
      reason:
        "Vi phạm SoD (RULE-11-05): vai trò independent_evaluator (S4) không được kết hợp với bất kỳ vai trò nào khác.",
    };
  }
  if (unique.length === 1) return { valid: true };
  if (
    unique.length === 2 &&
    COMPATIBLE_COMBINED_PAIRS.some(([a, b]) => unique.includes(a) && unique.includes(b))
  ) {
    return { valid: true };
  }
  return {
    valid: false,
    reason:
      "Tổ hợp vai trò không nằm trong ma trận tương thích RULE-11-04 (chỉ hỗ trợ 1 vai trò hoặc 5 cặp kiêm nhiệm chuẩn).",
  };
}

function defaultAudiencesForRoles(roles: SystemUserRole[]): string {
  return Array.from(new Set<string>(["reader", ...roles])).sort().join(", ");
}

function parseAudiencesInput(raw: string, roles: SystemUserRole[]): string[] {
  const tokens = raw
    .split(/[,;]/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
  return Array.from(new Set<string>(["reader", ...roles, ...tokens])).sort();
}

interface IamUserDialogsProps {
  formOpen: boolean;
  editingUser: IdentityUserItem | null;
  onFormClose: () => void;
  rolesOpen: boolean;
  rolesTarget: IdentityUserItem | null;
  onRolesClose: () => void;
  onSaved: (message: string) => void | Promise<void>;
}

/** Lazy-loaded IAM Create/Edit Profile and RBAC Roles dialogs with RULE-11-04/05 SoD checks. */
export function IamUserDialogs({
  formOpen,
  editingUser,
  onFormClose,
  rolesOpen,
  rolesTarget,
  onRolesClose,
  onSaved,
}: IamUserDialogsProps) {
  const [formUserId, setFormUserId] = useState(() => editingUser?.user_id ?? "");
  const [formEmail, setFormEmail] = useState(() => editingUser?.email ?? "");
  const [formFullName, setFormFullName] = useState(() => editingUser?.full_name ?? "");
  const [formCompany, setFormCompany] = useState(() => editingUser?.company ?? "SN");
  const [formBranch, setFormBranch] = useState(() => editingUser?.branch ?? "all");
  const [formDepartment, setFormDepartment] = useState(() => editingUser?.department ?? "crm");
  const [formRoles, setFormRoles] = useState<SystemUserRole[]>(
    () => editingUser?.roles ?? ["reader"]
  );
  const [formAudiences, setFormAudiences] = useState(
    () => editingUser?.allowed_audiences.join(", ") ?? "reader"
  );
  const [formReason, setFormReason] = useState("");
  const [formBusy, setFormBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const [rolesSelected, setRolesSelected] = useState<SystemUserRole[]>(
    () => rolesTarget?.roles ?? []
  );
  const [rolesAudiences, setRolesAudiences] = useState(
    () => rolesTarget?.allowed_audiences.join(", ") ?? ""
  );
  const [rolesReason, setRolesReason] = useState("");
  const [rolesBusy, setRolesBusy] = useState(false);
  const [rolesError, setRolesError] = useState<string | null>(null);

  useEffect(() => {
    if (!formOpen) return;
    setFormUserId(editingUser?.user_id ?? "");
    setFormEmail(editingUser?.email ?? "");
    setFormFullName(editingUser?.full_name ?? "");
    setFormCompany(editingUser?.company ?? "SN");
    setFormBranch(editingUser?.branch ?? "all");
    setFormDepartment(editingUser?.department ?? "crm");
    setFormRoles(editingUser?.roles ?? ["reader"]);
    setFormAudiences(editingUser ? editingUser.allowed_audiences.join(", ") : "reader");
    setFormReason("");
    setFormError(null);
  }, [editingUser, formOpen]);

  useEffect(() => {
    if (!rolesOpen || !rolesTarget) return;
    setRolesSelected(rolesTarget.roles);
    setRolesAudiences(rolesTarget.allowed_audiences.join(", "));
    setRolesReason("");
    setRolesError(null);
  }, [rolesOpen, rolesTarget]);

  const createSodCheck = useMemo(() => validateCompatibleRolesClient(formRoles), [formRoles]);
  const editSodCheck = useMemo(() => validateCompatibleRolesClient(rolesSelected), [rolesSelected]);

  const canSubmitForm =
    !formBusy &&
    (Boolean(editingUser) || (Boolean(formUserId.trim()) && createSodCheck.valid)) &&
    Boolean(formEmail.trim()) &&
    Boolean(formFullName.trim());

  const handleFormOpenChange = (open: boolean) => {
    if (!open && !formBusy) onFormClose();
  };

  const handleRolesOpenChange = (open: boolean) => {
    if (!open && !rolesBusy) onRolesClose();
  };

  async function handleFormSubmit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    if (formBusy) return;
    if (!editingUser && !createSodCheck.valid) {
      setFormError(createSodCheck.reason ?? "Tổ hợp vai trò không hợp lệ.");
      return;
    }
    if (!canSubmitForm) return;

    setFormBusy(true);
    setFormError(null);
    try {
      let successMessage: string;
      if (editingUser) {
        await updateIdentityUser(editingUser.user_id, {
          email: formEmail.trim().toLowerCase(),
          full_name: formFullName.trim(),
          company: formCompany.trim(),
          branch: formBranch.trim(),
          department: formDepartment.trim(),
          reason: formReason.trim() || undefined,
        });
        successMessage = `Đã cập nhật thông tin tài khoản ${editingUser.user_id}.`;
      } else {
        const trimmedUserId = formUserId.trim();
        await createIdentityUser({
          user_id: trimmedUserId,
          email: formEmail.trim().toLowerCase(),
          full_name: formFullName.trim(),
          company: formCompany.trim() || "SN",
          branch: formBranch.trim() || "all",
          department: formDepartment.trim() || "crm",
          roles: formRoles,
          allowed_audiences: parseAudiencesInput(formAudiences, formRoles),
          reason: formReason.trim() || undefined,
        });
        successMessage = `Đã tạo tài khoản ${trimmedUserId} vào PostgreSQL IAM.`;
      }
      onFormClose();
      await onSaved(successMessage);
    } catch (err) {
      setFormError(formatApiError(err, "Không thể lưu tài khoản IAM."));
    } finally {
      setFormBusy(false);
    }
  }

  async function handleRolesSubmit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    if (!rolesTarget || rolesBusy) return;
    if (!editSodCheck.valid) {
      setRolesError(editSodCheck.reason ?? "Tổ hợp vai trò không hợp lệ.");
      return;
    }

    setRolesBusy(true);
    setRolesError(null);
    try {
      const targetUserId = rolesTarget.user_id;
      await updateIdentityUserRoles(targetUserId, {
        roles: rolesSelected,
        allowed_audiences: parseAudiencesInput(rolesAudiences, rolesSelected),
        reason: rolesReason.trim() || undefined,
      });
      onRolesClose();
      await onSaved(
        `Đã cập nhật quyền cho ${targetUserId} và thu hồi phiên đăng nhập cũ tức thời.`
      );
    } catch (err) {
      setRolesError(formatApiError(err, "Không thể cập nhật vai trò RBAC."));
    } finally {
      setRolesBusy(false);
    }
  }

  return (
    <>
      <Dialog
        isOpen={formOpen}
        onOpenChange={handleFormOpenChange}
        width={DIALOG_WIDTH}
        purpose="form"
        aria-label={editingUser ? "Cập nhật thông tin tài khoản" : "Tạo tài khoản IAM mới"}
      >
        <Layout
          header={
            <DialogHeader
              title={
                editingUser ? `Cập nhật tài khoản: ${editingUser.user_id}` : "Tạo tài khoản IAM mới"
              }
              subtitle="Không lưu mật khẩu nội bộ — xác thực qua OIDC/SSO (SEC 01)."
              onOpenChange={formBusy ? undefined : handleFormOpenChange}
              hasDivider
            />
          }
          content={
            <LayoutContent padding={4} style={SCROLL_CONTENT_STYLE}>
              <VStack as="form" id="iam-user-form" gap={3} onSubmit={handleFormSubmit}>
                {!editingUser && (
                  <TextInput
                    label="Mã tài khoản (user_id / OIDC sub)"
                    placeholder="vd: p4-staff-sales-03"
                    value={formUserId}
                    isRequired
                    hasAutoFocus
                    autoComplete="off"
                    hasSpellCheck={false}
                    isDisabled={formBusy}
                    onChange={(v) => { setFormUserId(v.trim()); setFormError(null); }}
                  />
                )}
                <TextInput
                  type="email"
                  label="Email doanh nghiệp"
                  placeholder="name@songnhat.vn"
                  value={formEmail}
                  isRequired
                  hasAutoFocus={Boolean(editingUser)}
                  autoComplete="off"
                  hasSpellCheck={false}
                  isDisabled={formBusy}
                  onChange={(v) => { setFormEmail(v); setFormError(null); }}
                />
                <TextInput
                  label="Họ và tên"
                  placeholder="Nguyễn Văn A"
                  value={formFullName}
                  isRequired
                  isDisabled={formBusy}
                  onChange={(v) => { setFormFullName(v); setFormError(null); }}
                />
                <Grid columns={{ minWidth: 160 }} gap={2}>
                  <TextInput
                    label="Công ty"
                    value={formCompany}
                    isDisabled={formBusy}
                    onChange={(v) => { setFormCompany(v); setFormError(null); }}
                  />
                  <TextInput
                    label="Chi nhánh"
                    value={formBranch}
                    isDisabled={formBusy}
                    onChange={(v) => { setFormBranch(v); setFormError(null); }}
                  />
                  <TextInput
                    label="Phòng ban"
                    value={formDepartment}
                    isDisabled={formBusy}
                    onChange={(v) => { setFormDepartment(v); setFormError(null); }}
                  />
                </Grid>

                {!editingUser && (
                  <>
                    <CheckboxList
                      label="Vai trò RBAC"
                      value={formRoles}
                      isRequired
                      isDisabled={formBusy}
                      hasDividers
                      status={
                        createSodCheck.valid
                          ? undefined
                          : { type: "error", message: createSodCheck.reason }
                      }
                      onChange={(vals) => {
                        const typed = vals as SystemUserRole[];
                        setFormRoles(typed);
                        setFormAudiences(defaultAudiencesForRoles(typed));
                        setFormError(null);
                      }}
                    >
                      {ALL_SYSTEM_ROLES.map((item) => (
                        <CheckboxListItem
                          key={item.value}
                          value={item.value}
                          label={item.label}
                          description={item.description}
                        />
                      ))}
                    </CheckboxList>

                    <TextInput
                      label="Phạm vi Audience (phân tách bằng dấu phẩy)"
                      value={formAudiences}
                      autoComplete="off"
                      hasSpellCheck={false}
                      isDisabled={formBusy}
                      onChange={(v) => { setFormAudiences(v); setFormError(null); }}
                    />
                  </>
                )}

                <TextInput
                  label="Lý do / Ghi chú kiểm toán (SEC 08)"
                  placeholder="Ghi nhận nguyên nhân cấp hoặc cập nhật tài khoản..."
                  value={formReason}
                  isDisabled={formBusy}
                  onChange={(v) => { setFormReason(v); setFormError(null); }}
                />

                {formError && (
                  <Banner
                    status="error"
                    collapsible={false}
                    role="alert"
                    title="Không thể lưu"
                    description={formError}
                  />
                )}
              </VStack>
            </LayoutContent>
          }
          footer={
            <LayoutFooter hasDivider padding={3}>
              <HStack justify="end" gap={2}>
                <Button label="Hủy" variant="secondary" isDisabled={formBusy} onClick={onFormClose} />
                <Button
                  type="submit"
                  form="iam-user-form"
                  label={formBusy ? "Đang lưu..." : editingUser ? "Lưu thay đổi" : "Tạo tài khoản"}
                  variant="primary"
                  isLoading={formBusy}
                  isDisabled={!canSubmitForm}
                />
              </HStack>
            </LayoutFooter>
          }
        />
      </Dialog>

      <Dialog
        isOpen={rolesOpen}
        onOpenChange={handleRolesOpenChange}
        width={DIALOG_WIDTH}
        purpose="form"
        aria-label="Phân quyền RBAC"
      >
        <Layout
          header={
            <DialogHeader
              title={`Cập nhật vai trò RBAC: ${rolesTarget?.user_id ?? ""}`}
              subtitle="Lưu thay đổi sẽ thu hồi phiên JWT hiện tại của người dùng này ngay lập tức (INV-06)."
              onOpenChange={rolesBusy ? undefined : handleRolesOpenChange}
              hasDivider
            />
          }
          content={
            <LayoutContent padding={4} style={SCROLL_CONTENT_STYLE}>
              <VStack as="form" id="iam-roles-form" gap={3} onSubmit={handleRolesSubmit}>
                <CheckboxList
                  label="Chọn vai trò RBAC"
                  value={rolesSelected}
                  isRequired
                  isDisabled={rolesBusy}
                  hasDividers
                  status={
                    editSodCheck.valid
                      ? undefined
                      : { type: "error", message: editSodCheck.reason }
                  }
                  onChange={(vals) => {
                    const typed = vals as SystemUserRole[];
                    setRolesSelected(typed);
                    setRolesAudiences(defaultAudiencesForRoles(typed));
                    setRolesError(null);
                  }}
                >
                  {ALL_SYSTEM_ROLES.map((item) => (
                    <CheckboxListItem
                      key={item.value}
                      value={item.value}
                      label={item.label}
                      description={item.description}
                    />
                  ))}
                </CheckboxList>

                <TextInput
                  label="Phạm vi Audience"
                  value={rolesAudiences}
                  hasAutoFocus
                  autoComplete="off"
                  hasSpellCheck={false}
                  isDisabled={rolesBusy}
                  onChange={(v) => { setRolesAudiences(v); setRolesError(null); }}
                />

                <TextInput
                  label="Lý do phân quyền (SEC 08)"
                  value={rolesReason}
                  isDisabled={rolesBusy}
                  onChange={(v) => { setRolesReason(v); setRolesError(null); }}
                />

                {rolesError && (
                  <Banner
                    status="error"
                    collapsible={false}
                    role="alert"
                    title="Không thể cập nhật vai trò"
                    description={rolesError}
                  />
                )}
              </VStack>
            </LayoutContent>
          }
          footer={
            <LayoutFooter hasDivider padding={3}>
              <HStack justify="end" gap={2}>
                <Button label="Hủy" variant="secondary" isDisabled={rolesBusy} onClick={onRolesClose} />
                <Button
                  type="submit"
                  form="iam-roles-form"
                  label={rolesBusy ? "Đang cập nhật..." : "Lưu phân quyền"}
                  variant="primary"
                  isLoading={rolesBusy}
                  isDisabled={rolesBusy || !editSodCheck.valid}
                />
              </HStack>
            </LayoutFooter>
          }
        />
      </Dialog>
    </>
  );
}

export default IamUserDialogs;
