"use client";

/**
 * Evidence Viewer — Tra cứu trích đoạn nguồn, lọc vòng đời 7 trạng thái,
 * hiển thị nguyên văn, metadata chuẩn hóa và lịch sử phiên bản.
 */

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";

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

  const isPrivileged = Boolean(
    profile?.roles.some((role) => PRIVILEGED_ROLES.has(role))
  );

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

  function handleSearch(event: FormEvent<HTMLFormElement>) {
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
    <div style={{ display: "grid", gap: 16 }}>
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div style={{ display: "grid", gap: 4 }}>
          <h1
            style={{
              margin: 0,
              fontSize: 20,
              fontWeight: 700,
              color: "var(--brand-primary)",
              letterSpacing: "-0.015em",
            }}
          >
            Kho nguồn chính sách
          </h1>
          <p style={{ margin: 0, fontSize: 13, color: "var(--text-muted)" }}>
            Tra cứu nguyên văn điều khoản gốc, kiểm tra trạng thái hiệu lực và lịch sử phiên bản.
          </p>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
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
          <Link href="/chat" className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm">
            Quay lại Tra cứu
          </Link>
        </div>
      </header>

      <div
        role="note"
        className="ckpa-card"
        style={{
          background: "var(--warn-bg)",
          borderColor: "var(--warn-border)",
          color: "var(--warn-fg)",
          padding: "10px 14px",
          fontSize: 12.5,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <span>
          Quyền xem và hiệu lực tài liệu được kiểm tra lại mỗi 60 giây hoặc khi bạn quay lại cửa sổ
          này.
        </span>
        {snapshotAge?.last_successful_import_at && (
          <span className="mono" style={{ fontSize: 12 }}>
            Đồng bộ: {formatVnDateTime(snapshotAge.last_successful_import_at)}
          </span>
        )}
      </div>

      {/* Thanh tìm kiếm luôn hiển thị ở đầu trang kể cả khi đang mở chi tiết trích đoạn */}
      <section className="ckpa-card" style={{ display: "grid", gap: 14, padding: 18 }}>
        <form
          onSubmit={handleSearch}
          style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}
        >
          <input
            type="text"
            className="ckpa-input"
            aria-label="Từ khóa tìm trích đoạn"
            placeholder="Nhập từ khóa chính sách, điều khoản hoặc quy trình (ví dụ: chiết khấu B2B, bảo hành)..."
            value={searchQuery}
            onChange={(event) => setSearchQuery(event.target.value)}
            style={{ flex: "1 1 280px" }}
          />
          <button
            type="submit"
            disabled={searching || !searchQuery.trim()}
            className="ckpa-btn ckpa-btn-primary"
          >
            {searching ? "Đang tìm..." : "Tìm trích đoạn"}
          </button>
          {passageId && (
            <button
              type="button"
              onClick={handleClosePassageDetail}
              className="ckpa-btn ckpa-btn-secondary"
            >
              Đóng chi tiết
            </button>
          )}
        </form>

        <div style={{ display: "grid", gap: 8 }}>
          <div
            data-testid="evidence-status-filters"
            role="group"
            aria-label="Lọc theo trạng thái vòng đời tài liệu"
            style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}
          >
            {visibleFilterChips.map((chip) => {
              const active = statusFilter === chip.key;
              return (
                <button
                  key={chip.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => handleFilterSelect(chip.key)}
                  className="ckpa-chip"
                  style={{
                    padding: "6px 12px",
                    fontWeight: active ? 600 : 500,
                    backgroundColor: active ? "var(--crit-bg)" : "var(--bg-subtle)",
                    color: active ? "var(--crit-fg)" : "var(--text-secondary)",
                    borderColor: active ? "var(--brand-accent)" : "var(--border-subtle)",
                  }}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>

          {(statusFilter === "superseded" || statusFilter === "all") && (
            <div
              data-testid="evidence-historical-date-row"
              style={{
                display: "flex",
                alignItems: "center",
                gap: 10,
                flexWrap: "wrap",
                paddingTop: 4,
              }}
            >
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 8,
                  fontSize: 12.5,
                  fontWeight: 600,
                  color: "var(--text-secondary)",
                }}
              >
                <span>Ngày tra cứu lịch sử</span>
                <input
                  type="date"
                  aria-label="Ngày tra cứu lịch sử"
                  data-testid="evidence-historical-date"
                  className="ckpa-input"
                  value={governingDate}
                  onChange={(event) => setGoverningDate(event.target.value)}
                  style={{ width: "auto", padding: "5px 10px", fontSize: 12.5 }}
                />
              </label>
              {governingDate && (
                <button
                  type="button"
                  className="ckpa-btn ckpa-btn-ghost ckpa-btn-sm"
                  onClick={() => {
                    setGoverningDate("");
                    if (searchQuery.trim()) {
                      void runSearch(searchQuery, statusFilter, "");
                    }
                  }}
                >
                  Xóa ngày lịch sử
                </button>
              )}
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                {statusFilter === "superseded" && !governingDate && !isPrivileged
                  ? "Chọn ngày giao dịch trong quá khứ để tra cứu phiên bản Đã thay thế."
                  : "Để trống để tra cứu theo ngày hiện tại (giờ VN)."}
              </span>
            </div>
          )}

          {!isPrivileged && (
            <p style={{ margin: 0, fontSize: 12, color: "var(--text-muted)" }}>
              Bản nháp, chờ duyệt và tài liệu chưa phát hành chỉ hiển thị với chủ sở hữu chính sách
              hoặc quản trị tri thức.
            </p>
          )}
        </div>

        {searching && (
          <div style={{ display: "grid", gap: 10 }}>
            <SkeletonCard lines={2} label="Đang tìm kiếm trích đoạn tài liệu" />
            <SkeletonCard lines={2} label="Đang tải danh sách kết quả" />
          </div>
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
          <div style={{ display: "grid", gap: 10 }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 8,
                fontSize: 12.5,
                color: "var(--text-muted)",
              }}
            >
              <span>Tìm thấy {searchResults.length} trích đoạn phù hợp</span>
              {passageId && <span>Chọn một trích đoạn khác để đổi nội dung đang xem bên dưới</span>}
            </div>
            <div style={{ display: "grid", gap: 8 }}>
              {searchResults.map((item) => {
                const isSelected = passageId === item.passage_id;
                return (
                  <button
                    key={item.passage_id}
                    type="button"
                    onClick={() => handleSelectPassage(item)}
                    className="ckpa-card ckpa-card-interactive"
                    style={{
                      textAlign: "left",
                      background: isSelected ? "var(--brand-accent-soft)" : "var(--bg-canvas)",
                      borderColor: isSelected ? "var(--brand-accent)" : "var(--border-subtle)",
                      display: "grid",
                      gap: 6,
                      padding: "12px 14px",
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        flexWrap: "wrap",
                      }}
                    >
                      <span
                        style={{
                          fontWeight: 600,
                          fontSize: 14,
                          color: "var(--text-primary)",
                        }}
                      >
                        {normalizeVi(item.title)}
                      </span>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        {isSelected && (
                          <span
                            className="ckpa-chip"
                            style={{
                              padding: "2px 8px",
                              fontSize: 11.5,
                              backgroundColor: "var(--bg-surface)",
                              color: "var(--crit-fg)",
                              borderColor: "var(--crit-border)",
                            }}
                          >
                            Đang xem
                          </span>
                        )}
                        <LifecycleBadge status={item.status} />
                      </div>
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {normalizeVi(item.clause_ref)} (tr. {item.page_number}) · Hiệu lực từ{" "}
                      {formatVnDate(item.effective_from)}
                      {item.effective_to ? ` đến ${formatVnDate(item.effective_to)}` : ""}
                    </div>
                    {item.status === "withdrawn" ||
                    item.status === "quarantined" ||
                    item.is_tombstoned ? (
                      <div
                        data-testid={`search-result-restricted-${item.passage_id}`}
                        style={{
                          fontSize: 12.5,
                          color: "var(--err-fg)",
                          lineHeight: 1.45,
                          fontStyle: "italic",
                        }}
                      >
                        {item.status === "quarantined"
                          ? "Nội dung đang bị cách ly để kiểm tra — không hiển thị trích đoạn."
                          : "Nội dung đã bị thu hồi hoặc vô hiệu hóa — không hiển thị trích đoạn."}
                      </div>
                    ) : (
                      <div
                        style={{
                          fontSize: 13,
                          color: "var(--text-secondary)",
                          lineHeight: 1.5,
                          display: "-webkit-box",
                          WebkitLineClamp: 2,
                          WebkitBoxOrient: "vertical",
                          overflow: "hidden",
                        }}
                      >
                        {normalizeVi(item.content)}
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--err-bg)",
            borderColor: "var(--err-border)",
            color: "var(--err-fg)",
            padding: "12px 16px",
            fontSize: 13,
          }}
        >
          <strong>Không thể xác minh tài liệu:</strong> {error}
        </div>
      )}

      {!passageId && !hasSearched && !searching && !error && (
        <EmptyState
          icon="document"
          title="Chưa chọn trích đoạn tài liệu"
          description="Nhập từ khóa vào ô tìm kiếm phía trên hoặc mở trực tiếp một trích dẫn từ trang Tra cứu."
        />
      )}

      {passageId && loading && (
        <div className="ckpa-evidence-grid">
          <SkeletonCard lines={4} label="Đang tải nội dung trích đoạn" />
          <SkeletonCard lines={4} label="Đang tải thông tin tài liệu nguồn" />
        </div>
      )}

      {passage && !loading && (
        <>
          {isWithdrawnOrStale && (
            <div
              role="alert"
              data-testid="evidence-withdrawn-banner"
              className="ckpa-card"
              style={{
                backgroundColor: "var(--err-bg)",
                borderColor: "var(--err-border)",
                color: "var(--err-fg)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 12,
                padding: "14px 16px",
              }}
            >
              <div style={{ display: "flex", alignItems: "flex-start", gap: 10, flex: "1 1 320px" }}>
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                  style={{ flexShrink: 0, marginTop: 2 }}
                >
                  <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
                  <line x1="12" y1="9" x2="12" y2="13" />
                  <line x1="12" y1="17" x2="12.01" y2="17" />
                </svg>
                <div style={{ display: "grid", gap: 2 }}>
                  <strong style={{ fontSize: 13.5 }}>
                    {passage.status === "withdrawn" || passage.is_tombstoned
                      ? "Tài liệu này đã bị thu hồi"
                      : "Phiên bản này đã được thay thế"}
                  </strong>
                  <span style={{ fontSize: 13 }}>
                    Không dùng nội dung này cho giao dịch hiện tại.
                    {activeSupersedingVersion
                      ? ` Phiên bản mới hơn hiện có: ${activeSupersedingVersion.document_version_id}.`
                      : ""}
                  </span>
                  {(passage.status === "withdrawn" || passage.is_tombstoned) && (
                    <span style={{ fontSize: 12.5 }}>
                      {normalizeVi(passage.title)} · {normalizeVi(passage.clause_ref)} (tr.{" "}
                      {passage.page_number}) · Hiệu lực: {formatVnDate(passage.effective_from)}
                      {passage.effective_to ? ` → ${formatVnDate(passage.effective_to)}` : ""}
                    </span>
                  )}
                </div>
              </div>

              {activeSupersedingVersion && (
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="ckpa-btn ckpa-btn-danger ckpa-btn-sm"
                    disabled={jumpingVersionId === activeSupersedingVersion.document_version_id}
                    onClick={() => void handleJumpToVersion(activeSupersedingVersion)}
                  >
                    {jumpingVersionId === activeSupersedingVersion.document_version_id
                      ? "Đang mở..."
                      : activeSupersedingVersion.status === "effective"
                        ? `Mở bản đang hiệu lực (${activeSupersedingVersion.document_version_id})`
                        : `Xem bản thay thế (${activeSupersedingVersion.document_version_id})`}
                  </button>
                  <a href="#lineage-table" className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm">
                    Xem lịch sử
                  </a>
                </div>
              )}
            </div>
          )}

          {!isWithdrawnOrStale && isUnpublishedState && (
            <div
              role="note"
              className="ckpa-card"
              style={{
                backgroundColor: "var(--crit-bg)",
                borderColor: "var(--crit-border)",
                color: "var(--crit-fg)",
                padding: "12px 16px",
                fontSize: 13,
              }}
            >
              {passage.status === "scheduled"
                ? `Phiên bản này đã lên lịch và chỉ bắt đầu có hiệu lực từ ngày ${formatVnDate(passage.effective_from)}. Chưa áp dụng cho giao dịch hôm nay.`
                : "Trích đoạn này đang ở trạng thái nội bộ chưa phát hành (bản nháp, chờ duyệt hoặc cách ly). Chỉ dùng để rà soát quản trị."}
            </div>
          )}

          <div className="ckpa-evidence-grid">
            <section className="ckpa-card" style={{ display: "grid", gap: 12 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "flex-start",
                  gap: 10,
                  flexWrap: "wrap",
                }}
              >
                <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>
                  {normalizeVi(passage.title)}
                </h2>
                <LifecycleBadge status={passage.status} />
              </div>

              {withdrawnFailClosed || passage.status === "withdrawn" || passage.is_tombstoned ? (
                <div
                  style={{
                    padding: "12px 14px",
                    borderLeft: "3px solid var(--err-border)",
                    backgroundColor: "var(--err-bg)",
                    color: "var(--err-fg)",
                    borderRadius: "0 8px 8px 0",
                    lineHeight: 1.65,
                    fontSize: 13.5,
                  }}
                >
                  Nội dung nguyên văn không được hiển thị do phiên bản tài liệu này đã bị thu hồi
                  (fail-closed). Vui lòng đối chiếu metadata nguồn bên cạnh hoặc mở phiên bản đang
                  hiệu lực trong Lịch sử phiên bản bên dưới.
                </div>
              ) : (
                <blockquote
                  style={{
                    margin: 0,
                    padding: "12px 14px",
                    borderLeft: "3px solid var(--brand-accent)",
                    backgroundColor: "var(--brand-accent-soft)",
                    borderRadius: "0 8px 8px 0",
                    whiteSpace: "pre-wrap",
                    lineHeight: 1.7,
                    fontSize: 13.5,
                    color: "var(--text-primary)",
                  }}
                >
                  {normalizeVi(passage.content)}
                </blockquote>
              )}
            </section>

            <section className="ckpa-card" style={{ display: "grid", gap: 10 }}>
              <h3
                style={{
                  margin: 0,
                  fontSize: 13.5,
                  fontWeight: 600,
                  color: "var(--text-secondary)",
                }}
              >
                Thông tin tài liệu nguồn
              </h3>
              <dl
                style={{
                  display: "grid",
                  gridTemplateColumns: "auto 1fr",
                  gap: "6px 12px",
                  margin: 0,
                  fontSize: 12.5,
                }}
              >
                <dt style={{ color: "var(--text-muted)" }}>Mã trích đoạn</dt>
                <dd style={{ margin: 0 }}>
                  <code>{passage.passage_id}</code>
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Tài liệu</dt>
                <dd style={{ margin: 0 }}>
                  <code>{passage.document_id}</code> · <code>{passage.document_version_id}</code>
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Điều khoản</dt>
                <dd style={{ margin: 0 }}>
                  {normalizeVi(passage.clause_ref)} (tr. {passage.page_number})
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Hiệu lực</dt>
                <dd style={{ margin: 0 }}>
                  {formatVnDate(passage.effective_from)} →{" "}
                  {passage.effective_to ? formatVnDate(passage.effective_to) : "Không giới hạn"}
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Đối tượng áp dụng</dt>
                <dd style={{ margin: 0 }}>{passage.audience.join(", ") || "—"}</dd>
                <dt style={{ color: "var(--text-muted)" }}>Phụ lục</dt>
                <dd style={{ margin: 0 }}>
                  {passage.has_essential_attachments ? "Đầy đủ" : "Thiếu phụ lục"}
                </dd>
                <dt style={{ color: "var(--text-muted)" }}>Nguồn gốc</dt>
                <dd style={{ margin: 0, wordBreak: "break-all" }}>
                  <code>{passage.source_ref}</code>
                </dd>
                {lineage && (
                  <>
                    <dt style={{ color: "var(--text-muted)" }}>Đơn vị phụ trách</dt>
                    <dd style={{ margin: 0 }}>
                      {normalizeVi(lineage.owner)} ·{" "}
                      {AUTHORITY_TIER_LABELS[lineage.authority_tier] ?? lineage.authority_tier} (
                      {POLICY_FAMILY_LABELS[lineage.policy_family] ?? lineage.policy_family})
                    </dd>
                  </>
                )}
                {snapshotAge?.snapshot_age_hours != null && (
                  <>
                    <dt style={{ color: "var(--text-muted)" }}>Độ tuổi dữ liệu</dt>
                    <dd
                      style={{
                        margin: 0,
                        color: snapshotAge.is_stale ? "var(--err-fg)" : "var(--ok-fg)",
                        fontWeight: 500,
                      }}
                    >
                      {snapshotAge.snapshot_age_hours} giờ
                      {snapshotAge.is_stale ? " (Cần cập nhật)" : ""}
                    </dd>
                  </>
                )}
              </dl>
            </section>
          </div>

          {lineage && lineage.versions.length > 0 && (
            <section
              id="lineage-table"
              className="ckpa-card"
              style={{ display: "grid", gap: 10 }}
            >
              <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Lịch sử phiên bản</h3>
              <div className="ckpa-table-wrap">
                <table className="ckpa-table">
                  <thead>
                    <tr>
                      <th scope="col">Phiên bản</th>
                      <th scope="col">Trạng thái</th>
                      <th scope="col">Hiệu lực từ</th>
                      <th scope="col">Đến ngày</th>
                      <th scope="col">Thời điểm ghi nhận</th>
                      <th scope="col">Thay thế cho</th>
                    </tr>
                  </thead>
                  <tbody>
                    {lineage.versions.map((entry) => {
                      const isCurrent = entry.document_version_id === passage.document_version_id;
                      const isRecommendedActive =
                        isWithdrawnOrStale &&
                        activeSupersedingVersion?.document_version_id ===
                          entry.document_version_id;
                      return (
                        <tr
                          key={entry.document_version_id}
                          style={{
                            backgroundColor: isCurrent ? "var(--ok-bg)" : undefined,
                          }}
                        >
                          <td>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                gap: 6,
                                flexWrap: "wrap",
                              }}
                            >
                              <code>{entry.document_version_id}</code>
                              {isCurrent && (
                                <span
                                  className="ckpa-chip"
                                  style={{ padding: "1px 6px", fontSize: 11 }}
                                >
                                  đang xem
                                </span>
                              )}
                              {isRecommendedActive && (
                                <button
                                  type="button"
                                  className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
                                  disabled={jumpingVersionId === entry.document_version_id}
                                  onClick={() => void handleJumpToVersion(entry)}
                                >
                                  {jumpingVersionId === entry.document_version_id
                                    ? "Đang mở..."
                                    : "Mở bản này"}
                                </button>
                              )}
                            </div>
                          </td>
                          <td>
                            <LifecycleBadge status={entry.status} />
                          </td>
                          <td className="mono">{formatVnDate(entry.effective_from)}</td>
                          <td className="mono">
                            {entry.effective_to ? formatVnDate(entry.effective_to) : "—"}
                          </td>
                          <td className="mono">{formatVnDateTime(entry.recorded_at)}</td>
                          <td>{entry.supersedes ? <code>{entry.supersedes}</code> : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

export default function EvidenceViewerPage() {
  return (
    <Suspense fallback={<SkeletonCard lines={4} label="Đang tải kho nguồn chính sách" />}>
      <EvidenceViewerContent />
    </Suspense>
  );
}
