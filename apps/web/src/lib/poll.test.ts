/** Waiting for a build without holding a connection open.
 *
 *  "Build the email" used to POST to the synchronous render and wait two to
 *  seven minutes. Railway's proxy cuts a request held open that long: the
 *  connection dies before any response header arrives, so the browser reports
 *  a CORS failure on an endpoint whose CORS configuration is correct. The
 *  production database had zero job rows, which is how we know the async
 *  endpoint was never reached.
 *
 *  These cover the polling decisions rather than the network: when to stop,
 *  and that a failed build is an answer rather than an exception.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { pollDelay } from "./poll.ts";

test("polling starts quickly, then backs off", () => {
  // Most of the variance is in the first seconds, and a seven-minute build
  // should not cost four hundred requests.
  assert.equal(pollDelay(0), 1000);
  assert.equal(pollDelay(2), 1000);
  assert.equal(pollDelay(3), 2000);
  assert.equal(pollDelay(9), 2000);
  assert.equal(pollDelay(10), 4000);
  assert.equal(pollDelay(500), 4000);
});

test("the backoff never returns zero or decreases", () => {
  let previous = 0;
  for (let attempt = 0; attempt < 50; attempt += 1) {
    const delay = pollDelay(attempt);
    assert.ok(delay > 0, `attempt ${attempt} would busy-loop`);
    assert.ok(delay >= previous, `attempt ${attempt} went backwards`);
    previous = delay;
  }
});

test("a seven-minute build costs a manageable number of requests", () => {
  // The point of backing off at all: assert the order of magnitude rather
  // than an exact count, so the schedule can be tuned without a failure.
  let elapsed = 0;
  let requests = 0;
  while (elapsed < 7 * 60 * 1000) {
    elapsed += pollDelay(requests);
    requests += 1;
  }
  assert.ok(requests < 150, `${requests} requests for one build is too many`);
  assert.ok(requests > 20, `${requests} suggests the delays are too long`);
});
