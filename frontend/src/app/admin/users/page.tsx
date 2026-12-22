"use client";

/**
 * Identity & RBAC User Governance (/admin/users) — Single Source of Truth PostgreSQL IAM.
 * SEC 01 (zero passwords), RULE-11-04/05 (SoD), 20-user cap, anti-lockout, INV-06 revocation.
 * Optimized 5-column table layout eliminates 1341px desktop horizontal overflow.
 */

import { motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CheckboxList, CheckboxListItem } from "@astryxdesign/core/CheckboxList";
import { Code } from "@astryxdesign/core/Code";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { Popover } from "@astryxdesign/core/Popover";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { EditIcon, PlusIcon, RefreshIcon, ShieldIcon, UserIcon } from "../../../components/icons";
import { ConfirmDialog } from "../../../components/ui/ConfirmDialog";
import { EmptyState } from "../../../components/ui/EmptyState";
import { SkeletonTable } from "../../../components/ui/Skeleton";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { useToast } from "../../../components/ui/ToastProvider";
import {
  createIdentityUser,
  formatApiError,
  getStoredUserProfile,
  listIdentityUsers,
  setIdentityUserStatus,
  subscribeAuthChange,
  updateIdentityUser,
  updateIdentityUserRoles,
  type UserProfile,
} from "../../../lib/api";
import { AnimatedNumber, EASE_PRECISION } from "../../../lib/motion";
import type { IdentityUserItem, SystemUserRole } from "../../../types/answer";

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

const ROLE_FILTER_OPTIONS = [
  { value: "all", label: "Tất cả vai trò" },
  ...ALL_SYSTEM_ROLES.map((item) => ({ value: item.value, label: item.label })),
];

const STATUS_FILTER_OPTIONS = [
  { value: "all", label: "Tất cả trạng thái" },
  { value: "active", label: "Đang hoạt động" },
  { value: "inactive", label: "Đã vô hiệu hóa" },
];

const MAX_VISIBLE_AUDIENCES = 2;

function validateCompatibleRolesClient(roles: SystemUserRole[]): { valid: boolean; reason?: string } {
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
  if (unique.length === 1) {
    return { valid: true };
  }
  if (unique.length === 2) {
    const matched = COMPATIBLE_COMBINED_PAIRS.some(
      ([a, b]) => unique.includes(a) && unique.includes(b)
    );
    if (matched) return { valid: true };
  }
  return {
    valid: false,
    reason:
      "Tổ hợp vai trò không nằm trong ma trận tương thích RULE-11-04 (chỉ hỗ trợ 1 vai trò hoặc 5 cặp kiêm nhiệm chuẩn).",
  };
}

function defaultAudiencesForRoles(roles: SystemUserRole[]): string {
  const set = new Set<string>(["reader", ...roles]);
  return Array.from(set).sort().join(", ");
}

