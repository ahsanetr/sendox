"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, Plus, X } from "lucide-react";

import {
  getBrandAnalysis,
  getBrandProfile,
  saveBrandProfile,
  type BrandAnalysisBody,
  type BrandProfile,
  type BrandTone,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button } from "@/components/app/primitives";
import { Choices, Field, Group, INPUT } from "./controls";

/** Brand & voice: what the writer is told about this brand, and all of it
 *  editable.
 *
 *  The same three decisions as the rest of the guidelines.
 *
 *  **It arrives filled in.** Sendox has already read the site, so each field
 *  holds its reading rather than an empty box. Somebody who has never written
 *  a brand brief only has to check sentences, not compose them.
 *
 *  **Anything can be corrected where it stands.** A wrong selling point is
 *  deleted with the cross beside it; a sentence is retyped in its own box.
 *  What a person changes becomes theirs — it outranks Sendox's reading from
 *  then on, survives the site being read again, and can be put back.
 *
 *  **Nothing changes until Save**, and the bar that says so is always in the
 *  same place.
 *
 *  Five cards, one question each, in the order a person would explain their
 *  shop to a new copywriter: what you sell, who buys it, how you sound, why
 *  people choose you, and what never to say.
 */

type ListKey = "usps" | "voice_markers" | "vocabulary";

type Form = {
  what_you_sell: string;
  audience: string;
  tone: BrandTone | null;
  never_say: string[];
  voice_notes: string;
  usps: string[];
  voice_markers: string[];
  vocabulary: string[];
};

const TONES: { value: BrandTone; title: string; note: string }[] = [
  { value: "warm", title: "Warm", note: "“We think you’ll love this one.”" },
  { value: "playful", title: "Playful", note: "“Guess what just landed?”" },
  { value: "direct", title: "Direct", note: "“New in. 20% off until Sunday.”" },
  { value: "luxury", title: "Refined", note: "“Introducing the new collection.”" },
  { value: "technical", title: "Expert", note: "“Now with a 40-hour battery.”" },
];

const MAX_ITEMS = 20;

/** A list, whatever the analysis sent: a model sometimes writes one string. */
function list(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value.filter((item): item is string => typeof item === "string" && item.trim() !== "");
  }
  return typeof value === "string" && value.trim() !== "" ? [value] : [];
}

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
const split = (value: string | null) =>
  (value ?? "")
    .split(/[\n,;]+/)
    .map((item) => item.trim())
    .filter(Boolean);
const same = (a: string[], b: string[]) => a.length === b.length && a.every((item, i) => item === b[i]);
const message = (reason: unknown) => (reason instanceof Error ? reason.message : String(reason));

/** What Sendox read, in the shape of the form. Empty where it read nothing. */
function readingOf(analysis: BrandAnalysisBody | null): Form {
  return {
    what_you_sell: text(analysis?.positioning),
    audience: text(analysis?.audience),
    tone: null,
    never_say: [],
    voice_notes: "",
    usps: list(analysis?.usps),
    voice_markers: list(analysis?.voice_markers),
    vocabulary: list(analysis?.vocabulary),
  };
}

/** What is in force: the person's answer where they gave one, else the reading. */
function inForce(profile: BrandProfile | null, reading: Form): Form {
  const corrected = profile?.corrections ?? {};
  return {
    what_you_sell: profile?.what_you_sell ?? reading.what_you_sell,
    audience: profile?.audience ?? reading.audience,
    tone: profile?.tone ?? null,
    never_say: split(profile?.never_say ?? null),
    voice_notes: profile?.voice_notes ?? "",
    usps: corrected.usps ?? reading.usps,
    voice_markers: corrected.voice_markers ?? reading.voice_markers,
    vocabulary: corrected.vocabulary ?? reading.vocabulary,
  };
}

type Loaded = { profile: BrandProfile; analysis: BrandAnalysisBody | null };

/** The analysis is optional: without it the form is simply empty boxes. */
async function fetchBoth(workspaceId: string): Promise<Loaded> {
  const [profile, analysis] = await Promise.all([
    getBrandProfile(workspaceId),
    getBrandAnalysis(workspaceId)
      .then((result) => (result.generated ? result.analysis : null))
      .catch(() => null),
  ]);
  return { profile, analysis };
}

