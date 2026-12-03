"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

const NAV_ITEMS = [
  { href: "/chat", label: "Tra cứu", key: "chat" },
  { href: "/evidence", label: "Kho nguồn", key: "evidence" },
  { href: "/referrals", label: "Chuyển xử lý", key: "referrals" },
  { href: "/admin", label: "Quản trị", key: "admin" },
];

const ROUTE_TITLES: Record<string, string> = {
  "/": "Tổng quan",
  "/chat": "Tra cứu chính sách",
  "/evidence": "Kho nguồn & Phiên bản",
  "/referrals": "Chuyển xử lý & Phản hồi",
  "/admin": "Quản trị & Thu hồi",
};

function NavIcon({ itemKey }: { itemKey: string }) {
  const props = {
    width: 16,
    height: 16,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };

  if (itemKey === "chat") {
    return (
      <svg {...props}>
        <circle cx="11" cy="11" r="8" />
        <path d="m21 21-4.3-4.3" />
      </svg>
    );
  }
  if (itemKey === "evidence") {
    return (
      <svg {...props}>
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <polyline points="14 2 14 8 20 8" />
      </svg>
    );
  }
  if (itemKey === "referrals") {
    return (
      <svg {...props}>
        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
      </svg>
    );
  }
  return (
    <svg {...props}>
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    </svg>
  );
}

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const [fallbackOpen, setFallbackOpen] = useState(false);
  const title = ROUTE_TITLES[pathname] ?? "SongNhat CKPA";

  return (
    <div className="ckpa-shell">
      <aside className="ckpa-sidebar" aria-label="Điều hướng chính">
        <Link href="/" className="ckpa-brand">
          <span className="ckpa-brand-mark" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <path d="M12 2L2 7l10 5 10-5-10-5z" />
              <path d="M2 17l10 5 10-5" />
            </svg>
          </span>
          <span>SongNhat CKPA</span>
        </Link>

        <nav className="ckpa-nav">
          {NAV_ITEMS.map((item) => {
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`ckpa-nav-link ${active ? "is-active" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                <NavIcon itemKey={item.key} />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="ckpa-sidebar-foot">
          <span className="ckpa-chip">Base Scope · O1 OFF</span>
          <span style={{ fontSize: 11.5, color: "var(--text-muted)", paddingLeft: 2 }}>
            Asia/Ho_Chi_Minh
          </span>
        </div>
      </aside>

      <div className="ckpa-main-col">
        <header className="ckpa-topbar">
          <div style={{ fontWeight: 600, fontSize: 14.5 }}>{title}</div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span
              className="ckpa-pill"
              style={{ backgroundColor: "var(--ok-bg)", color: "var(--ok-fg)" }}
            >
              <span
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: "50%",
                  backgroundColor: "currentColor",
                }}
              />
              Verified · No-Stream
            </span>
            <button
              type="button"
              onClick={() => setFallbackOpen((v) => !v)}
              className="ckpa-chip"
              aria-expanded={fallbackOpen}
            >
              OPS 05 · Dự phòng
            </button>
          </div>
        </header>

        {fallbackOpen && (
          <div
            role="note"
            style={{
              background: "var(--warn-bg)",
              borderBottom: "1px solid var(--warn-border)",
              color: "var(--warn-fg)",
              padding: "10px 24px",
              fontSize: 12.5,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 12,
            }}
          >
            <span>
              <strong>Dự phòng thủ công (OPS 05):</strong> Khi hệ thống tạm khóa, tra cứu 2 tệp CSV
              đã phê duyệt tại kho nội bộ (08:00–17:00 VN).
            </span>
            <button
              type="button"
              onClick={() => setFallbackOpen(false)}
              className="ckpa-chip"
              style={{ background: "#fff", borderColor: "var(--warn-border)" }}
            >
              Đóng
            </button>
          </div>
        )}

        <main className="ckpa-content">{children}</main>
      </div>
    </div>
  );
}
