import { HStack } from "@astryxdesign/core/HStack";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonBlock, SkeletonCard, SkeletonKpiRow, SkeletonTable } from "../../components/ui/Skeleton";

export default function AdminLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải trang quản trị">
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <VStack gap={2} width="52%">
          <SkeletonBlock width="60%" height={26} radius={2} />
          <SkeletonBlock width="90%" height={14} radius={2} />
        </VStack>
        <SkeletonBlock width={140} height={32} radius={2} />
      </HStack>
      <HStack gap={2} wrap="wrap">
        <SkeletonBlock width={148} height={32} radius={2} />
        <SkeletonBlock width={118} height={32} radius={2} />
        <SkeletonBlock width={136} height={32} radius={2} />
        <SkeletonBlock width={128} height={32} radius={2} />
        <SkeletonBlock width={144} height={32} radius={2} />
      </HStack>
      <SkeletonKpiRow count={3} label="Đang tải chỉ số vận hành" />
      <SkeletonCard lines={4} label="Đang tải trạng thái vòng đời" />
      <SkeletonTable rows={4} columns={4} label="Đang tải nhật ký tác động thay đổi" />
    </VStack>
  );
}
