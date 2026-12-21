"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { useStaleRevalidation, type RevalidationContext } from "../hooks/useStaleRevalidation";
import { ApiError, formatApiError, getPassageById } from "../lib/api";
import {
  formatScopeValueVi,
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
} from "../lib/format";
import type { PassageSummary, PolicyLifecycleStatus } from "../types/answer";
import { CheckCircleIcon, CopyIcon, ExternalLinkIcon, FileTextIcon } from "./icons";
import { SkeletonCard } from "./ui/Skeleton";
import { StatusBadge, type StatusBadgeVariant } from "./ui/StatusBadge";
import { useToast } from "./ui/ToastProvider";

export interface EvidenceDrawerProps {
  passageId: string | null;
  highlightText?: string | null;
  allowHistorical?: boolean;
  onClose: () => void;
}

function formatEffectiveDate(iso?: string | null): string {
  if (!iso) return "-";
  return iso.includes("T") ? formatVnDateTime(iso) : formatVnDate(iso);
}

function mapLifecycleToBadgeVariant(status: PolicyLifecycleStatus): StatusBadgeVariant {
  switch (status) {
    case "effective":
      return "effective";
    case "scheduled":
      return "scheduled";
    case "superseded":
      return "superseded";
    case "withdrawn":
      return "withdrawn";
    case "draft":
      return "draft";
    case "owner_reviewed":
      return "owner_reviewed";
    case "approved":
      return "approved";
    case "quarantined":
      return "conflict";
    case "feedback_candidate":
      return "hold";
  }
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
          backgroundColor: "var(--ckpa-accent-soft)",
          color: "var(--ckpa-text-primary)",
          borderRadius: 4,
          boxShadow: "inset 0 0 0 1px var(--ckpa-accent-border)",
          paddingInline: 2,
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
 * Accessible slide-over drawer built on Astryx Drawer for deep-inspecting a cited policy passage
 * with header icon actions (copy with date/version metadata + open full page),
 * safe verbatim quote highlighting, and shared INV-06 fail-closed revalidation.
 */
export default function EvidenceDrawer({
  passageId,
  highlightText = null,
  allowHistorical = false,
  onClose,
}: EvidenceDrawerProps) {
  const { showToast } = useToast();
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [terminalFailure, setTerminalFailure] = useState(false);
  const [copied, setCopied] = useState(false);
  const firstMarkRef = useRef<HTMLElement | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const isOpen = Boolean(passageId);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!passageId) {
      setPassage(null);
      setError(null);
      setLoading(false);
      setTerminalFailure(false);
      setCopied(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);
    setPassage(null);
    setTerminalFailure(false);
    setCopied(false);

    getPassageById(passageId, allowHistorical)
      .then((data) => {
        if (cancelled) return;
        if (data.status === "withdrawn" || data.is_tombstoned) {
          setPassage(null);
          setTerminalFailure(true);
          setError(
            "Đoạn chính sách này đã bị thu hồi hoặc vô hiệu hóa. Không sử dụng nội dung cũ; hãy tra cứu lại phiên bản mới nhất."
          );
          return;
        }
        setPassage(data);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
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
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [passageId, allowHistorical]);

  // INV-06 active-view revalidation while drawer stays open (60s + focus + visibilitychange).
  const handleRevalidate = useCallback(
    async (ctx: RevalidationContext) => {
      if (!passageId) return;
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (ctx.isCancelled()) return;
        if (latest.status === "withdrawn" || latest.is_tombstoned) {
          setPassage(null);
          setTerminalFailure(true);
          setError(
            "Đoạn chính sách này vừa bị thu hồi trong lúc đang mở. Nội dung đã bị gỡ bỏ theo chế độ fail-closed."
          );
          return;
        }
        setPassage(latest);
        setError(null);
      } catch (err: unknown) {
        if (ctx.isCancelled()) return;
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

  useStaleRevalidation({
    enabled: Boolean(isOpen && passageId && !terminalFailure),
    onRevalidate: handleRevalidate,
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

  const hasValidPassage = Boolean(
    passage && passage.status !== "withdrawn" && !passage.is_tombstoned
  );
  const lifecycleMeta = passage ? LIFECYCLE_STATUS_META[passage.status] : null;
  const fullEvidenceHref = passageId
    ? `/evidence?passage_id=${encodeURIComponent(passageId)}${
        allowHistorical ? "&allow_historical=true" : ""
      }`
    : "/evidence";

  async function handleCopyCitation() {
    if (!passage || !hasValidPassage) return;
    const citationText = [
      "[TRÍCH DẪN NGUỒN NỘI BỘ CKPA]",
      `${normalizeVi(passage.title)} (${normalizeVi(passage.clause_ref)}, trang ${passage.page_number})`,
      `Mã: ${passage.document_id} · Phiên bản: ${passage.document_version_id} · Đoạn: ${passage.passage_id}`,
      `Hiệu lực từ: ${formatEffectiveDate(passage.effective_from)}${
        passage.effective_to ? ` · đến ${formatEffectiveDate(passage.effective_to)}` : " (đang áp dụng)"
      }`,
      "Lưu ý: Hướng dẫn nội bộ — không thay thế phê duyệt hay thực thi giao dịch.",
      "",
      normalizeVi(passage.content),
    ].join("\n");

    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Trình duyệt không hỗ trợ sao chép nhanh.");
      }
      await navigator.clipboard.writeText(citationText);
      setCopied(true);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 2000);
      showToast({
        tone: "success",
        message: "Đã sao chép trích dẫn kèm ngày hiệu lực và phiên bản nguồn.",
      });
    } catch {
      showToast({
        tone: "error",
        message: "Không thể sao chép tự động. Vui lòng chọn và sao chép thủ công.",
      });
    }
  }

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
      label="Xem nhanh chứng cứ gốc"
      width={560}
      data-testid="evidence-drawer"
    >
      <Layout
        height="fill"
        header={
          <DrawerHeader
            title="Xem nhanh chứng cứ gốc"
            subtitle={passageId ? <Code color="secondary">{passageId}</Code> : undefined}
            hasDivider
            endContent={
              <HStack align="center" gap={2}>
                <IconButton
                  icon={<Icon icon={copied ? CheckCircleIcon : CopyIcon} size="sm" />}
                  variant="ghost"
                  size="sm"
                  label="Sao chép trích dẫn nguồn"
                  tooltip={copied ? "Đã sao chép" : "Sao chép trích dẫn kèm phiên bản"}
                  isDisabled={!hasValidPassage}
                  data-testid="evidence-drawer-copy"
                  onClick={() => void handleCopyCitation()}
                />
                <IconButton
                  icon={<Icon icon={ExternalLinkIcon} size="sm" />}
                  variant="ghost"
                  size="sm"
                  href={fullEvidenceHref}
                  label="Mở toàn trang trong Kho nguồn"
                  tooltip="Mở toàn trang trong Kho nguồn"
                  data-testid="evidence-drawer-open-full"
                />
              </HStack>
            }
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

              {hasValidPassage && passage && (
                <VStack gap={4}>
                  <HStack justify="between" align="start" wrap="wrap" gap={2}>
                    <Heading level={3}>{normalizeVi(passage.title)}</Heading>
                    {lifecycleMeta && (
                      <StatusBadge
                        variant={mapLifecycleToBadgeVariant(passage.status)}
                        label={lifecycleMeta.label}
                      />
                    )}
                  </HStack>

                  <HStack wrap="wrap" gap={2}>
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

                  <figure
                    aria-label="Nội dung trích dẫn nguyên văn từ nguồn gốc"
                    style={{
                      margin: 0,
                      padding: "14px 16px",
                      borderRadius: "0 10px 10px 0",
                      borderInlineStart: "3px solid var(--ckpa-accent)",
                      borderTop: "1px solid var(--ckpa-border-hairline)",
                      borderRight: "1px solid var(--ckpa-border-hairline)",
                      borderBottom: "1px solid var(--ckpa-border-hairline)",
                      backgroundColor: "var(--ckpa-surface-subtle)",
                    }}
                  >
                    <figcaption
                      className="ckpa-mono tabular-nums"
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        marginBottom: 8,
                        fontSize: 11,
                        lineHeight: "16px",
                        fontWeight: 600,
                        color: "var(--ckpa-accent-text)",
                      }}
                    >
                      <FileTextIcon width={12} height={12} />
                      <span>
                        {normalizeVi(passage.clause_ref)} · tr.{passage.page_number} · v:
                        {passage.document_version_id}
                      </span>
                    </figcaption>
                    <p
                      style={{
                        margin: 0,
                        whiteSpace: "pre-wrap",
                        fontSize: 14,
                        lineHeight: 1.65,
                        color: "var(--ckpa-text-primary)",
                      }}
                    >
                      {renderHighlightedContent(passage.content, highlightText, firstMarkRef)}
                    </p>
                  </figure>
                </VStack>
              )}
            </VStack>
          </LayoutContent>
        }
      />
    </Drawer>
  );
}
