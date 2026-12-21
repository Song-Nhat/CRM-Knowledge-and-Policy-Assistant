"use client";

import type { ComponentType, ReactNode, SVGProps } from "react";

import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { PrecisionFade } from "../../lib/motion";
import {
  ClockIcon,
  FileTextIcon,
  LayersIcon,
  SearchIcon,
  ShieldIcon,
} from "../icons";

export type EmptyStateIcon = "search" | "document" | "inbox" | "shield" | "clock";

export interface EmptyStateProps {
  icon?: EmptyStateIcon;
  title: string;
  description?: string;
  actionLabel?: string;
  onAction?: () => void;
  action?: ReactNode;
}

const ICON_MAP: Record<EmptyStateIcon, ComponentType<SVGProps<SVGSVGElement>>> = {
  search: SearchIcon,
  document: FileTextIcon,
  inbox: LayersIcon,
  shield: ShieldIcon,
  clock: ClockIcon,
};

/** Composed Industrial Precision empty state with framed Lucide icon. */
export function EmptyState({
  icon = "inbox",
  title,
  description,
  actionLabel,
  onAction,
  action,
}: EmptyStateProps) {
  const IconComp = ICON_MAP[icon] ?? LayersIcon;
  const resolvedActions =
    action ??
    (actionLabel && onAction ? (
      <Button label={actionLabel} variant="secondary" size="sm" onClick={onAction} />
    ) : undefined);

  return (
    <PrecisionFade y={6}>
      <div className="ckpa-empty-state">
        <span className="ckpa-empty-icon-frame" aria-hidden="true">
          <IconComp width={20} height={20} />
        </span>
        <VStack gap={1} align="center" maxWidth={420}>
          <Heading level={3}>{title}</Heading>
          {description && (
            <Text as="p" color="secondary">
              {description}
            </Text>
          )}
        </VStack>
        {resolvedActions}
      </div>
    </PrecisionFade>
  );
}

export default EmptyState;
