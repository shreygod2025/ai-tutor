import type { ReactNode } from "react";
import "./globals.css";

export const metadata = {
  title: "Shiftora Tutor",
  description: "A personal AI tutor that explains, draws on a board, and checks your understanding.",
  applicationName: "Shiftora Tutor",
};

/**
 * `viewport-fit=cover` is load-bearing, not cosmetic: without it iOS Safari
 * resolves every `env(safe-area-inset-*)` to 0, and globals.css uses those to
 * keep the mic button and the end-session control clear of the home indicator.
 * `maximumScale` is deliberately absent — pinch-zoom stays available.
 */
export const viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover" as const,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
