"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Link } from "@astryxdesign/core/Link";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";

import { LayersIcon, ShieldIcon, UserIcon } from "../../components/icons";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import {
  exchangeToken,
  formatApiError,
  getStoredAccessToken,
  getStoredUserProfile,
  listDevUsers,
  subscribeAuthChange,
} from "../../lib/api";
import { formatShortDisplayName } from "../../lib/format";
import { PrecisionFade, SpotlightSurface } from "../../lib/motion";
import type { DevUserItem } from "../../types/answer";

const SHOW_DEV_LOGIN =
  process.env.NODE_ENV !== "production" || process.env.NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true";

const ROLE_DEV_ACCOUNTS = [
  { id: "reader", label: "reader (Nhân viên tra cứu)", role: "reader" },
  { id: "policy_owner", label: "policy_owner (Chủ sở hữu chính sách)", role: "policy_owner" },
  { id: "steward", label: "steward (Quản lý tri thức)", role: "steward" },
  { id: "referral_handler", label: "referral_handler (Xử lý chuyển tuyến)", role: "referral_handler" },
  { id: "administrator", label: "administrator (Quản trị viên)", role: "administrator" },
  {
    id: "privacy_security_owner",
    label: "privacy_security_owner (Quyền riêng tư & Bảo mật)",
    role: "privacy_security_owner",
  },
  {
    id: "independent_evaluator",
    label: "independent_evaluator (Kiểm định độc lập)",
    role: "independent_evaluator",
  },
];

const TEAM_DEV_ACCOUNTS = [
  { id: "p1-my-van", label: "P1 · Mỹ Vân (Nhà tài trợ)", role: "reader,policy_owner" },
  { id: "p2-huu-tai", label: "P2 · Hữu Tài (Chủ sở hữu chính sách)", role: "policy_owner" },
  { id: "p3-chi-kha", label: "P3 · Chí Kha (Quản lý tri thức)", role: "steward" },
  { id: "p4-tra-my", label: "P4 · Trà My (Nhân viên tra cứu)", role: "reader" },
  {
    id: "p5-anh-khoa",
    label: "P5 · Anh Khoa (Quản trị & Bảo mật)",
    role: "administrator,privacy_security_owner",
  },
  { id: "s1-hoang-tien", label: "S1 · Hoàng Tiến (Trưởng nhóm NCC)", role: "reader" },
  { id: "s2-quoc-hung", label: "S2 · Quốc Hưng (Kỹ sư tích hợp)", role: "steward" },
  { id: "s3-yen-nhi", label: "S3 · Yến Nhi (Kỹ sư ứng dụng)", role: "reader" },
  { id: "s4-quy-hai", label: "S4 · Quý Hải (Kiểm định độc lập)", role: "independent_evaluator" },
  { id: "s5-ngoc-duy", label: "S5 · Ngọc Duy (Vận hành & Quản trị)", role: "administrator" },
];

