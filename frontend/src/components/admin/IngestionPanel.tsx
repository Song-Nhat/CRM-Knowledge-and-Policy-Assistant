"use client";

import { useCallback, useEffect, useState, type DragEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { FileInput } from "@astryxdesign/core/FileInput";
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

import { RefreshIcon, ShieldIcon } from "../icons";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge } from "../ui/StatusBadge";
import {
  ApiError,
  formatApiError,
  importCsvBatch,
  listQuarantineItems,
  probeO1ContextImport,
  validateCsv,
} from "../../lib/api";
import type { CsvValidationReport, QuarantineItem } from "../../types/answer";

export interface IngestionPanelProps {
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

const SOURCE_TYPE_OPTIONS = [
  { value: "passages", label: "Trích đoạn tài liệu (passages)" },
  { value: "critical_fields", label: "Trường trọng yếu (critical_fields)" },
];

const BATCH_TYPE_OPTIONS = [
  { value: "full_snapshot", label: "Toàn bộ (full_snapshot)" },
  { value: "delta", label: "Cập nhật bổ sung (delta)" },
];

export function IngestionPanel({ onSuccess, onError }: IngestionPanelProps) {
  const [sourceType, setSourceType] = useState<"passages" | "critical_fields">("passages");
  const [batchType, setBatchType] = useState<"full_snapshot" | "delta">("full_snapshot");
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [expectedRowsInput, setExpectedRowsInput] = useState("");
  const [batchTimestamp, setBatchTimestamp] = useState("");
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [manifestFile, setManifestFile] = useState<File | null>(null);

  const [validatingCsv, setValidatingCsv] = useState(false);
  const [importingCsv, setImportingCsv] = useState(false);
  const [reportMode, setReportMode] = useState<"validate" | "import" | null>(null);
  const [report, setReport] = useState<CsvValidationReport | null>(null);

  const [unresolvedOnly, setUnresolvedOnly] = useState(true);
  const [quarantine, setQuarantine] = useState<QuarantineItem[]>([]);
  const [quarantineLoading, setQuarantineLoading] = useState(false);
  const [quarantineLoaded, setQuarantineLoaded] = useState(false);

  const [o1ProbeBusy, setO1ProbeBusy] = useState(false);
  const [o1ProbeStatus, setO1ProbeStatus] = useState<{
    locked: boolean;
    httpStatus: number;
    detail: string;
  } | null>(null);

  const loadQuarantine = useCallback(
    async (onlyUnresolved: boolean) => {
      setQuarantineLoading(true);
      try {
        const items = await listQuarantineItems(onlyUnresolved);
        setQuarantine(items);
        setQuarantineLoaded(true);
      } catch (err) {
        onError(formatApiError(err, "Không thể tải hàng đợi cách ly CSV."));
      } finally {
        setQuarantineLoading(false);
      }
    },
    [onError]
  );

  useEffect(() => {
    void loadQuarantine(unresolvedOnly);
  }, [loadQuarantine, unresolvedOnly]);

  function parseExpectedRows(): number | undefined {
    const trimmed = expectedRowsInput.trim();
    if (!trimmed) return undefined;
    const num = Number.parseInt(trimmed, 10);
    return Number.isFinite(num) && num >= 0 ? num : undefined;
  }

  function selectCsvUploadFile(target: "csv" | "manifest", files: File | File[] | null) {
    const file = Array.isArray(files) ? (files[0] ?? null) : files;
    if (!file) {
      if (target === "csv") setCsvFile(null);
      else setManifestFile(null);
      return;
    }
    if (!file.name.toLowerCase().endsWith(".csv")) {
      onError("Chỉ hỗ trợ tệp định dạng .csv (UTF-8).");
      return;
    }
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

  async function handleValidateCsv() {
    if (!csvFile) {
      onError("Vui lòng chọn tệp CSV dữ liệu trước khi chạy kiểm thử (Dry-run).");
      return;
    }
    setValidatingCsv(true);
    try {
      const res = await validateCsv({
        sourceType,
        batchType,
        expectedRows: parseExpectedRows(),
        file: csvFile,
        manifestFile,
      });
      setReport(res);
      setReportMode("validate");
      onSuccess(
        `Kiểm thử Dry-run hoàn tất: hợp lệ ${res.accepted_rows}/${res.received_rows} dòng, cách ly ${res.quarantined_rows} dòng.`
      );
    } catch (err) {
      onError(formatApiError(err, "Kiểm thử CSV thất bại."));
    } finally {
      setValidatingCsv(false);
    }
  }

  async function handleImportCsv() {
    if (!csvFile || !manifestFile || !idempotencyKey.trim()) {
      onError(
        "Vui lòng chọn đủ tệp CSV, tệp đối chiếu nguồn (Manifest CSV) và nhập mã chống trùng lặp (idempotency_key)."
      );
      return;
    }
    setImportingCsv(true);
    try {
      const res = await importCsvBatch({
        sourceType,
        batchType,
        idempotencyKey: idempotencyKey.trim(),
        file: csvFile,
        manifestFile,
        expectedRows: parseExpectedRows(),
        batchTimestamp: batchTimestamp.trim() || undefined,
      });
      setReport(res);
      setReportMode("import");
      onSuccess(
        `Đã nhập chính thức (${res.source_type} · ${res.batch_type}): chấp nhận ${res.accepted_rows}/${res.received_rows} dòng, cách ly ${res.quarantined_rows} dòng.`
      );
      await loadQuarantine(unresolvedOnly);
    } catch (err) {
      onError(formatApiError(err, "Không thể nhập dữ liệu CSV chính thức."));
    } finally {
      setImportingCsv(false);
    }
  }

  async function handleProbeO1Lock() {
    setO1ProbeBusy(true);
    try {
      await probeO1ContextImport();
      setO1ProbeStatus({
        locked: false,
        httpStatus: 200,
        detail: "Cảnh báo: Endpoint Option O1 không trả về HTTP 403.",
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setO1ProbeStatus({
          locked: true,
          httpStatus: 403,
          detail: formatApiError(
            err,
            "Option O1 đã được khóa cứng fail-closed (HTTP 403 O1_OPTION_DISABLED_IN_BASE_SCOPE)."
          ),
        });
        onSuccess("Xác minh thành công: Option O1 bị khóa cứng HTTP 403 ở Base Scope.");
      } else {
        onError(formatApiError(err, "Không thể kiểm chứng trạng thái khóa Option O1."));
      }
    } finally {
      setO1ProbeBusy(false);
    }
  }

  const issues = report?.quarantine_issues ?? [];

  return (
    <VStack gap={4} data-testid="ingestion-panel">
      {/* 1. CSV Dry-run Validate & Official Import */}
      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <VStack gap={0.5}>
              <Heading level={2}>Nhập liệu CSV chuẩn Base Scope (DAT 08)</Heading>
              <Text size="sm" color="secondary">
                Chạy kiểm thử Dry-run (<Code>csv/validate</Code>) để soi lỗi trước khi nhập chính
                thức (<Code>csv/import</Code>).
              </Text>
            </VStack>
          </HStack>

          <Grid columns={{ minWidth: 200 }} gap={3}>
            <Selector
              label="Loại dữ liệu nguồn"
              options={SOURCE_TYPE_OPTIONS}
              value={sourceType}
              onChange={(val) => setSourceType(val as "passages" | "critical_fields")}
            />
            <Selector
              label="Chế độ lô nhập"
              options={BATCH_TYPE_OPTIONS}
              value={batchType}
              onChange={(val) => setBatchType(val as "full_snapshot" | "delta")}
            />
            <TextInput
              label="Mã chống trùng lặp (idempotency_key)"
              placeholder="vd: batch-2026-12-18-01"
              value={idempotencyKey}
              onChange={(val) => setIdempotencyKey(val)}
            />
            <TextInput
              label="Số dòng kỳ vọng (expected_rows)"
              placeholder="Tùy chọn, vd: 120"
              value={expectedRowsInput}
              onChange={(val) => setExpectedRowsInput(val)}
            />
            <TextInput
              label="Dấu thời gian lô (batch_timestamp ISO-8601)"
              placeholder="Tùy chọn, vd: 2026-12-18T09:00:00+07:00"
              value={batchTimestamp}
              onChange={(val) => setBatchTimestamp(val)}
            />
          </Grid>

          <Grid columns={{ minWidth: 260 }} gap={3}>
            <VStack
              gap={1}
              onDragOver={handleWrapperDragOver}
              onDrop={(e) => handleWrapperDrop("csv", e)}
            >
              <FileInput
                label="Tệp dữ liệu CSV (UTF-8)"
                accept=".csv"
                value={csvFile}
                onChange={(files) => selectCsvUploadFile("csv", files)}
              />
            </VStack>
            <VStack
              gap={1}
              onDragOver={handleWrapperDragOver}
              onDrop={(e) => handleWrapperDrop("manifest", e)}
            >
              <FileInput
                label="Tệp đối chiếu nguồn (Manifest CSV — bắt buộc khi nhập chính thức)"
                accept=".csv"
                value={manifestFile}
                onChange={(files) => selectCsvUploadFile("manifest", files)}
              />
            </VStack>
          </Grid>

          <HStack justify="end" gap={2} wrap="wrap">
            <Button
              label={validatingCsv ? "Đang kiểm thử..." : "Kiểm thử (Dry-run)"}
              variant="secondary"
              size="sm"
              data-testid="csv-validate-btn"
              isLoading={validatingCsv}
              isDisabled={importingCsv}
              onClick={() => void handleValidateCsv()}
            />
            <Button
              label={importingCsv ? "Đang nhập..." : "Nhập chính thức"}
              variant="primary"
              size="sm"
              data-testid="csv-import-btn"
              isLoading={importingCsv}
              isDisabled={validatingCsv}
              onClick={() => void handleImportCsv()}
            />
          </HStack>

          {report && (
            <Card variant="muted" padding={3} data-testid="csv-report-card">
              <VStack gap={3}>
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <Text weight="semibold">
                    {reportMode === "validate"
                      ? "Báo cáo kiểm thử (Dry-run — chưa ghi DB)"
                      : "Báo cáo nhập chính thức"}
                  </Text>
                  <HStack gap={1.5} wrap="wrap">
                    <Token label={`Nhận: ${report.received_rows}`} size="sm" />
                    <Token label={`Hợp lệ: ${report.accepted_rows}`} size="sm" />
                    <Token label={`Từ chối: ${report.rejected_rows}`} size="sm" />
                    <Token label={`Cách ly: ${report.quarantined_rows}`} size="sm" />
                    {report.batch_id && <Code>{report.batch_id}</Code>}
                  </HStack>
                </HStack>

                {issues.length > 0 && (
                  <ScrollableArea axis="inline" label="Bảng lỗi quarantine_issues">
                    <Table hasHover isStriped>
                      <TableHeader>
                        <TableRow>
                          <TableHeaderCell>Dòng</TableHeaderCell>
                          <TableHeaderCell>Record ID</TableHeaderCell>
                          <TableHeaderCell>Mã lỗi</TableHeaderCell>
                          <TableHeaderCell>Chi tiết</TableHeaderCell>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {issues.map((issue, idx) => (
                          <TableRow key={`${issue.row_number}-${issue.reason_code}-${idx}`}>
                            <TableCell>{issue.row_number}</TableCell>
                            <TableCell>
                              <Code>{issue.record_id ?? "—"}</Code>
                            </TableCell>
                            <TableCell>
                              <Token label={issue.reason_code} size="sm" />
                            </TableCell>
                            <TableCell>{issue.reason_detail}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </ScrollableArea>
                )}
              </VStack>
            </Card>
          )}
        </VStack>
      </Card>

      {/* 2. Quarantine Queue with unresolved_only Switch */}
      <Card padding={4}>
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Hàng đợi cách ly (Quarantine)</Heading>
            <HStack gap={3} align="center">
              <Switch
                label="Chỉ hiện chưa xử lý"
                value={unresolvedOnly}
                size="sm"
                data-testid="quarantine-unresolved-switch"
                onChange={(checked) => setUnresolvedOnly(checked)}
              />
              <IconButton
                label="Làm mới hàng đợi cách ly"
                tooltip="Làm mới hàng đợi cách ly"
                icon={<Icon icon={RefreshIcon} />}
                size="sm"
                variant="secondary"
                isLoading={quarantineLoading}
                onClick={() => void loadQuarantine(unresolvedOnly)}
              />
            </HStack>
          </HStack>

          {quarantineLoading && !quarantineLoaded ? (
            <SkeletonCard lines={3} label="Đang tải hàng đợi cách ly" />
          ) : quarantine.length === 0 ? (
            <EmptyState
              title="Hàng đợi cách ly trống"
              description={
                unresolvedOnly
                  ? "Không có dòng CSV chưa xử lý nào đang bị cách ly."
                  : "Chưa ghi nhận dòng CSV bị cách ly."
              }
            />
          ) : (
            <ScrollableArea axis="inline" label="Bảng hàng đợi cách ly CSV">
              <Table hasHover isStriped>
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Batch ID</TableHeaderCell>
                    <TableHeaderCell>Dòng</TableHeaderCell>
                    <TableHeaderCell>Record ID</TableHeaderCell>
                    <TableHeaderCell>Mã lỗi</TableHeaderCell>
                    <TableHeaderCell>Chi tiết</TableHeaderCell>
                    <TableHeaderCell>Trạng thái</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {quarantine.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell>
                        <Code>{item.batch_id}</Code>
                      </TableCell>
                      <TableCell>{item.row_number}</TableCell>
                      <TableCell>
                        <Code>{item.record_id ?? "—"}</Code>
                      </TableCell>
                      <TableCell>
                        <Token label={item.reason_code} size="sm" />
                      </TableCell>
                      <TableCell>{item.reason_detail}</TableCell>
                      <TableCell>
                        <StatusBadge
                          tone={item.resolved ? "ok" : "warn"}
                          label={item.resolved ? "Đã xử lý" : "Chờ xử lý"}
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </ScrollableArea>
          )}
        </VStack>
      </Card>

      {/* 3. Option O1 Base Scope Hard-Lock Verification Card */}
      <Card padding={4} data-testid="o1-lock-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack gap={2} align="center">
              <Icon icon={ShieldIcon} />
              <Heading level={2}>Option O1 — Khóa cứng Base Scope (HTTP 403)</Heading>
            </HStack>
            <StatusBadge tone="neutral" label="Khóa cứng Base Scope" />
          </HStack>
          <Text size="sm" color="secondary">
            Theo Principle III, Phạm vi chuẩn (Base Scope) tuyệt đối không nhập hồ sơ khách hàng
            CRM. Nút dưới đây chỉ dùng để kiểm chứng fail-closed{" "}
            <Code>POST /api/v1/ingestion/o1/context/import</Code> trả về <Code>HTTP 403</Code>.
          </Text>
          <HStack gap={2} align="center" wrap="wrap">
            <Button
              label={o1ProbeBusy ? "Đang kiểm chứng..." : "Kiểm chứng khóa cứng 403"}
              variant="secondary"
              size="sm"
              data-testid="probe-o1-lock-btn"
              isLoading={o1ProbeBusy}
              onClick={() => void handleProbeO1Lock()}
            />
          </HStack>
          {o1ProbeStatus && (
            <Banner
              status={o1ProbeStatus.locked ? "success" : "error"}
              collapsible={false}
              title={
                o1ProbeStatus.locked
                  ? `Xác minh Fail-Closed thành công (HTTP ${o1ProbeStatus.httpStatus})`
                  : `Cảnh báo cấu hình (HTTP ${o1ProbeStatus.httpStatus})`
              }
              description={o1ProbeStatus.detail}
            />
          )}
        </VStack>
      </Card>
    </VStack>
  );
}