export function BrandVoice() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [profile, setProfile] = useState<BrandProfile | null>(null);
  const [analysis, setAnalysis] = useState<BrandAnalysisBody | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reading = useMemo(() => readingOf(analysis), [analysis]);
  const base = useMemo(() => inForce(profile, reading), [profile, reading]);

  const accept = useCallback((next: Loaded) => {
    setProfile(next.profile);
    setAnalysis(next.analysis);
    setForm(inForce(next.profile, readingOf(next.analysis)));
  }, []);

  useEffect(() => {
    if (!workspaceId) return;
    let live = true;
    void (async () => {
      try {
        const next = await fetchBoth(workspaceId);
        if (live) accept(next);
      } catch (reason: unknown) {
        if (live) setError(message(reason));
      }
    })();
    return () => {
      live = false;
    };
  }, [workspaceId, accept]);

  const dirty =
    form !== null &&
    (form.what_you_sell !== base.what_you_sell ||
      form.audience !== base.audience ||
      form.tone !== base.tone ||
      form.voice_notes !== base.voice_notes ||
      !same(form.never_say, base.never_say) ||
      !same(form.usps, base.usps) ||
      !same(form.voice_markers, base.voice_markers) ||
      !same(form.vocabulary, base.vocabulary));

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!form) {
    return error ? (
      <p className="panel flex items-center gap-2 px-5 py-4 text-sm text-destructive" role="alert">
        <AlertTriangle className="size-4 shrink-0" aria-hidden />
        This could not be loaded. {error}
      </p>
    ) : (
      <p className="panel px-5 py-4 text-sm text-muted-foreground">Loading…</p>
    );
  }

  const edit = (patch: Partial<Form>) => {
    setSaved(false);
    setError(null);
    setForm({ ...form, ...patch });
  };

  // "Yours" means it differs from what Sendox read — whether saved or typed
  // just now — so the label and the way back appear the moment it is changed.
  const corrected = profile?.corrections ?? {};
  const yoursText = (key: "what_you_sell" | "audience") =>
    reading[key] !== "" && form[key].trim() !== reading[key];
  const yoursList = (key: ListKey) =>
    reading[key].length > 0 && (!same(form[key], reading[key]) || (key in corrected && !same(base[key], reading[key])));

  async function save() {
    if (!workspaceId || !form) return;
    setBusy(true);
    setError(null);
    try {
      // A sentence that matches Sendox's reading is not stored as the
      // person's own, so it keeps following the site when the site changes.
      const sentence = (key: "what_you_sell" | "audience") =>
        form[key].trim() === reading[key] ? "" : form[key].trim();
      const lists: Partial<Record<ListKey, string[] | null>> = {};
      for (const key of ["usps", "voice_markers", "vocabulary"] as const) {
        if (!same(form[key], base[key]) || key in corrected) {
          lists[key] = same(form[key], reading[key]) ? null : form[key];
        }
      }
      await saveBrandProfile(workspaceId, {
        what_you_sell: sentence("what_you_sell"),
        audience: sentence("audience"),
        ...(form.tone ? { tone: form.tone } : {}),
        never_say: form.never_say.join(", "),
        voice_notes: form.voice_notes.trim(),
        corrections: lists,
      });
      accept(await fetchBoth(workspaceId));
      setSaved(true);
    } catch (reason: unknown) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  const noReading = !analysis;

  return (
    <>
      {noReading && (
        <p className="panel px-5 py-4 text-sm leading-relaxed text-muted-foreground">
          <span className="font-medium text-foreground">Sendox has not written these for you yet.</span>{" "}
          Fill in what you can — every answer makes your emails sound more like you. To have
          Sendox fill them in from your website, run the brand analysis on the Brand page.
        </p>
      )}

      <Group
        title="What you sell"
        hint="One or two sentences, as you would say it to a new customer. Every email starts from this."
      >
        <Sentence
          label="Your shop in a sentence or two"
          value={form.what_you_sell}
          reading={reading.what_you_sell}
          yours={yoursText("what_you_sell")}
          placeholder="We make bamboo bedding for people who sleep hot."
          evidence={analysis?.evidence?.positioning}
          onChange={(value) => edit({ what_you_sell: value })}
        />
      </Group>

      <Group
        title="Who you are talking to"
        hint="The people who buy from you. The writer speaks to them, not to everyone."
      >
        <Sentence
          label="Your customers"
          value={form.audience}
          reading={reading.audience}
          yours={yoursText("audience")}
          placeholder="Parents of young children who want less plastic at home."
          evidence={analysis?.evidence?.audience}
          onChange={(value) => edit({ audience: value })}
        />
      </Group>

      <Group title="How you sound" hint="Pick the one closest to you. The example shows how an email would open.">
        <Choices
          label="Tone of voice"
          value={form.tone}
          options={TONES}
          onChange={(tone) => edit({ tone })}
          columns="sm:grid-cols-2 lg:grid-cols-5"
        />
        {text(analysis?.tone) && (
          <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
            What Sendox noticed on your site: {text(analysis?.tone)}
          </p>
        )}
        <div className="mt-6 flex flex-col gap-6">
          <ListField
            label="Writing habits"
            help="How your site writes. The writer copies these habits. Remove any that are not you."
            items={form.voice_markers}
            yours={yoursList("voice_markers")}
            onReset={() => edit({ voice_markers: reading.voice_markers })}
            onChange={(voice_markers) => edit({ voice_markers })}
            addLabel="Add a habit"
            placeholder="Short sentences. No exclamation marks."
          />
          <ListField
            label="Words you use"
            help="Words and phrases that sound like your brand."
            items={form.vocabulary}
            yours={yoursList("vocabulary")}
            onReset={() => edit({ vocabulary: reading.vocabulary })}
            onChange={(vocabulary) => edit({ vocabulary })}
            addLabel="Add a word"
            placeholder="cosy"
            chips
          />
        </div>
      </Group>

      <Group
        title="Why people buy from you"
        hint="Your selling points. Emails use these as reasons to buy, so remove anything that is not true."
      >
        <ListField
          label="Selling points"
          items={form.usps}
          yours={yoursList("usps")}
          onReset={() => edit({ usps: reading.usps })}
          onChange={(usps) => edit({ usps })}
          addLabel="Add a selling point"
          placeholder="Free returns for 30 days"
        />
      </Group>

      <Group title="Rules for the writer" hint="Only you set these. Sendox never guesses what you would refuse to say.">
        <div className="flex flex-col gap-6">
          <ListField
            label="Never say"
            help="Words, phrases or claims that must not appear in any email."
            items={form.never_say}
            onChange={(never_say) => edit({ never_say })}
            addLabel="Add something to avoid"
            placeholder="cheap"
            chips
          />
          <Field label="Anything else the writer should know" help="Optional. For example: “Always call them members, not customers.”">
            {(id) => (
              <textarea
                id={id}
                rows={3}
                maxLength={4000}
                value={form.voice_notes}
                onChange={(event) => edit({ voice_notes: event.target.value })}
                className={`${INPUT} h-auto py-2.5 leading-relaxed`}
              />
            )}
          </Field>
        </div>
      </Group>

      <div className="sticky bottom-4 z-10" role="status" aria-live="polite">
        {(dirty || error || saved) && (
          <div className="panel fade-in flex flex-wrap items-center gap-3 px-4 py-3">
            {error ? (
              <p className="flex min-w-0 flex-1 items-center gap-2 text-sm text-destructive">
                <AlertTriangle className="size-4 shrink-0" aria-hidden />
                <span>That did not save. {error}</span>
              </p>
            ) : dirty ? (
              <p className="min-w-0 flex-1 text-sm">
                <span className="font-medium">You have unsaved changes.</span>{" "}
                <span className="text-muted-foreground">New emails will be written from them once you save.</span>
              </p>
            ) : (
              <p className="flex min-w-0 flex-1 items-center gap-2 text-sm font-medium text-positive">
                <CheckCircle2 className="size-4 shrink-0" aria-hidden />
                Saved. New emails will be written from this.
              </p>
            )}
            {dirty && (
              <>
                <Button variant="quiet" disabled={busy} onClick={() => setForm(base)}>
                  Discard
                </Button>
                <Button disabled={busy} onClick={() => void save()}>
                  {busy && <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />}
                  Save brand & voice
                </Button>
              </>
            )}
          </div>
        )}
      </div>
    </>
  );
}

