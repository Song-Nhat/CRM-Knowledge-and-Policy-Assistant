import { HStack } from "@astryxdesign/core/HStack";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonBlock, SkeletonKpiRow, SkeletonTable } from "../../components/ui/Skeleton";

export default function EvaluationLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải cổng đánh giá độc lập">
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <VStack gap={2} width="54%">
          <SkeletonBlock width="62%" height={26} radius={2} />
          <SkeletonBlock width="88%" height={14} radius={2} />
        </VStack>
        <HStack gap={2}>
          <SkeletonBlock width={116} height={32} radius={2} />
          <SkeletonBlock width={128} height={32} radius={2} />
        </HStack>
      </HStack>
      <HStack gap={2} wrap="wrap">
        <SkeletonBlock width={108} height={32} radius={2} />
        <SkeletonBlock width={108} height={32} radius={2} />
        <SkeletonBlock width={132} height={32} radius={2} />
        <SkeletonBlock width={128} height={32} radius={2} />
      </HStack>
      <SkeletonKpiRow count={4} label="Đang tải chỉ số kiểm định" />
      <SkeletonTable rows={5} columns={6} label="Đang tải lịch sử lần chạy đánh giá" />
    </VStack>
  );
}
