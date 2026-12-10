import type { Metadata } from "next";
import { Montserrat, Poppins } from "next/font/google";
import "./globals.css";

import { AppFrame } from "@/components/app/app-frame";
import { SessionProvider } from "@/lib/session";

/** Two faces, self-hosted by next/font so the first paint is already in them
 *  rather than reflowing out of a system fallback.
 *
 *  Montserrat for everything that is read: labels, tables, paragraphs.
 *  Poppins for headings, where its rounder, heavier letters give a title
 *  weight without needing size. The body's CSS variable keeps its old name so
 *  no component has to change.
 */
// next/font reads these at build time, so every value is written out in
// full: a shared constant for the fallbacks is refused.
const body = Montserrat({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
  fallback: ["ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
});

// Poppins is not a variable font, so the weights headings use are named.
const heading = Poppins({
  variable: "--font-poppins",
  weight: ["500", "600", "700"],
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
    <html lang="en" className={`${body.variable} ${heading.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">
        <SessionProvider>
          <AppFrame>{children}</AppFrame>
        </SessionProvider>
      </body>
    </html>
  );
}
