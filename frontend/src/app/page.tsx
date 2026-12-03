import Link from "next/link";

const WORKSPACES = [
  {
    href: "/chat",
    code: "/chat",
    title: "Tra cứu chính sách",
    subtitle: "Hỏi đáp chính sách (trái) & bằng chứng, trường trọng yếu (phải).",
    badge: "Workspace",
  },
  {
    href: "/evidence",
    code: "/evidence",
    title: "Kho nguồn & Phiên bản",
    subtitle: "Nguyên văn điều khoản gốc, lịch sử phiên bản và quyền audience.",
    badge: "KNW 02",
  },
  {
    href: "/referrals",
    code: "/referrals",
    title: "Chuyển xử lý & Phản hồi",
    subtitle: "Theo dõi phiếu chuyển chủ sở hữu & hàng đợi Steward (KNW 07).",
    badge: "KNW 06",
  },
  {
    href: "/admin",
    code: "/admin",
    title: "Quản trị & Thu hồi",
    subtitle: "Thông số Base Scope, thu hồi khẩn cấp ≤ 5 phút & xuất mở (OPS 08).",
    badge: "Admin",
  },
];

export default function HomePage() {
  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
          gap: 14,
        }}
      >
        {WORKSPACES.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="ckpa-card"
            style={{
              display: "grid",
              gap: 8,
              transition: "border-color 150ms ease",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span style={{ fontWeight: 600, fontSize: 15, color: "var(--text-primary)" }}>
                {item.title}
              </span>
              <span className="ckpa-chip mono">{item.badge}</span>
            </div>
            <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
              {item.subtitle}
            </p>
            <span className="mono" style={{ fontSize: 12, color: "var(--accent-primary)" }}>
              {item.code} →
            </span>
          </Link>
        ))}
      </div>

      <div
        role="note"
        className="ckpa-card"
        style={{
          background: "var(--warn-bg)",
          borderColor: "var(--warn-border)",
          color: "var(--warn-fg)",
          display: "grid",
          gap: 6,
          padding: "12px 16px",
          fontSize: 12.5,
        }}
      >
        <div>
          <strong>SEC 02 · Nội bộ:</strong> Kiểm tra hoàn cảnh, nguồn hiện hành và thẩm quyền trước khi hành động; không nhập SĐT, email hoặc CCCD/MST khách hàng.
        </div>
        <div>
          <strong>OPS 05 · Dự phòng:</strong> Khi hệ thống tạm khóa, tra cứu 2 tệp CSV đã phê duyệt tại kho nội bộ (08:00–17:00 VN).
        </div>
      </div>
    </div>
  );
}
