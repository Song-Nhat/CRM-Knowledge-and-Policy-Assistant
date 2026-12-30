"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { useActiveViewGuard, type ActiveViewGuardContext } from "../hooks/useActiveViewGuard";
import { ApiError, formatApiError, getPassageById } from "../lib/api";
import {
  formatScopeValueVi,
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
} from "../lib/format";
import type { PassageSummary } from "../types/answer";
import { SkeletonCard } from "./ui/Skeleton";
import { StatusBadge } from "./ui/StatusBadge";

export interface EvidenceDrawerProps {
  passageId: string | null;
  highlightText?: string | null;
  allowHistorical?: boolean;
  onClose: () => void;
}

const DESKTOP_MEDIA_QUERY = "(min-width: 1024px)";

function useIsDesktopViewport(): boolean {
  const [isDesktop, setIsDesktop] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia(DESKTOP_MEDIA_QUERY);
    setIsDesktop(mq.matches);
    const handleChange = (event: MediaQueryListEvent) => {
      setIsDesktop(event.matches);
    };
    mq.addEventListener("change", handleChange);
    return () => {
      mq.removeEventListener("change", handleChange);
    };
  }, []);

  return isDesktop;
}

function formatEffectiveDate(iso?: string | null): string {
  if (!iso) return "-";
  return iso.includes("T") ? formatVnDateTime(iso) : formatVnDate(iso);
}

function getBlockedPassageReason(data: PassageSummary, isRevalidate: boolean): string | null {
  if (data.status === "withdrawn" || data.is_tombstoned) {
    return isRevalidate
      ? "Đoạn chính sách này vừa bị thu hồi trong lúc đang mở. Nội dung đã bị gỡ bỏ theo chế độ fail-closed."
      : "Đoạn chính sách này đã bị thu hồi hoặc vô hiệu hóa. Không sử dụng nội dung cũ; hãy tra cứu lại phiên bản mới nhất.";
  }
  if (data.status === "quarantined") {
    return "Đoạn chính sách này đang ở trạng thái cách ly (quarantined) và chưa đủ điều kiện áp dụng. Không hiển thị nguyên văn theo chế độ fail-closed.";
  }
  if (!data.has_essential_attachments) {
    return "Đoạn chính sách này thiếu phụ lục bắt buộc theo quy chuẩn DAT 08. Không hiển thị nguyên văn điều khoản để tránh trích dẫn thiếu bối cảnh.";
  }
  return null;
}

/**
 * Safely split NFC-normalized passage content into React nodes, wrapping matching
 * quote spans in `<mark>` without raw HTML injection.
 */
