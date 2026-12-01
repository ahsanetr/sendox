// The arithmetic behind the Guidelines screen: which fonts are on offer, how
// readable one colour is on another, and what exactly a save has to send.
//
// Kept out of the components because every one of these is a decision that
// can be wrong on its own, and a function is easier to be wrong about in
// private than a component is.

import type { BrandKit, BrandKitOverrides } from "@/lib/api";

// ------------------------------------------------------------------- fonts

export type FontChoice = {
  family: string;
  /** What the recipient sees when the web font does not load. */
  fallback: string;
  /** Null for a font every device already has. */
  href: string | null;
  kind: "sans" | "serif";
  /** Three or four words on its character, for someone who cannot name a font. */
  feel: string;
};

const google = (family: string, axes: string) =>
  `https://fonts.googleapis.com/css2?family=${family.replace(/ /g, "+")}:${axes}&display=swap`;

// Each axis string is the set this family really publishes. Asking Google for
// a weight a static family does not have fails the whole stylesheet rather
// than skipping the weight, so these are not interchangeable.
const FULL = "ital,wght@0,400;0,500;0,600;1,400;1,500";

const SANS_FALLBACK = "'Helvetica Neue', Helvetica, Arial, sans-serif";
const SERIF_FALLBACK = "Georgia, 'Times New Roman', serif";

export const FONTS: FontChoice[] = [
  { family: "Inter", fallback: SANS_FALLBACK, href: google("Inter", FULL), kind: "sans", feel: "Clean and neutral" },
  { family: "DM Sans", fallback: SANS_FALLBACK, href: google("DM Sans", FULL), kind: "sans", feel: "Friendly and modern" },
  { family: "Poppins", fallback: SANS_FALLBACK, href: google("Poppins", FULL), kind: "sans", feel: "Round and confident" },
  { family: "Montserrat", fallback: SANS_FALLBACK, href: google("Montserrat", FULL), kind: "sans", feel: "Bold and fashion-led" },
  { family: "Work Sans", fallback: SANS_FALLBACK, href: google("Work Sans", FULL), kind: "sans", feel: "Plain and practical" },
  { family: "Jost", fallback: SANS_FALLBACK, href: google("Jost", FULL), kind: "sans", feel: "Geometric and airy" },
  { family: "Playfair Display", fallback: SERIF_FALLBACK, href: google("Playfair Display", FULL), kind: "serif", feel: "Elegant and editorial" },
  { family: "Cormorant Garamond", fallback: SERIF_FALLBACK, href: google("Cormorant Garamond", FULL), kind: "serif", feel: "Delicate and luxurious" },
  { family: "Lora", fallback: SERIF_FALLBACK, href: google("Lora", FULL), kind: "serif", feel: "Warm and bookish" },
  { family: "Libre Baskerville", fallback: SERIF_FALLBACK, href: google("Libre Baskerville", "ital,wght@0,400;0,700;1,400"), kind: "serif", feel: "Classic and trustworthy" },
  { family: "DM Serif Display", fallback: SERIF_FALLBACK, href: google("DM Serif Display", "ital@0;1"), kind: "serif", feel: "Big and characterful" },
  { family: "Arial", fallback: "Helvetica, sans-serif", href: null, kind: "sans", feel: "Looks the same in every inbox" },
  { family: "Georgia", fallback: "'Times New Roman', serif", href: null, kind: "serif", feel: "Looks the same in every inbox" },
  { family: "Verdana", fallback: "Geneva, sans-serif", href: null, kind: "sans", feel: "Looks the same in every inbox" },
];

export const findFont = (family: string | null | undefined) =>
  FONTS.find((font) => font.family.toLowerCase() === (family ?? "").toLowerCase()) ?? null;

