"use client";

/**
 * Admin Console (/admin) — RBAC/SoD-gated 4-tab shell with URL-synced tabs,
 * lazy-loaded tab modules, and unified 2-step ConfirmDialog governance.
 */

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { canAccessAdminConsole, canManageKnowledgeOps, formatApiError, useAuthSession } from "../../lib/api";
import type { PilotArm, PilotEffortOutcome } from "../../types/answer";
import type { AdminConfirmRequest } from "./_components/AdminEmergencyEffortTabs";
import AdminLoading from "./loading";

const AdminOpsTab = dynamic(() => import("./_components/AdminOpsTab"), {
  ssr: false, loading: () => <SkeletonCard lines={4} label="Đang tải độ mới dữ liệu và vận hành" />,
});
const AdminCostExitTab = dynamic(() => import("./_components/AdminCostExitTab"), {
  ssr: false, loading: () => <SkeletonCard lines={3} label="Đang tải định mức và chi phí" />,
});
const AdminEmergencyTab = dynamic(
  () => import("./_components/AdminEmergencyEffortTabs").then((m) => m.AdminEmergencyTab),
  { ssr: false, loading: () => <SkeletonCard lines={2} label="Đang tải trạng thái tạm khóa" /> }
);
const AdminEffortTab = dynamic(
  () => import("./_components/AdminEmergencyEffortTabs").then((m) => m.AdminEffortTab),
  { ssr: false, loading: () => <SkeletonCard lines={4} label="Đang tải nhật ký nỗ lực Pilot" /> }
);

type AdminTabId = "ops" | "cost" | "emergency" | "effort";

const ADMIN_TABS: { id: AdminTabId; label: string; testId: string }[] = [
  { id: "ops", label: "Độ mới dữ liệu & Vận hành", testId: "admin-tab-ops" },
  { id: "cost", label: "Định mức & Chi phí", testId: "admin-tab-cost" },
  { id: "emergency", label: "Tạm khóa khẩn cấp", testId: "admin-tab-emergency" },
  { id: "effort", label: "Nhật ký nỗ lực Pilot", testId: "admin-tab-effort" },
];
const VALID_TABS = new Set<string>(ADMIN_TABS.map((t) => t.id));
const VALID_ARMS = new Set<string>(["arm_a_manual", "arm_b_ckpa"]);
const VALID_OUTCOMES = new Set<string>(["resolved", "needs_referral", "manual_lookup_needed", "unused_or_abandoned"]);

function AdminConsoleContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { authReady, profile } = useAuthSession();

  const rawTab = searchParams.get("tab");
  const urlTab: AdminTabId = rawTab && VALID_TABS.has(rawTab) ? (rawTab as AdminTabId) : "ops";
  const rawArm = searchParams.get("pilot_arm");
  const urlPilotArm: PilotArm | "" = rawArm && VALID_ARMS.has(rawArm) ? (rawArm as PilotArm) : "";
  const rawOutcome = searchParams.get("outcome");
  const urlOutcome: PilotEffortOutcome | "" =
    rawOutcome && VALID_OUTCOMES.has(rawOutcome) ? (rawOutcome as PilotEffortOutcome) : "";

  const [activeTab, setActiveTab] = useState<AdminTabId>(urlTab);
  const [error, setError] = useState<string | null>(null);
  const [confirmAction, setConfirmAction] = useState<AdminConfirmRequest | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);

  const roles = profile?.roles;
  const canAccessAdmin = canAccessAdminConsole(roles);
  const canManageOps = canManageKnowledgeOps(roles);
  const isEffortOnly = canAccessAdmin && !canManageOps;
  const canManagePolicies = Boolean(roles?.some((r) => r === "administrator" || r === "policy_owner"));
  const canReindexEmbeddings = Boolean(roles?.some((r) => r === "administrator" || r === "steward"));
  const includesAuditLogs = Boolean(roles?.some((r) => r === "administrator" || r === "privacy_security_owner"));

  // Derive synchronously so SoD effort-only roles never mount or fetch Tabs 1-3 for even one frame.
  const effectiveTab: AdminTabId = isEffortOnly ? "effort" : activeTab;
  const visibleTabs = canManageOps ? ADMIN_TABS : ADMIN_TABS.filter((tab) => tab.id === "effort");

  const replaceUrlParams = useCallback(
    (mutate: (params: URLSearchParams) => void) => {
      const currentQs =
        typeof window !== "undefined" ? window.location.search.replace(/^\?/, "") : searchParams.toString();
      const params = new URLSearchParams(currentQs);
      mutate(params);
      const nextQs = params.toString();
      if (nextQs !== currentQs) {
        router.replace(nextQs ? `${pathname}?${nextQs}` : pathname, { scroll: false });
      }
    },
    [pathname, router, searchParams]
  );

  useEffect(() => { setActiveTab(isEffortOnly ? "effort" : urlTab); }, [isEffortOnly, urlTab]);

  useEffect(() => {
    if (!authReady || !canAccessAdmin) return;
    if (isEffortOnly && rawTab !== null && rawTab !== "effort") {
      replaceUrlParams((params) => params.set("tab", "effort"));
    } else if (!isEffortOnly && rawTab !== null && !VALID_TABS.has(rawTab)) {
      replaceUrlParams((params) => params.delete("tab"));
    }
  }, [authReady, canAccessAdmin, isEffortOnly, rawTab, replaceUrlParams]);

  const clearError = useCallback(() => setError(null), []);
  const reportError = useCallback((message: string) => setError(message), []);
  const reportSuccess = useCallback((message: string) => {
    setError(null);
    showToast({ tone: "success", message });
  }, [showToast]);
  const handleRequestConfirm = useCallback((request: AdminConfirmRequest) => {
    setError(null);
    setConfirmError(null);
    setConfirmAction(request);
  }, []);

  async function handleConfirmExecute() {
    if (!confirmAction || confirmBusy) return;
    setConfirmBusy(true);
    setConfirmError(null);
    try {
      await confirmAction.execute();
      setConfirmAction(null);
    } catch (err) {
      setConfirmError(formatApiError(err, confirmAction.errorFallback ?? "Không thể thực hiện thao tác xác nhận."));
    } finally {
      setConfirmBusy(false);
    }
  }

  function handleTabChange(next: string) {
    if (!VALID_TABS.has(next)) return;
    const nextTab = next as AdminTabId;
    if (isEffortOnly && nextTab !== "effort") return;
    setError(null);
    setActiveTab(nextTab);
    replaceUrlParams((params) => {
      if (!isEffortOnly && nextTab === "ops") params.delete("tab");
      else params.set("tab", nextTab);
      if (nextTab !== "effort") {
        params.delete("pilot_arm");
        params.delete("outcome");
      }
    });
  }

  const handleSyncEffortFilters = useCallback(
    (filters: { pilotArm: PilotArm | ""; outcome: PilotEffortOutcome | "" }) => {
      replaceUrlParams((params) => {
        params.set("tab", "effort");
        if (filters.pilotArm) params.set("pilot_arm", filters.pilotArm);
        else params.delete("pilot_arm");
        if (filters.outcome) params.set("outcome", filters.outcome);
        else params.delete("outcome");
      });
    },
    [replaceUrlParams]
  );

  if (!authReady) return <AdminLoading />;
  if (!canAccessAdmin) {
    return (
      <VStack gap={4}>
        <Heading level={1} textWrap="balance">Quản trị vận hành &amp; Pilot</Heading>
        <Card variant="red" padding={6} role="alert">
          <VStack gap={3} align="start">
            <Heading level={2} textWrap="balance">Không có quyền truy cập</Heading>
            <Text size="sm" textWrap="pretty">
              Trang này chỉ dành cho Quản trị viên, Steward, Chủ sở hữu chính sách, Quản trị Bảo mật/Quyền riêng tư hoặc Đánh giá độc lập.
            </Text>
            <Button label="Quay lại Tra cứu" variant="primary" href="/chat" />
          </VStack>
        </Card>
      </VStack>
    );
  }

  const tabCallbacks = { onReportSuccess: reportSuccess, onReportError: reportError, onClearError: clearError };
  return (
    <VStack gap={4}>
      <HStack justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1} textWrap="balance">Quản trị vận hành &amp; Pilot</Heading>
          <Text size="sm" color="secondary" textWrap="pretty">
            Giám sát độ mới nguồn, định mức hàng tháng, tạm khóa khẩn cấp và đo lường nỗ lực Pilot.
          </Text>
        </VStack>
        <HStack gap={1.5} wrap="wrap">
          {roles?.map((role) => <StatusBadge key={role} tone="crit" label={role} dot={false} />)}
        </HStack>
      </HStack>

      {error && <Banner status="error" role="alert" title={error} />}

      <TabList value={effectiveTab} onChange={handleTabChange} role="tablist" aria-label="Danh mục quản trị" hasDivider>
        {visibleTabs.map((tab) => (
          <Tab key={tab.id} id={`admin-tab-${tab.id}`} value={tab.id} label={tab.label} panelId={`admin-panel-${tab.id}`} data-testid={tab.testId} />
        ))}
      </TabList>

      {canManageOps && effectiveTab === "ops" && (
        <AdminOpsTab {...tabCallbacks} canManagePolicies={canManagePolicies} canReindexEmbeddings={canReindexEmbeddings} onRequestConfirm={handleRequestConfirm} />
      )}
      {canManageOps && effectiveTab === "cost" && (
        <AdminCostExitTab {...tabCallbacks} canManagePolicies={canManagePolicies} includesAuditLogs={includesAuditLogs} />
      )}
      {canManageOps && effectiveTab === "emergency" && (
        <AdminEmergencyTab {...tabCallbacks} canManagePolicies={canManagePolicies} onRequestConfirm={handleRequestConfirm} />
      )}
      {effectiveTab === "effort" && (
        <AdminEffortTab {...tabCallbacks} initialPilotArm={urlPilotArm} initialOutcome={urlOutcome} onSyncFilters={handleSyncEffortFilters} />
      )}

      <ConfirmDialog
        open={confirmAction !== null}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        tone={confirmAction?.tone ?? "danger"}
        requireCheckLabel={confirmAction?.requireCheckLabel}
        confirmLabel={confirmAction?.confirmLabel ?? "Xác nhận"}
        cancelLabel="Hủy"
        busy={confirmBusy}
        errorMessage={confirmError}
        onCancel={() => { if (!confirmBusy) { setConfirmError(null); setConfirmAction(null); } }}
        onConfirm={() => void handleConfirmExecute()}
      />
    </VStack>
  );
}

export default function AdminConsolePage() {
  return <Suspense fallback={<AdminLoading />}><AdminConsoleContent /></Suspense>;
}
