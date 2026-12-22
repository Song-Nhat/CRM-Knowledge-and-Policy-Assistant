"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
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
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { RefreshIcon, ShieldIcon } from "../icons";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonKpiRow, SkeletonTable } from "../ui/Skeleton";
import { StatusBadge, type StatusBadgeVariant } from "../ui/StatusBadge";
import { formatApiError, getIamStatus, listAuditLogs } from "../../lib/api";
import { formatVnDateTime } from "../../lib/format";
import { AnimatedNumber } from "../../lib/motion";
import type { AuditLogItem, IamEnvironmentStatusResponse } from "../../types/answer";

export interface SecurityAuditPanelProps {
  onError: (message: string) => void;
}

const AUDIT_LIMIT_OPTIONS = [
  { value: "50", label: "50 bản ghi gần nhất" },
  { value: "100", label: "100 bản ghi gần nhất" },
  { value: "200", label: "200 bản ghi gần nhất" },
  { value: "500", label: "500 bản ghi (tối đa)" },
];

const OUTCOME_FILTER_OPTIONS = [
  { value: "all", label: "Tất cả kết quả" },
  { value: "allow", label: "Thành công / Allow" },
  { value: "deny", label: "Bị chặn / Lỗi" },
  { value: "warn", label: "Cảnh báo / Hold" },
];

function outcomeCategory(outcome: string): "allow" | "deny" | "warn" | "other" {
  const lower = outcome.toLowerCase();
  if (lower.includes("allow") || lower.includes("success") || lower === "ok") return "allow";
  if (
    lower.includes("deny") ||
    lower.includes("fail") ||
    lower.includes("error") ||
    lower.includes("block")
  ) {
    return "deny";
  }
  if (lower.includes("warn") || lower.includes("hold")) return "warn";
  return "other";
}

function outcomeVariant(outcome: string): StatusBadgeVariant {
  const cat = outcomeCategory(outcome);
  if (cat === "allow") return "effective";
  if (cat === "deny") return "withdrawn";
  if (cat === "warn") return "hold";
  return "draft";
}

