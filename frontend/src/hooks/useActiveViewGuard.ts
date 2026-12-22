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
  onRevalidateRef.current = onRevalidate;

  useEffect(() => {
    if (!enabled || typeof window === "undefined") {
      return;
    }

    let cancelled = false;
    const isCancelled = () => cancelled;

    const triggerRevalidate = () => {
      if (cancelled) return;
      void Promise.resolve(onRevalidateRef.current({ isCancelled })).catch(() => undefined);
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
      window.clearInterval(intervalId);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled, intervalMs, resetKey]);
}
