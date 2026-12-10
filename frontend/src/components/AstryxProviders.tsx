"use client";

import NextLink from "next/link";
import type { AnchorHTMLAttributes, ReactNode } from "react";

import { LayerProvider } from "@astryxdesign/core/Layer";
import { LinkProvider } from "@astryxdesign/core/Link";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "../astryx-themes";
import { ToastProvider } from "./ui/ToastProvider";

function NextLinkAdapter({
  href = "#",
  children,
  ...rest
}: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return (
    <NextLink href={href} {...rest}>
      {children}
    </NextLink>
  );
}

export default function AstryxProviders({ children }: { children: ReactNode }) {
  return (
    <Theme theme={themes[defaultThemeSlug]}>
      <LayerProvider>
        <LinkProvider component={NextLinkAdapter}>
          <ToastProvider>{children}</ToastProvider>
        </LinkProvider>
      </LayerProvider>
    </Theme>
  );
}
