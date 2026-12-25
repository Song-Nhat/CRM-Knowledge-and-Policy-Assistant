import { VStack } from "@astryxdesign/core/VStack";

import { SkeletonCard } from "../../components/ui/Skeleton";

export default function AdminLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải cổng quản trị vận hành">
      <SkeletonCard lines={2} label="Đang tải tiêu đề cổng quản trị vận hành" />
      <SkeletonCard lines={3} label="Đang tải chỉ số vận hành" />
      <SkeletonCard lines={4} label="Đang tải bảng dữ liệu quản trị" />
    </VStack>
  );
}
