"use client";

import { Check, RotateCcw } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { normaliseHex } from "@/lib/brand-kit";

/** The small controls the Guidelines screen is made of.
 *
 *  Every one of them answers the same three questions in the same place: what
 *  is this, where did the current value come from, and how do I get back to
 *  what Sendox found. Someone who has never set up a brand before should not
 *  have to learn that three times.
 */

export const INPUT =
  "h-10 w-full rounded-lg border border-input bg-card px-3 text-sm outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50";

/** A titled card: one decision, or a few that belong together. */
export function Group({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="panel px-5 py-5">
      <h3 className="text-[0.9375rem] font-semibold">{title}</h3>
      {hint && (
        <p className="mt-1 max-w-prose text-[0.8125rem] leading-relaxed text-muted-foreground">
          {hint}
        </p>
      )}
      <div className="mt-4 flex flex-col gap-4">{children}</div>
    </section>
  );
}

/** "Yours", with the way back beside it. Shown only when there is a way back. */
export function Origin({
  yours,
  onReset,
  what,
}: {
  yours: boolean;
  onReset?: () => void;
  what: string;
}) {
  if (!yours || !onReset) return null;
  return (
    <button
      type="button"
      onClick={onReset}
      title={`Go back to what Sendox found for ${what}`}
      className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-full px-2 text-xs font-medium text-subtle-foreground hover:bg-surface-sunken hover:text-foreground"
    >
      <RotateCcw className="size-3" aria-hidden />
      {/* The icon alone on a narrow screen, where the label would push the
          colour's own name onto four lines. The title still says it. */}
      <span className="sr-only sm:not-sr-only">Undo my change</span>
    </button>
  );
}

/** A labelled field with its help text underneath. */
export function Field({
  label,
  help,
  yours = false,
  onReset,
  children,
}: {
  label: string;
  help?: string;
  yours?: boolean;
  onReset?: () => void;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div>
      <div className="mb-1.5 flex min-h-7 items-center gap-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <span className="ml-auto">
          <Origin yours={yours} onReset={onReset} what={label.toLowerCase()} />
        </span>
      </div>
      {children(id)}
      {help && (
        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{help}</p>
      )}
    </div>
  );
}

/** One colour, as a card that opens.
 *
 *  Closed, it is a swatch and a sentence about where the colour is used —
 *  which is what somebody choosing a colour needs to know and what a field
 *  called `on_primary_muted` does not tell them. Open, it offers the colours
 *  already on their website first, because the right answer is usually one of
 *  those and picking it is one click instead of matching a shade by eye.
 */
