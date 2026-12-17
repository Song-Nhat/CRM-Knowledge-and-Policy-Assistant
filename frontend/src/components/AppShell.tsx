"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { SideNav, SideNavHeading, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { TopNav } from "@astryxdesign/core/TopNav";
import { VStack } from "@astryxdesign/core/VStack";
import {
  consumeSessionExpiredFlag,
  getEmergencyDisableState,
  getStoredAccessToken,
  getStoredUserProfile,
  logoutSession,
  subscribeAuthChange,
  type UserProfile,
} from "../lib/api";
import { formatVnDateTime } from "../lib/format";
import type { EmergencyDisableState } from "../types/answer";
import { StatusBadge } from "./ui/StatusBadge";

const NAV_ITEMS = [
  { href: "/chat", label: "Tra cứu", key: "chat", icon: "search" as const },
  { href: "/evidence", label: "Kho nguồn", key: "evidence", icon: "info" as const },
  { href: "/referrals", label: "Chuyển xử lý", key: "referrals", icon: "clock" as const },
  { href: "/admin", label: "Quản trị", key: "admin", icon: "wrench" as const },
  { href: "/admin/users", label: "Tài khoản & Quyền", key: "users", icon: "settings" as const },
];

const ADMIN_NAV_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
  "independent_evaluator",
]);

const USER_GOV_NAV_ROLES = new Set(["administrator", "privacy_security_owner"]);

const ROUTE_TITLES: Record<string, string> = {
  "/": "Tổng quan",
  "/login": "Đăng nhập hệ thống",
  "/chat": "Tra cứu chính sách",
  "/evidence": "Kho nguồn & Phiên bản",
  "/referrals": "Chuyển xử lý & Phản hồi",
  "/admin": "Quản trị & Thu hồi",
  "/admin/users": "Tài khoản & Phân quyền RBAC",
};

const EMERGENCY_POLL_INTERVAL_MS = 15_000;

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const router = useRouter();
  const [fallbackOpen, setFallbackOpen] = useState(false);
  const [authReady, setAuthReady] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [hasToken, setHasToken] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [emergencyStatus, setEmergencyStatus] = useState<EmergencyDisableState | null>(null);
  const [emergencyCheckFailed, setEmergencyCheckFailed] = useState(false);
  const isLoggingOutRef = useRef(false);
  const emergencyInFlightRef = useRef<Promise<void> | null>(null);
  const emergencyInFlightIsForcedRef = useRef(false);

  const title = ROUTE_TITLES[pathname] ?? "SongNhat CKPA";
  const canAccessAdmin = Boolean(profile?.roles?.some((role) => ADMIN_NAV_ROLES.has(role)));
  const canAccessUsers = Boolean(profile?.roles?.some((role) => USER_GOV_NAV_ROLES.has(role)));
  const visibleNavItems = NAV_ITEMS.filter((item) => {
    if (item.key === "admin") return canAccessAdmin;
    if (item.key === "users") return canAccessUsers;
    return true;
  });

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
    if (!fallbackOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setFallbackOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [fallbackOpen]);

  useEffect(() => {
    if (!authReady || !hasToken) {
      setEmergencyStatus(null);
      setEmergencyCheckFailed(false);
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
    const refreshEmergency = (force = false): Promise<void> => {
      if (emergencyInFlightRef.current && (!force || emergencyInFlightIsForcedRef.current)) {
        return emergencyInFlightRef.current;
      }
      const seq = ++latestSeq;
      let request: Promise<void> | null = null;
      request = (async () => {
        try {
          const state = await getEmergencyDisableState();
          if (!cancelled && seq === latestSeq) {
            setEmergencyStatus(state);
            setEmergencyCheckFailed(false);
          }
        } catch {
          if (!cancelled && seq === latestSeq) {
            setEmergencyCheckFailed(true);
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
          void refreshEmergency(false);
        }
      }, EMERGENCY_POLL_INTERVAL_MS);
    };

    void refreshEmergency(true);
    startPolling();

    const onFocus = () => void refreshEmergency(false);
    const onEmergencyChanged = () => void refreshEmergency(true);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        startPolling();
        void refreshEmergency(false);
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

  const sideNav = (
    <SideNav
      aria-label="Điều hướng chính"
      header={
        <SideNavHeading
          heading="SongNhat CKPA"
          subheading="Trợ lý chính sách nội bộ"
          headingHref="/"
        />
      }
      footer={
        <VStack gap={1}>
          <Token label="Phạm vi chuẩn" size="sm" />
          <Text type="supporting" color="secondary">
            Giờ Việt Nam (UTC+7)
          </Text>
        </VStack>
      }
    >
      <SideNavSection title="Khu vực làm việc" isHeaderHidden>
        {visibleNavItems.map((item) => {
          const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
          return (
            <SideNavItem
              key={item.href}
              href={item.href}
              label={item.label}
              icon={item.icon}
              isSelected={active}
            />
          );
        })}
      </SideNavSection>
    </SideNav>
  );

  const topNav = (
    <TopNav
      label="Thanh tiêu đề ứng dụng"
      startContent={
        <Text type="label" weight="semibold">
          {title}
        </Text>
      }
      endContent={
        <HStack gap={2} align="center" wrap="wrap">
          {emergencyStatus?.disabled ? (
            <StatusBadge
              tone="err"
              label="Đang tạm khóa khẩn cấp"
              data-testid="topbar-system-status"
            />
          ) : emergencyCheckFailed || !emergencyStatus ? (
            <StatusBadge
              tone="warn"
              label="Chưa xác minh trạng thái"
              data-testid="topbar-system-status"
            />
          ) : (
            <StatusBadge
              tone="ok"
              label="Đã xác thực nguồn"
              data-testid="topbar-system-status"
            />
          )}
          <Button
            label="Tài liệu dự phòng"
            variant="secondary"
            size="sm"
            aria-expanded={fallbackOpen}
            onClick={() => setFallbackOpen((open) => !open)}
          />
          {authReady && hasToken && (
            <>
              <Token
                label={profile?.email ?? "Đã đăng nhập"}
                size="sm"
                description={profile?.roles?.join(", ") ?? undefined}
              />
              <Button
                label={loggingOut ? "Đang thoát..." : "Đăng xuất"}
                variant="ghost"
                size="sm"
                isDisabled={loggingOut}
                onClick={() => void handleLogout()}
              />
            </>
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
      topNav={topNav}
    >
      <VStack gap={4}>
        {fallbackOpen && (
          <Banner
            status="warning"
            collapsible={false}
            role="note"
            title="Tài liệu dự phòng thủ công:"
            description="Khi hệ thống tạm khóa, tra cứu 2 tệp CSV đã phê duyệt tại kho nội bộ (08:00 - 17:00 VN)."
            isDismissable
            dismissLabel="Đóng"
            onDismiss={() => setFallbackOpen(false)}
          />
        )}
        {children}
      </VStack>
    </AstryxAppShell>
  );
}
