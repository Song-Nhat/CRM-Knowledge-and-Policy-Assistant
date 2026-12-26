"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { InternationalizationProvider } from "@astryxdesign/core/i18n";
import viVN from "@astryxdesign/core/locales/vi-VN.generated.js";
import { Text } from "@astryxdesign/core/Text";
import { Theme } from "@astryxdesign/core/theme";
import { VStack } from "@astryxdesign/core/VStack";
import { defaultThemeSlug, themes } from "../astryx-themes";

const ASTRYX_MESSAGES = { "vi-VN": viVN };

interface GlobalErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <html lang="vi">
      <body>
        <InternationalizationProvider locale="vi-VN" messages={ASTRYX_MESSAGES}>
          <Theme theme={themes[defaultThemeSlug]}>
            <Center minHeight="100dvh" padding={6}>
              <Card maxWidth={620} width="100%" padding={6} role="alert">
                <VStack gap={4}>
                  <HStack>
                    <Badge variant="error" label="SongNhat CKPA · Chế độ an toàn (Fail-Closed)" />
                  </HStack>
                  <VStack gap={2}>
                    <Heading level={1} textWrap="balance">
                      Ứng dụng gặp sự cố không mong muốn
                    </Heading>
                    <Text as="p" color="secondary">
                      Vui lòng tải lại ứng dụng. Nếu sự cố tiếp diễn, hãy dùng Kho nguồn hoặc liên hệ
                      Quản trị viên kèm mã sự cố bên dưới.
                    </Text>
                  </VStack>
                  {error?.digest ? <Code>Mã sự cố: {error.digest}</Code> : null}
                  <HStack gap={2} wrap="wrap">
                    <Button label="Tải lại ứng dụng" variant="primary" onClick={() => reset()} />
                    <Button label="Mở Kho nguồn" variant="secondary" href="/evidence" />
                    <Button label="Về trang chính" variant="secondary" href="/" />
                  </HStack>
                </VStack>
              </Card>
            </Center>
          </Theme>
        </InternationalizationProvider>
      </body>
    </html>
  );
}
