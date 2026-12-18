import type { Metadata, Viewport } from "next";
import { IBM_Plex_Sans } from "next/font/google";
import type { ReactNode } from "react";
import "./globals.css";

const plex = IBM_Plex_Sans({ subsets: ["latin"], weight: ["300", "400", "500", "600"], variable: "--font-plex", display: "swap" });

export const metadata: Metadata = {
  title: "Grok Bot",
  description: "Solana memecoin paper-trading bot",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#12151b",
  colorScheme: "dark",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`h-full antialiased ${plex.variable}`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
