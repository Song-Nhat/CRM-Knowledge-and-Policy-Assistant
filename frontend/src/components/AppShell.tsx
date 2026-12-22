"use client";

import { motion } from "motion/react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Avatar } from "@astryxdesign/core/Avatar";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Center } from "@astryxdesign/core/Center";
import { DropdownMenu } from "@astryxdesign/core/DropdownMenu";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { MobileNav } from "@astryxdesign/core/MobileNav";
import { SideNav, SideNavHeading, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { TopNav } from "@astryxdesign/core/TopNav";
import { VStack } from "@astryxdesign/core/VStack";

import {
  consumeSessionExpiredFlag,
  getEmergencyDisableState,
  getHealthReady,
  getStoredAccessToken,
  getStoredUserProfile,
  listLocalReferrals,
  logoutSession,
  subscribeAuthChange,
  type UserProfile,
} from "../lib/api";
import { formatVnDateTime } from "../lib/format";
import { SPRING_SNAPPY } from "../lib/motion";
import type { EmergencyDisableState, HealthReadyResponse } from "../types/answer";
import { useThemeMode } from "./AstryxProviders";
import { CommandPalette } from "./CommandPalette";
import {
  BookIcon,
  ClockIcon,
  LogoutIcon,
  MoonIcon,
  SearchIcon,
  ShieldIcon,
  SlidersIcon,
  SunIcon,
  UserIcon,
} from "./icons";
import { ManualCsvFallbackPopover } from "./ManualCsvFallbackPopover";
import { SkeletonCard } from "./ui/Skeleton";
import { StatusBadge } from "./ui/StatusBadge";

const ADMIN_NAV_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
]);

const EVALUATION_NAV_ROLES = new Set(["independent_evaluator", "administrator"]);

const USER_GOV_NAV_ROLES = new Set(["administrator", "privacy_security_owner"]);

const ROUTE_TITLES: Record<string, string> = {
  "/": "Tra cứu chính sách",
  "/login": "Đăng nhập hệ thống",
  "/chat": "Tra cứu chính sách",
  "/evidence": "Kho nguồn & Phiên bản",
  "/referrals": "Chuyển xử lý & Phản hồi",
  "/evaluation": "Đánh giá Độc lập (Chinese Wall)",
  "/admin": "Quản trị & Thu hồi",
  "/admin/users": "Tài khoản & Phân quyền RBAC",
};

