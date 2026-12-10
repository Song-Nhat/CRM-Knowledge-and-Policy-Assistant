"use client";

import { useEffect, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { ClickableCard } from "@astryxdesign/core/ClickableCard";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { StatusBadge, type StatusTone } from "../components/ui/StatusBadge";
import {
  getStoredUserProfile,
  subscribeAuthChange,
  type UserProfile,
} from "../lib/api";

const ADMIN_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
  "independent_evaluator",
]);

interface WorkspaceCardItem {
  href: string;
  key: "chat" | "evidence" | "referrals" | "admin";
  icon: "search" | "info" | "clock" | "wrench";
  title: string;
  description: string;
  badgeLabel: string;
  badgeTone: StatusTone;
  ctaLabel: string;
  adminOnly?: boolean;
}

const WORKSPACES: WorkspaceCardItem[] = [
  {
    href: "/chat",
    key: "chat",
    icon: "search",
    title: "Tra cứu chính sách",
    description:
      "Đặt câu hỏi theo phạm vi áp dụng để nhận hướng dẫn thực hiện kèm thông số trọng yếu và trích dẫn nguyên văn.",
    badgeLabel: "Chính",
    badgeTone: "crit",
    ctaLabel: "Mở trang tra cứu",
  },
  {
    href: "/evidence",
    key: "evidence",
    icon: "info",
    title: "Kho nguồn và phiên bản",
    description:
      "Đọc toàn văn điều khoản gốc, kiểm tra ngày hiệu lực, lịch sử phiên bản và nhóm đối tượng được phép xem.",
    badgeLabel: "Tài liệu gốc",
    badgeTone: "ok",
    ctaLabel: "Xem kho nguồn",
  },
  {
    href: "/referrals",
    key: "referrals",
    icon: "clock",
    title: "Chuyển xử lý và phản hồi",
    description:
      "Theo dõi phiếu chuyển tới chủ sở hữu chính sách và các góp ý cần rà soát trong hàng đợi tri thức.",
    badgeLabel: "Phối hợp",
    badgeTone: "warn",
    ctaLabel: "Mở hàng đợi",
  },
  {
    href: "/admin",
    key: "admin",
    icon: "wrench",
    title: "Quản trị và thu hồi",
    description:
      "Nhập dữ liệu chuẩn, cập nhật trạng thái ban hành, thu hồi khẩn cấp văn bản hết hiệu lực và xuất dữ liệu mở.",
    badgeLabel: "Quản trị",
    badgeTone: "neutral",
    ctaLabel: "Vào khu quản trị",
    adminOnly: true,
  },
];

export default function HomePage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);

  useEffect(() => {
    const syncProfile = () => setProfile(getStoredUserProfile());
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  const canAccessAdmin = Boolean(profile?.roles?.some((role) => ADMIN_ROLES.has(role)));
  const visibleWorkspaces = canAccessAdmin
    ? WORKSPACES
    : WORKSPACES.filter((item) => !item.adminOnly);

  return (
    <VStack gap={6}>
      <VStack gap={2}>
        <Heading level={1}>Không gian tra cứu chính sách SongNhat</Heading>
        <Text as="p" color="secondary">
          Chọn khu vực làm việc phù hợp để tra cứu quy định CRM đang hiệu lực, kiểm tra điều khoản
          gốc hoặc theo dõi yêu cầu chuyển xử lý.
        </Text>
      </VStack>

      <Grid
        columns={{ minWidth: 260 }}
        gap={3}
        aria-label="Các khu vực làm việc"
      >
        {visibleWorkspaces.map((item) => (
          <ClickableCard
            key={item.href}
            href={item.href}
            label={`${item.title} — ${item.ctaLabel}`}
            padding={4}
            data-testid={`home-card-${item.key}`}
          >
            <VStack gap={4} justify="between" height="100%">
              <VStack gap={3}>
                <HStack justify="between" align="center" gap={2}>
                  <Icon icon={item.icon} color="accent" size="md" />
                  <StatusBadge tone={item.badgeTone} label={item.badgeLabel} dot={false} />
                </HStack>

                <VStack gap={1}>
                  <Heading level={2}>{item.title}</Heading>
                  <Text as="p" type="supporting" color="secondary">
                    {item.description}
                  </Text>
                </VStack>
              </VStack>

              <HStack align="center" gap={1}>
                <Text type="label" weight="semibold" color="accent">
                  {item.ctaLabel}
                </Text>
                <Icon icon="chevronRight" color="accent" size="sm" />
              </HStack>
            </VStack>
          </ClickableCard>
        ))}
      </Grid>

      <Banner
        status="warning"
        collapsible={false}
        role="note"
        title="Lưu ý sử dụng nội bộ & phương án dự phòng"
        description="Đối chiếu bối cảnh thực tế, nguồn đang hiệu lực và thẩm quyền duyệt trước khi áp dụng. Không nhập số điện thoại, email, CCCD hoặc mã số thuế của khách hàng. Khi hệ thống tạm khóa, tra cứu hai tệp CSV đã phê duyệt trong kho nội bộ (hỗ trợ từ 08:00 đến 17:00 giờ Việt Nam)."
      />
    </VStack>
  );
}
