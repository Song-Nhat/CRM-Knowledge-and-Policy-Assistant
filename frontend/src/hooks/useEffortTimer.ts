"use client";

import { useEffect, useMemo, useState, useSyncExternalStore } from "react";

export type EffortTimerPhase = "idle" | "lookup" | "verify" | "logged";

export interface EffortTimerStateSnapshot {
  taskId: string | null;
  phase: EffortTimerPhase;
}

export interface EffortTimerTickSnapshot {
  lookupSeconds: number;
  verifySeconds: number;
}

export interface EffortTimerStore {
  subscribeState: (listener: () => void) => () => void;
  getStateSnapshot: () => EffortTimerStateSnapshot;
  subscribeTicks: (listener: () => void) => () => void;
  getTickSnapshot: () => EffortTimerTickSnapshot;
  startLookup: (nextTaskId?: string) => string;
  markAnswerArrived: (serverTaskId?: string) => void;
  markLogged: () => void;
  flushAndReadSeconds: () => EffortTimerTickSnapshot;
  resetCase: () => void;
  tick: () => void;
  setVisible: (visible: boolean) => void;
}

export interface UseEffortTimerReturn {
  store: EffortTimerStore;
  taskId: string | null;
  phase: EffortTimerPhase;
  lookupSeconds: number;
  verifySeconds: number;
  startLookup: (nextTaskId?: string) => string;
  markAnswerArrived: (serverTaskId?: string) => void;
  markLogged: () => void;
  flushAndReadSeconds: () => EffortTimerTickSnapshot;
  resetCase: () => void;
}

const MAX_EFFORT_SECONDS = 7200;
const MAX_EFFORT_MS = MAX_EFFORT_SECONDS * 1000;

function clampSeconds(ms: number): number {
  if (!Number.isFinite(ms) || ms <= 0) return 0;
  return Math.min(MAX_EFFORT_SECONDS, Math.floor(ms / 1000));
}

function generateLocalTaskId(): string {
  const stamp = Date.now().toString(36).toUpperCase();
  const rand = Math.random().toString(36).slice(2, 6).toUpperCase();
  return `TASK-${stamp}-${rand}`;
}

/**
 * External subscribable effort timer store isolating coarse phase/taskId transitions
 * from 1Hz integer second ticks (clamped to 0..7200s, ticking only while visible and running).
 */
