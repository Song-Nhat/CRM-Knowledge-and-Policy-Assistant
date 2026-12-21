"use client";

/**
 * Modular Admin Console (/admin) — RBAC-gated tab shell composing:
 * - OpsLifecyclePanel (Vận hành & Vòng đời)
 * - IngestionPanel (Nhập liệu CSV)
 * - SecurityAuditPanel (Bảo mật & Kiểm toán)
 * - CostHandoverPanel (Chi phí & Bàn giao)
 * - DiagnosticsHealthPanel (Hệ thống & Chẩn đoán)
 *
 * Syncs active tab to URL `?tab={lifecycle,ingestion,audit,cost,diagnostics}`
 * matching CommandPalette's route contract.
 */

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

import { CostHandoverPanel } from "../../components/admin/CostHandoverPanel";
import { DiagnosticsHealthPanel } from "../../components/admin/DiagnosticsHealthPanel";
import { IngestionPanel } from "../../components/admin/IngestionPanel";
import { OpsLifecyclePanel } from "../../components/admin/OpsLifecyclePanel";
import { SecurityAuditPanel } from "../../components/admin/SecurityAuditPanel";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { getStoredUserProfile, subscribeAuthChange, type UserProfile } from "../../lib/api";
import { PrecisionFade } from "../../lib/motion";

type AdminTabId = "ops" | "ingestion" | "security" | "cost" | "diagnostics";
type AdminTabQuery = "lifecycle" | "ingestion" | "audit" | "cost" | "diagnostics";

interface AdminTabDef {
  id: AdminTabId;
  query: AdminTabQuery;
  label: string;
  testId: string;
  roles: ReadonlySet<string>;
}

const OPS_ROLES = new Set(["administrator", "steward", "policy_owner"]);
const SECURITY_ROLES = new Set(["administrator", "privacy_security_owner"]);
const ADMIN_ALLOWED_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
  "independent_evaluator",
]);

const ADMIN_TABS: AdminTabDef[] = [
  {
    id: "ops",
    query: "lifecycle",
    label: "Vận hành & Vòng đời",
    testId: "admin-tab-ops",
    roles: OPS_ROLES,
  },
  {
    id: "ingestion",
    query: "ingestion",
    label: "Nhập liệu CSV",
    testId: "admin-tab-ingestion",
    roles: OPS_ROLES,
  },
  {
    id: "security",
    query: "audit",
    label: "Bảo mật & Kiểm toán",
    testId: "admin-tab-security",
    roles: SECURITY_ROLES,
  },
  {
    id: "cost",
    query: "cost",
    label: "Chi phí & Bàn giao",
    testId: "admin-tab-cost",
    roles: ADMIN_ALLOWED_ROLES,
  },
  {
    id: "diagnostics",
    query: "diagnostics",
    label: "Hệ thống & Chẩn đoán",
    testId: "admin-tab-diagnostics",
    roles: OPS_ROLES,
  },
];

const QUERY_TO_TAB: Record<string, AdminTabId> = {
  lifecycle: "ops",
  ops: "ops",
  ingestion: "ingestion",
  audit: "security",
  security: "security",
  cost: "cost",
  diagnostics: "diagnostics",
};

const TAB_TO_QUERY: Record<AdminTabId, AdminTabQuery> = {
  ops: "lifecycle",
  ingestion: "ingestion",
  security: "audit",
  cost: "cost",
  diagnostics: "diagnostics",
};

