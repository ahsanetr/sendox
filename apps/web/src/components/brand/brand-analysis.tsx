"use client";

import {
  AlertTriangle,
  Brain,
  ChevronDown,
  Loader2,
  RotateCcw,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  getBrandAnalysis,
  restoreBrandAnalysis,
  startBrandAnalysis,
  type BrandAnalysisBody,
  type BrandAnalysisResult,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";
import { Button, EmptyState, Pill } from "@/components/app/primitives";

/** What the agent concluded from the brand's own data, and how sure it is.
 *
 *  Three things are shown that an AI feature usually hides: the confidence and
 *  why it is what it is, the places where the merchant's answers disagree with
 *  their catalogue, and the exact prompt. An analysis you cannot argue with is
 *  one you have to either trust completely or ignore completely, and neither is
 *  a reasonable thing to ask of someone whose brand it is.
 */

export function BrandAnalysis() {
  const { activeWorkspace } = useSession();
  const developer = useDeveloperView();
  const workspaceId = activeWorkspace?.id ?? null;

  const [data, setData] = useState<BrandAnalysisResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [showPrompt, setShowPrompt] = useState(false);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      setData(await getBrandAnalysis(workspaceId));
      setError(null);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }, [workspaceId]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  // While an analysis is running, poll until a newer version appears. The task
  // is a model call of tens of seconds, which is too long to leave the page
  // claiming nothing happened.
  useEffect(() => {
    if (!running) return;
    const started = data?.generated ? data.version : 0;
    const timer = setInterval(() => {
      void (async () => {
        if (!workspaceId) return;
        const next = await getBrandAnalysis(workspaceId).catch(() => null);
        if (next?.generated && next.version > started) {
          setData(next);
          setRunning(false);
        }
      })();
    }, 4000);
    const giveUp = setTimeout(() => setRunning(false), 180_000);
    return () => {
      clearInterval(timer);
      clearTimeout(giveUp);
    };
  }, [running, workspaceId, data]);

  async function analyse() {
    if (!workspaceId) return;
    setRunning(true);
    setError(null);
    try {
      await startBrandAnalysis(workspaceId);
    } catch (reason: unknown) {
      setRunning(false);
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function restore(version: number) {
    if (!workspaceId) return;
    await restoreBrandAnalysis(workspaceId, version).catch(() => null);
    await load();
  }

  if (!workspaceId) {
    return <p className="text-sm text-muted-foreground">Select a workspace first.</p>;
  }

  if (error) {
    return (
      <p className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive-soft-foreground">
        {error}
      </p>
    );
  }

  if (data === null) {
    return (
      <div className="panel animate-pulse space-y-3 p-6">
        <div className="h-4 w-56 rounded bg-muted" />
        <div className="h-4 w-full rounded bg-muted" />
      </div>
    );
  }

  if (!data.generated) {
    return (
      <EmptyState
        icon={Brain}
        headline="Nothing analysed yet"
        body="Once your store is imported, Sendox reads the catalogue and your storefront copy and writes down what they say about your brand. It runs automatically after an import, or you can start it here."
        action={
          <Button onClick={() => void analyse()} disabled={running}>
            {running ? "Analysing…" : "Analyse my brand"}
          </Button>
        }
      />
    );
  }

  const a = data.analysis;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Pill tone="neutral">{a.confidence ?? "unknown"} confidence</Pill>
          <span className="text-xs font-medium text-muted-foreground">
            Version {data.version}
            {developer && ` · ${data.model}`} ·{" "}
            {new Date(data.generated_at).toLocaleString()}
          </span>
        </div>
        <Button variant="quiet" onClick={() => void analyse()} disabled={running}>
          {running ? (
            <>
              <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden />
              Analysing
            </>
          ) : (
            "Re-analyse"
          )}
        </Button>
      </div>

      {a.confidence_reason && (
        <p className="rounded-xl bg-surface-sunken px-4 py-3 text-[0.8125rem] leading-relaxed text-subtle-foreground">
          {a.confidence_reason}
        </p>
      )}

      {/* The disagreements lead, because they are the only part that tells the
          merchant something they did not already know. */}
      {a.contradictions && a.contradictions.length > 0 && (
        <div className="panel border-attention/40 p-5">
          <h4 className="flex items-center gap-2 text-sm font-semibold">
            <AlertTriangle className="size-4 text-attention" aria-hidden />
            Where your answers and your data disagree
          </h4>
          <p className="mt-1 text-xs text-muted-foreground">
            Not necessarily errors. Usually one of the two is out of date, and only you
            know which.
          </p>
          <ul className="mt-3 space-y-2">
            {a.contradictions.map((item) => (
              <li
                key={item}
                className="border-l-2 border-attention/40 pl-3 text-sm leading-relaxed"
              >
                {item}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="panel grid gap-2.5 p-5 md:grid-cols-2">
        <Field label="Positioning" value={a.positioning} />
        <Field label="Audience" value={a.audience} />
        <Field label="Tone" value={a.tone} />
        <Field label="Sells" value={a.sells} />
        <Field label="Does not sell" value={a.does_not_sell} />
        <Field label="Price positioning" value={a.price_positioning?.summary} />
        <Field label="Product themes" value={a.product_themes} />
        <Field label="What sets it apart" value={a.usps} />
        <Field label="Voice markers" value={a.voice_markers} />
        <Field label="Vocabulary it uses" value={a.vocabulary} />
      </div>

      {data.sources.missing && data.sources.missing.length > 0 && (
        <div className="panel p-5">
          <h4 className="text-sm font-semibold">What it could not read</h4>
          <ul className="mt-2 space-y-1.5">
            {data.sources.missing.map((gap) => (
              <li key={gap} className="text-sm leading-relaxed text-muted-foreground">
                {gap}
              </li>
            ))}
          </ul>
        </div>
      )}

      {data.versions.length > 1 && (
        <div className="panel p-5">
          <h4 className="text-sm font-semibold">Earlier versions</h4>
          <p className="mt-1 text-xs text-muted-foreground">
            Nothing is deleted. If a re-analysis is worse, put an earlier one back.
          </p>
          <ul className="mt-3 divide-y divide-border/60">
            {data.versions.map((item) => (
              <li
                key={item.version}
                className="flex items-center justify-between gap-3 py-2"
              >
                <span className="text-sm">
                  Version {item.version}
                  <span className="ml-2 text-xs text-muted-foreground">
                    {new Date(item.generated_at).toLocaleString()}
                  </span>
                </span>
                {item.current ? (
                  <Pill tone="neutral">Current</Pill>
                ) : (
                  <button
                    type="button"
                    onClick={() => void restore(item.version)}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors duration-200 hover:bg-surface-sunken hover:text-foreground"
                  >
                    <RotateCcw className="size-3.5" aria-hidden />
                    Restore
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* The prompt, in full. If a conclusion is wrong, this is the only place
          that explains why without guessing. */}
      {developer && (
      <div className="panel overflow-hidden">
        <button
          type="button"
          onClick={() => setShowPrompt((open) => !open)}
          aria-expanded={showPrompt}
          className="flex w-full cursor-pointer items-center justify-between gap-3 px-5 py-3.5 text-left transition-colors duration-200 hover:bg-surface-sunken"
        >
          <span className="flex items-center gap-2 text-sm font-medium">
            <Sparkles className="size-4 text-muted-foreground" aria-hidden />
            Exactly what the model was given
          </span>
          <span className="flex items-center gap-2 text-xs text-muted-foreground">
            {data.input_tokens.toLocaleString()} in / {data.output_tokens.toLocaleString()} out
            <ChevronDown
              className={`size-4 transition-transform duration-200 ${showPrompt ? "rotate-180" : ""}`}
              aria-hidden
            />
          </span>
        </button>
        {showPrompt && (
          <pre className="max-h-96 overflow-auto border-t border-border px-5 py-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-muted-foreground">
            {data.prompt}
          </pre>
        )}
      </div>
      )}
    </div>
  );
}

function Field({ label, value }: { label: string; value: unknown }) {
  if (value === null || value === undefined || value === "") return null;
  if (Array.isArray(value) && value.length === 0) return null;

  return (
    <div className="rounded-xl bg-surface-sunken px-3.5 py-3">
      <p className="text-xs font-medium text-muted-foreground">{label}</p>
      {Array.isArray(value) ? (
        <ul className="mt-1.5 flex flex-wrap gap-1.5">
          {value.map((item) => (
            <li
              key={String(item)}
              className="rounded-lg bg-card px-2 py-1 text-xs font-medium text-foreground"
            >
              {String(item)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-0.5 text-sm leading-relaxed font-semibold">{String(value)}</p>
      )}
    </div>
  );
}

/** Which of the analysis's conclusions each of the five questions bears on. */
const TAKEAWAYS: Record<string, { label: string; pick: (a: BrandAnalysisBody) => unknown }[]> = {
  what_you_sell: [
    { label: "Sells", pick: (a) => a.sells },
    { label: "Product themes", pick: (a) => a.product_themes },
    { label: "Positioning", pick: (a) => a.positioning },
    { label: "Price positioning", pick: (a) => a.price_positioning?.summary },
  ],
  audience: [
    { label: "Audience", pick: (a) => a.audience },
    { label: "What sets it apart", pick: (a) => a.usps },
    { label: "Price positioning", pick: (a) => a.price_positioning?.summary },
  ],
  tone: [
    { label: "Tone", pick: (a) => a.tone },
    { label: "Voice markers", pick: (a) => a.voice_markers },
    { label: "Vocabulary it uses", pick: (a) => a.vocabulary },
  ],
  never_say: [
    { label: "Does not sell", pick: (a) => a.does_not_sell },
    { label: "Where your answers and your data disagree", pick: (a) => a.contradictions },
    { label: "Vocabulary it uses", pick: (a) => a.vocabulary },
  ],
  voice_notes: [
    { label: "Voice markers", pick: (a) => a.voice_markers },
    { label: "Vocabulary it uses", pick: (a) => a.vocabulary },
    { label: "Tone", pick: (a) => a.tone },
  ],
};

/** A list is shown by its first few entries: the tile is a glance, and the
 *  whole reading is under Facts. */
const TILE_ITEMS = 3;

function tileText(value: unknown): string | null {
  if (Array.isArray(value)) {
    const items = value.map((item) => String(item).trim()).filter(Boolean);
    if (items.length === 0) return null;
    const shown = items.slice(0, TILE_ITEMS).join(" · ");
    return items.length > TILE_ITEMS ? `${shown} · +${items.length - TILE_ITEMS} more` : shown;
  }
  if (typeof value !== "string") return null;
  return value.trim() || null;
}

/** The slice of the analysis that belongs beside one question.
 *
 *  It sits next to the answer being written so the merchant can see what
 *  Sendox already believes on the same subject, and correct it by answering.
 */
export function AnalysisTakeaways({ topic }: { topic: string }) {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [data, setData] = useState<BrandAnalysisResult | null>(null);
  const [failed, setFailed] = useState(false);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    if (!workspaceId) return;
    let live = true;
    const read = () =>
      getBrandAnalysis(workspaceId)
        .then((loaded) => {
          if (!live) return;
          setData(loaded);
          setFailed(false);
          if (loaded.generated) setRunning(false);
        })
        .catch(() => {
          if (live) setFailed(true);
        });
    void read();
    // While an analysis is being written, look again until it lands.
    if (!running) {
      return () => {
        live = false;
      };
    }
    const timer = setInterval(() => void read(), 4000);
    const giveUp = setTimeout(() => setRunning(false), 180_000);
    return () => {
      live = false;
      clearInterval(timer);
      clearTimeout(giveUp);
    };
  }, [workspaceId, running]);

  async function analyse() {
    if (!workspaceId) return;
    setRunning(true);
    try {
      await startBrandAnalysis(workspaceId);
    } catch {
      setRunning(false);
      setFailed(true);
    }
  }

  const tiles =
    data?.generated === true
      ? (TAKEAWAYS[topic] ?? [])
          .map((entry) => ({ label: entry.label, text: tileText(entry.pick(data.analysis)) }))
          .filter((tile): tile is { label: string; text: string } => tile.text !== null)
      : [];

  return (
    <aside className="panel p-5">
      <h2 className="text-[0.9375rem] font-semibold">What the AI took from this</h2>
      <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
        Saved to your brand context and used by every agent.
      </p>

      {failed && (
        <p className="mt-4 text-[0.8125rem] leading-relaxed text-muted-foreground">
          This could not be loaded just now.
        </p>
      )}

      {!failed && data === null && (
        <div className="mt-4 flex animate-pulse flex-col gap-2.5">
          <div className="h-14 rounded-xl bg-surface-sunken" />
          <div className="h-14 rounded-xl bg-surface-sunken" />
          <div className="h-14 rounded-xl bg-surface-sunken" />
        </div>
      )}

      {!failed && data !== null && !data.generated && (
        <div className="mt-4">
          <p className="rounded-xl bg-surface-sunken px-3.5 py-3 text-[0.8125rem] leading-relaxed text-subtle-foreground">
            Nothing analysed yet. Sendox reads your catalogue and storefront copy and writes
            down what they say about your brand.
          </p>
          <div className="mt-3">
            <Button variant="soft" onClick={() => void analyse()} disabled={running}>
              {running ? "Analysing…" : "Analyse my brand"}
            </Button>
          </div>
        </div>
      )}

      {!failed && data?.generated === true && tiles.length === 0 && (
        <p className="mt-4 rounded-xl bg-surface-sunken px-3.5 py-3 text-[0.8125rem] leading-relaxed text-subtle-foreground">
          Nothing was worked out on this subject yet.
        </p>
      )}

      {tiles.length > 0 && (
        <dl className="mt-4 flex flex-col gap-2.5">
          {tiles.map((tile) => (
            <div key={tile.label} className="rounded-xl bg-surface-sunken px-3.5 py-3">
              <dt className="text-xs font-medium text-muted-foreground">{tile.label}</dt>
              <dd className="mt-0.5 line-clamp-3 text-[0.8125rem] leading-snug font-semibold">
                {tile.text}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </aside>
  );
}
