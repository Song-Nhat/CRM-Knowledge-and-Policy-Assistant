import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonCard } from "../../components/ui/Skeleton";

export default function ReferralsLoading() {
  return (
    <VStack gap={4} aria-label="Đang tải danh sách chuyển xử lý và phản hồi">
      <SkeletonCard lines={2} label="Đang tải tiêu đề chuyển xử lý và phản hồi" />
      <SkeletonCard lines={3} label="Đang tải danh sách chuyển xử lý và phản hồi" />
      <SkeletonCard lines={3} label="Đang tải danh sách chuyển xử lý và phản hồi" />
    </VStack>
  );
}
