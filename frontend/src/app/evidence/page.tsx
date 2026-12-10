"use client";

/**
 * Evidence Viewer (/evidence) — Tra cứu trích đoạn nguồn, lọc vòng đời 7 trạng thái,
 * hiển thị nguyên văn, metadata chuẩn hóa và lịch sử phiên bản (Astryx).
 * Preserves INV-02 fail-closed and INV-06 60s/focus active-view withdrawal containment.
 */

import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Blockquote } from "@astryxdesign/core/Blockquote";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { ClickableCard } from "@astryxdesign/core/ClickableCard";
import { Code } from "@astryxdesign/core/Code";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import {
  ApiError,
  formatApiError,
  getDocumentLineage,
  getPassageById,
  getSnapshotAge,
  getStoredUserProfile,
  searchPassages,
  subscribeAuthChange,
  type UserProfile,
} from "../../lib/api";
import {
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
  toIsoDateString,
} from "../../lib/format";
import type {
  AuthorityTier,
  DocumentLineageResponse,
  DocumentLineageVersion,
  PassageSummary,
  PolicyFamily,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../types/answer";

type LifecycleFilterKey =
  | "all"
  | "effective"
  | "scheduled"
  | "superseded"
  | "withdrawn"
  | "draft"
  | "review_approved"
  | "quarantined";

interface LifecycleFilterChip {
  key: LifecycleFilterKey;
  label: string;
  statuses?: PolicyLifecycleStatus[];
  privilegedOnly?: boolean;
}

const PRIVILEGED_ROLES = new Set(["administrator", "policy_owner", "steward"]);

const LIFECYCLE_FILTER_CHIPS: LifecycleFilterChip[] = [
  { key: "all", label: "Tất cả" },
  { key: "effective", label: "Đang hiệu lực", statuses: ["effective"] },
  { key: "scheduled", label: "Đã lên lịch", statuses: ["scheduled"], privilegedOnly: true },
  { key: "superseded", label: "Đã thay thế", statuses: ["superseded"] },
  { key: "withdrawn", label: "Đã thu hồi", statuses: ["withdrawn"], privilegedOnly: true },
  { key: "draft", label: "Bản nháp", statuses: ["draft"], privilegedOnly: true },
  {
    key: "review_approved",
    label: "Chờ duyệt / Đã duyệt",
    statuses: ["owner_reviewed", "approved"],
    privilegedOnly: true,
  },
  { key: "quarantined", label: "Cách ly", statuses: ["quarantined"], privilegedOnly: true },
];

const POLICY_FAMILY_LABELS: Record<PolicyFamily, string> = {
  commercial_quoting_approval: "Báo giá & Phê duyệt thương mại",
  customer_info_handling: "Quản lý thông tin khách hàng",
  service_warranty_routing: "Dịch vụ & Điều phối bảo hành",
};

const AUTHORITY_TIER_LABELS: Record<AuthorityTier, string> = {
  policy: "Chính sách",
  sop: "Quy trình chuẩn",
  manufacturer_terms: "Quy định nhà sản xuất",
  customer_contract: "Hợp đồng khách hàng",
  staff_note: "Ghi chú nội bộ",
};

const ACTIVE_VIEW_REFRESH_INTERVAL_MS = 60_000;

function LifecycleBadge({ status }: { status: PolicyLifecycleStatus }) {
  const meta = LIFECYCLE_STATUS_META[status] ?? {
    label: status,
    shortLabel: status,
    tone: "neutral" as const,
  };
  return <StatusBadge tone={meta.tone} label={meta.label} />;
}

function mapStatusToFilterKey(status: PolicyLifecycleStatus): LifecycleFilterKey {
  if (status === "effective") return "effective";
  if (status === "scheduled") return "scheduled";
  if (status === "superseded") return "superseded";
  if (status === "withdrawn") return "withdrawn";
  if (status === "draft") return "draft";
  if (status === "owner_reviewed" || status === "approved") return "review_approved";
  if (status === "quarantined") return "quarantined";
  return "all";
}

function EvidenceViewerContent() {
  const { showToast } = useToast();
  const searchParams = useSearchParams();

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [passageId, setPassageId] = useState<string | null>(null);
  const [allowHistorical, setAllowHistorical] = useState(false);
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [withdrawnFailClosed, setWithdrawnFailClosed] = useState(false);
  const [terminalLoadError, setTerminalLoadError] = useState(false);
  const [lineage, setLineage] = useState<DocumentLineageResponse | null>(null);
  const [snapshotAge, setSnapshotAge] = useState<SnapshotAgeResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [jumpingVersionId, setJumpingVersionId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<LifecycleFilterKey>("all");
  const [governingDate, setGoverningDate] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<PassageSummary[]>([]);
  const [hasSearched, setHasSearched] = useState(false);

  const searchRequestSeqRef = useRef(0);
  const selectedSummaryRef = useRef<PassageSummary | null>(null);
  const passageRef = useRef<PassageSummary | null>(null);
  const lastSearchContextRef = useRef<{
    query: string;
    filterKey: LifecycleFilterKey;
    governingDate?: string;
  } | null>(null);
  passageRef.current = passage;

  const sanitizeSearchResults = useCallback((items: PassageSummary[]): PassageSummary[] => {
    return items.map((item) =>
      item.status === "withdrawn" || item.status === "quarantined" || item.is_tombstoned
        ? { ...item, content: "" }
        : item
    );
  }, []);

  const redactPassageInSearchResults = useCallback(
    (targetPassageId: string, targetDocumentVersionId?: string | null) => {
      setSearchResults((prev) => {
        let changed = false;
        const next = prev.map((item) => {
          const matches =
            item.passage_id === targetPassageId ||
            (Boolean(targetDocumentVersionId) &&
              item.document_version_id === targetDocumentVersionId);
          if (!matches) return item;
          if (item.status === "withdrawn" && item.is_tombstoned && item.content === "") {
            return item;
          }
          changed = true;
          return {
            ...item,
            content: "",
            status: "withdrawn" as PolicyLifecycleStatus,
            is_tombstoned: true,
          };
        });
        return changed ? next : prev;
      });
    },
    []
  );

  useEffect(() => {
    const syncProfile = () => {
      setProfile(getStoredUserProfile());
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  const isPrivileged = Boolean(profile?.roles.some((role) => PRIVILEGED_ROLES.has(role)));

  const visibleFilterChips = useMemo(
    () =>
      isPrivileged
        ? LIFECYCLE_FILTER_CHIPS
        : LIFECYCLE_FILTER_CHIPS.filter((chip) => !chip.privilegedOnly),
    [isPrivileged]
  );

  useEffect(() => {
    if (!isPrivileged) {
      const currentChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === statusFilter);
      if (currentChip?.privilegedOnly) {
        setStatusFilter("all");
      }
    }
  }, [isPrivileged, statusFilter]);

  useEffect(() => {
    const nextPassageId = searchParams.get("passage_id");
    const nextHistorical = searchParams.get("allow_historical") === "true";
    setPassageId(nextPassageId);
    setAllowHistorical(nextHistorical);
  }, [searchParams]);

  useEffect(() => {
    void getSnapshotAge()
      .then((snap) => setSnapshotAge(snap))
      .catch(() => null);
  }, []);

  useEffect(() => {
    if (!passageId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setWithdrawnFailClosed(false);
    setTerminalLoadError(false);

    const selectedSummary =
      selectedSummaryRef.current?.passage_id === passageId ? selectedSummaryRef.current : null;

    const applyWithdrawnFallback = async (summary: PassageSummary) => {
      const withdrawnSummary: PassageSummary = {
        ...summary,
        content: "",
        status: "withdrawn",
        is_tombstoned: true,
      };
      selectedSummaryRef.current = null;
      redactPassageInSearchResults(summary.passage_id, summary.document_version_id);
      const [lin, snap] = await Promise.all([
        getDocumentLineage(summary.document_id).catch(() => null),
        getSnapshotAge().catch(() => null),
      ]);
      if (cancelled) return;
      setPassage(withdrawnSummary);
      setWithdrawnFailClosed(true);
      setTerminalLoadError(true);
      setLineage(lin);
      if (snap) setSnapshotAge(snap);
      setError(null);
    };

    if (
      selectedSummary &&
      (selectedSummary.status === "withdrawn" || selectedSummary.is_tombstoned)
    ) {
      void applyWithdrawnFallback(selectedSummary).finally(() => {
        if (!cancelled) setLoading(false);
      });
      return () => {
        cancelled = true;
      };
    }

    Promise.all([getPassageById(passageId, allowHistorical), getSnapshotAge().catch(() => null)])
      .then(async ([p, snap]) => {
        if (cancelled) return;
        const isWithdrawn = p.status === "withdrawn" || p.is_tombstoned;
        if (isWithdrawn) {
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(p.passage_id, p.document_version_id);
          setPassage({
            ...p,
            content: "",
            status: "withdrawn",
            is_tombstoned: true,
          });
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
        } else {
          setPassage(p);
          setWithdrawnFailClosed(false);
        }
        if (snap) setSnapshotAge(snap);
        try {
          const lin = await getDocumentLineage(p.document_id);
          if (!cancelled) setLineage(lin);
        } catch {
          if (!cancelled) setLineage(null);
        }
      })
      .catch(async (err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 409) {
          redactPassageInSearchResults(passageId, selectedSummary?.document_version_id);
          if (selectedSummary) {
            await applyWithdrawnFallback(selectedSummary);
            return;
          }
          selectedSummaryRef.current = null;
          setPassage(null);
          setLineage(null);
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          setError(formatApiError(err, "Tài liệu đã bị thu hồi."));
          return;
        }
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          selectedSummaryRef.current = null;
          setTerminalLoadError(true);
        }
        setPassage(null);
        setLineage(null);
        setWithdrawnFailClosed(false);
        setError(formatApiError(err, "Không thể tải trích đoạn tài liệu."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [passageId, allowHistorical, redactPassageInSearchResults]);

  useEffect(() => {
    if (!passageId || withdrawnFailClosed || terminalLoadError) return;
    let cancelled = false;
    const refreshPassage = async () => {
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (cancelled) return;
        if (latest.status === "withdrawn" || latest.is_tombstoned) {
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(latest.passage_id, latest.document_version_id);
          setPassage({
            ...latest,
            content: "",
            status: "withdrawn",
            is_tombstoned: true,
          });
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          setError(null);
          return;
        }
        setPassage(latest);
        setWithdrawnFailClosed(false);
        setError(null);
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 409) {
          const fallback =
            selectedSummaryRef.current?.passage_id === passageId
              ? selectedSummaryRef.current
              : passageRef.current?.passage_id === passageId
                ? passageRef.current
                : null;
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(passageId, fallback?.document_version_id);
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          if (fallback) {
            setPassage({
              ...fallback,
              content: "",
              status: "withdrawn",
              is_tombstoned: true,
            });
            setError(null);
            void getDocumentLineage(fallback.document_id)
              .then((lin) => {
                if (!cancelled) setLineage(lin);
              })
              .catch(() => null);
            return;
          }
          setPassage(null);
          setLineage(null);
          setError(formatApiError(err, "Tài liệu đã bị thu hồi."));
          return;
        }
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          selectedSummaryRef.current = null;
          setTerminalLoadError(true);
        }
        setPassage(null);
        setLineage(null);
        setError(formatApiError(err, "Không thể xác minh trạng thái tài liệu hiện tại."));
      }
    };
    const onFocus = () => void refreshPassage();
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void refreshPassage();
      }
    };
    const intervalId = window.setInterval(
      () => void refreshPassage(),
      ACTIVE_VIEW_REFRESH_INTERVAL_MS
    );
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [
    passageId,
    allowHistorical,
    withdrawnFailClosed,
    terminalLoadError,
    redactPassageInSearchResults,
  ]);

  const runSearch = useCallback(
    async (rawQuery: string, filterKey: LifecycleFilterKey, dateOverride?: string) => {
      const trimmed = rawQuery.trim();
      if (!trimmed) return;
      const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === filterKey);
      const effectiveKey: LifecycleFilterKey =
        !isPrivileged && chip?.privilegedOnly ? "all" : filterKey;
      const effectiveChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === effectiveKey);
      const supportsHistoricalDate = effectiveKey === "all" || effectiveKey === "superseded";
      const effectiveDate = supportsHistoricalDate
        ? (dateOverride ?? governingDate).trim() || undefined
        : undefined;

      const reqId = ++searchRequestSeqRef.current;
      setSearching(true);
      setError(null);
      setHasSearched(true);

      try {
        const res = await searchPassages(trimmed, {
          topK: 8,
          statuses: effectiveKey === "all" ? undefined : effectiveChip?.statuses,
          governingDate: effectiveDate,
          allowHistorical: effectiveKey === "all" || effectiveKey === "superseded",
          allowFuturePreview:
            isPrivileged && (effectiveKey === "all" || effectiveKey === "scheduled"),
        });
        if (reqId === searchRequestSeqRef.current) {
          lastSearchContextRef.current = {
            query: trimmed,
            filterKey: effectiveKey,
            governingDate: effectiveDate,
          };
          setSearchResults(sanitizeSearchResults(res.passages));
        }
      } catch (err) {
        if (reqId === searchRequestSeqRef.current) {
          lastSearchContextRef.current = null;
          setSearchResults([]);
          const msg = formatApiError(err, "Không thể tìm kiếm trích đoạn tài liệu.");
          setError(msg);
          showToast({ tone: "error", message: msg });
        }
      } finally {
        if (reqId === searchRequestSeqRef.current) {
          setSearching(false);
        }
      }
    },
    [governingDate, isPrivileged, sanitizeSearchResults, showToast]
  );

  // INV-06 active-view revalidation for visible search result cards (60s + focus + visibilitychange).
  const hasVisibleActiveSearchResults = useMemo(
    () =>
      searchResults.some(
        (item) =>
          item.status !== "withdrawn" && item.status !== "quarantined" && !item.is_tombstoned
      ),
    [searchResults]
  );

  useEffect(() => {
    if (!hasVisibleActiveSearchResults || !lastSearchContextRef.current) return;
    let cancelled = false;
    const revalidateSearchResults = async () => {
      const ctx = lastSearchContextRef.current;
      if (!ctx) return;
      const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === ctx.filterKey);
      const effectiveKey: LifecycleFilterKey =
        !isPrivileged && chip?.privilegedOnly ? "all" : ctx.filterKey;
      const effectiveChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === effectiveKey);
      try {
        const res = await searchPassages(ctx.query, {
          topK: 8,
          statuses: effectiveKey === "all" ? undefined : effectiveChip?.statuses,
          governingDate: ctx.governingDate,
          allowHistorical: effectiveKey === "all" || effectiveKey === "superseded",
          allowFuturePreview:
            isPrivileged && (effectiveKey === "all" || effectiveKey === "scheduled"),
        });
        if (!cancelled) {
          setSearchResults(sanitizeSearchResults(res.passages));
        }
      } catch {
        if (!cancelled) {
          setSearchResults([]);
        }
      }
    };
    const onFocus = () => void revalidateSearchResults();
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void revalidateSearchResults();
      }
    };
    const intervalId = window.setInterval(
      () => void revalidateSearchResults(),
      ACTIVE_VIEW_REFRESH_INTERVAL_MS
    );
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [hasVisibleActiveSearchResults, isPrivileged, sanitizeSearchResults]);

  function handleSearch(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    void runSearch(searchQuery, statusFilter);
  }

  function handleFilterSelect(nextKey: LifecycleFilterKey) {
    setStatusFilter(nextKey);
    if (searchQuery.trim()) {
      void runSearch(searchQuery, nextKey);
    }
  }

  const handleSelectPassage = useCallback((selected: PassageSummary) => {
    const needsHistorical = selected.status === "superseded";
    selectedSummaryRef.current = selected;
    setPassageId(selected.passage_id);
    setAllowHistorical(needsHistorical);
    setError(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("passage_id", selected.passage_id);
      if (needsHistorical) {
        url.searchParams.set("allow_historical", "true");
      } else {
        url.searchParams.delete("allow_historical");
      }
      window.history.replaceState({}, "", url.toString());
    }
  }, []);

  function handleClosePassageDetail() {
    selectedSummaryRef.current = null;
    setPassageId(null);
    setAllowHistorical(false);
    setPassage(null);
    setWithdrawnFailClosed(false);
    setLineage(null);
    setError(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.delete("passage_id");
      url.searchParams.delete("allow_historical");
      window.history.replaceState({}, "", url.toString());
    }
  }

  const activeSupersedingVersion = useMemo<DocumentLineageVersion | null>(() => {
    if (!passage || !lineage) return null;
    return (
      lineage.versions.find(
        (entry) =>
          entry.status === "effective" &&
          entry.document_version_id !== passage.document_version_id
      ) ??
      lineage.versions.find(
        (entry) =>
          entry.supersedes === passage.document_version_id &&
          entry.document_version_id !== passage.document_version_id
      ) ??
      null
    );
  }, [lineage, passage]);

  async function handleJumpToVersion(targetVersion: DocumentLineageVersion) {
    if (!passage) return;
    setJumpingVersionId(targetVersion.document_version_id);
    try {
      const queryTitle = normalizeVi(lineage?.title ?? passage.title);
      const res = await searchPassages(queryTitle, {
        topK: 8,
        statuses: [targetVersion.status],
        governingDate:
          targetVersion.status === "superseded" ? targetVersion.effective_from : undefined,
        allowHistorical: targetVersion.status === "superseded",
        allowFuturePreview: isPrivileged && targetVersion.status === "scheduled",
      });
      const matched =
        res.passages.find(
          (item) => item.document_version_id === targetVersion.document_version_id
        ) ??
        res.passages.find(
          (item) =>
            item.document_id === passage.document_id && item.status === targetVersion.status
        );

      if (matched) {
        handleSelectPassage(matched);
        showToast({
          tone: "success",
          message: `Đã mở phiên bản ${targetVersion.document_version_id}.`,
        });
      } else {
        const nextFilter = mapStatusToFilterKey(targetVersion.status);
        setSearchQuery(queryTitle);
        setStatusFilter(nextFilter);
        setHasSearched(true);
        setSearchResults(res.passages);
        showToast({
          tone: "info",
          message: `Chưa tìm thấy trích đoạn trực tiếp cho ${targetVersion.document_version_id}. Kiểm tra kết quả tìm kiếm hoặc bảng lịch sử phiên bản bên dưới.`,
        });
      }
    } catch (err) {
      showToast({
        tone: "error",
        message: formatApiError(err, "Không thể chuyển sang phiên bản đã chọn."),
      });
    } finally {
      setJumpingVersionId(null);
    }
  }

  const isWithdrawnOrStale = Boolean(
    passage &&
      (passage.status === "withdrawn" ||
        passage.status === "superseded" ||
        passage.is_tombstoned)
  );

  const isUnpublishedState = Boolean(
    passage &&
      (passage.status === "draft" ||
        passage.status === "owner_reviewed" ||
        passage.status === "approved" ||
        passage.status === "scheduled" ||
        passage.status === "quarantined")
  );

  return (
    <VStack gap={4}>
      <HStack as="header" justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1}>Kho nguồn chính sách</Heading>
          <Text as="p" type="supporting" color="secondary">
            Tra cứu nguyên văn điều khoản gốc, kiểm tra trạng thái hiệu lực và lịch sử phiên bản.
          </Text>
        </VStack>

        <HStack align="center" wrap="wrap" gap={2}>
          {snapshotAge?.snapshot_age_hours != null && (
            <StatusBadge
              tone={snapshotAge.is_stale ? "err" : "ok"}
              label={
                snapshotAge.is_stale
                  ? `Dữ liệu cách đây ${snapshotAge.snapshot_age_hours} giờ · Cần cập nhật`
                  : `Dữ liệu cập nhật ${snapshotAge.snapshot_age_hours} giờ trước`
              }
              title={
                snapshotAge.last_successful_import_at
                  ? `Lần nhập gần nhất: ${formatVnDateTime(snapshotAge.last_successful_import_at)}`
                  : undefined
              }
            />
          )}
          <Button label="Quay lại Tra cứu" variant="secondary" size="sm" href="/chat" />
        </HStack>
      </HStack>

      <Banner
        status="warning"
        collapsible={false}
        role="note"
        title="Quyền xem và hiệu lực tài liệu được kiểm tra lại mỗi 60 giây hoặc khi bạn quay lại cửa sổ này."
        endContent={
          snapshotAge?.last_successful_import_at ? (
            <Code color="secondary">
              Đồng bộ: {formatVnDateTime(snapshotAge.last_successful_import_at)}
            </Code>
          ) : undefined
        }
      />

      <Card padding={4}>
        <VStack gap={4}>
          <HStack as="form" onSubmit={handleSearch} gap={2} wrap="wrap" align="end">
            <TextInput
              type="search"
              label="Từ khóa tìm trích đoạn"
              isLabelHidden
              placeholder="Nhập từ khóa chính sách, điều khoản hoặc quy trình (ví dụ: chiết khấu B2B, bảo hành)..."
              value={searchQuery}
              onChange={(val) => setSearchQuery(val)}
              containerStyle={{ flex: "1 1 auto" }}
              hasClear
            />
            <Button
              type="submit"
              label={searching ? "Đang tìm..." : "Tìm trích đoạn"}
              variant="primary"
              isLoading={searching}
              isDisabled={searching || !searchQuery.trim()}
            />
            {passageId && (
              <Button
                label="Đóng chi tiết"
                variant="secondary"
                onClick={handleClosePassageDetail}
              />
            )}
          </HStack>

          <VStack gap={2}>
            <HStack
              data-testid="evidence-status-filters"
              role="group"
              aria-label="Lọc theo trạng thái vòng đời tài liệu"
              wrap="wrap"
              gap={2}
              align="center"
            >
              {visibleFilterChips.map((chip) => (
                <ToggleButton
                  key={chip.key}
                  label={chip.label}
                  size="sm"
                  isPressed={statusFilter === chip.key}
                  onPressedChange={() => handleFilterSelect(chip.key)}
                />
              ))}
            </HStack>

            {(statusFilter === "superseded" || statusFilter === "all") && (
              <HStack
                data-testid="evidence-historical-date-row"
                align="end"
                wrap="wrap"
                gap={3}
                paddingBlockStart={1}
              >
                <VStack data-testid="evidence-historical-date-wrap">
                  <DateInput
                    label="Ngày tra cứu lịch sử"
                    size="sm"
                    value={toIsoDateString(governingDate)}
                    onChange={(val) => setGoverningDate(val ?? "")}
                    format="system_date"
                    placeholder="YYYY-MM-DD"
                    hasClear
                    data-testid="evidence-historical-date"
                  />
                </VStack>
                {governingDate && (
                  <Button
                    label="Xóa ngày lịch sử"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setGoverningDate("");
                      if (searchQuery.trim()) {
                        void runSearch(searchQuery, statusFilter, "");
                      }
                    }}
                  />
                )}
                <Text type="supporting" color="secondary">
                  {statusFilter === "superseded" && !governingDate && !isPrivileged
                    ? "Chọn ngày giao dịch trong quá khứ để tra cứu phiên bản Đã thay thế."
                    : "Để trống để tra cứu theo ngày hiện tại (giờ VN)."}
                </Text>
              </HStack>
            )}

            {!isPrivileged && (
              <Text as="p" type="supporting" color="secondary">
                Bản nháp, chờ duyệt và tài liệu chưa phát hành chỉ hiển thị với chủ sở hữu chính
                sách hoặc quản trị tri thức.
              </Text>
            )}
          </VStack>

          {searching && (
            <VStack gap={2}>
              <SkeletonCard lines={2} label="Đang tìm kiếm trích đoạn tài liệu" />
              <SkeletonCard lines={2} label="Đang tải danh sách kết quả" />
            </VStack>
          )}

          {hasSearched && !searching && searchResults.length === 0 && !error && (
            <EmptyState
              icon="search"
              title={`Không có trích đoạn khớp với "${normalizeVi(searchQuery.trim())}"`}
              description={
                statusFilter !== "all"
                  ? "Thử chuyển bộ lọc sang Tất cả hoặc dùng từ khóa rộng hơn."
                  : "Thử rút gọn từ khóa hoặc tìm theo tên điều khoản chính sách."
              }
              actionLabel={statusFilter !== "all" ? "Tìm trong Tất cả trạng thái" : "Xóa từ khóa"}
              onAction={() => {
                if (statusFilter !== "all") {
                  handleFilterSelect("all");
                } else {
                  setSearchQuery("");
                  setHasSearched(false);
                  setSearchResults([]);
                }
              }}
            />
          )}

          {!searching && searchResults.length > 0 && (
            <VStack gap={3}>
              <HStack justify="between" align="center" wrap="wrap" gap={2}>
                <Text type="supporting" color="secondary">
                  Tìm thấy {searchResults.length} trích đoạn phù hợp
                </Text>
                {passageId && (
                  <Text type="supporting" color="secondary">
                    Chọn một trích đoạn khác để đổi nội dung đang xem bên dưới
                  </Text>
                )}
              </HStack>

              <VStack gap={2}>
                {searchResults.map((item) => {
                  const isSelected = passageId === item.passage_id;
                  const isRestricted =
                    item.status === "withdrawn" ||
                    item.status === "quarantined" ||
                    item.is_tombstoned;
                  return (
                    <ClickableCard
                      key={item.passage_id}
                      data-testid={`search-result-card-${item.passage_id}`}
                      label={`${normalizeVi(item.title)} — ${normalizeVi(item.clause_ref)}`}
                      onClick={() => handleSelectPassage(item)}
                      variant={isSelected ? "blue" : "muted"}
                      padding={3}
                    >
                      <VStack gap={1.5}>
                        <HStack justify="between" align="center" wrap="wrap" gap={2}>
                          <Text weight="semibold">{normalizeVi(item.title)}</Text>
                          <HStack align="center" gap={1.5}>
                            {isSelected && <Token label="Đang xem" size="sm" color="blue" />}
                            <LifecycleBadge status={item.status} />
                          </HStack>
                        </HStack>

                        <Text type="supporting" color="secondary">
                          {normalizeVi(item.clause_ref)} (tr. {item.page_number}) · Hiệu lực từ{" "}
                          {formatVnDate(item.effective_from)}
                          {item.effective_to ? ` đến ${formatVnDate(item.effective_to)}` : ""}
                        </Text>

                        {isRestricted ? (
                          <Banner
                            status="error"
                            collapsible={false}
                            data-testid={`search-result-restricted-${item.passage_id}`}
                            title={
                              item.status === "quarantined"
                                ? "Nội dung đang bị cách ly để kiểm tra — không hiển thị trích đoạn."
                                : "Nội dung đã bị thu hồi hoặc vô hiệu hóa — không hiển thị trích đoạn."
                            }
                          />
                        ) : (
                          <Text as="p" type="supporting" color="secondary" maxLines={2}>
                            {normalizeVi(item.content)}
                          </Text>
                        )}
                      </VStack>
                    </ClickableCard>
                  );
                })}
              </VStack>
            </VStack>
          )}
        </VStack>
      </Card>

      {error && (
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Không thể xác minh tài liệu"
          description={error}
        />
      )}

      {!passageId && !hasSearched && !searching && !error && (
        <Card padding={6}>
          <EmptyState
            icon="document"
            title="Chưa chọn trích đoạn tài liệu"
            description="Nhập từ khóa vào ô tìm kiếm phía trên hoặc mở trực tiếp một trích dẫn từ trang Tra cứu."
          />
        </Card>
      )}

      {passageId && loading && (
        <Grid columns={{ minWidth: 300, max: 2 }} gap={4}>
          <SkeletonCard lines={4} label="Đang tải nội dung trích đoạn" />
          <SkeletonCard lines={4} label="Đang tải thông tin tài liệu nguồn" />
        </Grid>
      )}

      {passage && !loading && (
        <VStack gap={4}>
          {isWithdrawnOrStale && (
            <Card
              variant="red"
              padding={4}
              role="alert"
              data-testid="evidence-withdrawn-banner"
            >
              <HStack justify="between" align="center" wrap="wrap" gap={3}>
                <HStack align="start" gap={3}>
                  <Icon icon="warning" color="error" size="md" />
                  <VStack gap={1}>
                    <Heading level={3}>
                      {passage.status === "withdrawn" || passage.is_tombstoned
                        ? "Tài liệu này đã bị thu hồi"
                        : "Phiên bản này đã được thay thế"}
                    </Heading>
                    <Text as="p">
                      Không dùng nội dung này cho giao dịch hiện tại.
                      {activeSupersedingVersion
                        ? ` Phiên bản mới hơn hiện có: ${activeSupersedingVersion.document_version_id}.`
                        : ""}
                    </Text>
                    {(passage.status === "withdrawn" || passage.is_tombstoned) && (
                      <Text as="p" type="supporting" color="secondary">
                        {normalizeVi(passage.title)} · {normalizeVi(passage.clause_ref)} (tr.{" "}
                        {passage.page_number}) · Hiệu lực: {formatVnDate(passage.effective_from)}
                        {passage.effective_to ? ` → ${formatVnDate(passage.effective_to)}` : ""}
                      </Text>
                    )}
                  </VStack>
                </HStack>

                {activeSupersedingVersion && (
                  <HStack align="center" wrap="wrap" gap={2}>
                    <Button
                      label={
                        jumpingVersionId === activeSupersedingVersion.document_version_id
                          ? "Đang mở..."
                          : activeSupersedingVersion.status === "effective"
                            ? `Mở bản đang hiệu lực (${activeSupersedingVersion.document_version_id})`
                            : `Xem bản thay thế (${activeSupersedingVersion.document_version_id})`
                      }
                      variant="destructive"
                      size="sm"
                      isLoading={jumpingVersionId === activeSupersedingVersion.document_version_id}
                      isDisabled={jumpingVersionId === activeSupersedingVersion.document_version_id}
                      onClick={() => void handleJumpToVersion(activeSupersedingVersion)}
                    />
                    <Button
                      label="Xem lịch sử"
                      variant="secondary"
                      size="sm"
                      href="#lineage-table"
                    />
                  </HStack>
                )}
              </HStack>
            </Card>
          )}

          {!isWithdrawnOrStale && isUnpublishedState && (
            <Banner
              status="info"
              collapsible={false}
              role="note"
              title="Trạng thái nội bộ chưa phát hành"
              description={
                passage.status === "scheduled"
                  ? `Phiên bản này đã lên lịch và chỉ bắt đầu có hiệu lực từ ngày ${formatVnDate(passage.effective_from)}. Chưa áp dụng cho giao dịch hôm nay.`
                  : "Trích đoạn này đang ở trạng thái nội bộ chưa phát hành (bản nháp, chờ duyệt hoặc cách ly). Chỉ dùng để rà soát quản trị."
              }
            />
          )}

          <Grid columns={{ minWidth: 300, max: 2 }} gap={4} align="start">
            <Card padding={4}>
              <VStack gap={3}>
                <HStack justify="between" align="start" wrap="wrap" gap={2}>
                  <Heading level={2}>{normalizeVi(passage.title)}</Heading>
                  <LifecycleBadge status={passage.status} />
                </HStack>

                {withdrawnFailClosed ||
                passage.status === "withdrawn" ||
                passage.is_tombstoned ? (
                  <Banner
                    status="error"
                    collapsible={false}
                    title="Nội dung đã bị chặn (fail-closed)"
                    description="Nội dung nguyên văn không được hiển thị do phiên bản tài liệu này đã bị thu hồi (fail-closed). Vui lòng đối chiếu metadata nguồn bên cạnh hoặc mở phiên bản đang hiệu lực trong Lịch sử phiên bản bên dưới."
                  />
                ) : (
                  <Blockquote>
                    <Text as="p" style={{ whiteSpace: "pre-wrap" }}>
                      {normalizeVi(passage.content)}
                    </Text>
                  </Blockquote>
                )}
              </VStack>
            </Card>

            <Card padding={4}>
              <VStack gap={3}>
                <Heading level={3}>Thông tin tài liệu nguồn</Heading>
                <MetadataList columns={1}>
                  <MetadataListItem label="Mã trích đoạn">
                    <Code>{passage.passage_id}</Code>
                  </MetadataListItem>
                  <MetadataListItem label="Tài liệu">
                    <HStack wrap="wrap" gap={1} align="center">
                      <Code>{passage.document_id}</Code>
                      <Text color="secondary">·</Text>
                      <Code>{passage.document_version_id}</Code>
                    </HStack>
                  </MetadataListItem>
                  <MetadataListItem label="Điều khoản">
                    <Text>
                      {normalizeVi(passage.clause_ref)} (tr. {passage.page_number})
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Hiệu lực">
                    <Text>
                      {formatVnDate(passage.effective_from)} →{" "}
                      {passage.effective_to
                        ? formatVnDate(passage.effective_to)
                        : "Không giới hạn"}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Đối tượng áp dụng">
                    <Text>{passage.audience.join(", ") || "—"}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="Phụ lục">
                    <Text>
                      {passage.has_essential_attachments ? "Đầy đủ" : "Thiếu phụ lục"}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Nguồn gốc">
                    <Text type="code" wordBreak="break-all">
                      {passage.source_ref}
                    </Text>
                  </MetadataListItem>
                  {lineage && (
                    <MetadataListItem label="Đơn vị phụ trách">
                      <Text>
                        {normalizeVi(lineage.owner)} ·{" "}
                        {AUTHORITY_TIER_LABELS[lineage.authority_tier] ?? lineage.authority_tier} (
                        {POLICY_FAMILY_LABELS[lineage.policy_family] ?? lineage.policy_family})
                      </Text>
                    </MetadataListItem>
                  )}
                  {snapshotAge?.snapshot_age_hours != null && (
                    <MetadataListItem label="Độ tuổi dữ liệu">
                      <StatusBadge
                        tone={snapshotAge.is_stale ? "err" : "ok"}
                        label={`${snapshotAge.snapshot_age_hours} giờ${snapshotAge.is_stale ? " (Cần cập nhật)" : ""}`}
                        dot={false}
                      />
                    </MetadataListItem>
                  )}
                </MetadataList>
              </VStack>
            </Card>
          </Grid>

          {lineage && lineage.versions.length > 0 && (
            <Card id="lineage-table" padding={4}>
              <VStack gap={3}>
                <Heading level={3}>Lịch sử phiên bản</Heading>
                <ScrollableArea axis="inline" label="Lịch sử phiên bản tài liệu">
                  <Table density="compact" dividers="rows" hasHover>
                    <TableHeader>
                      <TableRow>
                        <TableHeaderCell>Phiên bản</TableHeaderCell>
                        <TableHeaderCell>Trạng thái</TableHeaderCell>
                        <TableHeaderCell>Hiệu lực từ</TableHeaderCell>
                        <TableHeaderCell>Đến ngày</TableHeaderCell>
                        <TableHeaderCell>Thời điểm ghi nhận</TableHeaderCell>
                        <TableHeaderCell>Thay thế cho</TableHeaderCell>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {lineage.versions.map((entry) => {
                        const isCurrent =
                          entry.document_version_id === passage.document_version_id;
                        const isRecommendedActive =
                          isWithdrawnOrStale &&
                          activeSupersedingVersion?.document_version_id ===
                            entry.document_version_id;
                        return (
                          <TableRow key={entry.document_version_id}>
                            <TableCell>
                              <HStack align="center" wrap="wrap" gap={1.5}>
                                <Code>{entry.document_version_id}</Code>
                                {isCurrent && <Token label="đang xem" size="sm" color="green" />}
                                {isRecommendedActive && (
                                  <Button
                                    label={
                                      jumpingVersionId === entry.document_version_id
                                        ? "Đang mở..."
                                        : "Mở bản này"
                                    }
                                    variant="secondary"
                                    size="sm"
                                    isLoading={jumpingVersionId === entry.document_version_id}
                                    isDisabled={jumpingVersionId === entry.document_version_id}
                                    onClick={() => void handleJumpToVersion(entry)}
                                  />
                                )}
                              </HStack>
                            </TableCell>
                            <TableCell>
                              <LifecycleBadge status={entry.status} />
                            </TableCell>
                            <TableCell>
                              <Code color="secondary">{formatVnDate(entry.effective_from)}</Code>
                            </TableCell>
                            <TableCell>
                              <Code color="secondary">
                                {entry.effective_to ? formatVnDate(entry.effective_to) : "—"}
                              </Code>
                            </TableCell>
                            <TableCell>
                              <Code color="secondary">
                                {formatVnDateTime(entry.recorded_at)}
                              </Code>
                            </TableCell>
                            <TableCell>
                              {entry.supersedes ? (
                                <Code color="secondary">{entry.supersedes}</Code>
                              ) : (
                                <Text color="secondary">—</Text>
                              )}
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </ScrollableArea>
              </VStack>
            </Card>
          )}
        </VStack>
      )}
    </VStack>
  );
}

export default function EvidenceViewerPage() {
  return (
    <Suspense fallback={<SkeletonCard lines={4} label="Đang tải kho nguồn chính sách" />}>
      <EvidenceViewerContent />
    </Suspense>
  );
}
