import { readFileSync } from "node:fs";
import { join } from "node:path";

/** The build plan, parsed at build time (M-series phases and their markers).
 *
 *  Read from `docs/BUILD-PLAN.md` rather than retyped into a constant. The
 *  project already has one status surface that drifted — `module_status.json`
 *  still claimed two modules were done when eleven were — and a second
 *  hand-maintained copy would drift the same way. There is one table, it lives
 *  next to the work, and ticking a row there is what updates this page.
 *
 *  This runs during `next build`, not per request: the page is prerendered, so
 *  the markdown is read once and the result is baked into static HTML. That is
 *  deliberate. The page has to stay readable when the API is down, which is
 *  exactly when someone is most likely to go looking at it.
 */

export type Phase = {
  id: string;
  release: string;
  title: string;
  weeks: number;
  state: "done" | "partial" | "todo";
};

export type Release = {
  id: string;
  name: string;
  blurb: string;
  phases: Phase[];
  built: number;
  planned: number;
  fraction: number;
};

const RELEASES: Record<string, { name: string; blurb: string }> = {
  "0": {
    name: "Foundation",
    blurb: "Repo, database, auth shell, task queue, AI clients",
  },
  "1": {
    name: "It sends",
    blurb: "Learn the brand, write the email, check it, deliver it, measure it",
  },
  "2": {
    name: "It runs itself",
    blurb: "Flows, campaign engine, strategy agent, analytics",
  },
  "3": {
    name: "More channels",
    blurb: "SMS, WhatsApp, optimisation and prediction",
  },
  "4": {
    name: "A product",
    blurb: "Billing, signup forms, copilot, real beta brands",
  },
};

// R0's rows carry no estimate; the plan budgets the release at two weeks.
const R0_WEEKS_EACH = 2 / 6;

const ROW = /^\|\s*([0-9]\.[0-9]+[a-z]?)\s*\|(.+)$/;

function planPath(): string {
  // Vercel clones the whole repository and builds from `apps/web`, so the
  // docs directory two levels up is present at build time.
  return join(process.cwd(), "..", "..", "docs", "BUILD-PLAN.md");
}

function stateOf(cell: string): Phase["state"] {
  if (cell.includes("✅")) return "done";
  if (cell.includes("◐")) return "partial";
  return "todo";
}

function titleOf(cell: string): string {
  return cell
    .replace(/[✅◐]/g, "")
    .replace(/\*\*/g, "")
    .replace(/`/g, "")
    .split("—")[0]
    .trim();
}

function parse(markdown: string): Phase[] {
  const phases: Phase[] = [];

  for (const line of markdown.split("\n")) {
    const match = ROW.exec(line);
    if (!match) continue;

    const [, id, rest] = match;
    const cells = rest.split("|").map((c) => c.trim());
    const weeksCell = cells.find((c) => /^[0-9]+(\.[0-9]+)?$/.test(c));

    phases.push({
      id,
      release: id.split(".")[0],
      title: titleOf(cells[0] ?? ""),
      weeks: weeksCell ? Number(weeksCell) : R0_WEEKS_EACH,
      state: stateOf(cells[0] ?? ""),
    });
  }

  return phases;
}

// A partial phase counts for half. Any single number here is a judgement, and
// this is the least misleading one: counting it whole overstates, counting it
// zero throws away work that is demonstrably running.
const CREDIT = { done: 1, partial: 0.5, todo: 0 } as const;

export function progress(): {
  releases: Release[];
  built: number;
  planned: number;
  percent: number;
} {
  const phases = parse(readFileSync(planPath(), "utf8"));
  if (phases.length === 0) throw new Error("BUILD-PLAN.md parsed to no phases");

  const releases: Release[] = Object.entries(RELEASES).map(([id, meta]) => {
    const own = phases.filter((p) => p.release === id);
    const built = own.reduce((sum, p) => sum + p.weeks * CREDIT[p.state], 0);
    const planned = own.reduce((sum, p) => sum + p.weeks, 0);
    return {
      id,
      ...meta,
      phases: own,
      built,
      planned,
      fraction: planned ? built / planned : 0,
    };
  });

  const built = releases.reduce((s, r) => s + r.built, 0);
  const planned = releases.reduce((s, r) => s + r.planned, 0);

  return {
    releases,
    built,
    planned,
    percent: Math.round((built / planned) * 100),
  };
}
