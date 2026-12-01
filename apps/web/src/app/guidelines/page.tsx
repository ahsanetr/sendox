"use client";

import { BrandGuidelines } from "@/components/guidelines/brand-guidelines";
import { PageHeader } from "@/components/app/page-header";

/** Brand guidelines: how this brand's emails look.
 *
 *  Its own screen rather than another section on Brand. Brand is what Sendox
 *  knows and where it learned it — a page to read. This is a page to decide
 *  on, with a preview that has to stay in view while the decisions are made,
 *  and it would have been the fifth section of a page that already scrolls.
 */
export default function GuidelinesPage() {
  return (
    <>
      <PageHeader
        title="Brand guidelines"
        description="Your logo, colours, fonts and buttons. Every email Sendox designs for you follows them."
      />
      <BrandGuidelines />
    </>
  );
}
