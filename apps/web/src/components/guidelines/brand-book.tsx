"use client";

import { type ReactNode } from "react";

import {
  type BrandKit,
} from "@/lib/api";
import { inkFor } from "@/lib/brand-kit";
import { Pill } from "@/components/app/primitives";

/** The detail a studio's brand guidelines carry, inside the tabs that exist.
 *
 *  A design studio's guidelines document says what the brand is, how it
 *  speaks, how its logo sits on each background, how its colours step lighter
 *  and darker, and how big every kind of text is. A small shop has no such
 *  document. These sections are theirs, each shown in the tab where that part
 *  of the brand is already set, so the screen stays one place with tabs and
 *  does not grow a second, separate booklet.
 *
 *  **Nothing here is invented.** Sendox only has the storefront, so every
 *  statement carries where it came from: read from the site, worked out from
 *  something that was, the merchant's own choice, or Sendox's reading of the
 *  site with the lines it rests on. A part Sendox has nothing for says so.
 */

type Origin = "site" | "worked" | "ours" | "yours" | "reading";

const ORIGIN: Record<Origin, { label: string; tone: "positive" | "teal" | "attention" | "accent" | "authored" }> = {
  site: { label: "Read from your site", tone: "positive" },
  worked: { label: "Worked out for you", tone: "teal" },
  ours: { label: "Sendox default — check it", tone: "attention" },
  yours: { label: "Your choice", tone: "accent" },
  reading: { label: "Sendox's reading — check it", tone: "authored" },
};

function Source({ origin }: { origin: Origin }) {
  const { label, tone } = ORIGIN[origin];
  return <Pill tone={tone}>{label}</Pill>;
}

// ------------------------------------------------------------------- pieces

function Chapter({ title, lede, children }: { title: string; lede: string; children: ReactNode }) {
  return (
    <section className="panel px-5 py-5">
      <h3 className="text-[0.9375rem] font-semibold">{title}</h3>
      <p className="mt-1 max-w-prose text-[0.8125rem] leading-relaxed text-muted-foreground">{lede}</p>
      <div className="mt-5 flex flex-col gap-6">{children}</div>
    </section>
  );
}

function Part({ title, origin, children }: { title: string; origin?: Origin; children: ReactNode }) {
  return (
    <div>
      <div className="mb-2.5 flex flex-wrap items-center gap-2">
        <h4 className="text-[0.8125rem] font-semibold uppercase tracking-[0.06em] text-subtle-foreground">
          {title}
        </h4>
        {origin && <Source origin={origin} />}
      </div>
      {children}
    </div>
  );
}

// --------------------------------------------------------------------- logo

export function LogoGuide({
  kit,
  name,
}: {
  kit: BrandKit;
  name: string;
}) {
  const surfaces = [
    { label: "On the email background", colour: kit.colors.bg },
    { label: "On the brand band", colour: kit.colors.primary },
    { label: "On a soft panel", colour: kit.colors.tile },
    { label: "On the darkest colour", colour: kit.colors.text },
  ];
  if (!kit.logo_url) return null;
  const pick = (surface: string) =>
    // With no light version, a dark background gets the brand's name in text,
    // which is what the email does. Showing the dark logo there would be a
    // picture of something Sendox never sends.
    inkFor(surface) === "#ffffff" ? kit.logo_on_dark_url : kit.logo_url;

  return (
    <Chapter
      title="How your logo is used"
      lede="Which version of your logo goes on which background."
    >
      <>
          <Part title="Background use">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {surfaces.map((surface) => (
                <LogoTile
                  key={surface.label}
                  label={surface.label}
                  src={pick(surface.colour) ?? null}
                  surface={surface.colour}
                  name={name}
                  small
                />
              ))}
            </div>
            <p className="mt-2 text-sm text-muted-foreground">
              Sendox picks the version for you: the light one on dark colours, the dark one on
              light colours.{" "}
              {kit.logo_on_dark_url
                ? "If any of these is hard to see, change the logo or the colour."
                : "You have no light version yet, so dark backgrounds show your brand name in text. Add one above to show your logo there."}
            </p>
          </Part>
      </>
    </Chapter>
  );
}

