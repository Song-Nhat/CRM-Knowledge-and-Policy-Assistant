"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  type ReactNode,
} from "react";

import { useToast as useAstryxToast } from "@astryxdesign/core/Toast";

export type ToastTone = "success" | "error" | "info" | "warning";

export interface ShowToastOptions {
  message: string;
  tone?: ToastTone;
  durationMs?: number;
}

export interface ToastContextValue {
  showToast: (options: ShowToastOptions) => number;
  dismissToast: (id: number) => void;
}

const DEFAULT_DURATION_MS = 4000;

const ToastContext = createContext<ToastContextValue>({
  showToast: () => 0,
  dismissToast: () => {},
});

/** Bridges CKPA toast notifications onto Astryx's native ToastViewport via useToast(). */
export function ToastProvider({ children }: { children: ReactNode }) {
  const triggerToast = useAstryxToast();
  const nextIdRef = useRef(1);
  const dismissersRef = useRef<Map<number, () => void>>(new Map());

  const dismissToast = useCallback((id: number) => {
    const dismiss = dismissersRef.current.get(id);
    if (dismiss) {
      dismiss();
      dismissersRef.current.delete(id);
    }
  }, []);

  const showToast = useCallback(
    ({ message, tone = "info", durationMs = DEFAULT_DURATION_MS }: ShowToastOptions): number => {
      const id = nextIdRef.current++;
      const dismiss = triggerToast({
        body: message,
        type: tone === "error" ? "error" : "info",
        isAutoHide: durationMs > 0,
        autoHideDuration: durationMs > 0 ? durationMs : DEFAULT_DURATION_MS,
        onHide: () => {
          dismissersRef.current.delete(id);
        },
      });
      dismissersRef.current.set(id, dismiss);
      return id;
    },
    [triggerToast]
  );

  const value = useMemo(
    () => ({ showToast, dismissToast }),
    [showToast, dismissToast]
  );

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>;
}

/** Access global toast notifications inside client components. */
export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}

export default ToastProvider;
