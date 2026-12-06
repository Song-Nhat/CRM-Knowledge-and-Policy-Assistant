"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

export type ToastTone = "success" | "error" | "info" | "warning";

export interface ShowToastOptions {
  message: string;
  tone?: ToastTone;
  durationMs?: number;
}

interface ToastEntry {
  id: number;
  message: string;
  tone: ToastTone;
}

export interface ToastContextValue {
  showToast: (options: ShowToastOptions) => number;
  dismissToast: (id: number) => void;
}

const DEFAULT_DURATION_MS = 4000;
const MAX_VISIBLE_TOASTS = 4;

const ToastContext = createContext<ToastContextValue>({
  showToast: () => 0,
  dismissToast: () => {},
});

function ToastIcon({ tone }: { tone: ToastTone }) {
  const shared = {
    width: 16,
    height: 16,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2.2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
    style: { flexShrink: 0, marginTop: 1 },
  };

  if (tone === "success") {
    return (
      <svg {...shared}>
        <circle cx="12" cy="12" r="10" />
        <path d="m9 12 2 2 4-4" />
      </svg>
    );
  }
  if (tone === "error") {
    return (
      <svg {...shared}>
        <circle cx="12" cy="12" r="10" />
        <line x1="15" y1="9" x2="9" y2="15" />
        <line x1="9" y1="9" x2="15" y2="15" />
      </svg>
    );
  }
  if (tone === "warning") {
    return (
      <svg {...shared}>
        <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
        <line x1="12" y1="9" x2="12" y2="13" />
        <line x1="12" y1="17" x2="12.01" y2="17" />
      </svg>
    );
  }
  return (
    <svg {...shared}>
      <circle cx="12" cy="12" r="10" />
      <line x1="12" y1="16" x2="12" y2="12" />
      <line x1="12" y1="8" x2="12.01" y2="8" />
    </svg>
  );
}

/** Global toast provider using aria-live="polite" without role="status" to preserve E2E selectors. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastEntry[]>([]);
  const nextIdRef = useRef(1);
  const timersRef = useRef<Map<number, ReturnType<typeof setTimeout>>>(new Map());

  const dismissToast = useCallback((id: number) => {
    const timer = timersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const showToast = useCallback(
    ({ message, tone = "info", durationMs = DEFAULT_DURATION_MS }: ShowToastOptions): number => {
      const id = nextIdRef.current++;
      setToasts((prev) => {
        const next = [...prev, { id, message, tone }];
        if (next.length > MAX_VISIBLE_TOASTS) {
          const evicted = next.shift();
          if (evicted) {
            const oldTimer = timersRef.current.get(evicted.id);
            if (oldTimer) {
              clearTimeout(oldTimer);
              timersRef.current.delete(evicted.id);
            }
          }
        }
        return next;
      });

      if (durationMs > 0) {
        const timer = setTimeout(() => {
          timersRef.current.delete(id);
          setToasts((prev) => prev.filter((item) => item.id !== id));
        }, durationMs);
        timersRef.current.set(id, timer);
      }

      return id;
    },
    []
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
    };
  }, []);

  const value = useMemo(
    () => ({ showToast, dismissToast }),
    [showToast, dismissToast]
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        className="ckpa-toast-region"
        aria-live="polite"
        aria-atomic="false"
        data-testid="ckpa-toast"
      >
        {toasts.map((toast) => (
          <div key={toast.id} className={`ckpa-toast ckpa-toast-${toast.tone}`}>
            <ToastIcon tone={toast.tone} />
            <span className="ckpa-toast-message">{toast.message}</span>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              className="ckpa-toast-close"
              aria-label="Đóng thông báo"
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

/** Access global toast notifications inside client components. */
export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}

export default ToastProvider;
