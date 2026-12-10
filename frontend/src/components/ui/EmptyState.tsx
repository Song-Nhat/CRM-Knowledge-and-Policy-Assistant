"use client";

import type { ReactNode } from "react";

import { Button } from "@astryxdesign/core/Button";
import { EmptyState as AstryxEmptyState } from "@astryxdesign/core/EmptyState";
import { Icon } from "@astryxdesign/core/Icon";

export type EmptyStateIcon = "search" | "document" | "inbox" | "shield" | "clock";

export interface EmptyStateProps {
  icon?: EmptyStateIcon;
  title: string;
  description?: string;
  actionLabel?: string;
  onAction?: () => void;
  action?: ReactNode;
}

const ICON_MAP = {
  search: "search",
  document: "info",
  inbox: "info",
  shield: "warning",
  clock: "clock",
} as const;

/** Minimal empty state built on Astryx EmptyState. */
export function EmptyState({
  icon = "inbox",
  title,
  description,
  actionLabel,
  onAction,
  action,
}: EmptyStateProps) {
  const resolvedActions =
    action ??
    (actionLabel && onAction ? (
      <Button label={actionLabel} variant="secondary" size="sm" onClick={onAction} />
    ) : undefined);

  return (
    <AstryxEmptyState
      icon={<Icon icon={ICON_MAP[icon]} size="lg" />}
      title={title}
      description={description}
      actions={resolvedActions}
    />
  );
}

export default EmptyState;
