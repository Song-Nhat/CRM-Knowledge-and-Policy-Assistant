"use client";

/**
 * ThresholdCheckPopover (T019) — Deterministic numeric verifier calling
 * POST /api/v1/policy/threshold-check outside the LLM (OPS 04, Principle I).
 */

import { useEffect, useState, type FormEvent } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { Popover } from "@astryxdesign/core/Popover";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";

import { checkPolicyThreshold, formatApiError } from "../../lib/api";
import { normalizeVi } from "../../lib/format";
import type { ComparisonOperator, ThresholdCheckResponse } from "../../types/answer";

export interface ThresholdPreset {
  fieldName?: string;
  operator: ComparisonOperator;
  thresholdValue: string;
  unit?: string | null;
  currency?: string | null;
}

export interface ThresholdCheckPopoverProps {
  preset?: ThresholdPreset | null;
  isOpen?: boolean;
  onOpenChange?: (isOpen: boolean) => void;
  triggerVariant?: "button" | "icon";
}

const OPERATOR_OPTIONS: { value: ComparisonOperator; label: string }[] = [
  { value: "<=", label: "Nhỏ hơn hoặc bằng (<=)" },
  { value: "<", label: "Nhỏ hơn (<)" },
  { value: ">=", label: "Lớn hơn hoặc bằng (>=)" },
  { value: ">", label: "Lớn hơn (>)" },
  { value: "==", label: "Bằng (==)" },
  { value: "between", label: "Trong khoảng (low;high)" },
  { value: "in", label: "Thuộc danh sách (a;b;c)" },
  { value: "required", label: "Bắt buộc có giá trị (required)" },
];

function getThresholdPlaceholder(operator: ComparisonOperator): string {
  if (operator === "between") return "Ví dụ: 10;15 (thấp;cao)";
  if (operator === "in") return "Ví dụ: 5;10;15";
  if (operator === "required") return "Ví dụ: 1";
  return "Ví dụ: 15";
}

export function ThresholdCheckPopover({
  preset,
  isOpen,
  onOpenChange,
  triggerVariant = "button",
}: ThresholdCheckPopoverProps) {
  const [operator, setOperator] = useState<ComparisonOperator>(preset?.operator ?? "<=");
  const [actualValue, setActualValue] = useState("");
  const [thresholdValue, setThresholdValue] = useState(preset?.thresholdValue ?? "");
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<ThresholdCheckResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!preset) return;
    setOperator(preset.operator);
    setThresholdValue(preset.thresholdValue);
    setResult(null);
    setError(null);
  }, [preset]);

  async function handleCheck(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    const trimmedActual = actualValue.trim();
    const trimmedThreshold = thresholdValue.trim();
    if (!trimmedActual) {
      setError("Vui lòng nhập giá trị thực tế cần kiểm tra.");
      return;
    }
    if (!trimmedThreshold && operator !== "required") {
      setError("Vui lòng nhập giá trị ngưỡng theo quy định.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setResult(null);
    try {
      const response = await checkPolicyThreshold({
        operator,
        actual_value: trimmedActual,
        threshold_value: trimmedThreshold || "required",
      });
      setResult(response);
    } catch (err) {
      setError(formatApiError(err, "Không thể thực hiện kiểm tra ngưỡng."));
    } finally {
      setSubmitting(false);
    }
  }

  function handleReset() {
    setOperator(preset?.operator ?? "<=");
    setActualValue("");
    setThresholdValue(preset?.thresholdValue ?? "");
    setResult(null);
    setError(null);
  }

  const unitLabel =
    preset?.unit && preset?.currency && preset.unit !== preset.currency
      ? `${preset.unit} ${preset.currency}`
      : (preset?.unit ?? preset?.currency ?? "");

  const popoverContent = (
    <VStack as="form" onSubmit={handleCheck} gap={3} data-testid="threshold-check-form">
      <HStack justify="between" align="center" gap={2}>
        <Heading level={4}>Kiểm tra ngưỡng</Heading>
        <InfoTip
          label="Thông tin kiểm tra ngưỡng xác định"
          content="Phép so sánh được tính toán chính xác bằng mã nguồn tại máy chủ (0% LLM, OPS 04). Dùng dấu chấm phẩy (;) cho toán tử trong khoảng hoặc danh sách."
        />
      </HStack>

      {preset?.fieldName && (
        <HStack gap={1.5} wrap="wrap" align="center">
          <Token label={normalizeVi(preset.fieldName)} size="sm" color="blue" />
          {unitLabel && <Token label={normalizeVi(unitLabel)} size="sm" />}
        </HStack>
      )}

      <Selector
        label="Toán tử so sánh"
        size="sm"
        options={OPERATOR_OPTIONS}
        value={operator}
        onChange={(val) => {
          setOperator(val as ComparisonOperator);
          setResult(null);
          setError(null);
        }}
        width="100%"
      />

      <TextInput
        label={unitLabel ? `Giá trị thực tế (${normalizeVi(unitLabel)})` : "Giá trị thực tế"}
        size="sm"
        value={actualValue}
        onChange={(val) => setActualValue(val)}
        placeholder="Ví dụ: 12.5"
        hasClear
      />

      <TextInput
        label={unitLabel ? `Giá trị ngưỡng (${normalizeVi(unitLabel)})` : "Giá trị ngưỡng"}
        size="sm"
        value={thresholdValue}
        onChange={(val) => setThresholdValue(val)}
        placeholder={getThresholdPlaceholder(operator)}
        hasClear
      />

      <HStack justify="between" align="center" gap={2}>
        <Button
          type="button"
          label="Đặt lại"
          variant="ghost"
          size="sm"
          onClick={handleReset}
        />
        <Button
          type="submit"
          label={submitting ? "Đang tính..." : "Kiểm tra ngưỡng"}
          variant="primary"
          size="sm"
          isLoading={submitting}
          isDisabled={submitting || !actualValue.trim()}
        />
      </HStack>

      {error && (
        <Banner
          status="error"
          collapsible={false}
          role="alert"
          title="Dữ liệu kiểm tra không hợp lệ"
          description={error}
        />
      )}

      {result && (
        <Banner
          status={result.satisfied ? "success" : "warning"}
          collapsible={false}
          role="status"
          data-testid="threshold-check-result"
          title={result.satisfied ? "Đạt ngưỡng cho phép" : "Vượt hoặc không đạt ngưỡng"}
          description={
            <HStack gap={1.5} wrap="wrap" align="center">
              <Text type="supporting">Biểu thức:</Text>
              <Code>
                {String(result.actual_value)} {result.operator} {result.threshold_value}
              </Code>
            </HStack>
          }
        />
      )}
    </VStack>
  );

  return (
    <Popover
      label="Kiểm tra ngưỡng định lượng"
      placement="below"
      alignment="end"
      width={360}
      padding={4}
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      content={popoverContent}
    >
      {triggerVariant === "icon" ? (
        <IconButton
          label="Kiểm tra ngưỡng định lượng"
          tooltip="Kiểm tra ngưỡng định lượng (0% LLM)"
          icon={<Icon icon="wrench" />}
          variant="secondary"
          size="sm"
          data-testid="threshold-check-trigger"
        />
      ) : (
        <Button
          label="Kiểm tra ngưỡng"
          variant="secondary"
          size="sm"
          icon={<Icon icon="wrench" size="sm" />}
          data-testid="threshold-check-trigger"
        />
      )}
    </Popover>
  );
}

export default ThresholdCheckPopover;
