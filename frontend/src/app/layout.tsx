import type { Metadata, Viewport } from "next";
import { Archivo } from "next/font/google";
import type { ReactNode } from "react";
import "./globals.css";

const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--font-archivo", display: "swap" });

export const metadata: Metadata = {
  title: "Grok Bot",
  description: "Solana memecoin paper-trading bot",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#101a30",
  colorScheme: "dark",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`h-full antialiased ${archivo.variable}`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
