"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Icon } from "@astryxdesign/core/Icon";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import type { StatusTone } from "../../types/answer";

export type { StatusTone };

export type StatusBadgeTone = StatusTone | "urgent";

export interface StatusBadgeProps {
  tone: StatusBadgeTone;
  label: string;
  dot?: boolean;
  title?: string;
  "data-testid"?: string;
}

const TONE_TO_VARIANT = {
  ok: "success",
  warn: "warning",
  urgent: "orange",
  err: "error",
  crit: "info",
  neutral: "neutral",
} as const;

const TONE_TO_ICON = {
  ok: "success",
  warn: "warning",
  urgent: "warning",
  err: "error",
  crit: "info",
  neutral: null,
} as const;

/** Semantic status badge built on Astryx Badge. */
export function StatusBadge({
  tone,
  label,
  dot = true,
  title,
  "data-testid": testId,
}: StatusBadgeProps) {
  const iconName = dot ? TONE_TO_ICON[tone] : null;
  const hasTooltip = Boolean(title && title.trim().length > 0);
  const badge = (
    <Badge
      variant={TONE_TO_VARIANT[tone]}
      label={hasTooltip ? <span>{label}</span> : label}
      icon={iconName ? <Icon icon={iconName} size="xsm" /> : undefined}
      tabIndex={hasTooltip ? 0 : undefined}
      data-testid={testId}
    />
  );

  if (hasTooltip) {
    return <Tooltip content={title}>{badge}</Tooltip>;
  }

  return badge;
}