function LogoTile({
  label,
  src,
  surface,
  name,
  missing,
  small,
}: {
  label: string;
  src: string | null;
  surface: string;
  name: string;
  missing?: string;
  small?: boolean;
}) {
  return (
    <figure>
      <div
        className={`grid place-items-center rounded-lg border border-border px-5 ${small ? "h-24" : "h-36"}`}
        style={{ background: surface }}
      >
        {src ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={src} alt={`${name} logo`} className={`object-contain ${small ? "max-h-9 max-w-[70%]" : "max-h-14 max-w-[60%]"}`} />
        ) : (
          <span className="text-sm font-semibold" style={{ color: inkFor(surface) }}>
            {name}
          </span>
        )}
      </div>
      <figcaption className="mt-1.5 text-xs text-muted-foreground">
        {label}
        {!src && missing ? ` — ${missing}` : ""}
      </figcaption>
    </figure>
  );
}

// --------------------------------------------------------------- typography

export function TypeGuide({
  kit,
}: {
  kit: BrandKit;
}) {
  const type = kit.type;
  const heading = type.heading_family ?? type.family;
  const stack = (family: string, fallback: string) => `'${family}', ${fallback}`;
  const headingStack = stack(heading, type.heading_fallback ?? type.fallback);
  const bodyStack = stack(type.family, type.fallback);
  const levels = [
    { name: "Main headline", use: "The one big line at the top", css: headingStack, size: type.hero_size, line: type.hero_line_height, weight: 600, italic: type.heading_italic, sample: "Made for everyday" },
    { name: "Section heading", use: "The title of each part of the email", css: headingStack, size: type.heading_size, line: type.heading_line_height, weight: 600, italic: false, sample: "New this week" },
    { name: "Body text", use: "Everything people read", css: bodyStack, size: type.body_size, line: type.body_line_height, weight: 400, italic: false, sample: "Clear, comfortable sentences that are easy to read on a phone." },
    { name: "Small print", use: "Prices, dates and notes", css: bodyStack, size: type.meta_size, line: "1.5", weight: 400, italic: false, sample: "Free delivery over 500 · 30-day returns" },
    { name: "Label", use: "The short line above a headline", css: bodyStack, size: type.eyebrow_size, line: "1.4", weight: 600, italic: false, sample: "JUST LANDED" },
  ];

  return (
    <Chapter
      title="Text sizes in an email"
      lede="Every kind of text an email has, shown in your typefaces at the size it is sent."
    >
      <Part title="Sizes">
        <ul className="divide-y divide-border rounded-lg border border-border">
          {levels.map((level) => (
            <li key={level.name} className="grid items-baseline gap-x-6 gap-y-1 px-5 py-4 md:grid-cols-[11rem_minmax(0,1fr)_9rem]">
              <div>
                <p className="text-sm font-semibold">{level.name}</p>
                <p className="text-xs text-muted-foreground">{level.use}</p>
              </div>
              <p
                className="min-w-0 truncate"
                style={{
                  fontFamily: level.css,
                  fontSize: level.size,
                  lineHeight: level.line,
                  fontWeight: level.weight,
                  fontStyle: level.italic ? "italic" : "normal",
                  letterSpacing: level.name === "Label" ? type.eyebrow_tracking : undefined,
                }}
              >
                {level.sample}
              </p>
              <p className="text-xs tabular-nums text-muted-foreground md:text-right">
                {level.size} · line {level.line}
              </p>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-sm text-muted-foreground">
          On a phone the main headline drops to {type.hero_size_mobile} so it does not wrap badly.
        </p>
      </Part>
    </Chapter>
  );
}
