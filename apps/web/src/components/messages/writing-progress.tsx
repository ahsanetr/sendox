"use client";

import { Check, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

/** What the agent is doing while the button says "Writing…".
 *
 *  Half a minute of a disabled button and no other signal reads as a hung
 *  page, and the first thing anyone does with a hung page is press the
 *  button again.
 *
 *  **These timings are an estimate, not telemetry.** `writeMessage` is one
 *  blocking request with nothing streaming back from it, so the stages
 *  advance on a clock. They are the stages the request genuinely goes
 *  through — `copywriter.write` retrieves, assembles, generates and then
 *  checks what it claimed — and the durations come from the median of
 *  recent runs. The caption says so, because a progress bar that implies
 *  it is watching something it cannot see is a worse lie than no bar.
 *
 *  Nothing is ever marked finished while the request is still open. If it
 *  overruns the estimate the last stage keeps spinning, which is honest:
 *  the agent is still working, we just no longer know which part.
 */

type Stage = { label: string; detail: string; seconds: number };

// Cumulative seconds are derived below; these are each stage's own share,
// taken from the median of recent runs (the model call is almost all of it).
const STAGES: Stage[] = [
  {
    label: "Reading your brand",
    detail: "Your answers, your storefront, your catalogue",
    seconds: 3,
  },
  {
    label: "Assembling the prompt",
    detail: "Only what fits the budget, with the rest trimmed",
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

const TOTAL = STAGES.reduce((sum, stage) => sum + stage.seconds, 0);

export function WritingProgress() {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(
      () => setElapsed((Date.now() - started) / 1000),
      250,
    );
    return () => window.clearInterval(timer);
  }, []);

  // The last stage is never completed by the clock: the request is still
  // open, so the most we know is that we are somewhere inside it.
  let current = 0;
  let spent = 0;
  for (const [index, stage] of STAGES.entries()) {
    if (elapsed >= spent + stage.seconds && index < STAGES.length - 1) {
      spent += stage.seconds;
      current = index + 1;
    }
  }

  const fraction = Math.min(elapsed / TOTAL, 0.97);
  const overrunning = elapsed > TOTAL;

  return (
    <div
      role="status"
      aria-live="polite"
      className="mt-3 rounded-lg border border-border bg-surface-sunken/60 p-3"
    >
      <div
        className="h-1 w-full overflow-hidden rounded-full bg-border"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(fraction * 100)}
        aria-label="Writing your draft"
      >
        <div
          className="h-full rounded-full bg-primary transition-[width] duration-500 ease-linear"
          style={{ width: `${Math.max(fraction * 100, 4)}%` }}
        />
      </div>

      <ol className="mt-3 flex flex-col gap-1.5">
        {STAGES.map((stage, index) => {
          const done = index < current;
          const active = index === current;
          return (
            <li
              key={stage.label}
              className="flex items-start gap-2 text-[0.8125rem]"
            >
              <span className="mt-[3px] grid size-[14px] shrink-0 place-items-center">
                {done ? (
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
                  done || active ? "text-foreground" : "text-muted-foreground"
                }
              >
                <span className={active ? "font-medium" : ""}>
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

      <p className="mt-2.5 text-xs text-muted-foreground">
        {overrunning
          ? "Taking longer than usual. Still working — the model has not come back yet."
          : "Roughly how long each part takes. The agent does not report progress, so these are estimates."}
      </p>
    </div>
  );
}