export function createEffortTimerStore(clock?: { now?: () => number }): EffortTimerStore {
  const getNow = clock?.now ?? (() => Date.now());
  const stateListeners = new Set<() => void>();
  const tickListeners = new Set<() => void>();

  let taskId: string | null = null;
  let phase: EffortTimerPhase = "idle";
  let lookupMs = 0;
  let verifyMs = 0;
  let segmentStart: number | null = null;
  let visible = typeof document === "undefined" ? true : !document.hidden;

  let stateSnapshot: EffortTimerStateSnapshot = { taskId: null, phase: "idle" };
  let tickSnapshot: EffortTimerTickSnapshot = { lookupSeconds: 0, verifySeconds: 0 };

  const emitStateIfChanged = () => {
    if (stateSnapshot.taskId === taskId && stateSnapshot.phase === phase) {
      return;
    }
    stateSnapshot = { taskId, phase };
    stateListeners.forEach((listener) => listener());
  };

  const emitTicksIfChanged = () => {
    const nextLookup = clampSeconds(lookupMs);
    const nextVerify = clampSeconds(verifyMs);
    if (
      tickSnapshot.lookupSeconds === nextLookup &&
      tickSnapshot.verifySeconds === nextVerify
    ) {
      return;
    }
    tickSnapshot = { lookupSeconds: nextLookup, verifySeconds: nextVerify };
    tickListeners.forEach((listener) => listener());
  };

  const flushActiveSegment = (now: number) => {
    if (!visible || segmentStart === null) return;
    const delta = Math.max(0, now - segmentStart);
    if (phase === "lookup") {
      lookupMs = Math.min(MAX_EFFORT_MS, lookupMs + delta);
      emitTicksIfChanged();
    } else if (phase === "verify") {
      verifyMs = Math.min(MAX_EFFORT_MS, verifyMs + delta);
      emitTicksIfChanged();
    }
    segmentStart = now;
  };

  return {
    subscribeState(listener: () => void): () => void {
      stateListeners.add(listener);
      return () => {
        stateListeners.delete(listener);
      };
    },
    getStateSnapshot(): EffortTimerStateSnapshot {
      return stateSnapshot;
    },
    subscribeTicks(listener: () => void): () => void {
      tickListeners.add(listener);
      return () => {
        tickListeners.delete(listener);
      };
    },
    getTickSnapshot(): EffortTimerTickSnapshot {
      return tickSnapshot;
    },
    startLookup(nextTaskId?: string): string {
      const now = getNow();
      const trimmed = nextTaskId?.trim();

      if (phase === "idle" || phase === "logged") {
        // Starting a fresh case after idle or after a previously logged case.
        const wasLogged = phase === "logged";
        lookupMs = 0;
        verifyMs = 0;
        const resolvedId =
          trimmed || (wasLogged ? generateLocalTaskId() : taskId) || generateLocalTaskId();
        taskId = resolvedId;
        phase = "lookup";
        segmentStart = visible ? now : null;
        emitTicksIfChanged();
        emitStateIfChanged();
        return resolvedId;
      }

      // Follow-up or regenerate on an active case: keep taskId and accumulated time.
      flushActiveSegment(now);
      const resolvedId = trimmed || taskId || generateLocalTaskId();
      taskId = resolvedId;
      phase = "lookup";
      segmentStart = visible ? now : null;
      emitStateIfChanged();
      return resolvedId;
    },
    markAnswerArrived(serverTaskId?: string): void {
      const now = getNow();
      flushActiveSegment(now);

      const trimmed = serverTaskId?.trim();
      if (trimmed) {
        taskId = trimmed;
      } else if (!taskId) {
        taskId = generateLocalTaskId();
      }

      phase = "verify";
      segmentStart = visible ? now : null;
      emitStateIfChanged();
    },
    markLogged(): void {
      flushActiveSegment(getNow());
      phase = "logged";
      segmentStart = null;
      emitStateIfChanged();
    },
    flushAndReadSeconds(): EffortTimerTickSnapshot {
      flushActiveSegment(getNow());
      return {
        lookupSeconds: tickSnapshot.lookupSeconds,
        verifySeconds: tickSnapshot.verifySeconds,
      };
    },
    resetCase(): void {
      lookupMs = 0;
      verifyMs = 0;
      segmentStart = null;
      taskId = null;
      phase = "idle";
      emitTicksIfChanged();
      emitStateIfChanged();
    },
    tick(): void {
      if (!visible || (phase !== "lookup" && phase !== "verify")) return;
      flushActiveSegment(getNow());
    },
    setVisible(nextVisible: boolean): void {
      if (visible === nextVisible) return;
      if (!nextVisible) {
        flushActiveSegment(getNow());
        visible = false;
        segmentStart = null;
      } else {
        visible = true;
        if (phase === "lookup" || phase === "verify") {
          segmentStart = getNow();
        }
      }
    },
  };
}

/** Subscribe a leaf clock component to 1Hz effort timer ticks without re-rendering parent routes. */
export function useEffortTimerSeconds(store: EffortTimerStore): EffortTimerTickSnapshot {
  return useSyncExternalStore(
    store.subscribeTicks,
    store.getTickSnapshot,
    store.getTickSnapshot
  );
}

/**
 * Tracks lookup & verify seconds for a single policy lookup case (`task_id`).
 * Subscribes only to coarse phase/taskId transitions so 1Hz ticks cause 0 parent re-renders.
 */
export function useEffortTimer(): UseEffortTimerReturn {
  const [store] = useState<EffortTimerStore>(() => createEffortTimerStore());
  const { taskId, phase } = useSyncExternalStore(
    store.subscribeState,
    store.getStateSnapshot,
    store.getStateSnapshot
  );

  useEffect(() => {
    if (phase !== "lookup" && phase !== "verify") return;
    const interval = window.setInterval(() => {
      store.tick();
    }, 1000);
    return () => window.clearInterval(interval);
  }, [phase, store]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    store.setVisible(!document.hidden);
    const handleVisibilityChange = () => {
      store.setVisible(!document.hidden);
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => document.removeEventListener("visibilitychange", handleVisibilityChange);
  }, [store]);

  const { lookupSeconds, verifySeconds } = store.getTickSnapshot();

  return useMemo(
    () => ({
      store,
      taskId,
      phase,
      lookupSeconds,
      verifySeconds,
      startLookup: store.startLookup,
      markAnswerArrived: store.markAnswerArrived,
      markLogged: store.markLogged,
      flushAndReadSeconds: store.flushAndReadSeconds,
      resetCase: store.resetCase,
    }),
    [store, taskId, phase, lookupSeconds, verifySeconds]
  );
}
