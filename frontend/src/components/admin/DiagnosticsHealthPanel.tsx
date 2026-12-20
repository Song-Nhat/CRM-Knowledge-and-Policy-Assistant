"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { RefreshIcon, ShieldIcon } from "../icons";
import { EmptyState } from "../ui/EmptyState";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge } from "../ui/StatusBadge";
import {
  checkIdentityPermission,
  formatApiError,
  getHealthLive,
  getHealthReady,
  getHealthReadyAlias,
  getSelectionHealth,
  getUptimeProbe,
  runDeterministicSelection,
} from "../../lib/api";
import { formatVnDateTime } from "../../lib/format";
import type {
  HealthLiveResponse,
  HealthReadyResponse,
  PermissionCheckResponse,
  SelectionHealthResponse,
  SelectionResult,
  UptimeProbeResponse,
} from "../../types/answer";

export interface DiagnosticsHealthPanelProps {
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

export function DiagnosticsHealthPanel({ onSuccess, onError }: DiagnosticsHealthPanelProps) {
  const [probesLoading, setProbesLoading] = useState(false);
  const [healthLive, setHealthLive] = useState<HealthLiveResponse | null>(null);
  const [healthReady, setHealthReady] = useState<HealthReadyResponse | null>(null);
  const [healthReadyAlias, setHealthReadyAlias] = useState<HealthReadyResponse | null>(null);
  const [selectionHealth, setSelectionHealth] = useState<SelectionHealthResponse | null>(null);

  const [recordSample, setRecordSample] = useState(false);
  const [uptimeLoading, setUptimeLoading] = useState(false);
  const [uptimeProbe, setUptimeProbe] = useState<UptimeProbeResponse | null>(null);

  const [audiencesInput, setAudiencesInput] = useState("reader");
  const [permBusy, setPermBusy] = useState(false);
  const [permResult, setPermResult] = useState<PermissionCheckResponse | null>(null);

  const [selCompany, setSelCompany] = useState("SN");
  const [selBranch, setSelBranch] = useState("");
  const [selRole, setSelRole] = useState("");
  const [selCustomerCategory, setSelCustomerCategory] = useState("");
  const [selProduct, setSelProduct] = useState("");
  const [selTransactionScope, setSelTransactionScope] = useState("");
  const [selRequestedDate, setSelRequestedDate] = useState("");
  const [selAllowHistorical, setSelAllowHistorical] = useState(false);
  const [selAllowFuturePreview, setSelAllowFuturePreview] = useState(false);
  const [selBusy, setSelBusy] = useState(false);
  const [selResult, setSelResult] = useState<SelectionResult | null>(null);

  const loadHealthProbes = useCallback(async () => {
    setProbesLoading(true);
    try {
      const [liveRes, readyRes, aliasRes, selRes] = await Promise.allSettled([
        getHealthLive(),
        getHealthReady(),
        getHealthReadyAlias(),
        getSelectionHealth(),
      ]);
      if (liveRes.status === "fulfilled") setHealthLive(liveRes.value);
      if (readyRes.status === "fulfilled") setHealthReady(readyRes.value);
      if (aliasRes.status === "fulfilled") setHealthReadyAlias(aliasRes.value);
      if (selRes.status === "fulfilled") setSelectionHealth(selRes.value);

      const firstRejected = [liveRes, readyRes, aliasRes, selRes].find(
        (r): r is PromiseRejectedResult => r.status === "rejected"
      );
      if (firstRejected) {
        onError(formatApiError(firstRejected.reason, "Một số probe tình trạng hệ thống thất bại."));
      }
    } finally {
      setProbesLoading(false);
    }
  }, [onError]);

  const loadUptimeProbe = useCallback(
    async (shouldRecord: boolean) => {
      setUptimeLoading(true);
      try {
        const res = await getUptimeProbe(shouldRecord);
        setUptimeProbe(res);
      } catch (err) {
        onError(formatApiError(err, "Không thể tải Uptime SLA Probe (OPS 06)."));
      } finally {
        setUptimeLoading(false);
      }
    },
    [onError]
  );

  useEffect(() => {
    void loadHealthProbes();
    void loadUptimeProbe(false);
  }, [loadHealthProbes, loadUptimeProbe]);

  async function handleCheckPermission(event: FormEvent) {
    event.preventDefault();
    const audiences = audiencesInput
      .split(/[,;]/)
      .map((item) => item.trim())
      .filter(Boolean);
    if (audiences.length === 0) {
      onError("Vui lòng nhập ít nhất 1 nhãn đối tượng (required_audiences).");
      return;
    }
    setPermBusy(true);
    try {
      const res = await checkIdentityPermission(audiences);
      setPermResult(res);
      onSuccess(
        res.allowed
          ? `Kiểm tra quyền: ĐƯỢC PHÉP (${audiences.join(", ")}).`
          : `Kiểm tra quyền: BỊ CHẶN (${audiences.join(", ")}).`
      );
    } catch (err) {
      onError(formatApiError(err, "Không thể kiểm tra quyền đối tượng."));
    } finally {
      setPermBusy(false);
    }
  }

  async function handleSelectionRun(event: FormEvent) {
    event.preventDefault();
    setSelBusy(true);
    try {
      const res = await runDeterministicSelection({
        requested_date: selRequestedDate.trim() || undefined,
        dimensions: {
          company: selCompany.trim() || undefined,
          branch: selBranch.trim() || undefined,
          role: selRole.trim() || undefined,
          customer_category: selCustomerCategory.trim() || undefined,
          product: selProduct.trim() || undefined,
          transaction_scope: selTransactionScope.trim() || undefined,
        },
        allow_historical: selAllowHistorical,
        allow_future_preview: selAllowFuturePreview,
      });
      setSelResult(res);
      onSuccess(`Chạy thử tuyển chọn 0% LLM hoàn tất (task: ${res.task_id}).`);
    } catch (err) {
      onError(formatApiError(err, "Không thể chạy thử pipeline tuyển chọn xác định."));
    } finally {
      setSelBusy(false);
    }
  }

  return (
    <VStack gap={4} data-testid="diagnostics-health-panel">
      {/* 1. Root Liveness/Readiness & Selection Health Probes */}
      <Card padding={4} data-testid="health-probes-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Tình trạng Dịch vụ &amp; Probes (/health, /ready)</Heading>
            <IconButton
              label="Làm mới tất cả health probes"
              tooltip="Làm mới /health, /ready, /health/ready, selection/health"
              icon={<Icon icon={RefreshIcon} />}
              size="sm"
              variant="secondary"
              isLoading={probesLoading}
              onClick={() => void loadHealthProbes()}
            />
          </HStack>

          {probesLoading && !healthLive && !healthReady ? (
            <SkeletonCard lines={2} label="Đang kiểm tra các health probes" />
          ) : (
            <Grid columns={{ minWidth: 220 }} gap={3}>
              <Card variant="muted" padding={3}>
                <VStack gap={1.5}>
                  <HStack justify="between" align="center">
                    <Text size="xsm" weight="semibold" color="secondary">
                      GET /health (Liveness)
                    </Text>
                    <StatusDot
                      variant={healthLive?.status === "ok" ? "success" : "warning"}
                      label={healthLive?.status ?? "unknown"}
                    />
                  </HStack>
                  <Text size="sm" weight="semibold">
                    {healthLive ? `${healthLive.status} · v${healthLive.version}` : "Chưa có dữ liệu"}
                  </Text>
                  {healthLive && (
                    <Text size="xsm" color="secondary">
                      Modules: {healthLive.mounted_modules} · Stream:{" "}
                      {healthLive.streaming_enabled ? "ON" : "OFF (INV-03)"} · {healthLive.timezone}
                    </Text>
                  )}
                </VStack>
              </Card>

              <Card variant="muted" padding={3}>
                <VStack gap={1.5}>
                  <HStack justify="between" align="center">
                    <Text size="xsm" weight="semibold" color="secondary">
                      GET /ready (Readiness)
                    </Text>
                    <StatusDot
                      variant={healthReady?.status === "ready" ? "success" : "error"}
                      label={healthReady?.status ?? "unknown"}
                    />
                  </HStack>
                  <Text size="sm" weight="semibold">
                    {healthReady ? healthReady.status : "Chưa có dữ liệu"}
                  </Text>
                  {healthReady && (
                    <HStack gap={1} wrap="wrap">
                      <Token label={`ONNX: ${healthReady.onnx_prewarm}`} size="sm" />
                      {Object.entries(healthReady.dependencies ?? {}).map(([dep, st]) => (
                        <Token key={dep} label={`${dep}: ${st}`} size="sm" />
                      ))}
                    </HStack>
                  )}
                </VStack>
              </Card>

              <Card variant="muted" padding={3}>
                <VStack gap={1.5}>
                  <HStack justify="between" align="center">
                    <Text size="xsm" weight="semibold" color="secondary">
                      GET /health/ready (K8s Alias)
                    </Text>
                    <StatusDot
                      variant={healthReadyAlias?.status === "ready" ? "success" : "error"}
                      label={healthReadyAlias?.status ?? "unknown"}
                    />
                  </HStack>
                  <Text size="sm" weight="semibold">
                    {healthReadyAlias ? healthReadyAlias.status : "Chưa có dữ liệu"}
                  </Text>
                  {healthReadyAlias && (
                    <Text size="xsm" color="secondary">
                      ONNX prewarm: <Code>{healthReadyAlias.onnx_prewarm}</Code>
                    </Text>
                  )}
                </VStack>
              </Card>

              <Card variant="muted" padding={3}>
                <VStack gap={1.5}>
                  <HStack justify="between" align="center">
                    <Text size="xsm" weight="semibold" color="secondary">
                      GET /selection/health
                    </Text>
                    <StatusDot
                      variant={selectionHealth?.status === "ok" ? "success" : "warning"}
                      label={selectionHealth?.status ?? "unknown"}
                    />
                  </HStack>
                  <Text size="sm" weight="semibold">
                    {selectionHealth ? `${selectionHealth.status} (${selectionHealth.module})` : "Chưa có dữ liệu"}
                  </Text>
                  {selectionHealth && (
                    <Text size="xsm" color="secondary">
                      Sub: <Code>{selectionHealth.sub}</Code>
                    </Text>
                  )}
                </VStack>
              </Card>
            </Grid>
          )}
        </VStack>
      </Card>

      {/* 2. Uptime SLA Probe (OPS 06) */}
      <Card padding={4} data-testid="uptime-probe-card">
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <Heading level={2}>Uptime SLA Probe (OPS 06 · ≥ 99.5%)</Heading>
            <HStack gap={3} align="center">
              <Switch
                label="Ghi nhận mẫu đo (record_sample)"
                value={recordSample}
                size="sm"
                data-testid="uptime-record-sample-switch"
                onChange={(checked) => setRecordSample(checked)}
              />
              <IconButton
                label="Chạy Uptime Probe"
                tooltip="Chạy GET /api/v1/admin/uptime-probe"
                icon={<Icon icon={RefreshIcon} />}
                size="sm"
                variant="secondary"
                isLoading={uptimeLoading}
                onClick={() => void loadUptimeProbe(recordSample)}
              />
            </HStack>
          </HStack>

          {uptimeLoading && !uptimeProbe ? (
            <SkeletonCard lines={2} label="Đang tải Uptime Probe" />
          ) : uptimeProbe ? (
            <VStack gap={2}>
              <Grid columns={{ minWidth: 160 }} gap={2}>
                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Uptime thực tế / Mục tiêu
                  </Text>
                  <HStack gap={2} align="center">
                    <Heading level={3}>{uptimeProbe.uptime_percent.toFixed(2)}%</Heading>
                    <StatusBadge
                      tone={uptimeProbe.sla_met ? "ok" : "err"}
                      label={uptimeProbe.sla_met ? "Đạt SLA" : "Chưa đạt SLA"}
                    />
                  </HStack>
                  <Text size="xsm" color="secondary">
                    Mục tiêu ≥ {uptimeProbe.target_sla_percent}% ({uptimeProbe.support_hours_start}–
                    {uptimeProbe.support_hours_end} {uptimeProbe.timezone})
                  </Text>
                </Card>

                <Card variant="muted" padding={3}>
                  <Text size="xsm" color="secondary">
                    Mẫu đo hợp lệ / Tổng mẫu
                  </Text>
                  <Heading level={3}>
                    {uptimeProbe.healthy_probes} / {uptimeProbe.total_probes}
                  </Heading>
                  <Text size="xsm" color="secondary">
                    {uptimeProbe.within_support_window ? "Trong giờ hỗ trợ" : "Ngoài giờ hỗ trợ"} ·{" "}
                    {formatVnDateTime(uptimeProbe.checked_at_vn)}
                  </Text>
                </Card>
              </Grid>

              <HStack gap={1.5} wrap="wrap">
                {Object.entries(uptimeProbe.components ?? {}).map(([comp, ok]) => (
                  <StatusBadge
                    key={comp}
                    tone={ok ? "ok" : "err"}
                    label={`${comp}: ${ok ? "OK" : "FAIL"}`}
                  />
                ))}
              </HStack>
            </VStack>
          ) : (
            <EmptyState title="Chưa có dữ liệu Uptime Probe" description="Nhấn làm mới để đo." />
          )}
        </VStack>
      </Card>

      {/* 3. Interactive Diagnostics: Check Permission & Deterministic Selection Run */}
      <Grid columns={{ minWidth: 320 }} gap={4}>
        <Card padding={4} data-testid="check-permission-card">
          <VStack as="form" gap={3} onSubmit={handleCheckPermission}>
            <HStack gap={2} align="center">
              <Icon icon={ShieldIcon} />
              <Heading level={2}>Kiểm tra Quyền Đối tượng (check-permission)</Heading>
            </HStack>
            <TextInput
              label="Danh sách audience cần kiểm tra (phân tách dấu phẩy)"
              placeholder="vd: reader, policy_owner"
              value={audiencesInput}
              onChange={(val) => setAudiencesInput(val)}
            />
            <HStack justify="end">
              <Button
                type="submit"
                label={permBusy ? "Đang kiểm tra..." : "Kiểm tra quyền"}
                variant="primary"
                size="sm"
                data-testid="check-permission-btn"
                isLoading={permBusy}
              />
            </HStack>
            {permResult && (
              <Banner
                status={permResult.allowed ? "success" : "warning"}
                collapsible={false}
                title={permResult.allowed ? "Được phép truy cập (allowed=true)" : "Bị chặn (allowed=false)"}
                description={`user_id: ${permResult.user_id} · effective_roles: ${permResult.effective_roles.join(", ")}`}
              />
            )}
          </VStack>
        </Card>

        <Card padding={4} data-testid="selection-run-card">
          <VStack as="form" gap={3} onSubmit={handleSelectionRun}>
            <Heading level={2}>Chạy thử Tuyển chọn 0% LLM (selection/run)</Heading>
            <Grid columns={{ minWidth: 140 }} gap={2}>
              <TextInput
                label="Công ty (company)"
                value={selCompany}
                onChange={(val) => setSelCompany(val)}
              />
              <TextInput
                label="Chi nhánh (branch)"
                value={selBranch}
                onChange={(val) => setSelBranch(val)}
              />
              <TextInput
                label="Vai trò (role)"
                value={selRole}
                onChange={(val) => setSelRole(val)}
              />
              <TextInput
                label="Nhóm KH (customer_category)"
                value={selCustomerCategory}
                onChange={(val) => setSelCustomerCategory(val)}
              />
              <TextInput
                label="Sản phẩm (product)"
                value={selProduct}
                onChange={(val) => setSelProduct(val)}
              />
              <TextInput
                label="Phạm vi giao dịch"
                value={selTransactionScope}
                onChange={(val) => setSelTransactionScope(val)}
              />
            </Grid>
            <TextInput
              label="Ngày hiệu lực (YYYY-MM-DD, tùy chọn)"
              placeholder="2026-12-18"
              value={selRequestedDate}
              onChange={(val) => setSelRequestedDate(val)}
            />
            <HStack gap={4} wrap="wrap">
              <Switch
                label="Cho phép tra cứu lịch sử"
                value={selAllowHistorical}
                size="sm"
                onChange={(checked) => setSelAllowHistorical(checked)}
              />
              <Switch
                label="Xem trước bản tương lai"
                value={selAllowFuturePreview}
                size="sm"
                onChange={(checked) => setSelAllowFuturePreview(checked)}
              />
            </HStack>
            <HStack justify="end">
              <Button
                type="submit"
                label={selBusy ? "Đang chạy..." : "Chạy thử Selection"}
                variant="primary"
                size="sm"
                data-testid="selection-run-btn"
                isLoading={selBusy}
              />
            </HStack>

            {selResult && (
              <Card variant="muted" padding={3} data-testid="selection-run-result">
                <VStack gap={1.5}>
                  <HStack justify="between" align="center" wrap="wrap">
                    <Text size="sm" weight="semibold">
                      Task: <Code>{selResult.task_id}</Code>
                    </Text>
                    <HStack gap={1}>
                      <StatusBadge
                        tone={selResult.llm_used ? "err" : "ok"}
                        label={selResult.llm_used ? "LLM: USED" : "0% LLM"}
                      />
                      <StatusBadge
                        tone={selResult.hold_decision.must_hold ? "warn" : "ok"}
                        label={selResult.hold_decision.must_hold ? "HOLD" : "PASS"}
                      />
                    </HStack>
                  </HStack>
                  <Text size="xsm" color="secondary">
                    Ngày hiệu lực: <Code>{selResult.governing_date_result.governing_date}</Code> (
                    {selResult.governing_date_result.timezone}) · Phiên bản áp dụng:{" "}
                    {selResult.applicable_version_ids.length > 0
                      ? selResult.applicable_version_ids.join(", ")
                      : "Không có"}
                  </Text>
                  {selResult.hold_decision.combined_reason_vi && (
                    <Text size="xsm" color="secondary">
                      Lý do HOLD: {selResult.hold_decision.combined_reason_vi}
                    </Text>
                  )}
                </VStack>
              </Card>
            )}
          </VStack>
        </Card>
      </Grid>
    </VStack>
  );
}
