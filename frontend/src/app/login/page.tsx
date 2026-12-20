"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Link } from "@astryxdesign/core/Link";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";

import { UserIcon } from "../../components/icons";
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

  const teamAccounts =
    dbDevUsers.length > 0
      ? dbDevUsers.map((acc) => ({
          id: acc.user_id,
          label: `${formatShortDisplayName(acc.full_name)} (${acc.roles.join(", ")})`,
          role: acc.roles.join(","),
        }))
      : TEAM_DEV_ACCOUNTS;

  const activeDevAccounts = devGroup === "roles" ? ROLE_DEV_ACCOUNTS : teamAccounts;

  return (
    <VStack width="100%" maxWidth={520} gap={4}>
      <Card padding={6} width="100%" elevation="low">
        <VStack gap={4}>
          <VStack gap={2}>
            <HStack justify="between" align="center" gap={2}>
              <Icon icon="info" color="accent" size="lg" />
              <StatusBadge tone="crit" label="Hệ thống nội bộ" dot={false} />
            </HStack>

            <Heading level={1}>Đăng nhập SongNhat CKPA</Heading>
            <Text as="p" color="secondary">
              Dùng mã xác thực SSO / OIDC nội bộ để tra cứu chính sách và quy trình CRM. Hệ thống áp
              dụng giới hạn phiên hoạt động đồng thời theo cấu hình Pilot nội bộ.
            </Text>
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
              onChange={(val) => setIdToken(val.slice(0, 4096))}
              placeholder={
                SHOW_DEV_LOGIN
                  ? "Nhập mã SSO hoặc mở mục Tài khoản thử nghiệm bên dưới"
                  : "Nhập mã xác thực SSO / OIDC do hệ thống cấp"
              }
              autoComplete="off"
              isDisabled={loading}
              status={error ? { type: "error", message: error } : undefined}
            />

            {error && (
              <Banner
                status="error"
                collapsible={false}
                role="alert"
                title="Xác thực không thành công"
                description={error}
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
        </VStack>
      </Card>

      {SHOW_DEV_LOGIN && (
        <Card padding={4} width="100%">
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
                    tooltip={`sso:songnhat:${acc.id} (${acc.role})`}
                    data-testid={`dev-login-${acc.id}`}
                    onClick={() => {
                      const assertion = `sso:songnhat:${acc.id}`;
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
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <Center padding={6}>
          <HStack gap={2} align="center">
            <Spinner label="Đang tải trang đăng nhập..." />
            <Text color="secondary">Đang tải trang đăng nhập...</Text>
          </HStack>
        </Center>
      }
    >
      <LoginPageContent />
    </Suspense>
  );
}
