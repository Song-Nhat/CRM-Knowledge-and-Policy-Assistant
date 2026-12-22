"use client";

import { motion, useReducedMotion } from "motion/react";

import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { EASE_PRECISION } from "../../lib/motion";
import { CheckCircleIcon, LockIcon } from "../icons";
import { SkeletonCard } from "../ui/Skeleton";

export const VERIFICATION_STEPS = [
  "Kiểm tra quyền",
  "Xác định ngày & phạm vi",
  "So khớp nguồn & xung đột",
  "Khóa trường định lượng",
  "Xác nhận phiên bản trước hiển thị",
] as const;

const VERIFICATION_STEP_DETAILS = [
  "Xác thực vai trò, nhóm đối tượng và ranh giới truy cập nguồn.",
  "Khóa ngày hiệu lực theo giờ Việt Nam (UTC+7) và 6 chiều phạm vi.",
  "Đối chiếu văn bản đang hiệu lực, phát hiện xung đột hoặc thu hồi.",
  "Trích xuất ngưỡng, toán tử, SLA và thẩm quyền ở chế độ 0% AI.",
  "Kiểm tra lần cuối phiên bản nguồn trước khi mở khóa hiển thị.",
] as const;

export interface SyncVerificationStepperProps {
  activeStep: number;
}

/**
 * KNW-04 / INV-03 Non-Streaming Synchronous 5-Stage Verification Pipeline.
 * Never renders partial/streaming LLM tokens; reveals the complete AnswerPackage
 * only after all verification stages pass.
 */
