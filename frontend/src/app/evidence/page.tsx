"use client";

/**
 * Evidence Viewer (/evidence) — Master-Detail kho nguồn chính sách (T020, US3).
 * Supports 6-dim scope_filter, Vietnamese query diagnostics, 7-state lifecycle filters,
 * deterministic CriticalFieldsTab, ThresholdCheckPopover, and shared INV-06 useStaleRevalidation.
 */

import { motion, useReducedMotion } from "motion/react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Blockquote } from "@astryxdesign/core/Blockquote";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { ClickableCard } from "@astryxdesign/core/ClickableCard";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Popover } from "@astryxdesign/core/Popover";
import { ScrollableArea } from "@astryxdesign/core/ScrollableArea";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import {
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@astryxdesign/core/Table";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { CriticalFieldsTab } from "../../components/evidence/CriticalFieldsTab";
import {
  ThresholdCheckPopover,
  type ThresholdPreset,
} from "../../components/evidence/ThresholdCheckPopover";
import { CopyIcon, SearchIcon, XIcon } from "../../components/icons";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge, type StatusBadgeVariant } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { useActiveViewGuard, type ActiveViewGuardContext } from "../../hooks/useActiveViewGuard";
import { PrecisionFade, SPRING_SNAPPY } from "../../lib/motion";
import {
  ApiError,
  formatApiError,
  getDocumentLineage,
  getPassageById,
  getSelectionScopeOptions,
  getSnapshotAge,
  getStoredUserProfile,
  searchPassages,
  subscribeAuthChange,
  type UserProfile,
} from "../../lib/api";
import {
  formatScopeValueVi,
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  mapLifecycleToBadgeVariant,
  normalizeVi,
  POLICY_FAMILY_LABEL,
  SCOPE_DIMENSION_LABELS_VI,
  toIsoDateString,
} from "../../lib/format";
import type {
  AuthorityTier,
  CriticalFieldItem,
  DocumentLineageResponse,
  DocumentLineageVersion,
  PassageSummary,
  PolicyLifecycleStatus,
  RetrievalSearchResponse,
  ScopeDimensionOptions,
  SnapshotAgeResponse,
} from "../../types/answer";

type LifecycleFilterKey =
  | "all"
  | "draft"
  | "owner_reviewed"
  | "approved"
  | "scheduled"
  | "effective"
  | "superseded"
  | "withdrawn"
  | "quarantined";

type DetailTabKey = "content" | "critical_fields";

interface LifecycleFilterChip {
  key: LifecycleFilterKey;
  label: string;
  statuses?: PolicyLifecycleStatus[];
  variant?: StatusBadgeVariant;
  privilegedOnly?: boolean;
}

interface SearchDiagnostics {
  normalized_query: string;
  expanded_terms: string[];
  preserved_negations: string[];
  total_candidates_filtered: number;
}

const PRIVILEGED_ROLES = new Set(["administrator", "policy_owner", "steward"]);

const LIFECYCLE_FILTER_CHIPS: LifecycleFilterChip[] = [
  { key: "all", label: "Tất cả" },
  {
    key: "effective",
    label: "Đang hiệu lực",
    statuses: ["effective"],
    variant: "effective",
  },
  {
    key: "superseded",
    label: "Đã thay thế",
    statuses: ["superseded"],
    variant: "superseded",
  },
  {
    key: "draft",
    label: "Bản nháp",
    statuses: ["draft"],
    variant: "draft",
    privilegedOnly: true,
  },
  {
    key: "owner_reviewed",
    label: "Đã rà soát",
    statuses: ["owner_reviewed"],
    variant: "owner_reviewed",
    privilegedOnly: true,
  },
  {
    key: "approved",
    label: "Đã phê duyệt",
    statuses: ["approved"],
    variant: "approved",
    privilegedOnly: true,
  },
  {
    key: "scheduled",
    label: "Chờ hiệu lực",
    statuses: ["scheduled"],
    variant: "scheduled",
    privilegedOnly: true,
  },
  {
    key: "withdrawn",
    label: "Đã thu hồi",
    statuses: ["withdrawn"],
    variant: "withdrawn",
    privilegedOnly: true,
  },
  {
    key: "quarantined",
    label: "Cách ly",
    statuses: ["quarantined"],
    variant: "conflict",
    privilegedOnly: true,
  },
];

const VALID_FILTER_KEYS = new Set<LifecycleFilterKey>(LIFECYCLE_FILTER_CHIPS.map((c) => c.key));

function parseFilterKeyFromUrl(raw: string | null): LifecycleFilterKey {
  if (!raw) return "all";
  if (raw === "review_approved") return "owner_reviewed";
  return VALID_FILTER_KEYS.has(raw as LifecycleFilterKey) ? (raw as LifecycleFilterKey) : "all";
}

function chipColors(variant?: StatusBadgeVariant) {
  if (!variant) {
    return {
      bg: "var(--ckpa-accent-soft)",
      fg: "var(--ckpa-accent-text)",
      border: "var(--ckpa-accent-border)",
      dot: "var(--ckpa-accent)",
    };
  }
  const tokenKey = variant === "owner_reviewed" ? "owner-reviewed" : variant;
  return {
    bg: `var(--ckpa-status-${tokenKey}-bg)`,
    fg: `var(--ckpa-status-${tokenKey}-fg)`,
    border: `var(--ckpa-status-${tokenKey}-border)`,
    dot: `var(--ckpa-status-${tokenKey}-fg)`,
  };
}

const AUTHORITY_TIER_LABELS: Record<AuthorityTier, string> = {
  policy: "Chính sách",
  sop: "Quy trình chuẩn",
  manufacturer_terms: "Quy định nhà sản xuất",
  customer_contract: "Hợp đồng khách hàng",
  staff_note: "Ghi chú nội bộ",
};

