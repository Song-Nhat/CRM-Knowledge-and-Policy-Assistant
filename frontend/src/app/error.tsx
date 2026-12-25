"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

interface RouteErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function RouteError({ error, reset }: RouteErrorProps) {
  return (
    <Center padding={6}>
      <Card maxWidth={640} width="100%" padding={6} role="alert">
        <VStack gap={4}>
          <HStack>
            <Badge variant="error" label="Chế độ an toàn (Fail-Closed)" />
          </HStack>
          <VStack gap={2}>
            <Heading level={1} textWrap="balance">
              Đã xảy ra sự cố hiển thị màn hình
            </Heading>
            <Text as="p" color="secondary" textWrap="pretty" style={{ maxWidth: "65ch" }}>
              Hệ thống tạm dừng hiển thị màn hình hiện tại để tránh thông tin không chính xác. Bạn
              có thể thử tải lại hoặc chuyển sang tra cứu thủ công tại Kho nguồn hoặc tạo phiếu
              Chuyển xử lý.
            </Text>
          </VStack>
          {error?.digest ? (
            <Code style={{ fontVariantNumeric: "tabular-nums" }}>
              Mã sự cố: {error.digest}
            </Code>
          ) : null}
          <HStack gap={2} wrap="wrap">
            <Button label="Thử tải lại" variant="primary" onClick={() => reset()} />
            <Button label="Mở Kho nguồn thủ công" variant="secondary" href="/evidence" />
            <Button label="Tạo phiếu Chuyển xử lý" variant="secondary" href="/referrals" />
          </HStack>
        </VStack>
      </Card>
    </Center>
  );
}
