"use client";

import { Check, CircleAlert, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

/** What an agent is doing, and how it ended.
 *
 *  Half a minute of a disabled button and no other signal reads as a hung
 *  page, and the first thing anyone does with a hung page is press the
 *  button again. Building an email takes two minutes and more, which is
 *  long enough to assume something broke.
 *
 *  **The timings are an estimate and the caption says so.** Both endpoints
 *  are one blocking request with nothing streaming back, so the stages
 *  advance on a clock rather than on anything observed. A bar that implies
 *  it is watching something it cannot see is a worse lie than no bar. The
 *  durations come from the median of recent runs.
 *
 *  It stays after the request ends, because the end is the part worth
 *  reading: what was produced, or what went wrong and at which stage.
 *  Vanishing on completion is what makes a failure look like nothing
 *  happening.
 */

export type Stage = { label: string; detail: string; seconds: number };

export type Outcome =
  | { status: "running" }
  | { status: "done"; summary: string }
  | { status: "failed"; error: string };

/** `copywriter.write`: retrieve, assemble, generate, check. The model call
 *  is twenty-five of the thirty-odd seconds and the rest is noise. */
export const WRITING: Stage[] = [
  {
    label: "Reading your brand",
    detail: "Your answers, your storefront, your catalogue",
    seconds: 3,
  },
  {
    label: "Assembling the prompt",
    detail: "Only what fits the budget, the rest trimmed",
    seconds: 2,
  },
  {
    label: "Writing",
    detail: "Subject lines, preheader, body, call to action",
    seconds: 25,
  },
  {
    label: "Checking what it claimed",
    detail: "Every product and price against your catalogue",
    seconds: 4,
  },
];

/** The composer. Two model calls dominate: designing and then writing into
 *  the slots the design declared. A rejected design adds another of each,
 *  which is why this one overruns more often than writing does. */
export const BUILDING: Stage[] = [
  {
    label: "Reading the brief",
    detail: "Goal, offer, urgency, audience, tone",
    seconds: 7,
  },
  {
    label: "Choosing references",
    detail: "Six designs, picked to differ from each other",
    seconds: 2,
  },
  {
    label: "Designing",
    detail: "Sections, what each is for, what it borrows",
    seconds: 65,
  },
  {
    label: "Writing the copy",
    detail: "Into the slots the design asked for",
    seconds: 55,
  },
  {
    label: "Building the email",
    detail: "Blocks to MJML, checked, measured",
    seconds: 6,
  },
];

export function AgentProgress({
  stages,
  outcome,
}: {
  stages: Stage[];
  outcome: Outcome;
}) {
  const [elapsed, setElapsed] = useState(0);
  const running = outcome.status === "running";

  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    const timer = window.setInterval(
      () => setElapsed((Date.now() - started) / 1000),
      250,
    );
    return () => window.clearInterval(timer);
  }, [running]);

  const total = stages.reduce((sum, stage) => sum + stage.seconds, 0);

  // While running, the last stage is never completed by the clock: the
  // request is still open, so the most we know is that we are inside it.
  let current = 0;
  let spent = 0;
  for (const [index, stage] of stages.entries()) {
    if (elapsed >= spent + stage.seconds && index < stages.length - 1) {
      spent += stage.seconds;
      current = index + 1;
    }
  }

  const failed = outcome.status === "failed";
  const done = outcome.status === "done";
  const fraction = done || failed ? 1 : Math.min(elapsed / total, 0.97);
  const overrunning = running && elapsed > total;

  return (
    <div
      role="status"
      aria-live="polite"
      className={`mt-3 rounded-lg border p-3 ${
        failed
          ? "border-destructive-soft bg-destructive-soft/40"
          : "border-border bg-surface-sunken/60"
      }`}
    >
      <div
        className="h-1 w-full overflow-hidden rounded-full bg-border"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(fraction * 100)}
        aria-label="Progress"
      >
        <div
          className={`h-full rounded-full transition-[width] duration-500 ease-linear ${
            failed ? "bg-destructive" : "bg-primary"
          }`}
          style={{ width: `${Math.max(fraction * 100, 4)}%` }}
        />
      </div>

      <ol className="mt-3 flex flex-col gap-1.5">
        {stages.map((stage, index) => {
          // On success every stage is finished. On failure the one it was
          // in is marked, because "it failed somewhere" is not useful.
          const complete = done || index < current;
          const broke = failed && index === current;
          const active = running && index === current;
          return (
            <li
              key={stage.label}
              className="flex items-start gap-2 text-[0.8125rem]"
            >
              <span className="mt-[3px] grid size-[14px] shrink-0 place-items-center">
                {broke ? (
                  <CircleAlert
                    className="size-3.5 text-destructive"
                    aria-hidden
                  />
                ) : complete ? (
                  <Check
                    className="size-3.5 text-primary"
                    aria-hidden
                    strokeWidth={3}
                  />
                ) : active ? (
                  <Loader2
                    className="size-3.5 animate-spin text-primary motion-reduce:animate-none"
                    aria-hidden
                  />
                ) : (
                  <span
                    className="size-[7px] rounded-full bg-input"
                    aria-hidden
                  />
                )}
              </span>
              <span
                className={
                  broke
                    ? "text-destructive-soft-foreground"
                    : complete || active
                      ? "text-foreground"
                      : "text-muted-foreground"
                }
              >
                <span className={active || broke ? "font-medium" : ""}>
                  {stage.label}
                </span>
                {active && (
                  <span className="text-muted-foreground">
                    {" "}
                    — {stage.detail}
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ol>

      {failed ? (
        <p className="mt-2.5 text-[0.8125rem] leading-relaxed text-pretty text-destructive-soft-foreground">
          {outcome.error}
        </p>
      ) : done ? (
        <p className="mt-2.5 text-[0.8125rem] font-medium text-foreground">
          {outcome.summary}
        </p>
      ) : (
        <p className="mt-2.5 text-xs text-muted-foreground">
          {overrunning
            ? "Taking longer than usual. Still working — the model has not come back yet."
            : "Roughly how long each part takes. The agent does not report progress, so these are estimates."}
        </p>
      )}
    </div>
  );
}
