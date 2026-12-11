"use client";

import { ArrowRight, Check, Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  getBrandProfile,
  saveBrandProfile,
  type BrandProfile,
  type BrandProfilePatch,
  type BrandTone,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button } from "@/components/app/primitives";
import { AnalysisTakeaways } from "@/components/brand/brand-analysis";

/** Five questions, asked one at a time.
 *
 *  One per screen rather than a single long form, because these are the answers
 *  the copywriting agent is steered by: a merchant who skims a wall of textareas
 *  writes five thin answers, and thin answers produce generic copy that looks
 *  like the model's fault. Asking one thing at a time is what buys the detail.
 *
 *  Each step saves on the way out, so a closed tab costs at most one answer and
 *  the merchant can stop halfway without losing the rest. The list on the left
 *  is both the progress and the way back to any answer already given.
 */

export type BrandQuestionKey =
  | "what_you_sell"
  | "audience"
  | "tone"
  | "never_say"
  | "voice_notes";

type Step = {
  key: BrandQuestionKey;
  question: string;
  help: string;
  placeholder: string;
  optional?: boolean;
  kind: "text" | "tone";
};

const TONES: { value: BrandTone; label: string; example: string }[] = [
  { value: "warm", label: "Warm", example: "Glad you are here. Here is what we would pick." },
  { value: "playful", label: "Playful", example: "New thing. We are quite pleased with it." },
  { value: "direct", label: "Direct", example: "Back in stock. Three sizes left." },
  { value: "luxury", label: "Luxury", example: "Made in small numbers, by people we know." },
  { value: "technical", label: "Technical", example: "20k hydrostatic head, taped seams." },
];

const STEPS: Step[] = [
  {
    key: "what_you_sell",
    kind: "text",
    question: "What do you sell?",
    help: "In your own words, the way you would say it to someone at a market stall. Not your SEO description.",
    placeholder: "Hard-wearing outdoor clothing for people who are outside whether or not the forecast is good.",
  },
  {
    key: "audience",
    kind: "text",
    question: "Who buys from you?",
    help: "Describe the people who actually buy, not your ideal customer. 'Everyone' produces copy written for nobody.",
    placeholder: "Hikers and hill walkers in their 30s and 40s who have owned cheap gear and stopped buying it.",
  },
  {
    key: "tone",
    kind: "tone",
    question: "How should you sound?",
    help: "This one is a fixed list because it steers the writing directly. The last question is where the nuance goes.",
    placeholder: "",
  },
  {
    key: "never_say",
    kind: "text",
    optional: true,
    question: "What must Sendox never say?",
    help: "Claims you cannot stand behind, words you dislike, promises you do not make. Leave it empty if there are none.",
    placeholder: "Never say waterproof about the fleece. Never use the word 'curated'. No countdown urgency.",
  },
  {
    key: "voice_notes",
    kind: "text",
    optional: true,
    question: "Anything else about how you write?",
    help: "The nuance a dropdown cannot hold. Phrases you use, how you sign off, whether you use exclamation marks.",
    placeholder: "We write short sentences. We never use exclamation marks. We sign off 'See you out there'.",
  },
];

/** The questions, for a screen that reports on them without asking them. */
export const BRAND_QUESTIONS: { key: BrandQuestionKey; question: string }[] = STEPS.map(
  ({ key, question }) => ({ key, question }),
);

export function isAnswered(profile: BrandProfile, key: BrandQuestionKey): boolean {
  return ((profile[key] as string | null) ?? "").trim().length > 0;
}

type SaveState = "idle" | "saving" | "saved" | "error";

