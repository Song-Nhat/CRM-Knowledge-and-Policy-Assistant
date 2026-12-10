import Link from "next/link";

export default function NotFound() {
  return (
    <main
      style={{
        maxWidth: "600px",
        margin: "48px auto",
        padding: "24px",
        background: "var(--bg-surface)",
        border: "1px solid var(--border-subtle)",
        borderRadius: "var(--radius-lg)",
        boxShadow: "var(--shadow-sm)",
      }}
    >
      <div
        className="mono"
        style={{
          display: "inline-block",
          padding: "4px 10px",
          borderRadius: "var(--radius-pill)",
          background: "var(--neutral-bg)",
          color: "var(--neutral-fg)",
          fontSize: "12px",
          fontWeight: 600,
          marginBottom: "12px",
        }}
      >
        404 · Không tìm thấy trang
      </div>
      <h1
        style={{
          margin: "0 0 8px",
          fontSize: "20px",
          fontWeight: 700,
          color: "var(--text-primary)",
        }}
      >
        Đường dẫn bạn yêu cầu không tồn tại
      </h1>
      <p style={{ margin: "0 0 18px", color: "var(--text-secondary)" }}>
        Vui lòng quay lại khu vực Tra cứu chính sách, mở Kho nguồn hoặc kiểm tra danh sách Chuyển
        xử lý.
      </p>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "10px" }}>
        <Link
          href="/chat"
          style={{
            padding: "8px 16px",
            borderRadius: "var(--radius-sm)",
            background: "var(--brand-primary)",
            color: "#FFFFFF",
            fontWeight: 600,
          }}
        >
          Tra cứu chính sách
        </Link>
        <Link
          href="/evidence"
          style={{
            padding: "8px 16px",
            borderRadius: "var(--radius-sm)",
            border: "1px solid var(--border-strong)",
            background: "var(--bg-surface)",
            color: "var(--text-primary)",
            fontWeight: 500,
          }}
        >
          Kho nguồn
        </Link>
        <Link
          href="/referrals"
          style={{
            padding: "8px 16px",
            borderRadius: "var(--radius-sm)",
            border: "1px solid var(--border-strong)",
            background: "var(--bg-surface)",
            color: "var(--text-primary)",
            fontWeight: 500,
          }}
        >
          Chuyển xử lý
        </Link>
      </div>
    </main>
  );
}
