"use client";

import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { VStack } from "@astryxdesign/core/VStack";

export interface SkeletonBlockProps {
  width?: string | number;
  height?: string | number;
  radius?: "none" | 0 | 1 | 2 | 3 | 4 | "rounded";
  className?: string;
}

/** Single GPU-shimmering placeholder block built on Astryx Skeleton. */
export function SkeletonBlock({
  width = "100%",
  height = 14,
  radius = 2,
  className,
}: SkeletonBlockProps) {
  return (
    <span className={className ? `ckpa-skeleton-shimmer ${className}` : "ckpa-skeleton-shimmer"}>
      <Skeleton width={width} height={height} radius={radius} />
    </span>
  );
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
    <Card aria-busy="true" aria-label={label} className="ckpa-precision-card">
      <VStack gap={3}>
        {showHeader && (
          <HStack justify="between" align="center" gap={3}>
            <SkeletonBlock width="42%" height={18} radius={2} />
            <SkeletonBlock width={82} height={22} radius="rounded" />
          </HStack>
        )}
        {Array.from({ length: Math.max(1, lines) }).map((_, index) => (
          <div key={index} className="ckpa-skeleton-shimmer">
            <Skeleton
              index={index}
              width={widths[index % widths.length]}
              height={14}
              radius={2}
            />
          </div>
        ))}
      </VStack>
    </Card>
  );
}

export interface SkeletonKpiRowProps {
  count?: number;
  label?: string;
}

/** Horizontal grid of KPI card skeletons matching metric headers. */
export function SkeletonKpiRow({
  count = 4,
  label = "Đang tải chỉ số tổng quan",
}: SkeletonKpiRowProps) {
  return (
    <div
      className="ckpa-skeleton-kpi-grid"
      aria-busy="true"
      aria-label={label}
    >
      {Array.from({ length: Math.max(1, count) }).map((_, idx) => (
        <Card key={idx} className="ckpa-precision-card">
          <VStack gap={2}>
            <SkeletonBlock width="58%" height={12} radius={2} />
            <SkeletonBlock width="40%" height={28} radius={2} />
            <SkeletonBlock width="74%" height={12} radius={2} />
          </VStack>
        </Card>
      ))}
    </div>
  );
}

export interface SkeletonTableProps {
  rows?: number;
  columns?: number;
  label?: string;
}

/** Structured table skeleton matching dense enterprise data views. */
export function SkeletonTable({
  rows = 5,
  columns = 4,
  label = "Đang tải bảng dữ liệu",
}: SkeletonTableProps) {
  const widths = ["88%", "62%", "74%", "52%", "68%"];
  return (
    <Card aria-busy="true" aria-label={label} className="ckpa-precision-card">
      <VStack gap={3}>
        <HStack justify="between" align="center" gap={3}>
          <SkeletonBlock width="28%" height={16} radius={2} />
          <SkeletonBlock width={104} height={28} radius={2} />
        </HStack>
        <div className="ckpa-skeleton-table-divider" />
        <VStack gap={2}>
          {Array.from({ length: Math.max(1, rows) }).map((_, rowIdx) => (
            <div
              key={rowIdx}
              className="ckpa-skeleton-table-row"
              style={{ gridTemplateColumns: `repeat(${Math.max(1, columns)}, minmax(0, 1fr))` }}
            >
              {Array.from({ length: Math.max(1, columns) }).map((__, colIdx) => (
                <SkeletonBlock
                  key={colIdx}
                  width={widths[(rowIdx + colIdx) % widths.length]}
                  height={rowIdx === 0 ? 12 : 15}
                  radius={2}
                />
              ))}
            </div>
          ))}
        </VStack>
      </VStack>
    </Card>
  );
}

export default SkeletonCard;
