"use client";

import { Button } from "@astryxdesign/core/Button";
import { Divider } from "@astryxdesign/core/Divider";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Popover } from "@astryxdesign/core/Popover";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { formatScopeValueVi } from "../../lib/format";
import { SlidersIcon } from "../icons";

export type ScopeDimKey =
  | "company"
  | "branch"
  | "role"
  | "customer_category"
  | "product"
  | "transaction_scope";

export interface ScopeDimensionOption {
  key: ScopeDimKey;
  label: string;
  options: { value: string; label: string }[];
  defaultValue: string;
}

export interface ChatScopePopoverProps {
  scope: string;
  defaultScope: string;
  scopeDims: Record<ScopeDimKey, string>;
  scopeDimensions: ScopeDimensionOption[];
  showRawScope: boolean;
  onChangeScope: (nextScope: string) => void;
  onChangeDimension: (key: ScopeDimKey, value: string) => void;
  onToggleRawScope: (nextRaw: boolean) => void;
  canPreviewFuture: boolean;
  allowFuture: boolean;
  onChangeAllowFuture: (nextAllow: boolean) => void;
  onResetScope: () => void;
  activeFilterCount: number;
  isDisabled?: boolean;
}

/**
 * Progressive-disclosure 6-dimension scope & RBAC future-preview Popover for /chat.
 * Options are dynamically hydrated from GET /api/v1/selection/scope-options.
 */
export function ChatScopePopover({
  scope,
  defaultScope,
  scopeDims,
  scopeDimensions,
  showRawScope,
  onChangeScope,
  onChangeDimension,
  onToggleRawScope,
  canPreviewFuture,
  allowFuture,
  onChangeAllowFuture,
  onResetScope,
  activeFilterCount,
  isDisabled = false,
}: ChatScopePopoverProps) {
  const hasActiveFilter = activeFilterCount > 0 || allowFuture;
  const activeTotal = activeFilterCount + (allowFuture ? 1 : 0);
  const triggerLabel = hasActiveFilter
    ? `Lọc phạm vi 6 chiều (${activeTotal} đang bật)`
    : "Lọc phạm vi 6 chiều";

  return (
    <Popover
      label="Bộ lọc phạm vi 6 chiều"
      placement="above"
      alignment="start"
      presentation="adaptive"
      width={460}
      padding={4}
      isEnabled={!isDisabled}
      content={
        <VStack gap={3}>
          <HStack justify="between" align="center" gap={2}>
            <Text weight="semibold">Phạm vi tra cứu (6 chiều)</Text>
            {hasActiveFilter && (
              <Button
                label="Đặt lại mặc định"
                variant="ghost"
                size="sm"
                onClick={onResetScope}
              />
            )}
          </HStack>

          <Switch
            label="Nhập mã phạm vi thô"
            size="sm"
            value={showRawScope}
            onChange={(checked) => onToggleRawScope(checked)}
          />

          {showRawScope ? (
            <TextInput
              label="Chuỗi mã phạm vi 6 chiều"
              value={scope}
              onChange={(val) => onChangeScope(val)}
              placeholder={defaultScope}
            />
          ) : (
            <Grid columns={{ minWidth: 180 }} gap={2} data-testid="scope-grid">
              {scopeDimensions.map((dim) => {
                const currentVal = scopeDims[dim.key] ?? dim.defaultValue;
                const hasCurrent = dim.options.some((opt) => opt.value === currentVal);
                const options = hasCurrent
                  ? dim.options
                  : [...dim.options, { value: currentVal, label: formatScopeValueVi(currentVal) }];
                return (
                  <Selector
                    key={dim.key}
                    label={dim.label}
                    size="sm"
                    options={options}
                    value={currentVal}
                    onChange={(nextVal) => {
                      if (nextVal) {
                        onChangeDimension(dim.key, nextVal);
                      }
                    }}
                  />
                );
              })}
            </Grid>
          )}

          {canPreviewFuture && (
            <>
              <Divider />
              <Switch
                label="Xem trước chính sách sắp hiệu lực"
                description="Chỉ áp dụng cho Quản trị viên, Quản trị tri thức và Chủ sở hữu chính sách."
                size="sm"
                value={allowFuture}
                onChange={(checked) => onChangeAllowFuture(checked)}
              />
            </>
          )}
        </VStack>
      }
    >
      <span className="ckpa-chat-tool-slot" style={{ position: "relative" }}>
        <IconButton
          icon={<Icon icon={SlidersIcon} size="sm" />}
          variant={hasActiveFilter ? "secondary" : "ghost"}
          size="sm"
          className="ckpa-touch-target"
          label={triggerLabel}
          tooltip={triggerLabel}
          isDisabled={isDisabled}
          data-testid="chat-scope-popover-trigger"
        />
        {hasActiveFilter && (
          <span
            aria-hidden="true"
            className="ckpa-mono tabular-nums"
            style={{
              position: "absolute",
              top: -2,
              right: -2,
              minWidth: 18,
              height: 18,
              paddingInline: 4,
              borderRadius: 999,
              backgroundColor: "var(--ckpa-accent)",
              color: "var(--ckpa-on-accent)",
              fontSize: 12,
              lineHeight: "18px",
              fontWeight: 700,
              textAlign: "center",
              pointerEvents: "none",
            }}
          >
            {activeTotal}
          </span>
        )}
      </span>
    </Popover>
  );
}

export default ChatScopePopover;