function useCompactLandscape(): boolean {
  const [compact, setCompact] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(max-height: 460px)");
    const sync = () => setCompact(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  return compact;
}

function AdminConsoleContent() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { showToast } = useToast();
  const isCompactHeight = useCompactLandscape();
  const tabWrapRef = useRef<HTMLDivElement>(null);

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<AdminTabId>(() => {
    const raw = searchParams.get("tab")?.toLowerCase() ?? "";
    return QUERY_TO_TAB[raw] ?? "ops";
  });
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Sync local activeTab whenever URL ?tab= changes (e.g., CommandPalette navigation or Back/Forward)
  useEffect(() => {
    const raw = searchParams.get("tab")?.toLowerCase() ?? "";
    const mapped = QUERY_TO_TAB[raw];
    if (mapped) {
      setActiveTab((prev) => (prev === mapped ? prev : mapped));
    }
  }, [searchParams]);

  const replaceTabInUrl = useCallback(
    (tabId: AdminTabId) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set("tab", TAB_TO_QUERY[tabId]);
      router.replace(`${pathname}?${params.toString()}`, { scroll: false });
    },
    [pathname, router, searchParams]
  );

  // Ensure Astryx v0.7.22 TabList overflow scroll buttons carry accessible names if rendered
  useEffect(() => {
    const container = tabWrapRef.current;
    if (!container) return;

    const patchScrollButtons = () => {
      const scrollButtons = container.querySelectorAll<HTMLButtonElement>(
        'button[tabindex="-1"]'
      );
      if (scrollButtons.length === 0) return;
      const stripRect = container.getBoundingClientRect();
      scrollButtons.forEach((btn) => {
        if (btn.getAttribute("aria-label")) return;
        const rect = btn.getBoundingClientRect();
        const isStart = rect.left + rect.width / 2 < stripRect.left + stripRect.width / 2;
        btn.setAttribute(
          "aria-label",
          isStart ? "Cuộn danh mục quản trị sang trái" : "Cuộn danh mục quản trị sang phải"
        );
        btn.setAttribute("title", isStart ? "Cuộn sang trái" : "Cuộn sang phải");
      });
    };

    patchScrollButtons();
    const observer = new MutationObserver(patchScrollButtons);
    observer.observe(container, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [authReady, profile]);

  const reportSuccess = useCallback(
    (message: string) => {
      setError(null);
      setNotice(message);
      showToast({ tone: "success", message });
    },
    [showToast]
  );

  const reportError = useCallback(
    (message: string) => {
      setNotice(null);
      setError(message);
      showToast({ tone: "error", message });
    },
    [showToast]
  );

  useEffect(() => {
    const syncProfile = () => {
      setProfile(getStoredUserProfile());
      setAuthReady(true);
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  // Prevent browser from opening dropped CSV files outside the dropzone
  useEffect(() => {
    const preventWindowDrop = (e: globalThis.DragEvent) => {
      e.preventDefault();
    };
    window.addEventListener("dragover", preventWindowDrop);
    window.addEventListener("drop", preventWindowDrop);
    return () => {
      window.removeEventListener("dragover", preventWindowDrop);
      window.removeEventListener("drop", preventWindowDrop);
    };
  }, []);

  const userRoles = useMemo(() => profile?.roles ?? [], [profile]);
  const canAccessAdmin = useMemo(
    () => userRoles.some((role) => ADMIN_ALLOWED_ROLES.has(role)),
    [userRoles]
  );
  const canManagePolicies = useMemo(
    () => userRoles.some((r) => r === "administrator" || r === "policy_owner"),
    [userRoles]
  );
  const canReindexEmbeddings = useMemo(
    () => userRoles.some((r) => r === "administrator" || r === "steward"),
    [userRoles]
  );
  const canExportHandover = useMemo(
    () =>
      userRoles.some(
        (r) =>
          r === "administrator" ||
          r === "policy_owner" ||
          r === "steward" ||
          r === "privacy_security_owner"
      ),
    [userRoles]
  );

  const visibleTabs = useMemo(
    () => ADMIN_TABS.filter((tab) => userRoles.some((role) => tab.roles.has(role))),
    [userRoles]
  );

  const effectiveTab = useMemo<AdminTabId | undefined>(() => {
    if (visibleTabs.length === 0) return undefined;
    return visibleTabs.some((tab) => tab.id === activeTab) ? activeTab : visibleTabs[0].id;
  }, [visibleTabs, activeTab]);

  if (!authReady) {
    return (
      <VStack gap={4}>
        <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
        <SkeletonCard lines={3} label="Đang kiểm tra quyền truy cập" />
      </VStack>
    );
  }

  if (!canAccessAdmin) {
    return (
      <VStack gap={4} data-testid="admin-forbidden">
        <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
        <Card
          padding={6}
          role="alert"
          style={{
            backgroundColor: "var(--ckpa-status-withdrawn-bg)",
            border: "1px solid var(--ckpa-status-withdrawn-border)",
          }}
        >
          <VStack gap={3} align="start">
            <Heading level={2}>Không có quyền truy cập</Heading>
            <Text size="sm">
              Trang này chỉ dành cho Quản trị viên, Quản trị tri thức (Steward), Chủ sở hữu chính
              sách, Chủ sở hữu Bảo mật/Quyền riêng tư hoặc Đánh giá viên độc lập.
            </Text>
            <Button label="Quay lại Tra cứu" variant="primary" href="/chat" />
          </VStack>
        </Card>
      </VStack>
    );
  }

  return (
    <VStack gap={isCompactHeight ? 2 : 4} data-testid="admin-console-page">
      <HStack
        justify="between"
        align={isCompactHeight ? "center" : "start"}
        wrap="wrap"
        gap={isCompactHeight ? 2 : 3}
      >
        <VStack gap={isCompactHeight ? 0 : 1}>
          <div
            style={
              isCompactHeight
                ? { fontSize: "18px", lineHeight: "24px", fontWeight: 700 }
                : undefined
            }
          >
            <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
          </div>
          {!isCompactHeight && (
            <Text size="sm" color="secondary">
              Quản trị vòng đời chính sách, nhập liệu CSV, bảo mật kiểm toán, chi phí bàn giao và
              chẩn đoán hệ thống.
            </Text>
          )}
        </VStack>
        <HStack gap={2} wrap="wrap" align="center">
          {userRoles.map((role) => (
            <StatusBadge
              key={role}
              variant={role === "administrator" || role === "policy_owner" ? "owner_reviewed" : "draft"}
              label={role}
              dot={false}
            />
          ))}
        </HStack>
      </HStack>

      {error && <Banner status="error" role="alert" collapsible={false} title={error} />}
      {notice && <Banner status="success" role="status" collapsible={false} title={notice} />}

      <div
        ref={tabWrapRef}
        style={{
          borderRadius: "10px",
          backgroundColor: "var(--ckpa-surface-base)",
          border: "1px solid var(--ckpa-border-hairline)",
          paddingInline: isCompactHeight ? "6px" : "8px",
          paddingBlock: isCompactHeight ? "2px" : "4px",
        }}
      >
        <TabList
          value={effectiveTab ?? "cost"}
          size="sm"
          onChange={(next) => {
            const nextId = next as AdminTabId;
            setError(null);
            setNotice(null);
            setActiveTab(nextId);
            replaceTabInUrl(nextId);
          }}
          role="tablist"
          aria-label="Danh mục quản trị"
          hasDivider={false}
        >
          {visibleTabs.map((tab) => (
            <Tab key={tab.id} value={tab.id} label={tab.label} data-testid={tab.testId} />
          ))}
        </TabList>
      </div>

      {effectiveTab && (
        <PrecisionFade key={effectiveTab} y={6} duration={0.28}>
          {effectiveTab === "ops" && (
            <OpsLifecyclePanel
              canManagePolicies={canManagePolicies}
              canReindexEmbeddings={canReindexEmbeddings}
              onSuccess={reportSuccess}
              onError={reportError}
            />
          )}

          {effectiveTab === "ingestion" && (
            <IngestionPanel onSuccess={reportSuccess} onError={reportError} />
          )}

          {effectiveTab === "security" && <SecurityAuditPanel onError={reportError} />}

          {effectiveTab === "cost" && (
            <CostHandoverPanel
              canViewCostMeter={canManagePolicies}
              canExportHandover={canExportHandover}
              onSuccess={reportSuccess}
              onError={reportError}
            />
          )}

          {effectiveTab === "diagnostics" && (
            <DiagnosticsHealthPanel onSuccess={reportSuccess} onError={reportError} />
          )}
        </PrecisionFade>
      )}
    </VStack>
  );
}

export default function AdminConsolePage() {
  return (
    <Suspense
      fallback={
        <VStack gap={4}>
          <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
          <SkeletonCard lines={4} label="Đang tải giao diện quản trị" />
        </VStack>
      }
    >
      <AdminConsoleContent />
    </Suspense>
  );
}
