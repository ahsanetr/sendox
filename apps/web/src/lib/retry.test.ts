/** The retry policy, tested as arithmetic.
 *
 *  These assert the decisions, not the plumbing: which calls get resent, how
 *  many times, and after how long. The point of keeping the policy free of
 *  `fetch` is that none of this needs a mocked network to be meaningful.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BACKOFF_MS,
  LOGIN_MAX_ATTEMPTS,
  MAX_ATTEMPTS,
  attemptsFor,
  classify,
  delayBefore,
  describe as describeEvent,
  isTransportFailure,
  shouldRetry,
  withRetry,
  type RetryEvent,
} from "./retry.ts";

/** A fake attempt that fails `failures` times, then succeeds.
 *
 *  Records the waits instead of performing them, so the schedule can be
 *  asserted without the suite taking 3.3 seconds per case.
 */
function harness(failures: number, error: unknown = new TypeError("Failed to fetch")) {
  const waits: number[] = [];
  const events: RetryEvent[] = [];
  let calls = 0;

  const run = (kind: Parameters<typeof withRetry>[1]["kind"] = "read") =>
    withRetry(
      async () => {
        calls += 1;
        if (calls <= failures) throw error;
        return `ok after ${calls}`;
      },
      {
        kind,
        endpoint: "/auth/me",
        method: kind === "read" ? "GET" : "POST",
        onRetry: (event) => events.push(event),
        wait: async (ms) => void waits.push(ms),
      },
    );

  return {
    run,
    waits,
    events,
    get calls() {
      return calls;
    },
  };
}

test("the backoff is the schedule that was asked for: 300ms, 1s, 2s", () => {
  assert.deepEqual([...BACKOFF_MS], [300, 1000, 2000]);
  // Three delays means three retries on top of the original attempt.
  assert.equal(MAX_ATTEMPTS, 4);
});

test("the first attempt never waits, and later ones follow the table", () => {
  assert.equal(delayBefore(1), 0);
  assert.equal(delayBefore(2), 300);
  assert.equal(delayBefore(3), 1000);
  assert.equal(delayBefore(4), 2000);
});

test("a delay past the table holds the last value rather than growing", () => {
  assert.equal(delayBefore(5), 2000);
  assert.equal(delayBefore(99), 2000);
});

test("a GET is a read, whatever else is passed with it", () => {
  assert.equal(classify({}), "read");
  assert.equal(classify({ method: "GET" }), "read");
  assert.equal(classify({ method: "get" }), "read");
  assert.equal(classify({ method: "HEAD" }), "read");
});

test("a POST is only retryable when something makes resending it safe", () => {
  assert.equal(classify({ method: "POST" }), "unsafe-write");
  assert.equal(classify({ method: "POST", requestKey: "abc" }), "keyed-write");
  assert.equal(classify({ method: "POST", isLogin: true }), "login");
  // The dangerous ones stay dangerous.
  assert.equal(classify({ method: "DELETE" }), "unsafe-write");
  assert.equal(classify({ method: "PATCH" }), "unsafe-write");
  assert.equal(classify({ method: "PUT" }), "unsafe-write");
});

test("attempt budgets match the brief", () => {
  assert.equal(attemptsFor("read"), 4); // 1 + 3 retries
  assert.equal(attemptsFor("keyed-write"), 4);
  assert.equal(attemptsFor("login"), LOGIN_MAX_ATTEMPTS); // retried once
  assert.equal(attemptsFor("login"), 2);
  assert.equal(attemptsFor("unsafe-write"), 1); // never retried
});

test("only a transport failure counts as retryable", () => {
  // This is what Chrome throws for ERR_CONNECTION_RESET.
  assert.equal(isTransportFailure(new TypeError("Failed to fetch")), true);
  // A real answer from the server, however bad, must not be retried.
  assert.equal(isTransportFailure(new Error("500 Internal Server Error")), false);
  assert.equal(isTransportFailure("Failed to fetch"), false);
  assert.equal(isTransportFailure(null), false);
  assert.equal(isTransportFailure(undefined), false);
});

test("an abort is the caller's decision and is never retried", () => {
  const aborted = new DOMException("The user aborted a request.", "AbortError");
  assert.equal(isTransportFailure(aborted), false);
  assert.equal(
    shouldRetry({ cause: aborted, kind: "read", attempt: 1 }),
    false,
    "retrying an abort would fight the caller",
  );
});

test("a reset GET is retried until the budget is spent, then stops", () => {
  const reset = new TypeError("Failed to fetch");
  assert.equal(shouldRetry({ cause: reset, kind: "read", attempt: 1 }), true);
  assert.equal(shouldRetry({ cause: reset, kind: "read", attempt: 2 }), true);
  assert.equal(shouldRetry({ cause: reset, kind: "read", attempt: 3 }), true);
  // The fourth attempt is the last; there is no fifth.
  assert.equal(shouldRetry({ cause: reset, kind: "read", attempt: 4 }), false);
});

