"use client";

import type { ReactNode } from "react";

export type EmptyStateIcon = "search" | "document" | "inbox" | "shield" | "clock";

export interface EmptyStateProps {
  icon?: EmptyStateIcon;
  title: string;
  description?: string;
  actionLabel?: string;
  onAction?: () => void;
  action?: ReactNode;
  className?: string;
}

function EmptySvg({ icon }: { icon: EmptyStateIcon }) {
  const shared = {
    width: 20,
    height: 20,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.8,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };

  if (icon === "search") {
    return (
      <svg {...shared}>
        <circle cx="11" cy="11" r="8" />
        <path d="m21 21-4.3-4.3" />
      </svg>
    );
  }
  if (icon === "document") {
    return (
      <svg {...shared}>
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <polyline points="14 2 14 8 20 8" />
        <line x1="8" y1="13" x2="16" y2="13" />
        <line x1="8" y1="17" x2="13" y2="17" />
      </svg>
    );
  }
  if (icon === "shield") {
    return (
      <svg {...shared}>
        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
      </svg>
    );
  }
  if (icon === "clock") {
    return (
      <svg {...shared}>
        <circle cx="12" cy="12" r="10" />
        <polyline points="12 6 12 12 16 14" />
      </svg>
    );
  }
  return (
    <svg {...shared}>
      <polyline points="22 12 16 12 14 15 10 15 8 12 2 12" />
      <path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
    </svg>
  );
}

/** Minimal empty state block with inline SVG icon and optional primary action. */
export function EmptyState({
  icon = "inbox",
  title,
  description,
  actionLabel,
  onAction,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div className={["ckpa-empty", className].filter(Boolean).join(" ")}>
      <span className="ckpa-empty-icon">
        <EmptySvg icon={icon} />
      </span>
      <p className="ckpa-empty-title">{title}</p>
      {description && <p className="ckpa-empty-desc">{description}</p>}
      {action}
      {!action && actionLabel && onAction && (
        <button
          type="button"
          onClick={onAction}
          className="ckpa-btn ckpa-btn-secondary ckpa-btn-sm"
          style={{ marginTop: 4 }}
        >
          {actionLabel}
        </button>
      )}
    </div>
  );
}

export default EmptyState;