export function SyncVerificationStepper({ activeStep }: SyncVerificationStepperProps) {
  const prefersReduced = useReducedMotion();
  const total = VERIFICATION_STEPS.length;
  const clampedStep = Math.max(0, Math.min(total - 1, activeStep));
  const progressPct = ((clampedStep + 1) / total) * 100;

  return (
    <VStack gap={3}>
      <Card
        padding={4}
        aria-live="polite"
        aria-label="Tiến trình kiểm định đồng bộ 5 bước"
        data-testid="verification-stepper"
        style={{
          border: "1px solid var(--ckpa-border-hairline)",
          backgroundColor: "var(--ckpa-surface-base)",
          borderRadius: 12,
        }}
      >
        <VStack gap={3}>
          <HStack justify="between" align="center" wrap="wrap" gap={2}>
            <HStack align="center" gap={2}>
              <span
                aria-hidden="true"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  width: 28,
                  height: 28,
                  borderRadius: 8,
                  backgroundColor: "var(--ckpa-accent-soft)",
                  border: "1px solid var(--ckpa-accent-border)",
                  color: "var(--ckpa-accent)",
                  flexShrink: 0,
                }}
              >
                <LockIcon width={14} height={14} />
              </span>
              <VStack gap={0.5}>
                <Text weight="semibold">
                  Đang kiểm định đồng bộ trước khi hiển thị...
                </Text>
                <Text type="supporting" color="secondary">
                  Kiểm định đồng bộ (KNW-04) — không phát từng chữ.
                </Text>
              </VStack>
            </HStack>

            <span
              className="ckpa-mono tabular-nums"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: "3px 9px",
                borderRadius: 999,
                fontSize: 12,
                fontWeight: 600,
                backgroundColor: "var(--ckpa-accent-soft)",
                border: "1px solid var(--ckpa-accent-border)",
                color: "var(--ckpa-accent-text)",
                whiteSpace: "nowrap",
              }}
            >
              Bước {String(clampedStep + 1).padStart(2, "0")}/{String(total).padStart(2, "0")}
            </span>
          </HStack>

          {/* GPU-only scaleX progress rail */}
          <div
            aria-hidden="true"
            style={{
              height: 4,
              width: "100%",
              borderRadius: 999,
              backgroundColor: "var(--ckpa-surface-subtle)",
              overflow: "hidden",
            }}
          >
            <motion.div
              initial={{ scaleX: prefersReduced ? progressPct / 100 : 0.08 }}
              animate={{ scaleX: progressPct / 100 }}
              transition={{ duration: prefersReduced ? 0.01 : 0.44, ease: EASE_PRECISION }}
              style={{
                height: "100%",
                width: "100%",
                transformOrigin: "left center",
                backgroundColor: "var(--ckpa-accent)",
                borderRadius: 999,
              }}
            />
          </div>

          <ol
            style={{
              listStyle: "none",
              margin: 0,
              padding: 0,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            {VERIFICATION_STEPS.map((stepLabel, idx) => {
              const isDone = idx < clampedStep;
              const isActive = idx === clampedStep;

              const markerBg = isDone
                ? "var(--ckpa-status-effective-bg)"
                : isActive
                  ? "var(--ckpa-accent-soft)"
                  : "var(--ckpa-surface-subtle)";
              const markerBorder = isDone
                ? "var(--ckpa-status-effective-border)"
                : isActive
                  ? "var(--ckpa-accent-border)"
                  : "var(--ckpa-border-hairline)";
              const markerColor = isDone
                ? "var(--ckpa-status-effective-fg)"
                : isActive
                  ? "var(--ckpa-accent-text)"
                  : "var(--ckpa-text-muted)";

              return (
                <motion.li
                  key={stepLabel}
                  initial={prefersReduced ? { opacity: 1 } : { opacity: 0.55, y: 4 }}
                  animate={{ opacity: isDone || isActive ? 1 : 0.62, y: 0 }}
                  transition={{
                    duration: prefersReduced ? 0.01 : 0.28,
                    delay: prefersReduced ? 0 : idx * 0.04,
                    ease: EASE_PRECISION,
                  }}
                  aria-current={isActive ? "step" : undefined}
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 10,
                    padding: "8px 10px",
                    borderRadius: 8,
                    border: `1px solid ${
                      isActive
                        ? "var(--ckpa-accent-border)"
                        : isDone
                          ? "var(--ckpa-status-effective-border)"
                          : "var(--ckpa-border-hairline)"
                    }`,
                    backgroundColor: isActive
                      ? "var(--ckpa-accent-soft)"
                      : isDone
                        ? "var(--ckpa-status-effective-bg)"
                        : "var(--ckpa-surface-base)",
                  }}
                >
                  <span
                    className="ckpa-mono tabular-nums"
                    aria-hidden="true"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      width: 24,
                      height: 24,
                      borderRadius: 999,
                      border: `1px solid ${markerBorder}`,
                      backgroundColor: markerBg,
                      color: markerColor,
                      fontSize: 12,
                      lineHeight: "16px",
                      fontWeight: 600,
                      flexShrink: 0,
                      marginTop: 1,
                    }}
                  >
                    {isDone ? (
                      <CheckCircleIcon width={13} height={13} />
                    ) : (
                      String(idx + 1).padStart(2, "0")
                    )}
                  </span>

                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 8,
                        flexWrap: "wrap",
                      }}
                    >
                      <span
                        style={{
                          fontSize: 13,
                          lineHeight: "18px",
                          fontWeight: isActive || isDone ? 600 : 500,
                          color: isDone
                            ? "var(--ckpa-status-effective-fg)"
                            : isActive
                              ? "var(--ckpa-text-primary)"
                              : "var(--ckpa-text-secondary)",
                        }}
                      >
                        {stepLabel}
                      </span>
                      <span
                        className="ckpa-mono"
                        style={{
                          fontSize: 12,
                          lineHeight: "18px",
                          color: isDone
                            ? "var(--ckpa-status-effective-fg)"
                            : isActive
                              ? "var(--ckpa-accent-text)"
                              : "var(--ckpa-text-muted)",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {isDone ? "Hoàn tất" : isActive ? "Đang kiểm tra" : "Chờ"}
                      </span>
                    </div>
                    <p
                      style={{
                        margin: "2px 0 0",
                        fontSize: 12,
                        lineHeight: "17px",
                        color: "var(--ckpa-text-secondary)",
                      }}
                    >
                      {VERIFICATION_STEP_DETAILS[idx]}
                    </p>
                  </div>
                </motion.li>
              );
            })}
          </ol>

          <Text type="supporting" color="secondary">
            Toàn bộ câu trả lời, bảng thông số khóa cứng và trích dẫn nguyên văn chỉ xuất hiện
            một lần duy nhất sau khi bước 05/05 đạt chuẩn xác thực.
          </Text>
        </VStack>
      </Card>

      <SkeletonCard lines={4} label="Đang chuẩn bị gói câu trả lời xác thực và nguồn đối chiếu" />
    </VStack>
  );
}

export default SyncVerificationStepper;
