import type { AgentRun, AgentStep, DesignAgent } from "@/lib/progress";

/** The design agent's pipeline, and what it most recently produced.
 *
 *  Drawn in plain HTML and CSS. A flow of sixteen steps is a list with a
 *  line down the side of it, and reaching for a diagramming library to get
 *  that would cost more to load than the whole rest of the page.
 *
 *  The status words are deliberately four rather than three.
 *  "Built-but-broken" is its own state because it is the one most easily
 *  mistaken for working: the hero darkening ran on every email, logged
 *  success, and put the gradient where the text was not.
 */

const STATE: Record<
  AgentStep["state"],
  { label: string; dot: string; text: string; chip: string }
> = {
  live: {
    label: "live",
    dot: "bg-primary",
    text: "text-foreground",
    chip: "bg-primary-wash text-primary-soft-foreground",
  },
  "built-but-unproven": {
    label: "unproven",
    dot: "bg-primary/35 ring-2 ring-primary/35",
    text: "text-foreground",
    chip: "bg-surface-sunken text-subtle-foreground",
  },
  "built-but-broken": {
    label: "broken",
    dot: "bg-[var(--sale,#b4402a)]",
    text: "text-foreground",
    chip: "bg-[color-mix(in_srgb,#b4402a_12%,transparent)] text-[#b4402a]",
  },
  "not built": {
    label: "planned",
    dot: "bg-transparent ring-2 ring-input",
    text: "text-muted-foreground",
    chip: "text-muted-foreground",
  },
};

export function DesignAgentPanel({ agent }: { agent: DesignAgent }) {
  const counts = agent.steps.reduce<Record<string, number>>((all, step) => {
    all[step.state] = (all[step.state] ?? 0) + 1;
    return all;
  }, {});

  return (
    <>
      <p className="mb-4 max-w-[58ch] text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
        {agent.blurb}
      </p>

      <Metrics agent={agent} counts={counts} />

      <h3 className="mt-8 mb-3 text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase">
        The pipeline, end to end
      </h3>
      <ol className="relative flex flex-col">
        {/* One line down the left, behind the dots. Drawn with a border on
            the list rather than per row, so it does not break between
            items of different heights. */}
        <span
          aria-hidden
          className="absolute top-3 bottom-3 left-[7px] w-px bg-border"
        />
        {agent.steps.map((step) => (
          <Step key={step.n} step={step} />
        ))}
      </ol>

      {agent.runs.length > 0 && (
        <>
          <h3 className="mt-9 mb-1 text-xs font-semibold tracking-[0.06em] text-muted-foreground uppercase">
            Most recent runs
          </h3>
          <p className="mb-3 text-[0.8125rem] text-muted-foreground">
            Through the real endpoint, on the demo brands. One brief each.
          </p>
          <div className="grid gap-4 lg:grid-cols-3">
            {agent.runs.slice(0, 3).map((run) => (
              <RunCard
                key={`${run.brand}-${run.at}-${run.subject}`}
                run={run}
              />
            ))}
          </div>
        </>
      )}
    </>
  );
}

