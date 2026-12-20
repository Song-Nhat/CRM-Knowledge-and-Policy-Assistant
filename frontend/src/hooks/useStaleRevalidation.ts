"use client";

/**
 * Shared INV-06 active-view stale revalidation hook (60s interval + window focus + visibilitychange).
 * Consolidates identical revalidation loops across /chat, EvidenceDrawer, and /evidence.
 */
import { useEffect, useRef } from "react";

export const ACTIVE_VIEW_REFRESH_INTERVAL_MS = 60_000;

export interface RevalidationContext {
  isCancelled: () => boolean;
}

export interface StaleRevalidationListenerTarget {
  addEventListener: (type: string, listener: () => void) => void;
  removeEventListener: (type: string, listener: () => void) => void;
}

export interface StaleRevalidationDocumentTarget extends StaleRevalidationListenerTarget {
  visibilityState: string;
}

export interface AttachStaleRevalidationParams {
  enabled: boolean;
  onRevalidate: (ctx: RevalidationContext) => void | Promise<void>;
  intervalMs?: number;
  revalidateOnMount?: boolean;
  targetWindow?: StaleRevalidationListenerTarget | null;
  targetDocument?: StaleRevalidationDocumentTarget | null;
  setIntervalFn?: (cb: () => void, ms: number) => ReturnType<typeof setInterval>;
  clearIntervalFn?: (id: ReturnType<typeof setInterval>) => void;
}

/**
 * Pure runtime binder for INV-06 revalidation (60s timer + focus + visibilitychange).
 * Prevents overlapping in-flight checks and guarantees cleanup on teardown.
 */
export function attachStaleRevalidationListeners(
  params: AttachStaleRevalidationParams
): () => void {
  const {
    enabled,
    onRevalidate,
    intervalMs = ACTIVE_VIEW_REFRESH_INTERVAL_MS,
    revalidateOnMount = false,
    targetWindow = typeof window !== "undefined" ? window : null,
    targetDocument = typeof document !== "undefined" ? document : null,
    setIntervalFn = (cb, ms) => setInterval(cb, ms),
    clearIntervalFn = (id) => clearInterval(id),
  } = params;

  if (!enabled) {
    return () => {};
  }

  let cancelled = false;
  let inFlight = false;
  const ctx: RevalidationContext = {
    isCancelled: () => cancelled,
  };

  const trigger = () => {
    if (cancelled || inFlight) return;
    inFlight = true;
    Promise.resolve()
      .then(() => onRevalidate(ctx))
      .catch(() => {
        // Callers handle domain/fail-closed errors inside onRevalidate.
      })
      .finally(() => {
        inFlight = false;
      });
  };

  const onFocus = () => {
    trigger();
  };

  const onVisibilityChange = () => {
    if (targetDocument && targetDocument.visibilityState === "visible") {
      trigger();
    }
  };

  const intervalId =
    intervalMs > 0 ? setIntervalFn(trigger, intervalMs) : null;

  targetWindow?.addEventListener("focus", onFocus);
  targetDocument?.addEventListener("visibilitychange", onVisibilityChange);

  if (revalidateOnMount) {
    trigger();
  }

  return () => {
    cancelled = true;
    if (intervalId !== null) {
      clearIntervalFn(intervalId);
    }
    targetWindow?.removeEventListener("focus", onFocus);
    targetDocument?.removeEventListener("visibilitychange", onVisibilityChange);
  };
}

export interface UseStaleRevalidationOptions {
  enabled: boolean;
  onRevalidate: (ctx: RevalidationContext) => void | Promise<void>;
  intervalMs?: number;
  revalidateOnMount?: boolean;
}

/**
 * React hook enforcing INV-06 active-view revalidation every 60s plus on window focus
 * and document visibilitychange (visible).
 */
export function useStaleRevalidation(options: UseStaleRevalidationOptions): void {
  const {
    enabled,
    onRevalidate,
    intervalMs = ACTIVE_VIEW_REFRESH_INTERVAL_MS,
    revalidateOnMount = false,
  } = options;

  const callbackRef = useRef(onRevalidate);
  callbackRef.current = onRevalidate;

  useEffect(() => {
    return attachStaleRevalidationListeners({
      enabled,
      intervalMs,
      revalidateOnMount,
      onRevalidate: (ctx) => callbackRef.current(ctx),
    });
  }, [enabled, intervalMs, revalidateOnMount]);
}
