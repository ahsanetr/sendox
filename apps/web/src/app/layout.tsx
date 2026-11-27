import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

import { AppFrame } from "@/components/app/app-frame";
import { SessionProvider } from "@/lib/session";

/** Inter, as the approved design specifies — loaded self-hosted by next/font
 *  so the first paint is already in the right face rather than reflowing out of
 *  a system fallback. */
const sans = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
  fallback: ["ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
});

export const metadata: Metadata = {
  title: "Sendox",
  description: "AI-native marketing for Shopify brands",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${sans.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">
        <SessionProvider>
          <AppFrame>{children}</AppFrame>
        </SessionProvider>
      </body>
    </html>
  );
}
