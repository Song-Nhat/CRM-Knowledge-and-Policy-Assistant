"use client";

interface GlobalErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <html lang="vi">
      <body
        style={{
          margin: 0,
          padding: "32px 16px",
          backgroundColor: "#F8FAFC",
          color: "#0F172A",
          fontFamily: "system-ui, -apple-system, BlinkMacSystemFont, sans-serif",
          lineHeight: 1.55,
        }}
      >
        <main
          role="alert"
          style={{
            maxWidth: "620px",
            margin: "48px auto",
            padding: "24px",
            backgroundColor: "#FFFFFF",
            border: "1px solid #FECACA",
            borderRadius: "14px",
            boxShadow: "0 2px 6px rgba(15, 23, 42, 0.07)",
          }}
        >
          <div
            style={{
              display: "inline-block",
              padding: "4px 10px",
              borderRadius: "9999px",
              backgroundColor: "#FEF2F2",
              color: "#B91C1C",
              fontSize: "12px",
              fontWeight: 600,
              marginBottom: "12px",
            }}
          >
            SongNhat CKPA · Chế độ an toàn (Fail-Closed)
          </div>
          <h1 style={{ margin: "0 0 8px", fontSize: "20px", fontWeight: 700 }}>
            Ứng dụng gặp sự cố không mong muốn
          </h1>
          <p style={{ margin: "0 0 16px", color: "#334155", fontSize: "14px" }}>
            Vui lòng tải lại ứng dụng. Nếu sự cố tiếp diễn, hãy dùng Kho nguồn hoặc liên hệ Quản
            trị viên kèm mã sự cố bên dưới.
          </p>
          {error?.digest ? (
            <p
              style={{
                margin: "0 0 16px",
                padding: "8px 12px",
                borderRadius: "6px",
                backgroundColor: "#F1F5F9",
                color: "#475569",
                fontSize: "12px",
                fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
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
                borderRadius: "6px",
                border: "none",
                backgroundColor: "#1E3A5F",
                color: "#FFFFFF",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Tải lại ứng dụng
            </button>
            <a
              href="/evidence"
              style={{
                padding: "8px 16px",
                borderRadius: "6px",
                border: "1px solid #CBD5E1",
                backgroundColor: "#FFFFFF",
                color: "#0F172A",
                fontWeight: 500,
                textDecoration: "none",
              }}
            >
              Mở Kho nguồn
            </a>
            <a
              href="/"
              style={{
                padding: "8px 16px",
                borderRadius: "6px",
                border: "1px solid #CBD5E1",
                backgroundColor: "#FFFFFF",
                color: "#0F172A",
                fontWeight: 500,
                textDecoration: "none",
              }}
            >
              Về trang chính
            </a>
          </div>
        </main>
      </body>
    </html>
  );
}