/** The first name in a fallback stack, for "Outlook will show Georgia". */
export const firstFallback = (fallback: string) =>
  fallback.split(",")[0].replace(/['"]/g, "").trim();

// ------------------------------------------------------------------ colour

const HEX = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i;

/** `#abc`, `ABCDEF` and `#AbCdEf` all become `#aabbcc`; anything else, null. */
export function normaliseHex(value: string): string | null {
  const match = HEX.exec(value.trim());
  if (!match) return null;
  let digits = match[1].toLowerCase();
  if (digits.length === 3) digits = [...digits].map((ch) => ch + ch).join("");
  return `#${digits}`;
}

function channels(hex: string): [number, number, number] {
  const clean = normaliseHex(hex) ?? "#000000";
  return [1, 3, 5].map((at) => parseInt(clean.slice(at, at + 2), 16)) as [number, number, number];
}

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map((value) => {
    const s = value / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast, 1 to 21. 4.5 is the line for text someone has to read. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

export const READABLE = 4.5;

/** White or near-black, whichever can be read on this colour. */
export const inkFor = (surface: string) =>
  contrast("#ffffff", surface) >= contrast("#111111", surface) ? "#ffffff" : "#111111";

/** The same hue, darkened until it can be read on `surface`.
 *
 *  Mirrors `derive._legible` in the API: scaling each channel keeps the colour
 *  the brand chose, where swapping in a stock one would hand them a colour
 *  they have never used. */
export function legible(colour: string, surface: string): string {
  const [r, g, b] = channels(colour);
  for (let step = 0; step <= 20; step += 1) {
    const factor = 1 - step * 0.05;
    const next = `#${[r, g, b]
      .map((value) => Math.round(value * factor).toString(16).padStart(2, "0"))
      .join("")}`;
    if (contrast(next, surface) >= READABLE) return next;
  }
  return "#111111";
}

// ------------------------------------------------------------ what to save

/** The groups whose fields are overridden one at a time. Everything else at
 *  the top level is replaced whole, which is how the API merges them. */
const GROUPS = ["colors", "type", "button"] as const;

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

type Loose = Record<string, unknown>;

/** Whether the merchant's value differs from what Sendox worked out. */
export function isYours(draft: BrandKit, derived: BrandKit, path: string): boolean {
  const [group, leaf] = path.split(".");
  const a = (draft as unknown as Loose)[group];
  const b = (derived as unknown as Loose)[group];
  if (!leaf) return !same(a, b);
  return !same((a as Loose | undefined)?.[leaf], (b as Loose | undefined)?.[leaf]);
}

/** The smallest request that makes the stored kit equal the draft.
 *
 *  A field that matches the derived value must not be stored as an override,
 *  even though storing it would look identical today: it would pin the field
 *  to what Sendox used to think, so the next read of the storefront could
 *  never update it. Those go in `reset` instead.
 */
export function pending(
  draft: BrandKit,
  derived: BrandKit,
  stored: BrandKitOverrides,
): { overrides: Loose; reset: string[] } {
  const overrides: Loose = {};
  const reset: string[] = [];
  const d = draft as unknown as Loose;
  const base = derived as unknown as Loose;
  const kept = stored as Loose;

  for (const key of Object.keys(d)) {
    if ((GROUPS as readonly string[]).includes(key)) {
      const group = d[key] as Loose;
      const baseGroup = (base[key] ?? {}) as Loose;
      const keptGroup = (kept[key] ?? {}) as Loose;
      for (const leaf of Object.keys(group)) {
        if (same(group[leaf], baseGroup[leaf])) {
          if (leaf in keptGroup) reset.push(`${key}.${leaf}`);
        } else if (!(leaf in keptGroup) || !same(keptGroup[leaf], group[leaf])) {
          overrides[key] = { ...((overrides[key] as Loose) ?? {}), [leaf]: group[leaf] };
        }
      }
    } else if (same(d[key], base[key])) {
      if (key in kept) reset.push(key);
    } else if (!(key in kept) || !same(kept[key], d[key])) {
      overrides[key] = d[key];
    }
  }
  return { overrides, reset };
}

export const px = (value: string, fallback: number) => {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : fallback;
};
