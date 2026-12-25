"use client";

import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { CommandPalette, CommandPaletteInput } from "@astryxdesign/core/CommandPalette";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { SideNav, SideNavHeading, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { TopNav } from "@astryxdesign/core/TopNav";
import { createStaticSource, type SearchableItem } from "@astryxdesign/core/Typeahead";
import { VStack } from "@astryxdesign/core/VStack";
import {
  canAccessAdminConsole,
  canGovernUsers,
  consumeSessionExpiredFlag,
  getEmergencyDisableState,
  getStoredAccessToken,
  logoutSession,
  useAuthSession,
} from "../lib/api";
import { formatVnDateTime } from "../lib/format";
import type { EmergencyDisableState } from "../types/answer";
import { StatusBadge } from "./ui/StatusBadge";

const NAV_ITEMS = [
  { href: "/chat", label: "Tra cứu", key: "chat", icon: "search" as const },
  { href: "/evidence", label: "Kho nguồn", key: "evidence", icon: "info" as const },
  { href: "/referrals", label: "Chuyển xử lý", key: "referrals", icon: "clock" as const },
  { href: "/admin", label: "Quản trị", key: "admin", icon: "wrench" as const },
  { href: "/admin/users", label: "Tài khoản & Quyền", key: "users", icon: "checkDouble" as const },
];

const ROUTE_TITLES: Record<string, string> = {
  "/": "Tổng quan",
  "/login": "Đăng nhập hệ thống",
  "/chat": "Tra cứu chính sách",
  "/evidence": "Kho nguồn & Phiên bản",
  "/referrals": "Chuyển xử lý & Phản hồi",
  "/admin": "Quản trị & Thu hồi",
  "/admin/users": "Tài khoản & Phân quyền RBAC",
};

type CommandPaletteAction =
  | { kind: "route"; href: string }
  | { kind: "fallback" }
  | { kind: "sample"; query: string };

interface CommandPaletteAuxData {
  group: string;
  keywords: string[];
  action: CommandPaletteAction;
}

type CommandPaletteEntry = SearchableItem<CommandPaletteAuxData>;

const COMMAND_PALETTE_SAMPLES: readonly {
  id: string;
  label: string;
  query: string;
  keywords: string[];
}[] = [
  {
    id: "sample-b2b-discount",
    label: "Chiết khấu 12% B2B",
    query: "Báo giá chiết khấu 12% cho khách B2B cần ai duyệt?",
    keywords: ["chiet khau", "b2b", "bao gia", "duyet", "12%"],
  },
  {
    id: "sample-warranty-7d",
    label: "Đổi mới lỗi 7 ngày",
    query:
      "Quy trình bảo hành đổi trả sản phẩm lỗi trong 7 ngày đầu cần chứng từ và thẩm quyền nào?",
    keywords: ["bao hanh", "doi moi", "doi tra", "7 ngay", "loi"],
  },
  {
    id: "sample-crm-export",
    label: "Xuất dữ liệu KH",
    query:
      "Nhân viên kinh doanh cần điều kiện và phê duyệt gì khi xuất dữ liệu khách hàng từ CRM?",
    keywords: ["xuat du lieu", "crm", "khach hang", "export"],
  },
  {
    id: "sample-vip-exception",
    label: "Ngoại lệ báo giá VIP",
    query:
      "Trường hợp xin ngoại lệ thời hạn thanh toán cho khách hàng VIP cần chuyển đầu mối nào xử lý?",
    keywords: ["ngoai le", "vip", "thanh toan", "bao gia"],
  },
];

const EMERGENCY_POLL_INTERVAL_MS = 15_000;
const COMPACT_VIEWPORT_MEDIA_QUERY = "(max-width: 767px)";

function useIsCompactViewport(): boolean {
  const [isCompact, setIsCompact] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia(COMPACT_VIEWPORT_MEDIA_QUERY);
    setIsCompact(mq.matches);
    const handleChange = (event: MediaQueryListEvent) => {
      setIsCompact(event.matches);
    };
    mq.addEventListener("change", handleChange);
    return () => mq.removeEventListener("change", handleChange);
  }, []);

  return isCompact;
}

