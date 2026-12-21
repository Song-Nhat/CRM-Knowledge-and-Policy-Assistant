"use client";

/**
 * ReferralDetailDrawer (T022 — US4)
 * Astryx Drawer calling GET /api/v1/referral/{referral_id} with icon-triggered
 * 3-state update (PATCH /api/v1/referral/{referral_id}) preserving the SoD
 * self-update guard (requester_id !== currentUserId).
 */

import { motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { formatApiError, getReferralDetail, updateLocalReferral } from "../../lib/api";
import { detectSuspectedPii, formatVnDateTime, normalizeVi } from "../../lib/format";
import { PrecisionFade, SPRING_DRAWER, SPRING_SNAPPY } from "../../lib/motion";
import type { PolicyFamily, ReferralItem, ReferralStatus } from "../../types/answer";
import { CheckCircleIcon, CopyIcon, EditIcon, LockIcon, RefreshIcon, SendIcon } from "../icons";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge, type StatusBadgeVariant, type StatusTone } from "../ui/StatusBadge";

const REFERRAL_STATUS_META: Record<
  ReferralStatus,
  {
    label: string;
    tone: StatusTone;
    variant: StatusBadgeVariant;
    priorityCue?: string;
    priorityTone?: StatusTone;
  }
> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    variant: "hold",
    priorityCue: "Cần xử lý",
    priorityTone: "warn",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    variant: "owner_reviewed",
    priorityCue: "Chờ xác nhận đóng",
    priorityTone: "crit",
  },
  closed: {
    label: "Đã đóng",
    tone: "ok",
    variant: "effective",
  },
};

export interface ReferralLifecycleTrackerProps {
  referral: ReferralItem;
  compact?: boolean;
}

/**
 * Separated 3-stage local referral tracker (KNW-05):
 *   01: Chuyển tiếp nội bộ (referral)
 *   02: Đã ghi nhận phản hồi owner (owner response recorded)
 *   03: Đóng hồ sơ (closure)
 * Strictly internal tracking — zero external messaging or CRM task creation.
 */