function parseAudiencesInput(raw: string, roles: SystemUserRole[]): string[] {
  const tokens = raw
    .split(/[,;]/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
  const set = new Set<string>(["reader", ...roles, ...tokens]);
  return Array.from(set).sort();
}

export default function AdminUsersPage() {
  const { showToast } = useToast();
  const prefersReduced = useReducedMotion();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [users, setUsers] = useState<IdentityUserItem[]>([]);
  const [activeCount, setActiveCount] = useState(0);
  const [maxNamedUsers, setMaxNamedUsers] = useState(20);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive">("all");
  const reqSeqRef = useRef(0);

  // Create / Edit Profile Dialog state
  const [formOpen, setFormOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<IdentityUserItem | null>(null);
  const [formUserId, setFormUserId] = useState("");
  const [formEmail, setFormEmail] = useState("");
  const [formFullName, setFormFullName] = useState("");
  const [formCompany, setFormCompany] = useState("SN");
  const [formBranch, setFormBranch] = useState("all");
  const [formDepartment, setFormDepartment] = useState("crm");
  const [formRoles, setFormRoles] = useState<SystemUserRole[]>(["reader"]);
  const [formAudiences, setFormAudiences] = useState("reader");
  const [formReason, setFormReason] = useState("");
  const [formBusy, setFormBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Edit Roles Dialog state
  const [rolesOpen, setRolesOpen] = useState(false);
  const [rolesTarget, setRolesTarget] = useState<IdentityUserItem | null>(null);
  const [rolesSelected, setRolesSelected] = useState<SystemUserRole[]>([]);
  const [rolesAudiences, setRolesAudiences] = useState("");
  const [rolesReason, setRolesReason] = useState("");
  const [rolesBusy, setRolesBusy] = useState(false);
  const [rolesError, setRolesError] = useState<string | null>(null);

  // Status Toggle ConfirmDialog state
  const [statusTarget, setStatusTarget] = useState<IdentityUserItem | null>(null);
  const [statusBusy, setStatusBusy] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  useEffect(() => {
    const sync = () => setProfile(getStoredUserProfile());
    sync();
    return subscribeAuthChange(sync);
  }, []);

  const isAdministrator = Boolean(profile?.roles?.includes("administrator"));
  const canViewUsers = Boolean(
    profile?.roles?.some((r) => r === "administrator" || r === "privacy_security_owner")
  );

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1;
    };
  }, []);

  const loadUsers = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    if (!canViewUsers) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await listIdentityUsers({
        include_inactive: statusFilter !== "active",
        search: debouncedSearch.trim() || undefined,
        role: roleFilter !== "all" ? (roleFilter as SystemUserRole) : undefined,
      });
      if (seq !== reqSeqRef.current) return;
      setUsers(data.items);
      setActiveCount(data.active_count);
      setMaxNamedUsers(data.max_named_users);
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setError(formatApiError(err, "Không tải được danh bạ tài khoản IAM."));
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, [canViewUsers, debouncedSearch, roleFilter, statusFilter]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const filteredUsers = useMemo(() => {
    if (statusFilter === "inactive") {
      return users.filter((u) => !u.is_active);
    }
    if (statusFilter === "active") {
      return users.filter((u) => u.is_active);
    }
    return users;
  }, [statusFilter, users]);

  const createSodCheck = useMemo(() => validateCompatibleRolesClient(formRoles), [formRoles]);
  const editSodCheck = useMemo(() => validateCompatibleRolesClient(rolesSelected), [rolesSelected]);

  function openCreateDialog() {
    setEditingUser(null);
    setFormUserId("");
    setFormEmail("");
    setFormFullName("");
    setFormCompany("SN");
    setFormBranch("all");
    setFormDepartment("crm");
    setFormRoles(["reader"]);
    setFormAudiences("reader");
    setFormReason("");
    setFormError(null);
    setFormOpen(true);
  }

  function openEditDialog(user: IdentityUserItem) {
    setEditingUser(user);
    setFormUserId(user.user_id);
    setFormEmail(user.email);
    setFormFullName(user.full_name);
    setFormCompany(user.company);
    setFormBranch(user.branch);
    setFormDepartment(user.department);
    setFormRoles(user.roles);
    setFormAudiences(user.allowed_audiences.join(", "));
    setFormReason("");
    setFormError(null);
    setFormOpen(true);
  }

  function openRolesDialog(user: IdentityUserItem) {
    setRolesTarget(user);
    setRolesSelected(user.roles);
    setRolesAudiences(user.allowed_audiences.join(", "));
    setRolesReason("");
    setRolesError(null);
    setRolesOpen(true);
  }

  async function handleFormSubmit(e?: FormEvent) {
    e?.preventDefault();
    if (!editingUser && !createSodCheck.valid) {
      setFormError(createSodCheck.reason ?? "Tổ hợp vai trò không hợp lệ.");
      return;
    }
    setFormBusy(true);
    setFormError(null);
    try {
      if (editingUser) {
        await updateIdentityUser(editingUser.user_id, {
          email: formEmail.trim().toLowerCase(),
          full_name: formFullName.trim(),
          company: formCompany.trim(),
          branch: formBranch.trim(),
          department: formDepartment.trim(),
          reason: formReason.trim() || undefined,
        });
        showToast({ tone: "success", message: `Đã cập nhật thông tin tài khoản ${editingUser.user_id}.` });
      } else {
        await createIdentityUser({
          user_id: formUserId.trim(),
          email: formEmail.trim().toLowerCase(),
          full_name: formFullName.trim(),
          company: formCompany.trim() || "SN",
          branch: formBranch.trim() || "all",
          department: formDepartment.trim() || "crm",
          roles: formRoles,
          allowed_audiences: parseAudiencesInput(formAudiences, formRoles),
          reason: formReason.trim() || undefined,
        });
        showToast({ tone: "success", message: `Đã tạo tài khoản ${formUserId.trim()} vào PostgreSQL IAM.` });
      }
      setFormOpen(false);
      await loadUsers();
    } catch (err) {
      setFormError(formatApiError(err, "Không thể lưu tài khoản IAM."));
    } finally {
      setFormBusy(false);
    }
  }

  async function handleRolesSubmit(e?: FormEvent) {
    e?.preventDefault();
    if (!rolesTarget) return;
    if (!editSodCheck.valid) {
      setRolesError(editSodCheck.reason ?? "Tổ hợp vai trò không hợp lệ.");
      return;
    }
    setRolesBusy(true);
    setRolesError(null);
    try {
      await updateIdentityUserRoles(rolesTarget.user_id, {
        roles: rolesSelected,
        allowed_audiences: parseAudiencesInput(rolesAudiences, rolesSelected),
        reason: rolesReason.trim() || undefined,
      });
      showToast({
        tone: "success",
        message: `Đã cập nhật quyền cho ${rolesTarget.user_id} và thu hồi phiên đăng nhập cũ tức thời.`,
      });
      setRolesOpen(false);
      await loadUsers();
    } catch (err) {
      setRolesError(formatApiError(err, "Không thể cập nhật vai trò RBAC."));
    } finally {
      setRolesBusy(false);
    }
  }

  async function handleStatusConfirm(reason: string) {
    if (!statusTarget) return;
    const nextActive = !statusTarget.is_active;
    setStatusBusy(true);
    setStatusError(null);
    try {
      await setIdentityUserStatus(statusTarget.user_id, {
        is_active: nextActive,
        reason,
      });
      showToast({
        tone: "success",
        message: nextActive
          ? `Đã kích hoạt lại tài khoản ${statusTarget.user_id}.`
          : `Đã vô hiệu hóa ${statusTarget.user_id} và thu hồi JWT tức thời.`,
      });
      setStatusTarget(null);
      await loadUsers();
    } catch (err) {
      setStatusError(formatApiError(err, "Không thể thay đổi trạng thái tài khoản."));
    } finally {
      setStatusBusy(false);
    }
  }

  if (profile && !canViewUsers) {
    return (
      <VStack gap={4} data-testid="admin-users-forbidden">
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="403 — Không có quyền truy cập Tài khoản & Phân quyền"
          description="Trang quản trị danh bạ IAM chỉ dành cho Quản trị viên (administrator) hoặc Chủ sở hữu Quyền riêng tư & Bảo mật (privacy_security_owner)."
        />
      </VStack>
    );
  }

  const capReached = activeCount >= maxNamedUsers;
  const quotaRatio = Math.min(1, Math.max(0, activeCount / Math.max(1, maxNamedUsers)));
  const quotaPct = Math.round(quotaRatio * 100);
  const barColor = capReached
    ? "var(--ckpa-status-withdrawn-fg)"
    : quotaPct >= 80
      ? "var(--ckpa-status-hold-fg)"
      : "var(--ckpa-accent)";

  return (
    <VStack gap={4} data-testid="admin-users-page">
      <HStack justify="between" align="center" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1}>Tài khoản &amp; Phân quyền RBAC</Heading>
          <Text as="p" color="secondary">
            Danh bạ IAM hợp nhất trong PostgreSQL (SEC 01 · không lưu mật khẩu nội bộ · thu hồi
            JWT tức thời qua Redis khi đổi quyền/vô hiệu hóa).
          </Text>
        </VStack>
        <HStack gap={2} align="center">
          <IconButton
            label="Làm mới danh bạ"
            tooltip="Làm mới danh bạ tài khoản IAM"
            icon={<Icon icon={RefreshIcon} />}
            variant="secondary"
            size="sm"
            isLoading={loading}
            onClick={() => void loadUsers()}
          />
          {isAdministrator && (
            <Button
              label="Tạo tài khoản"
              variant="primary"
              size="sm"
              icon={<Icon icon={PlusIcon} size="sm" />}
              data-testid="create-user-button"
              isDisabled={capReached}
              tooltip={
                capReached
                  ? `Đã đạt định mức tối đa ${maxNamedUsers} tài khoản hoạt động`
                  : undefined
              }
              onClick={openCreateDialog}
            />
          )}
        </HStack>
      </HStack>

      {!isAdministrator && canViewUsers && (
        <Banner
          status="info"
          collapsible={false}
          title="Chế độ giám sát chỉ đọc (privacy_security_owner)"
          description="Bạn có thể kiểm tra danh sách tài khoản, ma trận vai trò và phạm vi truy cập. Chỉ administrator mới được phép thêm, sửa hoặc vô hiệu hóa tài khoản."
        />
      )}

      {capReached && (
        <Banner
          status="warning"
          collapsible={false}
          data-testid="named-user-cap-banner"
          title={`Đã đạt giới hạn Pilot (${activeCount}/${maxNamedUsers} tài khoản hoạt động)`}
          description="Để tạo thêm tài khoản hoạt động mới, quản trị viên cần vô hiệu hóa mềm ít nhất 1 tài khoản không còn sử dụng."
        />
      )}

      <Grid columns={{ minWidth: 240 }} gap={3}>
        <Card padding={4} className="ckpa-precision-card">
          <VStack gap={2}>
            <HStack justify="between" align="center" gap={2}>
              <Text type="supporting" color="secondary">
                Định mức tài khoản hoạt động
              </Text>
              <span
                className="tabular-nums"
                style={{
                  fontSize: "12px",
                  fontWeight: 600,
                  color: "var(--ckpa-text-secondary)",
                }}
              >
                {quotaPct}%
              </span>
            </HStack>
            <Heading level={2} data-testid="active-users-kpi">
              <span className="tabular-nums">
                <AnimatedNumber value={activeCount} /> / {maxNamedUsers}
              </span>
            </Heading>
            <div
              role="progressbar"
              aria-label={`Định mức ${maxNamedUsers} named users`}
              aria-valuemin={0}
              aria-valuemax={maxNamedUsers}
              aria-valuenow={activeCount}
              style={{
                position: "relative",
                width: "100%",
                height: "8px",
                borderRadius: "999px",
                overflow: "hidden",
                backgroundColor: "var(--ckpa-surface-subtle)",
                border: "1px solid var(--ckpa-border-hairline)",
              }}
            >
              <motion.div
                initial={false}
                animate={{ scaleX: quotaRatio }}
                transition={
                  prefersReduced
                    ? { duration: 0.01 }
                    : { duration: 0.44, ease: EASE_PRECISION }
                }
                style={{
                  width: "100%",
                  height: "100%",
                  transformOrigin: "left center",
                  backgroundColor: barColor,
                }}
              />
            </div>
          </VStack>
        </Card>
        <Card padding={4} className="ckpa-precision-card">
          <VStack gap={2}>
            <Text type="supporting" color="secondary">
              Kết quả đang hiển thị
            </Text>
            <Heading level={2}>
              <AnimatedNumber value={filteredUsers.length} />
            </Heading>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              Tổng danh bạ (bao gồm đã vô hiệu hóa): {users.length}
            </Text>
          </VStack>
        </Card>
      </Grid>

      <Card padding={4} className="ckpa-precision-card">
        <VStack gap={4}>
          <Grid columns={{ minWidth: 200 }} gap={3}>
            <TextInput
              label="Tìm kiếm tài khoản"
              placeholder="ID, email hoặc họ tên..."
              value={searchQuery}
              onChange={(val) => setSearchQuery(val)}
            />
            <Selector
              label="Lọc theo vai trò RBAC"
              options={ROLE_FILTER_OPTIONS}
              value={roleFilter}
              onChange={(val) => setRoleFilter(val)}
            />
            <Selector
              label="Trạng thái"
              options={STATUS_FILTER_OPTIONS}
              value={statusFilter}
              onChange={(val) => {
                if (val === "all" || val === "active" || val === "inactive") {
                  setStatusFilter(val);
                }
              }}
            />
          </Grid>

          {error && (
            <Banner
              status="error"
              collapsible={false}
              role="alert"
              title="Lỗi tải danh bạ IAM"
              description={error}
              endContent={
                <Button
                  label="Thử lại"
                  variant="secondary"
                  size="sm"
                  isDisabled={loading}
                  onClick={() => void loadUsers()}
                />
              }
            />
          )}

          {loading ? (
            <SkeletonTable
              rows={5}
              columns={isAdministrator ? 5 : 4}
              label="Đang tải bảng danh bạ tài khoản IAM"
            />
          ) : filteredUsers.length === 0 ? (
            <EmptyState
              title="Không có tài khoản phù hợp"
              description="Thử thay đổi bộ lọc tìm kiếm hoặc trạng thái hiển thị."
            />
          ) : (
            <ScrollableArea axis="inline" label="Bảng danh bạ tài khoản IAM">
              <div style={{ width: "100%", maxWidth: "100%" }}>
                <Table data-testid="iam-users-table" hasHover isStriped>
                  <TableHeader>
                    <TableRow>
                      <TableHeaderCell>Nhân sự &amp; Đơn vị</TableHeaderCell>
                      <TableHeaderCell>Vai trò RBAC</TableHeaderCell>
                      <TableHeaderCell>Audience</TableHeaderCell>
                      <TableHeaderCell>Trạng thái</TableHeaderCell>
                      {isAdministrator && <TableHeaderCell>Thao tác</TableHeaderCell>}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredUsers.map((user) => {
                      const visibleAudiences = user.allowed_audiences.slice(
                        0,
                        MAX_VISIBLE_AUDIENCES
                      );
                      const hiddenCount = Math.max(
                        0,
                        user.allowed_audiences.length - visibleAudiences.length
                      );
                      const fullAudienceList = user.allowed_audiences.join(", ");

                      return (
                        <TableRow key={user.user_id} data-testid={`user-row-${user.user_id}`}>
                          <TableCell>
                            <div
                              style={{
                                display: "flex",
                                flexDirection: "column",
                                gap: "3px",
                                maxWidth: "280px",
                                minWidth: "180px",
                                overflowWrap: "anywhere",
                              }}
                            >
                              <HStack gap={2} align="center" wrap="wrap">
                                <Text weight="semibold" size="sm">
                                  {user.full_name}
                                </Text>
                                <Code>{user.user_id}</Code>
                              </HStack>
                              <Text size="sm" color="secondary">
                                {user.email}
                              </Text>
                              <Text size="sm" color="secondary">
                                {user.company} · CN: {user.branch} · {user.department}
                              </Text>
                            </div>
                          </TableCell>
                          <TableCell>
                            <div
                              style={{
                                display: "flex",
                                flexWrap: "wrap",
                                gap: "6px",
                                maxWidth: "240px",
                              }}
                            >
                              {user.roles.map((r) => (
                                <Token key={r} label={r} size="sm" />
                              ))}
                            </div>
                          </TableCell>
                          <TableCell>
                            <div
                              style={{
                                display: "flex",
                                flexWrap: "wrap",
                                alignItems: "center",
                                gap: "4px",
                                maxWidth: "220px",
                                overflowWrap: "anywhere",
                              }}
                              aria-label={`Audience: ${fullAudienceList || "Không có"}`}
                            >
                              {visibleAudiences.map((aud) => (
                                <span
                                  key={aud}
                                  className="ckpa-mono"
                                  style={{
                                    display: "inline-block",
                                    maxWidth: "100%",
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                    padding: "2px 6px",
                                    borderRadius: "4px",
                                    fontSize: "12px",
                                    lineHeight: "18px",
                                    backgroundColor: "var(--ckpa-surface-subtle)",
                                    border: "1px solid var(--ckpa-border-hairline)",
                                    color: "var(--ckpa-text-primary)",
                                  }}
                                >
                                  {aud}
                                </span>
                              ))}
                              {hiddenCount > 0 && (
                                <Popover
                                  label={`Danh sách audience của ${user.user_id}`}
                                  placement="above"
                                  alignment="start"
                                  presentation="adaptive"
                                  width={280}
                                  padding={3}
                                  content={
                                    <VStack gap={2}>
                                      <Text size="sm" weight="semibold">
                                        Phạm vi Audience ({user.allowed_audiences.length})
                                      </Text>
                                      <div
                                        style={{
                                          display: "flex",
                                          flexWrap: "wrap",
                                          gap: "6px",
                                        }}
                                      >
                                        {user.allowed_audiences.map((aud) => (
                                          <span
                                            key={aud}
                                            className="ckpa-mono"
                                            style={{
                                              display: "inline-block",
                                              padding: "2px 6px",
                                              borderRadius: "4px",
                                              fontSize: "12px",
                                              lineHeight: "18px",
                                              backgroundColor: "var(--ckpa-surface-subtle)",
                                              border: "1px solid var(--ckpa-border-hairline)",
                                              color: "var(--ckpa-text-primary)",
                                            }}
                                          >
                                            {aud}
                                          </span>
                                        ))}
                                      </div>
                                    </VStack>
                                  }
                                >
                                  <button
                                    type="button"
                                    className="tabular-nums"
                                    aria-label={`Xem toàn bộ ${user.allowed_audiences.length} audience của ${user.user_id}`}
                                    style={{
                                      display: "inline-flex",
                                      alignItems: "center",
                                      justifyContent: "center",
                                      padding: "2px 8px",
                                      minHeight: "24px",
                                      borderRadius: "999px",
                                      fontSize: "12px",
                                      fontWeight: 600,
                                      lineHeight: "18px",
                                      backgroundColor: "var(--ckpa-accent-soft)",
                                      border: "1px solid var(--ckpa-accent-border)",
                                      color: "var(--ckpa-accent-text)",
                                      cursor: "pointer",
                                    }}
                                  >
                                    +{hiddenCount}
                                  </button>
                                </Popover>
                              )}
                            </div>
                          </TableCell>
                          <TableCell>
                            <StatusBadge
                              variant={user.is_active ? "effective" : "draft"}
                              label={user.is_active ? "Hoạt động" : "Vô hiệu"}
                            />
                          </TableCell>
                          {isAdministrator && (
                            <TableCell>
                              <div
                                style={{
                                  display: "flex",
                                  alignItems: "center",
                                  gap: "8px",
                                  flexWrap: "nowrap",
                                }}
                              >
                                <IconButton
                                  label="Sửa tài khoản"
                                  tooltip="Sửa thông tin tài khoản"
                                  icon={<Icon icon={EditIcon} />}
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => openEditDialog(user)}
                                />
                                <IconButton
                                  label="Phân quyền vai trò"
                                  tooltip="Phân quyền vai trò RBAC"
                                  icon={<Icon icon={ShieldIcon} />}
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => openRolesDialog(user)}
                                />
                                <IconButton
                                  label={user.is_active ? "Vô hiệu hóa" : "Kích hoạt lại"}
                                  icon={<Icon icon={user.is_active ? "eyeSlash" : UserIcon} />}
                                  variant={user.is_active ? "ghost" : "primary"}
                                  size="sm"
                                  isDisabled={
                                    user.is_active && user.user_id === profile?.user_id
                                  }
                                  tooltip={
                                    user.is_active && user.user_id === profile?.user_id
                                      ? "Không thể tự vô hiệu hóa tài khoản đang đăng nhập"
                                      : user.is_active
                                        ? "Vô hiệu hóa tài khoản"
                                        : "Kích hoạt lại tài khoản"
                                  }
                                  onClick={() => {
                                    setStatusError(null);
                                    setStatusTarget(user);
                                  }}
                                />
                              </div>
                            </TableCell>
                          )}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            </ScrollableArea>
          )}
        </VStack>
      </Card>

      {/* Create / Edit Metadata Dialog */}
      <Dialog
        isOpen={formOpen}
        onOpenChange={(open) => {
          if (!formBusy) setFormOpen(open);
        }}
        width={600}
        purpose="form"
        aria-label={editingUser ? "Cập nhật thông tin tài khoản" : "Tạo tài khoản IAM mới"}
      >
        <Layout
          height="auto"
          header={
            <DialogHeader
              title={
                editingUser
                  ? `Cập nhật tài khoản: ${editingUser.user_id}`
                  : "Tạo tài khoản IAM mới"
              }
              subtitle="Không lưu mật khẩu nội bộ — xác thực qua OIDC/SSO (SEC 01)."
              onOpenChange={formBusy ? undefined : (open) => setFormOpen(open)}
              hasDivider
            />
          }
          content={
            <LayoutContent padding={4}>
              <VStack as="form" id="iam-user-form" gap={3} onSubmit={handleFormSubmit}>
                {!editingUser && (
                  <TextInput
                    label="Mã tài khoản (user_id / OIDC sub)"
                    placeholder="vd: p4-staff-sales-03"
                    value={formUserId}
                    isRequired
                    isDisabled={formBusy}
                    onChange={(v) => setFormUserId(v.trim())}
                  />
                )}
                <TextInput
                  label="Email doanh nghiệp"
                  placeholder="name@songnhat.vn"
                  value={formEmail}
                  isRequired
                  isDisabled={formBusy}
                  onChange={(v) => setFormEmail(v)}
                />
                <TextInput
                  label="Họ và tên"
                  placeholder="Nguyễn Văn A"
                  value={formFullName}
                  isRequired
                  isDisabled={formBusy}
                  onChange={(v) => setFormFullName(v)}
                />
                <Grid columns={{ minWidth: 160 }} gap={2}>
                  <TextInput
                    label="Công ty"
                    value={formCompany}
                    isDisabled={formBusy}
                    onChange={(v) => setFormCompany(v)}
                  />
                  <TextInput
                    label="Chi nhánh"
                    value={formBranch}
                    isDisabled={formBusy}
                    onChange={(v) => setFormBranch(v)}
                  />
                  <TextInput
                    label="Phòng ban"
                    value={formDepartment}
                    isDisabled={formBusy}
                    onChange={(v) => setFormDepartment(v)}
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
                      isDisabled={formBusy}
                      onChange={(v) => setFormAudiences(v)}
                    />
                  </>
                )}

                <TextInput
                  label="Lý do / Ghi chú kiểm toán (SEC 08)"
                  placeholder="Ghi nhận nguyên nhân cấp hoặc cập nhật tài khoản..."
                  value={formReason}
                  isDisabled={formBusy}
                  onChange={(v) => setFormReason(v)}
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
            <LayoutFooter padding={3}>
              <HStack justify="end" gap={2}>
                <Button
                  label="Hủy"
                  variant="secondary"
                  isDisabled={formBusy}
                  onClick={() => setFormOpen(false)}
                />
                <Button
                  type="button"
                  label={formBusy ? "Đang lưu..." : editingUser ? "Lưu thay đổi" : "Tạo tài khoản"}
                  variant="primary"
                  isLoading={formBusy}
                  isDisabled={
                    formBusy ||
                    (!editingUser && (!formUserId.trim() || !createSodCheck.valid)) ||
                    !formEmail.trim() ||
                    !formFullName.trim()
                  }
                  onClick={() => void handleFormSubmit()}
                />
              </HStack>
            </LayoutFooter>
          }
        />
      </Dialog>

      {/* Edit Roles Dialog */}
      <Dialog
        isOpen={rolesOpen}
        onOpenChange={(open) => {
          if (!rolesBusy) setRolesOpen(open);
        }}
        width={600}
        purpose="form"
        aria-label="Phân quyền RBAC"
      >
        <Layout
          height="auto"
          header={
            <DialogHeader
              title={`Cập nhật vai trò RBAC: ${rolesTarget?.user_id ?? ""}`}
              subtitle="Lưu thay đổi sẽ thu hồi phiên JWT hiện tại của người dùng này ngay lập tức (INV-06)."
              onOpenChange={rolesBusy ? undefined : (open) => setRolesOpen(open)}
              hasDivider
            />
          }
          content={
            <LayoutContent padding={4}>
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
                  isDisabled={rolesBusy}
                  onChange={(v) => setRolesAudiences(v)}
                />

                <TextInput
                  label="Lý do phân quyền (SEC 08)"
                  value={rolesReason}
                  isDisabled={rolesBusy}
                  onChange={(v) => setRolesReason(v)}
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
            <LayoutFooter padding={3}>
              <HStack justify="end" gap={2}>
                <Button
                  label="Hủy"
                  variant="secondary"
                  isDisabled={rolesBusy}
                  onClick={() => setRolesOpen(false)}
                />
                <Button
                  type="button"
                  label={rolesBusy ? "Đang cập nhật..." : "Lưu phân quyền"}
                  variant="primary"
                  isLoading={rolesBusy}
                  isDisabled={rolesBusy || !editSodCheck.valid}
                  onClick={() => void handleRolesSubmit()}
                />
              </HStack>
            </LayoutFooter>
          }
        />
      </Dialog>

      {/* Soft Deactivate / Reactivate 2-Step ConfirmDialog */}
      <ConfirmDialog
        open={Boolean(statusTarget)}
        title={
          statusTarget?.is_active
            ? `Vô hiệu hóa tài khoản ${statusTarget.user_id}`
            : `Kích hoạt lại tài khoản ${statusTarget?.user_id ?? ""}`
        }
        description={
          statusTarget?.is_active
            ? "Tài khoản sẽ bị chặn đăng nhập và toàn bộ JWT hiện hành sẽ bị thu hồi tức thời (không xóa dữ liệu kiểm toán SEC 08)."
            : "Tài khoản sẽ được cấp phép đăng nhập lại nếu tổng số tài khoản hoạt động chưa vượt ngưỡng 20."
        }
        confirmLabel={statusTarget?.is_active ? "Xác nhận vô hiệu hóa" : "Xác nhận kích hoạt"}
        tone={statusTarget?.is_active ? "danger" : "primary"}
        requireCheckLabel={
          statusTarget?.is_active
            ? "Tôi hiểu tài khoản này sẽ bị ngắt toàn bộ phiên đang hoạt động ngay lập tức."
            : "Tôi xác nhận khôi phục quyền truy cập cho tài khoản này."
        }
        requireReason
        reasonLabel="Lý do kiểm toán (bắt buộc tối thiểu 5 ký tự)"
        reasonPlaceholder="Ví dụ: Nhân viên chuyển bộ phận / kết thúc Pilot..."
        busy={statusBusy}
        errorMessage={statusError}
        onCancel={() => {
          if (!statusBusy) setStatusTarget(null);
        }}
        onConfirm={(reason) => handleStatusConfirm(reason)}
      />
    </VStack>
  );
}