type DevAccountGroup = "roles" | "team";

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
  const [dbDevUsers, setDbDevUsers] = useState<DevUserItem[]>([]);
  const [devGroup, setDevGroup] = useState<DevAccountGroup>("roles");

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

  useEffect(() => {
    if (!SHOW_DEV_LOGIN) return;
    let cancelled = false;
    void listDevUsers()
      .then((items) => {
        if (!cancelled && Array.isArray(items) && items.length > 0) {
          setDbDevUsers(items);
        }
      })
      .catch(() => {
        // Fallback to static dev buttons when dev-users is unavailable
      });
    return () => {
      cancelled = true;
    };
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

  const resolveRoleAssertionId = (roleId: string, roleName: string): string => {
    if (dbDevUsers.length === 0) return roleId;
    const exact = dbDevUsers.find((u) => u.user_id === roleId);
    if (exact) return exact.user_id;
    const singleRole = dbDevUsers.find((u) => u.roles.length === 1 && u.roles[0] === roleName);
    if (singleRole) return singleRole.user_id;
    return dbDevUsers.find((u) => u.roles.some((r) => r === roleName))?.user_id ?? roleId;
  };

  const roleAccounts = ROLE_DEV_ACCOUNTS.map((acc) => ({
    ...acc,
    loginId: resolveRoleAssertionId(acc.id, acc.role),
  }));

  const teamAccounts =
    dbDevUsers.length > 0
      ? dbDevUsers.map((acc) => ({
          id: acc.user_id,
          loginId: acc.user_id,
          label: `${formatShortDisplayName(acc.full_name)} (${acc.roles.join(", ")})`,
          role: acc.roles.join(","),
        }))
      : TEAM_DEV_ACCOUNTS.map((acc) => ({ ...acc, loginId: acc.id }));

  const activeDevAccounts = devGroup === "roles" ? roleAccounts : teamAccounts;

  return (
    <PrecisionFade y={12}>
      <VStack width="100%" maxWidth={500} gap={4}>
        <SpotlightSurface>
          <Card padding={6} width="100%" elevation="low" className="ckpa-precision-card">
            <VStack gap={5}>
              <VStack gap={3}>
                <HStack justify="between" align="center" gap={2}>
                  <HStack gap={2} align="center">
                    <span className="ckpa-brand-mark ckpa-brand-mark-lg" aria-hidden="true">
                      <LayersIcon width={20} height={20} />
                    </span>
                    <VStack gap={0}>
                      <Text type="label" weight="semibold">
                        SongNhat CKPA
                      </Text>
                      <Text type="supporting" color="secondary" className="ckpa-mono">
                        CRM Policy Assistant
                      </Text>
                    </VStack>
                  </HStack>
                  <StatusBadge variant="owner_reviewed" label="Hệ thống nội bộ" dot={false} />
                </HStack>

                <VStack gap={1}>
                  <Heading level={1}>Đăng nhập hệ thống</Heading>
                  <Text as="p" color="secondary">
                    Sử dụng mã xác thực SSO / OIDC nội bộ để tra cứu chính sách, ngưỡng phê duyệt và
                    quy trình CRM SongNhat.
                  </Text>
                </VStack>
              </VStack>

              {isSessionExpired && !signedInEmail && (
                <Banner
                  status="warning"
                  collapsible={false}
                  role="alert"
                  data-testid="session-expired-banner"
                  title="Phiên đăng nhập trước đã hết hạn hoặc bị thu hồi"
                  description="Vui lòng đăng nhập lại để tiếp tục."
                />
              )}

              {signedInEmail && (
                <Banner
                  status="success"
                  collapsible={false}
                  title={`Đang đăng nhập: ${signedInEmail}`}
                  description={
                    <Text color="inherit">
                      Mở ngay{" "}
                      <Link href="/chat" hasUnderline color="inherit">
                        Tra cứu chính sách
                      </Link>{" "}
                      hoặc đổi sang tài khoản khác bên dưới.
                    </Text>
                  }
                />
              )}

              <VStack as="form" gap={4} onSubmit={handleSubmit}>
                <TextInput
                  type="password"
                  label="Mã xác thực SSO / OIDC"
                  value={idToken}
                  onChange={(val) => {
                    setIdToken(val.slice(0, 4096));
                    if (error) setError(null);
                  }}
                  placeholder="Nhập mã xác thực SSO / OIDC..."
                  autoComplete="off"
                  isDisabled={loading}
                  aria-invalid={error ? true : undefined}
                />

                {error && (
                  <Banner
                    status="error"
                    collapsible={false}
                    role="alert"
                    title="Xác thực không thành công"
                    description={error.replace(/^Xác thực không thành công:\s*/i, "")}
                  />
                )}

                <Button
                  type="submit"
                  label={loading ? "Đang xác thực..." : "Đăng nhập"}
                  variant="primary"
                  width="100%"
                  isLoading={loading}
                  isDisabled={loading || idToken.trim().length < 16}
                />
              </VStack>

              <HStack gap={2} align="center">
                <Icon icon={ShieldIcon} size="xsm" color="secondary" />
                <Text type="supporting" color="secondary">
                  Hướng dẫn nội bộ — không thay thế phê duyệt hay thực thi giao dịch.
                </Text>
              </HStack>
            </VStack>
          </Card>
        </SpotlightSurface>

        {SHOW_DEV_LOGIN && (
          <Card padding={4} width="100%" className="ckpa-precision-card">
            <Collapsible
              defaultIsOpen={false}
              data-testid="dev-accounts-collapsible"
              trigger={
                <HStack gap={2} align="center">
                  <Icon icon={UserIcon} size="sm" color="secondary" />
                  <Text type="label" weight="semibold" color="secondary">
                    Tài khoản thử nghiệm (Dev / Pilot)
                  </Text>
                </HStack>
              }
            >
              <VStack gap={3} padding={2}>
                <SegmentedControl
                  value={devGroup}
                  onChange={(val) => setDevGroup(val as DevAccountGroup)}
                  label="Chọn nhóm tài khoản thử nghiệm"
                  size="sm"
                  layout="fill"
                >
                  <SegmentedControlItem value="roles" label="7 Vai trò" />
                  <SegmentedControlItem
                    value="team"
                    label={
                      dbDevUsers.length > 0 ? `${dbDevUsers.length} Thành viên` : "10 Thành viên"
                    }
                  />
                </SegmentedControl>

                <HStack wrap="wrap" gap={2}>
                  {activeDevAccounts.map((acc) => (
                    <Button
                      key={acc.id}
                      label={acc.label}
                      variant="secondary"
                      size="sm"
                      isDisabled={loading}
                      tooltip={`sso:songnhat:${acc.loginId} (${acc.role})`}
                      data-testid={`dev-login-${acc.id}`}
                      onClick={() => {
                        const assertion = `sso:songnhat:${acc.loginId}`;
                        setIdToken(assertion);
                        void doLogin(assertion);
                      }}
                    />
                  ))}
                </HStack>
              </VStack>
            </Collapsible>
          </Card>
        )}
      </VStack>
    </PrecisionFade>
  );
}

export default function LoginPage() {
  return (
    <main style={{ width: "100%", display: "flex", justifyContent: "center" }}>
      <Suspense
        fallback={
          <VStack width="100%" maxWidth={500} gap={3}>
            <SkeletonCard lines={4} label="Đang tải trang đăng nhập" />
          </VStack>
        }
      >
        <LoginPageContent />
      </Suspense>
    </main>
  );
}
