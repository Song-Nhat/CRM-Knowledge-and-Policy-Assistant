import { HStack } from "@astryxdesign/core/HStack";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonCard } from "../../components/ui/Skeleton";
import styles from "./evidence.module.css";

export default function EvidenceLoading() {
  return (
    <VStack gap={4} aria-busy="true" aria-label="Đang tải kho nguồn chính sách">
      <HStack justify="between" align="start" wrap="wrap" gap={3}>
        <VStack gap={2} style={{ minWidth: 0, maxWidth: "100%" }}>
          <Skeleton width={220} height={28} radius={2} />
          <Skeleton width="min(360px, 100%)" height={16} radius={2} />
        </VStack>
        <HStack align="center" gap={2}>
          <Skeleton width={160} height={28} radius="rounded" />
          <Skeleton width={132} height={32} radius={2} />
        </HStack>
      </HStack>

      <div className={styles.workspaceGrid}>
        <div className={styles.listRail}>
          <SkeletonCard lines={4} label="Đang tải danh sách trích đoạn" />
        </div>
        <div className={styles.detailPane}>
          <VStack gap={4}>
            <SkeletonCard lines={5} label="Đang tải nội dung trích đoạn" />
            <SkeletonCard lines={3} label="Đang tải lịch sử phiên bản" />
          </VStack>
        </div>
      </div>
    </VStack>
  );
}