export function OnboardingWizard({
  onComplete,
  onProfileChange,
}: {
  onComplete?: () => void;
  /** Told whenever an answer is saved, so figures elsewhere stay true. */
  onProfileChange?: (profile: BrandProfile) => void;
}) {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [profile, setProfile] = useState<BrandProfile | null>(null);
  const [step, setStep] = useState(0);
  // The draft carries the step it belongs to, so moving between questions
  // reveals the stored answer without an effect copying one piece of state into
  // another. Mirroring them would mean two sources of truth and a render where
  // the field still shows the previous question's text.
  const [draft, setDraft] = useState<{ step: number; text: string } | null>(null);
  const [save, setSave] = useState<SaveState>("idle");
  const [error, setError] = useState<string | null>(null);

  const current = STEPS[step];
  const stored = (profile?.[current.key] as string | null) ?? "";
  const value = draft?.step === step ? draft.text : stored;
  const dirty = value !== stored;

  function edit(text: string) {
    setDraft({ step, text });
    setSave("idle");
  }

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    void getBrandProfile(workspaceId)
      .then((loaded) => {
        if (cancelled) return;
        setProfile(loaded);
        // Resume where they stopped rather than at step one: re-reading answers
        // you already gave is the fastest way to make someone abandon a wizard.
        const firstUnanswered = STEPS.findIndex(
          (s) => !s.optional && !isAnswered(loaded, s.key),
        );
        setStep(firstUnanswered === -1 ? 0 : firstUnanswered);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const persist = useCallback(
    async (patch: BrandProfilePatch) => {
      if (!workspaceId || !profile) return false;
      setSave("saving");
      setError(null);
      try {
        const result = await saveBrandProfile(workspaceId, patch);
        const next: BrandProfile = { ...profile, ...patch, complete: result.complete };
        setProfile(next);
        onProfileChange?.(next);
        setSave("saved");
        return true;
      } catch (reason: unknown) {
        setSave("error");
        setError(reason instanceof Error ? reason.message : String(reason));
        return false;
      }
    },
    [workspaceId, profile, onProfileChange],
  );

  async function goNext() {
    const ok = await persist({ [current.key]: value } as BrandProfilePatch);
    if (!ok) return;
    setDraft(null);
    if (step === STEPS.length - 1) {
      onComplete?.();
      return;
    }
    setStep(step + 1);
  }

  /** Leave for another question, keeping whatever was typed on this one. */
  async function goTo(index: number) {
    if (index === step || index < 0 || index >= STEPS.length) return;
    if (dirty) {
      const ok = await persist({ [current.key]: value } as BrandProfilePatch);
      if (!ok) return;
    }
    setDraft(null);
    setSave("idle");
    setStep(index);
  }

  if (!workspaceId) {
    return <p className="text-sm text-muted-foreground">Select a workspace first.</p>;
  }

  if (!profile) {
    if (error) {
      return (
        <p className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive-soft-foreground">
          {error}
        </p>
      );
    }
    // Shaped like the thing it is loading, so the panel does not jump.
    return (
      <div className={GRID}>
        <div className="panel h-72 animate-pulse" />
        <div className="panel animate-pulse space-y-4 p-6">
          <div className="h-3 w-40 rounded bg-muted" />
          <div className="h-6 w-2/3 rounded bg-muted" />
          <div className="h-32 w-full rounded-xl bg-muted" />
        </div>
        <div className="panel h-72 animate-pulse lg:col-span-2 xl:col-span-1" />
      </div>
    );
  }

  const canAdvance = current.optional || value.trim().length > 0;
  const fieldId = `brand-${current.key}`;
  const last = step === STEPS.length - 1;

  return (
    <div className={GRID}>
      {/* The questions, as the way in to each. */}
      <nav aria-label="Five questions" className="panel p-4">
        <h2 className="px-1 text-[0.9375rem] font-semibold">Five questions</h2>
        <p className="mt-1 px-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
          Every message Sendox writes is steered by these. A few honest sentences each.
        </p>
        <ol className="mt-3 flex flex-col gap-1">
          {STEPS.map((item, index) => {
            const done = isAnswered(profile, item.key);
            const active = index === step;
            return (
              <li key={item.key}>
                <button
                  type="button"
                  onClick={() => void goTo(index)}
                  aria-current={active ? "step" : undefined}
                  disabled={save === "saving"}
                  className={`flex w-full cursor-pointer items-center gap-3 rounded-xl px-2.5 py-2.5 text-left text-sm transition-colors duration-200 disabled:cursor-wait ${
                    active
                      ? "bg-primary-soft font-semibold text-foreground"
                      : "font-medium text-subtle-foreground hover:bg-surface-sunken hover:text-foreground"
                  }`}
                >
                  <span
                    aria-hidden
                    className={`flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
                      done
                        ? "bg-brand-deep text-primary ring-2 ring-primary/50"
                        : active
                          ? "bg-brand-deep text-brand-deep-foreground"
                          : "bg-surface-sunken text-subtle-foreground"
                    }`}
                  >
                    {done ? <Check className="size-3.5" strokeWidth={3} /> : index + 1}
                  </span>
                  <span className="min-w-0">
                    {item.question}
                    {done && <span className="sr-only"> (answered)</span>}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </nav>

      {/* The one being asked. */}
      <section className="panel min-w-0 p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs font-semibold tracking-[0.08em] text-primary-soft-foreground uppercase">
            Question {step + 1} of {STEPS.length}
          </p>
          <div className="flex gap-1" aria-hidden>
            {STEPS.map((item, index) => (
              <span
                key={item.key}
                className={`h-1 w-7 rounded-full transition-colors duration-200 ${
                  index <= step ? "bg-primary" : "bg-surface-sunken"
                }`}
              />
            ))}
          </div>
        </div>

        <h2 className="mt-4 text-[1.375rem] leading-tight font-semibold tracking-[-0.01em]">
          {current.question}
        </h2>
        {/* Helper text above the control, not inside it: a placeholder that
            explains the question disappears the moment someone starts typing. */}
        <p className="mt-2.5 max-w-prose text-[0.8125rem] leading-relaxed text-muted-foreground">
          {current.help}
          {current.optional && " Optional."}
        </p>

        <div className="mt-4">
          {current.kind === "tone" ? (
            <ToneChoice value={(value as BrandTone) || null} onChange={edit} />
          ) : (
            <>
              <label htmlFor={fieldId} className="sr-only">
                {current.question}
              </label>
              <textarea
                id={fieldId}
                value={value}
                rows={5}
                onChange={(event) => edit(event.target.value)}
                placeholder={current.placeholder}
                className="block w-full resize-y rounded-xl border border-input bg-card px-3.5 py-3 text-sm leading-relaxed text-foreground outline-none transition-colors duration-200 placeholder:text-muted-foreground/60 focus:border-ring focus:ring-2 focus:ring-ring/25"
              />
            </>
          )}
        </div>

        {/* Errors sit with the control they belong to, not at the top of a page
            the person has already scrolled past. */}
        {error && (
          <p className="mt-3 rounded-xl bg-destructive-soft px-3.5 py-2.5 text-sm text-destructive-soft-foreground">
            {error}
          </p>
        )}

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
          <Button
            variant="quiet"
            onClick={() => void goTo(step - 1)}
            disabled={step === 0 || save === "saving"}
          >
            Back
          </Button>

          <div className="flex flex-wrap items-center gap-3">
            {save === "saving" && (
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
                Saving
              </span>
            )}
            {save === "saved" && (
              <span className="flex items-center gap-1.5 text-xs font-medium text-primary-soft-foreground">
                <Check className="size-3.5" aria-hidden />
                Saved
              </span>
            )}
            <Button onClick={() => void goNext()} disabled={!canAdvance || save === "saving"}>
              {!last && <ArrowRight className="mr-2 size-4" aria-hidden />}
              {last ? "Save" : "Save & next"}
            </Button>
          </div>
        </div>
      </section>

      <div className="min-w-0 lg:col-span-2 xl:col-span-1">
        <AnalysisTakeaways topic={current.key} />
      </div>
    </div>
  );
}

/** List, question, what was learned: side by side where there is room for all
 *  three, list beside question where there is room for two, stacked on a phone. */
const GRID =
  "grid items-start gap-4 lg:grid-cols-[17.5rem_minmax(0,1fr)] xl:grid-cols-[17.5rem_minmax(0,1fr)_18.75rem]";

/** Tone, shown by example rather than by adjective.
 *
 *  "Direct" and "warm" mean different things to different people, and the
 *  merchant cannot tell which one produces the writing they want. A sample
 *  sentence in each voice is the only honest way to ask the question.
 */
function ToneChoice({
  value,
  onChange,
}: {
  value: BrandTone | null;
  onChange: (tone: BrandTone) => void;
}) {
  return (
    <fieldset>
      <legend className="text-sm font-medium">Pick the one that sounds most like you</legend>
      <div role="radiogroup" className="mt-3 grid gap-2">
        {TONES.map((tone) => {
          const selected = value === tone.value;
          return (
            <button
              key={tone.value}
              type="button"
              role="radio"
              aria-checked={selected}
              onClick={() => onChange(tone.value)}
              className={`flex cursor-pointer items-start gap-3 rounded-xl border px-4 py-3 text-left transition-colors duration-200 ${
                selected
                  ? "border-primary bg-primary-soft text-primary-soft-foreground"
                  : "border-border bg-card hover:border-border-strong"
              }`}
            >
              <span
                className={`mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border ${
                  selected ? "border-primary bg-primary" : "border-muted-foreground/40"
                }`}
                aria-hidden
              >
                {selected && <Check className="size-2.5 text-primary-foreground" />}
              </span>
              <span className="min-w-0">
                <span className="block text-sm font-semibold">{tone.label}</span>
                <span className="mt-0.5 block text-[0.8125rem] text-muted-foreground">
                  &ldquo;{tone.example}&rdquo;
                </span>
              </span>
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}
