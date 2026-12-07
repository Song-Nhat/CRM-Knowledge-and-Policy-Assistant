"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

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
    title: "Quản trị và thu hồi",
    description:
      "Nhập dữ liệu chuẩn, cập nhật trạng thái ban hành, thu hồi khẩn cấp văn bản hết hiệu lực và xuất dữ liệu mở.",
    badgeLabel: "Quản trị",
    badgeTone: "neutral",
    ctaLabel: "Vào khu quản trị",
    adminOnly: true,
  },
];

function WorkspaceIcon({ kind }: { kind: WorkspaceCardItem["key"] }) {
  const shared = {
    width: 18,
    height: 18,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };

  if (kind === "chat") {
    return (
      <svg {...shared}>
        <circle cx="11" cy="11" r="8" />
        <path d="m21 21-4.3-4.3" />
      </svg>
    );
  }
  if (kind === "evidence") {
    return (
      <svg {...shared}>
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <polyline points="14 2 14 8 20 8" />
        <line x1="8" y1="13" x2="16" y2="13" />
        <line x1="8" y1="17" x2="13" y2="17" />
      </svg>
    );
  }
  if (kind === "referrals") {
    return (
      <svg {...shared}>
        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
      </svg>
    );
  }
  return (
    <svg {...shared}>
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    </svg>
  );
}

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
    <div style={{ display: "grid", gap: 20 }}>
      <header style={{ display: "grid", gap: 6 }}>
        <h1
          style={{
            margin: 0,
            fontSize: 22,
            fontWeight: 700,
            color: "var(--brand-primary)",
            letterSpacing: "-0.01em",
          }}
        >
          Không gian tra cứu chính sách SongNhat
        </h1>
        <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", maxWidth: 720 }}>
          Chọn khu vực làm việc phù hợp để tra cứu quy định CRM đang hiệu lực, kiểm tra điều khoản
          gốc hoặc theo dõi yêu cầu chuyển xử lý.
        </p>
      </header>

      <section
        aria-label="Các khu vực làm việc"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
          gap: 14,
        }}
      >
        {visibleWorkspaces.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="ckpa-card ckpa-card-interactive"
            style={{
              display: "grid",
              alignContent: "space-between",
              gap: 12,
              padding: 18,
            }}
          >
            <div style={{ display: "grid", gap: 10 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 10,
                }}
              >
                <span
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: "var(--radius-sm)",
                    background: "var(--brand-accent-soft)",
                    color: "var(--brand-accent)",
                    display: "grid",
                    placeItems: "center",
                    flexShrink: 0,
                  }}
                >
                  <WorkspaceIcon kind={item.key} />
                </span>
                <StatusBadge tone={item.badgeTone} label={item.badgeLabel} dot={false} />
              </div>

              <div style={{ display: "grid", gap: 4 }}>
                <h2
                  style={{
                    margin: 0,
                    fontSize: 15.5,
                    fontWeight: 700,
                    color: "var(--text-primary)",
                  }}
                >
                  {item.title}
                </h2>
                <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.55 }}>
                  {item.description}
                </p>
              </div>
            </div>

            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                fontSize: 13,
                fontWeight: 600,
                color: "var(--brand-accent)",
              }}
            >
              <span>{item.ctaLabel}</span>
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M5 12h14" />
                <path d="m12 5 7 7-7 7" />
              </svg>
            </span>
          </Link>
        ))}
      </section>

      <div
        role="note"
        className="ckpa-card"
        style={{
          background: "var(--warn-bg)",
          borderColor: "var(--warn-border)",
          color: "var(--warn-fg)",
          display: "grid",
          gap: 8,
          padding: "14px 16px",
          fontSize: 13,
        }}
      >
        <div>
          <strong>Lưu ý sử dụng nội bộ:</strong> Đối chiếu bối cảnh thực tế, nguồn đang hiệu lực và
          thẩm quyền duyệt trước khi áp dụng. Không nhập số điện thoại, email, CCCD hoặc mã số thuế
          của khách hàng.
        </div>
        <div>
          <strong>Phương án dự phòng:</strong> Khi hệ thống tạm khóa, tra cứu hai tệp CSV đã phê
          duyệt trong kho nội bộ (hỗ trợ từ 08:00 đến 17:00 giờ Việt Nam).
        </div>
      </div>
    </div>
  );
}
