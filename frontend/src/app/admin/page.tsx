"use client";

/**
 * Modular Admin Console (/admin) — RBAC-gated tab shell composing:
 * - OpsLifecyclePanel (Vận hành & Vòng đời)
 * - IngestionPanel (Nhập liệu CSV)
 * - SecurityAuditPanel (Bảo mật & Kiểm toán)
 * - CostHandoverPanel (Chi phí & Bàn giao)
 * - DiagnosticsHealthPanel (Hệ thống & Chẩn đoán)
 */

import { useCallback, useEffect, useMemo, useState } from "react";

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

type AdminTabId = "ops" | "ingestion" | "security" | "cost" | "diagnostics";

interface AdminTabDef {
  id: AdminTabId;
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
    label: "Vận hành & Vòng đời",
    testId: "admin-tab-ops",
    roles: OPS_ROLES,
  },
  {
    id: "ingestion",
    label: "Nhập liệu CSV",
    testId: "admin-tab-ingestion",
    roles: OPS_ROLES,
  },
  {
    id: "security",
    label: "Bảo mật & Kiểm toán",
    testId: "admin-tab-security",
    roles: SECURITY_ROLES,
  },
  {
    id: "cost",
    label: "Chi phí & Bàn giao",
    testId: "admin-tab-cost",
    roles: ADMIN_ALLOWED_ROLES,
  },
  {
    id: "diagnostics",
    label: "Hệ thống & Chẩn đoán",
    testId: "admin-tab-diagnostics",
    roles: OPS_ROLES,
  },
];

export default function AdminConsolePage() {
  const { showToast } = useToast();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<AdminTabId>("ops");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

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
        <Card variant="red" padding={6} role="alert">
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
    <VStack gap={4} data-testid="admin-console-page">
      <HStack justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
          <Text size="sm" color="secondary">
            Quản trị vòng đời chính sách, nhập liệu CSV, bảo mật kiểm toán, chi phí bàn giao và
            chẩn đoán hệ thống.
          </Text>
        </VStack>
        <HStack gap={1.5} wrap="wrap">
          {userRoles.map((role) => (
            <StatusBadge key={role} tone="crit" label={role} dot={false} />
          ))}
        </HStack>
      </HStack>

      {error && <Banner status="error" role="alert" collapsible={false} title={error} />}
      {notice && <Banner status="success" role="status" collapsible={false} title={notice} />}

      <TabList
        value={effectiveTab ?? "cost"}
        onChange={(next) => {
          setError(null);
          setNotice(null);
          setActiveTab(next as AdminTabId);
        }}
        role="tablist"
        aria-label="Danh mục quản trị"
        hasDivider
      >
        {visibleTabs.map((tab) => (
          <Tab key={tab.id} value={tab.id} label={tab.label} data-testid={tab.testId} />
        ))}
      </TabList>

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
    </VStack>
  );
}
