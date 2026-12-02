/** Where a swallowed problem goes so that it is still countable.
 *
 *  A retry that succeeds leaves no trace by design — that is the point of it.
 *  But "the connection resets sometimes" and "the connection resets on a
 *  quarter of all requests" need completely different responses, and we cannot
 *  tell them apart without a number.
 *
 *  **Sentry is not installed in this app yet.** The DSN is still outstanding,
 *  so rather than add the SDK and a dead config, this forwards to whatever
 *  Sentry the page happens to have: `@sentry/nextjs` assigns `window.Sentry`
 *  when it initialises, so installing it later starts the reporting with no
 *  change here. Until then the console is the record.
 */

type Level = "info" | "warning" | "error";

type MinimalSentry = {
  captureMessage?: (
    message: string,
    context?: { level?: Level; extra?: Record<string, unknown>; tags?: Record<string, string> },
  ) => void;
};

function sentry(): MinimalSentry | null {
  if (typeof window === "undefined") return null;
  const candidate = (window as { Sentry?: MinimalSentry }).Sentry;
  return typeof candidate?.captureMessage === "function" ? candidate : null;
}

/** Report a handled problem: one we recovered from, or chose to show plainly.
 *
 *  Never throws. A failure in the reporting path must not become a second
 *  failure on top of the one being reported.
 */
export function reportHandled(
  message: string,
  detail: {
    level?: Level;
    /** Low-cardinality values only — these become Sentry tags. */
    tags?: Record<string, string>;
    extra?: Record<string, unknown>;
  } = {},
): void {
  const level = detail.level ?? "warning";

  try {
    const line = `[sendox] ${message}`;
    if (level === "error") console.error(line, detail.extra ?? "");
    else if (level === "warning") console.warn(line, detail.extra ?? "");
    else console.info(line, detail.extra ?? "");
  } catch {
    /* a console that throws is not worth a crash */
  }

  try {
    sentry()?.captureMessage?.(message, {
      level,
      tags: detail.tags,
      extra: detail.extra,
    });
  } catch {
    /* reporting is best-effort, always */
  }
}
