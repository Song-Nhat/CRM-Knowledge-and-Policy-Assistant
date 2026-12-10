"use client";

import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { VStack } from "@astryxdesign/core/VStack";

export interface SkeletonBlockProps {
  width?: string | number;
  height?: string | number;
  radius?: "none" | 0 | 1 | 2 | 3 | 4 | "rounded";
}

/** Single shimmering placeholder block built on Astryx Skeleton. */
export function SkeletonBlock({
  width = "100%",
  height = 14,
  radius = 2,
}: SkeletonBlockProps) {
  return <Skeleton width={width} height={height} radius={radius} />;
}

export interface SkeletonCardProps {
  lines?: number;
  showHeader?: boolean;
  label?: string;
}

/** Card-shaped skeleton placeholder with aria-busy for async loading panels. */
export function SkeletonCard({
  lines = 3,
  showHeader = true,
  label = "Đang tải dữ liệu",
}: SkeletonCardProps) {
  const widths = ["100%", "92%", "78%", "86%", "64%"];
  return (
    <Card aria-busy="true" aria-label={label}>
      <VStack gap={3}>
        {showHeader && (
          <HStack justify="between" align="center" gap={3}>
            <Skeleton width="42%" height={18} radius={2} />
            <Skeleton width={76} height={22} radius="rounded" />
          </HStack>
        )}
        {Array.from({ length: Math.max(1, lines) }).map((_, index) => (
          <Skeleton
            key={index}
            index={index}
            width={widths[index % widths.length]}
            height={14}
            radius={2}
          />
        ))}
      </VStack>
    </Card>
  );
}

export default SkeletonCard;
