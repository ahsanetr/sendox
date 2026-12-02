import type { Metadata } from "next";

import Link from "next/link";

import { snapshot } from "@/lib/progress";

import { Meter, ProgressTabs } from "./tabs";

function longDate(iso: string): string {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** A public, honest view of how far the project has got.
 *
 *  Server-rendered at build time and entirely static. No session, no API call,
 *  no polling — the backend runs on a laptop behind a tunnel, and a progress
 *  page that shows a spinner whenever that laptop is asleep is worse than no
 *  page. Everything here is baked into the HTML at build.
 *
 *  Numbers come from `docs/BUILD-PLAN.md`, weighted by the plan's own week
 *  estimates rather than counting phases equally, because the phases run from
 *  one week to three and a flat count would flatter the short ones.
 */

export const metadata: Metadata = {
  title: "Sendox — progress",
  description:
    "What is built, what is not, and how much of the plan remains. Final year project, COMSATS University Islamabad.",
};

export default function ProgressPage() {
  const {
    updated,
    percent,
    weeksBuilt,
    weeksPlanned,
    releases,
    modules: all,
    counts,
    designTrack,
    designAgent,
    pipeline,
    deployment,
    changelog,
  } = snapshot();

  return (
    <main className="mx-auto min-h-screen w-full max-w-[52rem] px-6 py-14 sm:px-8 sm:py-20">
      <header className="flex flex-col gap-3">
        <div className="flex items-center gap-2.5">
          <span
            aria-hidden
            className="grid size-8 place-items-center rounded-lg bg-primary"
          >
            <svg
              viewBox="0 0 24 24"
              className="size-4"
              fill="none"
              stroke="var(--primary-foreground)"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="m22 2-7 20-4-9-9-4Z" />
              <path d="M22 2 11 13" />
            </svg>
          </span>
          <span className="text-lg font-bold tracking-[-0.02em]">Sendox</span>
        </div>
        <h1 className="text-[2.25rem] leading-[1.1] font-extrabold tracking-[-0.035em] text-balance sm:text-[2.75rem]">
          How far along it is
        </h1>
        <p className="max-w-[46ch] leading-relaxed text-pretty text-subtle-foreground">
          An AI marketing platform for Shopify brands, built as a final year
          project at COMSATS University Islamabad. This page is generated from
          the build plan, so it cannot flatter the work.
        </p>
        <p className="text-[0.8125rem] text-muted-foreground">
          Last updated <time dateTime={updated}>{longDate(updated)}</time>
          <span aria-hidden> · </span>
          <a href="/progress.json" className="prose-link font-medium">
            the same data as JSON
          </a>
        </p>
      </header>

      <section aria-labelledby="overall" className="mt-12">
        <h2 id="overall" className="sr-only">
          Overall
        </h2>
        <div className="flex items-end justify-between gap-4">
          <p className="tabular text-[3.5rem] leading-none font-extrabold tracking-[-0.04em]">
            {percent}%
          </p>
          <p className="pb-1.5 text-right text-[0.8125rem] leading-snug text-muted-foreground">
            <span className="tabular">{weeksBuilt}</span> of{" "}
            <span className="tabular">{weeksPlanned.toFixed(0)}</span> planned
            weeks
            <br />
            delivered and verified
          </p>
        </div>
        <Meter fraction={weeksBuilt / weeksPlanned} tall />
      </section>

      <ProgressTabs
        releases={releases}
        modules={all}
        counts={counts}
        designTrack={designTrack}
        designAgent={designAgent}
        pipeline={pipeline}
        deployment={deployment}
        changelog={changelog}
      />

      <footer className="mt-14 border-t border-border pt-5 text-[0.8125rem] text-muted-foreground">
        <p className="text-pretty">
          Percentages are weighted by the plan&rsquo;s own week estimates, not
          by counting phases equally. A partly-finished phase counts for half.
        </p>
        <p className="mt-2">
          <a
            href="https://github.com/ahsanetr/sendox"
            className="prose-link font-medium"
          >
            Source on GitHub
          </a>
          <span aria-hidden> · </span>
          <Link href="/" className="prose-link font-medium">
            Sign in
          </Link>
        </p>
      </footer>
    </main>
  );
}
