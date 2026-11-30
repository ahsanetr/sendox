import type { Metadata } from "next";

import Link from "next/link";

import { progress, type Release } from "@/lib/progress";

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

const WORKING = [
  "Connect a Shopify store and import its customers, orders and products",
  "Read the brand's own site and catalogue, and show every source it learned from",
  "Write an email in the brand's voice, with the exact prompt behind it kept",
  "Build it into three responsive layouts that hold up in Gmail and Apple Mail",
  "Refuse to send a claim the catalogue cannot back up",
  "Authenticate a sending domain with SPF, DKIM and DMARC, and deliver through Amazon SES",
  "Count who opened it and what they clicked, with mail-provider prefetches kept separate",
];

const NEXT = [
  "Bounce and complaint handling, with one-click unsubscribe",
  "Send to a segment, with per-campaign results",
  "Flows, the campaign engine and the strategy agent",
];

export default function ProgressPage() {
  const { releases, built, planned, percent } = progress();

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
            <span className="tabular">{built.toFixed(1)}</span> of{" "}
            <span className="tabular">{planned.toFixed(0)}</span> planned weeks
            <br />
            delivered and verified
          </p>
        </div>
        <Meter fraction={built / planned} tall />
      </section>

      <section aria-labelledby="releases" className="mt-12">
        <h2
          id="releases"
          className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
        >
          By release
        </h2>
        <ul className="mt-4 flex flex-col divide-y divide-border">
          {releases.map((release) => (
            <ReleaseRow key={release.id} release={release} />
          ))}
        </ul>
      </section>

      <div className="mt-12 grid gap-10 sm:grid-cols-2">
        <section aria-labelledby="working">
          <h2
            id="working"
            className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
          >
            Working today
          </h2>
          <ul className="mt-4 flex flex-col gap-2.5">
            {WORKING.map((line) => (
              <li
                key={line}
                className="flex gap-2.5 text-[0.9375rem] leading-snug text-pretty"
              >
                <Tick />
                <span>{line}</span>
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="next">
          <h2
            id="next"
            className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
          >
            Next
          </h2>
          <ul className="mt-4 flex flex-col gap-2.5">
            {NEXT.map((line) => (
              <li
                key={line}
                className="flex gap-2.5 text-[0.9375rem] leading-snug text-pretty text-subtle-foreground"
              >
                <span
                  aria-hidden
                  className="mt-[0.5rem] size-1.5 shrink-0 rounded-full bg-input"
                />
                <span>{line}</span>
              </li>
            ))}
          </ul>
        </section>
      </div>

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

function ReleaseRow({ release }: { release: Release }) {
  const done = release.phases.filter((p) => p.state === "done").length;
  const partial = release.phases.filter((p) => p.state === "partial").length;

  return (
    <li className="flex flex-col gap-2 py-4">
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <span className="tabular text-xs font-bold text-teal">
          R{release.id}
        </span>
        <span className="font-semibold tracking-[-0.01em]">{release.name}</span>
        <span
          className={`tabular ml-auto text-[0.8125rem] font-semibold ${
            release.fraction === 0 ? "text-muted-foreground" : ""
          }`}
        >
          {Math.round(release.fraction * 100)}%
        </span>
      </div>
      <Meter fraction={release.fraction} />
      {/* The separator is dropped once the blurb wraps, which it does on a
          phone — a line that opens with a stranded "·" reads as a bullet. */}
      <p className="text-[0.8125rem] text-muted-foreground">
        <span>{release.blurb}</span>
        <span aria-hidden className="hidden sm:inline">
          {" · "}
        </span>
        <span className="tabular block sm:inline">
          {done} of {release.phases.length} phases
          {partial > 0 && `, ${partial} part-done`}
        </span>
      </p>
    </li>
  );
}

/** Growth is shown, not animated from zero: this is a static page and a bar
 *  that slides in on load reads as a loading state rather than a value. */
function Meter({
  fraction,
  tall = false,
}: {
  fraction: number;
  tall?: boolean;
}) {
  const percent = Math.round(fraction * 100);
  return (
    <div
      role="meter"
      aria-valuenow={percent}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={`${percent} percent complete`}
      className={`mt-2 w-full overflow-hidden rounded-full bg-surface-sunken ${tall ? "h-2.5" : "h-1.5"}`}
    >
      <div
        className="h-full rounded-full bg-primary"
        style={{ width: percent === 0 ? "0" : `${Math.max(percent, 2)}%` }}
      />
    </div>
  );
}

function Tick() {
  return (
    <span
      aria-hidden
      className="mt-0.5 grid size-[1.125rem] shrink-0 place-items-center rounded-full bg-primary"
    >
      <svg
        viewBox="0 0 24 24"
        className="size-3"
        fill="none"
        stroke="var(--primary-foreground)"
        strokeWidth="3.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M20 6 9 17l-5-5" />
      </svg>
    </span>
  );
}
