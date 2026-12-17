"use client";

/**
 * Admin Console (/admin) — Độ mới dữ liệu & Vận hành, Định mức & Chi phí,
 * Tạm khóa khẩn cấp (OPS 05) và Nhật ký nỗ lực Pilot (Gate G3), sử dụng Astryx.
 * Preserves RBAC SoD (reader blocked, independent_evaluator/privacy_security_owner -> effort-only,
 * steward -> read-only emergency), 2-step ConfirmDialog, and zero client persistence.
 */

import {
  useCallback,
  useEffect,
  useState,
  type DragEvent,
  type FormEvent,
  type ReactNode,
} from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { DateInput } from "@astryxdesign/core/DateInput";
import { FileInput } from "@astryxdesign/core/FileInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import { Tab, TabList } from "@astryxdesign/core/TabList";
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

import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge, type StatusTone } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  downloadOpenExportBundle,
  downloadPilotEffortCsv,
  formatApiError,
  getAdminOpsSummary,
  getEmergencyDisableState,
  getMonthlyCostMeter,
  getSnapshotAge,
  getStoredUserProfile,
  importCsvBatch,
  listChangeImpacts,
  listPilotEffortLogs,
  listQuarantineItems,
  reindexEmbeddings,
  setEmergencyDisable,
  subscribeAuthChange,
  transitionPolicyLifecycle,
  withdrawPolicyImmediately,
  type OpenExportBundleDownload,
  type PilotEffortFilterParams,
  type UserProfile,
} from "../../lib/api";
import { formatDurationMmSs, formatVnDateTime, toIsoDateString } from "../../lib/format";
import type {
  AdminOpsSummary,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  EmergencyDisableState,
  PilotArm,
  PilotEffortListResponse,
  PilotEffortOutcome,
  PolicyLifecycleStatus,
  QuarantineItem,
  SnapshotAgeResponse,
} from "../../types/answer";

type AdminTabId = "ops" | "cost" | "emergency" | "effort";

const ADMIN_TABS: { id: AdminTabId; label: string; testId: string }[] = [
  { id: "ops", label: "Độ mới dữ liệu & Vận hành", testId: "admin-tab-ops" },
  { id: "cost", label: "Định mức & Chi phí", testId: "admin-tab-cost" },
  { id: "emergency", label: "Tạm khóa khẩn cấp", testId: "admin-tab-emergency" },
  { id: "effort", label: "Nhật ký nỗ lực Pilot", testId: "admin-tab-effort" },
];

const OPS_MANAGE_ROLES = new Set(["administrator", "steward", "policy_owner"]);
const ADMIN_ALLOWED_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
  "independent_evaluator",
]);

const SOURCE_TYPE_OPTIONS = [
  { value: "passages", label: "Trích đoạn tài liệu" },
  { value: "critical_fields", label: "Trường dữ liệu quan trọng" },
];

const BATCH_TYPE_OPTIONS = [
  { value: "full_snapshot", label: "Toàn bộ (Snapshot)" },
  { value: "delta", label: "Cập nhật bổ sung (Delta)" },
];

const LIFECYCLE_STATUS_OPTIONS: { value: PolicyLifecycleStatus; label: string }[] = [
  { value: "draft", label: "Bản nháp (draft)" },
  { value: "owner_reviewed", label: "Chủ sở hữu đã rà soát (owner_reviewed)" },
  { value: "approved", label: "Đã phê duyệt (approved)" },
  { value: "scheduled", label: "Đã lên lịch (scheduled)" },
  { value: "effective", label: "Đang hiệu lực (effective)" },
  { value: "superseded", label: "Đã thay thế (superseded)" },
  { value: "withdrawn", label: "Đã thu hồi (withdrawn)" },
];

const EFFORT_OUTCOME_OPTIONS = [
  { value: "all", label: "Tất cả kết quả" },
  { value: "resolved", label: "Giải quyết được" },
  { value: "needs_referral", label: "Cần chuyển Referral" },
  { value: "manual_lookup_needed", label: "Phải tra tay thêm" },
  { value: "unused_or_abandoned", label: "Chưa sử dụng" },
];

const PILOT_ARM_OPTIONS = [
  { value: "all", label: "Tất cả nhánh" },
  { value: "arm_a_manual", label: "Nhánh A (Tra cứu thủ công)" },
  { value: "arm_b_ckpa", label: "Nhánh B (CKPA)" },
];

const EFFORT_OUTCOME_META: Record<PilotEffortOutcome, { label: string; tone: StatusTone }> = {
  resolved: { label: "Giải quyết được", tone: "ok" },
  needs_referral: { label: "Cần chuyển Referral", tone: "warn" },
  manual_lookup_needed: { label: "Phải tra tay thêm", tone: "err" },
  unused_or_abandoned: { label: "Chưa sử dụng", tone: "neutral" },
};

const PILOT_ARM_LABELS: Record<PilotArm, string> = {
  arm_a_manual: "Nhánh A (Tra cứu thủ công)",
  arm_b_ckpa: "Nhánh B (CKPA)",
};

const EMERGENCY_CONFIRM_CHECK =
  "Tôi xác nhận đã thông báo bộ phận vận hành và hiểu tác động tới toàn bộ nhân viên.";

function calcPercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

