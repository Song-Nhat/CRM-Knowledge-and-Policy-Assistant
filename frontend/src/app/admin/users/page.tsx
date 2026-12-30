"use client";

/**
 * Identity & RBAC User Governance (/admin/users) — Single Source of Truth PostgreSQL IAM.
 * SEC 01 (zero passwords), RULE-11-04/05 (SoD), 20-user cap, anti-lockout, INV-06 revocation.
 */

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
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

import { ConfirmDialog } from "../../../components/ui/ConfirmDialog";
import { EmptyState } from "../../../components/ui/EmptyState";
import { SkeletonCard } from "../../../components/ui/Skeleton";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { useToast } from "../../../components/ui/ToastProvider";
import {
  canGovernUsers,
  formatApiError,
  listIdentityUsers,
  setIdentityUserStatus,
  useAuthSession,
} from "../../../lib/api";
import { createLatestDebouncedLoader } from "../../../lib/latestLoader";
import type { IdentityUserItem, SystemUserRole } from "../../../types/answer";

const IamUserDialogs = dynamic(() => import("./_components/IamUserDialogs"), { ssr: false });

type RoleFilter = "all" | SystemUserRole;
type StatusFilter = "all" | "active" | "inactive";

const ROLE_FILTER_OPTIONS: { value: RoleFilter; label: string }[] = [
  { value: "all", label: "Tất cả vai trò" },
  { value: "reader", label: "reader · Nhân viên tra cứu" },
  { value: "policy_owner", label: "policy_owner · Chủ sở hữu chính sách" },
  { value: "steward", label: "steward · Quản lý tri thức" },
  { value: "referral_handler", label: "referral_handler · Xử lý chuyển tuyến" },
  { value: "administrator", label: "administrator · Quản trị hệ thống" },
  { value: "privacy_security_owner", label: "privacy_security_owner · Quyền riêng tư & Bảo mật" },
  { value: "independent_evaluator", label: "independent_evaluator · Đánh giá độc lập (S4)" },
];

const VALID_SYSTEM_ROLES = new Set<string>(
  ROLE_FILTER_OPTIONS.filter((o) => o.value !== "all").map((o) => o.value)
);

const STATUS_FILTER_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "Tất cả trạng thái" },
  { value: "active", label: "Đang hoạt động" },
  { value: "inactive", label: "Đã vô hiệu hóa" },
];

const TABULAR_NOWRAP_CODE_STYLE = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
const AUDIENCE_WRAP_CODE_STYLE = { whiteSpace: "normal", overflowWrap: "anywhere" } as const;
const NOWRAP_STYLE = { whiteSpace: "nowrap" } as const;

function parseRoleParam(raw: string | null): RoleFilter {
  return raw && VALID_SYSTEM_ROLES.has(raw) ? (raw as SystemUserRole) : "all";
}

function parseStatusParam(raw: string | null): StatusFilter {
  return raw === "active" || raw === "inactive" ? raw : "all";
}

function AdminUsersContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const searchParamsString = searchParams.toString();
  const { authReady, profile } = useAuthSession();

  const [users, setUsers] = useState<IdentityUserItem[]>([]);
  const [activeCount, setActiveCount] = useState(0);
  const [maxNamedUsers, setMaxNamedUsers] = useState(20);
  const [initialLoaded, setInitialLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") ?? "");
  const [roleFilter, setRoleFilter] = useState<RoleFilter>(() => parseRoleParam(searchParams.get("role")));
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(() => parseStatusParam(searchParams.get("status")));

  // Lazy-mounted dialog state (stays mounted after first open to preserve Esc focus return)
  const [dialogsMounted, setDialogsMounted] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<IdentityUserItem | null>(null);
  const [rolesOpen, setRolesOpen] = useState(false);
  const [rolesTarget, setRolesTarget] = useState<IdentityUserItem | null>(null);

  const [statusTarget, setStatusTarget] = useState<IdentityUserItem | null>(null);
  const [statusBusy, setStatusBusy] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  const isAdministrator = Boolean(profile?.roles?.includes("administrator"));
  const canViewUsers = canGovernUsers(profile?.roles);

  const prevSearchParamsRef = useRef(searchParamsString);
  const searchParamsStringRef = useRef(searchParamsString);
  const lastPushedQueryRef = useRef<string | null>(null);

  useEffect(() => {
    searchParamsStringRef.current = searchParamsString;
  }, [searchParamsString]);

  useEffect(() => {
    if (searchParamsString === prevSearchParamsRef.current) return;
    prevSearchParamsRef.current = searchParamsString;
    if (lastPushedQueryRef.current === searchParamsString) {
      lastPushedQueryRef.current = null;
      return;
    }
    lastPushedQueryRef.current = null;
    const params = new URLSearchParams(searchParamsString);
    setSearchQuery(params.get("q") ?? "");
    setRoleFilter(parseRoleParam(params.get("role")));
    setStatusFilter(parseStatusParam(params.get("status")));
  }, [searchParamsString]);

  const syncUrlParams = useCallback(
    (updates: { q?: string; role?: RoleFilter; status?: StatusFilter }) => {
      const currentQs =
        typeof window !== "undefined"
          ? window.location.search.replace(/^\?/, "")
          : searchParamsStringRef.current;
      const next = new URLSearchParams(currentQs);
      if (updates.q !== undefined) {
        const trimmed = updates.q.trim();
        if (trimmed) next.set("q", trimmed);
        else next.delete("q");
      }
      if (updates.role !== undefined) {
        if (updates.role !== "all") next.set("role", updates.role);
        else next.delete("role");
      }
      if (updates.status !== undefined) {
        if (updates.status !== "all") next.set("status", updates.status);
        else next.delete("status");
      }
      const nextQs = next.toString();
      if (nextQs === currentQs) return;
      lastPushedQueryRef.current = nextQs;
      router.replace(nextQs ? `${pathname}?${nextQs}` : pathname, { scroll: false });
    },
    [pathname, router]
  );

  useEffect(() => {
    if (!authReady || !canViewUsers) return;
    const timer = window.setTimeout(() => syncUrlParams({ q: searchQuery }), 250);
    return () => window.clearTimeout(timer);
  }, [authReady, canViewUsers, searchQuery, syncUrlParams]);

  const hasLoadedOnceRef = useRef(false);
  const loaderRef = useRef(
    createLatestDebouncedLoader<
      { statusFilter: StatusFilter; search: string; roleFilter: RoleFilter },
      Awaited<ReturnType<typeof listIdentityUsers>>
    >({
      delayMs: 250,
      run: (params, signal) =>
        listIdentityUsers(
          {
            include_inactive: params.statusFilter !== "active",
            search: params.search.trim() || undefined,
            role: params.roleFilter !== "all" ? params.roleFilter : undefined,
          },
          signal
        ),
      onStart: () => { setLoading(true); setError(null); },
      onSuccess: (data) => {
        setUsers(data.items);
        setActiveCount(data.active_count);
        setMaxNamedUsers(data.max_named_users);
      },
      onError: (err) => setError(formatApiError(err, "Không tải được danh bạ tài khoản IAM.")),
      onSettled: () => { setInitialLoaded(true); setLoading(false); },
    })
  );

  useEffect(() => {
    const loader = loaderRef.current;
    return () => loader.dispose();
  }, []);

  const loadUsers = useCallback(async () => {
    if (!authReady || !canViewUsers) {
      loaderRef.current.cancelPending();
      if (authReady) setLoading(false);
      return;
    }
    hasLoadedOnceRef.current = true;
    await loaderRef.current.runImmediate({ statusFilter, search: searchQuery, roleFilter });
  }, [authReady, canViewUsers, roleFilter, searchQuery, statusFilter]);

  useEffect(() => {
    const loader = loaderRef.current;
    if (!authReady) return;
    if (!canViewUsers) {
      loader.cancelPending();
      hasLoadedOnceRef.current = false;
      setLoading(false);
      return;
    }
    const params = { statusFilter, search: searchQuery, roleFilter };
    if (!hasLoadedOnceRef.current) {
      hasLoadedOnceRef.current = true;
      void loader.runImmediate(params);
      return;
    }
    loader.schedule(params);
  }, [authReady, canViewUsers, roleFilter, searchQuery, statusFilter]);

  const filteredUsers = useMemo(() => {
    if (statusFilter === "inactive") return users.filter((u) => !u.is_active);
    if (statusFilter === "active") return users.filter((u) => u.is_active);
    return users;
  }, [statusFilter, users]);

  const handleDialogSaved = useCallback(
    async (message: string) => {
      showToast({ tone: "success", message });
      await loadUsers();
    },
    [loadUsers, showToast]
  );

  async function handleStatusConfirm(reason: string) {
    if (!statusTarget) return;
    const nextActive = !statusTarget.is_active;
    const targetUserId = statusTarget.user_id;
    setStatusBusy(true);
    setStatusError(null);
    try {
      await setIdentityUserStatus(targetUserId, { is_active: nextActive, reason });
      showToast({
        tone: "success",
        message: nextActive
          ? `Đã kích hoạt lại tài khoản ${targetUserId}.`
          : `Đã vô hiệu hóa ${targetUserId} và thu hồi JWT tức thời.`,
      });
      setStatusTarget(null);
      await loadUsers();
    } catch (err) {
      setStatusError(formatApiError(err, "Không thể thay đổi trạng thái tài khoản."));
    } finally {
      setStatusBusy(false);
    }
  }

  if (!authReady) {
    return <SkeletonCard lines={4} label="Đang tải danh bạ tài khoản IAM" />;
  }

  if (!canViewUsers) {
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

  return (
    <VStack gap={4} data-testid="admin-users-page">
      <HStack justify="between" align="center" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1} textWrap="balance">
            Tài khoản &amp; Phân quyền RBAC
          </Heading>
          <Text as="p" color="secondary" textWrap="pretty">
            Danh bạ IAM hợp nhất trong PostgreSQL (SEC 01 · không lưu mật khẩu nội bộ · thu hồi
            JWT tức thời qua Redis khi đổi quyền/vô hiệu hóa).
          </Text>
        </VStack>
        <HStack gap={2} align="center">
          <Button
            label="Làm mới"
            variant="secondary"
            size="sm"
            isDisabled={loading}
            onClick={() => void loadUsers()}
          />
          {isAdministrator && (
            <Button
              label="Tạo tài khoản"
              variant="primary"
              size="sm"
              data-testid="create-user-button"
              isDisabled={capReached}
              tooltip={
                capReached
                  ? `Đã đạt định mức tối đa ${maxNamedUsers} tài khoản hoạt động`
                  : undefined
              }
              onClick={() => {
                setDialogsMounted(true);
                setEditingUser(null);
                setFormOpen(true);
              }}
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

      <Grid columns={{ minWidth: 220 }} gap={3}>
        <Card padding={4}>
          <VStack gap={2}>
            <Text type="supporting" color="secondary">
              Định mức tài khoản hoạt động
            </Text>
            <Heading level={2} data-testid="active-users-kpi">
              <Text type="inherit" hasTabularNumbers>
                {activeCount} / {maxNamedUsers}
              </Text>
            </Heading>
            <ProgressBar
              label="Định mức 20 named users"
              value={Math.min(100, Math.round((activeCount / Math.max(1, maxNamedUsers)) * 100))}
            />
          </VStack>
        </Card>
        <Card padding={4}>
          <VStack gap={2}>
            <Text type="supporting" color="secondary">
              Kết quả đang hiển thị
            </Text>
            <Heading level={2}>
              <Text type="inherit" hasTabularNumbers>
                {filteredUsers.length}
              </Text>
            </Heading>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              Tổng danh bạ (bao gồm đã vô hiệu hóa): {users.length}
            </Text>
          </VStack>
        </Card>
      </Grid>

      <Card padding={4}>
        <VStack gap={4}>
          <Grid columns={{ minWidth: 200 }} gap={3}>
            <TextInput
              label="Tìm kiếm tài khoản"
              placeholder="ID, email hoặc họ tên..."
              startIcon="search"
              hasClear
              value={searchQuery}
              onChange={(val) => setSearchQuery(val)}
            />
            <Selector
              label="Lọc theo vai trò RBAC"
              options={ROLE_FILTER_OPTIONS}
              value={roleFilter}
              onChange={(val) => {
                const nextRole = parseRoleParam(val);
                setRoleFilter(nextRole);
                syncUrlParams({ q: searchQuery, role: nextRole });
              }}
            />
            <Selector
              label="Trạng thái"
              options={STATUS_FILTER_OPTIONS}
              value={statusFilter}
              onChange={(val) => {
                const nextStatus = parseStatusParam(val);
                setStatusFilter(nextStatus);
                syncUrlParams({ q: searchQuery, status: nextStatus });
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
            />
          )}

          {!initialLoaded && loading ? (
            <SkeletonCard lines={4} label="Đang tải danh bạ tài khoản IAM" />
          ) : filteredUsers.length === 0 && !loading ? (
            <EmptyState
              title="Không có tài khoản phù hợp"
              description="Thử thay đổi bộ lọc tìm kiếm hoặc trạng thái hiển thị."
            />
          ) : (
            <VStack style={{ opacity: loading ? 0.65 : 1, transition: "opacity 150ms ease" }}>
              <ScrollableArea axis="inline" label="Bảng danh bạ tài khoản IAM">
                <Table
                  data-testid="iam-users-table"
                  density="compact"
                  hasHover
                  isStriped
                  aria-busy={loading || undefined}
                  aria-label="Bảng danh bạ tài khoản IAM"
                >
                  <TableHeader>
                    <TableRow>
                      <TableHeaderCell>Tài khoản</TableHeaderCell>
                      <TableHeaderCell>Email &amp; Đơn vị</TableHeaderCell>
                      <TableHeaderCell>Vai trò RBAC</TableHeaderCell>
                      <TableHeaderCell>Phạm vi Audience</TableHeaderCell>
                      <TableHeaderCell>Trạng thái</TableHeaderCell>
                      {isAdministrator && <TableHeaderCell>Thao tác</TableHeaderCell>}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredUsers.map((user) => {
                      const selfLockoutBlocked =
                        user.is_active && user.user_id === profile?.user_id;
                      return (
                        <TableRow key={user.user_id} data-testid={`user-row-${user.user_id}`}>
                          <TableCell>
                            <VStack gap={0.5}>
                              <Text weight="semibold">{user.full_name}</Text>
                              <Code style={TABULAR_NOWRAP_CODE_STYLE}>{user.user_id}</Code>
                            </VStack>
                          </TableCell>
                          <TableCell>
                            <VStack gap={0.5}>
                              <Text>{user.email}</Text>
                              <Text type="supporting" color="secondary">
                                {user.company} · Chi nhánh: {user.branch} · {user.department}
                              </Text>
                            </VStack>
                          </TableCell>
                          <TableCell>
                            <HStack gap={1} wrap="wrap">
                              {user.roles.map((r) => (
                                <Token key={r} label={r} size="sm" />
                              ))}
                            </HStack>
                          </TableCell>
                          <TableCell>
                            <VStack maxWidth={180}>
                              <Code style={AUDIENCE_WRAP_CODE_STYLE}>
                                {user.allowed_audiences.join(", ")}
                              </Code>
                            </VStack>
                          </TableCell>
                          <TableCell>
                            <HStack style={NOWRAP_STYLE}>
                              <StatusBadge
                                tone={user.is_active ? "ok" : "neutral"}
                                label={user.is_active ? "Hoạt động" : "Vô hiệu"}
                              />
                            </HStack>
                          </TableCell>
                          {isAdministrator && (
                            <TableCell>
                              <HStack gap={2} wrap="wrap">
                                <Button
                                  label="Sửa"
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => {
                                    setDialogsMounted(true);
                                    setEditingUser(user);
                                    setFormOpen(true);
                                  }}
                                />
                                <Button
                                  label="Phân quyền"
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => {
                                    setDialogsMounted(true);
                                    setRolesTarget(user);
                                    setRolesOpen(true);
                                  }}
                                />
                                <Button
                                  label={user.is_active ? "Vô hiệu hóa" : "Kích hoạt lại"}
                                  variant={user.is_active ? "ghost" : "primary"}
                                  size="sm"
                                  isDisabled={selfLockoutBlocked}
                                  tooltip={
                                    selfLockoutBlocked
                                      ? "Không thể tự vô hiệu hóa tài khoản đang đăng nhập"
                                      : undefined
                                  }
                                  onClick={() => {
                                    setStatusError(null);
                                    setStatusTarget(user);
                                  }}
                                />
                              </HStack>
                            </TableCell>
                          )}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </ScrollableArea>
            </VStack>
          )}
        </VStack>
      </Card>

      {dialogsMounted && (
        <IamUserDialogs
          formOpen={formOpen}
          editingUser={editingUser}
          onFormClose={() => setFormOpen(false)}
          rolesOpen={rolesOpen}
          rolesTarget={rolesTarget}
          onRolesClose={() => setRolesOpen(false)}
          onSaved={handleDialogSaved}
        />
      )}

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
        onCancel={() => { if (!statusBusy) setStatusTarget(null); }}
        onConfirm={(reason) => handleStatusConfirm(reason)}
      />
    </VStack>
  );
}

export default function AdminUsersPage() {
  return (
    <Suspense fallback={<SkeletonCard lines={4} label="Đang tải danh bạ tài khoản IAM" />}>
      <AdminUsersContent />
    </Suspense>
  );
}
