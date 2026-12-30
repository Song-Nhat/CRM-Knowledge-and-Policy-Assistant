"use client";

import NextLink from "next/link";
import type { ReactNode } from "react";

import { InternationalizationProvider } from "@astryxdesign/core/i18n";
import { LayerProvider } from "@astryxdesign/core/Layer";
import { LinkProvider } from "@astryxdesign/core/Link";
import viVN from "@astryxdesign/core/locales/vi-VN.generated.js";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "../astryx-themes";

const ASTRYX_MESSAGES = { "vi-VN": viVN };
const LAYER_TOAST_CONFIG = {
  position: "bottomEnd",
  maxVisible: 4,
  inset: { bottom: 12 },
} as const;

export default function AstryxProviders({ children }: { children: ReactNode }) {
  return (
    <InternationalizationProvider locale="vi-VN" messages={ASTRYX_MESSAGES}>
      <Theme theme={themes[defaultThemeSlug]}>
        <LayerProvider toast={LAYER_TOAST_CONFIG}>
          <LinkProvider component={NextLink}>{children}</LinkProvider>
        </LayerProvider>
      </Theme>
    </InternationalizationProvider>
  );
}