export function ColorField({
  label,
  where,
  value,
  onChange,
  suggestions,
  yours,
  onReset,
  origin,
}: {
  label: string;
  where: string;
  value: string;
  onChange: (hex: string) => void;
  suggestions: string[];
  yours: boolean;
  onReset: () => void;
  /** Where the value Sendox filled in came from. */
  origin?: ColourOrigin;
}) {
  const [open, setOpen] = useState(false);
  // What is being typed, which is allowed to be half a colour. The kit only
  // ever receives a whole one.
  const [typed, setTyped] = useState<string | null>(null);
  const panel = useId();
  const hexId = useId();
  const shown = typed ?? value;
  const invalid = typed !== null && normaliseHex(typed) === null;

  return (
    <div className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-border bg-card">
      <button
        type="button"
        onClick={() => setOpen((was) => !was)}
        tabIndex={-1}
        aria-hidden
        className="block h-[4.5rem] w-full shrink-0 cursor-pointer border-b border-border"
        style={{ backgroundColor: value }}
      />
      <div className="flex flex-1 flex-col px-3 pt-2.5 pb-3">
        <div className="flex items-baseline gap-2">
          <span className="min-w-0 flex-1 text-[0.8125rem] leading-snug font-semibold">
            {label}
          </span>
          <span className="tabular shrink-0 text-xs text-muted-foreground uppercase">
            {value}
          </span>
        </div>
        <p className="mt-0.5 truncate text-xs text-muted-foreground" title={where}>
          {where}
        </p>
        <div className="mt-auto flex min-h-7 items-center gap-2 pt-1.5">
          <span className="min-w-0 flex-1">
            {yours ? (
              <Origin yours={yours} onReset={onReset} what={label.toLowerCase()} />
            ) : (
              // Shown until the merchant changes the colour: after that it is
              // theirs, and where ours came from stops being the point.
              origin && (
                <span
                  className={`block truncate text-xs ${ORIGIN_TONE[origin.tone]}`}
                  title={origin.label}
                >
                  {origin.label}
                </span>
              )
            )}
          </span>
          <button
            type="button"
            onClick={() => setOpen((was) => !was)}
            aria-expanded={open}
            aria-controls={panel}
            aria-label={`${open ? "Done changing" : "Change"} ${label.toLowerCase()}`}
            className="shrink-0 cursor-pointer rounded text-xs font-bold text-primary-soft-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            {open ? "Done" : "Change"}
          </button>
        </div>
      </div>

      {open && (
        <div id={panel} className="fade-in border-t border-border bg-surface-sunken/50 px-3 py-3">
          {origin && !yours && origin.detail && (
            <p className="mb-3 rounded-md bg-card px-2.5 py-2 text-xs leading-relaxed break-words text-subtle-foreground">
              {origin.detail}
            </p>
          )}
          {suggestions.length > 0 && (
            <div className="mb-3">
              <p className="mb-1.5 text-xs font-medium text-subtle-foreground">
                Colours from your website
              </p>
              <div className="flex flex-wrap gap-1.5">
                {suggestions.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    onClick={() => {
                      setTyped(null);
                      onChange(hex);
                    }}
                    aria-label={`Use ${hex}`}
                    aria-pressed={hex === value}
                    title={hex}
                    className="grid size-8 cursor-pointer place-items-center rounded-md border border-border-strong outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
                    style={{ backgroundColor: hex }}
                  >
                    {hex === value && (
                      <Check
                        className="size-4"
                        aria-hidden
                        // Drawn in whichever of the two can be seen on the swatch.
                        style={{ color: tickOn(hex) }}
                      />
                    )}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-end gap-2.5">
            <label className="flex flex-col gap-1.5 text-xs font-medium text-subtle-foreground">
              Pick any colour
              <input
                type="color"
                value={value}
                onChange={(event) => {
                  setTyped(null);
                  onChange(event.target.value.toLowerCase());
                }}
                className="h-10 w-16 cursor-pointer rounded-md border border-input bg-card p-1"
              />
            </label>
            <div className="flex min-w-28 flex-1 flex-col gap-1.5">
              <label htmlFor={hexId} className="text-xs font-medium text-subtle-foreground">
                Or paste a code
              </label>
              <input
                id={hexId}
                value={shown}
                spellCheck={false}
                aria-invalid={invalid}
                aria-describedby={invalid ? `${hexId}-error` : undefined}
                onChange={(event) => {
                  const next = event.target.value;
                  const hex = normaliseHex(next);
                  setTyped(next);
                  if (hex) onChange(hex);
                }}
                onBlur={() => setTyped(null)}
                className={`${INPUT} font-mono ${invalid ? "border-destructive" : ""}`}
              />
            </div>
          </div>
          {invalid && (
            <p id={`${hexId}-error`} className="mt-2 text-xs text-destructive">
              A colour code looks like #1f3a2e — a hash and six letters or numbers.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/** Where a filled-in colour came from, in words a merchant can act on. */
export type ColourOrigin = {
  /** `site`: read off the storefront. `unsure`: read, but the storefront
   *  disagreed with itself. `worked`: derived from another colour.
   *  `ours`: the storefront said nothing. */
  tone: "site" | "unsure" | "worked" | "ours";
  label: string;
  detail?: string;
};

const ORIGIN_TONE: Record<ColourOrigin["tone"], string> = {
  site: "text-muted-foreground",
  unsure: "text-attention",
  worked: "text-muted-foreground",
  ours: "text-muted-foreground",
};

function tickOn(hex: string): string {
  const n = parseInt(hex.slice(1), 16);
  const brightness = ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000;
  return brightness > 150 ? "#111111" : "#ffffff";
}

/** A handful of choices shown as what they look like, one of which is picked.
 *
 *  A radio group rather than a row of buttons, so the arrow keys move within
 *  it and a screen reader says "2 of 3".
 */
export function Choices<T extends string>({
  label,
  value,
  options,
  onChange,
  columns = "sm:grid-cols-3",
}: {
  label: string;
  value: T | null;
  options: { value: T; title: string; note?: string; sample?: ReactNode }[];
  onChange: (value: T) => void;
  columns?: string;
}) {
  const name = useId();
  return (
    <fieldset>
      <legend className="mb-2 text-sm font-medium">{label}</legend>
      <div className={`grid gap-2.5 ${columns}`}>
        {options.map((option) => {
          const chosen = option.value === value;
          return (
            <label
              key={option.value}
              className={`relative flex cursor-pointer flex-col gap-2 rounded-lg border px-3.5 py-3 transition-colors duration-200 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring/50 ${
                chosen
                  ? "border-primary bg-primary-wash"
                  : "border-border bg-card hover:border-border-strong"
              }`}
            >
              <input
                type="radio"
                name={name}
                checked={chosen}
                onChange={() => onChange(option.value)}
                className="sr-only"
              />
              {option.sample && <span className="block">{option.sample}</span>}
              <span className="flex items-start gap-2">
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{option.title}</span>
                  {option.note && (
                    <span className="block text-xs leading-snug text-muted-foreground">
                      {option.note}
                    </span>
                  )}
                </span>
                {chosen && (
                  <span
                    aria-hidden
                    className="grid size-5 shrink-0 place-items-center rounded-full bg-primary text-primary-foreground"
                  >
                    <Check className="size-3" strokeWidth={3} />
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

/** A yes/no that says what "yes" means. */
export function Toggle({
  label,
  help,
  checked,
  onChange,
}: {
  label: string;
  help?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex items-start gap-3">
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative mt-0.5 h-6 w-11 shrink-0 cursor-pointer rounded-full outline-none transition-colors duration-200 focus-visible:ring-2 focus-visible:ring-ring/50 ${
          checked ? "bg-primary" : "bg-border-strong"
        }`}
      >
        <span
          aria-hidden
          className={`absolute top-0.5 left-0.5 size-5 rounded-full bg-white shadow-sm transition-transform duration-200 ${
            checked ? "translate-x-5" : ""
          }`}
        />
      </button>
      <label htmlFor={id} className="cursor-pointer">
        <span className="block text-sm font-medium">{label}</span>
        {help && (
          <span className="block text-xs leading-relaxed text-muted-foreground">{help}</span>
        )}
      </label>
    </div>
  );
}
