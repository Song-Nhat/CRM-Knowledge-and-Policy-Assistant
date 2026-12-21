"use client";

import {
  animate,
  motion,
  useMotionValue,
  useReducedMotion,
} from "motion/react";
import {
  createElement,
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
} from "react";

/** Weighted deceleration curve shared across SongNhat CKPA UI transitions. */
export const EASE_PRECISION = [0.22, 1, 0.36, 1] as const;

/** Crisp spring for command palette, active nav indicators, and interactive chips. */
export const SPRING_SNAPPY = {
  type: "spring",
  stiffness: 340,
  damping: 32,
} as const;

/** Weighted spring for side drawers and mobile navigation sheets. */
export const SPRING_DRAWER = {
  type: "spring",
  stiffness: 320,
  damping: 34,
} as const;

/** Interactive hover/state duration (seconds). Never shorter than 0.2s. */
export const DURATION_HOVER = 0.22;

/** Layout and panel transition duration (seconds). */
export const DURATION_LAYOUT = 0.44;

export interface AnimatedNumberProps {
  value: number;
  decimals?: number;
  prefix?: string;
  suffix?: string;
  format?: (val: number) => string;
  duration?: number;
  className?: string;
}

/** Smooth tabular-nums counter that snaps immediately under reduced-motion. */
export function AnimatedNumber({
  value,
  decimals = 0,
  prefix = "",
  suffix = "",
  format,
  duration = DURATION_LAYOUT,
  className,
}: AnimatedNumberProps) {
  const prefersReduced = useReducedMotion();
  const motionVal = useMotionValue(value);
  const [displayValue, setDisplayValue] = useState<number>(value);

  useEffect(() => {
    if (prefersReduced) {
      motionVal.set(value);
      setDisplayValue(value);
      return;
    }
    const controls = animate(motionVal, value, {
      duration,
      ease: EASE_PRECISION,
      onUpdate: (latest) => setDisplayValue(latest),
    });
    return () => controls.stop();
  }, [duration, motionVal, prefersReduced, value]);

  const formatted = format
    ? format(displayValue)
    : displayValue.toLocaleString("vi-VN", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
      });

  return createElement(
    "span",
    { className: className ? `tabular-nums ${className}` : "tabular-nums" },
    `${prefix}${formatted}${suffix}`
  );
}

export interface SpotlightSurfaceProps {
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
  disabled?: boolean;
}

/**
 * Subtle cursor-tracking cobalt radial spotlight using CSS custom properties.
 * Updates zero React state during pointer motion and disables automatically
 * under prefers-reduced-motion or touch pointers.
 */
export function SpotlightSurface({
  children,
  className,
  style,
  disabled = false,
}: SpotlightSurfaceProps) {
  const prefersReduced = useReducedMotion();
  const surfaceRef = useRef<HTMLDivElement>(null);

  const handlePointerMove = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (disabled || prefersReduced || event.pointerType === "touch") return;
      const el = surfaceRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      el.style.setProperty("--spot-x", `${event.clientX - rect.left}px`);
      el.style.setProperty("--spot-y", `${event.clientY - rect.top}px`);
      el.style.setProperty("--spot-opacity", "1");
    },
    [disabled, prefersReduced]
  );

  const handlePointerLeave = useCallback(() => {
    const el = surfaceRef.current;
    if (!el) return;
    el.style.setProperty("--spot-opacity", "0");
  }, []);

  return createElement(
    "div",
    {
      ref: surfaceRef,
      className: className ? `ckpa-spotlight-surface ${className}` : "ckpa-spotlight-surface",
      style,
      onPointerMove: handlePointerMove,
      onPointerLeave: handlePointerLeave,
    },
    createElement("div", { className: "ckpa-spotlight-content" }, children)
  );
}

export interface PrecisionFadeProps {
  children: ReactNode;
  delay?: number;
  y?: number;
  duration?: number;
  className?: string;
}

/** GPU-only opacity + translateY entrance using EASE_PRECISION. */
export function PrecisionFade({
  children,
  delay = 0,
  y = 10,
  duration = DURATION_LAYOUT,
  className,
}: PrecisionFadeProps) {
  const prefersReduced = useReducedMotion();

  if (prefersReduced) {
    return createElement(
      motion.div,
      {
        initial: { opacity: 0 },
        animate: { opacity: 1 },
        transition: { duration: DURATION_HOVER },
        className,
      },
      children
    );
  }

  return createElement(
    motion.div,
    {
      initial: { opacity: 0, y },
      animate: { opacity: 1, y: 0 },
      transition: { duration, delay, ease: EASE_PRECISION },
      className,
    },
    children
  );
}
