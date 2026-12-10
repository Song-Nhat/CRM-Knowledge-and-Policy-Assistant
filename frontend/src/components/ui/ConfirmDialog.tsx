"use client";

import { useEffect, useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { VStack } from "@astryxdesign/core/VStack";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "danger" | "primary";
  requireCheckLabel?: string;
  requireReason?: boolean;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  reasonMinLength?: number;
  initialReason?: string;
  busy?: boolean;
  errorMessage?: string | null;
  onCancel: () => void;
  onConfirm: (reason: string) => void | Promise<void>;
}

/** Accessible 2-step confirmation dialog built on Astryx Dialog. */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Xác nhận",
  cancelLabel = "Hủy",
  tone = "danger",
  requireCheckLabel,
  requireReason = false,
  reasonLabel = "Lý do thực hiện",
  reasonPlaceholder = "Nhập lý do cụ thể...",
  reasonMinLength = 5,
  initialReason = "",
  busy = false,
  errorMessage = null,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const initialReasonRef = useRef(initialReason);
  initialReasonRef.current = initialReason;
  const [checked, setChecked] = useState(false);
  const [reason, setReason] = useState(initialReason);

  useEffect(() => {
    if (!open) return;
    setChecked(false);
    setReason(initialReasonRef.current);
  }, [open]);

  const trimmedReason = reason.trim();
  const reasonValid = !requireReason || trimmedReason.length >= reasonMinLength;
  const checkValid = !requireCheckLabel || checked;
  const canSubmit = !busy && reasonValid && checkValid;

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen && !busy) {
      onCancel();
    }
  }

  return (
    <Dialog
      isOpen={open}
      onOpenChange={handleOpenChange}
      width={500}
      purpose="form"
      aria-label={title}
    >
      <Layout
        height="auto"
        header={
          <DialogHeader
            title={title}
            onOpenChange={busy ? undefined : handleOpenChange}
            hasDivider
          />
        }
        content={
          <LayoutContent padding={4}>
            <VStack gap={4}>
              <Text as="p" color="secondary">
                {description}
              </Text>

              {requireReason && (
                <TextArea
                  label={reasonLabel}
                  value={reason}
                  onChange={(val) => setReason(val)}
                  rows={3}
                  placeholder={reasonPlaceholder}
                  isDisabled={busy}
                  isRequired
                  description={
                    !reasonValid
                      ? `Vui lòng nhập tối thiểu ${reasonMinLength} ký tự.`
                      : undefined
                  }
                  status={
                    trimmedReason.length > 0 && !reasonValid
                      ? {
                          type: "warning",
                          message: `Cần tối thiểu ${reasonMinLength} ký tự.`,
                        }
                      : undefined
                  }
                />
              )}

              {requireCheckLabel && (
                <CheckboxInput
                  label={requireCheckLabel}
                  value={checked}
                  onChange={(nextChecked) => setChecked(nextChecked)}
                  isDisabled={busy}
                />
              )}

              {errorMessage && (
                <Banner
                  status="error"
                  title="Không thể thực hiện"
                  description={errorMessage}
                  collapsible={false}
                  role="alert"
                  data-testid="confirm-dialog-error"
                />
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider padding={4}>
            <HStack justify="end" gap={2}>
              <Button
                label={cancelLabel}
                variant="secondary"
                isDisabled={busy}
                onClick={onCancel}
              />
              <Button
                label={busy ? "Đang thực hiện..." : confirmLabel}
                variant={tone === "danger" ? "destructive" : "primary"}
                isLoading={busy}
                isDisabled={!canSubmit}
                onClick={() => void onConfirm(trimmedReason)}
              />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}

export default ConfirmDialog;