const EMERGENCY_POLL_INTERVAL_MS = 15_000;

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const router = useRouter();
  const { mode, toggleMode } = useThemeMode();
  const [authReady, setAuthReady] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [hasToken, setHasToken] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [emergencyStatus, setEmergencyStatus] = useState<EmergencyDisableState | null>(null);
  const [emergencyCheckFailed, setEmergencyCheckFailed] = useState(false);
  const [healthReady, setHealthReady] = useState<HealthReadyResponse | null>(null);
  const [pendingReferralCount, setPendingReferralCount] = useState<number>(0);
  const [commandOpen, setCommandOpen] = useState(false);
  const [isSideCollapsed, setIsSideCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const isLoggingOutRef = useRef(false);
  const emergencyInFlightRef = useRef<Promise<void> | null>(null);
  const emergencyInFlightIsForcedRef = useRef(false);

  const title = ROUTE_TITLES[pathname] ?? "SongNhat CKPA";
  const roles = profile?.roles ?? [];
  const canAccessAdmin = roles.some((role) => ADMIN_NAV_ROLES.has(role));
  const canAccessEvaluation = roles.some((role) => EVALUATION_NAV_ROLES.has(role));
  const canAccessUsers = roles.some((role) => USER_GOV_NAV_ROLES.has(role));
  const hasGovernanceItems = canAccessEvaluation || canAccessAdmin || canAccessUsers;

  useEffect(() => {
    const syncAuth = () => {
      setHasToken(Boolean(getStoredAccessToken()));
      setProfile(getStoredUserProfile());
      setAuthReady(true);
    };
    syncAuth();
    return subscribeAuthChange(syncAuth);
  }, []);

  // Close mobile drawer automatically on route navigation
  useEffect(() => {
    setMobileNavOpen(false);
  }, [pathname]);

  // Auto-collapse desktop sidebar on short landscape phone viewports (e.g., 812x375)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const syncLandscape = () => {
      if (window.innerHeight <= 480 && window.innerWidth <= 920) {
        setIsSideCollapsed(true);
      }
    };
    syncLandscape();
    window.addEventListener("resize", syncLandscape);
    return () => window.removeEventListener("resize", syncLandscape);
  }, []);

  // Global Ctrl+K / Cmd+K shortcut for Command Palette
  useEffect(() => {
    if (!authReady || !hasToken) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [authReady, hasToken]);

  useEffect(() => {
    if (!authReady || !hasToken) {
      setEmergencyStatus(null);
      setEmergencyCheckFailed(false);
      setHealthReady(null);
      setPendingReferralCount(0);
      setCommandOpen(false);
      emergencyInFlightRef.current = null;
      emergencyInFlightIsForcedRef.current = false;
      return;
    }
    if (typeof window === "undefined" || typeof document === "undefined") {
      return;
    }
    let cancelled = false;
    let latestSeq = 0;
    let pollIntervalId: number | null = null;

    const refreshSystemStatus = (force = false): Promise<void> => {
      if (emergencyInFlightRef.current && (!force || emergencyInFlightIsForcedRef.current)) {
        return emergencyInFlightRef.current;
      }
      const seq = ++latestSeq;
      let request: Promise<void> | null = null;
      request = (async () => {
        try {
          const [emergencyRes, readyRes] = await Promise.allSettled([
            getEmergencyDisableState(),
            getHealthReady(),
          ]);
          if (cancelled || seq !== latestSeq) return;
          if (emergencyRes.status === "fulfilled") {
            setEmergencyStatus(emergencyRes.value);
            setEmergencyCheckFailed(false);
          } else {
            setEmergencyCheckFailed(true);
          }
          if (readyRes.status === "fulfilled") {
            setHealthReady(readyRes.value);
          } else {
            setHealthReady(null);
          }
        } finally {
          if (emergencyInFlightRef.current === request) {
            emergencyInFlightRef.current = null;
            emergencyInFlightIsForcedRef.current = false;
          }
        }
      })();
      emergencyInFlightRef.current = request;
      emergencyInFlightIsForcedRef.current = force;
      return request;
    };

    const refreshReferralBadge = async () => {
      try {
        const referred = await listLocalReferrals({ status: "referred" });
        if (!cancelled && Array.isArray(referred)) {
          setPendingReferralCount(referred.length);
        }
      } catch {
        // Non-blocking badge update
      }
    };

    const stopPolling = () => {
      if (pollIntervalId !== null) {
        window.clearInterval(pollIntervalId);
        pollIntervalId = null;
      }
    };
    const startPolling = () => {
      if (pollIntervalId !== null || document.visibilityState !== "visible") {
        return;
      }
      pollIntervalId = window.setInterval(() => {
        if (document.visibilityState === "visible") {
          void refreshSystemStatus(false);
        }
      }, EMERGENCY_POLL_INTERVAL_MS);
    };

    void refreshSystemStatus(true);
    void refreshReferralBadge();
    startPolling();

    const onFocus = () => {
      void refreshSystemStatus(false);
      void refreshReferralBadge();
    };
    const onEmergencyChanged = () => void refreshSystemStatus(true);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        startPolling();
        void refreshSystemStatus(false);
      } else {
        stopPolling();
      }
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener("ckpa-emergency-change", onEmergencyChanged);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      cancelled = true;
      stopPolling();
      emergencyInFlightRef.current = null;
      emergencyInFlightIsForcedRef.current = false;
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("ckpa-emergency-change", onEmergencyChanged);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [authReady, hasToken]);

  const isLoginRoute = pathname === "/login";

  useEffect(() => {
    if (isLoginRoute) {
      isLoggingOutRef.current = false;
      return;
    }
    if (authReady && !hasToken) {
      const wasExpired = consumeSessionExpiredFlag();
      if (isLoggingOutRef.current) {
        router.replace("/login");
        return;
      }
      const currentUrl =
        typeof window !== "undefined" ? pathname + window.location.search : pathname;
      const params = new URLSearchParams();
      if (pathname !== "/") {
        params.set("next", currentUrl);
      }
      if (wasExpired) {
        params.set("reason", "expired");
      }
      const qs = params.toString();
      router.replace(qs ? `/login?${qs}` : "/login");
    }
  }, [authReady, hasToken, isLoginRoute, pathname, router]);

  async function handleLogout() {
    isLoggingOutRef.current = true;
    setLoggingOut(true);
    try {
      await logoutSession();
      router.replace("/login");
    } finally {
      if (getStoredAccessToken()) {
        isLoggingOutRef.current = false;
      }
      setLoggingOut(false);
    }
  }

  const themeToggleLabel =
    mode === "light" ? "Chuyển sang giao diện tối" : "Chuyển sang giao diện sáng";

  if (isLoginRoute && !hasToken) {
    return (
      <AstryxAppShell height="fill" contentPadding={4}>
        <div className="ckpa-login-theme-slot">
          <IconButton
            label={themeToggleLabel}
            tooltip={themeToggleLabel}
            variant="secondary"
            size="sm"
            data-testid="theme-mode-toggle"
            icon={<Icon icon={mode === "light" ? MoonIcon : SunIcon} size="sm" />}
            onClick={toggleMode}
          />
        </div>
        <Center minHeight="100%">{children}</Center>
      </AstryxAppShell>
    );
  }

  if (!isLoginRoute && (!authReady || !hasToken)) {
    return (
      <AstryxAppShell height="fill" contentPadding={4}>
        <Center minHeight="100%">
          <VStack gap={3} align="center" width="100%" maxWidth={420}>
            <SkeletonCard lines={2} showHeader label="Đang chuyển tới trang đăng nhập" />
            <Text color="secondary">Đang chuyển tới trang đăng nhập...</Text>
          </VStack>
        </Center>
      </AstryxAppShell>
    );
  }

  const emergencyBanner = emergencyStatus?.disabled ? (
    <Banner
      status="error"
      container="section"
      collapsible={false}
      role="alert"
      data-testid="emergency-disable-banner"
      title="Chế độ tạm khóa khẩn cấp (OPS 05)"
      description={
        <Text color="inherit">
          Hệ thống đang tạm ngưng sinh câu trả lời tự động
          {emergencyStatus.reason ? ` — Lý do: ${emergencyStatus.reason}` : ""}.
          {emergencyStatus.updated_at_vn
            ? ` Cập nhật: ${formatVnDateTime(emergencyStatus.updated_at_vn)}`
            : ""}
          {emergencyStatus.actor_id ? ` (${emergencyStatus.actor_id})` : ""}. Vui lòng tra cứu trực
          tiếp tại{" "}
          <Link href="/evidence" hasUnderline color="inherit">
            Kho nguồn
          </Link>{" "}
          hoặc tạo phiếu{" "}
          <Link href="/referrals" hasUnderline color="inherit">
            Chuyển xử lý
          </Link>
          .
        </Text>
      }
    />
  ) : undefined;

  const isSelected = (href: string) => {
    if (href === "/admin") {
      return pathname === "/admin";
    }
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const renderNavSections = (includeMotionIndicator: boolean) => {
    const wrapItem = (href: string, node: ReactNode) => {
      const active = isSelected(href);
      return (
        <div className="ckpa-nav-item-wrap">
          {includeMotionIndicator && active && (
            <motion.span
              layoutId="ckpa-active-nav-rail"
              transition={SPRING_SNAPPY}
              className="ckpa-nav-active-rail"
              aria-hidden="true"
            />
          )}
          {node}
        </div>
      );
    };

    return (
      <>
        <SideNavSection title="Không gian làm việc">
          {wrapItem(
            "/chat",
            <SideNavItem
              href="/chat"
              label="Tra cứu AI"
              icon={SearchIcon}
              isSelected={isSelected("/chat")}
            />
          )}
          {wrapItem(
            "/evidence",
            <SideNavItem
              href="/evidence"
              label="Kho nguồn"
              icon={BookIcon}
              isSelected={isSelected("/evidence")}
            />
          )}
          {wrapItem(
            "/referrals",
            <SideNavItem
              href="/referrals"
              label="Chuyển xử lý"
              icon={ClockIcon}
              isSelected={isSelected("/referrals")}
              endContent={
                pendingReferralCount > 0 ? (
                  <Badge variant="warning" label={pendingReferralCount} />
                ) : undefined
              }
            />
          )}
        </SideNavSection>

        {hasGovernanceItems && (
          <SideNavSection title="Quản trị & Đánh giá">
            {canAccessEvaluation &&
              wrapItem(
                "/evaluation",
                <SideNavItem
                  href="/evaluation"
                  label="Đánh giá độc lập"
                  icon={ShieldIcon}
                  isSelected={isSelected("/evaluation")}
                />
              )}
            {canAccessAdmin &&
              wrapItem(
                "/admin",
                <SideNavItem
                  href="/admin"
                  label="Quản trị vận hành"
                  icon={SlidersIcon}
                  isSelected={isSelected("/admin")}
                />
              )}
            {canAccessUsers &&
              wrapItem(
                "/admin/users",
                <SideNavItem
                  href="/admin/users"
                  label="Tài khoản & Quyền"
                  icon={UserIcon}
                  isSelected={isSelected("/admin/users")}
                />
              )}
          </SideNavSection>
        )}
      </>
    );
  };

  const sideNav = (
    <SideNav
      aria-label="Điều hướng chính"
      collapsible={{
        isCollapsed: isSideCollapsed,
        onCollapsedChange: setIsSideCollapsed,
        buttonLabel: isSideCollapsed ? "Mở rộng điều hướng" : "Thu gọn điều hướng",
      }}
      header={
        <SideNavHeading
          heading="SongNhat CKPA"
          subheading="Trợ lý chính sách nội bộ"
          headingHref="/chat"
        />
      }
    >
      {renderNavSections(true)}
    </SideNav>
  );

  const isReadyDegraded = Boolean(healthReady && healthReady.status !== "ready");
  const readyTooltip = healthReady
    ? `Đã xác thực nguồn · Sẵn sàng (${healthReady.status}) · ONNX: ${healthReady.onnx_prewarm}`
    : "Đã xác thực nguồn · Hệ thống sẵn sàng";

  const systemStatusControl = emergencyStatus?.disabled ? (
    <StatusBadge
      variant="withdrawn"
      label="Đang tạm khóa khẩn cấp"
      data-testid="topbar-system-status"
    />
  ) : emergencyCheckFailed || !emergencyStatus || isReadyDegraded ? (
    <StatusBadge
      variant="hold"
      label={isReadyDegraded ? "Hệ thống suy giảm" : "Chưa xác minh trạng thái"}
      data-testid="topbar-system-status"
    />
  ) : (
    <StatusDot
      variant="success"
      label="Đã xác thực nguồn"
      tooltip={readyTooltip}
      data-testid="topbar-system-status"
    />
  );

  const displayName = profile?.email ?? "Tài khoản nội bộ";

  const topNav = (
    <TopNav
      label="Thanh tiêu đề ứng dụng"
      heading={
        <Text type="label" weight="semibold" className="ckpa-topbar-title">
          {title}
        </Text>
      }
      endContent={
        <HStack gap={2} align="center" className="ckpa-topbar-actions">
          <button
            type="button"
            className="ckpa-cmdk-trigger"
            aria-label="Mở bảng lệnh nhanh (Ctrl+K)"
            data-testid="command-palette-trigger"
            onClick={() => setCommandOpen(true)}
          >
            <SearchIcon width={14} height={14} />
            <span className="ckpa-desktop-only">Tìm nhanh...</span>
            <kbd className="ckpa-kbd ckpa-desktop-only">Ctrl K</kbd>
          </button>
          <span className="ckpa-desktop-only">{systemStatusControl}</span>
          <IconButton
            label={themeToggleLabel}
            tooltip={themeToggleLabel}
            variant="ghost"
            size="sm"
            className="ckpa-touch-target"
            data-testid="theme-mode-toggle"
            icon={<Icon icon={mode === "light" ? MoonIcon : SunIcon} size="sm" />}
            onClick={toggleMode}
          />
          <ManualCsvFallbackPopover />
          {authReady && hasToken && (
            <DropdownMenu
              placement="below"
              alignment="end"
              menuWidth={260}
              presentation="adaptive"
              renderTrigger={(triggerProps) => (
                <IconButton
                  {...triggerProps}
                  label={`Tài khoản: ${displayName}`}
                  tooltip={`${displayName} · Giờ Việt Nam (UTC+7)`}
                  variant="ghost"
                  size="sm"
                  className="ckpa-touch-target"
                  data-testid="topbar-user-menu-trigger"
                  icon={<Avatar name={displayName} size="sm" tooltip={false} />}
                />
              )}
              header={
                <VStack gap={1} padding={2}>
                  <Text type="label" weight="semibold">
                    {displayName}
                  </Text>
                  {roles.length > 0 && (
                    <Text type="supporting" color="secondary">
                      {roles.join(", ")}
                    </Text>
                  )}
                  <HStack gap={2} align="center" wrap="wrap">
                    <Token label="Phạm vi chuẩn" size="sm" />
                    <Text type="supporting" color="secondary">
                      Giờ Việt Nam (UTC+7)
                    </Text>
                  </HStack>
                </VStack>
              }
              items={[
                {
                  id: "logout",
                  label: loggingOut ? "Đang thoát..." : "Đăng xuất",
                  icon: LogoutIcon,
                  variant: "destructive",
                  isDisabled: loggingOut,
                  onClick: () => void handleLogout(),
                },
              ]}
            />
          )}
        </HStack>
      }
    />
  );

  return (
    <>
      <AstryxAppShell
        height="fill"
        contentPadding={4}
        banner={emergencyBanner}
        sideNav={sideNav}
        mobileNav={{
          hasToggle: true,
          isOpen: mobileNavOpen,
          onOpenChange: setMobileNavOpen,
          breakpoint: "md",
          content: (
            <MobileNav
              isOpen={mobileNavOpen}
              onOpenChange={setMobileNavOpen}
              label="Điều hướng chính"
              header="SongNhat CKPA"
              data-testid="mobile-nav-drawer"
            >
              {renderNavSections(false)}
            </MobileNav>
          ),
        }}
        topNav={topNav}
      >
        <div
          className="ckpa-knw02-ribbon"
          role="note"
          aria-label="Lưu ý hướng dẫn nội bộ KNW-02"
          data-testid="knw02-ribbon"
        >
          <span className="ckpa-knw02-ribbon-text">
            <ShieldIcon width={14} height={14} />
            <span>Hướng dẫn nội bộ — không thay thế phê duyệt hay thực thi giao dịch</span>
          </span>
          <span className="ckpa-knw02-ribbon-tag">KNW-02</span>
        </div>
        {children}
      </AstryxAppShell>
      <CommandPalette
        isOpen={commandOpen}
        onClose={() => setCommandOpen(false)}
        roles={roles}
      />
    </>
  );
}
