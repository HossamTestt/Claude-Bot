import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "GROK BOT Terminal",
  description: "Autonomous Solana AI trading terminal",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#03060f",
  colorScheme: "dark",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">{children}</body>
    </html>
  );
}
