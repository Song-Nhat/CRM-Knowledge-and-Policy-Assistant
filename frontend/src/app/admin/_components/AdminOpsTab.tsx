"use client";

import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { FileInput } from "@astryxdesign/core/FileInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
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
import { VStack } from "@astryxdesign/core/VStack";

import { EmptyState } from "../../../components/ui/EmptyState";
import { SkeletonCard } from "../../../components/ui/Skeleton";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import {
  formatApiError,
  getAdminOpsSummary,
  getSnapshotAge,
  importCsvBatch,
  listChangeImpacts,
  listQuarantineItems,
  reindexEmbeddings,
  transitionPolicyLifecycle,
  withdrawPolicyImmediately,
} from "../../../lib/api";
import { formatVnDateTime } from "../../../lib/format";
import type {
  AdminOpsSummary,
  ChangeImpactReportItem,
  CsvValidationReport,
  PolicyLifecycleStatus,
  QuarantineItem,
  SnapshotAgeResponse,
} from "../../../types/answer";
import { AdminKpiCard, type AdminConfirmRequest } from "./AdminEmergencyEffortTabs";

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

const TABULAR_NOWRAP_STYLE = {
  fontVariantNumeric: "tabular-nums",
  whiteSpace: "nowrap",
} as const;

const CLAMP_REASON_STYLE = {
  maxWidth: "32ch",
  whiteSpace: "normal",
} as const;

// Solid error tokens ensure crisp button boundary inside <Card variant="red">.
const SOLID_DESTRUCTIVE_STYLE = {
  backgroundColor: "var(--color-error)",
  color: "var(--color-on-error)",
  border: "1px solid var(--color-error)",
} as const;

interface AdminOpsTabProps {
  canManagePolicies: boolean;
  canReindexEmbeddings: boolean;
  onReportSuccess: (msg: string) => void;
  onReportError: (msg: string) => void;
  onClearError?: () => void;
  onRequestConfirm: (action: AdminConfirmRequest) => void;
}

