/** Surviving a dead pooled connection.
 *
 *  Chrome keeps TCP connections to the Cloudflare edge alive and reuses them.
 *  When the edge has already dropped its end, the next request on that socket
 *  fails with ERR_CONNECTION_RESET before any HTTP response exists — which
 *  `fetch` reports as a bare `TypeError: Failed to fetch`. The API is healthy;
 *  the socket is not. A second attempt opens a fresh connection and succeeds.
 *
 *  So this is deliberately narrow. It retries *only* the failure mode where no
 *  request provably reached the server, and only for work that is safe to send
 *  twice. Everything else — a 500, a 409, a timeout mid-response — is a real
 *  answer from somewhere and must not be papered over.
 *
 *  Kept free of React, `fetch` and our API client so the policy can be tested
 *  as arithmetic rather than through a mocked network.
 */

/** Milliseconds to wait before attempts 2, 3 and 4. */
export const BACKOFF_MS = [300, 1000, 2000] as const;

/** Attempt 1 plus one delay each. Four requests at worst, over ~3.3s. */
export const MAX_ATTEMPTS = BACKOFF_MS.length + 1;

/** A login is sent at most twice: the credentials are simply re-sent. */
export const LOGIN_MAX_ATTEMPTS = 2;

export type Idempotence =
  /** Safe by definition. Retried. */
  | "read"
  /** A write the server de-duplicates by `request_key`. Retried. */
  | "keyed-write"
  /** Re-sending only re-sends credentials. Retried once. */
  | "login"
  /** Might take effect twice. Never retried. */
  | "unsafe-write";

/** How many attempts this kind of call gets in total. */
export function attemptsFor(kind: Idempotence): number {
  if (kind === "unsafe-write") return 1;
  if (kind === "login") return LOGIN_MAX_ATTEMPTS;
  return MAX_ATTEMPTS;
}

/** The wait before `attempt`, which is 1-based. Attempt 1 never waits. */
export function delayBefore(attempt: number): number {
  if (attempt <= 1) return 0;
  // Past the table, hold the last value rather than growing without bound.
  return BACKOFF_MS[Math.min(attempt - 2, BACKOFF_MS.length - 1)];
}

/** Classify a call from what the caller asked for.
 *
 *  A GET is a read whatever else is true of it. A POST is only retryable when
 *  the caller has given us a reason to believe sending it twice is harmless:
 *  an explicit `request_key` the API de-duplicates on, or a login.
 */
export function classify(options: {
  method?: string;
  requestKey?: string;
  isLogin?: boolean;
}): Idempotence {
  const method = (options.method ?? "GET").toUpperCase();
  if (method === "GET" || method === "HEAD") return "read";
  if (options.isLogin) return "login";
  if (options.requestKey) return "keyed-write";
  return "unsafe-write";
}

/** Did this failure happen before the request reached the server?
 *
 *  `fetch` rejects with a `TypeError` for exactly one class of problem: the
 *  request never completed at the transport layer — DNS, TLS, a connection
 *  reset, or the browser refusing it. Anything that produced a status code
 *  resolves instead, however bad that status is.
 *
 *  An abort is excluded: the caller asked for that, and retrying it would
 *  fight the caller.
 */
export function isTransportFailure(cause: unknown): boolean {
  if (cause instanceof DOMException && cause.name === "AbortError") return false;
  if (cause instanceof TypeError) return true;
  // Some runtimes surface the same condition without the TypeError brand.
  return (
    typeof cause === "object" &&
    cause !== null &&
    "name" in cause &&
    (cause as { name?: unknown }).name === "TypeError"
  );
}

/** Should we send it again? */
export function shouldRetry(args: {
  cause: unknown;
  kind: Idempotence;
  /** 1-based number of the attempt that just failed. */
  attempt: number;
}): boolean {
  if (!isTransportFailure(args.cause)) return false;
  return args.attempt < attemptsFor(args.kind);
}

/** What a retry looked like, for the console and for Sentry. */
export type RetryEvent = {
  endpoint: string;
  method: string;
  /** 1-based number of the attempt that failed. */
  attempt: number;
  attemptsAllowed: number;
  kind: Idempotence;
  /** Milliseconds we are about to wait. 0 when giving up. */
  waitMs: number;
  error: string;
  /** False on the last failure, when no further attempt follows. */
  willRetry: boolean;
};

export function describe(event: RetryEvent): string {
  const attempt = `attempt ${event.attempt}/${event.attemptsAllowed}`;
  const next = event.willRetry ? `retrying in ${event.waitMs}ms` : "giving up";
  return `${event.method} ${event.endpoint} failed at ${attempt} (${event.kind}): ${event.error} — ${next}`;
}

export const sleep = (ms: number): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, ms));

/** Run `attemptFn` until it succeeds, the budget runs out, or it fails for a
 *  reason that is not worth repeating.
 *
 *  The loop lives here rather than in the API client so that the code which
 *  actually ships is the code under test. `wait` is injectable for the same
 *  reason: the tests assert the schedule without sleeping through it.
 *
 *  Rethrows the original cause rather than wrapping it, leaving the caller to
 *  decide what a reader should be told.
 */
export async function withRetry<T>(
  attemptFn: (attempt: number) => Promise<T>,
  options: {
    kind: Idempotence;
    endpoint: string;
    method: string;
    /** Called once per failed attempt, including the last. */
    onRetry?: (event: RetryEvent) => void;
    wait?: (ms: number) => Promise<void>;
  },
): Promise<T> {
  const { kind, endpoint, method, onRetry, wait = sleep } = options;
  const attemptsAllowed = attemptsFor(kind);

  // 1-based: attempt 1 is the original request, not a retry.
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await attemptFn(attempt);
    } catch (cause) {
      const willRetry = shouldRetry({ cause, kind, attempt });
      const waitMs = willRetry ? delayBefore(attempt + 1) : 0;

      onRetry?.({
        endpoint,
        method,
        attempt,
        attemptsAllowed,
        kind,
        waitMs,
        error: cause instanceof Error ? `${cause.name}: ${cause.message}` : String(cause),
        willRetry,
      });

      if (!willRetry) throw cause;
      await wait(waitMs);
    }
  }
}
