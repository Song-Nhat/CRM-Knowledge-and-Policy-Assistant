"use client";

import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Step, Stepper } from "@astryxdesign/core/Stepper";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { SkeletonCard } from "../ui/Skeleton";

export const VERIFICATION_STEPS = [
  "1. Kiểm tra quyền & phạm vi 6 chiều",
  "2. Tra cứu văn bản hiệu lực & thông số trọng yếu",
  "3. Kiểm định trích dẫn & trạng thái thu hồi",
] as const;

export interface SyncVerificationStepperProps {
  activeStep: number;
}

/**
 * INV-03 Non-Streaming Synchronous 3-Step Verification Progress indicator.
 * Uses Astryx StatusDot(isPulsing) which natively respects prefers-reduced-motion.
 */
export function SyncVerificationStepper({ activeStep }: SyncVerificationStepperProps) {
  const clampedStep = Math.max(0, Math.min(VERIFICATION_STEPS.length - 1, activeStep));

  return (
    <VStack gap={3}>
      <Card
        padding={4}
        aria-live="polite"
        aria-label="Tiến trình kiểm định đồng bộ"
        data-testid="verification-stepper"
      >
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack align="center" gap={2}>
              <StatusDot
                variant="accent"
                label="Đang kiểm định đồng bộ"
                isPulsing
              />
              <Text weight="semibold">
                Đang kiểm định câu trả lời từ kho chính sách hiệu lực...
              </Text>
            </HStack>
            <Token
              label={`Bước ${clampedStep + 1}/${VERIFICATION_STEPS.length}`}
              size="sm"
            />
          </HStack>

          <Stepper
            activeStep={clampedStep}
            orientation="vertical"
            density="compact"
            label="Tiến trình kiểm định đồng bộ"
          >
            {VERIFICATION_STEPS.map((stepLabel, idx) => (
              <Step
                key={stepLabel}
                step={idx}
                label={stepLabel}
                status={
                  idx < clampedStep
                    ? "success"
                    : idx === clampedStep
                      ? "accent"
                      : undefined
                }
              />
            ))}
          </Stepper>

          <Text type="supporting" color="secondary">
            Chế độ kiểm định đồng bộ (không phát từng chữ): câu trả lời chỉ hiển thị sau khi đối
            soát nguồn hiệu lực.
          </Text>
        </VStack>
      </Card>

      <SkeletonCard lines={4} label="Đang chuẩn bị tóm tắt hướng dẫn và thông số trọng yếu" />
    </VStack>
  );
}

export default SyncVerificationStepper;
