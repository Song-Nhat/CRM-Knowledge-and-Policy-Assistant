"use client";

/**
 * ReferralDetailDrawer (T022 — US4)
 * Astryx Drawer calling GET /api/v1/referral/{referral_id} with icon-triggered
 * 3-state update (PATCH /api/v1/referral/{referral_id}) preserving the SoD
 * self-update guard (requester_id !== currentUserId).
 */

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
import type { PolicyFamily, ReferralItem, ReferralStatus } from "../../types/answer";
import { EditIcon, RefreshIcon } from "../icons";
import { SkeletonCard } from "../ui/Skeleton";
import { StatusBadge, type StatusTone } from "../ui/StatusBadge";

const REFERRAL_STATUS_META: Record<
  ReferralStatus,
  { label: string; tone: StatusTone; priorityCue?: string; priorityTone?: StatusTone }
> = {
  referred: {
    label: "Chờ xử lý",
    tone: "warn",
    priorityCue: "Cần xử lý",
    priorityTone: "warn",
  },
  owner_responded: {
    label: "Chủ chính sách đã phản hồi",
    tone: "crit",
    priorityCue: "Chờ xác nhận đóng",
    priorityTone: "crit",
  },
  closed: {
    label: "Đã đóng",
    tone: "ok",
  },
};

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
              <HStack align="center" gap={1}>
                <IconButton
                  icon={<Icon icon={copiedLink ? "checkDouble" : "copy"} />}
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
                <VStack gap={4}>
                  <HStack justify="between" align="center" wrap="wrap" gap={2}>
                    <HStack align="center" wrap="wrap" gap={1.5}>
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
                    <StatusBadge tone={statusMeta.tone} label={statusMeta.label} />
                  </HStack>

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
                      title="Lý do tạm dừng (Hold)"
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
