"use client";

import type { ComponentType, SVGProps } from "react";

import { Badge } from "@astryxdesign/core/Badge";
import { Icon } from "@astryxdesign/core/Icon";
import type { StatusTone } from "../../types/answer";
import {
  AlertTriangleIcon,
  CalendarIcon,
  CheckCircleIcon,
  ClockIcon,
  EditIcon,
  HistoryIcon,
  ShieldAlertIcon,
  ShieldIcon,
  XIcon,
} from "../icons";

export type { StatusTone };

export type StatusBadgeVariant =
  | "draft"
  | "owner_reviewed"
  | "approved"
  | "scheduled"
  | "effective"
  | "superseded"
  | "withdrawn"
  | "hold"
  | "conflict";

export interface StatusBadgeProps {
  tone?: StatusTone;
  variant?: StatusBadgeVariant;
  label: string;
  dot?: boolean;
  title?: string;
  "data-testid"?: string;
}

export const LIFECYCLE_LABELS_VI: Record<StatusBadgeVariant, string> = {
  draft: "Bản nháp",
  owner_reviewed: "Đã rà soát chủ sở hữu",
  approved: "Đã phê duyệt",
  scheduled: "Chờ hiệu lực",
  effective: "Đang hiệu lực",
  superseded: "Đã thay thế",
  withdrawn: "Đã thu hồi",
  hold: "Tạm dừng / Chuyển xử lý",
  conflict: "Xung đột nguồn",
};

const TONE_TO_VARIANT = {
  ok: "success",
  warn: "warning",
  err: "error",
  crit: "info",
  neutral: "neutral",
} as const;

const TONE_TO_ICON = {
  ok: "success",
  warn: "warning",
  err: "error",
  crit: "info",
  neutral: null,
} as const;

const SEMANTIC_VARIANT_ICON: Record<
  StatusBadgeVariant,
  ComponentType<SVGProps<SVGSVGElement>>
> = {
  draft: EditIcon,
  owner_reviewed: ShieldIcon,
  approved: CheckCircleIcon,
  scheduled: CalendarIcon,
  effective: CheckCircleIcon,
  superseded: HistoryIcon,
  withdrawn: XIcon,
  hold: ClockIcon,
  conflict: ShieldAlertIcon,
};

/**
 * Semantic status badge supporting both legacy Astryx `tone` props and
 * locked high-contrast WCAG AA lifecycle/governance `variant` tokens.
 * Always pairs icon + text label (never color alone).
 */
export function StatusBadge({
  tone = "neutral",
  variant,
  label,
  dot = true,
  title,
  "data-testid": testId,
}: StatusBadgeProps) {
  if (variant) {
    const VariantIcon = SEMANTIC_VARIANT_ICON[variant] ?? AlertTriangleIcon;
    return (
      <span
        className="ckpa-status-badge"
        data-variant={variant}
        title={title ?? label}
        data-testid={testId}
      >
        {dot && <VariantIcon width={12} height={12} />}
        <span className="ckpa-status-badge-label">{label}</span>
      </span>
    );
  }

  const iconName = dot ? TONE_TO_ICON[tone] : null;
  return (
    <Badge
      variant={TONE_TO_VARIANT[tone]}
      label={label}
      icon={iconName ? <Icon icon={iconName} size="xsm" /> : undefined}
      aria-description={title}
      data-testid={testId}
    />
  );
}

export default StatusBadge;
