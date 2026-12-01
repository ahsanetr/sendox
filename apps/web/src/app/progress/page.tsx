import type { Metadata } from "next";

import Link from "next/link";

import {
  snapshot,
  type Checkpoint,
  type ModuleState,
  type PipelineStep,
} from "@/lib/progress";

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
    pipeline,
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

      <section aria-labelledby="modules" className="mt-12">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2
            id="modules"
            className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
          >
            Functional modules
          </h2>
          <p className="tabular text-[0.8125rem] text-muted-foreground">
            <span className="font-semibold text-foreground">
              {counts.built} built
            </span>
            {counts.partDone > 0 && `, ${counts.partDone} part-done`} of{" "}
            {counts.total}
          </p>
        </div>

        {/* One column, not two. Each row now carries a sentence about what
            works, and a two-column grid of sentences is a wall. */}
        <ul className="mt-4 flex flex-col">
          {all.map((module) => (
            <li
              key={module.id}
              className="flex gap-2.5 border-b border-border py-2.5 text-[0.875rem] last:border-b-0"
            >
              <Status state={module.state} />
              <span className="tabular w-8 shrink-0 pt-px text-xs font-bold text-teal">
                {module.id}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span
                    className={
                      module.state === "todo"
                        ? "text-muted-foreground"
                        : "font-medium"
                    }
                  >
                    {module.name}
                  </span>
                  <span className="tabular ml-auto shrink-0 text-xs text-muted-foreground">
                    {module.release}
                  </span>
                </div>
                {module.works && (
                  <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
                    {module.works}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ul>

        {/* Drawn with the same component as the rows, so the legend cannot
            drift from what it explains. */}
        <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-muted-foreground">
          {(
            [
              ["done", "built"],
              ["partial", "part-done"],
              ["todo", "planned"],
            ] as const
          ).map(([state, label]) => (
            <li key={state} className="flex items-center gap-1.5">
              <Status state={state} />
              {label}
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="design" className="mt-12">
        <h2
          id="design"
          className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
        >
          {designTrack.module} · {designTrack.title}
        </h2>
        <p className="mt-2 max-w-[52ch] text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {designTrack.blurb}
        </p>
        <ol className="mt-4 flex flex-col">
          {designTrack.checkpoints.map((checkpoint) => (
            <li
              key={checkpoint.id}
              className="flex gap-2.5 border-b border-border py-2.5 text-[0.875rem] last:border-b-0"
            >
              <Status state={asModuleState(checkpoint.state)} />
              <span className="tabular w-11 shrink-0 pt-px text-xs font-bold text-teal">
                {checkpoint.id}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span
                    className={
                      checkpoint.state === "todo"
                        ? "text-muted-foreground"
                        : "font-medium"
                    }
                  >
                    {checkpoint.title}
                  </span>
                  <span className="tabular ml-auto shrink-0 text-xs text-muted-foreground">
                    {checkpoint.date
                      ? shortDate(checkpoint.date)
                      : label(checkpoint)}
                  </span>
                </div>
                {checkpoint.note && (
                  <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
                    {checkpoint.note}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="pipeline" className="mt-12">
        <h2
          id="pipeline"
          className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
        >
          The pipeline
        </h2>
        <p className="mt-2 max-w-[52ch] text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {pipeline.blurb}
        </p>
        <ol className="mt-4 flex flex-col">
          {pipeline.steps.map((item, index) => (
            <li
              key={item.step}
              className="flex items-baseline gap-2.5 border-b border-border py-2 text-[0.875rem] last:border-b-0"
            >
              <span className="tabular w-5 shrink-0 text-xs text-muted-foreground">
                {index + 1}
              </span>
              <span
                className={
                  item.state === "todo"
                    ? "text-muted-foreground"
                    : "font-medium"
                }
              >
                {item.step}
              </span>
              <span className="hidden text-[0.8125rem] text-subtle-foreground sm:inline">
                {item.note}
              </span>
              <span className="ml-auto shrink-0">
                <Badge state={item.state} />
              </span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="changelog" className="mt-12">
        <h2
          id="changelog"
          className="text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase"
        >
          Recently
        </h2>
        <ul className="mt-4 flex flex-col">
          {changelog.map((entry, index) => (
            <li
              key={`${entry.date}-${index}`}
              className="flex gap-3 border-b border-border py-2.5 text-[0.875rem] last:border-b-0"
            >
              <time
                dateTime={entry.date}
                className="tabular w-16 shrink-0 text-xs text-muted-foreground"
              >
                {shortDate(entry.date)}
              </time>
              <span className="text-pretty text-subtle-foreground">
                {entry.note}
              </span>
            </li>
          ))}
        </ul>
      </section>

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

/** Dates are written out rather than left as ISO, which reads as a machine
 *  stamp on a page meant for people. */
function longDate(iso: string): string {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

/** A checkpoint has one state more than a module does — "building" — because
 *  a checkpoint is small enough to be visibly underway. It is drawn with the
 *  module's half-filled ring, which already means exactly that. */
function asModuleState(state: Checkpoint["state"]): ModuleState {
  if (state === "done") return "done";
  if (state === "building") return "partial";
  return "todo";
}

function label(checkpoint: Checkpoint): string {
  return checkpoint.state === "building" ? "in progress" : "planned";
}

const BADGE: Record<
  PipelineStep["state"],
  { text: string; className: string }
> = {
  live: {
    text: "live",
    className: "bg-primary-wash text-primary-soft-foreground",
  },
  partial: {
    text: "partial",
    className: "bg-surface-sunken text-subtle-foreground",
  },
  building: {
    text: "building",
    className: "bg-surface-sunken text-subtle-foreground",
  },
  todo: { text: "planned", className: "text-muted-foreground" },
};

/** A word, not a colour. The pipeline has four states and four shades of the
 *  same green would be unreadable to anyone who cannot separate them. */
function Badge({ state }: { state: PipelineStep["state"] }) {
  const { text, className } = BADGE[state];
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-[0.6875rem] font-semibold ${className}`}
    >
      {text}
    </span>
  );
}

/** Built, part-built, or not started — in that order of visual weight.
 *
 *  A filled tick for done, a half-filled ring for partial, an empty ring for
 *  planned. Shape carries the meaning as well as colour, so the page still
 *  reads correctly in greyscale or to anyone who cannot separate the greens. */
function Status({ state }: { state: ModuleState }) {
  if (state === "done") {
    return (
      <span
        aria-label="built"
        className="mt-0.5 grid size-[0.9375rem] shrink-0 place-items-center rounded-full bg-primary"
      >
        <svg
          viewBox="0 0 24 24"
          className="size-2.5"
          fill="none"
          stroke="var(--primary-foreground)"
          strokeWidth="4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M20 6 9 17l-5-5" />
        </svg>
      </span>
    );
  }
  if (state === "partial") {
    return (
      <span
        aria-label="part-built"
        className="mt-0.5 size-[0.9375rem] shrink-0 rounded-full border-2 border-primary bg-[linear-gradient(90deg,var(--primary)_50%,transparent_50%)]"
      />
    );
  }
  return (
    <span
      aria-label="not started"
      className="mt-0.5 size-[0.9375rem] shrink-0 rounded-full border-2 border-input"
    />
  );
}

function ReleaseRow({
  release,
}: {
  release: ReturnType<typeof snapshot>["releases"][number];
}) {
  return (
    <li className="flex flex-col gap-2 py-4">
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <span className="tabular text-xs font-bold text-teal">
          R{release.id}
        </span>
        <span className="font-semibold tracking-[-0.01em]">{release.name}</span>
        <span
          className={`tabular ml-auto text-[0.8125rem] font-semibold ${
            release.percent === 0 ? "text-muted-foreground" : ""
          }`}
        >
          {release.percent}%
        </span>
      </div>
      <Meter fraction={release.percent / 100} />
      {/* The separator is dropped once the blurb wraps, which it does on a
          phone — a line that opens with a stranded "·" reads as a bullet. */}
      <p className="text-[0.8125rem] text-muted-foreground">
        <span>{release.blurb}</span>
        <span aria-hidden className="hidden sm:inline">
          {" · "}
        </span>
        <span className="tabular block sm:inline">
          {release.phasesDone} of {release.phases} phases
          {release.phasesPartial > 0 && `, ${release.phasesPartial} part-done`}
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
