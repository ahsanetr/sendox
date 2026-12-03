/** How long to leave between polls while waiting for a job.
 *
 *  Its own module, free of `fetch` and of the API client, for two reasons.
 *  The schedule is a decision worth testing on its own — and `api.ts` cannot
 *  be imported by Node's test runner at all, because `ApiError` uses a
 *  TypeScript parameter property and type stripping rejects it.
 */

/** Short at first, because most of the variance is in the first few seconds,
 *  then settling down so a seven-minute build is not four hundred requests. */
export function pollDelay(attempt: number): number {
  if (attempt < 3) return 1_000;
  if (attempt < 10) return 2_000;
  return 4_000;
}

/** Ten minutes: longer than the slowest build observed, short enough that a
 *  stuck job eventually says so instead of spinning for ever. */
export const JOB_TIMEOUT_MS = 600_000;
