import { HStack } from "@astryxdesign/core/HStack";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonBlock, SkeletonCard } from "../../components/ui/Skeleton";

export default function EvidenceLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải kho nguồn chính sách">
      <VStack gap={2}>
        <SkeletonBlock width={280} height={26} radius={2} />
        <SkeletonBlock width="62%" height={14} radius={2} />
      </VStack>
      <HStack gap={2} wrap="wrap">
        <SkeletonBlock width="68%" height={36} radius={2} />
        <SkeletonBlock width={120} height={36} radius={2} />
        <SkeletonBlock width={104} height={36} radius={2} />
      </HStack>
      <HStack gap={2} wrap="wrap">
        {Array.from({ length: 6 }).map((_, idx) => (
          <SkeletonBlock key={idx} width={96} height={28} radius="rounded" />
        ))}
      </HStack>
      <div className="ckpa-skeleton-split-grid">
        <VStack gap={3}>
          <SkeletonCard lines={3} label="Đang tải trích đoạn 1" />
          <SkeletonCard lines={3} label="Đang tải trích đoạn 2" />
          <SkeletonCard lines={3} label="Đang tải trích đoạn 3" />
        </VStack>
        <SkeletonCard lines={6} label="Đang tải chi tiết văn bản và dòng phiên bản" />
      </div>
    </VStack>
  );
}
