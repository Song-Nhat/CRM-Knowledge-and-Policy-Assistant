"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Center } from "@astryxdesign/core/Center";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

export default function HomePage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/chat");
  }, [router]);

  return (
    <Center minHeight="100%" padding={6}>
      <VStack gap={3} align="center">
        <Spinner label="Đang chuyển tới Trợ lý AI..." />
        <Text color="secondary">Đang chuyển tới không gian Tra cứu chính sách...</Text>
      </VStack>
    </Center>
  );
}
