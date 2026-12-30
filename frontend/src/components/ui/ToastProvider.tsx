"use client";

import { useCallback, useMemo } from "react";

import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { useToast as useAstryxToast } from "@astryxdesign/core/Toast";

export type ToastTone = "success" | "error" | "info" | "warning";

export interface ShowToastOptions {
  message: string;
  tone?: ToastTone;
  durationMs?: number;
  uniqueID?: string;
}

const DEFAULT_DURATION_MS = 4000;

/** Access global toast notifications backed by LayerProvider's native ToastViewport. */
export function useToast(): { showToast: (options: ShowToastOptions) => void } {
  const triggerToast = useAstryxToast();

  const showToast = useCallback(
    ({ message, tone = "info", durationMs = DEFAULT_DURATION_MS, uniqueID }: ShowToastOptions) => {
      triggerToast({
        body: (
          <HStack align="center" gap={2}>
            <Icon icon={tone} size="sm" color={tone === "error" ? "inherit" : tone} />
            {message}
          </HStack>
        ),
        type: tone === "error" ? "error" : "info",
        isAutoHide: durationMs > 0,
        autoHideDuration: durationMs > 0 ? durationMs : DEFAULT_DURATION_MS,
        uniqueID,
      });
    },
    [triggerToast]
  );

  return useMemo(() => ({ showToast }), [showToast]);
}
