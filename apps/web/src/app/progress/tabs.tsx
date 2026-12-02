"use client";

import { useId, useRef, useState } from "react";

import type {
  Checkpoint,
  ModuleState,
  PipelineStep,
  snapshot,
} from "@/lib/progress";

import { DesignAgentPanel } from "./design-agent";

type Snapshot = ReturnType<typeof snapshot>;

/** The five views of the build, behind tabs.
 *
 *  Stacked, this page ran to about four and a half thousand pixels, and the
 *  changelog — the part that changes most often — sat at the bottom of all of
 *  it.
 *
 *  Every panel is in the document rather than mounted when its tab is
 *  clicked. A panel that only exists after a click is a panel that is not in
 *  the page source, which costs anyone reading it without JavaScript four of
 *  the five sections. Tabs are the only thing on this page that asks the
 *  browser to do anything at all; the content is still rendered at build.
 */

const TABS = [
  { id: "releases", label: "Releases" },
  { id: "modules", label: "Modules" },
  { id: "design", label: "Design system" },
  { id: "agent", label: "Design agent" },
  { id: "pipeline", label: "Pipeline" },
  { id: "changelog", label: "Recently" },
] as const;

type TabId = (typeof TABS)[number]["id"];

export function ProgressTabs({
  releases,
  modules: all,
  counts,
  designTrack,
  designAgent,
  pipeline,
  deployment,
  changelog,
}: {
  releases: Snapshot["releases"];
  modules: Snapshot["modules"];
  counts: Snapshot["counts"];
  designTrack: Snapshot["designTrack"];
  designAgent: Snapshot["designAgent"];
  pipeline: Snapshot["pipeline"];
  deployment: Snapshot["deployment"];
  changelog: Snapshot["changelog"];
}) {
  const [active, setActive] = useState<TabId>("releases");
  const base = useId();
  const strip = useRef<HTMLDivElement>(null);

  /** Left and right move between tabs, which is what a tablist is expected to
   *  do and what a row of buttons does not do on its own. */
  function onKeyDown(event: React.KeyboardEvent) {
    const step =
      event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (step === 0) return;
    event.preventDefault();
    const index = TABS.findIndex((tab) => tab.id === active);
    const next = TABS[(index + step + TABS.length) % TABS.length];
    setActive(next.id);
    strip.current
      ?.querySelector<HTMLButtonElement>(`#${CSS.escape(`${base}-${next.id}`)}`)
      ?.focus();
  }

  return (
    <div className="mt-10">
      {/* Scrollable rather than wrapped: five labels do not fit across a
          375px screen, and a tab strip that becomes two rows stops reading
          as a strip. */}
      <div
        ref={strip}
        role="tablist"
        aria-label="What to look at"
        onKeyDown={onKeyDown}
        className="-mx-6 flex gap-1 overflow-x-auto border-b border-border px-6 [scrollbar-width:none] sm:mx-0 sm:px-0 [&::-webkit-scrollbar]:hidden"
      >
        {TABS.map((tab) => {
          const selected = tab.id === active;
          return (
            <button
              key={tab.id}
              id={`${base}-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`${base}-${tab.id}-panel`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActive(tab.id)}
              className={`-mb-px shrink-0 cursor-pointer border-b-2 px-3 py-2.5 text-[0.875rem] whitespace-nowrap transition-colors duration-200 ${
                selected
                  ? "border-primary font-semibold text-foreground"
                  : "border-transparent font-medium text-muted-foreground hover:text-foreground"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {TABS.map((tab) => (
        <div
          key={tab.id}
          id={`${base}-${tab.id}-panel`}
          role="tabpanel"
          aria-labelledby={`${base}-${tab.id}`}
          hidden={tab.id !== active}
          className="pt-6"
        >
          {tab.id === "releases" && <ReleasesPanel releases={releases} />}
          {tab.id === "modules" && <ModulesPanel all={all} counts={counts} />}
          {tab.id === "design" && <DesignPanel designTrack={designTrack} />}
          {tab.id === "agent" && <DesignAgentPanel agent={designAgent} />}
          {tab.id === "pipeline" && (
            <PipelinePanel pipeline={pipeline} deployment={deployment} />
          )}
          {tab.id === "changelog" && <ChangelogPanel changelog={changelog} />}
        </div>
      ))}
    </div>
  );
}

function ReleasesPanel({ releases }: { releases: Snapshot["releases"] }) {
  return (
    <>
      <ul className="mt-4 flex flex-col divide-y divide-border">
        {releases.map((release) => (
          <ReleaseRow key={release.id} release={release} />
        ))}
      </ul>
    </>
  );
}

function ModulesPanel({
  all,
  counts,
}: {
  all: Snapshot["modules"];
  counts: Snapshot["counts"];
}) {
  return (
    <>
      <p className="tabular mb-3 text-[0.8125rem] text-muted-foreground">
        <span className="font-semibold text-foreground">
          {counts.built} built
        </span>
        {counts.partDone > 0 && `, ${counts.partDone} part-done`} of{" "}
        {counts.total}
      </p>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        {" "}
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
    </>
  );
}

function DesignPanel({
  designTrack,
}: {
  designTrack: Snapshot["designTrack"];
}) {
  return (
    <>
      <p className="mb-1 text-xs font-semibold tracking-[0.06em] text-teal uppercase">
        {designTrack.module} · {designTrack.title}
      </p>
      <p className="mb-4 max-w-[52ch] text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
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
    </>
  );
}

function PipelinePanel({
  pipeline,
  deployment,
}: {
  pipeline: Snapshot["pipeline"];
  deployment: Snapshot["deployment"];
}) {
  return (
    <>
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
                item.state === "todo" ? "text-muted-foreground" : "font-medium"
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

      {/* Where it runs. First question a supervisor asks, and the answer
          changed on the date below — so it says which, when, and what was
          checked rather than only claiming success. */}
      <section className="mt-10 border-t border-border pt-6">
        <h3 className="text-[0.9375rem] font-semibold tracking-tight">
          Where it runs
        </h3>
        <dl className="mt-3 flex flex-wrap gap-x-8 gap-y-2 text-[0.8125rem]">
          <div>
            <dt className="text-muted-foreground">Backend</dt>
            <dd className="font-medium">{deployment.host}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Moved</dt>
            <dd className="tabular font-medium">{deployment.cutover}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Downtime</dt>
            <dd className="tabular font-medium">
              {deployment.downtime_minutes} min
            </dd>
          </div>
        </dl>
        <p className="mt-4 max-w-[52ch] text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {deployment.blurb}
        </p>
        <ul className="mt-4 flex flex-col gap-1.5">
          {deployment.verified.map((line) => (
            <li
              key={line}
              className="flex gap-2 text-[0.8125rem] text-subtle-foreground"
            >
              <span aria-hidden className="shrink-0 text-primary">
                ✓
              </span>
              <span className="text-pretty">{line}</span>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}

function ChangelogPanel({ changelog }: { changelog: Snapshot["changelog"] }) {
  return (
    <>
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
    </>
  );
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
export function Meter({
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