test("a login is resent exactly once", () => {
  const reset = new TypeError("Failed to fetch");
  assert.equal(shouldRetry({ cause: reset, kind: "login", attempt: 1 }), true);
  assert.equal(shouldRetry({ cause: reset, kind: "login", attempt: 2 }), false);
});

test("an unkeyed POST is never resent, even on a reset", () => {
  const reset = new TypeError("Failed to fetch");
  assert.equal(
    shouldRetry({ cause: reset, kind: "unsafe-write", attempt: 1 }),
    false,
    "it may have taken effect before the connection died",
  );
});

test("a server error is not retried at any attempt", () => {
  const answered = new Error("503 Service Unavailable");
  for (const attempt of [1, 2, 3]) {
    assert.equal(shouldRetry({ cause: answered, kind: "read", attempt }), false);
  }
});

test("the logged line names the endpoint, the attempt and what happens next", () => {
  const event: RetryEvent = {
    endpoint: "/auth/me",
    method: "GET",
    attempt: 2,
    attemptsAllowed: 4,
    kind: "read",
    waitMs: 1000,
    error: "TypeError: Failed to fetch",
    willRetry: true,
  };
  const line = describeEvent(event);
  assert.match(line, /GET \/auth\/me/);
  assert.match(line, /attempt 2\/4/);
  assert.match(line, /retrying in 1000ms/);
  assert.match(line, /Failed to fetch/);

  const final = describeEvent({ ...event, attempt: 4, waitMs: 0, willRetry: false });
  assert.match(final, /giving up/);
});

/* ------------------------------------------------------------------ the loop
 *
 * The policy above is arithmetic; these exercise the loop that the API client
 * actually calls, so a wiring mistake — an off-by-one in the budget, a missed
 * exit on success, waiting before the first try — cannot pass unnoticed.
 */

test("a request that succeeds first time is sent once and never waits", async () => {
  const h = harness(0);
  assert.equal(await h.run(), "ok after 1");
  assert.equal(h.calls, 1);
  assert.deepEqual(h.waits, []);
  assert.deepEqual(h.events, [], "nothing is reported when nothing failed");
});

test("one reset then success: sent twice, waited 300ms once", async () => {
  const h = harness(1);
  assert.equal(await h.run(), "ok after 2");
  assert.equal(h.calls, 2);
  assert.deepEqual(h.waits, [300]);
  assert.equal(h.events.length, 1);
  assert.equal(h.events[0].willRetry, true);
});

test("the full schedule is 300ms, 1s, 2s across four attempts", async () => {
  const h = harness(3);
  assert.equal(await h.run(), "ok after 4");
  assert.equal(h.calls, 4);
  assert.deepEqual(h.waits, [300, 1000, 2000]);
});

test("a GET that never recovers is attempted exactly four times, then throws", async () => {
  const h = harness(Infinity);
  await assert.rejects(() => h.run(), { name: "TypeError" });
  assert.equal(h.calls, 4, "one original plus three retries — not five");
  assert.deepEqual(h.waits, [300, 1000, 2000]);
  // Every failure is reported, and only the last says it gave up.
  assert.equal(h.events.length, 4);
  assert.deepEqual(
    h.events.map((e) => e.willRetry),
    [true, true, true, false],
  );
});

test("a login is attempted twice at most", async () => {
  const h = harness(Infinity);
  await assert.rejects(() => h.run("login"), { name: "TypeError" });
  assert.equal(h.calls, 2);
  assert.deepEqual(h.waits, [300]);
});

test("a keyed write gets the same budget as a read", async () => {
  const h = harness(Infinity);
  await assert.rejects(() => h.run("keyed-write"), { name: "TypeError" });
  assert.equal(h.calls, 4);
});

test("an unkeyed write is attempted once and not resent", async () => {
  const h = harness(Infinity);
  await assert.rejects(() => h.run("unsafe-write"), { name: "TypeError" });
  assert.equal(h.calls, 1, "it may already have taken effect");
  assert.deepEqual(h.waits, []);
});

test("a server-side error is thrown straight through, unretried", async () => {
  const h = harness(Infinity, new Error("500 Internal Server Error"));
  await assert.rejects(() => h.run(), { message: "500 Internal Server Error" });
  assert.equal(h.calls, 1);
  assert.deepEqual(h.waits, []);
});

test("the original cause is rethrown, not a wrapper", async () => {
  const original = new TypeError("Failed to fetch");
  const h = harness(Infinity, original);
  await h.run().then(
    () => assert.fail("should have rejected"),
    (thrown) => assert.equal(thrown, original, "callers need the real cause"),
  );
});