function hasOpenOverlayOrDialog(): boolean {
  if (
    document.querySelector(
      '[role="dialog"][aria-modal="true"], dialog[open], [role="combobox"][aria-expanded="true"]'
    )
  ) {
    return true;
  }
  try {
    return Boolean(
      document.querySelector(
        'dialog:popover-open, [role="dialog"]:popover-open, :popover-open [role="listbox"]'
      )
    );
  } catch {
    return false;
  }
}

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const router = useRouter();
  const { authReady, hasToken, profile } = useAuthSession();
  const isCompactViewport = useIsCompactViewport();
  const [fallbackOpen, setFallbackOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [emergencyStatus, setEmergencyStatus] = useState<EmergencyDisableState | null>(null);
  const [emergencyCheckFailed, setEmergencyCheckFailed] = useState(false);
  const isLoggingOutRef = useRef(false);
  const emergencyInFlightRef = useRef<Promise<void> | null>(null);
  const emergencyInFlightIsForcedRef = useRef(false);

  const isLoginRoute = pathname === "/login";
  const title = ROUTE_TITLES[pathname] ?? "SongNhat CKPA";
  const canAccessAdmin = canAccessAdminConsole(profile?.roles);
  const canAccessUsers = canGovernUsers(profile?.roles);
  const visibleNavItems = NAV_ITEMS.filter((item) => {
    if (item.key === "admin") return canAccessAdmin;
    if (item.key === "users") return canAccessUsers;
    return true;
  });

  const { commandSource, commandActions } = useMemo(() => {
    const entries: CommandPaletteEntry[] = [
      {
        id: "nav-home",
        label: "Tổng quan",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["tong quan", "trang chu", "home"],
          action: { kind: "route", href: "/" },
        },
      },
      {
        id: "nav-chat",
        label: "Tra cứu chính sách",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["tra cuu", "chat", "hoi dap", "chinh sach"],
          action: { kind: "route", href: "/chat" },
        },
      },
      {
        id: "nav-evidence",
        label: "Kho nguồn & Phiên bản",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["kho nguon", "phien ban", "evidence", "dieu khoan"],
          action: { kind: "route", href: "/evidence" },
        },
      },
      {
        id: "nav-referrals",
        label: "Chuyển xử lý & Phản hồi",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["chuyen xu ly", "phan hoi", "referral", "feedback"],
          action: { kind: "route", href: "/referrals" },
        },
      },
    ];

    if (canAccessAdmin) {
      entries.push({
        id: "nav-admin",
        label: "Quản trị & Thu hồi",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["quan tri", "thu hoi", "admin", "csv", "effort"],
          action: { kind: "route", href: "/admin" },
        },
      });
    }

    if (canAccessUsers) {
      entries.push({
        id: "nav-users",
        label: "Tài khoản & Quyền",
        auxiliaryData: {
          group: "Điều hướng",
          keywords: ["tai khoan", "phan quyen", "rbac", "users", "iam"],
          action: { kind: "route", href: "/admin/users" },
        },
      });
    }

    entries.push({
      id: "action-fallback",
      label: "Tài liệu dự phòng",
      auxiliaryData: {
        group: "Thao tác nhanh",
        keywords: ["du phong", "csv", "thu cong", "fallback", "tam khoa"],
        action: { kind: "fallback" },
      },
    });

    for (const sample of COMMAND_PALETTE_SAMPLES) {
      entries.push({
        id: sample.id,
        label: sample.label,
        auxiliaryData: {
          group: "Tình huống mẫu",
          keywords: sample.keywords,
          action: { kind: "sample", query: sample.query },
        },
      });
    }

    const actions = new Map<string, CommandPaletteAction>();
    for (const entry of entries) {
      if (entry.auxiliaryData?.action) {
        actions.set(entry.id, entry.auxiliaryData.action);
      }
    }

    const source = createStaticSource(entries, {
      keywords: (item) => [
        ...(item.auxiliaryData?.keywords ?? []),
        item.auxiliaryData?.group ?? "",
      ],
    });

    return { commandSource: source, commandActions: actions };
  }, [canAccessAdmin, canAccessUsers]);

  const handleCommandSelect = useCallback(
    (selectedId: string) => {
      const action = commandActions.get(selectedId);
      if (!action) return;
      setCommandPaletteOpen(false);
      if (action.kind === "route") {
        router.push(action.href);
        return;
      }
      if (action.kind === "fallback") {
        setFallbackOpen((open) => !open);
        return;
      }
      if (pathname === "/chat") {
        window.dispatchEvent(new CustomEvent<string>("ckpa-chat-prefill", { detail: action.query }));
      } else {
        router.push(`/chat?q=${encodeURIComponent(action.query)}`);
      }
    },
    [commandActions, pathname, router]
  );

  useEffect(() => {
    setMobileNavOpen(false);
    setCommandPaletteOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!authReady || !hasToken || isLoginRoute) {
      setCommandPaletteOpen(false);
      return;
    }
    const handleShortcut = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [authReady, hasToken, isLoginRoute]);

  useEffect(() => {
    if (!fallbackOpen) return;
    let overlayOpenOnEscape = false;
    const handleKeyDownCapture = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      overlayOpenOnEscape = hasOpenOverlayOrDialog();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const hadOpenOverlay = overlayOpenOnEscape;
      overlayOpenOnEscape = false;
      if (
        event.defaultPrevented ||
        event.isComposing ||
        hadOpenOverlay ||
        hasOpenOverlayOrDialog()
      ) {
        return;
      }
      setFallbackOpen(false);
    };
    window.addEventListener("keydown", handleKeyDownCapture, true);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDownCapture, true);
      window.removeEventListener("keydown", handleKeyDown);
    };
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
        <VStack gap={1.5}>
          {isCompactViewport && authReady && hasToken && (
            <Token
              label={profile?.email ?? "Đã đăng nhập"}
              size="sm"
              description={profile?.roles?.join(", ") ?? undefined}
            />
          )}
          <Token label="Phạm vi chuẩn" size="sm" />
          <Text type="supporting" color="secondary">
            Giờ Việt Nam (UTC+7)
          </Text>
        </VStack>
      }
    >
      <SideNavSection title="Khu vực làm việc" isHeaderHidden>
        {visibleNavItems.map((item) => {
          const active =
            item.href === "/admin"
              ? pathname === "/admin"
              : pathname === item.href || pathname.startsWith(`${item.href}/`);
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
        <HStack gap={2} align="center" wrap="wrap" style={{ minWidth: 0 }}>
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
          {authReady && hasToken && !isLoginRoute &&
            (isCompactViewport ? (
              <IconButton
                label="Tìm nhanh"
                variant="ghost"
                size="sm"
                icon={<Icon icon="search" size="sm" color="inherit" />}
                tooltip="Mở hộp lệnh nhanh (Ctrl+K)"
                data-testid="command-palette-trigger"
                onClick={() => setCommandPaletteOpen(true)}
              />
            ) : (
              <Button
                label="Tìm nhanh"
                variant="ghost"
                size="sm"
                icon={<Icon icon="search" size="sm" color="inherit" />}
                tooltip="Mở hộp lệnh nhanh (Ctrl+K)"
                data-testid="command-palette-trigger"
                onClick={() => setCommandPaletteOpen(true)}
              />
            ))}
          <Button
            label="Tài liệu dự phòng"
            variant="secondary"
            size="sm"
            aria-expanded={fallbackOpen}
            onClick={() => setFallbackOpen((open) => !open)}
          />
          {authReady && hasToken && (
            <>
              {!isCompactViewport && (
                <Token
                  label={profile?.email ?? "Đã đăng nhập"}
                  size="sm"
                  description={profile?.roles?.join(", ") ?? undefined}
                />
              )}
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
      mobileNav={{ isOpen: mobileNavOpen, onOpenChange: setMobileNavOpen }}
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

      {authReady && hasToken && !isLoginRoute && (
        <CommandPalette
          isOpen={commandPaletteOpen}
          onOpenChange={setCommandPaletteOpen}
          searchSource={commandSource}
          onValueChange={handleCommandSelect}
          label="Hộp lệnh nhanh"
          emptySearchText="Không tìm thấy lệnh phù hợp"
          data-testid="command-palette"
          input={
            <CommandPaletteInput
              placeholder="Tìm trang, tài liệu dự phòng hoặc tình huống mẫu..."
              label="Tìm kiếm lệnh nhanh"
            />
          }
        />
      )}
    </AstryxAppShell>
  );
}
