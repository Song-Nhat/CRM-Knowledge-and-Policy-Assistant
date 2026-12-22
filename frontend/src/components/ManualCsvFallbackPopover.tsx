"use client";

import { useRef, useState } from "react";

import { Banner } from "@astryxdesign/core/Banner";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Popover } from "@astryxdesign/core/Popover";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

import { downloadManualCsvFallback, formatApiError } from "../lib/api";
import { triggerBlobDownload } from "../lib/format";
import type { ManualCsvFallbackDataset } from "../types/answer";
import { BookIcon } from "./icons";

interface FallbackDatasetOption {
  dataset: ManualCsvFallbackDataset;
  label: string;
  description: string;
}

const FALLBACK_DATASETS: FallbackDatasetOption[] = [
  {
    dataset: "passages",
    label: "Đoạn văn chính sách (passages.csv)",
    description: "Toàn bộ đoạn văn bản đang hiệu lực đã lọc theo quyền RBAC.",
  },
  {
    dataset: "critical_fields",
    label: "Trường trọng yếu (critical_fields.csv)",
    description: "Bảng ngưỡng, hạn mức và thẩm quyền xác định theo phiên bản.",
  },
  {
    dataset: "passages_template",
    label: "Mẫu CSV đoạn văn (passages_template.csv)",
    description: "Tệp mẫu chuẩn cột để đối chiếu hoặc chuẩn bị dữ liệu dự phòng.",
  },
  {
    dataset: "critical_fields_template",
    label: "Mẫu CSV trường trọng yếu (critical_fields_template.csv)",
    description: "Tệp mẫu chuẩn cột cho bảng thông số định lượng.",
  },
];

function formatBytes(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  return `${(sizeBytes / 1024).toFixed(1)} KB`;
}

export function ManualCsvFallbackPopover() {
  const [isOpen, setIsOpen] = useState(false);
  const [downloading, setDownloading] = useState<ManualCsvFallbackDataset | null>(null);
  const [downloadedDataset, setDownloadedDataset] = useState<ManualCsvFallbackDataset | null>(null);
  const [successNote, setSuccessNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const downloadingRef = useRef(false);

  async function handleDownload(dataset: ManualCsvFallbackDataset) {
    if (downloadingRef.current) return;
    downloadingRef.current = true;
    setDownloading(dataset);
    setError(null);
    setSuccessNote(null);
    try {
      const result = await downloadManualCsvFallback(dataset);
      triggerBlobDownload(result.blob, result.filename);
      setDownloadedDataset(dataset);
      setSuccessNote(`Đã tải ${result.filename} (${formatBytes(result.sizeBytes)}).`);
    } catch (err) {
      setError(formatApiError(err, "Không thể tải tệp CSV dự phòng. Vui lòng thử lại."));
    } finally {
      downloadingRef.current = false;
      setDownloading(null);
    }
  }

  return (
    <Popover
      label="Tài liệu dự phòng CSV (OPS 05)"
      closeButtonLabel="Đóng hộp thoại tài liệu dự phòng"
      placement="below"
      alignment="end"
      width={360}
      padding={3}
      isOpen={isOpen}
      onOpenChange={setIsOpen}
      content={
        <VStack gap={3} data-testid="manual-csv-fallback-popover">
          <VStack gap={1}>
            <Text type="label" weight="semibold">
              Tài liệu dự phòng CSV (OPS 05)
            </Text>
            <Text type="supporting" color="secondary">
              Tải tệp CSV thực đã lọc theo quyền RBAC khi hệ thống tạm khóa hoặc bảo trì (08:00–17:00
              giờ Việt Nam).
            </Text>
          </VStack>

          <List density="compact" hasDividers edge="flush">
            {FALLBACK_DATASETS.map((item) => {
              const isBusy = downloading === item.dataset;
              const isDone = downloadedDataset === item.dataset && !isBusy;
              return (
                <ListItem
                  key={item.dataset}
                  label={item.label}
                  description={<Text type="supporting" color="secondary">{item.description}</Text>}
                  isDisabled={downloading !== null}
                  onClick={() => void handleDownload(item.dataset)}
                  data-testid={`manual-csv-download-${item.dataset}`}
                  endContent={
                    isBusy ? (
                      <Spinner size="sm" label="Đang tải tệp CSV..." />
                    ) : isDone ? (
                      <Icon icon="check" color="success" size="sm" />
                    ) : (
                      <Icon icon="chevronRight" color="secondary" size="sm" />
                    )
                  }
                />
              );
            })}
          </List>

          {successNote && (
            <Banner
              status="success"
              collapsible={false}
              role="status"
              title="Tải tệp thành công"
              description={successNote}
            />
          )}

          {error && (
            <Banner
              status="error"
              collapsible={false}
              role="alert"
              title="Không thể tải tệp dự phòng"
              description={error}
            />
          )}
        </VStack>
      }
    >
      <IconButton
        label="Tài liệu dự phòng CSV (OPS 05)"
        tooltip="Tài liệu dự phòng CSV (OPS 05)"
        variant="ghost"
        size="sm"
        className="ckpa-touch-target"
        icon={<Icon icon={BookIcon} size="sm" />}
        data-testid="manual-csv-fallback-trigger"
      />
    </Popover>
  );
}
