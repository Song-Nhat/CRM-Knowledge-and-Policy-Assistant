"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Icon } from "@astryxdesign/core/Icon";
import type { StatusTone } from "../../types/answer";

export type { StatusTone };

export interface StatusBadgeProps {
  tone: StatusTone;
  label: string;
  dot?: boolean;
  title?: string;
  "data-testid"?: string;
}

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

/** Semantic status badge built on Astryx Badge. */
export function StatusBadge({
  tone,
  label,
  dot = true,
  title,
  "data-testid": testId,
}: StatusBadgeProps) {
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
