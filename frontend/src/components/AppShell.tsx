"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Avatar } from "@astryxdesign/core/Avatar";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Center } from "@astryxdesign/core/Center";
import { DropdownMenu } from "@astryxdesign/core/DropdownMenu";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { MobileNav } from "@astryxdesign/core/MobileNav";
import { SideNav, SideNavHeading, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { Spinner } from "@astryxdesign/core/Spinner";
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
import type { EmergencyDisableState, HealthReadyResponse } from "../types/answer";
import { BookIcon, LogoutIcon, ShieldIcon, UserIcon } from "./icons";
import { ManualCsvFallbackPopover } from "./ManualCsvFallbackPopover";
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
  const [authReady, setAuthReady] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [hasToken, setHasToken] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [emergencyStatus, setEmergencyStatus] = useState<EmergencyDisableState | null>(null);
  const [emergencyCheckFailed, setEmergencyCheckFailed] = useState(false);
  const [healthReady, setHealthReady] = useState<HealthReadyResponse | null>(null);
  const [pendingReferralCount, setPendingReferralCount] = useState<number>(0);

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

  useEffect(() => {
    if (!authReady || !hasToken) {
      setEmergencyStatus(null);
      setEmergencyCheckFailed(false);
      setHealthReady(null);
      setPendingReferralCount(0);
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

  if (isLoginRoute && !hasToken) {
    return (
      <AstryxAppShell height="fill" contentPadding={4}>
        <Center minHeight="100%">{children}</Center>
      </AstryxAppShell>
    );
  }

  if (!isLoginRoute && (!authReady || !hasToken)) {
    return (
      <AstryxAppShell height="fill" contentPadding={4}>
        <Center minHeight="100%">
          <VStack gap={3} align="center">
            <Spinner label="Đang chuyển tới trang đăng nhập..." />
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

  const navSections = (
    <>
      <SideNavSection title="Không gian làm việc">
        <SideNavItem
          href="/chat"
          label="Tra cứu AI"
          icon="search"
          isSelected={isSelected("/chat")}
        />
        <SideNavItem
          href="/evidence"
          label="Kho nguồn"
          icon={BookIcon}
          isSelected={isSelected("/evidence")}
        />
        <SideNavItem
          href="/referrals"
          label="Chuyển xử lý"
          icon="clock"
          isSelected={isSelected("/referrals")}
          endContent={
            pendingReferralCount > 0 ? (
              <Badge variant="warning" label={pendingReferralCount} />
            ) : undefined
          }
        />
      </SideNavSection>

      {hasGovernanceItems && (
        <SideNavSection title="Quản trị & Đánh giá">
          {canAccessEvaluation && (
            <SideNavItem
              href="/evaluation"
              label="Đánh giá độc lập"
              icon={ShieldIcon}
              isSelected={isSelected("/evaluation")}
            />
          )}
          {canAccessAdmin && (
            <SideNavItem
              href="/admin"
              label="Quản trị vận hành"
              icon="wrench"
              isSelected={isSelected("/admin")}
            />
          )}
          {canAccessUsers && (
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

  const sideNav = (
    <SideNav
      aria-label="Điều hướng chính"
      header={
        <SideNavHeading
          heading="SongNhat CKPA"
          subheading="Trợ lý chính sách nội bộ"
          headingHref="/chat"
        />
      }
    >
      {navSections}
    </SideNav>
  );

  const mobileNav = (
    <MobileNav
      label="Điều hướng chính"
      header="SongNhat CKPA"
      data-testid="mobile-nav-drawer"
    >
      {navSections}
    </MobileNav>
  );

  const isReadyDegraded = Boolean(healthReady && healthReady.status !== "ready");
  const readyTooltip = healthReady
    ? `Đã xác thực nguồn · Sẵn sàng (${healthReady.status}) · ONNX: ${healthReady.onnx_prewarm}`
    : "Đã xác thực nguồn · Hệ thống sẵn sàng";

  const systemStatusControl = emergencyStatus?.disabled ? (
    <StatusBadge
      tone="err"
      label="Đang tạm khóa khẩn cấp"
      data-testid="topbar-system-status"
    />
  ) : emergencyCheckFailed || !emergencyStatus || isReadyDegraded ? (
    <StatusBadge
      tone="warn"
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
      startContent={
        <Text type="label" weight="semibold">
          {title}
        </Text>
      }
      endContent={
        <HStack gap={2} align="center">
          {systemStatusControl}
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
    <AstryxAppShell
      height="fill"
      contentPadding={4}
      banner={emergencyBanner}
      sideNav={sideNav}
      mobileNav={mobileNav}
      topNav={topNav}
    >
      {children}
    </AstryxAppShell>
  );
}
