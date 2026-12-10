"use client";

import Link from "next/link";

interface RouteErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function RouteError({ error, reset }: RouteErrorProps) {
  return (
    <main
      role="alert"
      style={{
        maxWidth: "640px",
        margin: "48px auto",
        padding: "24px",
        background: "var(--bg-surface)",
        border: "1px solid var(--err-border)",
        borderRadius: "var(--radius-lg)",
        boxShadow: "var(--shadow-sm)",
      }}
    >
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: "8px",
          padding: "4px 10px",
          borderRadius: "var(--radius-pill)",
          background: "var(--err-bg)",
          color: "var(--err-fg)",
          fontSize: "12px",
          fontWeight: 600,
          marginBottom: "12px",
        }}
      >
        Chế độ an toàn (Fail-Closed)
      </div>
      <h1
        style={{
          margin: "0 0 8px",
          fontSize: "20px",
          fontWeight: 700,
          color: "var(--text-primary)",
        }}
      >
        Đã xảy ra sự cố hiển thị màn hình
      </h1>
      <p style={{ margin: "0 0 16px", color: "var(--text-secondary)" }}>
        Hệ thống tạm dừng hiển thị màn hình hiện tại để tránh thông tin không chính xác. Bạn có
        thể thử tải lại hoặc chuyển sang tra cứu thủ công tại Kho nguồn / tạo phiếu Chuyển xử lý.
      </p>
      {error?.digest ? (
        <p
          className="mono"
          style={{
            margin: "0 0 16px",
            fontSize: "12px",
            color: "var(--text-muted)",
            background: "var(--bg-subtle)",
            padding: "8px 12px",
            borderRadius: "var(--radius-sm)",
          }}
        >
          Mã sự cố: {error.digest}
        </p>
      ) : null}
      <div style={{ display: "flex", flexWrap: "wrap", gap: "10px" }}>
        <button
          type="button"
          onClick={() => reset()}
          style={{
            padding: "8px 16px",
            borderRadius: "var(--radius-sm)",
            border: "none",
            background: "var(--brand-primary)",
            color: "#FFFFFF",
            fontWeight: 600,
          }}
        >
          Thử tải lại
        </button>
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
          Mở Kho nguồn thủ công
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
          Tạo phiếu Chuyển xử lý
        </Link>
      </div>
    </main>
  );
}
