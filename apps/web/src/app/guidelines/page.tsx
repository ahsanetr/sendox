"use client";

import { BrandGuidelines } from "@/components/guidelines/brand-guidelines";

/** Brand guidelines: how this brand's emails look.
 *
 *  Its own screen rather than another section on Brand. Brand is what Sendox
 *  knows and where it learned it — a page to read. This is a page to decide
 *  on, with a preview that has to stay in view while the decisions are made,
 *  and it would have been the fifth section of a page that already scrolls.
 *
 *  The page header lives inside the component, because its one action —
 *  reading the website again — needs the state the component holds.
 */
export default function GuidelinesPage() {
  return <BrandGuidelines />;
}
