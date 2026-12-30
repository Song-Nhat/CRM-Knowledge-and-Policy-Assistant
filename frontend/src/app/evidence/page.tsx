"use client";

/**
 * Evidence Viewer (/evidence) — Master-Detail policy passage reader, 7-state lifecycle filters,
 * URL-synchronized state, non-blocking document lineage, and resilient INV-06 background polling.
 */

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { ClickableCard } from "@astryxdesign/core/ClickableCard";
import { Code } from "@astryxdesign/core/Code";
import { DateInput } from "@astryxdesign/core/DateInput";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { StackItem } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { EmptyState } from "../../components/ui/EmptyState";
import { SkeletonCard } from "../../components/ui/Skeleton";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { useToast } from "../../components/ui/ToastProvider";
import { useActiveViewGuard, type ActiveViewGuardContext } from "../../hooks/useActiveViewGuard";
import {
  ApiError,
  canManageKnowledgeOps,
  formatApiError,
  getDocumentLineage,
  getPassageById,
  getSnapshotAge,
  searchPassages,
  useAuthSession,
} from "../../lib/api";
import {
  formatVnDate,
  formatVnDateTime,
  LIFECYCLE_STATUS_META,
  normalizeVi,
  toIsoDateString,
} from "../../lib/format";
import type {
  DocumentLineageResponse,
  DocumentLineageVersion,
  PassageSummary,
  PolicyLifecycleStatus,
  SnapshotAgeResponse,
} from "../../types/answer";
import styles from "./evidence.module.css";
import EvidenceLoading from "./loading";

const EvidenceDetailPane = dynamic(
  () => import("./_components/EvidenceDetailPane").then((m) => m.EvidenceDetailPane),
  { ssr: false }
);

function LifecycleBadge({ status }: { status: PolicyLifecycleStatus }) {
  const meta = LIFECYCLE_STATUS_META[status] ?? {
    label: status,
    shortLabel: status,
    tone: "neutral" as const,
  };
  return <StatusBadge tone={meta.tone} label={meta.label} />;
}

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

const TABULAR_NOWRAP_CODE_STYLE = {
  fontVariantNumeric: "tabular-nums",
  whiteSpace: "nowrap",
} as const;

function parseRawLifecycleFilter(raw: string | null): LifecycleFilterKey {
  if (!raw) return "all";
  const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === raw);
  return chip ? chip.key : "all";
}

function parseLifecycleFilterParam(
  raw: string | null,
  isPrivileged: boolean
): LifecycleFilterKey {
  const key = parseRawLifecycleFilter(raw);
  const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === key);
  if (chip?.privilegedOnly && !isPrivileged) return "all";
  return key;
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

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof ApiError && err.isAborted) ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function toWithdrawnPassage(item: PassageSummary): PassageSummary {
  return { ...item, content: "", status: "withdrawn", is_tombstoned: true };
}

function resolveSearchConfig(
  filterKey: LifecycleFilterKey,
  isPrivileged: boolean,
  rawDate?: string
) {
  const chip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === filterKey);
  const effectiveKey: LifecycleFilterKey =
    !isPrivileged && chip?.privilegedOnly ? "all" : filterKey;
  const effectiveChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === effectiveKey);
  const supportsHistoricalDate = effectiveKey === "all" || effectiveKey === "superseded";
  const effectiveDate = supportsHistoricalDate ? (rawDate ?? "").trim() || undefined : undefined;
  return {
    effectiveKey,
    effectiveDate,
    options: {
      topK: 8,
      statuses: effectiveKey === "all" ? undefined : effectiveChip?.statuses,
      governingDate: effectiveDate,
      allowHistorical: supportsHistoricalDate,
      allowFuturePreview:
        isPrivileged && (effectiveKey === "all" || effectiveKey === "scheduled"),
    },
  };
}

interface UrlUpdates {
  q?: string | null;
  status?: LifecycleFilterKey | null;
  governing_date?: string | null;
  passage_id?: string | null;
  allow_historical?: boolean | null;
}

