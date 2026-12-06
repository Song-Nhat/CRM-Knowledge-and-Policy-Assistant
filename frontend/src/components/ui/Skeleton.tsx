"use client";

export interface SkeletonBlockProps {
  width?: string | number;
  height?: string | number;
  radius?: string | number;
  className?: string;
}

/** Single shimmering placeholder block with fixed dimensions to avoid layout shift. */
export function SkeletonBlock({
  width = "100%",
  height = 14,
  radius = "var(--radius-sm)",
  className,
}: SkeletonBlockProps) {
  return (
    <span
      className={["ckpa-skeleton", className].filter(Boolean).join(" ")}
      aria-hidden="true"
      style={{
        width: typeof width === "number" ? `${width}px` : width,
        height: typeof height === "number" ? `${height}px` : height,
        borderRadius: typeof radius === "number" ? `${radius}px` : radius,
      }}
    />
  );
}

export interface SkeletonCardProps {
  lines?: number;
  showHeader?: boolean;
  label?: string;
  className?: string;
}

/** Card-shaped skeleton placeholder with aria-busy for async loading panels. */
export function SkeletonCard({
  lines = 3,
  showHeader = true,
  label = "Đang tải dữ liệu",
  className,
}: SkeletonCardProps) {
  const widths = ["100%", "92%", "78%", "86%", "64%"];
  return (
    <div
      className={["ckpa-card", className].filter(Boolean).join(" ")}
      aria-busy="true"
      aria-label={label}
      style={{ display: "grid", gap: 10 }}
    >
      {showHeader && (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <SkeletonBlock width="42%" height={18} />
          <SkeletonBlock width={76} height={22} radius="var(--radius-pill)" />
        </div>
      )}
      {Array.from({ length: Math.max(1, lines) }).map((_, index) => (
        <SkeletonBlock
          key={index}
          width={widths[index % widths.length]}
          height={13}
        />
      ))}
    </div>
  );
}

export default SkeletonCard;
