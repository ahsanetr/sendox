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

/** The detail the plan's table cannot hold.
 *
 *  `BUILD-PLAN.md` is the schedule. It is the right source for phases, their
 *  week estimates, and therefore every percentage on this page — and it is
 *  deliberately the only source for those, so the numbers cannot be nudged.
 *
 *  It cannot answer "what works today", and a module's status inferred from a
 *  planned phase is a statement about intent rather than about code. Those
 *  live in `docs/progress-detail.json`, audited against what is implemented
 *  *and* tested. The two can legitimately disagree: phase 1.8 delivered the
 *  three MJML layouts it promised and is done, while M11 as it is now defined
 *  — composing each email from a block library — is not. Showing that
 *  honestly is the entire point of the page.
 */

export type ModuleState = "done" | "partial" | "todo";

export type Module = {
  id: string;
  name: string;
  release: string;
  phase: string;
  state: ModuleState;
  works: string;
};

export type Checkpoint = {
  id: string;
  title: string;
  state: "done" | "building" | "todo";
  date: string;
  note: string;
};

export type PipelineStep = {
  step: string;
  state: "live" | "partial" | "building" | "todo";
  note: string;
};

export type AgentStep = {
  n: number;
  name: string;
  what: string;
  /** file:function, shown small. Empty for a step with no code yet. */
  where: string;
  state: "live" | "built-but-unproven" | "built-but-broken" | "not built";
};

export type AgentRun = {
  /** One of the demo brands. Never a real tenant. */
  brand: string;
  brief: string;
  idea: string;
  subject: string;
  sections: {
    block: string;
    purpose: string;
    borrowed_from: string;
  }[];
  references: string[];
  closest: string;
  similarity: number;
  attempts: number;
  kb: number;
  warnings: number;
  qa: string;
  /** A 600px render, in `public/`. */
  shot: string;
  at: string;
};

export type AgentMetrics = {
  window_days?: number;
  runs_completed?: number;
  runs_failed?: number;
  avg_attempts?: number;
  avg_similarity?: number;
  broken_images?: number;
  qa_pass_rate?: number | null;
};

export type DesignAgent = {
  blurb: string;
  steps: AgentStep[];
  runs: AgentRun[];
  metrics: AgentMetrics;
};

/** Where the backend actually runs. On the page because "is it deployed"
 *  is the first thing a supervisor asks, and the honest answer changed. */
export type Deployment = {
  host: string;
  cutover: string;
  downtime_minutes: number;
  blurb: string;
  verified: string[];
};

export type Detail = {
  updated: string;
  modules: Module[];
  design_track: {
    module: string;
    title: string;
    blurb: string;
    checkpoints: Checkpoint[];
  };
  pipeline: { blurb: string; steps: PipelineStep[] };
  deployment: Deployment;
  design_agent: DesignAgent;
  changelog: { date: string; note: string }[];
};

function detailPath(): string {
  return join(process.cwd(), "..", "..", "docs", "progress-detail.json");
}

export function detail(): Detail {
  const parsed = JSON.parse(readFileSync(detailPath(), "utf8")) as Detail;

  // A module quietly dropped from the file would silently vanish from a
  // public page that claims to list all twenty-five, which is the one failure
  // mode worth failing the build over.
  const expected = Array.from({ length: 25 }, (_, i) => `M${i + 1}`);
  const missing = expected.filter(
    (id) => !parsed.modules.some((m) => m.id === id),
  );
  if (missing.length > 0) {
    throw new Error(`progress-detail.json is missing ${missing.join(", ")}`);
  }

  return parsed;
}

/** Everything the page and `/progress.json` both need, assembled once. */
export function snapshot() {
  const plan = progress();
  const extra = detail();
  const modules = [...extra.modules].sort(
    (a, b) => Number(a.id.slice(1)) - Number(b.id.slice(1)),
  );

  return {
    updated: extra.updated,
    percent: plan.percent,
    weeksBuilt: Number(plan.built.toFixed(1)),
    weeksPlanned: plan.planned,
    releases: plan.releases.map((r) => ({
      id: r.id,
      name: r.name,
      blurb: r.blurb,
      percent: Math.round(r.fraction * 100),
      phases: r.phases.length,
      phasesDone: r.phases.filter((p) => p.state === "done").length,
      phasesPartial: r.phases.filter((p) => p.state === "partial").length,
    })),
    modules,
    counts: {
      built: modules.filter((m) => m.state === "done").length,
      partDone: modules.filter((m) => m.state === "partial").length,
      total: modules.length,
    },
    designTrack: extra.design_track,
    pipeline: extra.pipeline,
    deployment: extra.deployment,
    designAgent: extra.design_agent,
    changelog: extra.changelog,
  };
}