function EvidenceViewerContent() {
  const { showToast } = useToast();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const searchParamsString = searchParams.toString();

  const { authReady, profile } = useAuthSession();
  const isPrivileged = canManageKnowledgeOps(profile?.roles);

  const [passageId, setPassageId] = useState<string | null>(() =>
    searchParams.get("passage_id")
  );
  const [allowHistorical, setAllowHistorical] = useState<boolean>(
    () => searchParams.get("allow_historical") === "true"
  );
  const [passage, setPassage] = useState<PassageSummary | null>(null);
  const [withdrawnFailClosed, setWithdrawnFailClosed] = useState(false);
  const [terminalLoadError, setTerminalLoadError] = useState(false);
  const [lineage, setLineage] = useState<DocumentLineageResponse | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);
  const [snapshotAge, setSnapshotAge] = useState<SnapshotAgeResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [jumpingVersionId, setJumpingVersionId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState<string>(() => searchParams.get("q") ?? "");
  const [statusFilter, setStatusFilter] = useState<LifecycleFilterKey>(() =>
    parseRawLifecycleFilter(searchParams.get("status"))
  );
  const [governingDate, setGoverningDate] = useState<string>(
    () => toIsoDateString(searchParams.get("governing_date")) ?? ""
  );
  const [searching, setSearching] = useState(false);
  const [revalidating, setRevalidating] = useState(false);
  const [searchResults, setSearchResults] = useState<PassageSummary[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const [staleCheckWarning, setStaleCheckWarning] = useState(false);

  const searchRequestSeqRef = useRef(0);
  const searchAbortRef = useRef<AbortController | null>(null);
  const revalidateAbortRef = useRef<AbortController | null>(null);
  const jumpAbortRef = useRef<AbortController | null>(null);
  const jumpSeqRef = useRef(0);
  const searchInFlightRef = useRef<Promise<void> | null>(null);
  const selectedSummaryRef = useRef<PassageSummary | null>(null);
  const passageRef = useRef<PassageSummary | null>(null);
  const searchResultsRef = useRef<PassageSummary[]>([]);
  const prevSearchParamsRef = useRef<string>(searchParamsString);
  const lastPushedQueryRef = useRef<string | null>(null);
  const initialUrlSearchDoneRef = useRef(false);
  const lastSearchContextRef = useRef<{
    query: string;
    filterKey: LifecycleFilterKey;
    governingDate?: string;
  } | null>(null);

  useEffect(() => {
    passageRef.current = passage;
  }, [passage]);

  useEffect(() => {
    searchResultsRef.current = searchResults;
  }, [searchResults]);

  useEffect(() => {
    return () => {
      searchAbortRef.current?.abort();
      revalidateAbortRef.current?.abort();
      jumpAbortRef.current?.abort();
    };
  }, []);

  const updateUrl = useCallback(
    (updates: UrlUpdates, mode: "replace" | "push" = "replace") => {
      const currentQs =
        typeof window !== "undefined"
          ? window.location.search.replace(/^\?/, "")
          : searchParamsString;
      const next = new URLSearchParams(currentQs);

      if (updates.q !== undefined) {
        const trimmed = (updates.q ?? "").trim();
        if (trimmed) next.set("q", trimmed);
        else next.delete("q");
      }
      if (updates.status !== undefined) {
        if (updates.status && updates.status !== "all") next.set("status", updates.status);
        else next.delete("status");
      }
      if (updates.governing_date !== undefined) {
        const validDate = toIsoDateString(updates.governing_date);
        if (validDate) next.set("governing_date", validDate);
        else next.delete("governing_date");
      }
      if (updates.passage_id !== undefined) {
        if (updates.passage_id) next.set("passage_id", updates.passage_id);
        else next.delete("passage_id");
      }
      if (updates.allow_historical !== undefined) {
        if (updates.allow_historical) next.set("allow_historical", "true");
        else next.delete("allow_historical");
      }

      const nextQs = next.toString();
      if (nextQs === currentQs) return;

      lastPushedQueryRef.current = nextQs;
      const nextUrl = nextQs ? `${pathname}?${nextQs}` : pathname;
      if (mode === "push") {
        router.push(nextUrl, { scroll: false });
      } else {
        router.replace(nextUrl, { scroll: false });
      }
    },
    [pathname, router, searchParamsString]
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
          return toWithdrawnPassage(item);
        });
        return changed ? next : prev;
      });
    },
    []
  );

  const visibleFilterChips = useMemo(
    () =>
      isPrivileged
        ? LIFECYCLE_FILTER_CHIPS
        : LIFECYCLE_FILTER_CHIPS.filter((chip) => !chip.privilegedOnly),
    [isPrivileged]
  );

  useEffect(() => {
    if (!authReady || isPrivileged) return;
    const currentChip = LIFECYCLE_FILTER_CHIPS.find((c) => c.key === statusFilter);
    if (currentChip?.privilegedOnly) {
      setStatusFilter("all");
      updateUrl({ status: "all" }, "replace");
    }
  }, [authReady, isPrivileged, statusFilter, updateUrl]);

  // Single deduplicated snapshot-age fetch on mount (SC-006).
  useEffect(() => {
    let active = true;
    void getSnapshotAge()
      .then((snap) => {
        if (active) setSnapshotAge(snap);
      })
      .catch(() => null);
    return () => {
      active = false;
    };
  }, []);

  const runSearch = useCallback(
    async (rawQuery: string, filterKey: LifecycleFilterKey, dateOverride?: string) => {
      const trimmed = rawQuery.trim();
      if (!trimmed) return;
      const { effectiveKey, effectiveDate, options } = resolveSearchConfig(
        filterKey,
        isPrivileged,
        dateOverride ?? governingDate
      );

      searchAbortRef.current?.abort();
      revalidateAbortRef.current?.abort();
      jumpAbortRef.current?.abort();
      jumpSeqRef.current += 1;
      setJumpingVersionId(null);
      const controller = new AbortController();
      searchAbortRef.current = controller;

      const reqId = ++searchRequestSeqRef.current;
      setSearching(true);
      setError(null);
      setHasSearched(true);
      setStaleCheckWarning(false);

      let task: Promise<void> | null = null;
      task = (async () => {
        try {
          const res = await searchPassages(trimmed, options, controller.signal);
          if (controller.signal.aborted || reqId !== searchRequestSeqRef.current) return;
          lastSearchContextRef.current = {
            query: trimmed,
            filterKey: effectiveKey,
            governingDate: effectiveDate,
          };
          setSearchResults(sanitizeSearchResults(res.passages));
          setStaleCheckWarning(false);
        } catch (err) {
          if (
            controller.signal.aborted ||
            isAbortError(err) ||
            reqId !== searchRequestSeqRef.current
          ) {
            return;
          }
          lastSearchContextRef.current = null;
          setSearchResults([]);
          setStaleCheckWarning(false);
          const msg = formatApiError(err, "Không thể tìm kiếm trích đoạn tài liệu.");
          setError(msg);
          showToast({ tone: "error", message: msg });
        } finally {
          if (searchAbortRef.current === controller) searchAbortRef.current = null;
          if (searchInFlightRef.current === task) searchInFlightRef.current = null;
          if (reqId === searchRequestSeqRef.current) setSearching(false);
        }
      })();

      searchInFlightRef.current = task;
      await task;
    },
    [governingDate, isPrivileged, sanitizeSearchResults, showToast]
  );

  // Sync external URL transitions (browser Back/Forward or inbound links) without clobbering local typing.
  useEffect(() => {
    if (searchParamsString === prevSearchParamsRef.current) return;
    const prev = new URLSearchParams(prevSearchParamsRef.current);
    const next = new URLSearchParams(searchParamsString);
    prevSearchParamsRef.current = searchParamsString;

    if (lastPushedQueryRef.current !== null && searchParamsString === lastPushedQueryRef.current) {
      lastPushedQueryRef.current = null;
      return;
    }
    lastPushedQueryRef.current = null;

    const nextPassageId = next.get("passage_id");
    const nextHistorical = next.get("allow_historical") === "true";
    setPassageId(nextPassageId);
    setAllowHistorical(nextHistorical);
    if (!nextPassageId) {
      selectedSummaryRef.current = null;
      setPassage(null);
      setWithdrawnFailClosed(false);
      setTerminalLoadError(false);
      setLineage(null);
      setLineageLoading(false);
      setError(null);
    }

    const prevQ = prev.get("q") ?? "";
    const nextQ = next.get("q") ?? "";
    const prevStatus = prev.get("status");
    const nextStatus = next.get("status");
    const prevDate = prev.get("governing_date") ?? "";
    const nextDate = next.get("governing_date") ?? "";

    const resolvedStatus = authReady
      ? parseLifecycleFilterParam(nextStatus, isPrivileged)
      : parseRawLifecycleFilter(nextStatus);
    const resolvedDate = toIsoDateString(nextDate) ?? "";

    if (nextQ !== prevQ) setSearchQuery(nextQ);
    if (nextStatus !== prevStatus) setStatusFilter(resolvedStatus);
    if (nextDate !== prevDate) setGoverningDate(resolvedDate);

    if (
      authReady &&
      initialUrlSearchDoneRef.current &&
      (nextQ !== prevQ || nextStatus !== prevStatus || nextDate !== prevDate)
    ) {
      if (nextQ.trim()) {
        void runSearch(nextQ, resolvedStatus, resolvedDate);
      } else if (prevQ.trim()) {
        searchAbortRef.current?.abort();
        revalidateAbortRef.current?.abort();
        searchRequestSeqRef.current += 1;
        lastSearchContextRef.current = null;
        setSearching(false);
        setHasSearched(false);
        setSearchResults([]);
        setStaleCheckWarning(false);
      }
    }
  }, [authReady, isPrivileged, runSearch, searchParamsString]);

  // Run initial URL ?q= search once after auth hydrates.
  useEffect(() => {
    if (!authReady || initialUrlSearchDoneRef.current) return;
    initialUrlSearchDoneRef.current = true;
    const params = new URLSearchParams(searchParamsString);
    const urlQ = (params.get("q") ?? "").trim();
    if (!urlQ) return;
    const urlStatus = parseLifecycleFilterParam(params.get("status"), isPrivileged);
    const urlDate = toIsoDateString(params.get("governing_date")) ?? "";
    setStatusFilter(urlStatus);
    void runSearch(urlQ, urlStatus, urlDate);
  }, [authReady, isPrivileged, runSearch, searchParamsString]);

  // Non-blocking passage + lineage loader with AbortController and parallel prefetch (SC-006).
  useEffect(() => {
    if (!passageId) {
      setLoading(false);
      setLineageLoading(false);
      return;
    }

    const controller = new AbortController();
    let startedLineageDocId: string | null = null;

    setLoading(true);
    setLineage(null);
    setLineageLoading(false);
    setError(null);
    setWithdrawnFailClosed(false);
    setTerminalLoadError(false);

    const selectedSummary =
      selectedSummaryRef.current?.passage_id === passageId
        ? selectedSummaryRef.current
        : searchResultsRef.current.find((item) => item.passage_id === passageId) ?? null;

    const startLineageFetch = (docId: string) => {
      if (!docId || startedLineageDocId === docId) return;
      startedLineageDocId = docId;
      setLineageLoading(true);
      void getDocumentLineage(docId, controller.signal)
        .then((lin) => {
          if (controller.signal.aborted) return;
          setLineage(lin);
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setLineage(null);
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setLineageLoading(false);
          }
        });
    };

    const applyWithdrawnFallback = (summary: PassageSummary) => {
      selectedSummaryRef.current = null;
      redactPassageInSearchResults(summary.passage_id, summary.document_version_id);
      setPassage(toWithdrawnPassage(summary));
      setWithdrawnFailClosed(true);
      setTerminalLoadError(true);
      setError(null);
      setLoading(false);
      startLineageFetch(summary.document_id);
    };

    if (
      selectedSummary &&
      (selectedSummary.status === "withdrawn" || selectedSummary.is_tombstoned)
    ) {
      applyWithdrawnFallback(selectedSummary);
      return () => {
        controller.abort();
      };
    }

    // Start lineage in parallel immediately when document_id is already known from search results.
    if (selectedSummary?.document_id) {
      startLineageFetch(selectedSummary.document_id);
    }

    void getPassageById(passageId, allowHistorical, controller.signal)
      .then((p) => {
        if (controller.signal.aborted) return;
        const isWithdrawn = p.status === "withdrawn" || p.is_tombstoned;
        if (isWithdrawn) {
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(p.passage_id, p.document_version_id);
          setPassage(toWithdrawnPassage(p));
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
        } else {
          setPassage(p);
          setWithdrawnFailClosed(false);
        }
        setLoading(false);
        startLineageFetch(p.document_id);
      })
      .catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 409) {
          redactPassageInSearchResults(passageId, selectedSummary?.document_version_id);
          if (selectedSummary) {
            applyWithdrawnFallback(selectedSummary);
            return;
          }
          controller.abort();
          selectedSummaryRef.current = null;
          setPassage(null);
          setLineage(null);
          setLineageLoading(false);
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          setError(formatApiError(err, "Tài liệu đã bị thu hồi."));
          setLoading(false);
          return;
        }
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          selectedSummaryRef.current = null;
          setTerminalLoadError(true);
        }
        controller.abort();
        setPassage(null);
        setLineage(null);
        setLineageLoading(false);
        setWithdrawnFailClosed(false);
        setError(formatApiError(err, "Không thể tải trích đoạn tài liệu."));
        setLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [passageId, allowHistorical, redactPassageInSearchResults]);

  const refreshPassage = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      if (!passageId) return;
      try {
        const latest = await getPassageById(passageId, allowHistorical);
        if (isCancelled()) return;
        if (latest.status === "withdrawn" || latest.is_tombstoned) {
          selectedSummaryRef.current = null;
          redactPassageInSearchResults(latest.passage_id, latest.document_version_id);
          setPassage(toWithdrawnPassage(latest));
          setWithdrawnFailClosed(true);
          setTerminalLoadError(true);
          setError(null);
          return;
        }
        setPassage(latest);
        setWithdrawnFailClosed(false);
        setError(null);
      } catch (err) {
        if (isCancelled() || isAbortError(err)) return;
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
            setPassage(toWithdrawnPassage(fallback));
            setError(null);
            setLineageLoading(true);
            void getDocumentLineage(fallback.document_id)
              .then((lin) => {
                if (!isCancelled()) setLineage(lin);
              })
              .catch(() => null)
              .finally(() => {
                if (!isCancelled()) setLineageLoading(false);
              });
            return;
          }
          setPassage(null);
          setLineage(null);
          setLineageLoading(false);
          setError(formatApiError(err, "Tài liệu đã bị thu hồi."));
          return;
        }
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          selectedSummaryRef.current = null;
          setTerminalLoadError(true);
        }
        setPassage(null);
        setLineage(null);
        setLineageLoading(false);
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

  // INV-06 resilient active-view revalidation for visible search result cards (60s + focus + visibilitychange).
  const hasVisibleActiveSearchResults = useMemo(
    () =>
      searchResults.some(
        (item) =>
          item.status !== "withdrawn" && item.status !== "quarantined" && !item.is_tombstoned
      ),
    [searchResults]
  );

  const revalidateSearchResults = useCallback(
    async ({ isCancelled }: ActiveViewGuardContext) => {
      if (searchInFlightRef.current) return;
      const ctx = lastSearchContextRef.current;
      if (!ctx) return;

      const { options } = resolveSearchConfig(ctx.filterKey, isPrivileged, ctx.governingDate);
      const reqSeq = searchRequestSeqRef.current;
      const controller = new AbortController();
      revalidateAbortRef.current = controller;
      setRevalidating(true);

      let task: Promise<void> | null = null;
      task = (async () => {
        try {
          const res = await searchPassages(ctx.query, options, controller.signal);
          if (
            isCancelled() ||
            controller.signal.aborted ||
            reqSeq !== searchRequestSeqRef.current
          ) {
            return;
          }
          setSearchResults(sanitizeSearchResults(res.passages));
          setStaleCheckWarning(false);
        } catch (err) {
          if (
            isCancelled() ||
            controller.signal.aborted ||
            isAbortError(err) ||
            reqSeq !== searchRequestSeqRef.current
          ) {
            return;
          }
          if (err instanceof ApiError && (err.status === 403 || err.status === 409)) {
            setSearchResults([]);
            setStaleCheckWarning(false);
            return;
          }
          const isTransientError =
            (err instanceof ApiError &&
              (err.isNetworkError || err.isTimeout || err.status >= 500)) ||
            !(err instanceof ApiError);
          if (isTransientError) {
            setStaleCheckWarning(true);
            return;
          }
          setSearchResults([]);
          setStaleCheckWarning(false);
        } finally {
          if (revalidateAbortRef.current === controller) revalidateAbortRef.current = null;
          if (searchInFlightRef.current === task) searchInFlightRef.current = null;
          setRevalidating(false);
        }
      })();

      searchInFlightRef.current = task;
      await task;
    },
    [isPrivileged, sanitizeSearchResults]
  );

  useActiveViewGuard({
    enabled: hasVisibleActiveSearchResults,
    onRevalidate: revalidateSearchResults,
  });

  const handleRetryStaleCheck = useCallback(() => {
    void revalidateSearchResults({ isCancelled: () => false });
  }, [revalidateSearchResults]);

  function handleSearch(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    updateUrl({ q: searchQuery, status: statusFilter, governing_date: governingDate }, "replace");
    void runSearch(searchQuery, statusFilter, governingDate);
  }

  function handleFilterSelect(nextKey: LifecycleFilterKey) {
    setStatusFilter(nextKey);
    updateUrl({ q: searchQuery, status: nextKey, governing_date: governingDate }, "replace");
    if (searchQuery.trim()) {
      void runSearch(searchQuery, nextKey, governingDate);
    }
  }

  function handleGoverningDateChange(nextDate: string) {
    setGoverningDate(nextDate);
    updateUrl({ q: searchQuery, status: statusFilter, governing_date: nextDate }, "replace");
    if (searchQuery.trim()) {
      void runSearch(searchQuery, statusFilter, nextDate);
    }
  }

  function handleClearGoverningDate() {
    setGoverningDate("");
    if (searchQuery.trim()) {
      updateUrl({ q: searchQuery, status: statusFilter, governing_date: "" }, "replace");
      void runSearch(searchQuery, statusFilter, "");
    } else {
      updateUrl({ governing_date: "" }, "replace");
    }
  }

  const handleSelectPassage = useCallback(
    (selected: PassageSummary) => {
      jumpAbortRef.current?.abort();
      jumpSeqRef.current += 1;
      setJumpingVersionId(null);
      const needsHistorical = selected.status === "superseded";
      selectedSummaryRef.current = selected;
      setPassageId(selected.passage_id);
      setAllowHistorical(needsHistorical);
      setError(null);
      updateUrl(
        { passage_id: selected.passage_id, allow_historical: needsHistorical },
        "push"
      );
    },
    [updateUrl]
  );

  function handleClosePassageDetail() {
    jumpAbortRef.current?.abort();
    jumpSeqRef.current += 1;
    setJumpingVersionId(null);
    selectedSummaryRef.current = null;
    setPassageId(null);
    setAllowHistorical(false);
    setPassage(null);
    setWithdrawnFailClosed(false);
    setTerminalLoadError(false);
    setLineage(null);
    setLineageLoading(false);
    setError(null);
    updateUrl({ passage_id: null, allow_historical: false }, "replace");
  }

  async function handleJumpToVersion(targetVersion: DocumentLineageVersion) {
    if (!passage) return;
    jumpAbortRef.current?.abort();
    const controller = new AbortController();
    jumpAbortRef.current = controller;
    const seq = ++jumpSeqRef.current;
    setJumpingVersionId(targetVersion.document_version_id);
    try {
      const queryTitle = normalizeVi(lineage?.title ?? passage.title);
      const res = await searchPassages(
        queryTitle,
        {
          topK: 8,
          statuses: [targetVersion.status],
          governingDate:
            targetVersion.status === "superseded" ? targetVersion.effective_from : undefined,
          allowHistorical: targetVersion.status === "superseded",
          allowFuturePreview: isPrivileged && targetVersion.status === "scheduled",
        },
        controller.signal
      );
      if (controller.signal.aborted || seq !== jumpSeqRef.current) return;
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
        const jumpedDate =
          targetVersion.status === "superseded" ? targetVersion.effective_from : undefined;
        searchAbortRef.current?.abort();
        revalidateAbortRef.current?.abort();
        searchRequestSeqRef.current += 1;
        lastSearchContextRef.current = {
          query: queryTitle,
          filterKey: nextFilter,
          governingDate: jumpedDate,
        };
        setSearching(false);
        setStaleCheckWarning(false);
        setSearchQuery(queryTitle);
        setStatusFilter(nextFilter);
        if (jumpedDate) {
          setGoverningDate(jumpedDate);
        }
        setHasSearched(true);
        setSearchResults(sanitizeSearchResults(res.passages));
        updateUrl(
          {
            q: queryTitle,
            status: nextFilter,
            ...(jumpedDate ? { governing_date: jumpedDate } : {}),
          },
          "replace"
        );
        showToast({
          tone: "info",
          message: `Chưa tìm thấy trích đoạn trực tiếp cho ${targetVersion.document_version_id}. Kiểm tra kết quả tìm kiếm hoặc bảng lịch sử phiên bản bên dưới.`,
        });
      }
    } catch (err) {
      if (controller.signal.aborted || isAbortError(err) || seq !== jumpSeqRef.current) return;
      showToast({
        tone: "error",
        message: formatApiError(err, "Không thể chuyển sang phiên bản đã chọn."),
      });
    } finally {
      if (jumpAbortRef.current === controller) jumpAbortRef.current = null;
      if (seq === jumpSeqRef.current) setJumpingVersionId(null);
    }
  }

  return (
    <VStack gap={4}>
      <HStack as="header" justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={1}>
          <Heading level={1}>Kho nguồn chính sách</Heading>
          <Text as="p" type="supporting" color="secondary" textWrap="pretty">
            Tra cứu nguyên văn điều khoản gốc, kiểm tra trạng thái hiệu lực và lịch sử phiên bản.
          </Text>
        </VStack>

        <HStack align="center" wrap="wrap" gap={2}>
          {snapshotAge?.snapshot_age_hours != null && (
            <span style={{ fontVariantNumeric: "tabular-nums" }}>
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
            </span>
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
            <Code color="secondary" style={TABULAR_NOWRAP_CODE_STYLE}>
              Đồng bộ: {formatVnDateTime(snapshotAge.last_successful_import_at)}
            </Code>
          ) : undefined
        }
      />

      <div className={styles.workspaceGrid}>
        <section
          aria-label="Tìm kiếm và danh sách trích đoạn"
          className={styles.listRail}
        >
          <Card padding={4}>
            <VStack gap={4}>
              <HStack as="form" onSubmit={handleSearch} gap={2} wrap="wrap" align="end">
                <StackItem size="fill" style={{ minWidth: "180px" }}>
                  <TextInput
                    type="search"
                    label="Từ khóa tìm trích đoạn"
                    isLabelHidden
                    placeholder="Nhập từ khóa chính sách, điều khoản hoặc quy trình (ví dụ: chiết khấu B2B, bảo hành)..."
                    value={searchQuery}
                    onChange={(val) => setSearchQuery(val)}
                    width="100%"
                    hasClear
                  />
                </StackItem>
                <Button
                  type="submit"
                  label={searching ? "Đang tìm..." : "Tìm trích đoạn"}
                  variant="primary"
                  isLoading={searching}
                  isDisabled={searching || !searchQuery.trim()}
                />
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
                        onChange={(val) => handleGoverningDateChange(val ?? "")}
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
                        onClick={handleClearGoverningDate}
                      />
                    )}
                    <Text type="supporting" color="secondary" textWrap="pretty">
                      {statusFilter === "superseded" && !governingDate && !isPrivileged
                        ? "Chọn ngày giao dịch trong quá khứ để tra cứu phiên bản Đã thay thế."
                        : "Để trống để tra cứu theo ngày hiện tại (giờ VN)."}
                    </Text>
                  </HStack>
                )}

                {!isPrivileged && (
                  <Text as="p" type="supporting" color="secondary" textWrap="pretty">
                    Bản nháp, chờ duyệt và tài liệu chưa phát hành chỉ hiển thị với chủ sở hữu
                    chính sách hoặc quản trị tri thức.
                  </Text>
                )}
              </VStack>

              {staleCheckWarning && (
                <Banner
                  status="warning"
                  collapsible={false}
                  role="status"
                  data-testid="evidence-stale-check-warning"
                  title="Không thể kiểm tra lại trạng thái mới nhất do lỗi mạng tạm thời"
                  description="Danh sách kết quả đã xác thực trước đó vẫn được giữ lại. Vui lòng thử kiểm tra lại khi mạng ổn định."
                  endContent={
                    <Button
                      label="Kiểm tra lại"
                      size="sm"
                      variant="secondary"
                      isLoading={revalidating}
                      isDisabled={revalidating || searching}
                      onClick={handleRetryStaleCheck}
                    />
                  }
                />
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
                    statusFilter !== "all"
                      ? "Thử chuyển bộ lọc sang Tất cả hoặc dùng từ khóa rộng hơn."
                      : "Thử rút gọn từ khóa hoặc tìm theo tên điều khoản chính sách."
                  }
                  actionLabel={
                    statusFilter !== "all" ? "Tìm trong Tất cả trạng thái" : "Xóa từ khóa"
                  }
                  onAction={() => {
                    if (statusFilter !== "all") {
                      handleFilterSelect("all");
                    } else {
                      searchAbortRef.current?.abort();
                      revalidateAbortRef.current?.abort();
                      searchRequestSeqRef.current += 1;
                      lastSearchContextRef.current = null;
                      setSearching(false);
                      setSearchQuery("");
                      setHasSearched(false);
                      setSearchResults([]);
                      setStaleCheckWarning(false);
                      updateUrl(
                        { q: "", status: statusFilter, governing_date: governingDate },
                        "replace"
                      );
                    }
                  }}
                />
              )}

              {!searching && searchResults.length > 0 && (
                <VStack gap={3}>
                  <HStack justify="between" align="center" wrap="wrap" gap={2}>
                    <Text type="supporting" color="secondary" hasTabularNumbers>
                      Tìm thấy {searchResults.length} trích đoạn phù hợp
                    </Text>
                    {passageId && (
                      <Text type="supporting" color="secondary">
                        Chọn thẻ khác để đổi trích đoạn
                      </Text>
                    )}
                  </HStack>

                  <div className={styles.resultsScroll}>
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

                              <Text type="supporting" color="secondary" hasTabularNumbers>
                                {normalizeVi(item.clause_ref)} (tr. {item.page_number}) · Hiệu lực
                                từ {formatVnDate(item.effective_from)}
                                {item.effective_to
                                  ? ` đến ${formatVnDate(item.effective_to)}`
                                  : ""}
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
                  </div>
                </VStack>
              )}
            </VStack>
          </Card>
        </section>

        <section
          aria-label="Chi tiết trích đoạn nguồn"
          className={styles.detailPane}
        >
          <VStack gap={4}>
            {passageId && (
              <HStack justify="between" align="center" wrap="wrap" gap={2}>
                <HStack align="center" gap={2}>
                  <Text type="supporting" color="secondary">
                    Trích đoạn đang chọn:
                  </Text>
                  <Code style={TABULAR_NOWRAP_CODE_STYLE}>{passageId}</Code>
                </HStack>
                <Button
                  label="Đóng chi tiết"
                  variant="secondary"
                  size="sm"
                  onClick={handleClosePassageDetail}
                />
              </HStack>
            )}

            {error && (
              <Banner
                status="error"
                collapsible={false}
                role="alert"
                title="Không thể xác minh tài liệu"
                description={error}
              />
            )}

            {!passageId && !error && (
              <Card padding={6}>
                <EmptyState
                  icon="document"
                  title="Chưa chọn trích đoạn tài liệu"
                  description={
                    hasSearched && searchResults.length > 0
                      ? "Chọn một trích đoạn trong danh sách để xem nguyên văn điều khoản và lịch sử phiên bản."
                      : "Nhập từ khóa vào ô tìm kiếm hoặc mở trực tiếp một trích dẫn từ trang Tra cứu."
                  }
                />
              </Card>
            )}

            {passageId && loading && (
              <VStack gap={4}>
                <SkeletonCard lines={5} label="Đang tải nội dung trích đoạn" />
                <SkeletonCard lines={4} label="Đang tải thông tin tài liệu nguồn" />
                <SkeletonCard lines={3} label="Đang tải lịch sử phiên bản" />
              </VStack>
            )}

            {passage && !loading && (
              <EvidenceDetailPane
                passage={passage}
                withdrawnFailClosed={withdrawnFailClosed}
                lineage={lineage}
                lineageLoading={lineageLoading}
                snapshotAge={snapshotAge}
                jumpingVersionId={jumpingVersionId}
                onJumpToVersion={(targetVersion) => void handleJumpToVersion(targetVersion)}
              />
            )}
          </VStack>
        </section>
      </div>
    </VStack>
  );
}

export default function EvidenceViewerPage() {
  return (
    <Suspense fallback={<EvidenceLoading />}>
      <EvidenceViewerContent />
    </Suspense>
  );
}