export function ReferralLifecycleTracker({
  referral,
  compact = false,
}: ReferralLifecycleTrackerProps) {
  const prefersReducedMotion = useReducedMotion();
  const stageIndex =
    referral.status === "closed" ? 2 : referral.status === "owner_responded" ? 1 : 0;

  const steps = [
    {
      index: 0,
      code: "01",
      title: "Chuyển tiếp nội bộ (referral)",
      shortTitle: "Chuyển tiếp nội bộ",
      icon: SendIcon,
      detail: `${referral.requester_id} · ${formatVnDateTime(referral.created_at)}`,
      isDone: stageIndex > 0,
      isCurrent: stageIndex === 0,
    },
    {
      index: 1,
      code: "02",
      title: "Đã ghi nhận phản hồi owner (owner response recorded)",
      shortTitle: "Đã ghi nhận phản hồi owner",
      icon: CheckCircleIcon,
      detail:
        referral.responded_by || referral.owner_responded_at
          ? [
              referral.responded_by ?? null,
              referral.owner_responded_at ? formatVnDateTime(referral.owner_responded_at) : null,
            ]
              .filter(Boolean)
              .join(" · ")
          : "Chờ owner ghi nhận phản hồi nội bộ",
      isDone: stageIndex > 1,
      isCurrent: stageIndex === 1,
    },
    {
      index: 2,
      code: "03",
      title: "Đóng hồ sơ (closure)",
      shortTitle: "Đóng hồ sơ",
      icon: LockIcon,
      detail:
        referral.closed_by || referral.closed_at
          ? [
              referral.closed_by ?? null,
              referral.closed_at ? formatVnDateTime(referral.closed_at) : null,
            ]
              .filter(Boolean)
              .join(" · ")
          : "Chờ xác nhận hoàn tất & đóng hồ sơ",
      isDone: stageIndex === 2,
      isCurrent: stageIndex === 2,
    },
  ];

  const progressRatio = stageIndex === 2 ? 1 : stageIndex === 1 ? 0.5 : 0.14;

  if (compact) {
    return (
      <div
        role="group"
        aria-label={`Tiến trình 3 bước phiếu ${referral.id}`}
        data-testid={`referral-tracker-${referral.id}`}
        style={{
          border: "1px solid var(--ckpa-border-hairline)",
          borderRadius: 10,
          backgroundColor: "var(--ckpa-surface-subtle)",
          padding: "8px 10px",
          display: "flex",
          flexDirection: "column",
          gap: 8,
        }}
      >
        <div
          style={{
            position: "relative",
            height: 3,
            borderRadius: 999,
            backgroundColor: "var(--ckpa-border-hairline)",
            overflow: "hidden",
          }}
        >
          <motion.div
            initial={false}
            animate={{ scaleX: progressRatio }}
            transition={prefersReducedMotion ? { duration: 0.01 } : SPRING_DRAWER}
            style={{
              transformOrigin: "left center",
              height: "100%",
              width: "100%",
              borderRadius: 999,
              backgroundColor:
                stageIndex === 2
                  ? "var(--ckpa-status-effective-fg)"
                  : "var(--ckpa-accent)",
            }}
          />
        </div>
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: 8,
            alignItems: "center",
          }}
        >
          {steps.map((step) => {
            const StepIcon = step.icon;
            const fg = step.isDone
              ? "var(--ckpa-status-effective-fg)"
              : step.isCurrent
                ? "var(--ckpa-accent-text)"
                : "var(--ckpa-text-muted)";
            const bg = step.isDone
              ? "var(--ckpa-status-effective-bg)"
              : step.isCurrent
                ? "var(--ckpa-accent-soft)"
                : "transparent";
            const border = step.isDone
              ? "var(--ckpa-status-effective-border)"
              : step.isCurrent
                ? "var(--ckpa-accent-border)"
                : "var(--ckpa-border-hairline)";
            return (
              <span
                key={step.code}
                aria-current={step.isCurrent ? "step" : undefined}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "3px 8px",
                  borderRadius: 999,
                  border: `1px solid ${border}`,
                  backgroundColor: bg,
                  color: fg,
                  fontSize: 12,
                  fontWeight: step.isCurrent || step.isDone ? 600 : 500,
                  lineHeight: "16px",
                }}
              >
                <span className="ckpa-mono tabular-nums" style={{ fontSize: 11, fontWeight: 700 }}>
                  {step.code}
                </span>
                <StepIcon width={12} height={12} />
                <span>{step.shortTitle}</span>
              </span>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div
      role="group"
      aria-label={`Theo dõi 3 bước chuyển xử lý nội bộ (KNW-05) cho phiếu ${referral.id}`}
      data-testid={`drawer-referral-tracker-${referral.id}`}
      style={{
        border: "1px solid var(--ckpa-border-hairline)",
        borderRadius: 12,
        backgroundColor: "var(--ckpa-surface-subtle)",
        padding: 12,
        display: "flex",
        flexDirection: "column",
        gap: 10,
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
        <Text type="supporting" weight="semibold">
          Tiến trình 3 bước nội bộ (KNW-05)
        </Text>
        <span
          className="ckpa-mono tabular-nums"
          style={{
            fontSize: 11,
            fontWeight: 600,
            color: "var(--ckpa-text-secondary)",
          }}
        >
          Bước {stageIndex + 1}/3 · Nội bộ
        </span>
      </div>

      <div
        style={{
          position: "relative",
          height: 4,
          borderRadius: 999,
          backgroundColor: "var(--ckpa-border-hairline)",
          overflow: "hidden",
        }}
      >
        <motion.div
          initial={false}
          animate={{ scaleX: progressRatio }}
          transition={prefersReducedMotion ? { duration: 0.01 } : SPRING_SNAPPY}
          style={{
            transformOrigin: "left center",
            height: "100%",
            width: "100%",
            borderRadius: 999,
            backgroundColor:
              stageIndex === 2 ? "var(--ckpa-status-effective-fg)" : "var(--ckpa-accent)",
          }}
        />
      </div>

      <VStack gap={2}>
        {steps.map((step) => {
          const StepIcon = step.icon;
          const fg = step.isDone
            ? "var(--ckpa-status-effective-fg)"
            : step.isCurrent
              ? "var(--ckpa-accent-text)"
              : "var(--ckpa-text-muted)";
          const bg = step.isDone
            ? "var(--ckpa-status-effective-bg)"
            : step.isCurrent
              ? "var(--ckpa-accent-soft)"
              : "var(--ckpa-surface-base)";
          const border = step.isDone
            ? "var(--ckpa-status-effective-border)"
            : step.isCurrent
              ? "var(--ckpa-accent-border)"
              : "var(--ckpa-border-hairline)";
          const stateLabel = step.isDone
            ? "Hoàn tất"
            : step.isCurrent
              ? "Hiện tại"
              : "Chờ xử lý";

          return (
            <div
              key={step.code}
              aria-current={step.isCurrent ? "step" : undefined}
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: 10,
                padding: "9px 10px",
                borderRadius: 9,
                border: `1px solid ${border}`,
                backgroundColor: bg,
              }}
            >
              <span
                className="ckpa-mono tabular-nums"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  minWidth: 28,
                  height: 28,
                  borderRadius: 7,
                  border: `1px solid ${border}`,
                  backgroundColor: "var(--ckpa-surface-base)",
                  color: fg,
                  fontSize: 11,
                  fontWeight: 700,
                  flexShrink: 0,
                }}
              >
                {step.code}
              </span>
              <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0, flex: 1 }}>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 8,
                  }}
                >
                  <span
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                      color: step.isDone || step.isCurrent ? "var(--ckpa-text-primary)" : "var(--ckpa-text-secondary)",
                      fontSize: 13,
                      fontWeight: step.isDone || step.isCurrent ? 600 : 500,
                    }}
                  >
                    <StepIcon width={14} height={14} style={{ color: fg, flexShrink: 0 }} />
                    <span>{step.title}</span>
                  </span>
                  <span
                    className="ckpa-mono tabular-nums"
                    style={{ fontSize: 11, fontWeight: 600, color: fg }}
                  >
                    {stateLabel}
                  </span>
                </div>
                <span
                  className="tabular-nums"
                  style={{ fontSize: 12, color: "var(--ckpa-text-secondary)" }}
                >
                  {step.detail}
                </span>
              </div>
            </div>
          );
        })}
      </VStack>

      <Text type="supporting" color="secondary">
        Chỉ theo dõi nội bộ · Không gửi thông điệp ra ngoài · Không tạo tác vụ CRM.
      </Text>
    </div>
  );
}

