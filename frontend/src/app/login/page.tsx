"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import {
  exchangeToken,
  formatApiError,
  getStoredAccessToken,
  getStoredUserProfile,
} from "../../lib/api";

const SHOW_DEV_LOGIN =
  process.env.NODE_ENV !== "production" || process.env.NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true";

const G1_DEV_ACCOUNTS = [
  { id: "p4-tra-my", label: "Trà My (P4 · Reader)", role: "reader" },
  { id: "p2-huu-tai", label: "Hữu Tài (P2 · Policy Owner)", role: "policy_owner" },
  { id: "p3-chi-kha", label: "Chí Kha (P3 · Steward)", role: "knowledge_steward" },
  { id: "s5-ngoc-duy", label: "Ngọc Duy (S5 · Admin)", role: "administrator" },
  { id: "p5-anh-khoa", label: "Anh Khoa (P5 · Admin & Security)", role: "administrator" },
];

function resolveNextPath(): string {
  if (typeof window === "undefined") return "/chat";
  const next = new URLSearchParams(window.location.search).get("next") ?? "";
  if (!next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return "/chat";
  }
  try {
    const url = new URL(next, window.location.origin);
    if (url.origin !== window.location.origin || url.pathname.startsWith("/login")) {
      return "/chat";
    }
    return url.pathname + url.search + url.hash;
  } catch {
    return "/chat";
  }
}

export default function LoginPage() {
  const router = useRouter();
  const [idToken, setIdToken] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signedInEmail, setSignedInEmail] = useState<string | null>(null);

  useEffect(() => {
    if (getStoredAccessToken()) {
      setSignedInEmail(getStoredUserProfile()?.email ?? "Đã đăng nhập");
    }
  }, []);

  async function doLogin(tokenValue: string) {
    const trimmed = tokenValue.trim();
    if (trimmed.length < 16) {
      setError("Mã xác thực phải có ít nhất 16 ký tự.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await exchangeToken(trimmed);
      router.push(resolveNextPath());
    } catch (err) {
      setError(formatApiError(err, "Không kết nối được tới máy chủ xác thực. Vui lòng thử lại."));
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void doLogin(idToken);
  }

  return (
    <div style={{ maxWidth: 520, margin: "24px auto", display: "grid", gap: 16 }}>
      <div className="ckpa-card" style={{ display: "grid", gap: 14 }}>
        <div style={{ display: "grid", gap: 4 }}>
          <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700 }}>Đăng nhập SongNhat CKPA</h1>
          <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
            Xác thực tài khoản nội bộ để tra cứu chính sách và quy trình CRM (tối đa 5 phiên đồng
            thời).
          </p>
        </div>

        {signedInEmail && (
          <div
            style={{
              background: "var(--ok-bg)",
              color: "var(--ok-fg)",
              padding: "10px 12px",
              borderRadius: 8,
              fontSize: 13,
            }}
          >
            Đang đăng nhập với tài khoản <strong>{signedInEmail}</strong>. Bạn có thể chuyển sang{" "}
            <a href="/chat" style={{ textDecoration: "underline", fontWeight: 600 }}>
              Tra cứu chính sách
            </a>{" "}
            hoặc đổi tài khoản bên dưới.
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: 12 }}>
          <label style={{ display: "grid", gap: 6, fontSize: 13, fontWeight: 600 }}>
            <span>Mã xác thực SSO / OIDC</span>
            <input
              type="password"
              value={idToken}
              onChange={(e) => setIdToken(e.target.value)}
              placeholder="Nhập mã SSO hoặc chọn bên dưới"
              autoComplete="off"
              disabled={loading}
              style={{
                width: "100%",
                padding: "9px 12px",
                borderRadius: 8,
                border: "1px solid var(--border-subtle, #d1d5db)",
                fontSize: 13.5,
              }}
            />
          </label>

          {error && (
            <div
              role="alert"
              style={{
                background: "var(--err-bg, #fef2f2)",
                color: "var(--err-fg, #b91c1c)",
                padding: "9px 12px",
                borderRadius: 8,
                fontSize: 12.5,
                wordBreak: "break-word",
              }}
            >
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading || idToken.trim().length < 16}
            style={{
              padding: "10px 14px",
              borderRadius: 8,
              border: "none",
              background: "var(--accent-primary, #1d4ed8)",
              color: "#fff",
              fontWeight: 600,
              fontSize: 13.5,
              cursor: loading || idToken.trim().length < 16 ? "not-allowed" : "pointer",
              opacity: loading || idToken.trim().length < 16 ? 0.6 : 1,
            }}
          >
            {loading ? "Đang xác thực..." : "Đăng nhập"}
          </button>
        </form>
      </div>

      {SHOW_DEV_LOGIN && (
        <div className="ckpa-card" style={{ display: "grid", gap: 10 }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--text-secondary)" }}>
            Đăng nhập nhanh (môi trường thử nghiệm nội bộ)
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {G1_DEV_ACCOUNTS.map((acc) => (
              <button
                key={acc.id}
                type="button"
                disabled={loading}
                onClick={() => {
                  const assertion = `sso:songnhat:g1:${acc.id}`;
                  setIdToken(assertion);
                  void doLogin(assertion);
                }}
                className="ckpa-chip"
                style={{ cursor: "pointer", padding: "6px 10px" }}
              >
                {acc.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
