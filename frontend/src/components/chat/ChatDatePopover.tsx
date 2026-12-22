"use client";

import { Button } from "@astryxdesign/core/Button";
import { DateInput } from "@astryxdesign/core/DateInput";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Popover } from "@astryxdesign/core/Popover";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { formatVnDate, toIsoDateString } from "../../lib/format";
import { CalendarIcon } from "../icons";

export interface ChatDatePopoverProps {
  governingDate: string;
  onChangeGoverningDate: (nextDate: string) => void;
  isDisabled?: boolean;
}

/**
 * Progressive-disclosure governing date picker (Asia/Ho_Chi_Minh · UTC+7) for /chat.
 */
export function ChatDatePopover({
  governingDate,
  onChangeGoverningDate,
  isDisabled = false,
}: ChatDatePopoverProps) {
  const hasCustomDate = Boolean(governingDate.trim());
  const triggerLabel = hasCustomDate
    ? `Ngày hiệu lực: ${formatVnDate(governingDate)} (UTC+7)`
    : "Chọn ngày hiệu lực (UTC+7)";

  return (
    <Popover
      label="Chọn ngày hiệu lực áp dụng"
      placement="above"
      alignment="start"
      presentation="adaptive"
      width={320}
      padding={4}
      isEnabled={!isDisabled}
      content={
        <VStack gap={3}>
          <HStack justify="between" align="center" gap={2}>
            <HStack align="center" gap={1.5}>
              <Text weight="semibold">Ngày hiệu lực áp dụng</Text>
              <InfoTip
                className="ckpa-touch-target"
                style={{ padding: 4 }}
                label="Giải thích ngày hiệu lực áp dụng"
                content="Tính theo múi giờ Việt Nam (Asia/Ho_Chi_Minh · UTC+7). Bỏ trống để tra cứu quy định đang hiệu lực hôm nay; chọn ngày quá khứ để đối chiếu lịch sử."
              />
            </HStack>
            {hasCustomDate && (
              <Button
                label="Hôm nay"
                variant="ghost"
                size="sm"
                onClick={() => onChangeGoverningDate("")}
              />
            )}
          </HStack>

          <DateInput
            label="Ngày hiệu lực (UTC+7)"
            value={toIsoDateString(governingDate)}
            onChange={(val) => onChangeGoverningDate(val ?? "")}
            hasClear
            placeholder="Mặc định: hôm nay (VN)"
          />

          <Text type="supporting" color="secondary">
            Múi giờ chuẩn: Asia/Ho_Chi_Minh (UTC+7). Chọn ngày quá khứ sẽ gắn nhãn Tra cứu lịch sử.
          </Text>
        </VStack>
      }
    >
      <span className="ckpa-chat-tool-slot">
        <IconButton
          icon={<Icon icon={CalendarIcon} size="sm" />}
          variant={hasCustomDate ? "secondary" : "ghost"}
          size="sm"
          className="ckpa-touch-target"
          label={triggerLabel}
          tooltip={triggerLabel}
          isDisabled={isDisabled}
          data-testid="chat-date-popover-trigger"
        />
      </span>
    </Popover>
  );
}

export default ChatDatePopover;
