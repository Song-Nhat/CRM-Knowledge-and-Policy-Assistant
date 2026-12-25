export interface LatestDebouncedLoaderOptions<TArg, TResult> {
  delayMs?: number;
  run: (arg: TArg) => Promise<TResult>;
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
 * Debounced + monotonic request-sequence loader (G4-15).
 * Coalesces rapid keystrokes over `delayMs` and guarantees out-of-order responses
 * from earlier requests never overwrite newer results or fire post-unmount updates.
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

  const clearTimer = () => {
    if (timerId !== null) {
      clearTimeout(timerId);
      timerId = null;
    }
  };

  const execute = async (arg: TArg, reqSeq: number): Promise<void> => {
    if (disposed || reqSeq !== seq) return;
    onStart?.();
    try {
      const result = await run(arg);
      if (!disposed && reqSeq === seq) {
        onSuccess(result);
      }
    } catch (err) {
      if (!disposed && reqSeq === seq) {
        onError?.(err);
      }
    } finally {
      if (!disposed && reqSeq === seq) {
        onSettled?.();
      }
    }
  };

  return {
    schedule(arg: TArg) {
      if (disposed) return;
      clearTimer();
      const reqSeq = ++seq;
      timerId = setTimeout(() => {
        timerId = null;
        void execute(arg, reqSeq);
      }, delayMs);
    },
    runImmediate(arg: TArg): Promise<void> {
      if (disposed) return Promise.resolve();
      clearTimer();
      const reqSeq = ++seq;
      return execute(arg, reqSeq);
    },
    cancelPending() {
      clearTimer();
      seq += 1;
    },
    dispose() {
      disposed = true;
      clearTimer();
      seq += 1;
    },
  };
}
