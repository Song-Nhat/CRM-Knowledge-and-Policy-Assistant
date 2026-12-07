"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type EffortTimerPhase = "idle" | "lookup" | "verify" | "logged";

export interface UseEffortTimerReturn {
  taskId: string | null;
  phase: EffortTimerPhase;
  lookupSeconds: number;
  verifySeconds: number;
  totalSeconds: number;
  isRunning: boolean;
  startLookup: (nextTaskId?: string) => string;
  markAnswerArrived: (serverTaskId?: string) => void;
  markLogged: () => void;
  flushAndReadSeconds: () => { lookupSeconds: number; verifySeconds: number };
  resetCase: () => void;
}

function generateLocalTaskId(): string {
  const stamp = Date.now().toString(36).toUpperCase();
  const rand = Math.random().toString(36).slice(2, 6).toUpperCase();
  return `TASK-${stamp}-${rand}`;
}

/**
 * Tracks lookup & verify seconds for a single policy lookup case (`task_id`).
 * Preserves taskId and accumulated time across follow-ups/regenerations; resets on "Ca mới".
 */
export function useEffortTimer(initialTaskId?: string): UseEffortTimerReturn {
  const [taskId, setTaskId] = useState<string | null>(initialTaskId ?? null);
  const [phase, setPhase] = useState<EffortTimerPhase>("idle");
  const [lookupSeconds, setLookupSeconds] = useState(0);
  const [verifySeconds, setVerifySeconds] = useState(0);

  const taskIdRef = useRef<string | null>(initialTaskId ?? null);
  const phaseRef = useRef<EffortTimerPhase>("idle");
  const lookupMsRef = useRef(0);
  const verifyMsRef = useRef(0);
  const segmentStartRef = useRef<number | null>(null);

  const flushActiveSegment = useCallback((now: number) => {
    if (segmentStartRef.current === null) return;
    const delta = Math.max(0, now - segmentStartRef.current);
    if (phaseRef.current === "lookup") {
      lookupMsRef.current += delta;
      const nextLookup = Math.floor(lookupMsRef.current / 1000);
      setLookupSeconds((prev) => (prev === nextLookup ? prev : nextLookup));
    } else if (phaseRef.current === "verify") {
      verifyMsRef.current += delta;
      const nextVerify = Math.floor(verifyMsRef.current / 1000);
      setVerifySeconds((prev) => (prev === nextVerify ? prev : nextVerify));
    }
    segmentStartRef.current = now;
  }, []);

  useEffect(() => {
    if (phase !== "lookup" && phase !== "verify") return;
    const interval = window.setInterval(() => {
      flushActiveSegment(Date.now());
    }, 1000);
    return () => window.clearInterval(interval);
  }, [phase, flushActiveSegment]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const handleVisibilityChange = () => {
      if (document.hidden) {
        flushActiveSegment(Date.now());
        segmentStartRef.current = null;
      } else if (phaseRef.current === "lookup" || phaseRef.current === "verify") {
        segmentStartRef.current = Date.now();
      }
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => document.removeEventListener("visibilitychange", handleVisibilityChange);
  }, [flushActiveSegment]);

  const startLookup = useCallback(
    (nextTaskId?: string): string => {
      const now = Date.now();
      const trimmed = nextTaskId?.trim();

      if (phaseRef.current === "idle" || phaseRef.current === "logged") {
        // Starting a fresh case after idle or after a previously logged case.
        const wasLogged = phaseRef.current === "logged";
        lookupMsRef.current = 0;
        verifyMsRef.current = 0;
        setLookupSeconds(0);
        setVerifySeconds(0);
        const resolvedId =
          trimmed || (wasLogged ? generateLocalTaskId() : taskIdRef.current) || generateLocalTaskId();
        taskIdRef.current = resolvedId;
        setTaskId(resolvedId);
        phaseRef.current = "lookup";
        segmentStartRef.current = now;
        setPhase("lookup");
        return resolvedId;
      }

      // Follow-up or regenerate on an active case: keep taskId and accumulated time.
      flushActiveSegment(now);
      const resolvedId = trimmed || taskIdRef.current || generateLocalTaskId();
      if (resolvedId !== taskIdRef.current) {
        taskIdRef.current = resolvedId;
        setTaskId(resolvedId);
      }
      phaseRef.current = "lookup";
      segmentStartRef.current = now;
      setPhase("lookup");
      return resolvedId;
    },
    [flushActiveSegment]
  );

  const markAnswerArrived = useCallback(
    (serverTaskId?: string) => {
      const now = Date.now();
      flushActiveSegment(now);

      const trimmed = serverTaskId?.trim();
      if (trimmed) {
        taskIdRef.current = trimmed;
        setTaskId(trimmed);
      } else if (!taskIdRef.current) {
        const fallbackId = generateLocalTaskId();
        taskIdRef.current = fallbackId;
        setTaskId(fallbackId);
      }

      phaseRef.current = "verify";
      segmentStartRef.current = now;
      setPhase("verify");
    },
    [flushActiveSegment]
  );

  const markLogged = useCallback(() => {
    const now = Date.now();
    flushActiveSegment(now);
    phaseRef.current = "logged";
    segmentStartRef.current = null;
    setPhase("logged");
  }, [flushActiveSegment]);

  /** Flush the active elapsed segment immediately and return exact integer seconds. */
  const flushAndReadSeconds = useCallback(() => {
    flushActiveSegment(Date.now());
    return {
      lookupSeconds: Math.floor(lookupMsRef.current / 1000),
      verifySeconds: Math.floor(verifyMsRef.current / 1000),
    };
  }, [flushActiveSegment]);

  const resetCase = useCallback(() => {
    lookupMsRef.current = 0;
    verifyMsRef.current = 0;
    segmentStartRef.current = null;
    taskIdRef.current = null;
    phaseRef.current = "idle";
    setTaskId(null);
    setLookupSeconds(0);
    setVerifySeconds(0);
    setPhase("idle");
  }, []);

  return useMemo(
    () => ({
      taskId,
      phase,
      lookupSeconds,
      verifySeconds,
      totalSeconds: lookupSeconds + verifySeconds,
      isRunning: phase === "lookup" || phase === "verify",
      startLookup,
      markAnswerArrived,
      markLogged,
      flushAndReadSeconds,
      resetCase,
    }),
    [
      taskId,
      phase,
      lookupSeconds,
      verifySeconds,
      startLookup,
      markAnswerArrived,
      markLogged,
      flushAndReadSeconds,
      resetCase,
    ]
  );
}

export default useEffortTimer;
