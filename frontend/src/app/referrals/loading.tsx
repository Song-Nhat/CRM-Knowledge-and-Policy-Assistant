import { HStack } from "@astryxdesign/core/HStack";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonBlock, SkeletonTable } from "../../components/ui/Skeleton";

export default function ReferralsLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải danh sách chuyển xử lý">
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <VStack gap={2} width="54%">
          <SkeletonBlock width="58%" height={26} radius={2} />
          <SkeletonBlock width="84%" height={14} radius={2} />
        </VStack>
        <SkeletonBlock width={142} height={36} radius={2} />
      </HStack>
      <HStack gap={2} wrap="wrap">
        <SkeletonBlock width={160} height={32} radius={2} />
        <SkeletonBlock width={176} height={32} radius={2} />
      </HStack>
      <HStack gap={2} wrap="wrap">
        <SkeletonBlock width={92} height={28} radius="rounded" />
        <SkeletonBlock width={108} height={28} radius="rounded" />
        <SkeletonBlock width={118} height={28} radius="rounded" />
        <SkeletonBlock width={86} height={28} radius="rounded" />
      </HStack>
      <SkeletonTable rows={6} columns={5} label="Đang tải bảng phiếu chuyển xử lý" />
    </VStack>
  );
}