// ------------------------------------------------------------------- pieces

/** One or two sentences, with Sendox's reading as the starting text. */
function Sentence({
  label,
  value,
  reading,
  yours,
  placeholder,
  evidence,
  onChange,
}: {
  label: string;
  value: string;
  reading: string;
  yours: boolean;
  placeholder: string;
  evidence: unknown;
  onChange: (value: string) => void;
}) {
  const quotes = [...new Set(list(evidence))].slice(0, 3);
  const fromSendox = reading !== "" && !yours;
  return (
    <Field
      label={label}
      yours={yours}
      onReset={() => onChange(reading)}
      help={
        fromSendox
          ? "Sendox wrote this from your website. Change it if it is not right."
          : undefined
      }
    >
      {(id) => (
        <>
          <textarea
            id={id}
            rows={3}
            maxLength={4000}
            value={value}
            placeholder={placeholder}
            onChange={(event) => onChange(event.target.value)}
            className={`${INPUT} h-auto py-2.5 leading-relaxed`}
          />
          {fromSendox && quotes.length > 0 && (
            <details className="mt-2 text-xs">
              <summary className="cursor-pointer font-medium text-subtle-foreground">
                Where Sendox got this
              </summary>
              <ul className="mt-1.5 flex flex-col gap-1 border-l-2 border-border pl-3 leading-relaxed text-muted-foreground">
                {quotes.map((quote) => (
                  <li key={quote}>“{quote}”</li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </Field>
  );
}

/** A list a person can correct in place: retype a line, remove it, add one. */
function ListField({
  label,
  help,
  items,
  yours = false,
  onReset,
  onChange,
  addLabel,
  placeholder,
  chips = false,
}: {
  label: string;
  help?: string;
  items: string[];
  yours?: boolean;
  onReset?: () => void;
  onChange: (items: string[]) => void;
  addLabel: string;
  placeholder: string;
  chips?: boolean;
}) {
  const [draft, setDraft] = useState("");
  const full = items.length >= MAX_ITEMS;

  function add() {
    const next = draft.trim();
    if (!next || full) return;
    // Adding something already there would only look like nothing happened.
    if (!items.some((item) => item.toLowerCase() === next.toLowerCase())) onChange([...items, next]);
    setDraft("");
  }
  const remove = (index: number) => onChange(items.filter((_, at) => at !== index));

  return (
    <Field label={label} help={help} yours={yours} onReset={onReset}>
      {(id) => (
        <div className="flex flex-col gap-2">
          {items.length === 0 ? (
            <p className="rounded-lg border border-dashed border-border px-3 py-2.5 text-sm text-muted-foreground">
              Nothing here yet.
            </p>
          ) : chips ? (
            <ul className="flex flex-wrap gap-2">
              {items.map((item, index) => (
                <li
                  key={`${item}-${index}`}
                  className="flex items-center gap-1 rounded-md bg-muted py-1 pl-2.5 pr-1 text-sm"
                >
                  <span>{item}</span>
                  <button
                    type="button"
                    onClick={() => remove(index)}
                    aria-label={`Remove “${item}”`}
                    className="grid size-6 cursor-pointer place-items-center rounded text-muted-foreground transition-colors hover:bg-destructive-soft hover:text-destructive"
                  >
                    <X className="size-3.5" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <ul className="flex flex-col gap-2">
              {items.map((item, index) => (
                <li key={index} className="flex items-center gap-2">
                  <input
                    value={item}
                    maxLength={300}
                    aria-label={`${label} ${index + 1}`}
                    onChange={(event) =>
                      onChange(items.map((old, at) => (at === index ? event.target.value : old)))
                    }
                    onBlur={() => {
                      // A line emptied out is a line removed.
                      if (!item.trim()) remove(index);
                    }}
                    className={INPUT}
                  />
                  <button
                    type="button"
                    onClick={() => remove(index)}
                    aria-label={`Remove “${item}”`}
                    className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-destructive-soft hover:text-destructive"
                  >
                    <X className="size-4" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!full && (
            <div className="flex items-center gap-2">
              <input
                id={id}
                value={draft}
                maxLength={300}
                placeholder={placeholder}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    add();
                  }
                }}
                className={`${INPUT} ${chips ? "max-w-xs" : ""}`}
              />
              <button
                type="button"
                onClick={add}
                disabled={!draft.trim()}
                className="inline-flex h-10 shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-input bg-card px-3 text-sm font-medium transition-colors hover:bg-surface-sunken disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Plus className="size-4" aria-hidden />
                {addLabel}
              </button>
            </div>
          )}
        </div>
      )}
    </Field>
  );
}
