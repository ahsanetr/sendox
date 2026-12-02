"use client";

import { getRuntimeStatus } from "@/lib/api";
import { usePolledResource } from "@/lib/use-polled-resource";
import { Button, Card, Dot, ErrorNote } from "@/components/dev-ui";

const REFRESH_MS = 10_000;

/** Which commit is running, and whether the worker is keeping up.
 *
 *  Both of these have cost real debugging time. A stale process answers
 *  every probe correctly while running something else — that is four
 *  sessions here, most expensively a Design Agent producing fixed-layout
 *  emails because the server predated the composer. And a worker can be
 *  alive, answering a ping, and still be twenty minutes behind, which is
 *  the shape of this workload now that building an email is a job.
 */
export function RuntimeStatus() {
  const { data, error, checkedAt, refresh } = usePolledResource(
    getRuntimeStatus,
    REFRESH_MS,
  );

  const code = data?.code;
  const queue = data?.queue;

  return (
    <Card
      title="Runtime"
      subtitle={`What is deployed and whether the queue is keeping up${
        checkedAt ? ` · checked ${checkedAt}` : ""
      }`}
      action={<Button onClick={refresh}>Re-check</Button>}
    >
      {error && <ErrorNote>{error}</ErrorNote>}

      {code && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[0.8125rem]">
          <dt className="text-muted-foreground">Commit</dt>
          <dd className="font-mono">
            {code.commit ?? (
              <span className="text-muted-foreground">
                not set — this build was not deployed by Railway
              </span>
            )}
          </dd>

          <dt className="text-muted-foreground">Started</dt>
          <dd className="font-mono">{code.started_at}</dd>

          <dt className="text-muted-foreground">Code</dt>
          <dd className="flex items-start gap-2">
            <Dot status={code.stale ? "error" : "ok"} />
            <span
              className={code.stale ? "text-destructive-soft-foreground" : ""}
            >
              {code.hint}
            </span>
          </dd>
        </dl>
      )}

      {queue && (
        <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 border-t border-border pt-4 text-[0.8125rem]">
          <dt className="text-muted-foreground">Workers</dt>
          <dd className="flex items-start gap-2">
            <Dot status={queue.workers.length > 0 ? "ok" : "error"} />
            <span className="font-mono">
              {queue.workers.length > 0
                ? queue.workers.join(", ")
                : "none answered"}
            </span>
          </dd>

          <dt className="text-muted-foreground">Waiting</dt>
          <dd className="flex items-start gap-2">
            <Dot status={queue.healthy ? "ok" : "error"} />
            <span>
              {queue.backlog} task{queue.backlog === 1 ? "" : "s"}
              <span className="text-muted-foreground">
                {" "}
                · flagged above {queue.warn_above}
              </span>
            </span>
          </dd>

          {queue.note && (
            <>
              <dt className="text-muted-foreground">Note</dt>
              <dd className="text-pretty">{queue.note}</dd>
            </>
          )}
        </dl>
      )}
    </Card>
  );
}