function progressVariant(percent: number): "error" | "warning" | "accent" {
  if (percent >= 95) return "error";
  if (percent >= 80) return "warning";
  return "accent";
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function formatByteSize(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${bytes} B`;
}

function KpiCard({
  label,
  value,
  sub,
  valueTestId,
}: {
  label: string;
  value: ReactNode;
  sub?: string;
  valueTestId?: string;
}) {
  return (
    <Card variant="muted" padding={3}>
      <VStack gap={1}>
        <Text size="xsm" weight="semibold" color="secondary">
          {label}
        </Text>
        <VStack data-testid={valueTestId}>{value}</VStack>
        {sub && (
          <Text size="xsm" color="secondary">
            {sub}
          </Text>
        )}
      </VStack>
    </Card>
  );
}

export default function AdminConsolePage() {
  const { showToast } = useToast();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<AdminTabId>("ops");

  // Banner feedback (single role="status" + single role="alert")
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Tab 1: Snapshot Age, Ops Summary, CSV Import, Quarantine, Lifecycle, Change Impacts, Withdraw
  const [snapshotAge, setSnapshotAge] = useState<SnapshotAgeResponse | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [summary, setSummary] = useState<AdminOpsSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(false);

  const [sourceType, setSourceType] = useState<"passages" | "critical_fields">("passages");
  const [batchType, setBatchType] = useState<"full_snapshot" | "delta">("full_snapshot");
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [manifestFile, setManifestFile] = useState<File | null>(null);
  const [importingCsv, setImportingCsv] = useState(false);
  const [importReport, setImportReport] = useState<CsvValidationReport | null>(null);
  const [quarantine, setQuarantine] = useState<QuarantineItem[]>([]);
  const [quarantineLoaded, setQuarantineLoaded] = useState(false);

  const [lifecycleVersionId, setLifecycleVersionId] = useState("");
  const [lifecycleTargetStatus, setLifecycleTargetStatus] =
    useState<PolicyLifecycleStatus>("owner_reviewed");
  const [lifecycleReason, setLifecycleReason] = useState("");
  const [transitionBusy, setTransitionBusy] = useState(false);
  const [lifecycleWithdrawDialogOpen, setLifecycleWithdrawDialogOpen] = useState(false);
  const [lifecycleWithdrawError, setLifecycleWithdrawError] = useState<string | null>(null);

  const [changeImpacts, setChangeImpacts] = useState<ChangeImpactReportItem[]>([]);
  const [changeImpactsLoaded, setChangeImpactsLoaded] = useState(false);

  const [withdrawVersionId, setWithdrawVersionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [withdrawDialogOpen, setWithdrawDialogOpen] = useState(false);
  const [withdrawDialogError, setWithdrawDialogError] = useState<string | null>(null);
  const [withdrawBusy, setWithdrawBusy] = useState(false);

  const [reindexDialogOpen, setReindexDialogOpen] = useState(false);
  const [reindexBusy, setReindexBusy] = useState(false);
  const [reindexError, setReindexError] = useState<string | null>(null);

  // Tab 2: Cost Meter & Open Handover Export
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [costLoading, setCostLoading] = useState(false);
  const [handoverDownload, setHandoverDownload] = useState<OpenExportBundleDownload | null>(null);
  const [handoverLoading, setHandoverLoading] = useState(false);

  // Tab 3: Emergency Disable
  const [emergencyState, setEmergencyState] = useState<EmergencyDisableState | null>(null);
  const [emergencyLoading, setEmergencyLoading] = useState(false);
  const [emergencyReason, setEmergencyReason] = useState("");
  const [emergencyDialogOpen, setEmergencyDialogOpen] = useState(false);
  const [emergencyDialogError, setEmergencyDialogError] = useState<string | null>(null);
  const [emergencyBusy, setEmergencyBusy] = useState(false);

  // Tab 4: Pilot Effort Log
  const [effortData, setEffortData] = useState<PilotEffortListResponse | null>(null);
  const [effortLoading, setEffortLoading] = useState(false);
  const [effortDateFrom, setEffortDateFrom] = useState("");
  const [effortDateTo, setEffortDateTo] = useState("");
  const [effortOutcome, setEffortOutcome] = useState<PilotEffortOutcome | "">("");
  const [effortPilotArm, setEffortPilotArm] = useState<PilotArm | "">("");
  const [exportingCsv, setExportingCsv] = useState(false);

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
      const nextProfile = getStoredUserProfile();
      setProfile(nextProfile);
      const nextCanManageOps = Boolean(
        nextProfile?.roles.some((role) => OPS_MANAGE_ROLES.has(role))
      );
      const nextCanAccessAdmin = Boolean(
        nextProfile?.roles.some((role) => ADMIN_ALLOWED_ROLES.has(role))
      );
      if (nextCanAccessAdmin && !nextCanManageOps) {
        setActiveTab("effort");
      }
      setAuthReady(true);
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  const canManageOps = Boolean(profile?.roles.some((role) => OPS_MANAGE_ROLES.has(role)));
  const canAccessAdmin = Boolean(profile?.roles.some((role) => ADMIN_ALLOWED_ROLES.has(role)));
  const canManagePolicies = Boolean(
    profile?.roles.some((r) => r === "administrator" || r === "policy_owner")
  );
  const canReindexEmbeddings = Boolean(
    profile?.roles.some((r) => r === "administrator" || r === "steward")
  );
  const visibleTabs = canManageOps
    ? ADMIN_TABS
    : ADMIN_TABS.filter((tab) => tab.id === "effort");

  useEffect(() => {
    if (authReady && canAccessAdmin && !canManageOps && activeTab !== "effort") {
      setActiveTab("effort");
    }
  }, [authReady, canAccessAdmin, canManageOps, activeTab]);

  const buildEffortFilters = useCallback((): PilotEffortFilterParams => {
    return {
      ...(effortDateFrom ? { date_from: effortDateFrom } : {}),
      ...(effortDateTo ? { date_to: effortDateTo } : {}),
      ...(effortOutcome ? { outcome: effortOutcome } : {}),
      ...(effortPilotArm ? { pilot_arm: effortPilotArm } : {}),
    };
  }, [effortDateFrom, effortDateTo, effortOutcome, effortPilotArm]);

  // Prevent browser from opening dropped files if user misses the dropzone by a few pixels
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

  // Initial mount loads for Tab 1 (Snapshot Age, Ops Summary, Quarantine) — Ops roles only
  useEffect(() => {
    if (!canManageOps) return;
    let active = true;

    setSnapshotLoading(true);
    void getSnapshotAge()
      .then((data) => {
        if (active) setSnapshotAge(data);
      })
      .catch(() => {
        // Keep page usable if telemetry endpoint fails
      })
      .finally(() => {
        if (active) setSnapshotLoading(false);
      });

    setSummaryLoading(true);
    void getAdminOpsSummary()
      .then((data) => {
        if (active) setSummary(data);
      })
      .catch(() => {
        // Manual refresh button remains available
      })
      .finally(() => {
        if (active) setSummaryLoading(false);
      });

    void listQuarantineItems()
      .then((items) => {
        if (active) {
          setQuarantine(items);
          setQuarantineLoaded(true);
        }
      })
      .catch(() => {
        if (active) setQuarantineLoaded(true);
      });

    return () => {
      active = false;
    };
  }, [canManageOps]);

  // Auto-load Cost Meter on Tab 2 open
  useEffect(() => {
    if (!canManageOps || !canManagePolicies || activeTab !== "cost" || costMeter) return;
    let active = true;
    setCostLoading(true);
    void getMonthlyCostMeter()
      .then((data) => {
        if (active) setCostMeter(data);
      })
      .catch((err) => {
        if (active) reportError(formatApiError(err, "Không thể tải thông tin định mức & chi phí."));
      })
      .finally(() => {
        if (active) setCostLoading(false);
      });
    return () => {
      active = false;
    };
  }, [canManageOps, canManagePolicies, activeTab, costMeter, reportError]);

  // Auto-load Emergency Disable state for all Ops roles including steward read-only view (Tab 3)
  useEffect(() => {
    if (!canManageOps || activeTab !== "emergency" || emergencyState) return;
    let active = true;
    setEmergencyLoading(true);
    void getEmergencyDisableState()
      .then((state) => {
        if (active) setEmergencyState(state);
      })
      .catch((err) => {
        if (active) {
          reportError(formatApiError(err, "Không thể kiểm tra trạng thái tạm khóa khẩn cấp."));
        }
      })
      .finally(() => {
        if (active) setEmergencyLoading(false);
      });
    return () => {
      active = false;
    };
  }, [canManageOps, activeTab, emergencyState, reportError]);

  // Auto-load Pilot Effort Logs on Tab 4 open
  useEffect(() => {
    if (!canAccessAdmin || activeTab !== "effort" || effortData) return;
    let active = true;
    setEffortLoading(true);
    void listPilotEffortLogs()
      .then((res) => {
        if (active) setEffortData(res);
      })
      .catch((err) => {
        if (active) reportError(formatApiError(err, "Không thể tải nhật ký nỗ lực Pilot."));
      })
      .finally(() => {
        if (active) setEffortLoading(false);
      });
    return () => {
      active = false;
    };
  }, [canAccessAdmin, activeTab, effortData, reportError]);

  async function refreshSnapshotAge() {
    setSnapshotLoading(true);
    try {
      const data = await getSnapshotAge();
      setSnapshotAge(data);
    } catch (err) {
      reportError(formatApiError(err, "Không thể cập nhật độ mới dữ liệu."));
    } finally {
      setSnapshotLoading(false);
    }
  }

  async function loadSummary() {
    setError(null);
    setSummaryLoading(true);
    try {
      const data = await getAdminOpsSummary();
      setSummary(data);
    } catch (err) {
      reportError(formatApiError(err, "Không thể tải cấu hình vận hành."));
    } finally {
      setSummaryLoading(false);
    }
  }

  async function executeReindexEmbeddings() {
    setReindexBusy(true);
    setReindexError(null);
    try {
      const res = await reindexEmbeddings();
      setReindexDialogOpen(false);
      reportSuccess(res.message);
      await loadSummary();
    } catch (err) {
      setReindexError(
        formatApiError(err, "Không thể gửi yêu cầu đồng bộ vector pgvector.")
      );
    } finally {
      setReindexBusy(false);
    }
  }

  async function loadCostMeter() {
    setError(null);
    setCostLoading(true);
    try {
      const data = await getMonthlyCostMeter();
      setCostMeter(data);
    } catch (err) {
      reportError(formatApiError(err, "Không thể tải thông tin định mức & chi phí."));
    } finally {
      setCostLoading(false);
    }
  }

  async function loadQuarantine(clearNotice = true) {
    setError(null);
    if (clearNotice) setNotice(null);
    try {
      const items = await listQuarantineItems();
      setQuarantine(items);
      setQuarantineLoaded(true);
    } catch (err) {
      reportError(formatApiError(err, "Không thể tải danh sách cách ly."));
    }
  }

  function selectCsvUploadFile(target: "csv" | "manifest", files: File | File[] | null) {
    const file = Array.isArray(files) ? (files[0] ?? null) : files;
    if (!file) {
      if (target === "csv") setCsvFile(null);
      else setManifestFile(null);
      return;
    }
    if (!file.name.toLowerCase().endsWith(".csv")) {
      reportError("Chỉ hỗ trợ tệp định dạng .csv.");
      return;
    }
    setError(null);
    if (target === "csv") setCsvFile(file);
    else setManifestFile(file);
  }

  function handleWrapperDragOver(e: DragEvent<HTMLElement>) {
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
  }

  function handleWrapperDrop(target: "csv" | "manifest", e: DragEvent<HTMLElement>) {
    e.preventDefault();
    e.stopPropagation();
    const dropped =
      e.dataTransfer?.files?.[0] ?? e.dataTransfer?.items?.[0]?.getAsFile() ?? null;
    selectCsvUploadFile(target, dropped);
  }

  async function handleCsvImport() {
    setError(null);
    setNotice(null);
    if (!csvFile || !manifestFile || !idempotencyKey.trim()) {
      reportError(
        "Vui lòng chọn tệp CSV, tệp đối chiếu nguồn (Manifest CSV) và nhập mã chống trùng lặp."
      );
      return;
    }
    setImportingCsv(true);
    try {
      const report = await importCsvBatch({
        sourceType,
        batchType,
        idempotencyKey: idempotencyKey.trim(),
        file: csvFile,
        manifestFile,
      });
      setImportReport(report);
      const sourceLabel =
        report.source_type === "passages" ? "Trích đoạn tài liệu" : "Trường dữ liệu quan trọng";
      const batchLabel =
        report.batch_type === "full_snapshot" ? "Toàn bộ (Snapshot)" : "Cập nhật bổ sung (Delta)";
      reportSuccess(
        `Đã nhập ${sourceLabel} · ${batchLabel}: chấp nhận ${report.accepted_rows}/${report.received_rows} dòng, cách ly ${report.quarantined_rows} dòng.`
      );
      await Promise.all([loadQuarantine(false), refreshSnapshotAge()]);
    } catch (err) {
      reportError(formatApiError(err, "Không thể nhập dữ liệu CSV."));
    } finally {
      setImportingCsv(false);
    }
  }

  async function handleExportHandover() {
    setError(null);
    setHandoverLoading(true);
    try {
      const result = await downloadOpenExportBundle();
      triggerBlobDownload(result.blob, result.filename);
      setHandoverDownload(result);
      reportSuccess(`Đã xuất gói bàn giao ZIP v2.0 (${result.filename}).`);
    } catch (err) {
      reportError(formatApiError(err, "Không thể xuất dữ liệu bàn giao."));
    } finally {
      setHandoverLoading(false);
    }
  }

  async function executeLifecycleTransition() {
    const versionId = lifecycleVersionId.trim();
    const reason = lifecycleReason.trim();
    setLifecycleWithdrawError(null);
    setTransitionBusy(true);
    try {
      const res = await transitionPolicyLifecycle(versionId, {
        target_status: lifecycleTargetStatus,
        reason,
      });
      setLifecycleVersionId("");
      setLifecycleReason("");
      setLifecycleWithdrawDialogOpen(false);
      reportSuccess(
        `Đã chuyển phiên bản ${res.policy_version_id} từ ${res.previous_status} sang ${res.current_status}.`
      );
    } catch (err) {
      const msg = formatApiError(err, "Không thể chuyển trạng thái vòng đời chính sách.");
      setLifecycleWithdrawError(msg);
      reportError(msg);
    } finally {
      setTransitionBusy(false);
    }
  }

  async function handleLifecycleTransition() {
    setError(null);
    setNotice(null);
    const versionId = lifecycleVersionId.trim();
    const reason = lifecycleReason.trim();
    if (!versionId) {
      reportError("Vui lòng nhập Mã phiên bản chính sách cần chuyển trạng thái.");
      return;
    }
    if (reason.length < 3) {
      reportError("Lý do chuyển trạng thái phải có ít nhất 3 ký tự.");
      return;
    }
    if (lifecycleTargetStatus === "withdrawn") {
      setLifecycleWithdrawError(null);
      setLifecycleWithdrawDialogOpen(true);
      return;
    }
    await executeLifecycleTransition();
  }

  async function loadChangeImpacts() {
    setError(null);
    try {
      const items = await listChangeImpacts();
      setChangeImpacts(items);
      setChangeImpactsLoaded(true);
    } catch (err) {
      reportError(formatApiError(err, "Không thể tải báo cáo tác động thay đổi."));
    }
  }

  function requestInstantWithdraw() {
    setError(null);
    setNotice(null);
    if (!withdrawVersionId.trim()) {
      reportError("Vui lòng nhập Mã phiên bản chính sách cần thu hồi.");
      return;
    }
    if (withdrawReason.trim().length < 5) {
      reportError("Lý do thu hồi phải có ít nhất 5 ký tự.");
      return;
    }
    setWithdrawDialogError(null);
    setWithdrawDialogOpen(true);
  }

  async function executeInstantWithdraw() {
    const versionId = withdrawVersionId.trim();
    const reason = withdrawReason.trim();
    setWithdrawDialogError(null);
    setWithdrawBusy(true);
    try {
      const result = await withdrawPolicyImmediately(versionId, reason);
      setWithdrawVersionId("");
      setWithdrawReason("");
      setWithdrawDialogOpen(false);
      reportSuccess(
        `Đã thu hồi ngay phiên bản ${versionId} (đánh dấu hết hiệu lực ${result.stale_answers_marked} câu trả lời liên quan).`
      );
    } catch (err) {
      const msg = formatApiError(err, "Không thể thu hồi chính sách.");
      setWithdrawDialogError(msg);
      reportError(msg);
    } finally {
      setWithdrawBusy(false);
    }
  }

  async function loadEmergencyState() {
    setError(null);
    setEmergencyLoading(true);
    try {
      const state = await getEmergencyDisableState();
      setEmergencyState(state);
    } catch (err) {
      reportError(formatApiError(err, "Không thể kiểm tra trạng thái tạm khóa khẩn cấp."));
    } finally {
      setEmergencyLoading(false);
    }
  }

  function requestEmergencyToggle() {
    setError(null);
    setNotice(null);
    if (emergencyReason.trim().length < 5) {
      reportError("Lý do thay đổi chế độ tạm khóa phải có ít nhất 5 ký tự.");
      return;
    }
    setEmergencyDialogError(null);
    setEmergencyDialogOpen(true);
  }

  async function executeEmergencyToggle() {
    const reason = emergencyReason.trim();
    const nextDisabled = !(emergencyState?.disabled ?? false);
    setEmergencyDialogError(null);
    setEmergencyBusy(true);
    try {
      const updated = await setEmergencyDisable({ disabled: nextDisabled, reason });
      setEmergencyState(updated);
      setEmergencyReason("");
      setEmergencyDialogOpen(false);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("ckpa-emergency-change"));
      }
      reportSuccess(
        updated.disabled
          ? "Đã bật chế độ tạm khóa khẩn cấp (chuyển sang tra cứu thủ công & chuyển xử lý)."
          : "Đã tắt chế độ tạm khóa khẩn cấp, hệ thống hoạt động bình thường."
      );
    } catch (err) {
      const msg = formatApiError(err, "Không thể cập nhật chế độ tạm khóa khẩn cấp.");
      setEmergencyDialogError(msg);
      reportError(msg);
    } finally {
      setEmergencyBusy(false);
    }
  }

  async function loadEffortLogs(event?: FormEvent) {
    event?.preventDefault();
    setError(null);
    setEffortLoading(true);
    try {
      const res = await listPilotEffortLogs(buildEffortFilters());
      setEffortData(res);
    } catch (err) {
      reportError(formatApiError(err, "Không thể tải nhật ký nỗ lực Pilot."));
    } finally {
      setEffortLoading(false);
    }
  }

  async function handleExportEffortCsv() {
    setError(null);
    setExportingCsv(true);
    try {
      const blob = await downloadPilotEffortCsv(buildEffortFilters());
      const dateStamp = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Ho_Chi_Minh",
      }).format(new Date());
      triggerBlobDownload(blob, `ckpa-pilot-effort-${dateStamp}.csv`);
      reportSuccess("Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8).");
    } catch (err) {
      reportError(formatApiError(err, "Không thể xuất CSV nhật ký nỗ lực Pilot."));
    } finally {
      setExportingCsv(false);
    }
  }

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
      <VStack gap={4}>
        <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
        <Card variant="red" padding={6} role="alert">
          <VStack gap={3} align="start">
            <Heading level={2}>Không có quyền truy cập</Heading>
            <Text size="sm">
              Trang này chỉ dành cho Quản trị viên, Steward, Chủ sở hữu chính sách, Quản trị Bảo
              mật/Quyền riêng tư hoặc Đánh giá độc lập.
            </Text>
            <Button label="Quay lại Tra cứu" variant="primary" href="/chat" />
          </VStack>
        </Card>
      </VStack>
    );
  }

  const nextEmergencyDisabled = !(emergencyState?.disabled ?? false);
  const pkgPercent = costMeter ? calcPercent(costMeter.total_packages, costMeter.package_quota) : 0;
  const llmPercent = costMeter ? calcPercent(costMeter.total_llm_calls, costMeter.llm_call_quota) : 0;
  const includesAuditLogs = Boolean(
    profile?.roles.some((r) => r === "administrator" || r === "privacy_security_owner")
  );
  const handoverDatasetFiles = [
    "passages.csv",
    "critical_fields.csv",
    "policy_versions.jsonl",
    "policy_lifecycle_events.jsonl",
    "referrals.jsonl",
    "feedback_candidates.jsonl",
    ...(includesAuditLogs ? ["audit_logs.jsonl"] : []),
    "manifest.json",
  ];

  return (
    <VStack gap={4}>
      <HStack justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1}>Quản trị vận hành &amp; Pilot</Heading>
          <Text size="sm" color="secondary">
            Giám sát độ mới nguồn, định mức hàng tháng, tạm khóa khẩn cấp và đo lường nỗ lực Pilot.
          </Text>
        </VStack>
        <HStack gap={1.5} wrap="wrap">
          {profile?.roles.map((role) => (
            <StatusBadge key={role} tone="crit" label={role} dot={false} />
          ))}
        </HStack>
      </HStack>

      {error && <Banner status="error" role="alert" title={error} />}
      {notice && <Banner status="success" role="status" title={notice} />}

      <TabList
        value={activeTab}
        onChange={(next) => setActiveTab(next as AdminTabId)}
        role="tablist"
        aria-label="Danh mục quản trị"
        hasDivider
      >
        {visibleTabs.map((tab) => (
          <Tab
            key={tab.id}
            id={`admin-tab-${tab.id}`}
            value={tab.id}
            label={tab.label}
            panelId={`admin-panel-${tab.id}`}
            data-testid={tab.testId}
          />
        ))}
      </TabList>

      {/* TAB 1: Độ mới dữ liệu & Vận hành */}
      {canManageOps && activeTab === "ops" && (
        <VStack
          id="admin-panel-ops"
          role="tabpanel"
          aria-labelledby="admin-tab-ops"
          gap={4}
        >
          {/* Snapshot Age Card */}
          <Card padding={4} data-testid="snapshot-age-card">
            <VStack gap={4}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2}>Độ mới dữ liệu (Snapshot Age)</Heading>
                  <Text size="sm" color="secondary">
                    Theo dõi thời điểm đồng bộ CSV gần nhất so với ngưỡng cảnh báo dữ liệu cũ.
                  </Text>
                </VStack>
                <HStack gap={2} align="center" wrap="wrap">
                  {snapshotAge && (
                    <StatusBadge
                      tone={snapshotAge.is_stale ? "warn" : "ok"}
                      label={snapshotAge.is_stale ? "Cần cập nhật" : "Dữ liệu mới"}
                      data-testid="snapshot-age-status"
                    />
                  )}
                  <Button
                    label={snapshotLoading ? "Đang tải..." : "Làm mới độ mới"}
                    variant="secondary"
                    size="sm"
                    isDisabled={snapshotLoading}
                    isLoading={snapshotLoading}
                    onClick={() => void refreshSnapshotAge()}
                  />
                </HStack>
              </HStack>

              {snapshotLoading && !snapshotAge ? (
                <SkeletonCard lines={2} showHeader={false} label="Đang tải độ mới dữ liệu" />
              ) : snapshotAge ? (
                <Grid columns={{ minWidth: 200 }} gap={3}>
                  <KpiCard
                    label="Tuổi dữ liệu hiện tại"
                    value={
                      <Text size="lg" weight="bold">
                        {snapshotAge.snapshot_age_hours != null
                          ? `${snapshotAge.snapshot_age_hours} giờ`
                          : "Chưa có"}
                      </Text>
                    }
                    sub="Tính từ lô nhập gần nhất"
                  />
                  <KpiCard
                    label="Trạng thái độ mới"
                    value={
                      <HStack>
                        <StatusBadge
                          tone={snapshotAge.is_stale ? "warn" : "ok"}
                          label={snapshotAge.is_stale ? "Đã vượt ngưỡng" : "Trong ngưỡng cho phép"}
                        />
                      </HStack>
                    }
                    sub={
                      snapshotAge.is_stale
                        ? "Khuyến nghị nhập lại bản Snapshot mới"
                        : "Sẵn sàng phục vụ tra cứu"
                    }
                  />
                  <KpiCard
                    label="Lô nhập gần nhất"
                    value={
                      <Code>{formatVnDateTime(snapshotAge.last_successful_import_at)}</Code>
                    }
                    sub="Thời gian hoàn tất đồng bộ"
                  />
                  <KpiCard
                    label="Ngưỡng cảnh báo"
                    value={
                      <Text size="lg" weight="bold">
                        &gt; {snapshotAge.staleness_threshold_hours} giờ
                      </Text>
                    }
                    sub="Ngưỡng nhắc cập nhật nguồn"
                  />
                </Grid>
              ) : (
                <EmptyState
                  icon="clock"
                  title="Chưa có thông tin độ mới"
                  description="Bấm Làm mới độ mới để kiểm tra thời điểm đồng bộ gần nhất."
                  actionLabel="Làm mới độ mới"
                  onAction={() => void refreshSnapshotAge()}
                />
              )}
            </VStack>
          </Card>

          {/* Ops Summary Card */}
          <Card padding={4}>
            <VStack gap={4}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2}>Cấu hình vận hành</Heading>
                  <Text size="sm" color="secondary">
                    Thông số giới hạn kho tài liệu, phiên đồng thời và chế độ kiểm duyệt trước khi
                    trả lời.
                  </Text>
                </VStack>
                <HStack gap={2} wrap="wrap">
                  {canReindexEmbeddings && (
                    <Button
                      label="Đồng bộ lại vector"
                      variant="secondary"
                      size="sm"
                      data-testid="reindex-embeddings-button"
                      isDisabled={reindexBusy}
                      onClick={() => {
                        setReindexError(null);
                        setReindexDialogOpen(true);
                      }}
                    />
                  )}
                  <Button
                    label="Tải cấu hình vận hành"
                    variant="secondary"
                    size="sm"
                    isDisabled={summaryLoading}
                    isLoading={summaryLoading}
                    onClick={() => void loadSummary()}
                  />
                </HStack>
              </HStack>

              {summaryLoading && !summary ? (
                <SkeletonCard lines={2} showHeader={false} label="Đang tải cấu hình vận hành" />
              ) : summary ? (
                <Grid columns={{ minWidth: 200 }} gap={3}>
                  <KpiCard
                    label="Múi giờ & Chế độ trả lời"
                    value={
                      <Text size="base" weight="bold">
                        {summary.timezone}
                      </Text>
                    }
                    sub={`Phát luồng trực tiếp: ${
                      summary.answer_streaming_enabled ? "Bật" : "Tắt (kiểm duyệt trước)"
                    }`}
                  />
                  <KpiCard
                    label="Giới hạn kho tài liệu"
                    value={
                      <Text size="base" weight="bold">
                        {summary.corpus_max_documents} tài liệu · {summary.corpus_max_passages} đoạn
                      </Text>
                    }
                    sub={`${summary.corpus_max_critical_fields} trường dữ liệu quan trọng`}
                  />
                  <KpiCard
                    label="Giới hạn vận hành"
                    value={
                      <Text size="base" weight="bold">
                        {summary.pilot_max_named_users} người dùng
                      </Text>
                    }
                    sub={`${summary.pilot_max_concurrent_sessions} phiên đồng thời`}
                  />
                  <KpiCard
                    label="Thu hồi bộ nhớ đệm"
                    value={
                      <Text size="base" weight="bold">
                        ≤ {Math.round(summary.cache_withdrawal_max_seconds / 60)} phút
                      </Text>
                    }
                    sub={`Ngưỡng cũ: > ${summary.snapshot_staleness_threshold_hours} giờ`}
                  />
                  <KpiCard
                    label="Độ phủ Vector (pgvector)"
                    value={
                      <HStack gap={2} align="center" wrap="wrap">
                        <Text size="base" weight="bold" data-testid="vector-coverage-value">
                          {summary.indexed_passages_count ?? 0} / {summary.active_passages_count ?? 0}
                        </Text>
                        <StatusBadge
                          tone={
                            summary.embedding_provider_configured === false
                              ? "warn"
                              : (summary.active_passages_count ?? 0) > 0 &&
                                  (summary.indexed_passages_count ?? 0) >=
                                    (summary.active_passages_count ?? 0)
                                ? "ok"
                                : "crit"
                          }
                          label={
                            summary.embedding_provider_configured === false
                              ? "Chưa cấu hình provider"
                              : (summary.active_passages_count ?? 0) > 0 &&
                                  (summary.indexed_passages_count ?? 0) >=
                                    (summary.active_passages_count ?? 0)
                                ? "Đã đồng bộ"
                                : "Chờ đồng bộ"
                          }
                        />
                      </HStack>
                    }
                    sub={
                      canReindexEmbeddings
                        ? "Nhấn Đồng bộ lại vector ở góc trên khi có đoạn chưa lập chỉ mục"
                        : "Chỉ administrator hoặc steward được kích hoạt reindex"
                    }
                  />
                </Grid>
              ) : null}
            </VStack>
          </Card>

          {/* CSV Import & Quarantine */}
          <Card padding={4}>
            <VStack gap={4}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2}>Nhập dữ liệu CSV &amp; Hàng đợi cách ly</Heading>
                  <Text size="sm" color="secondary">
                    Nạp đồng bộ tệp CSV cùng Manifest đối chiếu nguồn (mặc định Toàn bộ Snapshot).
                  </Text>
                </VStack>
                <Button
                  label="Tải hàng đợi cách ly"
                  variant="secondary"
                  size="sm"
                  onClick={() => void loadQuarantine()}
                />
              </HStack>

              <Grid columns={{ minWidth: 200 }} gap={3}>
                <Selector
                  label="Loại dữ liệu CSV"
                  options={SOURCE_TYPE_OPTIONS}
                  value={sourceType}
                  onChange={(val) => {
                    if (val === "passages" || val === "critical_fields") setSourceType(val);
                  }}
                />
                <Selector
                  label="Chế độ nhập dữ liệu"
                  options={BATCH_TYPE_OPTIONS}
                  value={batchType}
                  onChange={(val) => {
                    if (val === "full_snapshot" || val === "delta") setBatchType(val);
                  }}
                />
                <TextInput
                  label="Mã chống trùng lặp"
                  placeholder="VD: BATCH-2026-12-01"
                  value={idempotencyKey}
                  onChange={(v) => setIdempotencyKey(v.slice(0, 128))}
                />
              </Grid>

              <Grid columns={{ minWidth: 260 }} gap={3}>
                <VStack
                  gap={1.5}
                  data-testid="csv-dropzone"
                  onDragEnter={handleWrapperDragOver}
                  onDragOver={handleWrapperDragOver}
                  onDrop={(e) => handleWrapperDrop("csv", e)}
                >
                  <FileInput
                    label="Tệp dữ liệu CSV"
                    mode="dropzone"
                    accept=".csv"
                    placeholder="Kéo thả tệp .csv vào đây hoặc bấm để chọn từ máy"
                    value={csvFile}
                    onChange={(files) => selectCsvUploadFile("csv", files)}
                  />
                </VStack>

                <VStack
                  gap={1.5}
                  data-testid="manifest-dropzone"
                  onDragEnter={handleWrapperDragOver}
                  onDragOver={handleWrapperDragOver}
                  onDrop={(e) => handleWrapperDrop("manifest", e)}
                >
                  <FileInput
                    label="Tệp đối chiếu nguồn (Manifest CSV)"
                    mode="dropzone"
                    accept=".csv"
                    placeholder="Kéo thả tệp Manifest .csv vào đây hoặc bấm để chọn"
                    value={manifestFile}
                    onChange={(files) => selectCsvUploadFile("manifest", files)}
                  />
                </VStack>
              </Grid>

              <HStack>
                <Button
                  label={importingCsv ? "Đang nhập..." : "Nhập dữ liệu CSV"}
                  variant="primary"
                  isDisabled={importingCsv}
                  isLoading={importingCsv}
                  onClick={() => void handleCsvImport()}
                />
              </HStack>

              {importReport && (
                <Code>
                  Lô {importReport.batch_id ?? "—"} · Chấp nhận: {importReport.accepted_rows} · Từ
                  chối: {importReport.rejected_rows} · Cách ly: {importReport.quarantined_rows}
                </Code>
              )}

              {quarantine.length > 0 ? (
                <VStack gap={2}>
                  {quarantine.map((item) => (
                    <Card key={item.id} variant="muted" padding={3}>
                      <VStack gap={1}>
                        <HStack justify="between" align="center" wrap="wrap" gap={2}>
                          <Code>
                            Lô {item.batch_id} · Dòng #{item.row_number}
                            {item.record_id ? ` · ${item.record_id}` : ""}
                          </Code>
                          <StatusBadge
                            tone={item.resolved ? "ok" : "warn"}
                            label={item.reason_code}
                            dot={false}
                          />
                        </HStack>
                        <Text size="sm" color="secondary">
                          {item.reason_detail}
                        </Text>
                      </VStack>
                    </Card>
                  ))}
                </VStack>
              ) : (
                quarantineLoaded && (
                  <EmptyState
                    icon="shield"
                    title="Không có dòng dữ liệu bị cách ly"
                    description="Tất cả các dòng CSV gần nhất đều hợp lệ. Khi phát sinh lỗi dữ liệu, dòng bị cách ly sẽ hiển thị tại đây."
                  />
                )
              )}
            </VStack>
          </Card>

          {/* Lifecycle Transition + Instant Withdrawal */}
          {canManagePolicies && (
            <Grid columns={{ minWidth: 300 }} gap={4}>
              <Card padding={4}>
                <VStack gap={3}>
                  <VStack gap={1}>
                    <Heading level={2}>Chuyển trạng thái vòng đời (7 trạng thái)</Heading>
                    <Text size="sm" color="secondary">
                      Mọi chuyển đổi trạng thái chính sách đều được ghi nhận vào nhật ký tác động.
                    </Text>
                  </VStack>

                  <TextInput
                    label="Mã phiên bản chuyển trạng thái"
                    placeholder="VD: PVER-001"
                    value={lifecycleVersionId}
                    onChange={setLifecycleVersionId}
                  />

                  <Selector
                    label="Trạng thái đích"
                    options={LIFECYCLE_STATUS_OPTIONS}
                    value={lifecycleTargetStatus}
                    onChange={(val) => {
                      if (val) setLifecycleTargetStatus(val as PolicyLifecycleStatus);
                    }}
                  />

                  <TextInput
                    label="Lý do chuyển trạng thái"
                    placeholder="Tối thiểu 3 ký tự..."
                    value={lifecycleReason}
                    onChange={(v) => setLifecycleReason(v.slice(0, 1000))}
                  />

                  <HStack>
                    <Button
                      label={transitionBusy ? "Đang chuyển..." : "Chuyển trạng thái"}
                      variant="primary"
                      isDisabled={transitionBusy}
                      isLoading={transitionBusy}
                      onClick={() => void handleLifecycleTransition()}
                    />
                  </HStack>
                </VStack>
              </Card>

              <Card variant="red" padding={4}>
                <VStack gap={3}>
                  <HStack justify="between" align="start" wrap="wrap" gap={2}>
                    <VStack gap={1}>
                      <Heading level={2}>Thu hồi khẩn cấp</Heading>
                      <Text size="sm" color="secondary">
                        Đánh dấu hết hiệu lực ngay các câu trả lời liên quan và xóa bộ nhớ đệm.
                      </Text>
                    </VStack>
                    <StatusBadge tone="err" label="Cam kết ≤ 5 phút" />
                  </HStack>

                  <TextInput
                    label="Mã phiên bản chính sách"
                    placeholder="VD: PVER-001"
                    value={withdrawVersionId}
                    onChange={setWithdrawVersionId}
                  />

                  <TextInput
                    label="Lý do thu hồi bắt buộc"
                    placeholder="Tối thiểu 5 ký tự..."
                    value={withdrawReason}
                    onChange={(v) => setWithdrawReason(v.slice(0, 1000))}
                  />

                  <HStack>
                    <Button
                      label="Thu hồi ngay phiên bản này"
                      variant="destructive"
                      isDisabled={withdrawBusy}
                      isLoading={withdrawBusy}
                      onClick={requestInstantWithdraw}
                    />
                  </HStack>
                </VStack>
              </Card>
            </Grid>
          )}

          {/* Change Impact Reports */}
          <Card padding={4}>
            <VStack gap={3}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2}>Báo cáo tác động thay đổi</Heading>
                  <Text size="sm" color="secondary">
                    Lịch sử chuyển trạng thái, thu hồi chính sách và số câu trả lời bị đánh dấu hết
                    hiệu lực.
                  </Text>
                </VStack>
                <Button
                  label="Tải báo cáo tác động"
                  variant="secondary"
                  size="sm"
                  onClick={() => void loadChangeImpacts()}
                />
              </HStack>

              {changeImpactsLoaded && changeImpacts.length === 0 && (
                <EmptyState
                  icon="document"
                  title="Chưa có bản ghi tác động thay đổi"
                  description="Các thay đổi vòng đời và lượt thu hồi chính sách sẽ được lưu vết tại đây."
                />
              )}

              {changeImpacts.length > 0 && (
                <ScrollableArea axis="inline" label="Bảng báo cáo tác động thay đổi">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHeaderCell>Sự kiện</TableHeaderCell>
                        <TableHeaderCell>Phiên bản</TableHeaderCell>
                        <TableHeaderCell>Câu trả lời hết hiệu lực</TableHeaderCell>
                        <TableHeaderCell>Người thực hiện</TableHeaderCell>
                        <TableHeaderCell>Lý do</TableHeaderCell>
                        <TableHeaderCell>Thời điểm</TableHeaderCell>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {changeImpacts.map((item) => (
                        <TableRow key={item.id}>
                          <TableCell>
                            <Code>{item.event_type}</Code>
                          </TableCell>
                          <TableCell>
                            <Code>{item.policy_version_id ?? "—"}</Code>
                          </TableCell>
                          <TableCell>
                            <Code>{item.stale_answers_marked}</Code>
                          </TableCell>
                          <TableCell>
                            <Code>{item.actor_id ?? "—"}</Code>
                          </TableCell>
                          <TableCell>{item.reason}</TableCell>
                          <TableCell>
                            <Code>{formatVnDateTime(item.created_at)}</Code>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </ScrollableArea>
              )}
            </VStack>
          </Card>
        </VStack>
      )}

      {/* TAB 2: Định mức & Chi phí */}
      {canManageOps && activeTab === "cost" && (
        <VStack
          id="admin-panel-cost"
          role="tabpanel"
          aria-labelledby="admin-tab-cost"
          gap={4}
        >
          {canManagePolicies ? (
            <Card padding={4}>
              <VStack gap={4}>
                <HStack justify="between" align="start" wrap="wrap" gap={3}>
                  <VStack gap={1}>
                    <Heading level={2}>Định mức &amp; Chi phí hàng tháng</Heading>
                    <Text size="sm" color="secondary">
                      Theo dõi mức sử dụng gói trả lời, lượt gọi AI và token trong chu kỳ hiện tại.
                    </Text>
                  </VStack>
                  <Button
                    label="Tải định mức"
                    variant="secondary"
                    size="sm"
                    isDisabled={costLoading}
                    isLoading={costLoading}
                    onClick={() => void loadCostMeter()}
                  />
                </HStack>

                {costLoading && !costMeter ? (
                  <SkeletonCard lines={3} showHeader={false} label="Đang tải định mức sử dụng" />
                ) : costMeter ? (
                  <VStack gap={4}>
                    <ProgressBar
                      label={`Gói trả lời (${costMeter.month_key})`}
                      value={costMeter.total_packages}
                      max={costMeter.package_quota}
                      variant={progressVariant(pkgPercent)}
                      hasValueLabel
                      formatValueLabel={(v, m) => `${v} / ${m} (${calcPercent(v, m)}%)`}
                    />

                    <ProgressBar
                      label="Lượt gọi mô hình AI"
                      value={costMeter.total_llm_calls}
                      max={costMeter.llm_call_quota}
                      variant={progressVariant(llmPercent)}
                      hasValueLabel
                      formatValueLabel={(v, m) => `${v} / ${m} (${calcPercent(v, m)}%)`}
                    />

                    <Grid columns={{ minWidth: 200 }} gap={3}>
                      <KpiCard
                        label="Token đầu vào"
                        value={
                          <Text size="lg" weight="bold">
                            {costMeter.total_input_tokens.toLocaleString("vi-VN")}
                          </Text>
                        }
                      />
                      <KpiCard
                        label="Token đầu ra"
                        value={
                          <Text size="lg" weight="bold">
                            {costMeter.total_output_tokens.toLocaleString("vi-VN")}
                          </Text>
                        }
                      />
                      <KpiCard
                        label="Lượt tạm dừng (Hold)"
                        value={
                          <Text size="lg" weight="bold">
                            {costMeter.hold_count}
                          </Text>
                        }
                      />
                      <KpiCard
                        label="Lỗi hệ thống"
                        value={
                          <Text size="lg" weight="bold">
                            {costMeter.error_count}
                          </Text>
                        }
                      />
                    </Grid>
                  </VStack>
                ) : (
                  <EmptyState
                    icon="document"
                    title="Chưa tải dữ liệu định mức"
                    actionLabel="Tải định mức"
                    onAction={() => void loadCostMeter()}
                  />
                )}
              </VStack>
            </Card>
          ) : (
            <Card padding={4}>
              <Text size="sm" color="secondary">
                Thông tin định mức &amp; chi phí chỉ hiển thị cho Quản trị viên hoặc Chủ sở hữu
                chính sách.
              </Text>
            </Card>
          )}

          {/* Open Handover Export */}
          <Card padding={4}>
            <VStack gap={4}>
              <HStack justify="between" align="start" wrap="wrap" gap={3}>
                <VStack gap={1}>
                  <Heading level={2}>Xuất dữ liệu bàn giao (Open Handover)</Heading>
                  <Text size="sm" color="secondary">
                    Xuất gói lưu trữ định dạng mở ZIP v2.0 (CSV UTF-8 &amp; JSONL kèm manifest
                    SHA-256) không khóa công nghệ để bàn giao vận hành.
                  </Text>
                </VStack>
                <Button
                  label={handoverLoading ? "Đang xuất..." : "Xuất dữ liệu bàn giao"}
                  variant="secondary"
                  size="sm"
                  data-testid="export-open-handover"
                  isDisabled={handoverLoading}
                  isLoading={handoverLoading}
                  onClick={() => void handleExportHandover()}
                />
              </HStack>

              {handoverDownload ? (
                <VStack gap={3} data-testid="handover-export-summary">
                  <Grid columns={{ minWidth: 200 }} gap={3}>
                    <KpiCard
                      label="Phiên bản lược đồ"
                      value={
                        <Text size="lg" weight="bold">
                          2.0
                        </Text>
                      }
                    />
                    <KpiCard
                      label="Định dạng chuẩn"
                      value={
                        <Text size="lg" weight="bold">
                          ZIP (CSV + JSONL)
                        </Text>
                      }
                      sub="open_zip_utf8_csv_jsonl"
                    />
                    <KpiCard
                      label="Tệp đã tải xuống"
                      value={<Code>{handoverDownload.filename}</Code>}
                    />
                    <KpiCard
                      label="Dung lượng gói"
                      value={
                        <Text size="lg" weight="bold">
                          {formatByteSize(handoverDownload.sizeBytes)}
                        </Text>
                      }
                      sub="Đã loại trừ hồ sơ CRM O1"
                    />
                  </Grid>

                  <Card variant="muted" padding={3}>
                    <VStack gap={1}>
                      <Text size="xsm" weight="semibold" color="secondary">
                        Mã kiểm toàn vẹn SHA-256 (X-CKPA-Export-SHA256)
                      </Text>
                      <Code data-testid="handover-export-sha256">
                        {handoverDownload.sha256 ?? "Không có trong header phản hồi"}
                      </Code>
                    </VStack>
                  </Card>

                  <HStack wrap="wrap" gap={2}>
                    {handoverDatasetFiles.map((file) => (
                      <Token key={file} label={file} size="sm" />
                    ))}
                  </HStack>
                </VStack>
              ) : (
                <EmptyState
                  icon="document"
                  title="Chưa tạo gói bàn giao"
                  description="Bấm Xuất dữ liệu bàn giao để tải xuống gói ZIP v2.0 gồm CSV UTF-8, JSONL và manifest kiểm toàn vẹn SHA-256."
                />
              )}
            </VStack>
          </Card>
        </VStack>
      )}

      {/* TAB 3: Tạm khóa khẩn cấp */}
      {canManageOps && activeTab === "emergency" && (
        <VStack
          id="admin-panel-emergency"
          role="tabpanel"
          aria-labelledby="admin-tab-emergency"
          gap={4}
        >
          <Card variant={canManagePolicies ? "red" : "default"} padding={4}>
            <VStack gap={4}>
              <HStack justify="between" align="center" wrap="wrap" gap={3}>
                <HStack align="center" gap={2} wrap="wrap">
                  <Heading level={2}>Chế độ tạm khóa khẩn cấp</Heading>
                  {emergencyState ? (
                    <StatusBadge
                      tone={emergencyState.disabled ? "err" : "ok"}
                      label={emergencyState.disabled ? "Đang tạm khóa" : "Đang hoạt động"}
                      data-testid="emergency-status-badge"
                    />
                  ) : (
                    <StatusBadge tone="neutral" label="Đang kiểm tra" />
                  )}
                </HStack>
                <Button
                  label="Kiểm tra trạng thái"
                  variant="secondary"
                  size="sm"
                  isDisabled={emergencyLoading}
                  isLoading={emergencyLoading}
                  onClick={() => void loadEmergencyState()}
                />
              </HStack>

              {emergencyLoading && !emergencyState ? (
                <SkeletonCard lines={2} showHeader={false} label="Đang tải trạng thái tạm khóa" />
              ) : (
                <VStack gap={3}>
                  <Text size="sm" color="secondary">
                    Khi bật tạm khóa, hệ thống dừng sinh câu trả lời tự động và hướng dẫn nhân viên
                    dùng kho CSV dự phòng hoặc tạo phiếu chuyển xử lý. Thao tác bật/tắt yêu cầu xác
                    nhận 2 bước.
                  </Text>

                  {(emergencyState?.reason ||
                    emergencyState?.updated_at_vn ||
                    emergencyState?.actor_id) && (
                    <Card variant="muted" padding={3} data-testid="emergency-audit-metadata">
                      <VStack gap={1}>
                        {emergencyState.reason && (
                          <Text size="sm">
                            Lý do gần nhất: {emergencyState.reason}
                          </Text>
                        )}
                        {emergencyState.updated_at_vn && (
                          <Text size="xsm" color="secondary">
                            Cập nhật: <Code>{formatVnDateTime(emergencyState.updated_at_vn)}</Code>
                          </Text>
                        )}
                        {emergencyState.actor_id && (
                          <Text size="xsm" color="secondary">
                            Người thực hiện: <Code>{emergencyState.actor_id}</Code>
                          </Text>
                        )}
                      </VStack>
                    </Card>
                  )}

                  {canManagePolicies ? (
                    <VStack gap={3} maxWidth={600}>
                      <TextInput
                        label="Lý do tạm khóa khẩn cấp"
                        placeholder="Nhập lý do bật/tắt tạm khóa (tối thiểu 5 ký tự)..."
                        value={emergencyReason}
                        onChange={(v) => setEmergencyReason(v.slice(0, 500))}
                      />
                      <HStack>
                        <Button
                          label={emergencyState?.disabled ? "Tắt tạm khóa" : "Bật tạm khóa"}
                          variant={emergencyState?.disabled ? "primary" : "destructive"}
                          isDisabled={emergencyBusy || !emergencyState}
                          isLoading={emergencyBusy}
                          onClick={requestEmergencyToggle}
                        />
                      </HStack>
                    </VStack>
                  ) : (
                    <Text
                      size="sm"
                      color="secondary"
                      data-testid="emergency-readonly-notice"
                    >
                      Bạn đang xem ở chế độ chỉ đọc. Chỉ Quản trị viên hoặc Chủ sở hữu chính sách
                      mới có quyền bật hoặc tắt chế độ tạm khóa khẩn cấp.
                    </Text>
                  )}
                </VStack>
              )}
            </VStack>
          </Card>
        </VStack>
      )}

      {/* TAB 4: Nhật ký nỗ lực Pilot */}
      {activeTab === "effort" && (
        <VStack
          id="admin-panel-effort"
          role="tabpanel"
          aria-labelledby="admin-tab-effort"
          gap={4}
        >
          {effortLoading && !effortData ? (
            <SkeletonCard lines={4} label="Đang tải nhật ký nỗ lực Pilot" />
          ) : (
            <VStack gap={4}>
              {/* 4 KPI Cards */}
              <Grid columns={{ minWidth: 200 }} gap={3} data-testid="effort-kpi-grid">
                <KpiCard
                  label="Số ca phân biệt"
                  valueTestId="effort-kpi-tasks"
                  value={
                    <Text size="lg" weight="bold">
                      {effortData?.summary.distinct_tasks ?? 0}
                    </Text>
                  }
                  sub={`${effortData?.summary.total_logs ?? 0} lượt ghi nhận`}
                />

                <KpiCard
                  label="Thời gian TB / ca"
                  valueTestId="effort-kpi-avg"
                  value={
                    <Text size="lg" weight="bold">
                      {formatDurationMmSs(Math.round(effortData?.summary.avg_total_seconds ?? 0))}
                    </Text>
                  }
                  sub="Tổng tra cứu + đối chiếu + tra tay"
                />

                <KpiCard
                  label="Tỷ lệ giải quyết"
                  valueTestId="effort-kpi-resolved"
                  value={
                    <Text size="lg" weight="bold">
                      {Math.round((effortData?.summary.resolved_rate ?? 0) * 100)}%
                    </Text>
                  }
                  sub={`${effortData?.summary.resolved_count ?? 0} ca giải quyết được`}
                />

                <KpiCard
                  label="Nỗ lực phát sinh thêm"
                  valueTestId="effort-kpi-lost"
                  value={
                    <Text size="lg" weight="bold">
                      {effortData?.summary.lost_effort_count ?? 0} ca ·{" "}
                      {formatDurationMmSs(effortData?.summary.total_lost_seconds ?? 0)}
                    </Text>
                  }
                  sub="Ca cần chuyển Referral, tra tay thêm hoặc chưa sử dụng"
                />
              </Grid>

              {/* Filter Bar & CSV Export */}
              <Card padding={4}>
                <VStack gap={4}>
                  <HStack justify="between" align="start" wrap="wrap" gap={3}>
                    <VStack gap={1}>
                      <Heading level={2}>Chi tiết nhật ký nỗ lực Pilot</Heading>
                      <Text size="sm" color="secondary">
                        Lọc theo ngày, kết quả xử lý hoặc xuất tệp CSV chuẩn UTF-8 để đánh giá Gate
                        G3.
                      </Text>
                    </VStack>
                    <Button
                      label={exportingCsv ? "Đang xuất..." : "Xuất CSV (UTF-8)"}
                      variant="primary"
                      size="sm"
                      isDisabled={exportingCsv}
                      isLoading={exportingCsv}
                      data-testid="export-effort-csv"
                      onClick={() => void handleExportEffortCsv()}
                    />
                  </HStack>

                  <VStack as="form" gap={3} onSubmit={(e) => void loadEffortLogs(e)}>
                    <Grid columns={{ minWidth: 180 }} gap={3} align="end">
                      <DateInput
                        label="Từ ngày"
                        value={toIsoDateString(effortDateFrom)}
                        onChange={(val) => setEffortDateFrom(val ?? "")}
                        hasClear
                      />

                      <DateInput
                        label="Đến ngày"
                        value={toIsoDateString(effortDateTo)}
                        onChange={(val) => setEffortDateTo(val ?? "")}
                        hasClear
                      />

                      <Selector
                        label="Kết quả ca"
                        options={EFFORT_OUTCOME_OPTIONS}
                        value={effortOutcome || "all"}
                        onChange={(val) =>
                          setEffortOutcome(
                            !val || val === "all" ? "" : (val as PilotEffortOutcome)
                          )
                        }
                      />

                      <Selector
                        label="Nhánh Pilot"
                        data-testid="effort-pilot-arm-filter"
                        options={PILOT_ARM_OPTIONS}
                        value={effortPilotArm || "all"}
                        onChange={(val) =>
                          setEffortPilotArm(!val || val === "all" ? "" : (val as PilotArm))
                        }
                      />

                      <Button
                        type="submit"
                        label={effortLoading ? "Đang tải..." : "Áp dụng bộ lọc"}
                        variant="secondary"
                        isDisabled={effortLoading}
                        isLoading={effortLoading}
                      />
                    </Grid>
                  </VStack>

                  {effortLoading ? (
                    <SkeletonCard
                      lines={3}
                      showHeader={false}
                      label="Đang cập nhật bảng nhật ký"
                    />
                  ) : effortData && effortData.items.length > 0 ? (
                    <ScrollableArea axis="inline" label="Bảng nhật ký nỗ lực Pilot">
                      <Table data-testid="effort-logs-table">
                        <TableHeader>
                          <TableRow>
                            <TableHeaderCell>Mã ca</TableHeaderCell>
                            <TableHeaderCell>Nhân viên</TableHeaderCell>
                            <TableHeaderCell>Nhánh Pilot</TableHeaderCell>
                            <TableHeaderCell>Kết quả</TableHeaderCell>
                            <TableHeaderCell>Tra cứu</TableHeaderCell>
                            <TableHeaderCell>Đối chiếu</TableHeaderCell>
                            <TableHeaderCell>Tra tay</TableHeaderCell>
                            <TableHeaderCell>Tổng</TableHeaderCell>
                            <TableHeaderCell>Nỗ lực phát sinh thêm</TableHeaderCell>
                            <TableHeaderCell>Ghi chú</TableHeaderCell>
                            <TableHeaderCell>Thời điểm</TableHeaderCell>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {effortData.items.map((item) => {
                            const meta = EFFORT_OUTCOME_META[item.outcome] ?? {
                              label: item.outcome,
                              tone: "neutral" as StatusTone,
                            };
                            return (
                              <TableRow key={item.id}>
                                <TableCell>
                                  <Code>{item.task_id}</Code>
                                </TableCell>
                                <TableCell>
                                  <Code>{item.actor_id}</Code>
                                </TableCell>
                                <TableCell>
                                  <Token
                                    label={PILOT_ARM_LABELS[item.pilot_arm] ?? item.pilot_arm}
                                    size="sm"
                                  />
                                </TableCell>
                                <TableCell>
                                  <StatusBadge tone={meta.tone} label={meta.label} />
                                </TableCell>
                                <TableCell>
                                  <Code>{formatDurationMmSs(item.lookup_seconds)}</Code>
                                </TableCell>
                                <TableCell>
                                  <Code>{formatDurationMmSs(item.verify_seconds)}</Code>
                                </TableCell>
                                <TableCell>
                                  <Code>{formatDurationMmSs(item.manual_rework_seconds)}</Code>
                                </TableCell>
                                <TableCell>
                                  <Text size="sm" weight="bold">
                                    {formatDurationMmSs(item.total_seconds)}
                                  </Text>
                                </TableCell>
                                <TableCell>
                                  <StatusBadge
                                    tone={item.is_lost_effort ? "err" : "ok"}
                                    label={item.is_lost_effort ? "Có" : "Không"}
                                    dot={false}
                                  />
                                </TableCell>
                                <TableCell>
                                  {item.note?.trim() ? item.note : "—"}
                                </TableCell>
                                <TableCell>
                                  <Code>{formatVnDateTime(item.created_at)}</Code>
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </ScrollableArea>
                  ) : (
                    <EmptyState
                      icon="clock"
                      title="Chưa có nhật ký nỗ lực nào"
                      description="Dữ liệu đo thời lượng tra cứu từ thanh EffortBar tại trang Tra cứu sẽ xuất hiện tại đây."
                    />
                  )}
                </VStack>
              </Card>
            </VStack>
          )}
        </VStack>
      )}

      {/* 2-Step ConfirmDialog: Lifecycle Transition -> withdrawn */}
      <ConfirmDialog
        open={lifecycleWithdrawDialogOpen}
        title="Xác nhận chuyển phiên bản sang trạng thái thu hồi"
        description={`Bạn sắp chuyển phiên bản ${lifecycleVersionId.trim()} sang trạng thái Đã thu hồi (withdrawn) với lý do "${lifecycleReason.trim()}". Tài liệu sẽ bị loại khỏi tra cứu hiện hành và đánh dấu hết hiệu lực các câu trả lời liên quan.`}
        tone="danger"
        requireCheckLabel="Tôi xác nhận chuyển phiên bản này sang trạng thái thu hồi (withdrawn)."
        confirmLabel="Xác nhận chuyển thu hồi"
        cancelLabel="Hủy"
        busy={transitionBusy}
        errorMessage={lifecycleWithdrawError}
        onCancel={() => {
          if (!transitionBusy) {
            setLifecycleWithdrawError(null);
            setLifecycleWithdrawDialogOpen(false);
          }
        }}
        onConfirm={() => void executeLifecycleTransition()}
      />

      {/* 2-Step ConfirmDialog: Instant Withdrawal */}
      <ConfirmDialog
        open={withdrawDialogOpen}
        title="Xác nhận thu hồi khẩn cấp chính sách"
        description={`Bạn sắp thu hồi ngay phiên bản ${withdrawVersionId.trim()} với lý do "${withdrawReason.trim()}". Các câu trả lời liên quan sẽ bị đánh dấu hết hiệu lực và xóa bộ nhớ đệm trong tối đa 5 phút.`}
        tone="danger"
        requireCheckLabel="Tôi xác nhận thu hồi ngay phiên bản chính sách này và đã kiểm tra mã phiên bản."
        confirmLabel="Xác nhận thu hồi"
        cancelLabel="Hủy"
        busy={withdrawBusy}
        errorMessage={withdrawDialogError}
        onCancel={() => {
          if (!withdrawBusy) {
            setWithdrawDialogError(null);
            setWithdrawDialogOpen(false);
          }
        }}
        onConfirm={() => void executeInstantWithdraw()}
      />

      {/* 2-Step ConfirmDialog: Emergency Disable Toggle */}
      <ConfirmDialog
        open={emergencyDialogOpen}
        title={
          nextEmergencyDisabled
            ? "Xác nhận bật tạm khóa khẩn cấp"
            : "Xác nhận mở lại hệ thống tra cứu"
        }
        description={
          nextEmergencyDisabled
            ? `Hệ thống sẽ tạm dừng trả lời tự động cho toàn bộ nhân viên và chuyển sang tra cứu CSV thủ công / chuyển xử lý. Lý do: "${emergencyReason.trim()}".`
            : `Hệ thống sẽ mở lại chức năng tra cứu chính sách tự động cho toàn bộ nhân viên. Lý do: "${emergencyReason.trim()}".`
        }
        tone={nextEmergencyDisabled ? "danger" : "primary"}
        requireCheckLabel={EMERGENCY_CONFIRM_CHECK}
        confirmLabel={nextEmergencyDisabled ? "Xác nhận tạm khóa" : "Xác nhận mở lại"}
        cancelLabel="Hủy"
        busy={emergencyBusy}
        errorMessage={emergencyDialogError}
        onCancel={() => {
          if (!emergencyBusy) {
            setEmergencyDialogError(null);
            setEmergencyDialogOpen(false);
          }
        }}
        onConfirm={() => void executeEmergencyToggle()}
      />

      {/* ConfirmDialog: Reindex Embeddings */}
      <ConfirmDialog
        open={reindexDialogOpen}
        title="Xác nhận đồng bộ lại chỉ mục Vector (pgvector)"
        description="Hệ thống sẽ gửi các phiên bản tài liệu đang hiệu lực nhưng chưa có vector embedding vào hàng đợi worker để lập chỉ mục."
        tone="primary"
        confirmLabel="Xác nhận đồng bộ"
        cancelLabel="Hủy"
        busy={reindexBusy}
        errorMessage={reindexError}
        onCancel={() => {
          if (!reindexBusy) {
            setReindexError(null);
            setReindexDialogOpen(false);
          }
        }}
        onConfirm={() => void executeReindexEmbeddings()}
      />
    </VStack>
  );
}
