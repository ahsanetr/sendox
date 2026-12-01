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
  modules: string[];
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
      modules: [...new Set((cells[0] ?? "").match(/M\d{1,2}/g) ?? [])],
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
  phases: Phase[];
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
    phases,
    built,
    planned,
    percent: Math.round((built / planned) * 100),
  };
}

/** The SRS's functional modules, M1-M25.
 *
 *  Names are fixed here because they come from the scope document and do not
 *  change; *status* is derived from the build plan, because that is the thing
 *  that moves. Splitting it this way keeps the page self-updating without
 *  making a public page depend on prose parsed out of a table cell.
 *
 *  A module can appear in two phases — M3 is built in R1 and deepened in R2,
 *  M13 ships minimally then fully — so a module counts as done when any phase
 *  delivering it is done.
 */
const MODULE_NAMES: Record<string, string> = {
  M1: "Auth, workspaces and roles",
  M2: "Billing and usage metering",
  M3: "Shopify connection and import",
  M4: "Shopify webhooks and sync",
  M5: "Contacts and behavioural events",
  M6: "Brand onboarding and site extraction",
  M7: "Brand knowledge vectorisation",
  M8: "RAG retrieval and prompt assembly",
  M9: "Strategy Agent",
  M10: "Copywriting Agent",
  M11: "Design Agent and email renderer",
  M12: "Validation and approval queue",
  M13: "Campaign engine",
  M14: "Flow engine",
  M15: "Signup forms",
  M16: "Domain authentication and sending",
  M17: "Open and click tracking",
  M18: "Bounces, complaints, unsubscribes",
  M19: "Optimisation Agent",
  M20: "Predictive customer intelligence",
  M21: "Conversational copilot",
  M22: "Analytics and attribution",
  M23: "SMS",
  M24: "WhatsApp",
  M25: "Cross-channel consent",
};

export type Module = {
  id: string;
  name: string;
  state: Phase["state"];
};

const RANK = { done: 2, partial: 1, todo: 0 } as const;

export function modules(phases: Phase[]): Module[] {
  const best = new Map<string, Phase["state"]>();

  for (const phase of phases) {
    for (const id of phase.modules) {
      const current = best.get(id);
      if (current === undefined || RANK[phase.state] > RANK[current]) {
        best.set(id, phase.state);
      }
    }
  }

  return Object.keys(MODULE_NAMES)
    .sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)))
    .map((id) => ({
      id,
      name: MODULE_NAMES[id],
      state: best.get(id) ?? "todo",
    }));
}
