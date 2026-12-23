"use client";

import { useEffect, useRef } from "react";

export const ACTIVE_VIEW_GUARD_INTERVAL_MS = 60_000;

export interface ActiveViewGuardContext {
  isCancelled: () => boolean;
}

export interface UseActiveViewGuardOptions {
  enabled: boolean;
  onRevalidate: (ctx: ActiveViewGuardContext) => void | Promise<void>;
  intervalMs?: number;
  resetKey?: unknown;
}

/**
 * Shared INV-06 active-view revalidation guard.
 * Polls every 60s and revalidates immediately on window focus or tab visibility restore,
 * exposing `isCancelled()` so stale async responses never overwrite fail-closed state.
 */
export function useActiveViewGuard({
  enabled,
  onRevalidate,
  intervalMs = ACTIVE_VIEW_GUARD_INTERVAL_MS,
  resetKey,
}: UseActiveViewGuardOptions): void {
  const onRevalidateRef = useRef(onRevalidate);
  const seqRef = useRef(0);

  useEffect(() => {
    onRevalidateRef.current = onRevalidate;
  }, [onRevalidate]);

  useEffect(() => {
    if (!enabled || typeof window === "undefined") {
      seqRef.current += 1;
      return;
    }

    let cancelled = false;
    let inFlight = false;

    const triggerRevalidate = () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      const callSeq = ++seqRef.current;
      const isCancelled = () => cancelled || callSeq !== seqRef.current;

      let pending: Promise<void>;
      try {
        pending = Promise.resolve(onRevalidateRef.current({ isCancelled }));
      } catch {
        if (callSeq === seqRef.current) {
          inFlight = false;
        }
        return;
      }

      void pending
        .catch(() => undefined)
        .finally(() => {
          if (callSeq === seqRef.current) {
            inFlight = false;
          }
        });
    };

    const onFocus = () => triggerRevalidate();
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        triggerRevalidate();
      }
    };

    const intervalId = window.setInterval(triggerRevalidate, intervalMs);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibilityChange);

    return () => {
      cancelled = true;
      seqRef.current += 1;
      window.clearInterval(intervalId);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled, intervalMs, resetKey]);
}