function renderHighlightedContent(
  content: string,
  highlightText: string | null | undefined,
  firstMarkRef: React.RefObject<HTMLElement | null>
): ReactNode {
  const normalizedContent = normalizeVi(content);
  const rawNeedle = normalizeVi(highlightText ?? "").trim();
  if (!rawNeedle) {
    return normalizedContent;
  }

  const trimmedCore = rawNeedle.replace(/^["'“”«»\s]+|[.…"'“”«»\s]+$/g, "");
  const candidates =
    trimmedCore.length >= 8 && trimmedCore !== rawNeedle
      ? [rawNeedle, trimmedCore]
      : [rawNeedle];

  const lowerContent = normalizedContent.toLocaleLowerCase("vi");
  const canCaseInsensitive = lowerContent.length === normalizedContent.length;

  let matchedNeedle: string | null = null;
  let useLower = false;

  for (const candidate of candidates) {
    if (canCaseInsensitive) {
      const lowerCandidate = candidate.toLocaleLowerCase("vi");
      if (lowerCandidate.length === candidate.length && lowerContent.includes(lowerCandidate)) {
        matchedNeedle = lowerCandidate;
        useLower = true;
        break;
      }
    }
    if (normalizedContent.includes(candidate)) {
      matchedNeedle = candidate;
      useLower = false;
      break;
    }
  }

  if (!matchedNeedle) {
    return normalizedContent;
  }

  const haystack = useLower ? lowerContent : normalizedContent;
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let markCount = 0;

  while (cursor < normalizedContent.length) {
    const idx = haystack.indexOf(matchedNeedle, cursor);
    if (idx === -1) {
      nodes.push(normalizedContent.slice(cursor));
      break;
    }
    if (idx > cursor) {
      nodes.push(normalizedContent.slice(cursor, idx));
    }
    const matchEnd = idx + matchedNeedle.length;
    const isFirst = markCount === 0;
    nodes.push(
      <mark
        key={`hl-${idx}-${markCount}`}
        ref={isFirst ? firstMarkRef : undefined}
        style={{
          backgroundColor: "var(--color-warning-muted)",
          color: "var(--color-on-warning-muted)",
          paddingInline: "2px",
          borderRadius: "3px",
          border: "1px solid var(--color-border-yellow)",
          boxDecorationBreak: "clone",
          WebkitBoxDecorationBreak: "clone",
        }}
      >
        {normalizedContent.slice(idx, matchEnd)}
      </mark>
    );
    markCount += 1;
    cursor = matchEnd;
  }

  return nodes;
}

/**
 * Accessible slide-over drawer built on Astryx Drawer for inspecting a cited policy passage
 * with safe verbatim quote highlighting and INV-06 fail-closed revalidation.
 */
export default function EvidenceDrawer({
  passageId,
  highlightText = null,
  allowHistorical = false,
  onClose,
}: EvidenceDrawerProps) {
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [terminalFailure, setTerminalFailure] = useState(false);
  const firstMarkRef = useRef<HTMLElement | null>(null);
  const isDesktop = useIsDesktopViewport();

  const isOpen = Boolean(passageId);

  useEffect(() => {
    if (!passageId) {
      setPassage(null);
      setError(null);
      setLoading(false);
      setTerminalFailure(false);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setPassage(null);
    setTerminalFailure(false);

    getPassageById(passageId, allowHistorical, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        const blockedReason = getBlockedPassageReason(data, false);
        if (blockedReason) {
          setPassage(null);
          setTerminalFailure(true);
          setError(blockedReason);
          return;
        }
        setPassage(data);
      })
      .catch((err: unknown) => {
        if (
          controller.signal.aborted ||
          (err instanceof Error && err.name === "AbortError") ||
          (err instanceof ApiError && err.isAborted)
        ) {
          return;
        }
        setPassage(null);
        if (err instanceof ApiError) {
          if (err.status === 403) {
            setTerminalFailure(true);
            setError(
              "Bạn không có quyền xem đoạn tài liệu này. Liên hệ quản trị viên nếu cần mở quyền truy cập nhóm đối tượng liên quan."
            );
          } else if (err.status === 409) {
            setTerminalFailure(true);
            setError(
              "Đoạn chính sách này đã bị thu hồi hoặc hết hiệu lực. Không sử dụng nội dung cũ; hãy tra cứu lại phiên bản mới nhất."
            );
          } else {
            if (err.status === 404) setTerminalFailure(true);
            setError(formatApiError(err, "Không thể tải đoạn chứng cứ. Vui lòng thử lại."));
          }
        } else {
          setError(formatApiError(err, "Không thể tải đoạn chứng cứ. Vui lòng thử lại."));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [passageId, allowHistorical]);

  // INV-06 active-view revalidation while drawer stays open (60s + focus + visibilitychange).
  const revalidate = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      if (!passageId) return;
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (isCancelled()) return;
        const blockedReason = getBlockedPassageReason(latest, true);
        if (blockedReason) {
          setPassage(null);
          setTerminalFailure(true);
          setError(blockedReason);
          return;
        }
        setPassage(latest);
        setError(null);
      } catch (err: unknown) {
        if (isCancelled()) return;
        setPassage(null);
        if (err instanceof ApiError) {
          if (err.status === 409) {
            setTerminalFailure(true);
            setError(
              "Đoạn chính sách này vừa bị thu hồi hoặc vô hiệu hóa. Không sử dụng nội dung cũ; hãy tra cứu lại phiên bản mới nhất."
            );
            return;
          }
          if (err.status === 403 || err.status === 404) {
            setTerminalFailure(true);
            setError(
              err.status === 403
                ? "Quyền xem đoạn tài liệu này vừa bị thu hồi. Nội dung đã được gỡ bỏ."
                : formatApiError(err, "Không còn tìm thấy đoạn chứng cứ này.")
            );
            return;
          }
        }
        setError(
          formatApiError(
            err,
            "Không thể xác minh trạng thái hiệu lực hiện tại của đoạn chứng cứ. Tạm ngưng hiển thị theo chế độ fail-closed."
          )
        );
      }
    },
    [passageId, allowHistorical]
  );

  useActiveViewGuard({
    enabled: Boolean(isOpen && passageId && !terminalFailure),
    onRevalidate: revalidate,
    resetKey: `${passageId ?? ""}:${String(allowHistorical)}`,
  });

  // Auto-scroll the first highlighted quote span into center view.
  useEffect(() => {
    if (!passage || !highlightText) return;
    const markEl = firstMarkRef.current;
    if (!markEl) return;
    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    markEl.scrollIntoView({
      block: "center",
      behavior: prefersReducedMotion ? "auto" : "smooth",
    });
  }, [passage, highlightText]);

  const lifecycleMeta = passage ? LIFECYCLE_STATUS_META[passage.status] : null;
  const fullEvidenceHref = passageId
    ? `/evidence?passage_id=${encodeURIComponent(passageId)}${
        allowHistorical ? "&allow_historical=true" : ""
      }`
    : "/evidence";

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
      hasScrim={!isDesktop}
      label="Xem nhanh chứng cứ gốc"
      width={480}
      data-testid="evidence-drawer"
    >
      <Layout
        height="fill"
        header={
          <DrawerHeader
            title="Xem nhanh chứng cứ gốc"
            hasDivider
            onOpenChange={(nextOpen) => {
              if (!nextOpen) onClose();
            }}
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack gap={4}>
              {loading && (
                <VStack role="status" aria-label="Đang tải nội dung chứng cứ">
                  <SkeletonCard lines={5} label="Đang tải nội dung chứng cứ" />
                </VStack>
              )}

              {error && (
                <Banner
                  status="error"
                  collapsible={false}
                  role="alert"
                  title="Không thể hiển thị chứng cứ"
                  description={error}
                />
              )}

              {passage &&
                passage.status !== "withdrawn" &&
                passage.status !== "quarantined" &&
                !passage.is_tombstoned &&
                passage.has_essential_attachments && (
                <VStack gap={4}>
                  <HStack justify="between" align="start" wrap="wrap" gap={2}>
                    <Heading level={3}>{normalizeVi(passage.title)}</Heading>
                    {lifecycleMeta && (
                      <StatusBadge tone={lifecycleMeta.tone} label={lifecycleMeta.label} />
                    )}
                  </HStack>

                  <HStack wrap="wrap" gap={1.5}>
                    <Token label={passage.document_id} size="sm" />
                    <Token label={`v:${passage.document_version_id}`} size="sm" />
                    <Token
                      label={`${normalizeVi(passage.clause_ref)} · tr.${passage.page_number}`}
                      size="sm"
                    />
                  </HStack>

                  <MetadataList columns={2} label={{ position: "top" }}>
                    <MetadataListItem label="Hiệu lực từ">
                      <Code>{formatEffectiveDate(passage.effective_from)}</Code>
                    </MetadataListItem>
                    <MetadataListItem label="Hiệu lực đến">
                      <Code>
                        {passage.effective_to
                          ? formatEffectiveDate(passage.effective_to)
                          : "Đang áp dụng"}
                      </Code>
                    </MetadataListItem>
                    <MetadataListItem label="Mã tham chiếu">
                      <Code>{passage.source_ref || passage.passage_id}</Code>
                    </MetadataListItem>
                    <MetadataListItem label="Nhóm đối tượng xem">
                      <Text>
                        {passage.audience.length > 0
                          ? passage.audience.map((aud) => formatScopeValueVi(aud)).join(", ")
                          : "Nội bộ"}
                      </Text>
                    </MetadataListItem>
                  </MetadataList>

                  <Card variant="muted" padding={4}>
                    <Text as="p" style={{ whiteSpace: "pre-wrap" }}>
                      {renderHighlightedContent(passage.content, highlightText, firstMarkRef)}
                    </Text>
                  </Card>
                </VStack>
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={4}>
            <HStack justify="between" align="center" gap={2}>
              <Code color="secondary">{passageId ?? ""}</Code>
              <Button label="Mở toàn trang" variant="secondary" size="sm" href={fullEvidenceHref} />
            </HStack>
          </LayoutFooter>
        }
      />
    </Drawer>
  );
}
