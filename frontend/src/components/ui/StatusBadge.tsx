"use client";

export type StatusTone = "ok" | "warn" | "err" | "crit" | "neutral";

export interface StatusBadgeProps {
  tone: StatusTone;
  label: string;
  dot?: boolean;
  className?: string;
  title?: string;
  "data-testid"?: string;
}

/** Semantic high-contrast status badge with optional indicator dot. */
export function StatusBadge({
  tone,
  label,
  dot = true,
  className,
  title,
  "data-testid": testId,
}: StatusBadgeProps) {
  const classes = ["ckpa-badge", `ckpa-badge-${tone}`, className].filter(Boolean).join(" ");
  return (
    <span className={classes} title={title} data-testid={testId}>
      {dot && <span className="ckpa-badge-dot" aria-hidden="true" />}
      <span>{label}</span>
    </span>
  );
}

export default StatusBadge;
