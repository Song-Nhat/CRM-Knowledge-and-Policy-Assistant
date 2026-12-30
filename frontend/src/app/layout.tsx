import "./globals.css";

import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import AppShell from "../components/AppShell";
import AstryxProviders from "../components/AstryxProviders";

const beVietnamPro = localFont({
  src: [
    { path: "../fonts/BeVietnamPro-400.woff2", weight: "400", style: "normal" },
    { path: "../fonts/BeVietnamPro-500.woff2", weight: "500", style: "normal" },
    { path: "../fonts/BeVietnamPro-600.woff2", weight: "600", style: "normal" },
    { path: "../fonts/BeVietnamPro-700.woff2", weight: "700", style: "normal" },
  ],
  display: "swap",
  variable: "--font-be-vietnam-pro",
});

const jetbrainsMono = localFont({
  src: [
    { path: "../fonts-mono/JetBrainsMono-400.woff2", weight: "400", style: "normal" },
    { path: "../fonts-mono/JetBrainsMono-500.woff2", weight: "500", style: "normal" },
    { path: "../fonts-mono/JetBrainsMono-600.woff2", weight: "600", style: "normal" },
  ],
  display: "swap",
  variable: "--font-jetbrains-mono",
});

export const dynamic = "force-dynamic";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export const metadata: Metadata = {
  title: "CKPA | CRM Knowledge & Policy Assistant",
  description: "Trợ lý tra cứu quy trình CRM nội bộ SongNhat",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="vi" className={`${beVietnamPro.variable} ${jetbrainsMono.variable}`}>
      <body>
        <AstryxProviders>
          <AppShell>{children}</AppShell>
        </AstryxProviders>
      </body>
    </html>
  );
}
