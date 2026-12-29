import type { Metadata } from "next";
import "./globals.css";
import { ServiceWorker } from '@/components/ServiceWorker';

export const metadata: Metadata = {
  title: "Latch",
  description: "Check your Victorian lease",
  manifest: '/manifest.webmanifest',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en-AU" translate="no">
      <body><ServiceWorker/>{children}</body>
    </html>
  );
}