export default function AdminOpsTab({
  canManagePolicies,
  canReindexEmbeddings,
  onReportSuccess,
  onReportError,
  onClearError,
  onRequestConfirm,
}: AdminOpsTabProps) {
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
  const [quarantineLoading, setQuarantineLoading] = useState(false);

  const [lifecycleVersionId, setLifecycleVersionId] = useState("");
  const [lifecycleTargetStatus, setLifecycleTargetStatus] =
    useState<PolicyLifecycleStatus>("owner_reviewed");
  const [lifecycleReason, setLifecycleReason] = useState("");
  const [transitionBusy, setTransitionBusy] = useState(false);

  const [changeImpacts, setChangeImpacts] = useState<ChangeImpactReportItem[]>([]);
  const [changeImpactsLoaded, setChangeImpactsLoaded] = useState(false);
  const [impactsLoading, setImpactsLoading] = useState(false);

  const [withdrawVersionId, setWithdrawVersionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");

  const mountedRef = useRef(true);
  const snapshotSeqRef = useRef(0);
  const summarySeqRef = useRef(0);
  const quarantineSeqRef = useRef(0);
  const impactsSeqRef = useRef(0);

  const fetchSnapshotAge = useCallback(
    async (options?: { reportOnError?: boolean; clearError?: boolean }) => {
      const seq = ++snapshotSeqRef.current;
      if (options?.clearError) onClearError?.();
      setSnapshotLoading(true);
      try {
        const data = await getSnapshotAge();
        if (!mountedRef.current || seq !== snapshotSeqRef.current) return;
        setSnapshotAge(data);
      } catch (err) {
        if (!mountedRef.current || seq !== snapshotSeqRef.current) return;
        if (options?.reportOnError) {
          onReportError(formatApiError(err, "Không thể cập nhật độ mới dữ liệu."));
        }
      } finally {
        if (mountedRef.current && seq === snapshotSeqRef.current) {
          setSnapshotLoading(false);
        }
      }
    },
    [onClearError, onReportError]
  );

  const fetchSummary = useCallback(
    async (options?: { reportOnError?: boolean; clearError?: boolean }) => {
      const seq = ++summarySeqRef.current;
      if (options?.clearError) onClearError?.();
      setSummaryLoading(true);
      try {
        const data = await getAdminOpsSummary();
        if (!mountedRef.current || seq !== summarySeqRef.current) return;
        setSummary(data);
      } catch (err) {
        if (!mountedRef.current || seq !== summarySeqRef.current) return;
        if (options?.reportOnError) {
          onReportError(formatApiError(err, "Không thể tải cấu hình vận hành."));
        }
      } finally {
        if (mountedRef.current && seq === summarySeqRef.current) {
          setSummaryLoading(false);
        }
      }
    },
    [onClearError, onReportError]
  );

  const fetchQuarantine = useCallback(
    async (options?: { reportOnError?: boolean; clearError?: boolean }) => {
      const seq = ++quarantineSeqRef.current;
      if (options?.clearError) onClearError?.();
      setQuarantineLoading(true);
      try {
        const items = await listQuarantineItems();
        if (!mountedRef.current || seq !== quarantineSeqRef.current) return;
        setQuarantine(items);
        setQuarantineLoaded(true);
      } catch (err) {
        if (!mountedRef.current || seq !== quarantineSeqRef.current) return;
        if (options?.reportOnError) {
          onReportError(formatApiError(err, "Không thể tải danh sách cách ly."));
        } else {
          setQuarantineLoaded(true);
        }
      } finally {
        if (mountedRef.current && seq === quarantineSeqRef.current) {
          setQuarantineLoading(false);
        }
      }
    },
    [onClearError, onReportError]
  );

  const loadChangeImpacts = useCallback(async () => {
    const seq = ++impactsSeqRef.current;
    onClearError?.();
    setImpactsLoading(true);
    try {
      const items = await listChangeImpacts();
      if (!mountedRef.current || seq !== impactsSeqRef.current) return;
      setChangeImpacts(items);
      setChangeImpactsLoaded(true);
    } catch (err) {
      if (!mountedRef.current || seq !== impactsSeqRef.current) return;
      onReportError(formatApiError(err, "Không thể tải báo cáo tác động thay đổi."));
    } finally {
      if (mountedRef.current && seq === impactsSeqRef.current) {
        setImpactsLoading(false);
      }
    }
  }, [onClearError, onReportError]);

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

  // Parallel initial fetches for Tab 1 (mounted only for Ops roles); bump seq refs on unmount.
  useEffect(() => {
    mountedRef.current = true;
    void fetchSnapshotAge({ reportOnError: false });
    void fetchSummary({ reportOnError: false });
    void fetchQuarantine({ reportOnError: false });
    return () => {
      mountedRef.current = false;
      snapshotSeqRef.current += 1;
      summarySeqRef.current += 1;
      quarantineSeqRef.current += 1;
      impactsSeqRef.current += 1;
    };
  }, [fetchSnapshotAge, fetchSummary, fetchQuarantine]);

  function requestReindexEmbeddings() {
    onClearError?.();
    onRequestConfirm({
      kind: "reindex",
      title: "Xác nhận đồng bộ lại chỉ mục Vector (pgvector)",
      description:
        "Hệ thống sẽ gửi các phiên bản tài liệu đang hiệu lực nhưng chưa có vector embedding vào hàng đợi worker để lập chỉ mục.",
      tone: "primary",
      confirmLabel: "Xác nhận đồng bộ",
      errorFallback: "Không thể gửi yêu cầu đồng bộ vector pgvector.",
      execute: async () => {
        const res = await reindexEmbeddings();
        onReportSuccess(res.message);
        if (mountedRef.current) {
          await fetchSummary({ reportOnError: true, clearError: false });
        }
      },
    });
  }

  function selectCsvUploadFile(target: "csv" | "manifest", files: File | File[] | null) {
    const file = Array.isArray(files) ? (files[0] ?? null) : files;
    if (!file) {
      if (target === "csv") setCsvFile(null);
      else setManifestFile(null);
      return;
    }
    if (!file.name.toLowerCase().endsWith(".csv")) {
      onReportError("Chỉ hỗ trợ tệp định dạng .csv.");
      return;
    }
    onClearError?.();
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
    onClearError?.();
    if (!csvFile || !manifestFile || !idempotencyKey.trim()) {
      onReportError(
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
      if (!mountedRef.current) return;
      setImportReport(report);
      const sourceLabel =
        report.source_type === "passages" ? "Trích đoạn tài liệu" : "Trường dữ liệu quan trọng";
      const batchLabel =
        report.batch_type === "full_snapshot" ? "Toàn bộ (Snapshot)" : "Cập nhật bổ sung (Delta)";
      onReportSuccess(
        `Đã nhập ${sourceLabel} · ${batchLabel}: chấp nhận ${report.accepted_rows}/${report.received_rows} dòng, cách ly ${report.quarantined_rows} dòng.`
      );
      await Promise.all([
        fetchQuarantine({ reportOnError: true, clearError: false }),
        fetchSnapshotAge({ reportOnError: true, clearError: false }),
      ]);
    } catch (err) {
      if (!mountedRef.current) return;
      onReportError(formatApiError(err, "Không thể nhập dữ liệu CSV."));
    } finally {
      if (mountedRef.current) {
        setImportingCsv(false);
      }
    }
  }

  async function handleLifecycleTransition() {
    onClearError?.();
    const versionId = lifecycleVersionId.trim();
    const reason = lifecycleReason.trim();
    if (!versionId) {
      onReportError("Vui lòng nhập Mã phiên bản chính sách cần chuyển trạng thái.");
      return;
    }
    if (reason.length < 3) {
      onReportError("Lý do chuyển trạng thái phải có ít nhất 3 ký tự.");
      return;
    }
    if (lifecycleTargetStatus === "withdrawn") {
      onRequestConfirm({
        kind: "lifecycle_withdraw",
        title: "Xác nhận chuyển phiên bản sang trạng thái thu hồi",
        description: `Bạn sắp chuyển phiên bản ${versionId} sang trạng thái Đã thu hồi (withdrawn) với lý do "${reason}". Tài liệu sẽ bị loại khỏi tra cứu hiện hành và đánh dấu hết hiệu lực các câu trả lời liên quan.`,
        tone: "danger",
        requireCheckLabel: "Tôi xác nhận chuyển phiên bản này sang trạng thái thu hồi (withdrawn).",
        confirmLabel: "Xác nhận chuyển thu hồi",
        errorFallback: "Không thể chuyển trạng thái vòng đời chính sách.",
        execute: async () => {
          const res = await transitionPolicyLifecycle(versionId, {
            target_status: "withdrawn",
            reason,
          });
          if (mountedRef.current) {
            setLifecycleVersionId("");
            setLifecycleReason("");
          }
          onReportSuccess(
            `Đã chuyển phiên bản ${res.policy_version_id} từ ${res.previous_status} sang ${res.current_status}.`
          );
        },
      });
      return;
    }

    setTransitionBusy(true);
    try {
      const res = await transitionPolicyLifecycle(versionId, {
        target_status: lifecycleTargetStatus,
        reason,
      });
      if (!mountedRef.current) return;
      setLifecycleVersionId("");
      setLifecycleReason("");
      onReportSuccess(
        `Đã chuyển phiên bản ${res.policy_version_id} từ ${res.previous_status} sang ${res.current_status}.`
      );
    } catch (err) {
      if (!mountedRef.current) return;
      onReportError(formatApiError(err, "Không thể chuyển trạng thái vòng đời chính sách."));
    } finally {
      if (mountedRef.current) {
        setTransitionBusy(false);
      }
    }
  }

  function requestInstantWithdraw() {
    onClearError?.();
    const versionId = withdrawVersionId.trim();
    const reason = withdrawReason.trim();
    if (!versionId) {
      onReportError("Vui lòng nhập Mã phiên bản chính sách cần thu hồi.");
      return;
    }
    if (reason.length < 5) {
      onReportError("Lý do thu hồi phải có ít nhất 5 ký tự.");
      return;
    }
    onRequestConfirm({
      kind: "instant_withdraw",
      title: "Xác nhận thu hồi khẩn cấp chính sách",
      description: `Bạn sắp thu hồi ngay phiên bản ${versionId} với lý do "${reason}". Các câu trả lời liên quan sẽ bị đánh dấu hết hiệu lực và xóa bộ nhớ đệm trong tối đa 5 phút.`,
      tone: "danger",
      requireCheckLabel:
        "Tôi xác nhận thu hồi ngay phiên bản chính sách này và đã kiểm tra mã phiên bản.",
      confirmLabel: "Xác nhận thu hồi",
      errorFallback: "Không thể thu hồi chính sách.",
      execute: async () => {
        const result = await withdrawPolicyImmediately(versionId, reason);
        if (mountedRef.current) {
          setWithdrawVersionId("");
          setWithdrawReason("");
        }
        onReportSuccess(
          `Đã thu hồi ngay phiên bản ${versionId} (đánh dấu hết hiệu lực ${result.stale_answers_marked} câu trả lời liên quan).`
        );
      },
    });
  }

  const vectorFullyIndexed =
    (summary?.active_passages_count ?? 0) > 0 &&
    (summary?.indexed_passages_count ?? 0) >= (summary?.active_passages_count ?? 0);

  return (
    <VStack id="admin-panel-ops" role="tabpanel" aria-labelledby="admin-tab-ops" gap={4}>
      <Card padding={4} data-testid="snapshot-age-card">
        <VStack gap={4}>
          <HStack justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={2} textWrap="balance">
                Độ mới dữ liệu (Snapshot Age)
              </Heading>
              <Text size="sm" color="secondary" textWrap="pretty">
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
                onClick={() => void fetchSnapshotAge({ reportOnError: true, clearError: true })}
              />
            </HStack>
          </HStack>

          {snapshotLoading && !snapshotAge ? (
            <SkeletonCard lines={2} showHeader={false} label="Đang tải độ mới dữ liệu" />
          ) : snapshotAge ? (
            <Grid columns={{ minWidth: 200 }} gap={3}>
              <AdminKpiCard
                label="Tuổi dữ liệu hiện tại"
                value={
                  <Text size="lg" weight="bold" hasTabularNumbers>
                    {snapshotAge.snapshot_age_hours != null
                      ? `${snapshotAge.snapshot_age_hours} giờ`
                      : "Chưa có"}
                  </Text>
                }
                sub="Tính từ lô nhập gần nhất"
              />
              <AdminKpiCard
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
              <AdminKpiCard
                label="Lô nhập gần nhất"
                value={
                  <Code style={TABULAR_NOWRAP_STYLE}>
                    {formatVnDateTime(snapshotAge.last_successful_import_at)}
                  </Code>
                }
                sub="Thời gian hoàn tất đồng bộ"
              />
              <AdminKpiCard
                label="Ngưỡng cảnh báo"
                value={
                  <Text size="lg" weight="bold" hasTabularNumbers>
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
              onAction={() => void fetchSnapshotAge({ reportOnError: true, clearError: true })}
            />
          )}
        </VStack>
      </Card>

      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={2} textWrap="balance">
                Cấu hình vận hành
              </Heading>
              <Text size="sm" color="secondary" textWrap="pretty">
                Thông số giới hạn kho tài liệu, phiên đồng thời và chế độ kiểm duyệt trước khi trả
                lời.
              </Text>
            </VStack>
            <HStack gap={2} wrap="wrap">
              {canReindexEmbeddings && (
                <Button
                  label="Đồng bộ lại vector"
                  variant="secondary"
                  size="sm"
                  data-testid="reindex-embeddings-button"
                  onClick={requestReindexEmbeddings}
                />
              )}
              <Button
                label="Tải cấu hình vận hành"
                variant="secondary"
                size="sm"
                isDisabled={summaryLoading}
                isLoading={summaryLoading}
                onClick={() => void fetchSummary({ reportOnError: true, clearError: true })}
              />
            </HStack>
          </HStack>

          {summaryLoading && !summary ? (
            <SkeletonCard lines={2} showHeader={false} label="Đang tải cấu hình vận hành" />
          ) : summary ? (
            <Grid columns={{ minWidth: 200 }} gap={3}>
              <AdminKpiCard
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
              <AdminKpiCard
                label="Giới hạn kho tài liệu"
                value={
                  <Text size="base" weight="bold" hasTabularNumbers>
                    {summary.corpus_max_documents} tài liệu · {summary.corpus_max_passages} đoạn
                  </Text>
                }
                sub={`${summary.corpus_max_critical_fields} trường dữ liệu quan trọng`}
              />
              <AdminKpiCard
                label="Giới hạn vận hành"
                value={
                  <Text size="base" weight="bold" hasTabularNumbers>
                    {summary.pilot_max_named_users} người dùng
                  </Text>
                }
                sub={`${summary.pilot_max_concurrent_sessions} phiên đồng thời`}
              />
              <AdminKpiCard
                label="Thu hồi bộ nhớ đệm"
                value={
                  <Text size="base" weight="bold" hasTabularNumbers>
                    ≤ {Math.round(summary.cache_withdrawal_max_seconds / 60)} phút
                  </Text>
                }
                sub={`Ngưỡng cũ: > ${summary.snapshot_staleness_threshold_hours} giờ`}
              />
              <AdminKpiCard
                label="Độ phủ Vector (pgvector)"
                value={
                  <HStack gap={2} align="center" wrap="wrap">
                    <Text
                      size="base"
                      weight="bold"
                      hasTabularNumbers
                      data-testid="vector-coverage-value"
                    >
                      {summary.indexed_passages_count ?? 0} / {summary.active_passages_count ?? 0}
                    </Text>
                    <StatusBadge
                      tone={
                        summary.embedding_provider_configured === false
                          ? "warn"
                          : vectorFullyIndexed
                            ? "ok"
                            : "urgent"
                      }
                      label={
                        summary.embedding_provider_configured === false
                          ? "Chưa cấu hình provider"
                          : vectorFullyIndexed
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

      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={2} textWrap="balance">
                Nhập dữ liệu CSV &amp; Hàng đợi cách ly
              </Heading>
              <Text size="sm" color="secondary" textWrap="pretty">
                Nạp đồng bộ tệp CSV cùng Manifest đối chiếu nguồn (mặc định Toàn bộ Snapshot).
              </Text>
            </VStack>
            <Button
              label="Tải hàng đợi cách ly"
              variant="secondary"
              size="sm"
              isDisabled={quarantineLoading}
              isLoading={quarantineLoading}
              onClick={() => void fetchQuarantine({ reportOnError: true, clearError: true })}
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
            <Code style={{ fontVariantNumeric: "tabular-nums" }}>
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
                      <Code style={TABULAR_NOWRAP_STYLE}>
                        Lô {item.batch_id} · Dòng #{item.row_number}
                        {item.record_id ? ` · ${item.record_id}` : ""}
                      </Code>
                      <StatusBadge
                        tone={item.resolved ? "ok" : "warn"}
                        label={item.reason_code}
                        dot={false}
                      />
                    </HStack>
                    <Text size="sm" color="secondary" textWrap="pretty">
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

      {canManagePolicies && (
        <Grid columns={{ minWidth: 300 }} gap={4}>
          <Card padding={4}>
            <VStack gap={3}>
              <VStack gap={1}>
                <Heading level={2} textWrap="balance">
                  Chuyển trạng thái vòng đời (7 trạng thái)
                </Heading>
                <Text size="sm" color="secondary" textWrap="pretty">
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
                  <Heading level={2} textWrap="balance">
                    Thu hồi khẩn cấp
                  </Heading>
                  <Text size="sm" color="secondary" textWrap="pretty">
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
                  style={SOLID_DESTRUCTIVE_STYLE}
                  onClick={requestInstantWithdraw}
                />
              </HStack>
            </VStack>
          </Card>
        </Grid>
      )}

      <Card padding={4}>
        <VStack gap={3}>
          <HStack justify="between" align="start" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <Heading level={2} textWrap="balance">
                Báo cáo tác động thay đổi
              </Heading>
              <Text size="sm" color="secondary" textWrap="pretty">
                Lịch sử chuyển trạng thái, thu hồi chính sách và số câu trả lời bị đánh dấu hết hiệu
                lực.
              </Text>
            </VStack>
            <Button
              label="Tải báo cáo tác động"
              variant="secondary"
              size="sm"
              isDisabled={impactsLoading}
              isLoading={impactsLoading}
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
              <Table density="compact" aria-busy={impactsLoading}>
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Sự kiện</TableHeaderCell>
                    <TableHeaderCell>Phiên bản</TableHeaderCell>
                    <TableHeaderCell style={{ textAlign: "end" }}>
                      Câu trả lời hết hiệu lực
                    </TableHeaderCell>
                    <TableHeaderCell>Người thực hiện</TableHeaderCell>
                    <TableHeaderCell>Lý do</TableHeaderCell>
                    <TableHeaderCell>Thời điểm</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {changeImpacts.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell>
                        <Code style={{ whiteSpace: "nowrap" }}>{item.event_type}</Code>
                      </TableCell>
                      <TableCell>
                        <Code style={TABULAR_NOWRAP_STYLE}>{item.policy_version_id ?? "—"}</Code>
                      </TableCell>
                      <TableCell style={{ textAlign: "end" }}>
                        <Text as="span" type="code" hasTabularNumbers justify="end" display="block">
                          {item.stale_answers_marked}
                        </Text>
                      </TableCell>
                      <TableCell>
                        <Code style={{ whiteSpace: "nowrap" }}>{item.actor_id ?? "—"}</Code>
                      </TableCell>
                      <TableCell style={CLAMP_REASON_STYLE}>
                        <VStack style={CLAMP_REASON_STYLE}>
                          <Text size="sm" maxLines={2} display="block">
                            {item.reason}
                          </Text>
                        </VStack>
                      </TableCell>
                      <TableCell>
                        <Code style={TABULAR_NOWRAP_STYLE}>
                          {formatVnDateTime(item.created_at)}
                        </Code>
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
  );
}