export function SecurityAuditPanel({ onError }: SecurityAuditPanelProps) {
  const [iamStatus, setIamStatus] = useState<IamEnvironmentStatusResponse | null>(null);
  const [iamLoading, setIamLoading] = useState(false);

  const [auditLimit, setAuditLimit] = useState("100");
  const [outcomeFilter, setOutcomeFilter] = useState("all");
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditLoaded, setAuditLoaded] = useState(false);

  const iamSeqRef = useRef(0);
  const auditSeqRef = useRef(0);

  useEffect(() => {
    return () => {
      iamSeqRef.current += 1;
      auditSeqRef.current += 1;
    };
  }, []);

  const loadIamStatus = useCallback(async () => {
    const seq = ++iamSeqRef.current;
    setIamLoading(true);
    try {
      const data = await getIamStatus();
      if (seq !== iamSeqRef.current) return;
      setIamStatus(data);
    } catch (err) {
      if (seq !== iamSeqRef.current) return;
      onError(formatApiError(err, "Không thể tải trạng thái IAM & cô lập môi trường (SEC 06)."));
    } finally {
      if (seq === iamSeqRef.current) {
        setIamLoading(false);
      }
    }
  }, [onError]);

  const loadAuditLogs = useCallback(
    async (limitStr: string) => {
      const seq = ++auditSeqRef.current;
      setAuditLoading(true);
      try {
        const parsed = Number.parseInt(limitStr, 10);
        const clamped = Number.isFinite(parsed) ? Math.min(500, Math.max(1, parsed)) : 100;
        const rows = await listAuditLogs(clamped);
        if (seq !== auditSeqRef.current) return;
        setAuditLogs(rows);
        setAuditLoaded(true);
      } catch (err) {
        if (seq !== auditSeqRef.current) return;
        onError(formatApiError(err, "Không thể tải Nhật ký Kiểm toán hạn chế (SEC 08)."));
      } finally {
        if (seq === auditSeqRef.current) {
          setAuditLoading(false);
        }
      }
    },
    [onError]
  );

  useEffect(() => {
    void loadIamStatus();
    void loadAuditLogs(auditLimit);
  }, [loadIamStatus, loadAuditLogs, auditLimit]);

  const filteredLogs = useMemo(() => {
    if (outcomeFilter === "all") return auditLogs;
    return auditLogs.filter((row) => outcomeCategory(row.outcome) === outcomeFilter);
  }, [auditLogs, outcomeFilter]);

  const userRatio = iamStatus
    ? Math.min(
        100,
        Math.round((iamStatus.named_users_count / Math.max(1, iamStatus.max_named_users)) * 100)
      )
    : 0;
  const sessionRatio = iamStatus
    ? Math.min(
        100,
        Math.round(
          (iamStatus.active_sessions_count / Math.max(1, iamStatus.max_concurrent_sessions)) * 100
        )
      )
    : 0;

  return (
    <VStack gap={4} data-testid="security-audit-panel">
      {/* 1. IAM & Test/Prod Isolation Status (SEC 04 / SEC 06) */}
      <Card padding={4} data-testid="iam-status-card" className="ckpa-precision-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack gap={2} align="center">
              <Icon icon={ShieldIcon} />
              <Heading level={2}>Trạng thái IAM &amp; Cô lập Môi trường (SEC 04 / SEC 06)</Heading>
            </HStack>
            <IconButton
              label="Làm mới trạng thái IAM"
              tooltip="Làm mới trạng thái IAM"
              icon={<Icon icon={RefreshIcon} />}
              size="sm"
              variant="secondary"
              isLoading={iamLoading}
              onClick={() => void loadIamStatus()}
            />
          </HStack>

          {iamLoading && !iamStatus ? (
            <SkeletonKpiRow count={3} label="Đang tải trạng thái IAM" />
          ) : iamStatus ? (
            <VStack gap={3}>
              <Grid columns={{ minWidth: 220 }} gap={3}>
                <Card variant="muted" padding={3}>
                  <VStack gap={1.5}>
                    <Text size="sm" weight="semibold" color="secondary">
                      Môi trường &amp; Cô lập Test/Prod (SEC 06)
                    </Text>
                    <HStack gap={2} align="center" wrap="wrap">
                      <Code>{iamStatus.app_env}</Code>
                      <StatusBadge
                        variant={iamStatus.isolated_from_production ? "effective" : "hold"}
                        label={
                          iamStatus.isolated_from_production ? "Cô lập an toàn" : "Chưa cô lập"
                        }
                      />
                    </HStack>
                    <HStack gap={1} wrap="wrap">
                      {Object.entries(iamStatus.isolation_layers ?? {}).map(([layer, enabled]) => (
                        <Token
                          key={layer}
                          label={`${layer}: ${enabled ? "OK" : "OFF"}`}
                          size="sm"
                        />
                      ))}
                    </HStack>
                  </VStack>
                </Card>

                <Card variant="muted" padding={3}>
                  <VStack gap={1.5}>
                    <Text size="sm" weight="semibold" color="secondary">
                      Khóa không huấn luyện LLM (SEC 04)
                    </Text>
                    <HStack gap={1.5} wrap="wrap">
                      <StatusBadge
                        variant={iamStatus.llm_allow_training ? "withdrawn" : "effective"}
                        label={iamStatus.llm_allow_training ? "Training: BẬT" : "Training: KHÓA"}
                      />
                      <StatusBadge
                        variant={iamStatus.llm_zero_data_retention ? "effective" : "hold"}
                        label={iamStatus.llm_zero_data_retention ? "Zero Data Retention" : "ZDR: OFF"}
                      />
                      <StatusBadge
                        variant={iamStatus.llm_telemetry_enabled ? "hold" : "effective"}
                        label={iamStatus.llm_telemetry_enabled ? "Telemetry: BẬT" : "Telemetry: TẮT"}
                      />
                    </HStack>
                  </VStack>
                </Card>

                <Card variant="muted" padding={3}>
                  <VStack gap={1.5}>
                    <Text size="sm" weight="semibold" color="secondary">
                      Định mức Tài khoản &amp; Phiên đồng thời
                    </Text>
                    <Text size="sm" weight="semibold" hasTabularNumbers>
                      Tài khoản: <AnimatedNumber value={iamStatus.named_users_count} /> /{" "}
                      {iamStatus.max_named_users}
                    </Text>
                    <ProgressBar label="Định mức tài khoản" value={userRatio} />
                    <Text size="sm" weight="semibold" hasTabularNumbers>
                      Phiên đồng thời: <AnimatedNumber value={iamStatus.active_sessions_count} /> /{" "}
                      {iamStatus.max_concurrent_sessions}
                    </Text>
                    <ProgressBar label="Phiên đồng thời" value={sessionRatio} />
                    <Text size="sm" color="secondary" hasTabularNumbers>
                      Tổng sự kiện kiểm toán đã ghi:{" "}
                      <AnimatedNumber value={iamStatus.audit_events_count} />
                    </Text>
                  </VStack>
                </Card>
              </Grid>

              <HStack gap={1.5} align="center" wrap="wrap">
                <Text size="sm" color="secondary">
                  Vai trò cốt lõi hệ thống:
                </Text>
                {(iamStatus.core_system_roles ?? []).map((role) => (
                  <Token key={role} label={role} size="sm" />
                ))}
              </HStack>
            </VStack>
          ) : (
            <EmptyState
              title="Chưa có dữ liệu trạng thái IAM"
              description="Nhấn làm mới để truy vấn /api/v1/identity/iam-status."
              actionLabel="Làm mới"
              onAction={() => void loadIamStatus()}
            />
          )}
        </VStack>
      </Card>

      {/* 2. Access-Restricted Audit Trail (SEC 08) */}
      <Card padding={4} data-testid="audit-logs-card" className="ckpa-precision-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <VStack gap={0.5}>
              <Heading level={2}>Nhật ký Kiểm toán Hạn chế (SEC 08)</Heading>
              <Text size="sm" color="secondary">
                Chỉ hiển thị cho <Code>privacy_security_owner</Code> và <Code>administrator</Code>.
              </Text>
            </VStack>
            <HStack gap={2} align="end" wrap="wrap">
              <Selector
                label="Kết quả"
                options={OUTCOME_FILTER_OPTIONS}
                value={outcomeFilter}
                onChange={(val) => setOutcomeFilter(val)}
              />
              <Selector
                label="Số bản ghi"
                options={AUDIT_LIMIT_OPTIONS}
                value={auditLimit}
                onChange={(val) => setAuditLimit(val)}
              />
              <IconButton
                label="Làm mới nhật ký kiểm toán"
                tooltip="Làm mới nhật ký kiểm toán"
                icon={<Icon icon={RefreshIcon} />}
                size="sm"
                variant="secondary"
                isLoading={auditLoading}
                onClick={() => void loadAuditLogs(auditLimit)}
              />
            </HStack>
          </HStack>

          {auditLoading && !auditLoaded ? (
            <SkeletonTable rows={5} columns={6} label="Đang tải nhật ký kiểm toán" />
          ) : filteredLogs.length === 0 ? (
            <EmptyState
              title="Chưa có bản ghi kiểm toán phù hợp"
              description="Thử mở rộng số bản ghi hoặc đặt lại bộ lọc kết quả."
            />
          ) : (
            <ScrollableArea axis="inline" label="Bảng nhật ký kiểm toán SEC 08">
              <Table hasHover isStriped data-testid="audit-logs-table">
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Thời điểm (VN)</TableHeaderCell>
                    <TableHeaderCell>Tác nhân &amp; Vai trò</TableHeaderCell>
                    <TableHeaderCell>Hành động</TableHeaderCell>
                    <TableHeaderCell>Tài nguyên</TableHeaderCell>
                    <TableHeaderCell>Kết quả</TableHeaderCell>
                    <TableHeaderCell>Chi tiết</TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredLogs.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell>
                        <span className="tabular-nums">{formatVnDateTime(row.created_at)}</span>
                      </TableCell>
                      <TableCell>
                        <VStack gap={0.5}>
                          <Code>{row.actor_id}</Code>
                          <Text size="sm" color="secondary">
                            {row.actor_role}
                          </Text>
                        </VStack>
                      </TableCell>
                      <TableCell>
                        <Code>{row.action}</Code>
                      </TableCell>
                      <TableCell>
                        <div style={{ maxWidth: "200px", overflowWrap: "anywhere" }}>
                          <VStack gap={0.5}>
                            <Text size="sm">{row.resource_type}</Text>
                            <Code>{row.resource_id}</Code>
                          </VStack>
                        </div>
                      </TableCell>
                      <TableCell>
                        <StatusBadge variant={outcomeVariant(row.outcome)} label={row.outcome} />
                      </TableCell>
                      <TableCell>
                        <div style={{ maxWidth: "260px", overflowWrap: "anywhere" }}>
                          <Text size="sm">{row.detail ?? "—"}</Text>
                        </div>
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