function LifecycleBadge({ status }: { status: PolicyLifecycleStatus }) {
  const meta = LIFECYCLE_STATUS_META[status] ?? {
    label: status,
    shortLabel: status,
    tone: "neutral" as const,
  };
  const variant = mapLifecycleToBadgeVariant(status);
  return <StatusBadge variant={variant} tone={meta.tone} label={meta.label} />;
}

function mapStatusToFilterKey(status: PolicyLifecycleStatus): LifecycleFilterKey {
  if (status === "effective") return "effective";
  if (status === "scheduled") return "scheduled";
  if (status === "superseded") return "superseded";
  if (status === "withdrawn") return "withdrawn";
  if (status === "draft") return "draft";
  if (status === "owner_reviewed") return "owner_reviewed";
  if (status === "approved") return "approved";
  if (status === "quarantined") return "quarantined";
  return "all";
}

function serializeScopeFilter(values: Record<string, string>): string | undefined {
  const entries = Object.entries(values)
    .filter(([, val]) => Boolean(val && val !== "all"))
    .map(([key, val]) => `${key}:${val}`);
  return entries.length > 0 ? entries.join(";") : undefined;
}

function EvidenceViewerContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const prefersReducedMotion = useReducedMotion();

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authLoaded, setAuthLoaded] = useState(false);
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
  const [detailTab, setDetailTab] = useState<DetailTabKey>("content");
  const [copied, setCopied] = useState(false);
  const [retryPassageTick, setRetryPassageTick] = useState(0);

  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") ?? "");
  const [statusFilter, setStatusFilter] = useState<LifecycleFilterKey>(() =>
    parseFilterKeyFromUrl(searchParams.get("status"))
  );
  const [governingDate, setGoverningDate] = useState("");
  const [scopeDimensions, setScopeDimensions] = useState<ScopeDimensionOptions[]>([]);
  const [scopeValues, setScopeValues] = useState<Record<string, string>>({});
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<PassageSummary[]>([]);
  const [searchDiagnostics, setSearchDiagnostics] = useState<SearchDiagnostics | null>(null);
  const [hasSearched, setHasSearched] = useState(false);

  const [thresholdOpen, setThresholdOpen] = useState(false);
  const [thresholdPreset, setThresholdPreset] = useState<ThresholdPreset | null>(null);

  const searchRequestSeqRef = useRef(0);
  const selectedSummaryRef = useRef<PassageSummary | null>(null);
  const passageRef = useRef<PassageSummary | null>(null);
  const dateWrapRef = useRef<HTMLDivElement | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastUrlSearchKeyRef = useRef<string | null>(null);
  const lastSearchContextRef = useRef<{
    query: string;
    filterKey: LifecycleFilterKey;
    governingDate?: string;
    scopeFilter?: string;
  } | null>(null);
  passageRef.current = passage;

  const updateEvidenceUrl = useCallback(
    (patch: Record<string, string | null>) => {
      const params = new URLSearchParams(searchParams.toString());
      for (const [key, val] of Object.entries(patch)) {
        if (val == null || val === "") {
          params.delete(key);
        } else {
          params.set(key, val);
        }
      }
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams]
  );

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
      setAuthLoaded(true);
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

  const activeScopeEntries = useMemo(
    () => Object.entries(scopeValues).filter(([, val]) => Boolean(val && val !== "all")),
    [scopeValues]
  );

  useEffect(() => {
    if (!authLoaded) return;
    if (!isPrivileged) {
      const currentChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === statusFilter);
      if (currentChip?.privilegedOnly) {
        setStatusFilter("all");
        updateEvidenceUrl({ status: null });
      }
    }
  }, [authLoaded, isPrivileged, statusFilter, updateEvidenceUrl]);

  // Enforce >= 28x28px desktop / >= 44x44px mobile & coarse pointer targets on DateInput buttons.
  useEffect(() => {
    const container = dateWrapRef.current;
    if (!container || typeof window === "undefined") return;
    const mq = window.matchMedia("(max-width: 639px), (pointer: coarse)");
    const applyTargets = () => {
      const size = mq.matches ? "44px" : "28px";
      const buttons = container.querySelectorAll("button");
      buttons.forEach((btn) => {
        btn.classList.add("ckpa-touch-target");
        btn.style.minWidth = size;
        btn.style.minHeight = size;
        btn.style.padding = "4px";
        btn.style.display = "inline-flex";
        btn.style.alignItems = "center";
        btn.style.justifyContent = "center";
      });
    };
    applyTargets();
    mq.addEventListener("change", applyTargets);
    return () => {
      mq.removeEventListener("change", applyTargets);
    };
  }, [statusFilter, governingDate]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    setPassageId(searchParams.get("passage_id"));
    setAllowHistorical(searchParams.get("allow_historical") === "true");
  }, [searchParams]);

  useEffect(() => {
    let cancelled = false;
    void getSnapshotAge()
      .then((snap) => {
        if (!cancelled) setSnapshotAge(snap);
      })
      .catch(() => null);
    void getSelectionScopeOptions()
      .then((res) => {
        if (!cancelled) setScopeDimensions(res.dimensions ?? []);
      })
      .catch(() => null);
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!passageId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setWithdrawnFailClosed(false);
    setTerminalLoadError(false);
    setDetailTab("content");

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
          setPassage({ ...p, content: "", status: "withdrawn", is_tombstoned: true });
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
        } else {
          setPassage(p);
          setWithdrawnFailClosed(false);
        }
        if (snap) setSnapshotAge(snap);
        const lin = await getDocumentLineage(p.document_id).catch(() => null);
        if (!cancelled) setLineage(lin);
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
  }, [passageId, allowHistorical, redactPassageInSearchResults, retryPassageTick]);

  // INV-06 active-view revalidation for open passage (shared hook).
  const refreshPassage = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      if (!passageId) return;
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (isCancelled()) return;
        if (latest.status === "withdrawn" || latest.is_tombstoned) {
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(latest.passage_id, latest.document_version_id);
          setPassage({ ...latest, content: "", status: "withdrawn", is_tombstoned: true });
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          setError(null);
          return;
        }
        setPassage(latest);
        setWithdrawnFailClosed(false);
        setError(null);
      } catch (err) {
        if (isCancelled()) return;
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
            setPassage({ ...fallback, content: "", status: "withdrawn", is_tombstoned: true });
            setError(null);
            void getDocumentLineage(fallback.document_id)
              .then((lin) => {
                if (!isCancelled()) setLineage(lin);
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
    },
    [passageId, allowHistorical, redactPassageInSearchResults]
  );

  useActiveViewGuard({
    enabled: Boolean(passageId && !withdrawnFailClosed && !terminalLoadError),
    onRevalidate: refreshPassage,
    resetKey: `${passageId ?? ""}:${String(allowHistorical)}`,
  });

  const applySearchResponse = useCallback(
    (res: RetrievalSearchResponse) => {
      setSearchResults(sanitizeSearchResults(res.passages));
      setSearchDiagnostics({
        normalized_query: res.normalized_query,
        expanded_terms: res.expanded_terms ?? [],
        preserved_negations: res.preserved_negations ?? [],
        total_candidates_filtered: res.total_candidates_filtered ?? 0,
      });
    },
    [sanitizeSearchResults]
  );

  const runSearch = useCallback(
    async (
      rawQuery: string,
      filterKey: LifecycleFilterKey,
      dateOverride?: string,
      scopeOverride?: Record<string, string>
    ) => {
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
      const effectiveScope = serializeScopeFilter(scopeOverride ?? scopeValues);

      const reqId = ++searchRequestSeqRef.current;
      setSearching(true);
      setError(null);
      setHasSearched(true);

      try {
        const res = await searchPassages(trimmed, {
          topK: 8,
          statuses: effectiveKey === "all" ? undefined : effectiveChip?.statuses,
          governingDate: effectiveDate,
          scopeFilter: effectiveScope,
          allowHistorical: effectiveKey === "all" || effectiveKey === "superseded",
          allowFuturePreview:
            isPrivileged && (effectiveKey === "all" || effectiveKey === "scheduled"),
        });
        if (reqId === searchRequestSeqRef.current) {
          lastSearchContextRef.current = {
            query: trimmed,
            filterKey: effectiveKey,
            governingDate: effectiveDate,
            scopeFilter: effectiveScope,
          };
          applySearchResponse(res);
        }
      } catch (err) {
        if (reqId === searchRequestSeqRef.current) {
          lastSearchContextRef.current = null;
          setSearchResults([]);
          setSearchDiagnostics(null);
          const msg = formatApiError(err, "Không thể tìm kiếm trích đoạn tài liệu.");
          setError(msg);
          showToast({ tone: "error", message: msg });
        }
      } finally {
        if (reqId === searchRequestSeqRef.current) setSearching(false);
      }
    },
    [applySearchResponse, governingDate, isPrivileged, scopeValues, showToast]
  );

  const hasVisibleActiveSearchResults = useMemo(
    () =>
      searchResults.some(
        (item) =>
          item.status !== "withdrawn" && item.status !== "quarantined" && !item.is_tombstoned
      ),
    [searchResults]
  );

  // INV-06 active-view revalidation for visible search results (shared hook).
  const revalidateSearchResults = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      const searchCtx = lastSearchContextRef.current;
      if (!searchCtx) return;
      const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === searchCtx.filterKey);
      const effectiveKey: LifecycleFilterKey =
        !isPrivileged && chip?.privilegedOnly ? "all" : searchCtx.filterKey;
      const effectiveChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === effectiveKey);
      try {
        const res = await searchPassages(searchCtx.query, {
          topK: 8,
          statuses: effectiveKey === "all" ? undefined : effectiveChip?.statuses,
          governingDate: searchCtx.governingDate,
          scopeFilter: searchCtx.scopeFilter,
          allowHistorical: effectiveKey === "all" || effectiveKey === "superseded",
          allowFuturePreview:
            isPrivileged && (effectiveKey === "all" || effectiveKey === "scheduled"),
        });
        if (!isCancelled()) applySearchResponse(res);
      } catch {
        if (!isCancelled()) setSearchResults([]);
      }
    },
    [isPrivileged, applySearchResponse]
  );

  useActiveViewGuard({
    enabled: Boolean(hasVisibleActiveSearchResults && lastSearchContextRef.current),
    onRevalidate: revalidateSearchResults,
  });

  const runSearchRef = useRef(runSearch);
  runSearchRef.current = runSearch;

  // Sync ?q= and ?status= from URL on initial mount & browser Back/Forward navigation.
  useEffect(() => {
    if (!authLoaded) return;
    const urlQ = (searchParams.get("q") ?? "").trim();
    const rawStatus = parseFilterKeyFromUrl(searchParams.get("status"));
    const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === rawStatus);
    const effectiveStatus: LifecycleFilterKey =
      !isPrivileged && chip?.privilegedOnly ? "all" : rawStatus;

    setStatusFilter(effectiveStatus);
    if (searchParams.has("q")) {
      setSearchQuery(searchParams.get("q") ?? "");
    }

    if (!urlQ) {
      lastUrlSearchKeyRef.current = null;
      return;
    }

    const urlKey = `${urlQ}|${effectiveStatus}`;
    if (lastUrlSearchKeyRef.current === urlKey) return;
    lastUrlSearchKeyRef.current = urlKey;
    void runSearchRef.current(urlQ, effectiveStatus);
  }, [authLoaded, isPrivileged, searchParams]);

  function handleSearch(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    const trimmed = searchQuery.trim();
    if (!trimmed) return;
    const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === statusFilter);
    const effectiveStatus: LifecycleFilterKey =
      !isPrivileged && chip?.privilegedOnly ? "all" : statusFilter;
    lastUrlSearchKeyRef.current = `${trimmed}|${effectiveStatus}`;
    updateEvidenceUrl({
      q: trimmed,
      status: effectiveStatus === "all" ? null : effectiveStatus,
    });
    void runSearch(trimmed, effectiveStatus);
  }

  function handleFilterSelect(nextKey: LifecycleFilterKey) {
    setStatusFilter(nextKey);
    const trimmed = searchQuery.trim();
    lastUrlSearchKeyRef.current = trimmed ? `${trimmed}|${nextKey}` : null;
    updateEvidenceUrl({
      status: nextKey === "all" ? null : nextKey,
    });
    if (trimmed) void runSearch(trimmed, nextKey);
  }

  function handleScopeChange(dimKey: string, val: string) {
    const next = { ...scopeValues, [dimKey]: val };
    if (!val || val === "all") delete next[dimKey];
    setScopeValues(next);
    if (searchQuery.trim()) void runSearch(searchQuery, statusFilter, undefined, next);
  }

  const handleSelectPassage = useCallback(
    (selected: PassageSummary) => {
      const needsHistorical = selected.status === "superseded";
      selectedSummaryRef.current = selected;
      setPassageId(selected.passage_id);
      setAllowHistorical(needsHistorical);
      setError(null);
      updateEvidenceUrl({
        passage_id: selected.passage_id,
        allow_historical: needsHistorical ? "true" : null,
      });
    },
    [updateEvidenceUrl]
  );

  function handleClosePassageDetail() {
    selectedSummaryRef.current = null;
    setPassageId(null);
    setAllowHistorical(false);
    setPassage(null);
    setWithdrawnFailClosed(false);
    setLineage(null);
    setError(null);
    updateEvidenceUrl({
      passage_id: null,
      allow_historical: null,
    });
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
        res.passages.find((item) => item.document_version_id === targetVersion.document_version_id) ??
        res.passages.find(
          (item) => item.document_id === passage.document_id && item.status === targetVersion.status
        );
      if (matched) {
        handleSelectPassage(matched);
        showToast({ tone: "success", message: `Đã mở phiên bản ${targetVersion.document_version_id}.` });
      } else {
        setSearchQuery(queryTitle);
        setStatusFilter(mapStatusToFilterKey(targetVersion.status));
        setHasSearched(true);
        applySearchResponse(res);
        showToast({
          tone: "info",
          message: `Chưa tìm thấy trích đoạn trực tiếp cho ${targetVersion.document_version_id}. Kiểm tra kết quả tìm kiếm bên trái.`,
        });
      }
    } catch (err) {
      showToast({ tone: "error", message: formatApiError(err, "Không thể chuyển sang phiên bản đã chọn.") });
    } finally {
      setJumpingVersionId(null);
    }
  }

  async function handleCopyPassage() {
    if (!passage || withdrawnFailClosed || passage.status === "withdrawn" || passage.is_tombstoned) {
      return;
    }
    const text = `[${normalizeVi(passage.title)} · ${normalizeVi(passage.clause_ref)}, tr. ${passage.page_number}]\n${normalizeVi(passage.content)}`;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      showToast({ tone: "success", message: "Đã sao chép nguyên văn trích đoạn." });
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 2000);
    } catch {
      showToast({ tone: "error", message: "Không thể sao chép vào bộ nhớ tạm." });
    }
  }

  function handleTestThresholdFromField(field: CriticalFieldItem) {
    setThresholdPreset({
      fieldName: field.field_name,
      operator: field.operator,
      thresholdValue: field.value,
      unit: field.unit,
      currency: field.currency,
    });
    setThresholdOpen(true);
  }

  const isWithdrawnOrStale = Boolean(
    passage &&
      (passage.status === "withdrawn" || passage.status === "superseded" || passage.is_tombstoned)
  );
  const isPassageWithdrawn = Boolean(
    withdrawnFailClosed || passage?.status === "withdrawn" || passage?.is_tombstoned
  );
  const isUnpublishedState = Boolean(
    passage &&
      (passage.status === "draft" ||
        passage.status === "owner_reviewed" ||
        passage.status === "approved" ||
        passage.status === "scheduled" ||
        passage.status === "quarantined")
  );

  const freshnessLabel =
    snapshotAge?.snapshot_age_hours != null
      ? snapshotAge.is_stale
        ? `Dữ liệu ${snapshotAge.snapshot_age_hours} giờ trước (Cần cập nhật)`
        : `Dữ liệu ${snapshotAge.snapshot_age_hours} giờ trước`
      : "Tự động xác minh 60 giây";

  const scopePopoverContent = (
    <VStack gap={3} data-testid="evidence-scope-popover">
      <HStack justify="between" align="center" gap={2}>
        <Heading level={4}>Lọc phạm vi 6 chiều</Heading>
        {activeScopeEntries.length > 0 && (
          <Button
            label="Xóa tất cả"
            variant="ghost"
            size="sm"
            onClick={() => {
              setScopeValues({});
              if (searchQuery.trim()) void runSearch(searchQuery, statusFilter, undefined, {});
            }}
          />
        )}
      </HStack>
      {scopeDimensions.length === 0 ? (
        <Text type="supporting" color="secondary">
          Đang nạp tùy chọn phạm vi từ kho chính sách...
        </Text>
      ) : (
        <VStack gap={2}>
          {scopeDimensions.map((dim) => {
            // Deduplicate options and exclude "all" because we prepend a single canonical "Tất cả" item.
            const seenValues = new Set<string>(["all"]);
            const dedupedOptions = dim.options
              .filter((opt) => {
                if (!opt.value || seenValues.has(opt.value)) return false;
                seenValues.add(opt.value);
                return true;
              })
              .map((opt) => ({
                value: opt.value,
                label: normalizeVi(opt.label_vi || formatScopeValueVi(opt.value)),
              }));

            return (
              <Selector
                key={dim.key}
                label={normalizeVi(dim.label_vi || SCOPE_DIMENSION_LABELS_VI[dim.key] || dim.key)}
                size="sm"
                width="100%"
                value={scopeValues[dim.key] ?? "all"}
                onChange={(val) => handleScopeChange(dim.key, val)}
                options={[{ value: "all", label: "Tất cả" }, ...dedupedOptions]}
              />
            );
          })}
        </VStack>
      )}
    </VStack>
  );

  return (
    <VStack gap={4}>
      <HStack as="header" justify="between" align="center" wrap="wrap" gap={3}>
        <VStack gap={0.5}>
          <Heading level={1}>Kho nguồn chính sách</Heading>
          <Text as="p" type="supporting" color="secondary">
            Tra cứu nguyên văn điều khoản, phả hệ phiên bản và tham số định lượng xác định.
          </Text>
        </VStack>

        <HStack align="center" wrap="wrap" gap={2}>
          <HStack align="center" gap={2} data-testid="evidence-freshness-chip">
            <StatusDot
              variant={snapshotAge?.is_stale ? "error" : "success"}
              label={freshnessLabel}
              tooltip={
                snapshotAge?.last_successful_import_at
                  ? `Đồng bộ gần nhất: ${formatVnDateTime(snapshotAge.last_successful_import_at)}`
                  : "Xác minh hiệu lực tự động mỗi 60 giây (INV-06)"
              }
            />
            <span className="tabular-nums">
              <Text type="supporting" color={snapshotAge?.is_stale ? "primary" : "secondary"}>
                {freshnessLabel}
              </Text>
            </span>
            <InfoTip
              label="Thông tin kiểm tra hiệu lực 60 giây"
              size="md"
              className="ckpa-touch-target"
              style={{ padding: 4 }}
              content={
                snapshotAge?.last_successful_import_at
                  ? `Quyền xem và hiệu lực tài liệu được tự động kiểm tra lại mỗi 60 giây hoặc khi bạn quay lại cửa sổ này (INV-06). Lần đồng bộ gần nhất: ${formatVnDateTime(snapshotAge.last_successful_import_at)}.`
                  : "Quyền xem và hiệu lực tài liệu được tự động kiểm tra lại mỗi 60 giây hoặc khi bạn quay lại cửa sổ này (INV-06)."
              }
            />
          </HStack>

          <ThresholdCheckPopover
            preset={thresholdPreset}
            isOpen={thresholdOpen}
            onOpenChange={setThresholdOpen}
          />

          <Button label="Quay lại Tra cứu" variant="secondary" size="sm" href="/chat" />
        </HStack>
      </HStack>

      {error && (
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Không thể xác minh tài liệu"
          description={error}
          endContent={
            searchQuery.trim() ||
            (passageId && !withdrawnFailClosed && !terminalLoadError) ? (
              <Button
                label="Thử lại"
                variant="ghost"
                size="sm"
                isDisabled={searching || loading}
                onClick={() => {
                  if (searchQuery.trim()) {
                    void runSearch(searchQuery, statusFilter);
                  } else if (passageId && !withdrawnFailClosed && !terminalLoadError) {
                    setError(null);
                    setRetryPassageTick((tick) => tick + 1);
                  }
                }}
              />
            ) : undefined
          }
        />
      )}

      <Grid columns={{ minWidth: 290, max: 2 }} gap={4} align="start" data-testid="evidence-master-detail">
        {/* MASTER PANE: Search, Scope Filter, Lifecycle Filters, Diagnostics, Result List */}
        <Card padding={4}>
          <VStack gap={3}>
            <HStack as="form" onSubmit={handleSearch} gap={2} wrap="wrap" align="end">
              <TextInput
                type="search"
                label="Từ khóa tìm trích đoạn"
                isLabelHidden
                placeholder="Tìm điều khoản, chính sách..."
                value={searchQuery}
                onChange={(val) => setSearchQuery(val)}
                containerStyle={{ flex: "1 1 180px" }}
                hasClear
              />
              <Popover
                label="Bộ lọc phạm vi 6 chiều"
                placement="below"
                alignment="end"
                width={320}
                padding={4}
                content={scopePopoverContent}
              >
                <IconButton
                  label="Lọc phạm vi 6 chiều"
                  tooltip={
                    activeScopeEntries.length > 0
                      ? `Đang lọc ${activeScopeEntries.length} chiều phạm vi`
                      : "Lọc phạm vi 6 chiều (scope_filter)"
                  }
                  icon={<Icon icon="funnel" />}
                  variant={activeScopeEntries.length > 0 ? "primary" : "secondary"}
                  size="md"
                  data-testid="evidence-scope-trigger"
                />
              </Popover>
              <Button
                type="submit"
                label={searching ? "Đang tìm..." : "Tìm trích đoạn"}
                variant="primary"
                icon={<Icon icon={SearchIcon} size="sm" />}
                isLoading={searching}
                isDisabled={searching || !searchQuery.trim()}
              />
            </HStack>

            {activeScopeEntries.length > 0 && (
              <HStack gap={2} wrap="wrap" align="center" data-testid="evidence-active-scope-chips">
                {activeScopeEntries.map(([key, val]) => (
                  <Token
                    key={key}
                    size="sm"
                    color="blue"
                    label={`${SCOPE_DIMENSION_LABELS_VI[key] ?? key}: ${formatScopeValueVi(val)}`}
                    onRemove={() => handleScopeChange(key, "all")}
                  />
                ))}
              </HStack>
            )}

            <VStack gap={2}>
              <HStack
                data-testid="evidence-status-filters"
                role="group"
                aria-label="Lọc theo trạng thái vòng đời tài liệu"
                wrap="wrap"
                gap={2}
                align="center"
              >
                {visibleFilterChips.map((chip) => {
                  const isActive = statusFilter === chip.key;
                  const palette = chipColors(chip.variant);
                  return (
                    <button
                      key={chip.key}
                      type="button"
                      aria-pressed={isActive}
                      onClick={() => handleFilterSelect(chip.key)}
                      style={{
                        position: "relative",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 6,
                        minHeight: 32,
                        padding: "5px 11px",
                        borderRadius: 999,
                        border: `1px solid ${isActive ? palette.border : "var(--ckpa-border-hairline)"}`,
                        backgroundColor: "transparent",
                        color: isActive ? palette.fg : "var(--ckpa-text-secondary)",
                        fontFamily: "var(--ckpa-font-sans)",
                        fontSize: 12,
                        fontWeight: isActive ? 600 : 500,
                        lineHeight: "16px",
                        cursor: "pointer",
                        whiteSpace: "nowrap",
                        transition:
                          "color 200ms cubic-bezier(0.22, 1, 0.36, 1), border-color 200ms cubic-bezier(0.22, 1, 0.36, 1)",
                      }}
                    >
                      {isActive && (
                        <motion.span
                          layoutId="evidence-lifecycle-active-pill"
                          aria-hidden="true"
                          transition={
                            prefersReducedMotion
                              ? { duration: 0.01 }
                              : SPRING_SNAPPY
                          }
                          style={{
                            position: "absolute",
                            inset: 0,
                            borderRadius: 999,
                            backgroundColor: palette.bg,
                            zIndex: 0,
                          }}
                        />
                      )}
                      {chip.variant && (
                        <span
                          aria-hidden="true"
                          style={{
                            position: "relative",
                            zIndex: 1,
                            width: 7,
                            height: 7,
                            borderRadius: "50%",
                            backgroundColor: palette.dot,
                            flexShrink: 0,
                            opacity: isActive ? 1 : 0.72,
                          }}
                        />
                      )}
                      <span style={{ position: "relative", zIndex: 1 }}>{chip.label}</span>
                    </button>
                  );
                })}
              </HStack>

              {(statusFilter === "superseded" || statusFilter === "all") && (
                <HStack
                  data-testid="evidence-historical-date-row"
                  align="end"
                  wrap="wrap"
                  gap={2}
                >
                  <div ref={dateWrapRef} data-testid="evidence-historical-date-wrap">
                    <DateInput
                      label="Ngày tra cứu lịch sử"
                      size="md"
                      value={toIsoDateString(governingDate)}
                      onChange={(val) => setGoverningDate(val ?? "")}
                      format="system_date"
                      placeholder="YYYY-MM-DD"
                      hasClear
                      data-testid="evidence-historical-date"
                    />
                  </div>
                  {governingDate && (
                    <Button
                      label="Xóa ngày"
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setGoverningDate("");
                        if (searchQuery.trim()) void runSearch(searchQuery, statusFilter, "");
                      }}
                    />
                  )}
                </HStack>
              )}
            </VStack>

            {searchDiagnostics && (
              <Collapsible
                defaultIsOpen={false}
                data-testid="evidence-query-diagnostics"
                trigger={
                  <HStack gap={2} align="center" wrap="wrap">
                    <Text type="supporting" weight="semibold">
                      Phân tích truy vấn tiếng Việt
                    </Text>
                    {searchDiagnostics.preserved_negations.length > 0 && (
                      <Token
                        size="sm"
                        color="red"
                        label={`${searchDiagnostics.preserved_negations.length} phủ định`}
                      />
                    )}
                    {searchDiagnostics.expanded_terms.length > 0 && (
                      <Token
                        size="sm"
                        color="teal"
                        label={`+${searchDiagnostics.expanded_terms.length} từ mở rộng`}
                      />
                    )}
                  </HStack>
                }
              >
                <VStack gap={2} paddingBlockStart={2}>
                  <HStack gap={2} wrap="wrap" align="center">
                    <Text type="supporting" color="secondary">
                      Chuẩn hóa:
                    </Text>
                    <Code>{normalizeVi(searchDiagnostics.normalized_query)}</Code>
                  </HStack>
                  {searchDiagnostics.expanded_terms.length > 0 && (
                    <HStack gap={2} wrap="wrap" align="center">
                      <Text type="supporting" color="secondary">
                        Từ mở rộng:
                      </Text>
                      {searchDiagnostics.expanded_terms.map((term) => (
                        <Token key={term} size="sm" label={normalizeVi(term)} />
                      ))}
                    </HStack>
                  )}
                  {searchDiagnostics.preserved_negations.length > 0 && (
                    <HStack gap={2} wrap="wrap" align="center">
                      <Text type="supporting" color="secondary">
                        Phủ định giữ nguyên:
                      </Text>
                      {searchDiagnostics.preserved_negations.map((neg) => (
                        <Token key={neg} size="sm" color="red" label={normalizeVi(neg)} />
                      ))}
                    </HStack>
                  )}
                  <span className="tabular-nums">
                    <Text type="supporting" color="secondary">
                      Ứng viên qua bộ lọc: {searchDiagnostics.total_candidates_filtered}
                    </Text>
                  </span>
                </VStack>
              </Collapsible>
            )}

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
                  statusFilter !== "all" || activeScopeEntries.length > 0
                    ? "Thử mở rộng bộ lọc trạng thái hoặc xóa bớt chiều phạm vi."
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
                    setSearchDiagnostics(null);
                    lastUrlSearchKeyRef.current = null;
                    updateEvidenceUrl({ q: null });
                  }
                }}
              />
            )}

            {!searching && searchResults.length > 0 && (
              <VStack gap={2}>
                <Text type="supporting" color="secondary">
                  Tìm thấy {searchResults.length} trích đoạn phù hợp
                </Text>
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
                        <VStack gap={2}>
                          <HStack justify="between" align="center" wrap="wrap" gap={2}>
                            <Text weight="semibold">{normalizeVi(item.title)}</Text>
                            <HStack align="center" gap={2}>
                              {isSelected && <Token label="Đang xem" size="sm" color="blue" />}
                              <LifecycleBadge status={item.status} />
                            </HStack>
                          </HStack>
                          <span className="ckpa-mono tabular-nums" style={{ fontSize: 12 }}>
                            <Text type="supporting" color="secondary">
                              {normalizeVi(item.clause_ref)} · tr. {item.page_number} ·{" "}
                              {formatVnDate(item.effective_from)}
                              {item.effective_to ? ` → ${formatVnDate(item.effective_to)}` : ""}
                            </Text>
                          </span>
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

        {/* DETAIL PANE: Verbatim Passage, Metadata, Version Lineage, Critical Fields */}
        <VStack gap={4}>
          {!passageId && !loading && (
            <Card padding={6}>
              <VStack gap={3}>
                <Heading level={2}>Chi tiết trích đoạn</Heading>
                <EmptyState
                  icon="document"
                  title="Chưa chọn trích đoạn tài liệu"
                  description="Tìm kiếm và chọn một trích đoạn bên trái để xem nguyên văn, phả hệ phiên bản và bảng trường trọng yếu."
                />
              </VStack>
            </Card>
          )}

          {passageId && loading && (
            <VStack gap={3}>
              <SkeletonCard lines={4} label="Đang tải nội dung trích đoạn" />
              <SkeletonCard lines={4} label="Đang tải thông tin tài liệu nguồn" />
            </VStack>
          )}

          {passage && !loading && (
            <PrecisionFade key={passage.passage_id} y={8} duration={0.28}>
              <VStack gap={3}>
              {isWithdrawnOrStale && (
                <Card variant="red" padding={4} role="alert" data-testid="evidence-withdrawn-banner">
                  <HStack justify="between" align="center" wrap="wrap" gap={3}>
                    <HStack align="start" gap={2}>
                      <Icon icon="warning" color="error" size="md" />
                      <VStack gap={1}>
                        <Heading level={3}>
                          {isPassageWithdrawn
                            ? "Tài liệu này đã bị thu hồi"
                            : "Phiên bản này đã được thay thế"}
                        </Heading>
                        <Text as="p" type="supporting">
                          Không dùng nội dung này cho giao dịch hiện tại.
                          {activeSupersedingVersion
                            ? ` Phiên bản mới hơn: ${activeSupersedingVersion.document_version_id}.`
                            : ""}
                        </Text>
                      </VStack>
                    </HStack>
                    {activeSupersedingVersion && (
                      <Button
                        label={
                          jumpingVersionId === activeSupersedingVersion.document_version_id
                            ? "Đang mở..."
                            : `Mở ${activeSupersedingVersion.document_version_id}`
                        }
                        variant="destructive"
                        size="sm"
                        isLoading={jumpingVersionId === activeSupersedingVersion.document_version_id}
                        onClick={() => void handleJumpToVersion(activeSupersedingVersion)}
                      />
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
                      ? `Hiệu lực từ ${formatVnDate(passage.effective_from)}. Chưa áp dụng cho giao dịch hôm nay.`
                      : "Chỉ dùng để rà soát quản trị (bản nháp, chờ duyệt hoặc cách ly)."
                  }
                />
              )}

              <Card padding={4}>
                <VStack gap={3}>
                  <HStack justify="between" align="start" wrap="wrap" gap={2}>
                    <VStack gap={0.5}>
                      <Heading level={2}>{normalizeVi(passage.title)}</Heading>
                      <span className="ckpa-mono tabular-nums" style={{ fontSize: 12 }}>
                        <Text type="supporting" color="secondary">
                          {normalizeVi(passage.clause_ref)} · tr. {passage.page_number} ·{" "}
                          {passage.document_version_id}
                        </Text>
                      </span>
                    </VStack>
                    <HStack align="center" gap={2}>
                      <LifecycleBadge status={passage.status} />
                      <IconButton
                        label="Sao chép nguyên văn trích đoạn"
                        tooltip={copied ? "Đã sao chép" : "Sao chép nguyên văn"}
                        icon={<Icon icon={copied ? "checkDouble" : CopyIcon} />}
                        variant="ghost"
                        size="sm"
                        isDisabled={isPassageWithdrawn}
                        onClick={() => void handleCopyPassage()}
                      />
                      <IconButton
                        label="Đóng chi tiết"
                        tooltip="Đóng chi tiết trích đoạn"
                        icon={<Icon icon={XIcon} />}
                        variant="ghost"
                        size="sm"
                        onClick={handleClosePassageDetail}
                      />
                    </HStack>
                  </HStack>

                  <TabList
                    value={detailTab}
                    onChange={(val) => setDetailTab(val as DetailTabKey)}
                    hasDivider
                    size="sm"
                  >
                    <Tab value="content" label="Nội dung & Phả hệ" />
                    <Tab value="critical_fields" label="Trường trọng yếu" />
                  </TabList>

                  {detailTab === "content" ? (
                    <VStack gap={4}>
                      {isPassageWithdrawn ? (
                        <Banner
                          status="error"
                          collapsible={false}
                          title="Nội dung đã bị chặn (fail-closed)"
                          description="Nội dung nguyên văn không được hiển thị do phiên bản tài liệu này đã bị thu hồi."
                        />
                      ) : (
                        <div
                          style={{
                            borderInlineStart: `3px solid ${
                              isWithdrawnOrStale
                                ? "var(--ckpa-status-withdrawn-fg)"
                                : isUnpublishedState
                                  ? "var(--ckpa-status-scheduled-fg)"
                                  : "var(--ckpa-accent)"
                            }`,
                            backgroundColor: "var(--ckpa-surface-subtle)",
                            borderRadius: "0 10px 10px 0",
                            padding: "14px 16px",
                          }}
                        >
                          <VStack gap={2}>
                            <HStack justify="between" align="center" wrap="wrap" gap={2}>
                              <span
                                className="ckpa-mono tabular-nums"
                                style={{
                                  fontSize: 12,
                                  lineHeight: "18px",
                                  fontWeight: 600,
                                  color: "var(--ckpa-text-secondary)",
                                  letterSpacing: "0.02em",
                                }}
                              >
                                NGUYÊN VĂN · {normalizeVi(passage.clause_ref)} · tr. {passage.page_number} · {passage.document_version_id}
                              </span>
                            </HStack>
                            <Blockquote>
                              <Text as="p" style={{ whiteSpace: "pre-wrap", lineHeight: 1.65 }}>
                                {normalizeVi(passage.content)}
                              </Text>
                            </Blockquote>
                          </VStack>
                        </div>
                      )}

                      <MetadataList columns={2}>
                        <MetadataListItem label="Mã trích đoạn">
                          <Code>{passage.passage_id}</Code>
                        </MetadataListItem>
                        <MetadataListItem label="Tài liệu / Phiên bản">
                          <Code>
                            {passage.document_id} · {passage.document_version_id}
                          </Code>
                        </MetadataListItem>
                        <MetadataListItem label="Hiệu lực">
                          <span className="ckpa-mono tabular-nums" style={{ fontSize: 13 }}>
                            <Text>
                              {formatVnDate(passage.effective_from)} →{" "}
                              {passage.effective_to
                                ? formatVnDate(passage.effective_to)
                                : "Không giới hạn"}
                            </Text>
                          </span>
                        </MetadataListItem>
                        <MetadataListItem label="Đối tượng & Phụ lục">
                          <Text>
                            {passage.audience.join(", ") || "—"} ·{" "}
                            {passage.has_essential_attachments ? "Đủ phụ lục" : "Thiếu phụ lục"}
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
                              {AUTHORITY_TIER_LABELS[lineage.authority_tier] ?? lineage.authority_tier}{" "}
                              ({POLICY_FAMILY_LABEL[lineage.policy_family] ?? lineage.policy_family})
                            </Text>
                          </MetadataListItem>
                        )}
                      </MetadataList>

                      {lineage && lineage.versions.length > 0 && (
                        <VStack id="lineage-table" gap={2}>
                          <Heading level={3}>Lịch sử phiên bản</Heading>
                          <ScrollableArea axis="inline" label="Lịch sử phiên bản tài liệu">
                            <Table density="compact" dividers="rows" hasHover>
                              <TableHeader>
                                <TableRow>
                                  <TableHeaderCell>Phiên bản</TableHeaderCell>
                                  <TableHeaderCell>Trạng thái</TableHeaderCell>
                                  <TableHeaderCell>Hiệu lực</TableHeaderCell>
                                  <TableHeaderCell>Thay thế cho</TableHeaderCell>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {lineage.versions.map((entry) => {
                                  const isCurrent =
                                    entry.document_version_id === passage.document_version_id;
                                  const isRecommended =
                                    isWithdrawnOrStale &&
                                    activeSupersedingVersion?.document_version_id ===
                                      entry.document_version_id;
                                  return (
                                    <TableRow key={entry.document_version_id}>
                                      <TableCell>
                                        <HStack align="center" wrap="wrap" gap={2}>
                                          <Code>{entry.document_version_id}</Code>
                                          {isCurrent && <Token label="đang xem" size="sm" color="green" />}
                                          {isRecommended && (
                                            <Button
                                              label="Mở bản này"
                                              variant="secondary"
                                              size="sm"
                                              isLoading={jumpingVersionId === entry.document_version_id}
                                              onClick={() => void handleJumpToVersion(entry)}
                                            />
                                          )}
                                        </HStack>
                                      </TableCell>
                                      <TableCell>
                                        <LifecycleBadge status={entry.status} />
                                      </TableCell>
                                      <TableCell>
                                        <Code color="secondary">
                                          {formatVnDate(entry.effective_from)}
                                          {entry.effective_to
                                            ? ` → ${formatVnDate(entry.effective_to)}`
                                            : ""}
                                        </Code>
                                      </TableCell>
                                      <TableCell>
                                        <Code color="secondary">{entry.supersedes ?? "—"}</Code>
                                      </TableCell>
                                    </TableRow>
                                  );
                                })}
                              </TableBody>
                            </Table>
                          </ScrollableArea>
                        </VStack>
                      )}
                    </VStack>
                  ) : (
                    <CriticalFieldsTab
                      defaultPolicyVersionId={passage.document_version_id}
                      allowHistorical={allowHistorical}
                      isWithdrawn={isPassageWithdrawn}
                      onTestThreshold={handleTestThresholdFromField}
                    />
                  )}
                </VStack>
              </Card>
            </VStack>
            </PrecisionFade>
          )}
        </VStack>
      </Grid>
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
