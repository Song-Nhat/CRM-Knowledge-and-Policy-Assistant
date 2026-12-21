"use client";

import { motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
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

import {
  ArrowRightIcon,
  ChevronRightIcon,
  ClockIcon,
  RefreshIcon,
  ShieldAlertIcon,
} from "../icons";
import { ConfirmDialog } from "../ui/ConfirmDialog";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonCard, SkeletonTable } from "../ui/Skeleton";
import {
  LIFECYCLE_LABELS_VI,
  StatusBadge,
  type StatusBadgeVariant,
} from "../ui/StatusBadge";
import {
  formatApiError,
  getAdminOpsSummary,
  getEmergencyDisableState,
  getSnapshotAge,
  listChangeImpacts,
  reindexEmbeddings,
  setEmergencyDisable,
  transitionPolicyLifecycle,
  withdrawPolicyImmediately,
} from "../../lib/api";
import { formatVnDateTime } from "../../lib/format";
import { AnimatedNumber } from "../../lib/motion";
import type {
  AdminOpsSummary,
  ChangeImpactReportItem,
  EmergencyDisableState,
  InstantWithdrawalResponse,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../types/answer";

export interface OpsLifecyclePanelProps {
  canManagePolicies: boolean;
  canReindexEmbeddings: boolean;
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

type ConfirmKind = "reindex" | "lifecycle_withdraw" | "instant_withdraw" | "emergency" | null;
type SevenStateLifecycle =
  | "draft"
  | "owner_reviewed"
  | "approved"
  | "scheduled"
  | "effective"
  | "superseded"
  | "withdrawn";

const SEVEN_LIFECYCLE_STATES: SevenStateLifecycle[] = [
  "draft",
  "owner_reviewed",
  "approved",
  "scheduled",
  "effective",
  "superseded",
  "withdrawn",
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

const CHANGE_IMPACT_LIMIT_OPTIONS = [
  { value: "20", label: "20 bản ghi" },
  { value: "50", label: "50 bản ghi" },
  { value: "100", label: "100 bản ghi" },
  { value: "200", label: "200 bản ghi" },
];

const fmtSec = (val: number | null | undefined) =>
  typeof val === "number" && Number.isFinite(val) ? `${val.toFixed(2)}s` : "—";

function mapEventToVariant(eventType: string): StatusBadgeVariant | null {
  const lower = eventType.toLowerCase();
  if (lower.includes("withdraw")) return "withdrawn";
  if (lower.includes("supersed")) return "superseded";
  if (lower.includes("effective")) return "effective";
  if (lower.includes("schedule")) return "scheduled";
  if (lower.includes("approv")) return "approved";
  if (lower.includes("review")) return "owner_reviewed";
  if (lower.includes("draft")) return "draft";
  if (lower.includes("conflict")) return "conflict";
  return null;
}

/** Ensures Astryx v0.7.22 Switch forwards a reliable aria-label directly onto <input role="switch">. */
function useSwitchAriaLabel(label: string) {
  return useCallback(
    (el: HTMLInputElement | null) => {
      if (el) {
        el.setAttribute("aria-label", label);
      }
    },
    [label]
  );
}

/** Slow, calm GPU pulse dot for live telemetry (static under prefers-reduced-motion). */
function CalmPulseDot({ color, label }: { color: string; label: string }) {
  const prefersReduced = useReducedMotion();
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: "12px",
        height: "12px",
        flexShrink: 0,
      }}
    >
      <motion.span
        animate={
          prefersReduced
            ? { opacity: 1, scale: 1 }
            : { opacity: [1, 0.38, 1], scale: [1, 1.18, 1] }
        }
        transition={
          prefersReduced
            ? { duration: 0.01 }
            : { duration: 2.8, repeat: Infinity, ease: "easeInOut" }
        }
        style={{
          width: "8px",
          height: "8px",
          borderRadius: "999px",
          backgroundColor: color,
          display: "block",
        }}
      />
    </span>
  );
}

