import { snapshot } from "@/lib/progress";

/** The progress page's data, for anything that would rather not scrape HTML.
 *
 *  The same `snapshot()` the page renders from, so the two cannot disagree —
 *  a JSON feed maintained alongside a page is a JSON feed that goes stale.
 *
 *  Static, like the page. It is built from two files in the repository, so
 *  there is nothing to fetch at request time and nothing to break when the
 *  API is asleep.
 */
export const dynamic = "force-static";

export function GET(): Response {
  return Response.json(snapshot(), {
    headers: {
      // Public and uninteresting to attackers, but CORS makes it usable from
      // a notebook or another page without a proxy.
      "access-control-allow-origin": "*",
      "cache-control": "public, max-age=300, s-maxage=3600",
    },
  });
}
