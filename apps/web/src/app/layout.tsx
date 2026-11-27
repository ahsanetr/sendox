import type { Metadata } from "next";
import { Plus_Jakarta_Sans } from "next/font/google";
import "./globals.css";

import { AppFrame } from "@/components/app/app-frame";
import { SessionProvider } from "@/lib/session";

/** Plus Jakarta Sans, loaded self-hosted by next/font so the first paint is
 *  already in the right face rather than reflowing out of a system fallback.
 *
 *  Replaces Inter. Inter is the default every generated interface reaches for,
 *  and on a screen that is mostly small type and numbers it reads as nothing in
 *  particular. Jakarta has more character in the letterforms at the same
 *  legibility, and its heavier weights hold a 29px heading without looking
 *  inflated. The CSS variable keeps its old name so no component has to change.
 */
const sans = Plus_Jakarta_Sans({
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
