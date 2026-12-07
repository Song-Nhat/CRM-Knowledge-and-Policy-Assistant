"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge, type StatusTone } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  downloadPilotEffortCsv,
  exportOpenHandover,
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
  setEmergencyDisable,
  subscribeAuthChange,
  transitionPolicyLifecycle,
  withdrawPolicyImmediately,
  type PilotEffortFilterParams,
  type UserProfile,
} from "../../lib/api";
import { formatDurationMmSs, formatVnDateTime } from "../../lib/format";
import styles from "../../styles/Admin.module.css";
import type {
  AdminOpsSummary,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  EmergencyDisableState,
  OpenExportBundle,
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

const LIFECYCLE_STATUS_OPTIONS: { value: PolicyLifecycleStatus; label: string }[] = [
  { value: "draft", label: "Bản nháp (draft)" },
  { value: "owner_reviewed", label: "Chủ sở hữu đã rà soát (owner_reviewed)" },
  { value: "approved", label: "Đã phê duyệt (approved)" },
  { value: "scheduled", label: "Đã lên lịch (scheduled)" },
  { value: "effective", label: "Đang hiệu lực (effective)" },
  { value: "superseded", label: "Đã thay thế (superseded)" },
  { value: "withdrawn", label: "Đã thu hồi (withdrawn)" },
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

function progressToneClass(percent: number): string {
  if (percent >= 95) return styles.progressDanger;
  if (percent >= 80) return styles.progressWarn;
  return "";
}

export default function AdminConsolePage() {
  const { showToast } = useToast();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [activeTab, setActiveTab] = useState<AdminTabId>("ops");
  const tabRefs = useRef<Partial<Record<AdminTabId, HTMLButtonElement | null>>>({});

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
  const [dragTarget, setDragTarget] = useState<"csv" | "manifest" | null>(null);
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

  const csvFileInputRef = useRef<HTMLInputElement | null>(null);
  const manifestFileInputRef = useRef<HTMLInputElement | null>(null);

  // Tab 2: Cost Meter & Open Handover Export
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [costLoading, setCostLoading] = useState(false);
  const [handoverBundle, setHandoverBundle] = useState<OpenExportBundle | null>(null);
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

  const canManageOps = Boolean(
    profile?.roles.some((role) => OPS_MANAGE_ROLES.has(role))
  );
  const canAccessAdmin = Boolean(
    profile?.roles.some((role) => ADMIN_ALLOWED_ROLES.has(role))
  );
  const canManagePolicies = Boolean(
    profile?.roles.some((r) => r === "administrator" || r === "policy_owner")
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

  function handleTabKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const currentIdx = visibleTabs.findIndex((t) => t.id === activeTab);
    if (currentIdx === -1) return;

    let nextIdx = -1;
    if (event.key === "ArrowRight") {
      nextIdx = (currentIdx + 1) % visibleTabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIdx = (currentIdx - 1 + visibleTabs.length) % visibleTabs.length;
    } else if (event.key === "Home") {
      nextIdx = 0;
    } else if (event.key === "End") {
      nextIdx = visibleTabs.length - 1;
    } else {
      return;
    }

    event.preventDefault();
    const nextTab = visibleTabs[nextIdx];
    setActiveTab(nextTab.id);
    tabRefs.current[nextTab.id]?.focus();
  }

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

  function selectCsvUploadFile(target: "csv" | "manifest", file: File | null) {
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

  function handleFileDragEnter(target: "csv" | "manifest", e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "copy";
    setDragTarget(target);
  }

  function handleFileDragOver(target: "csv" | "manifest", e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "copy";
    if (dragTarget !== target) setDragTarget(target);
  }

  function handleFileDrop(target: "csv" | "manifest", e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setDragTarget(null);
    const dropped =
      e.dataTransfer.files?.[0] ?? e.dataTransfer.items?.[0]?.getAsFile() ?? null;
    selectCsvUploadFile(target, dropped);
  }

  function formatFileSizeKb(bytes: number): string {
    return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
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
      const bundle = await exportOpenHandover();
      setHandoverBundle(bundle);
      reportSuccess("Đã xuất gói dữ liệu bàn giao thành công.");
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

  async function loadEffortLogs(event?: FormEvent<HTMLFormElement>) {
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
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      const dateStamp = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Ho_Chi_Minh",
      }).format(new Date());
      anchor.download = `ckpa-pilot-effort-${dateStamp}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      reportSuccess("Đã xuất tệp CSV nhật ký nỗ lực Pilot (UTF-8).");
    } catch (err) {
      reportError(formatApiError(err, "Không thể xuất CSV nhật ký nỗ lực Pilot."));
    } finally {
      setExportingCsv(false);
    }
  }

  if (!authReady) {
    return (
      <div className={styles.adminPage}>
        <h1 style={{ margin: 0, fontSize: 20, fontWeight: 700, color: "var(--brand-primary)" }}>
          Quản trị vận hành &amp; Pilot
        </h1>
        <SkeletonCard lines={3} label="Đang kiểm tra quyền truy cập" />
      </div>
    );
  }

  if (!canAccessAdmin) {
    return (
      <div className={styles.adminPage}>
        <h1 style={{ margin: 0, fontSize: 20, fontWeight: 700, color: "var(--brand-primary)" }}>
          Quản trị vận hành &amp; Pilot
        </h1>
        <section
          role="alert"
          className="ckpa-card"
          style={{
            display: "grid",
            gap: 12,
            padding: 24,
            backgroundColor: "var(--err-bg)",
            borderColor: "var(--err-border)",
            color: "var(--err-fg)",
          }}
        >
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>Không có quyền truy cập</h2>
          <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.6 }}>
            Trang này chỉ dành cho Quản trị viên, Steward, Chủ sở hữu chính sách, Quản trị Bảo
            mật/Quyền riêng tư hoặc Đánh giá độc lập.
          </p>
          <div>
            <Link href="/chat" className="ckpa-btn ckpa-btn-primary">
              Quay lại Tra cứu
            </Link>
          </div>
        </section>
      </div>
    );
  }

  const nextEmergencyDisabled = !(emergencyState?.disabled ?? false);
  const pkgPercent = costMeter ? calcPercent(costMeter.total_packages, costMeter.package_quota) : 0;
  const llmPercent = costMeter ? calcPercent(costMeter.total_llm_calls, costMeter.llm_call_quota) : 0;
  const handoverTotalRecords = handoverBundle
    ? Object.values(handoverBundle.record_counts).reduce((acc, n) => acc + n, 0)
    : 0;

  return (
    <div className={styles.adminPage}>
      <div className={styles.headerRow}>
        <div>
          <h1 style={{ margin: 0, fontSize: 20, fontWeight: 700, color: "var(--brand-primary)" }}>
            Quản trị vận hành &amp; Pilot
          </h1>
          <p className={styles.panelDesc}>
            Giám sát độ mới nguồn, định mức hàng tháng, tạm khóa khẩn cấp và đo lường nỗ lực Pilot.
          </p>
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {profile?.roles.map((role) => (
            <StatusBadge key={role} tone="crit" label={role} dot={false} />
          ))}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--err-bg)",
            borderColor: "var(--err-border)",
            color: "var(--err-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--ok-bg)",
            borderColor: "var(--ok-border)",
            color: "var(--ok-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {notice}
        </div>
      )}

      <div
        role="tablist"
        aria-label="Danh mục quản trị"
        className={styles.tabBar}
        onKeyDown={handleTabKeyDown}
      >
        {visibleTabs.map((tab) => {
          const isActive = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              ref={(el) => {
                tabRefs.current[tab.id] = el;
              }}
              id={`admin-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={isActive}
              aria-controls={`admin-panel-${tab.id}`}
              tabIndex={isActive ? 0 : -1}
              data-testid={tab.testId}
              className={`ckpa-tab ${isActive ? "is-active" : ""}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* TAB 1: Độ mới dữ liệu & Vận hành */}
      {canManageOps && activeTab === "ops" && (
        <div
          id="admin-panel-ops"
          role="tabpanel"
          aria-labelledby="admin-tab-ops"
          style={{ display: "grid", gap: 16, minWidth: 0 }}
        >
          {/* Snapshot Age Card */}
          <section className="ckpa-card" style={{ minWidth: 0 }} data-testid="snapshot-age-card">
            <div className={styles.panelHeader}>
              <div>
                <h2 className={styles.panelTitle}>Độ mới dữ liệu (Snapshot Age)</h2>
                <p className={styles.panelDesc}>
                  Theo dõi thời điểm đồng bộ CSV gần nhất so với ngưỡng cảnh báo dữ liệu cũ.
                </p>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                {snapshotAge && (
                  <StatusBadge
                    tone={snapshotAge.is_stale ? "warn" : "ok"}
                    label={snapshotAge.is_stale ? "Cần cập nhật" : "Dữ liệu mới"}
                    data-testid="snapshot-age-status"
                  />
                )}
                <button
                  type="button"
                  onClick={() => void refreshSnapshotAge()}
                  disabled={snapshotLoading}
                  className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
                >
                  {snapshotLoading ? "Đang tải..." : "Làm mới độ mới"}
                </button>
              </div>
            </div>

            {snapshotLoading && !snapshotAge ? (
              <SkeletonCard lines={2} showHeader={false} label="Đang tải độ mới dữ liệu" />
            ) : snapshotAge ? (
              <div className={styles.kpiGrid}>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Tuổi dữ liệu hiện tại</span>
                  <span className={`${styles.kpiValue} mono`}>
                    {snapshotAge.snapshot_age_hours != null
                      ? `${snapshotAge.snapshot_age_hours} giờ`
                      : "Chưa có"}
                  </span>
                  <span className={styles.kpiSub}>Tính từ lô nhập gần nhất</span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Trạng thái độ mới</span>
                  <div>
                    <StatusBadge
                      tone={snapshotAge.is_stale ? "warn" : "ok"}
                      label={snapshotAge.is_stale ? "Đã vượt ngưỡng" : "Trong ngưỡng cho phép"}
                    />
                  </div>
                  <span className={styles.kpiSub}>
                    {snapshotAge.is_stale
                      ? "Khuyến nghị nhập lại bản Snapshot mới"
                      : "Sẵn sàng phục vụ tra cứu"}
                  </span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Lô nhập gần nhất</span>
                  <span className="mono" style={{ fontSize: 13.5, fontWeight: 700, color: "var(--brand-primary)" }}>
                    {formatVnDateTime(snapshotAge.last_successful_import_at)}
                  </span>
                  <span className={styles.kpiSub}>Thời gian hoàn tất đồng bộ</span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Ngưỡng cảnh báo</span>
                  <span className={`${styles.kpiValue} mono`}>
                    &gt; {snapshotAge.staleness_threshold_hours} giờ
                  </span>
                  <span className={styles.kpiSub}>Ngưỡng nhắc cập nhật nguồn</span>
                </div>
              </div>
            ) : (
              <EmptyState
                icon="clock"
                title="Chưa có thông tin độ mới"
                description="Bấm Làm mới độ mới để kiểm tra thời điểm đồng bộ gần nhất."
                actionLabel="Làm mới độ mới"
                onAction={() => void refreshSnapshotAge()}
              />
            )}
          </section>

          {/* Ops Summary Card */}
          <section className="ckpa-card" style={{ minWidth: 0 }}>
            <div className={styles.panelHeader}>
              <div>
                <h2 className={styles.panelTitle}>Cấu hình vận hành</h2>
                <p className={styles.panelDesc}>
                  Thông số giới hạn kho tài liệu, phiên đồng thời và chế độ kiểm duyệt trước khi trả lời.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadSummary()}
                disabled={summaryLoading}
                className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              >
                Tải cấu hình vận hành
              </button>
            </div>

            {summaryLoading && !summary ? (
              <SkeletonCard lines={2} showHeader={false} label="Đang tải cấu hình vận hành" />
            ) : summary ? (
              <div className={styles.kpiGrid}>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Múi giờ &amp; Chế độ trả lời</span>
                  <span style={{ fontWeight: 700, fontSize: 14, color: "var(--brand-primary)" }}>
                    {summary.timezone}
                  </span>
                  <span className={styles.kpiSub}>
                    Phát luồng trực tiếp:{" "}
                    {summary.answer_streaming_enabled ? "Bật" : "Tắt (kiểm duyệt trước)"}
                  </span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Giới hạn kho tài liệu</span>
                  <span className="mono" style={{ fontWeight: 700, fontSize: 14, color: "var(--brand-primary)" }}>
                    {summary.corpus_max_documents} tài liệu · {summary.corpus_max_passages} đoạn
                  </span>
                  <span className={styles.kpiSub}>
                    {summary.corpus_max_critical_fields} trường dữ liệu quan trọng
                  </span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Giới hạn vận hành</span>
                  <span className="mono" style={{ fontWeight: 700, fontSize: 14, color: "var(--brand-primary)" }}>
                    {summary.pilot_max_named_users} người dùng
                  </span>
                  <span className={styles.kpiSub}>
                    {summary.pilot_max_concurrent_sessions} phiên đồng thời
                  </span>
                </div>
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Thu hồi bộ nhớ đệm</span>
                  <span className="mono" style={{ fontWeight: 700, fontSize: 14, color: "var(--brand-primary)" }}>
                    ≤ {Math.round(summary.cache_withdrawal_max_seconds / 60)} phút
                  </span>
                  <span className={styles.kpiSub}>
                    Ngưỡng cũ: &gt; {summary.snapshot_staleness_threshold_hours} giờ
                  </span>
                </div>
              </div>
            ) : null}
          </section>

          {/* CSV Import & Quarantine */}
          <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 14 }}>
            <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
              <div>
                <h2 className={styles.panelTitle}>Nhập dữ liệu CSV &amp; Hàng đợi cách ly</h2>
                <p className={styles.panelDesc}>
                  Nạp đồng bộ tệp CSV cùng Manifest đối chiếu nguồn (mặc định Toàn bộ Snapshot).
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadQuarantine()}
                className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              >
                Tải hàng đợi cách ly
              </button>
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 12,
              }}
            >
              <label className={styles.filterField}>
                <span>Loại dữ liệu CSV</span>
                <select
                  className="ckpa-select"
                  value={sourceType}
                  onChange={(e) => setSourceType(e.target.value as "passages" | "critical_fields")}
                >
                  <option value="passages">Trích đoạn tài liệu</option>
                  <option value="critical_fields">Trường dữ liệu quan trọng</option>
                </select>
              </label>

              <label className={styles.filterField}>
                <span>Chế độ nhập dữ liệu</span>
                <select
                  className="ckpa-select"
                  value={batchType}
                  onChange={(e) => setBatchType(e.target.value as "full_snapshot" | "delta")}
                >
                  <option value="full_snapshot">Toàn bộ (Snapshot)</option>
                  <option value="delta">Cập nhật bổ sung (Delta)</option>
                </select>
              </label>

              <label className={styles.filterField}>
                <span>Mã chống trùng lặp</span>
                <input
                  type="text"
                  className="ckpa-input"
                  placeholder="VD: BATCH-2026-12-01"
                  value={idempotencyKey}
                  maxLength={128}
                  onChange={(e) => setIdempotencyKey(e.target.value)}
                />
              </label>
            </div>

            <div className={styles.dropZoneGrid}>
              <div className={styles.dropZoneItem}>
                <input
                  ref={csvFileInputRef}
                  type="file"
                  accept=".csv"
                  tabIndex={-1}
                  aria-hidden="true"
                  className={styles.dropZoneInput}
                  onChange={(e) => {
                    selectCsvUploadFile("csv", e.target.files?.[0] ?? null);
                    e.currentTarget.value = "";
                  }}
                />
                <div
                  role="button"
                  tabIndex={0}
                  aria-label="Tệp dữ liệu CSV"
                  className={`${styles.dropZone} ${
                    dragTarget === "csv" ? styles.dropZoneActive : ""
                  } ${csvFile ? styles.dropZoneFilled : ""}`}
                  onClick={() => csvFileInputRef.current?.click()}
                  onKeyDown={(e) => {
                    if (e.target !== e.currentTarget) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      csvFileInputRef.current?.click();
                    }
                  }}
                  onDragEnter={(e) => handleFileDragEnter("csv", e)}
                  onDragOver={(e) => handleFileDragOver("csv", e)}
                  onDragLeave={(e) => {
                    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                      setDragTarget((curr) => (curr === "csv" ? null : curr));
                    }
                  }}
                  onDrop={(e) => handleFileDrop("csv", e)}
                  data-testid="csv-dropzone"
                >
                  <span className={styles.dropZoneTitle}>Tệp dữ liệu CSV</span>
                  {csvFile ? (
                    <span className={styles.dropZoneFileRow}>
                      <span className={styles.dropZoneFileName} title={csvFile.name}>
                        {csvFile.name} ({formatFileSizeKb(csvFile.size)})
                      </span>
                    </span>
                  ) : (
                    <span className={styles.dropZoneHint}>
                      Kéo thả tệp .csv vào đây hoặc bấm để chọn từ máy
                    </span>
                  )}
                </div>
                {csvFile && (
                  <div className={styles.dropZoneActions}>
                    <button
                      type="button"
                      className="ckpa-btn ckpa-btn-ghost"
                      style={{ padding: "2px 8px", fontSize: 11.5 }}
                      aria-label="Bỏ chọn tệp dữ liệu CSV"
                      onClick={() => setCsvFile(null)}
                    >
                      Bỏ chọn
                    </button>
                  </div>
                )}
              </div>

              <div className={styles.dropZoneItem}>
                <input
                  ref={manifestFileInputRef}
                  type="file"
                  accept=".csv"
                  tabIndex={-1}
                  aria-hidden="true"
                  className={styles.dropZoneInput}
                  onChange={(e) => {
                    selectCsvUploadFile("manifest", e.target.files?.[0] ?? null);
                    e.currentTarget.value = "";
                  }}
                />
                <div
                  role="button"
                  tabIndex={0}
                  aria-label="Tệp đối chiếu nguồn (Manifest CSV)"
                  className={`${styles.dropZone} ${
                    dragTarget === "manifest" ? styles.dropZoneActive : ""
                  } ${manifestFile ? styles.dropZoneFilled : ""}`}
                  onClick={() => manifestFileInputRef.current?.click()}
                  onKeyDown={(e) => {
                    if (e.target !== e.currentTarget) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      manifestFileInputRef.current?.click();
                    }
                  }}
                  onDragEnter={(e) => handleFileDragEnter("manifest", e)}
                  onDragOver={(e) => handleFileDragOver("manifest", e)}
                  onDragLeave={(e) => {
                    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                      setDragTarget((curr) => (curr === "manifest" ? null : curr));
                    }
                  }}
                  onDrop={(e) => handleFileDrop("manifest", e)}
                  data-testid="manifest-dropzone"
                >
                  <span className={styles.dropZoneTitle}>Tệp đối chiếu nguồn (Manifest CSV)</span>
                  {manifestFile ? (
                    <span className={styles.dropZoneFileRow}>
                      <span className={styles.dropZoneFileName} title={manifestFile.name}>
                        {manifestFile.name} ({formatFileSizeKb(manifestFile.size)})
                      </span>
                    </span>
                  ) : (
                    <span className={styles.dropZoneHint}>
                      Kéo thả tệp Manifest .csv vào đây hoặc bấm để chọn
                    </span>
                  )}
                </div>
                {manifestFile && (
                  <div className={styles.dropZoneActions}>
                    <button
                      type="button"
                      className="ckpa-btn ckpa-btn-ghost"
                      style={{ padding: "2px 8px", fontSize: 11.5 }}
                      aria-label="Bỏ chọn tệp đối chiếu nguồn (Manifest CSV)"
                      onClick={() => setManifestFile(null)}
                    >
                      Bỏ chọn
                    </button>
                  </div>
                )}
              </div>
            </div>

            <div className={styles.filterRow}>
              <button
                type="button"
                onClick={() => void handleCsvImport()}
                disabled={importingCsv}
                className="ckpa-btn ckpa-btn-primary"
              >
                {importingCsv ? "Đang nhập..." : "Nhập dữ liệu CSV"}
              </button>
            </div>

            {importReport && (
              <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }} className="mono">
                Lô {importReport.batch_id ?? "—"} · Chấp nhận: {importReport.accepted_rows} · Từ
                chối: {importReport.rejected_rows} · Cách ly: {importReport.quarantined_rows}
              </div>
            )}

            {quarantine.length > 0 ? (
              <div style={{ display: "grid", gap: 8 }}>
                {quarantine.map((item) => (
                  <div
                    key={item.id}
                    className="ckpa-card"
                    style={{
                      background: "var(--bg-canvas)",
                      padding: "10px 12px",
                      display: "grid",
                      gap: 4,
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: 8,
                      }}
                    >
                      <code className="mono" style={{ fontSize: 12.5, fontWeight: 600 }}>
                        Lô {item.batch_id} · Dòng #{item.row_number}
                        {item.record_id ? ` · ${item.record_id}` : ""}
                      </code>
                      <StatusBadge
                        tone={item.resolved ? "ok" : "warn"}
                        label={item.reason_code}
                        dot={false}
                      />
                    </div>
                    <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                      {item.reason_detail}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              quarantineLoaded && (
                <EmptyState
                  icon="shield"
                  title="Không có dòng dữ liệu bị cách ly"
                  description="Tất cả các dòng CSV gần nhất đều hợp lệ. Khi phát sinh lỗi dữ liệu, dòng bị cách ly sẽ hiển thị tại đây."
                />
              )
            )}
          </section>

          {/* Lifecycle Transition + Instant Withdrawal */}
          {canManagePolicies && (
            <div className={styles.sectionGrid}>
              <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 12 }}>
                <div>
                  <h2 className={styles.panelTitle}>Chuyển trạng thái vòng đời (7 trạng thái)</h2>
                  <p className={styles.panelDesc}>
                    Mọi chuyển đổi trạng thái chính sách đều được ghi nhận vào nhật ký tác động.
                  </p>
                </div>

                <div className={styles.formGrid}>
                  <label className={styles.filterField}>
                    <span>Mã phiên bản chuyển trạng thái</span>
                    <input
                      type="text"
                      className="ckpa-input"
                      placeholder="VD: PVER-001"
                      value={lifecycleVersionId}
                      onChange={(e) => setLifecycleVersionId(e.target.value)}
                    />
                  </label>

                  <label className={styles.filterField}>
                    <span>Trạng thái đích</span>
                    <select
                      className="ckpa-select"
                      value={lifecycleTargetStatus}
                      onChange={(e) =>
                        setLifecycleTargetStatus(e.target.value as PolicyLifecycleStatus)
                      }
                    >
                      {LIFECYCLE_STATUS_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className={styles.filterField}>
                    <span>Lý do chuyển trạng thái</span>
                    <input
                      type="text"
                      className="ckpa-input"
                      placeholder="Tối thiểu 3 ký tự..."
                      value={lifecycleReason}
                      maxLength={1000}
                      onChange={(e) => setLifecycleReason(e.target.value)}
                    />
                  </label>

                  <div>
                    <button
                      type="button"
                      onClick={() => void handleLifecycleTransition()}
                      disabled={transitionBusy}
                      className="ckpa-btn ckpa-btn-primary"
                    >
                      {transitionBusy ? "Đang chuyển..." : "Chuyển trạng thái"}
                    </button>
                  </div>
                </div>
              </section>

              <section className={styles.dangerZone} style={{ minWidth: 0 }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 8,
                  }}
                >
                  <div>
                    <h2 className={styles.panelTitle} style={{ color: "var(--err-fg)" }}>
                      Thu hồi khẩn cấp
                    </h2>
                    <p className={styles.panelDesc}>
                      Đánh dấu hết hiệu lực ngay các câu trả lời liên quan và xóa bộ nhớ đệm.
                    </p>
                  </div>
                  <StatusBadge tone="err" label="Cam kết ≤ 5 phút" />
                </div>

                <div className={styles.formGrid}>
                  <label className={styles.filterField}>
                    <span>Mã phiên bản chính sách</span>
                    <input
                      type="text"
                      className="ckpa-input"
                      placeholder="VD: PVER-001"
                      value={withdrawVersionId}
                      onChange={(e) => setWithdrawVersionId(e.target.value)}
                    />
                  </label>

                  <label className={styles.filterField}>
                    <span>Lý do thu hồi bắt buộc</span>
                    <input
                      type="text"
                      className="ckpa-input"
                      placeholder="Tối thiểu 5 ký tự..."
                      value={withdrawReason}
                      maxLength={1000}
                      onChange={(e) => setWithdrawReason(e.target.value)}
                    />
                  </label>

                  <div>
                    <button
                      type="button"
                      onClick={requestInstantWithdraw}
                      disabled={withdrawBusy}
                      className="ckpa-btn ckpa-btn-danger"
                    >
                      Thu hồi ngay phiên bản này
                    </button>
                  </div>
                </div>
              </section>
            </div>
          )}

          {/* Change Impact Reports */}
          <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 12 }}>
            <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
              <div>
                <h2 className={styles.panelTitle}>Báo cáo tác động thay đổi</h2>
                <p className={styles.panelDesc}>
                  Lịch sử chuyển trạng thái, thu hồi chính sách và số câu trả lời bị đánh dấu hết hiệu lực.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadChangeImpacts()}
                className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              >
                Tải báo cáo tác động
              </button>
            </div>

            {changeImpactsLoaded && changeImpacts.length === 0 && (
              <EmptyState
                icon="document"
                title="Chưa có bản ghi tác động thay đổi"
                description="Các thay đổi vòng đời và lượt thu hồi chính sách sẽ được lưu vết tại đây."
              />
            )}

            {changeImpacts.length > 0 && (
              <div className={`ckpa-table-wrap ${styles.tableScroll}`}>
                <table className="ckpa-table">
                  <thead>
                    <tr>
                      <th scope="col">Sự kiện</th>
                      <th scope="col">Phiên bản</th>
                      <th scope="col">Câu trả lời hết hiệu lực</th>
                      <th scope="col">Người thực hiện</th>
                      <th scope="col">Lý do</th>
                      <th scope="col">Thời điểm</th>
                    </tr>
                  </thead>
                  <tbody>
                    {changeImpacts.map((item) => (
                      <tr key={item.id}>
                        <td className="mono">{item.event_type}</td>
                        <td className="mono">{item.policy_version_id ?? "—"}</td>
                        <td className="mono">{item.stale_answers_marked}</td>
                        <td className="mono">{item.actor_id ?? "—"}</td>
                        <td>{item.reason}</td>
                        <td className="mono">{formatVnDateTime(item.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 2: Định mức & Chi phí */}
      {canManageOps && activeTab === "cost" && (
        <div
          id="admin-panel-cost"
          role="tabpanel"
          aria-labelledby="admin-tab-cost"
          style={{ display: "grid", gap: 16, minWidth: 0 }}
        >
          {canManagePolicies ? (
            <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 14 }}>
              <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
                <div>
                  <h2 className={styles.panelTitle}>Định mức &amp; Chi phí hàng tháng</h2>
                  <p className={styles.panelDesc}>
                    Theo dõi mức sử dụng gói trả lời, lượt gọi AI và token trong chu kỳ hiện tại.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void loadCostMeter()}
                  disabled={costLoading}
                  className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
                >
                  Tải định mức
                </button>
              </div>

              {costLoading && !costMeter ? (
                <SkeletonCard lines={3} showHeader={false} label="Đang tải định mức sử dụng" />
              ) : costMeter ? (
                <div style={{ display: "grid", gap: 14 }}>
                  <div style={{ display: "grid", gap: 6 }}>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        fontSize: 13,
                      }}
                    >
                      <span>Gói trả lời ({costMeter.month_key})</span>
                      <span className="mono" style={{ fontWeight: 600 }}>
                        {costMeter.total_packages} / {costMeter.package_quota} ({pkgPercent}%)
                      </span>
                    </div>
                    <div
                      className={styles.progressTrack}
                      role="progressbar"
                      aria-label={`Định mức gói trả lời tháng ${costMeter.month_key}`}
                      aria-valuemin={0}
                      aria-valuenow={costMeter.total_packages}
                      aria-valuemax={costMeter.package_quota}
                    >
                      <div
                        className={[styles.progressFill, progressToneClass(pkgPercent)]
                          .filter(Boolean)
                          .join(" ")}
                        style={{ width: `${pkgPercent}%` }}
                      />
                    </div>
                  </div>

                  <div style={{ display: "grid", gap: 6 }}>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        fontSize: 13,
                      }}
                    >
                      <span>Lượt gọi mô hình AI</span>
                      <span className="mono" style={{ fontWeight: 600 }}>
                        {costMeter.total_llm_calls} / {costMeter.llm_call_quota} ({llmPercent}%)
                      </span>
                    </div>
                    <div
                      className={styles.progressTrack}
                      role="progressbar"
                      aria-label="Định mức lượt gọi mô hình AI"
                      aria-valuemin={0}
                      aria-valuenow={costMeter.total_llm_calls}
                      aria-valuemax={costMeter.llm_call_quota}
                    >
                      <div
                        className={[styles.progressFill, progressToneClass(llmPercent)]
                          .filter(Boolean)
                          .join(" ")}
                        style={{ width: `${llmPercent}%` }}
                      />
                    </div>
                  </div>

                  <div className={styles.kpiGrid}>
                    <div className={styles.kpiCard}>
                      <span className={styles.kpiLabel}>Token đầu vào</span>
                      <span className={`${styles.kpiValue} mono`}>
                        {costMeter.total_input_tokens.toLocaleString("vi-VN")}
                      </span>
                    </div>
                    <div className={styles.kpiCard}>
                      <span className={styles.kpiLabel}>Token đầu ra</span>
                      <span className={`${styles.kpiValue} mono`}>
                        {costMeter.total_output_tokens.toLocaleString("vi-VN")}
                      </span>
                    </div>
                    <div className={styles.kpiCard}>
                      <span className={styles.kpiLabel}>Lượt tạm dừng (Hold)</span>
                      <span className={`${styles.kpiValue} mono`}>{costMeter.hold_count}</span>
                    </div>
                    <div className={styles.kpiCard}>
                      <span className={styles.kpiLabel}>Lỗi hệ thống</span>
                      <span className={`${styles.kpiValue} mono`}>{costMeter.error_count}</span>
                    </div>
                  </div>
                </div>
              ) : (
                <EmptyState
                  icon="document"
                  title="Chưa tải dữ liệu định mức"
                  actionLabel="Tải định mức"
                  onAction={() => void loadCostMeter()}
                />
              )}
            </section>
          ) : (
            <section className="ckpa-card">
              <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)" }}>
                Thông tin định mức &amp; chi phí chỉ hiển thị cho Quản trị viên hoặc Chủ sở hữu chính sách.
              </p>
            </section>
          )}

          {/* Open Handover Export */}
          <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 14 }}>
            <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
              <div>
                <h2 className={styles.panelTitle}>Xuất dữ liệu bàn giao (Open Handover)</h2>
                <p className={styles.panelDesc}>
                  Xuất siêu dữ liệu kiểm kê theo định dạng mở không khóa công nghệ để bàn giao vận hành.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleExportHandover()}
                disabled={handoverLoading}
                className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              >
                {handoverLoading ? "Đang xuất..." : "Xuất dữ liệu bàn giao"}
              </button>
            </div>

            {handoverBundle ? (
              <div style={{ display: "grid", gap: 12 }}>
                <div className={styles.kpiGrid}>
                  <div className={styles.kpiCard}>
                    <span className={styles.kpiLabel}>Phiên bản lược đồ</span>
                    <span className={`${styles.kpiValue} mono`}>
                      {handoverBundle.schema_version}
                    </span>
                  </div>
                  <div className={styles.kpiCard}>
                    <span className={styles.kpiLabel}>Định dạng chuẩn</span>
                    <span className={`${styles.kpiValue} mono`}>{handoverBundle.format}</span>
                  </div>
                  <div className={styles.kpiCard}>
                    <span className={styles.kpiLabel}>Tập dữ liệu bao gồm</span>
                    <span className={`${styles.kpiValue} mono`}>
                      {handoverBundle.included_datasets.length}
                    </span>
                  </div>
                  <div className={styles.kpiCard}>
                    <span className={styles.kpiLabel}>Tổng số bản ghi</span>
                    <span className={`${styles.kpiValue} mono`}>
                      {handoverTotalRecords.toLocaleString("vi-VN")}
                    </span>
                  </div>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {Object.entries(handoverBundle.record_counts).map(([dataset, count]) => (
                    <span key={dataset} className="ckpa-chip mono">
                      {dataset}: {count.toLocaleString("vi-VN")}
                    </span>
                  ))}
                </div>

                <details>
                  <summary
                    style={{
                      cursor: "pointer",
                      fontSize: 12.5,
                      fontWeight: 600,
                      color: "var(--brand-accent)",
                    }}
                  >
                    Xem dữ liệu JSON gốc
                  </summary>
                  <pre
                    className="mono"
                    style={{
                      margin: "10px 0 0",
                      padding: 12,
                      borderRadius: 8,
                      background: "var(--bg-canvas)",
                      border: "1px solid var(--border-subtle)",
                      fontSize: 12,
                      overflowX: "auto",
                    }}
                  >
                    {JSON.stringify(
                      {
                        schema_version: handoverBundle.schema_version,
                        format: handoverBundle.format,
                        included_datasets: handoverBundle.included_datasets,
                        record_counts: handoverBundle.record_counts,
                      },
                      null,
                      2
                    )}
                  </pre>
                </details>
              </div>
            ) : (
              <EmptyState
                icon="document"
                title="Chưa tạo gói bàn giao"
                description="Bấm Xuất dữ liệu bàn giao để kiểm kê danh sách tập dữ liệu và số lượng bản ghi hiện hành."
              />
            )}
          </section>
        </div>
      )}

      {/* TAB 3: Tạm khóa khẩn cấp */}
      {canManageOps && activeTab === "emergency" && (
        <div
          id="admin-panel-emergency"
          role="tabpanel"
          aria-labelledby="admin-tab-emergency"
          style={{ display: "grid", gap: 16, minWidth: 0 }}
        >
          <section
            className={canManagePolicies ? styles.dangerZone : "ckpa-card"}
            style={{ minWidth: 0, display: "grid", gap: 12 }}
          >
            <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <h2 className={styles.panelTitle}>Chế độ tạm khóa khẩn cấp</h2>
                {emergencyState ? (
                  <StatusBadge
                    tone={emergencyState.disabled ? "err" : "ok"}
                    label={emergencyState.disabled ? "Đang tạm khóa" : "Đang hoạt động"}
                    data-testid="emergency-status-badge"
                  />
                ) : (
                  <StatusBadge tone="neutral" label="Đang kiểm tra" />
                )}
              </div>
              <button
                type="button"
                onClick={() => void loadEmergencyState()}
                disabled={emergencyLoading}
                className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
              >
                Kiểm tra trạng thái
              </button>
            </div>

            {emergencyLoading && !emergencyState ? (
              <SkeletonCard lines={2} showHeader={false} label="Đang tải trạng thái tạm khóa" />
            ) : (
              <>
                <p className={styles.panelDesc} style={{ marginTop: 0 }}>
                  Khi bật tạm khóa, hệ thống dừng sinh câu trả lời tự động và hướng dẫn nhân viên
                  dùng kho CSV dự phòng hoặc tạo phiếu chuyển xử lý. Thao tác bật/tắt yêu cầu xác
                  nhận 2 bước.
                </p>

                {(emergencyState?.reason ||
                  emergencyState?.updated_at_vn ||
                  emergencyState?.actor_id) && (
                  <div
                    className="ckpa-card"
                    data-testid="emergency-audit-metadata"
                    style={{
                      background: "var(--bg-canvas)",
                      padding: "10px 12px",
                      fontSize: 13,
                      display: "grid",
                      gap: 4,
                    }}
                  >
                    {emergencyState.reason && (
                      <div>
                        <strong>Lý do gần nhất:</strong> {emergencyState.reason}
                      </div>
                    )}
                    {emergencyState.updated_at_vn && (
                      <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                        Cập nhật: {formatVnDateTime(emergencyState.updated_at_vn)}
                      </div>
                    )}
                    {emergencyState.actor_id && (
                      <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                        Người thực hiện: {emergencyState.actor_id}
                      </div>
                    )}
                  </div>
                )}

                {canManagePolicies ? (
                  <div className={styles.formGrid} style={{ maxWidth: 600 }}>
                    <label className={styles.filterField}>
                      <span>Lý do tạm khóa khẩn cấp</span>
                      <input
                        type="text"
                        className="ckpa-input"
                        placeholder="Nhập lý do bật/tắt tạm khóa (tối thiểu 5 ký tự)..."
                        value={emergencyReason}
                        maxLength={500}
                        onChange={(e) => setEmergencyReason(e.target.value)}
                      />
                    </label>

                    <div>
                      <button
                        type="button"
                        onClick={requestEmergencyToggle}
                        disabled={emergencyBusy || !emergencyState}
                        className={
                          emergencyState?.disabled
                            ? "ckpa-btn ckpa-btn-primary"
                            : "ckpa-btn ckpa-btn-danger"
                        }
                      >
                        {emergencyState?.disabled ? "Tắt tạm khóa" : "Bật tạm khóa"}
                      </button>
                    </div>
                  </div>
                ) : (
                  <p
                    data-testid="emergency-readonly-notice"
                    style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}
                  >
                    Bạn đang xem ở chế độ chỉ đọc. Chỉ Quản trị viên hoặc Chủ sở hữu chính sách mới
                    có quyền bật hoặc tắt chế độ tạm khóa khẩn cấp.
                  </p>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {/* TAB 4: Nhật ký nỗ lực Pilot */}
      {activeTab === "effort" && (
        <div
          id="admin-panel-effort"
          role="tabpanel"
          aria-labelledby="admin-tab-effort"
          style={{ display: "grid", gap: 16, minWidth: 0 }}
        >
          {effortLoading && !effortData ? (
            <SkeletonCard lines={4} label="Đang tải nhật ký nỗ lực Pilot" />
          ) : (
            <>
              {/* 4 KPI Cards */}
              <div className={styles.kpiGrid} data-testid="effort-kpi-grid">
                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Số ca phân biệt</span>
                  <span className={`${styles.kpiValue} mono`} data-testid="effort-kpi-tasks">
                    {effortData?.summary.distinct_tasks ?? 0}
                  </span>
                  <span className={styles.kpiSub}>
                    {effortData?.summary.total_logs ?? 0} lượt ghi nhận
                  </span>
                </div>

                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Thời gian TB / ca</span>
                  <span className={`${styles.kpiValue} mono`} data-testid="effort-kpi-avg">
                    {formatDurationMmSs(Math.round(effortData?.summary.avg_total_seconds ?? 0))}
                  </span>
                  <span className={styles.kpiSub}>Tổng tra cứu + đối chiếu + tra tay</span>
                </div>

                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Tỷ lệ giải quyết</span>
                  <span className={`${styles.kpiValue} mono`} data-testid="effort-kpi-resolved">
                    {Math.round((effortData?.summary.resolved_rate ?? 0) * 100)}%
                  </span>
                  <span className={styles.kpiSub}>
                    {effortData?.summary.resolved_count ?? 0} ca giải quyết được
                  </span>
                </div>

                <div className={styles.kpiCard}>
                  <span className={styles.kpiLabel}>Nỗ lực phát sinh thêm</span>
                  <span className={`${styles.kpiValue} mono`} data-testid="effort-kpi-lost">
                    {effortData?.summary.lost_effort_count ?? 0} ca ·{" "}
                    {formatDurationMmSs(effortData?.summary.total_lost_seconds ?? 0)}
                  </span>
                  <span className={styles.kpiSub}>
                    Ca cần chuyển Referral, tra tay thêm hoặc chưa sử dụng
                  </span>
                </div>
              </div>

              {/* Filter Bar & CSV Export */}
              <section className="ckpa-card" style={{ minWidth: 0, display: "grid", gap: 14 }}>
                <div className={styles.panelHeader} style={{ marginBottom: 0 }}>
                  <div>
                    <h2 className={styles.panelTitle}>Chi tiết nhật ký nỗ lực Pilot</h2>
                    <p className={styles.panelDesc}>
                      Lọc theo ngày, kết quả xử lý hoặc xuất tệp CSV chuẩn UTF-8 để đánh giá Gate G3.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleExportEffortCsv()}
                    disabled={exportingCsv}
                    data-testid="export-effort-csv"
                    className="ckpa-btn ckpa-btn-primary ckpa-btn-sm"
                  >
                    {exportingCsv ? "Đang xuất..." : "Xuất CSV (UTF-8)"}
                  </button>
                </div>

                <form className={styles.filterRow} onSubmit={(e) => void loadEffortLogs(e)}>
                  <label className={styles.filterField}>
                    <span>Từ ngày</span>
                    <input
                      type="date"
                      className="ckpa-input"
                      value={effortDateFrom}
                      onChange={(e) => setEffortDateFrom(e.target.value)}
                    />
                  </label>

                  <label className={styles.filterField}>
                    <span>Đến ngày</span>
                    <input
                      type="date"
                      className="ckpa-input"
                      value={effortDateTo}
                      onChange={(e) => setEffortDateTo(e.target.value)}
                    />
                  </label>

                  <label className={styles.filterField}>
                    <span>Kết quả ca</span>
                    <select
                      className="ckpa-select"
                      value={effortOutcome}
                      onChange={(e) =>
                        setEffortOutcome(e.target.value as PilotEffortOutcome | "")
                      }
                    >
                      <option value="">Tất cả kết quả</option>
                      <option value="resolved">Giải quyết được</option>
                      <option value="needs_referral">Cần chuyển Referral</option>
                      <option value="manual_lookup_needed">Phải tra tay thêm</option>
                      <option value="unused_or_abandoned">Chưa sử dụng</option>
                    </select>
                  </label>

                  <label className={styles.filterField}>
                    <span>Nhánh Pilot</span>
                    <select
                      className="ckpa-select"
                      data-testid="effort-pilot-arm-filter"
                      value={effortPilotArm}
                      onChange={(e) => setEffortPilotArm(e.target.value as PilotArm | "")}
                    >
                      <option value="">Tất cả nhánh</option>
                      <option value="arm_a_manual">Nhánh A (Tra cứu thủ công)</option>
                      <option value="arm_b_ckpa">Nhánh B (CKPA)</option>
                    </select>
                  </label>

                  <button
                    type="submit"
                    disabled={effortLoading}
                    className="ckpa-btn ckpa-btn-secondary"
                  >
                    {effortLoading ? "Đang tải..." : "Áp dụng bộ lọc"}
                  </button>
                </form>

                {effortLoading ? (
                  <SkeletonCard lines={3} showHeader={false} label="Đang cập nhật bảng nhật ký" />
                ) : effortData && effortData.items.length > 0 ? (
                  <div className={`ckpa-table-wrap ${styles.tableScroll}`}>
                    <table className="ckpa-table" data-testid="effort-logs-table">
                      <thead>
                        <tr>
                          <th scope="col">Mã ca</th>
                          <th scope="col">Nhân viên</th>
                          <th scope="col">Nhánh Pilot</th>
                          <th scope="col">Kết quả</th>
                          <th scope="col">Tra cứu</th>
                          <th scope="col">Đối chiếu</th>
                          <th scope="col">Tra tay</th>
                          <th scope="col">Tổng</th>
                          <th scope="col">Nỗ lực phát sinh thêm</th>
                          <th scope="col">Ghi chú</th>
                          <th scope="col">Thời điểm</th>
                        </tr>
                      </thead>
                      <tbody>
                        {effortData.items.map((item) => {
                          const meta = EFFORT_OUTCOME_META[item.outcome] ?? {
                            label: item.outcome,
                            tone: "neutral" as StatusTone,
                          };
                          return (
                            <tr key={item.id}>
                              <td className="mono">{item.task_id}</td>
                              <td className="mono">{item.actor_id}</td>
                              <td>
                                <span className="ckpa-chip">
                                  {PILOT_ARM_LABELS[item.pilot_arm] ?? item.pilot_arm}
                                </span>
                              </td>
                              <td>
                                <StatusBadge tone={meta.tone} label={meta.label} />
                              </td>
                              <td className="mono">{formatDurationMmSs(item.lookup_seconds)}</td>
                              <td className="mono">{formatDurationMmSs(item.verify_seconds)}</td>
                              <td className="mono">
                                {formatDurationMmSs(item.manual_rework_seconds)}
                              </td>
                              <td className="mono" style={{ fontWeight: 700 }}>
                                {formatDurationMmSs(item.total_seconds)}
                              </td>
                              <td>
                                <StatusBadge
                                  tone={item.is_lost_effort ? "err" : "ok"}
                                  label={item.is_lost_effort ? "Có" : "Không"}
                                  dot={false}
                                />
                              </td>
                              <td>{item.note?.trim() ? item.note : "—"}</td>
                              <td className="mono">{formatVnDateTime(item.created_at)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <EmptyState
                    icon="clock"
                    title="Chưa có nhật ký nỗ lực nào"
                    description="Dữ liệu đo thời lượng tra cứu từ thanh EffortBar tại trang Tra cứu sẽ xuất hiện tại đây."
                  />
                )}
              </section>
            </>
          )}
        </div>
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
    </div>
  );
}