const POLICY_FAMILY_LABEL: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

const OWNER_LABEL: Record<string, string> = {
  policy_owner: "Chủ sở hữu chính sách",
  steward: "Quản trị tri thức (Steward)",
  knowledge_steward: "Quản trị tri thức (Steward)",
  referral_handler: "Người xử lý chuyển tiếp",
  administrator: "Quản trị viên hệ thống",
  privacy_security_owner: "Phụ trách Bảo mật & Dữ liệu",
};

function formatOwnerLabel(owner: string): string {
  return normalizeVi(OWNER_LABEL[owner] ?? owner);
}

function formatContextValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Có" : "Không";
  if (Array.isArray(value)) {
    return value.length > 0 ? value.map((item) => String(item)).join(", ") : "—";
  }
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

export interface ReferralDetailDrawerProps {
  referralId: string | null;
  currentUserId: string | null;
  isReferralHandler: boolean;
  onClose: () => void;
  onUpdated: (updated: ReferralItem) => void;
}

export default function ReferralDetailDrawer({
  referralId,
  currentUserId,
  isReferralHandler,
  onClose,
  onUpdated,
}: ReferralDetailDrawerProps) {
  const [referral, setReferral] = useState<ReferralItem | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedLink, setCopiedLink] = useState(false);

  const [updateExpanded, setUpdateExpanded] = useState(false);
  const [targetStatus, setTargetStatus] = useState<"owner_responded" | "closed">("owner_responded");
  const [ownerResponse, setOwnerResponse] = useState("");
  const [resolutionNote, setResolutionNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [updateError, setUpdateError] = useState<string | null>(null);

  const isOpen = Boolean(referralId);

  const syncDraftFromReferral = useCallback((item: ReferralItem) => {
    setTargetStatus(item.status === "owner_responded" ? "closed" : "owner_responded");
    setOwnerResponse(item.owner_response ?? "");
    setResolutionNote(item.resolution_note ?? "");
    setUpdateError(null);
  }, []);

  const loadDetail = useCallback(
    async (id: string) => {
      setLoading(true);
      setError(null);
      try {
        const data = await getReferralDetail(id);
        setReferral(data);
        syncDraftFromReferral(data);
      } catch (err) {
        setReferral(null);
        setError(formatApiError(err, "Không thể tải chi tiết phiếu chuyển xử lý."));
      } finally {
        setLoading(false);
      }
    },
    [syncDraftFromReferral]
  );

  useEffect(() => {
    if (!referralId) {
      setReferral(null);
      setError(null);
      setUpdateExpanded(false);
      setCopiedLink(false);
      return;
    }
    setUpdateExpanded(false);
    void loadDetail(referralId);
  }, [referralId, loadDetail]);

  const isSelfCreated = Boolean(
    referral && currentUserId && referral.requester_id === currentUserId
  );

  const canUpdateThis = Boolean(
    referral &&
      referral.status !== "closed" &&
      isReferralHandler &&
      currentUserId &&
      !isSelfCreated
  );

  const nextStatusOptions = useMemo(() => {
    if (!referral) return [];
    return referral.status === "referred"
      ? [{ value: "owner_responded", label: "Chủ chính sách đã phản hồi" }]
      : [{ value: "closed", label: "Đã đóng" }];
  }, [referral]);

  const activeDraftText = targetStatus === "owner_responded" ? ownerResponse : resolutionNote;
  const draftPiiHits = activeDraftText.trim() ? detectSuspectedPii(activeDraftText) : [];

  const minimalContextEntries = useMemo(() => {
    if (!referral?.minimal_context) return [];
    return Object.entries(referral.minimal_context);
  }, [referral]);

  async function handleCopyDeepLink() {
    if (!referralId || typeof window === "undefined") return;
    const url = `${window.location.origin}/referrals?id=${encodeURIComponent(referralId)}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopiedLink(true);
      window.setTimeout(() => setCopiedLink(false), 2000);
    } catch {
      // Ignore clipboard permission errors silently
    }
  }

  async function handleSubmitUpdate() {
    if (!referral || saving || !canUpdateThis) return;

    const trimmedResponse = ownerResponse.trim();
    const trimmedNote = resolutionNote.trim();
    if (targetStatus === "owner_responded" && trimmedResponse.length < 3) {
      setUpdateError("Nội dung phản hồi của người xử lý phải có ít nhất 3 ký tự.");
      return;
    }

    setSaving(true);
    setUpdateError(null);
    try {
      const updated = await updateLocalReferral(referral.id, {
        status: targetStatus,
        owner_response: targetStatus === "owner_responded" ? trimmedResponse : undefined,
        resolution_note: targetStatus === "closed" && trimmedNote ? trimmedNote : undefined,
      });
      setReferral(updated);
      syncDraftFromReferral(updated);
      setUpdateExpanded(false);
      onUpdated(updated);
    } catch (err) {
      setUpdateError(formatApiError(err, "Không thể cập nhật phiếu chuyển xử lý."));
    } finally {
      setSaving(false);
    }
  }

  const statusMeta = referral
    ? (REFERRAL_STATUS_META[referral.status] ?? {
        label: referral.status,
        tone: "neutral" as StatusTone,
        variant: "draft" as StatusBadgeVariant,
      })
    : null;

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
      label="Chi tiết phiếu chuyển xử lý"
      width={580}
      data-testid="referral-detail-drawer"
    >
      <Layout
        height="fill"
        header={
          <DrawerHeader
            title="Chi tiết phiếu chuyển xử lý"
            subtitle={referralId ? `Mã phiếu: ${referralId}` : undefined}
            hasDivider
            onOpenChange={(nextOpen) => {
              if (!nextOpen) onClose();
            }}
            endContent={
              <HStack align="center" gap={2}>
                <IconButton
                  icon={<Icon icon={copiedLink ? "checkDouble" : CopyIcon} />}
                  label="Sao chép liên kết phiếu"
                  tooltip={copiedLink ? "Đã sao chép liên kết" : "Sao chép liên kết trực tiếp (?id=)"}
                  variant="ghost"
                  size="sm"
                  isDisabled={!referralId}
                  onClick={() => void handleCopyDeepLink()}
                />
                {canUpdateThis && (
                  <IconButton
                    icon={<Icon icon={EditIcon} />}
                    label="Mở biểu mẫu cập nhật trạng thái phiếu"
                    tooltip={updateExpanded ? "Ẩn biểu mẫu cập nhật" : "Phản hồi / Đóng phiếu"}
                    variant={updateExpanded ? "secondary" : "ghost"}
                    size="sm"
                    onClick={() => setUpdateExpanded((current) => !current)}
                  />
                )}
                <IconButton
                  icon={<Icon icon={RefreshIcon} />}
                  label="Tải lại chi tiết phiếu"
                  tooltip="Làm mới dữ liệu từ máy chủ"
                  variant="ghost"
                  size="sm"
                  isLoading={loading}
                  isDisabled={loading || !referralId}
                  onClick={() => {
                    if (referralId) void loadDetail(referralId);
                  }}
                />
              </HStack>
            }
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack gap={4}>
              {loading && !referral && (
                <VStack role="status" aria-label="Đang tải chi tiết phiếu chuyển xử lý">
                  <SkeletonCard lines={5} label="Đang tải chi tiết phiếu chuyển xử lý" />
                </VStack>
              )}

              {error && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  title="Không thể tải chi tiết phiếu"
                  description={error}
                />
              )}

              {referral && statusMeta && (
                <PrecisionFade key={referral.id} y={8} duration={0.28}>
                <VStack gap={4}>
                  <HStack justify="between" align="center" wrap="wrap" gap={2}>
                    <HStack align="center" wrap="wrap" gap={2}>
                      <Code>{referral.id}</Code>
                      <Token
                        label={
                          POLICY_FAMILY_LABEL[referral.policy_family] ?? referral.policy_family
                        }
                        size="sm"
                      />
                      {statusMeta.priorityCue && statusMeta.priorityTone && (
                        <StatusBadge
                          tone={statusMeta.priorityTone}
                          label={statusMeta.priorityCue}
                          dot={false}
                        />
                      )}
                    </HStack>
                    <StatusBadge
                      variant={statusMeta.variant}
                      tone={statusMeta.tone}
                      label={statusMeta.label}
                    />
                  </HStack>

                  <ReferralLifecycleTracker referral={referral} />

                  <Card variant="muted" padding={3}>
                    <VStack gap={1}>
                      <Text type="supporting" color="secondary">
                        Tóm tắt câu hỏi / tình huống
                      </Text>
                      <Text as="p">{normalizeVi(referral.question_summary)}</Text>
                    </VStack>
                  </Card>

                  <MetadataList columns={2} label={{ position: "top" }}>
                    <MetadataListItem label="Mã yêu cầu">
                      <Code>{referral.task_id}</Code>
                    </MetadataListItem>
                    <MetadataListItem label="Người xử lý">
                      <Text weight="semibold">{formatOwnerLabel(referral.target_owner)}</Text>
                    </MetadataListItem>
                    <MetadataListItem label="Vai trò phụ trách">
                      <Text>{formatOwnerLabel(referral.owner_role ?? referral.target_owner)}</Text>
                    </MetadataListItem>
                    <MetadataListItem label="Người tạo phiếu">
                      <Code color="secondary">{referral.requester_id}</Code>
                    </MetadataListItem>
                    <MetadataListItem label="Thời điểm tạo">
                      <Text>{formatVnDateTime(referral.created_at)}</Text>
                    </MetadataListItem>
                    {referral.answer_package_id && (
                      <MetadataListItem label="Mã gói trả lời">
                        <Code color="secondary">{referral.answer_package_id}</Code>
                      </MetadataListItem>
                    )}
                  </MetadataList>

                  {referral.hold_reason && (
                    <Banner
                      status="warning"
                      collapsible={false}
                      title="Lý do tạm dừng"
                      description={normalizeVi(referral.hold_reason)}
                    />
                  )}

                  {minimalContextEntries.length > 0 && (
                    <Collapsible
                      defaultIsOpen={false}
                      trigger={
                        <Text weight="semibold" type="supporting">
                          Ngữ cảnh tối thiểu &amp; Siêu dữ liệu ({minimalContextEntries.length})
                        </Text>
                      }
                    >
                      <Card variant="muted" padding={3}>
                        <MetadataList columns={2} label={{ position: "top" }}>
                          {minimalContextEntries.map(([key, value]) => (
                            <MetadataListItem key={key} label={key}>
                              <Code color="secondary">{formatContextValue(value)}</Code>
                            </MetadataListItem>
                          ))}
                        </MetadataList>
                      </Card>
                    </Collapsible>
                  )}

                  {referral.owner_response && (
                    <Card variant="muted" padding={3}>
                      <VStack gap={1}>
                        <Text type="supporting" weight="semibold">
                          Phản hồi xử lý
                        </Text>
                        <Text as="p">{normalizeVi(referral.owner_response)}</Text>
                        {(referral.responded_by || referral.owner_responded_at) && (
                          <Code
                            color="secondary"
                            data-testid={`drawer-referral-responded-audit-${referral.id}`}
                          >
                            {referral.responded_by
                              ? `Người phản hồi: ${referral.responded_by}`
                              : ""}
                            {referral.responded_by && referral.owner_responded_at ? " · " : ""}
                            {referral.owner_responded_at
                              ? `Lúc: ${formatVnDateTime(referral.owner_responded_at)}`
                              : ""}
                          </Code>
                        )}
                      </VStack>
                    </Card>
                  )}

                  {(referral.resolution_note || referral.closed_by || referral.closed_at) && (
                    <Card variant="muted" padding={3}>
                      <VStack gap={1}>
                        <Text type="supporting" weight="semibold">
                          Thông tin đóng phiếu
                        </Text>
                        {referral.resolution_note && (
                          <Text as="p" type="supporting">
                            {normalizeVi(referral.resolution_note)}
                          </Text>
                        )}
                        {(referral.closed_by || referral.closed_at) && (
                          <Code
                            color="secondary"
                            data-testid={`drawer-referral-closed-audit-${referral.id}`}
                          >
                            {referral.closed_by ? `Người đóng phiếu: ${referral.closed_by}` : ""}
                            {referral.closed_by && referral.closed_at ? " · " : ""}
                            {referral.closed_at
                              ? `Đóng lúc: ${formatVnDateTime(referral.closed_at)}`
                              : ""}
                          </Code>
                        )}
                      </VStack>
                    </Card>
                  )}

                  {isReferralHandler && isSelfCreated && referral.status !== "closed" && (
                    <Banner
                      status="info"
                      collapsible={false}
                      data-testid="referral-sod-self-guard"
                      title="Bảo vệ tách bạch trách nhiệm (SoD)"
                      description="Bạn là người tạo phiếu này nên không thể tự phản hồi hoặc đóng phiếu. Vui lòng chờ người xử lý khác thực hiện."
                    />
                  )}

                  {canUpdateThis && updateExpanded && (
                    <VStack gap={3} data-testid="drawer-referral-update-form">
                      <Divider />
                      <Text weight="semibold">Cập nhật trạng thái phiếu (3 trạng thái KNW 05)</Text>

                      {updateError && (
                        <Banner
                          status="error"
                          collapsible={false}
                          role="alert"
                          title="Không thể cập nhật"
                          description={updateError}
                        />
                      )}

                      <Selector
                        label="Trạng thái tiếp theo"
                        options={nextStatusOptions}
                        value={targetStatus}
                        isDisabled={saving}
                        onChange={(val) => {
                          if (val === "owner_responded" || val === "closed") {
                            setTargetStatus(val);
                          }
                        }}
                      />

                      {targetStatus === "owner_responded" ? (
                        <TextArea
                          label="Phản hồi của người xử lý"
                          placeholder="Nhập hướng dẫn hoặc quyết định xử lý (tối thiểu 3 ký tự, không nhập PII)..."
                          isRequired
                          rows={3}
                          value={ownerResponse}
                          isDisabled={saving}
                          onChange={setOwnerResponse}
                        />
                      ) : (
                        <TextArea
                          label="Ghi chú đóng phiếu"
                          isOptional
                          placeholder="Ghi chú xác nhận kết quả xử lý (tùy chọn)..."
                          rows={2}
                          value={resolutionNote}
                          isDisabled={saving}
                          onChange={setResolutionNote}
                        />
                      )}

                      {draftPiiHits.length > 0 && (
                        <Banner
                          status="warning"
                          collapsible={false}
                          role="alert"
                          data-testid={`drawer-referral-update-pii-warning-${referral.id}`}
                          title={`Cảnh báo SEC 02: phát hiện ${draftPiiHits.join(", ")}`}
                          description="Vui lòng ẩn danh thông tin nhạy cảm trước khi lưu phản hồi."
                        />
                      )}

                      <HStack justify="end" gap={2}>
                        <Button
                          label="Hủy"
                          variant="ghost"
                          size="sm"
                          isDisabled={saving}
                          onClick={() => setUpdateExpanded(false)}
                        />
                        <Button
                          label={saving ? "Đang lưu..." : "Lưu cập nhật"}
                          variant="primary"
                          size="sm"
                          isLoading={saving}
                          isDisabled={saving}
                          onClick={() => void handleSubmitUpdate()}
                        />
                      </HStack>
                    </VStack>
                  )}
                </VStack>
                </PrecisionFade>
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={4}>
            <HStack justify="between" align="center" gap={2}>
              <Code color="secondary">{referralId ?? ""}</Code>
              <HStack align="center" gap={2}>
                {canUpdateThis && !updateExpanded && (
                  <Button
                    label={
                      referral?.status === "referred" ? "Phản hồi phiếu" : "Đóng phiếu"
                    }
                    variant="secondary"
                    size="sm"
                    onClick={() => setUpdateExpanded(true)}
                  />
                )}
                <Button label="Đóng" variant="ghost" size="sm" onClick={onClose} />
              </HStack>
            </HStack>
          </LayoutFooter>
        }
      />
    </Drawer>
  );
}
