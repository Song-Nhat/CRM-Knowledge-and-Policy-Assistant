import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

export default function NotFound() {
  return (
    <Center padding={6}>
      <Card maxWidth={600} width="100%" padding={6} className="ckpa-precision-card">
        <VStack gap={4}>
          <HStack gap={2} align="center">
            <Badge variant="info" label="404 · Không tìm thấy trang" />
          </HStack>
          <VStack gap={2}>
            <Heading level={1}>Đường dẫn bạn yêu cầu không tồn tại</Heading>
            <Text as="p" color="secondary">
              Liên kết có thể đã thay đổi hoặc nhập chưa đúng. Bạn có thể quay lại khu vực Tra cứu
              chính sách, mở Kho nguồn hoặc xem danh sách Chuyển xử lý.
            </Text>
          </VStack>
          <HStack gap={2} wrap="wrap">
            <Button label="Tra cứu chính sách" variant="primary" href="/chat" />
            <Button label="Kho nguồn" variant="secondary" href="/evidence" />
            <Button label="Chuyển xử lý" variant="secondary" href="/referrals" />
          </HStack>
        </VStack>
      </Card>
    </Center>
  );
}