function formatCountdown(seconds: number): string {
  const clamped = Math.max(0, Math.floor(seconds));
  const mm = String(Math.floor(clamped / 60)).padStart(2, "0");
  const ss = String(clamped % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

export function OpsLifecyclePanel({
  canManagePolicies,
  canReindexEmbeddings,
  onSuccess,
  onError,
}: OpsLifecyclePanelProps) {
  const forceSwitchRef = useSwitchAriaLabel("Tái lập toàn bộ (force)");

  const [snapshotAge, setSnapshotAge] = useState<SnapshotAgeResponse | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [summary, setSummary] = useState<AdminOpsSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(false);

  const [emergencyState, setEmergencyState] = useState<EmergencyDisableState | null>(null);
  const [emergencyLoading, setEmergencyLoading] = useState(false);
  const [emergencyReason, setEmergencyReason] = useState("");

  const [forceReindex, setForceReindex] = useState(false);
  const [lifecycleVersionId, setLifecycleVersionId] = useState("");
  const [lifecycleTargetStatus, setLifecycleTargetStatus] =
    useState<PolicyLifecycleStatus>("owner_reviewed");
  const [lifecycleReason, setLifecycleReason] = useState("");
  const [transitionBusy, setTransitionBusy] = useState(false);

  const [withdrawVersionId, setWithdrawVersionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [withdrawResult, setWithdrawResult] = useState<InstantWithdrawalResponse | null>(null);
  const [withdrawStartedAtMs, setWithdrawStartedAtMs] = useState<number | null>(null);
  const [countdownNowMs, setCountdownNowMs] = useState<number>(() => Date.now());

  const [impactPolicyFilter, setImpactPolicyFilter] = useState("");
  const [impactLimit, setImpactLimit] = useState("50");
  const [changeImpacts, setChangeImpacts] = useState<ChangeImpactReportItem[]>([]);
  const [changeImpactsLoading, setChangeImpactsLoading] = useState(false);
  const [changeImpactsLoaded, setChangeImpactsLoaded] = useState(false);

  const [confirmKind, setConfirmKind] = useState<ConfirmKind>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);

  const loadSnapshotAge = useCallback(async () => {
    setSnapshotLoading(true);
    try {
      setSnapshotAge(await getSnapshotAge());
    } catch (err) {
      onError(formatApiError(err, "Không thể cập nhật độ mới bản chụp kho tri thức."));
    } finally {
      setSnapshotLoading(false);
    }
  }, [onError]);

  const loadSummary = useCallback(async () => {
    setSummaryLoading(true);
    try {
      setSummary(await getAdminOpsSummary());
    } catch (err) {
      onError(formatApiError(err, "Không thể tải tổng quan vận hành."));
    } finally {
      setSummaryLoading(false);
    }
  }, [onError]);

  const loadEmergencyState = useCallback(async () => {
    setEmergencyLoading(true);
    try {
      setEmergencyState(await getEmergencyDisableState());
    } catch (err) {
      onError(formatApiError(err, "Không thể kiểm tra trạng thái tạm khóa khẩn cấp."));
    } finally {
      setEmergencyLoading(false);
    }
  }, [onError]);

  const loadChangeImpacts = useCallback(async () => {
    setChangeImpactsLoading(true);
    try {
      const limitNum = Number.parseInt(impactLimit, 10) || 50;
      setChangeImpacts(await listChangeImpacts(impactPolicyFilter.trim() || undefined, limitNum));
      setChangeImpactsLoaded(true);
    } catch (err) {
      onError(formatApiError(err, "Không thể tải báo cáo tác động thay đổi."));
    } finally {
      setChangeImpactsLoading(false);
    }
  }, [impactLimit, impactPolicyFilter, onError]);

  useEffect(() => {
    void loadSnapshotAge();
    void loadSummary();
    void loadEmergencyState();
    void loadChangeImpacts();
  }, [loadSnapshotAge, loadSummary, loadEmergencyState, loadChangeImpacts]);

  // Live 5m cache cleanup countdown while an instant withdrawal purge is pending completion
  const purgePending = Boolean(
    withdrawResult && !withdrawResult.cache_purge_completed_at && withdrawStartedAtMs !== null
  );
  useEffect(() => {
    if (!purgePending) return;
    const timer = window.setInterval(() => setCountdownNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [purgePending]);

  const openConfirm = (kind: Exclude<ConfirmKind, null>) => {
    setConfirmError(null);
    setConfirmKind(kind);
  };

  async function executeLifecycleTransition() {
    setTransitionBusy(true);
    try {
      const res = await transitionPolicyLifecycle(lifecycleVersionId.trim(), {
        target_status: lifecycleTargetStatus,
        reason: lifecycleReason.trim(),
      });
      setLifecycleVersionId("");
      setLifecycleReason("");
      setConfirmKind(null);
      onSuccess(
        `Đã chuyển phiên bản ${res.policy_version_id} từ ${res.previous_status} sang ${res.current_status}.`
      );
      void loadChangeImpacts();
    } catch (err) {
      const msg = formatApiError(err, "Không thể chuyển trạng thái vòng đời chính sách.");
      setConfirmError(msg);
      onError(msg);
    } finally {
      setTransitionBusy(false);
    }
  }

  async function handleLifecycleTransition() {
    if (!lifecycleVersionId.trim()) return onError("Vui lòng nhập Mã phiên bản chính sách.");
    if (lifecycleReason.trim().length < 3) return onError("Lý do chuyển trạng thái tối thiểu 3 ký tự.");
    if (lifecycleTargetStatus === "withdrawn") return openConfirm("lifecycle_withdraw");
    await executeLifecycleTransition();
  }

  async function handleConfirmSubmit() {
    if (!confirmKind) return;
    setConfirmBusy(true);
    setConfirmError(null);
    try {
      if (confirmKind === "reindex") {
        const res = await reindexEmbeddings(forceReindex);
        setConfirmKind(null);
        onSuccess(res.message);
        await loadSummary();
      } else if (confirmKind === "lifecycle_withdraw") {
        await executeLifecycleTransition();
      } else if (confirmKind === "instant_withdraw") {
        const res = await withdrawPolicyImmediately(withdrawVersionId.trim(), withdrawReason.trim());
        setWithdrawResult(res);
        setWithdrawStartedAtMs(Date.now());
        setCountdownNowMs(Date.now());
        setWithdrawVersionId("");
        setWithdrawReason("");
        setConfirmKind(null);
        onSuccess(
          `Đã rút hồi tức thì ${res.policy_version_id} (stale: ${res.stale_answers_marked}).`
        );
        void loadChangeImpacts();
      } else if (confirmKind === "emergency") {
        const updated = await setEmergencyDisable({
          disabled: !(emergencyState?.disabled ?? false),
          reason: emergencyReason.trim(),
        });
        setEmergencyState(updated);
        setEmergencyReason("");
        setConfirmKind(null);
        if (typeof window !== "undefined") window.dispatchEvent(new Event("ckpa-emergency-change"));
        onSuccess(
          updated.disabled
            ? "Đã bật chế độ tạm khóa khẩn cấp (OPS 05)."
            : "Đã tắt chế độ tạm khóa khẩn cấp."
        );
      }
    } catch (err) {
      const msg = formatApiError(err, "Không thể thực hiện thao tác quản trị.");
      setConfirmError(msg);
      onError(msg);
    } finally {
      setConfirmBusy(false);
    }
  }

  const slaMet =
    withdrawResult &&
    typeof withdrawResult.end_to_end_duration_seconds === "number" &&
    withdrawResult.end_to_end_duration_seconds <= withdrawResult.cache_purge_deadline_seconds;

  const deadlineSeconds = withdrawResult?.cache_purge_deadline_seconds ?? summary?.cache_withdrawal_max_seconds ?? 300;
  const elapsedPurgeSec =
    withdrawStartedAtMs !== null ? (countdownNowMs - withdrawStartedAtMs) / 1000 : 0;
  const remainingPurgeSec = Math.max(0, deadlineSeconds - elapsedPurgeSec);

  const isEnablingEmergency = !(emergencyState?.disabled ?? false);
  const confirmConfig =
    confirmKind === "reindex"
      ? {
          title: "Xác nhận tái lập chỉ mục vector pgvector",
          description: forceReindex
            ? "Chế độ FORCE đang bật: tạo lại embedding cho toàn bộ đoạn văn đang hiệu lực."
            : "Lập chỉ mục cho các đoạn văn chưa có vector embedding.",
          confirmLabel: "Chạy tái lập chỉ mục",
          tone: "primary" as const,
          check: undefined,
        }
      : confirmKind === "lifecycle_withdraw"
        ? {
            title: `Xác nhận thu hồi: ${lifecycleVersionId.trim()}`,
            description:
              "Chuyển sang withdrawn sẽ vô hiệu hóa phiên bản và đánh dấu stale các câu trả lời liên quan.",
            confirmLabel: "Xác nhận chuyển sang withdrawn",
            tone: "danger" as const,
            check: "Tôi xác nhận muốn thu hồi phiên bản chính sách này.",
          }
        : confirmKind === "instant_withdraw"
          ? {
              title: `Rút hồi tức thì: ${withdrawVersionId.trim()}`,
              description:
                "Thao tác KNW 04 sẽ lập tức thu hồi phiên bản, dọn cache ≤ 300s (5 phút) và ghi báo cáo tác động.",
              confirmLabel: "Xác nhận rút hồi tức thì",
              tone: "danger" as const,
              check: "Tôi hiểu thao tác rút hồi tức thì sẽ chặn mọi trích dẫn từ phiên bản này.",
            }
          : {
              title: isEnablingEmergency
                ? "Bật chế độ tạm khóa khẩn cấp (OPS 05)"
                : "Tắt chế độ tạm khóa khẩn cấp",
              description: isEnablingEmergency
                ? "Chặn fail-closed mọi hỏi đáp AI; nhân viên chuyển sang tra cứu thủ công và tải CSV dự phòng."
                : "Khôi phục luồng trả lời Trợ lý AI cho toàn bộ nhân viên.",
              confirmLabel: isEnablingEmergency ? "Kích hoạt tạm khóa" : "Khôi phục hệ thống",
              tone: isEnablingEmergency ? ("danger" as const) : ("primary" as const),
              check:
                "Tôi xác nhận đã thông báo bộ phận vận hành và hiểu tác động tới toàn bộ nhân viên.",
            };

  return (
    <VStack gap={4} data-testid="ops-lifecycle-panel">
      {/* === Section 1: Daily Telemetry & pgvector Batch Operations === */}
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <Text size="xsm" weight="semibold" color="secondary">
            VẬN HÀNH HẰNG NGÀY · BẢN CHỤP &amp; CHỈ MỤC VECTOR
          </Text>
          <HStack gap={2} align="center">
            <CalmPulseDot
              color={
                snapshotAge?.is_stale
                  ? "var(--ckpa-status-hold-fg)"
                  : "var(--ckpa-status-effective-fg)"
              }
              label="Trạng thái giám sát tuổi bản chụp"
            />
            <Text size="xsm" color="secondary" hasTabularNumbers>
              {snapshotAge?.snapshot_age_hours != null
                ? `Snapshot age: ${snapshotAge.snapshot_age_hours.toFixed(1)} giờ`
                : "Snapshot age: chưa ghi nhận"}
            </Text>
          </HStack>
        </HStack>

        <Grid columns={{ minWidth: 300 }} gap={4}>
          <Card padding={4} className="ckpa-precision-card">
            <VStack gap={3}>
              <HStack justify="between" align="center" gap={2}>
                <Heading level={2}>Độ mới bản chụp kho tri thức</Heading>
                <IconButton
                  label="Làm mới độ mới bản chụp"
                  tooltip="Làm mới độ mới bản chụp"
                  icon={<Icon icon={RefreshIcon} />}
                  size="sm"
                  variant="secondary"
                  isLoading={snapshotLoading}
                  onClick={() => void loadSnapshotAge()}
                />
              </HStack>
              {snapshotLoading && !snapshotAge ? (
                <SkeletonCard lines={2} label="Đang tải độ mới bản chụp" />
              ) : snapshotAge ? (
                <Grid columns={{ minWidth: 145 }} gap={2}>
                  <Card variant="muted" padding={3}>
                    <VStack gap={1.5}>
                      <Text size="xsm" weight="semibold" color="secondary">
                        Trạng thái
                      </Text>
                      <StatusBadge
                        variant={snapshotAge.is_stale ? "hold" : "effective"}
                        label={snapshotAge.is_stale ? "Cần cập nhật" : "Còn mới"}
                      />
                      <Text size="xsm" color="secondary" hasTabularNumbers>
                        Ngưỡng: {snapshotAge.staleness_threshold_hours} giờ
                      </Text>
                    </VStack>
                  </Card>
                  <Card variant="muted" padding={3}>
                    <VStack gap={1.5}>
                      <HStack gap={1.5} align="center">
                        <CalmPulseDot
                          color={
                            snapshotAge.is_stale
                              ? "var(--ckpa-status-hold-fg)"
                              : "var(--ckpa-status-effective-fg)"
                          }
                          label="Nhịp theo dõi bản chụp"
                        />
                        <Text size="xsm" weight="semibold" color="secondary">
                          Tuổi bản chụp
                        </Text>
                      </HStack>
                      <Heading level={3}>
                        {snapshotAge.snapshot_age_hours != null ? (
                          <span className="tabular-nums">
                            <AnimatedNumber value={snapshotAge.snapshot_age_hours} decimals={1} /> giờ
                          </span>
                        ) : (
                          "Chưa có"
                        )}
                      </Heading>
                      <Text size="xsm" color="secondary" hasTabularNumbers>
                        {snapshotAge.last_successful_import_at
                          ? formatVnDateTime(snapshotAge.last_successful_import_at)
                          : "Chưa có đợt nhập"}
                      </Text>
                    </VStack>
                  </Card>
                </Grid>
              ) : (
                <EmptyState title="Chưa có dữ liệu độ mới" description="Nhấn làm mới để kiểm tra." />
              )}
            </VStack>
          </Card>

          <Card padding={4} data-testid="ops-summary-card" className="ckpa-precision-card">
            <VStack gap={3}>
              <HStack justify="between" align="center" gap={2}>
                <Heading level={2}>Tổng quan vận hành &amp; pgvector</Heading>
                <IconButton
                  label="Làm mới tổng quan vận hành"
                  tooltip="Làm mới tổng quan vận hành"
                  icon={<Icon icon={RefreshIcon} />}
                  size="sm"
                  variant="secondary"
                  isLoading={summaryLoading}
                  onClick={() => void loadSummary()}
                />
              </HStack>
              {summaryLoading && !summary ? (
                <SkeletonCard lines={2} label="Đang tải tổng quan vận hành" />
              ) : summary ? (
                <VStack gap={3}>
                  <Grid columns={{ minWidth: 155 }} gap={2}>
                    <Card variant="muted" padding={3}>
                      <VStack gap={1}>
                        <Text size="xsm" color="secondary" weight="semibold">
                          Độ phủ pgvector
                        </Text>
                        <Heading level={3}>
                          <span className="tabular-nums">
                            <AnimatedNumber value={summary.indexed_passages_count ?? 0} /> /{" "}
                            {summary.active_passages_count ?? 0}
                          </span>
                        </Heading>
                        <Text size="xsm" color="secondary">
                          {summary.embedding_provider_configured ? "Embedding OK" : "Chưa cấu hình"}
                        </Text>
                      </VStack>
                    </Card>
                    <Card variant="muted" padding={3}>
                      <VStack gap={1}>
                        <Text size="xsm" color="secondary" weight="semibold">
                          Trần kho &amp; SLA rút hồi
                        </Text>
                        <Text weight="semibold" size="sm" hasTabularNumbers>
                          {summary.corpus_max_documents} tài liệu · {summary.corpus_max_passages} đoạn
                        </Text>
                        <Text size="xsm" color="secondary" hasTabularNumbers>
                          SLA ≤ {summary.cache_withdrawal_max_seconds}s · {summary.timezone}
                        </Text>
                      </VStack>
                    </Card>
                  </Grid>
                  {canReindexEmbeddings && (
                    <HStack justify="between" align="center" wrap="wrap" gap={3}>
                      <Switch
                        ref={forceSwitchRef}
                        label="Tái lập toàn bộ (force)"
                        value={forceReindex}
                        onChange={setForceReindex}
                        size="sm"
                      />
                      <Button
                        label="Tái lập chỉ mục vector"
                        variant="secondary"
                        size="sm"
                        isDisabled={confirmBusy}
                        onClick={() => openConfirm("reindex")}
                      />
                    </HStack>
                  )}
                </VStack>
              ) : (
                <EmptyState title="Chưa có dữ liệu tổng quan" description="Nhấn làm mới để tải." />
              )}
            </VStack>
          </Card>
        </Grid>
      </VStack>

      {/* === Section 2: 7-State Policy Publication Lifecycle Strip (KNW-03) === */}
      <Card padding={4} className="ckpa-precision-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <VStack gap={0.5}>
              <Heading level={2}>Vòng đời xuất bản 7 trạng thái (KNW 03)</Heading>
              <Text size="xsm" color="secondary">
                {canManagePolicies
                  ? "Nhấn vào một trạng thái để chọn nhanh đích chuyển trong biểu mẫu KNW 03 bên dưới."
                  : "Chuẩn kiểm soát vòng đời chính sách SongNhat CKPA."}
              </Text>
            </VStack>
            <Token label="7 trạng thái chuẩn" size="sm" />
          </HStack>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              gap: "8px",
            }}
          >
            {SEVEN_LIFECYCLE_STATES.map((state, idx) => {
              const isSelected = canManagePolicies && lifecycleTargetStatus === state;
              const badge = (
                <StatusBadge
                  variant={state}
                  label={`${state} · ${LIFECYCLE_LABELS_VI[state]}`}
                />
              );
              return (
                <div
                  key={state}
                  style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}
                >
                  {canManagePolicies ? (
                    <button
                      type="button"
                      onClick={() => setLifecycleTargetStatus(state)}
                      aria-pressed={isSelected}
                      style={{
                        border: isSelected
                          ? "2px solid var(--ckpa-accent)"
                          : "1px solid transparent",
                        background: "transparent",
                        borderRadius: "999px",
                        padding: "2px",
                        cursor: "pointer",
                      }}
                    >
                      {badge}
                    </button>
                  ) : (
                    badge
                  )}
                  {idx < SEVEN_LIFECYCLE_STATES.length - 1 && (
                    <ChevronRightIcon
                      width={13}
                      height={13}
                      style={{ color: "var(--ckpa-text-muted)", flexShrink: 0 }}
                    />
                  )}
                </div>
              );
            })}
          </div>

          {canManagePolicies && (
            <div
              style={{
                paddingTop: "12px",
                borderTop: "1px solid var(--ckpa-border-hairline)",
              }}
            >
              <Grid columns={{ minWidth: 210 }} gap={3} style={{ alignItems: "end" }}>
                <TextInput
                  label="Mã phiên bản chính sách (policy_version_id)"
                  placeholder="vd: PVER-2026-001"
                  value={lifecycleVersionId}
                  onChange={setLifecycleVersionId}
                />
                <Selector
                  label="Trạng thái đích (7+2)"
                  options={LIFECYCLE_STATUS_OPTIONS}
                  value={lifecycleTargetStatus}
                  onChange={(val) => setLifecycleTargetStatus(val as PolicyLifecycleStatus)}
                />
                <TextInput
                  label="Lý do chuyển trạng thái"
                  placeholder="Tối thiểu 3 ký tự..."
                  value={lifecycleReason}
                  onChange={setLifecycleReason}
                />
              </Grid>
              <div style={{ marginTop: "12px", display: "flex", justifyContent: "flex-end" }}>
                <Button
                  label={transitionBusy ? "Đang chuyển..." : "Chuyển trạng thái"}
                  variant="primary"
                  size="sm"
                  isLoading={transitionBusy}
                  onClick={() => void handleLifecycleTransition()}
                />
              </div>
            </div>
          )}
        </VStack>
      </Card>

      {/* === Section 3: Isolated Emergency Operations Zone (KNW-04 & OPS-05 / SEC-05) === */}
      <div
        style={{
          padding: "16px",
          borderRadius: "12px",
          backgroundColor: "var(--ckpa-status-withdrawn-bg)",
          border: "1px solid var(--ckpa-status-withdrawn-border)",
          display: "flex",
          flexDirection: "column",
          gap: "12px",
        }}
      >
        <HStack justify="between" align="center" wrap="wrap" gap={2}>
          <HStack gap={2} align="center" wrap="wrap">
            <ShieldAlertIcon
              width={18}
              height={18}
              style={{ color: "var(--ckpa-status-withdrawn-fg)", flexShrink: 0 }}
            />
            <Text size="xsm" weight="semibold">
              VÙNG THAO TÁC KHẨN CẤP · TÁCH BIỆT KHỎI VẬN HÀNH HẰNG NGÀY (KNW 04 · OPS 05 · SEC 05)
            </Text>
          </HStack>
          <HStack gap={2} align="center" wrap="wrap">
            <CalmPulseDot
              color={
                emergencyState?.disabled
                  ? "var(--ckpa-status-withdrawn-fg)"
                  : "var(--ckpa-status-effective-fg)"
              }
              label="Trạng thái đồng bộ authoritative sync"
            />
            <Text size="xsm" color="secondary" hasTabularNumbers>
              Authoritative sync: {emergencyState?.source ?? "đang đồng bộ"} · Dọn cache: 5 phút (≤{" "}
              {summary?.cache_withdrawal_max_seconds ?? 300}s)
            </Text>
          </HStack>
        </HStack>

        <Grid columns={{ minWidth: 300 }} gap={3}>
          {/* Emergency Disable Card (OPS-05) */}
          <Card
            padding={4}
            data-testid="emergency-disable-card"
            style={{
              backgroundColor: "var(--ckpa-surface-base)",
              border: "1px solid var(--ckpa-status-withdrawn-border)",
            }}
          >
            <VStack gap={3}>
              <HStack justify="between" align="center" gap={2}>
                <HStack gap={2} align="center" wrap="wrap">
                  <Heading level={2}>Tạm khóa khẩn cấp (OPS 05)</Heading>
                  {emergencyState && (
                    <StatusBadge
                      variant={emergencyState.disabled ? "withdrawn" : "effective"}
                      label={emergencyState.disabled ? "Đang tạm khóa" : "Hoạt động bình thường"}
                    />
                  )}
                </HStack>
                <IconButton
                  label="Làm mới trạng thái khẩn cấp"
                  tooltip="Làm mới trạng thái khẩn cấp"
                  icon={<Icon icon={RefreshIcon} />}
                  size="sm"
                  variant="secondary"
                  isLoading={emergencyLoading}
                  onClick={() => void loadEmergencyState()}
                />
              </HStack>

              {emergencyState?.disabled && (
                <Banner
                  status="error"
                  collapsible={false}
                  title="Trợ lý AI đang ở chế độ tạm khóa khẩn cấp"
                  description={`Lý do: ${emergencyState.reason || "Không có ghi chú"} · Dự phòng: ${emergencyState.fallback_mode} · ${emergencyState.updated_at_vn ? formatVnDateTime(emergencyState.updated_at_vn) : "—"}`}
                />
              )}

              {canManagePolicies ? (
                <VStack gap={3}>
                  <TextInput
                    label="Lý do bật/tắt tạm khóa khẩn cấp"
                    placeholder="Tối thiểu 5 ký tự (kiểm toán SEC 08)..."
                    value={emergencyReason}
                    onChange={setEmergencyReason}
                  />
                  <HStack justify="end">
                    <Button
                      label={
                        emergencyState?.disabled ? "Tắt tạm khóa khẩn cấp" : "Bật tạm khóa khẩn cấp"
                      }
                      variant={emergencyState?.disabled ? "primary" : "destructive"}
                      size="sm"
                      data-testid="emergency-toggle-btn"
                      isDisabled={confirmBusy}
                      onClick={() => {
                        if (emergencyReason.trim().length < 5) {
                          onError("Lý do thay đổi chế độ tạm khóa khẩn cấp tối thiểu 5 ký tự.");
                          return;
                        }
                        openConfirm("emergency");
                      }}
                    />
                  </HStack>
                </VStack>
              ) : (
                <Text size="sm" color="secondary">
                  Chế độ chỉ đọc — chỉ policy_owner hoặc administrator được bật/tắt khóa khẩn cấp.
                </Text>
              )}
            </VStack>
          </Card>

          {/* Instant Withdrawal Card (KNW-04) */}
          {canManagePolicies && (
            <Card
              padding={4}
              style={{
                backgroundColor: "var(--ckpa-surface-base)",
                border: "1px solid var(--ckpa-status-withdrawn-border)",
              }}
            >
              <VStack gap={3}>
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <Heading level={2}>Rút hồi tức thì (KNW 04 · SLA ≤ 300s)</Heading>
                  <StatusBadge variant="withdrawn" label="5m cache cleanup" dot={false} />
                </HStack>
                <TextInput
                  label="Mã phiên bản chính sách cần rút hồi"
                  placeholder="vd: PVER-2026-001"
                  value={withdrawVersionId}
                  onChange={setWithdrawVersionId}
                />
                <TextInput
                  label="Lý do rút hồi khẩn cấp"
                  placeholder="Tối thiểu 5 ký tự..."
                  value={withdrawReason}
                  onChange={setWithdrawReason}
                />
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <HStack gap={1.5} align="center">
                    <ClockIcon
                      width={14}
                      height={14}
                      style={{ color: "var(--ckpa-status-withdrawn-fg)" }}
                    />
                    <Text size="xsm" color="secondary" hasTabularNumbers>
                      Đánh dấu stale tức thời &amp; dọn cache ≤ 5 phút
                    </Text>
                  </HStack>
                  <Button
                    label="Rút hồi tức thì"
                    variant="destructive"
                    size="sm"
                    data-testid="instant-withdraw-btn"
                    isDisabled={confirmBusy}
                    onClick={() => {
                      if (!withdrawVersionId.trim())
                        return onError("Vui lòng nhập Mã phiên bản cần rút hồi.");
                      if (withdrawReason.trim().length < 5)
                        return onError("Lý do rút hồi tối thiểu 5 ký tự.");
                      openConfirm("instant_withdraw");
                    }}
                  />
                </HStack>

                {withdrawResult && (
                  <Card variant="muted" padding={3} data-testid="withdraw-sla-card">
                    <VStack gap={2}>
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <Text weight="semibold" size="sm">
                          SLA Rút hồi: <Code>{withdrawResult.policy_version_id}</Code>
                        </Text>
                        <StatusBadge
                          variant={slaMet ? "effective" : "hold"}
                          label={
                            slaMet
                              ? "Đạt SLA ≤ 300s"
                              : purgePending
                                ? `Dọn cache: ${formatCountdown(remainingPurgeSec)}`
                                : "Đã ghi nhận"
                          }
                        />
                      </HStack>
                      <Grid columns={{ minWidth: 140 }} gap={1.5}>
                        <Text size="xsm" hasTabularNumbers>
                          Hạn mức: <Code>{withdrawResult.cache_purge_deadline_seconds}s</Code>
                        </Text>
                        <Text size="xsm" hasTabularNumbers>
                          Dọn cache:{" "}
                          <Code>{fmtSec(withdrawResult.cache_purge_duration_seconds)}</Code>
                        </Text>
                        <Text size="xsm" hasTabularNumbers>
                          Worker: <Code>{fmtSec(withdrawResult.worker_duration_seconds)}</Code>
                        </Text>
                        <Text size="xsm" hasTabularNumbers>
                          Tổng E2E:{" "}
                          <Code>{fmtSec(withdrawResult.end_to_end_duration_seconds)}</Code>
                        </Text>
                        <Text size="xsm">
                          Nguồn sync: <Code>{withdrawResult.cache_purge_source ?? "—"}</Code>
                        </Text>
                        <Text size="xsm">
                          Báo cáo: <Code>{withdrawResult.change_impact_report_id}</Code>
                        </Text>
                      </Grid>
                      <Text size="xsm" color="secondary" hasTabularNumbers>
                        Câu trả lời Stale:{" "}
                        <AnimatedNumber value={withdrawResult.stale_answers_marked} />
                        {withdrawResult.cache_purge_completed_at
                          ? ` · Hoàn tất: ${formatVnDateTime(withdrawResult.cache_purge_completed_at)}`
                          : ` · Đang đồng bộ hạn ${formatCountdown(remainingPurgeSec)}`}
                      </Text>
                    </VStack>
                  </Card>
                )}
              </VStack>
            </Card>
          )}
        </Grid>
      </div>

      {/* === Section 4: Change Impact Report Table (KNW-04) === */}
      <Card padding={4} className="ckpa-precision-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Báo cáo tác động thay đổi (KNW 04)</Heading>
            <IconButton
              label="Làm mới báo cáo tác động"
              tooltip="Làm mới báo cáo tác động"
              icon={<Icon icon={RefreshIcon} />}
              size="sm"
              variant="secondary"
              isLoading={changeImpactsLoading}
              onClick={() => void loadChangeImpacts()}
            />
          </HStack>
          <HStack gap={3} align="end" wrap="wrap">
            <TextInput
              label="Lọc theo policy_version_id"
              placeholder="Để trống để xem tất cả..."
              value={impactPolicyFilter}
              onChange={setImpactPolicyFilter}
              width="260px"
            />
            <Selector
              label="Giới hạn"
              options={CHANGE_IMPACT_LIMIT_OPTIONS}
              value={impactLimit}
              onChange={setImpactLimit}
            />
            <Button
              label="Áp dụng lọc"
              variant="secondary"
              size="sm"
              isLoading={changeImpactsLoading}
              onClick={() => void loadChangeImpacts()}
            />
          </HStack>
          {changeImpactsLoading && !changeImpactsLoaded ? (
            <SkeletonTable rows={4} columns={5} label="Đang tải báo cáo tác động" />
          ) : changeImpacts.length === 0 ? (
            <EmptyState
              title="Chưa có báo cáo tác động"
              description="Chưa ghi nhận thay đổi vòng đời hoặc rút hồi nào khớp bộ lọc."
            />
          ) : (
            <ScrollableArea axis="inline" label="Bảng báo cáo tác động thay đổi">
              <Table hasHover isStriped>
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Thời điểm ghi nhận (VN)</TableHeaderCell>
                    <TableHeaderCell>Sự kiện</TableHeaderCell>
                    <TableHeaderCell>Liên kết phiên bản / Thay thế</TableHeaderCell>
                    <TableHeaderCell>Stale</TableHeaderCell>
                    <TableHeaderCell>Lý do &amp; Tác nhân</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {changeImpacts.map((item) => {
                    const variant = mapEventToVariant(item.event_type);
                    return (
                      <TableRow key={item.id}>
                        <TableCell>
                          <span className="tabular-nums">{formatVnDateTime(item.created_at)}</span>
                        </TableCell>
                        <TableCell>
                          {variant ? (
                            <StatusBadge variant={variant} label={item.event_type} />
                          ) : (
                            <Token label={item.event_type} size="sm" />
                          )}
                        </TableCell>
                        <TableCell>
                          <HStack gap={1} align="center" wrap="wrap">
                            {item.document_version_id && <Code>{item.document_version_id}</Code>}
                            {item.document_version_id && item.policy_version_id && (
                              <ArrowRightIcon
                                width={12}
                                height={12}
                                style={{ color: "var(--ckpa-text-muted)" }}
                              />
                            )}
                            <Code>{item.policy_version_id ?? item.source_id ?? "—"}</Code>
                          </HStack>
                        </TableCell>
                        <TableCell>
                          <span className="tabular-nums">{item.stale_answers_marked}</span>
                        </TableCell>
                        <TableCell>
                          <VStack gap={0.5}>
                            <Text size="sm">{item.reason}</Text>
                            <Text size="xsm" color="secondary" hasTabularNumbers>
                              Tác nhân: {item.actor_id ?? "system"} · {item.id}
                            </Text>
                          </VStack>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </ScrollableArea>
          )}
        </VStack>
      </Card>

      <ConfirmDialog
        open={confirmKind !== null}
        title={confirmConfig.title}
        description={confirmConfig.description}
        confirmLabel={confirmConfig.confirmLabel}
        tone={confirmConfig.tone}
        requireCheckLabel={confirmConfig.check}
        busy={confirmBusy}
        errorMessage={confirmError}
        onCancel={() => !confirmBusy && setConfirmKind(null)}
        onConfirm={handleConfirmSubmit}
      />
    </VStack>
  );
}
