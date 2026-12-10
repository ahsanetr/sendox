"use client";

import { Check, FlaskConical, Loader2 } from "lucide-react";
import Link from "next/link";

import { getSandboxProgress } from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";

/** What the agents have produced so far in a sandbox workspace.
 *
 *  Each stage is ticked when the thing it makes exists — pages, an analysis,
 *  a draft, a render, a verdict — rather than when a status column says so.
 *  A worker that dies between writing a row and updating a status leaves the
 *  second kind lying; this kind cannot lie, because the artifact is the claim.
 *
 *  Renders nothing at all in an ordinary workspace.
 */
export function SandboxProgress() {
  const { activeWorkspace } = useSession();
  const { data } = usePolledResource(
    () =>
      activeWorkspace
        ? getSandboxProgress(activeWorkspace.id)
        : Promise.resolve(null),
    // While the chain is running the artifacts appear one at a time, so this
    // is the one screen in the app where polling shows something changing.
    4000,
    [activeWorkspace?.id],
  );

  if (!data?.sandbox) return null;

  return (
    <section
      className="panel mb-6 flex flex-col gap-3 rounded-xl p-5"
      aria-label="Agent run"
    >
      <div className="flex flex-wrap items-center gap-2.5">
        <span
          aria-hidden
          className="grid size-8 place-items-center rounded-lg bg-authored-soft text-authored"
        >
          <FlaskConical className="size-4" />
        </span>
        <div className="min-w-0">
          <h2 className="font-semibold tracking-[-0.01em]">Setting up this brand</h2>
          <p className="truncate text-[0.8125rem] text-muted-foreground">
            Built from {data.source_url ?? "a public website"} · cannot send
            email
          </p>
        </div>
        <span className="tabular ml-auto text-[0.8125rem] font-semibold">
          {data.done} of {data.total}
        </span>
      </div>

      <ol className="flex flex-col gap-1.5">
        {data.stages.map((stage, index) => {
          // The first unfinished stage is the one running now. Everything
          // after it is simply waiting, and saying so beats a row of spinners.
          const running =
            !stage.done && data.stages.slice(0, index).every((s) => s.done);
          return (
            <li
              key={stage.key}
              className="flex items-baseline gap-2.5 text-[0.875rem]"
            >
              <span
                aria-hidden
                className="mt-0.5 grid size-[1.125rem] shrink-0 place-items-center"
              >
                {stage.done ? (
                  <span className="grid size-[1.125rem] place-items-center rounded-full bg-primary">
                    <Check
                      className="size-3 text-primary-foreground"
                      strokeWidth={3.5}
                    />
                  </span>
                ) : running ? (
                  <Loader2 className="size-4 animate-spin text-teal" />
                ) : (
                  <span className="size-[1.125rem] rounded-full border-2 border-input" />
                )}
              </span>
              <span
                className={stage.done || running ? "" : "text-muted-foreground"}
              >
                {stage.label}
              </span>
              {stage.detail && (
                <span className="truncate text-[0.8125rem] text-muted-foreground">
                  — {stage.detail}
                </span>
              )}
            </li>
          );
        })}
      </ol>

      {data.finished && data.message_id && (
        <Link
          href="/messages"
          className="prose-link text-[0.8125rem] font-medium"
        >
          Read what it wrote →
        </Link>
      )}
    </section>
  );
}
