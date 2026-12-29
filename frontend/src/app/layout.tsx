import "./globals.css";

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import AppShell from "../components/AppShell";
import AstryxProviders from "../components/AstryxProviders";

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
    <html lang="vi">
      <body>
        <AstryxProviders>
          <AppShell>{children}</AppShell>
        </AstryxProviders>
      </body>
    </html>
  );
}