function Metrics({
  agent,
  counts,
}: {
  agent: DesignAgent;
  counts: Record<string, number>;
}) {
  const m = agent.metrics;
  const cells: { label: string; value: string }[] = [
    {
      label: `of ${agent.steps.length} steps live`,
      value: String(counts.live ?? 0),
    },
    {
      label: `runs in ${m.window_days ?? 7} days`,
      value:
        m.runs_completed === undefined
          ? "—"
          : `${m.runs_completed}/${(m.runs_completed ?? 0) + (m.runs_failed ?? 0)}`,
    },
    {
      label: "attempts per design",
      value: m.avg_attempts === undefined ? "—" : m.avg_attempts.toFixed(1),
    },
    {
      label: "closest reference",
      value: m.avg_similarity === undefined ? "—" : m.avg_similarity.toFixed(2),
    },
    {
      label: "broken images",
      value: m.broken_images === undefined ? "—" : String(m.broken_images),
    },
    {
      label: "visual QA pass rate",
      value:
        m.qa_pass_rate === undefined || m.qa_pass_rate === null
          ? "not built"
          : `${Math.round(m.qa_pass_rate * 100)}%`,
    },
  ];

  return (
    <ul className="grid grid-cols-2 gap-x-5 gap-y-3 border-y border-border py-4 sm:grid-cols-3 lg:grid-cols-6">
      {cells.map((cell) => (
        <li key={cell.label}>
          <p className="tabular text-[1.375rem] leading-none font-extrabold tracking-[-0.03em]">
            {cell.value}
          </p>
          <p className="mt-1 text-xs leading-snug text-muted-foreground">
            {cell.label}
          </p>
        </li>
      ))}
    </ul>
  );
}

function Step({ step }: { step: AgentStep }) {
  const tone = STATE[step.state];
  return (
    <li className="relative flex gap-3 py-2.5 pl-0">
      <span
        aria-hidden
        className={`relative z-10 mt-1.5 size-[15px] shrink-0 rounded-full ${tone.dot}`}
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="tabular text-xs text-muted-foreground">
            {step.n}
          </span>
          <span className={`text-[0.875rem] font-medium ${tone.text}`}>
            {step.name}
          </span>
          <span
            className={`ml-auto shrink-0 rounded px-1.5 py-0.5 text-[0.6875rem] font-semibold ${tone.chip}`}
          >
            {tone.label}
          </span>
        </div>
        <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {step.what}
        </p>
        {step.where && (
          <p className="mt-0.5 font-mono text-[0.6875rem] break-all text-muted-foreground">
            {step.where}
          </p>
        )}
      </div>
    </li>
  );
}

function RunCard({ run }: { run: AgentRun }) {
  return (
    <article className="flex flex-col gap-2 rounded-xl border border-border p-3.5">
      <div className="flex items-baseline gap-2">
        <span className="text-[0.8125rem] font-semibold">{run.brand}</span>
        <span className="ml-auto tabular text-xs text-muted-foreground">
          {run.kb.toFixed(0)} KB
        </span>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        &ldquo;{run.brief}&rdquo;
      </p>
      {run.shot && (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={run.shot}
          alt={`The ${run.brand} email this run produced`}
          loading="lazy"
          className="w-full rounded-md border border-border"
        />
      )}
      <p className="text-[0.8125rem] leading-relaxed text-pretty">{run.idea}</p>

      <ol className="mt-1 flex flex-col gap-1">
        {run.sections.map((section, index) => (
          <li
            key={`${section.block}-${index}`}
            className="text-[0.6875rem] leading-snug"
          >
            <span className="font-mono font-medium">{section.block}</span>
            {section.borrowed_from ? (
              <span className="text-teal">
                {" "}
                · after {section.borrowed_from}
              </span>
            ) : (
              <span className="text-muted-foreground"> · original</span>
            )}
          </li>
        ))}
      </ol>

      <dl className="mt-1 grid grid-cols-2 gap-x-3 gap-y-1 border-t border-border pt-2 text-[0.6875rem]">
        <dt className="text-muted-foreground">references</dt>
        <dd className="text-right font-medium">{run.references.length}</dd>
        <dt className="text-muted-foreground">closest</dt>
        <dd className="text-right font-medium">
          {run.closest} · {run.similarity.toFixed(2)}
        </dd>
        <dt className="text-muted-foreground">attempts</dt>
        <dd className="text-right font-medium">{run.attempts}</dd>
        <dt className="text-muted-foreground">warnings</dt>
        <dd className="text-right font-medium">{run.warnings}</dd>
        <dt className="text-muted-foreground">visual QA</dt>
        <dd className="text-right font-medium text-muted-foreground">
          {run.qa || "not built"}
        </dd>
      </dl>
    </article>
  );
}
