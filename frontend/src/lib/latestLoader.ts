export interface LatestDebouncedLoaderOptions<TArg, TResult> {
  delayMs?: number;
  run: (arg: TArg, signal: AbortSignal) => Promise<TResult>;
  onStart?: () => void;
  onSuccess: (result: TResult) => void;
  onError?: (error: unknown) => void;
  onSettled?: () => void;
}

export interface LatestDebouncedLoader<TArg> {
  schedule: (arg: TArg) => void;
  runImmediate: (arg: TArg) => Promise<void>;
  cancelPending: () => void;
  dispose: () => void;
}

/**
 * Debounced + monotonic request-sequence loader with AbortController cancellation (G4-15).
 * Coalesces rapid keystrokes over `delayMs`, aborts superseded in-flight requests immediately,
 * and guarantees stale or aborted responses never overwrite newer results or fire post-unmount updates.
 */
export function createLatestDebouncedLoader<TArg, TResult>({
  delayMs = 250,
  run,
  onStart,
  onSuccess,
  onError,
  onSettled,
}: LatestDebouncedLoaderOptions<TArg, TResult>): LatestDebouncedLoader<TArg> {
  let seq = 0;
  let disposed = false;
  let timerId: ReturnType<typeof setTimeout> | null = null;
  let activeController: AbortController | null = null;

  const clearTimer = () => {
    if (timerId !== null) {
      clearTimeout(timerId);
      timerId = null;
    }
  };

  const abortActive = () => {
    if (activeController !== null) {
      const controller = activeController;
      activeController = null;
      controller.abort();
    }
  };

  const execute = async (arg: TArg, reqSeq: number): Promise<void> => {
    if (disposed || reqSeq !== seq) return;
    abortActive();
    const controller = new AbortController();
    activeController = controller;
    onStart?.();
    if (disposed || reqSeq !== seq || controller.signal.aborted) {
      if (activeController === controller) {
        activeController = null;
      }
      return;
    }
    try {
      const result = await run(arg, controller.signal);
      if (!disposed && reqSeq === seq && !controller.signal.aborted) {
        onSuccess(result);
      }
    } catch (err) {
      if (!disposed && reqSeq === seq && !controller.signal.aborted) {
        onError?.(err);
      }
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
      if (!disposed && reqSeq === seq && !controller.signal.aborted) {
        onSettled?.();
      }
    }
  };

  return {
    schedule(arg: TArg) {
      if (disposed) return;
      clearTimer();
      const reqSeq = ++seq;
      abortActive();
      timerId = setTimeout(() => {
        timerId = null;
        void execute(arg, reqSeq);
      }, delayMs);
    },
    runImmediate(arg: TArg): Promise<void> {
      if (disposed) return Promise.resolve();
      clearTimer();
      const reqSeq = ++seq;
      abortActive();
      return execute(arg, reqSeq);
    },
    cancelPending() {
      clearTimer();
      seq += 1;
      abortActive();
    },
    dispose() {
      disposed = true;
      clearTimer();
      seq += 1;
      abortActive();
    },
  };
}
