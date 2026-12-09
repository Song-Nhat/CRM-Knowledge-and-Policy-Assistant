"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { StatusBadge } from "../../components/ui/StatusBadge";
import {
  exchangeToken,
  formatApiError,
  getStoredAccessToken,
  getStoredUserProfile,
  subscribeAuthChange,
} from "../../lib/api";

const SHOW_DEV_LOGIN =
  process.env.NODE_ENV !== "production" || process.env.NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true";

const G1_DEV_ACCOUNTS = [
  { id: "p4-tra-my", label: "Trà My (Nhân viên tra cứu)", role: "reader" },
  { id: "p2-huu-tai", label: "Hữu Tài (Chủ sở hữu chính sách)", role: "policy_owner" },
  { id: "p3-chi-kha", label: "Chí Kha (Quản lý tri thức)", role: "steward" },
  { id: "s5-ngoc-duy", label: "Ngọc Duy (Quản trị viên)", role: "administrator" },
  { id: "p5-anh-khoa", label: "Anh Khoa (Quản trị & Bảo mật)", role: "administrator" },
];

function resolveNextPath(nextParam?: string | null): string {
  if (typeof window === "undefined") return "/chat";
  const next = nextParam ?? new URLSearchParams(window.location.search).get("next") ?? "";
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

function LoginPageContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [idToken, setIdToken] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signedInEmail, setSignedInEmail] = useState<string | null>(null);

  const isSessionExpired = searchParams.get("reason") === "expired";

  useEffect(() => {
    const syncAuth = () => {
      if (getStoredAccessToken()) {
        setSignedInEmail(getStoredUserProfile()?.email ?? "Đã đăng nhập");
      } else {
        setSignedInEmail(null);
      }
    };
    syncAuth();
    return subscribeAuthChange(syncAuth);
  }, []);

  async function doLogin(tokenValue: string) {
    const trimmed = tokenValue.trim();
    if (trimmed.length < 16) {
      setError("Mã xác thực cần ít nhất 16 ký tự.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await exchangeToken(trimmed);
      router.push(resolveNextPath(searchParams.get("next")));
    } catch (err) {
      setError(formatApiError(err, "Không kết nối được máy chủ xác thực. Vui lòng thử lại."));
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void doLogin(idToken);
  }

  return (
    <div style={{ maxWidth: 480, margin: "16px auto", display: "grid", gap: 16 }}>
      <div className="ckpa-card" style={{ padding: 24, display: "grid", gap: 16 }}>
        <div style={{ display: "grid", gap: 8 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
            <span
              className="ckpa-brand-mark"
              aria-hidden="true"
              style={{ width: 34, height: 34, borderRadius: 8 }}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
              >
                <path d="M12 2L2 7l10 5 10-5-10-5z" />
                <path d="M2 17l10 5 10-5" />
              </svg>
            </span>
            <StatusBadge tone="crit" label="Hệ thống nội bộ" dot={false} />
          </div>

          <h1
            style={{
              margin: 0,
              fontSize: 20,
              fontWeight: 700,
              color: "var(--brand-primary)",
              letterSpacing: "-0.01em",
            }}
          >
            Đăng nhập SongNhat CKPA
          </h1>
          <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.55 }}>
            Dùng mã xác thực nội bộ để tra cứu chính sách và quy trình CRM. Hệ thống áp dụng giới
            hạn phiên hoạt động đồng thời trên toàn hệ thống theo cấu hình Pilot nội bộ.
          </p>
        </div>

        {isSessionExpired && !signedInEmail && (
          <div
            role="alert"
            data-testid="session-expired-banner"
            style={{
              background: "var(--warn-bg)",
              border: "1px solid var(--warn-border)",
              color: "var(--warn-fg)",
              padding: "10px 12px",
              borderRadius: "var(--radius-sm)",
              fontSize: 13,
              lineHeight: 1.5,
            }}
          >
            Phiên đăng nhập trước đã hết hạn hoặc bị thu hồi. Vui lòng đăng nhập lại để tiếp tục.
          </div>
        )}

        {signedInEmail && (
          <div
            style={{
              background: "var(--ok-bg)",
              border: "1px solid var(--ok-border)",
              color: "var(--ok-fg)",
              padding: "10px 12px",
              borderRadius: "var(--radius-sm)",
              fontSize: 13,
              lineHeight: 1.5,
            }}
          >
            Bạn đang đăng nhập với tài khoản <strong>{signedInEmail}</strong>. Mở ngay{" "}
            <Link
              href="/chat"
              style={{ textDecoration: "underline", fontWeight: 600, color: "var(--ok-fg)" }}
            >
              Tra cứu chính sách
            </Link>{" "}
            hoặc đổi sang tài khoản khác bên dưới.
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: 14 }}>
          <label
            style={{
              display: "grid",
              gap: 6,
              fontSize: 13,
              fontWeight: 600,
              color: "var(--text-primary)",
            }}
          >
            <span>Mã xác thực SSO / OIDC</span>
            <input
              type="password"
              className="ckpa-input"
              value={idToken}
              onChange={(e) => setIdToken(e.target.value)}
              placeholder={
                SHOW_DEV_LOGIN
                  ? "Nhập mã SSO hoặc chọn tài khoản thử nghiệm bên dưới"
                  : "Nhập mã xác thực SSO / OIDC do hệ thống cấp"
              }
              maxLength={4096}
              autoComplete="off"
              disabled={loading}
            />
          </label>

          {error && (
            <div
              role="alert"
              style={{
                background: "var(--err-bg)",
                border: "1px solid var(--err-border)",
                color: "var(--err-fg)",
                padding: "10px 12px",
                borderRadius: "var(--radius-sm)",
                fontSize: 13,
                wordBreak: "break-word",
              }}
            >
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading || idToken.trim().length < 16}
            className="ckpa-btn ckpa-btn-primary"
            style={{ width: "100%", minHeight: 40 }}
          >
            {loading ? "Đang xác thực..." : "Đăng nhập"}
          </button>
        </form>
      </div>

      {SHOW_DEV_LOGIN && (
        <div className="ckpa-card" style={{ display: "grid", gap: 10 }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--text-secondary)" }}>
            Chọn nhanh tài khoản (môi trường thử nghiệm nội bộ)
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
                style={{ borderColor: "var(--border-subtle)" }}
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

export default function LoginPage() {
  return (
    <Suspense fallback={<div style={{ padding: 24, fontSize: 13.5 }}>Đang tải trang đăng nhập...</div>}>
      <LoginPageContent />
    </Suspense>
  );
}
