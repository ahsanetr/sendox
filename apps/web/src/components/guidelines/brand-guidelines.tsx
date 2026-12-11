"use client";

import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Loader2,
  Monitor,
  Plus,
  RefreshCw,
  Smartphone,
  Sparkle,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  getBrandKit,
  getBrandPictures,
  getBrandProfile,
  refreshBrandKit,
  saveBrandKit,
  type BrandKit,
  type BrandKitLayers,
  type ColourSource,
  type KitButton,
  type KitPalette,
  type KitType,
  type SiteFacts,
} from "@/lib/api";
import {
  FONTS,
  READABLE,
  contrast,
  findFont,
  firstFallback,
  inkFor,
  isYours,
  legible,
  normaliseHex,
  pending,
  px,
  type FontChoice,
} from "@/lib/brand-kit";
import { useSession } from "@/lib/session";
import { PageHeader } from "@/components/app/page-header";
import { Button, Pill, PillTabs, Segmented } from "@/components/app/primitives";

import {
  Choices,
  ColorField,
  Field,
  Group,
  INPUT,
  Toggle,
  type ColourOrigin,
} from "./controls";
import { LogoGuide, TypeGuide } from "./brand-book";
import { BrandVoice } from "./brand-voice";
import { KitPreview, type PreviewDevice } from "./kit-preview";
import { AddressingTab } from "./addressing-tab";
import { ColourwaysTab } from "./colourways-tab";
import { PicturesTab } from "./pictures-tab";

/** The brand guidelines: how every email this workspace sends will look.
 *
 *  Three decisions shape the screen, all for someone who has never written a
 *  style guide and should not need to.
 *
 *  **It arrives filled in.** Sendox already read the storefront, so this is a
 *  page of things to check, not a form to complete. Every field shows the
 *  value in use, and anything the merchant changes can be put back.
 *
 *  **Choices are shown, not named.** A font is a card set in that font; a
 *  button shape is a button; a colour says where in the email it appears.
 *  Nobody is asked what "tracking" or "on-primary" means.
 *
 *  **Nothing changes until Save.** The preview follows every edit, so trying
 *  something is free, and leaving without saving loses nothing that was live.
 */

const TABS: { id: TabId; label: string }[] = [
  { id: "brand", label: "Brand & voice" },
  { id: "logo", label: "Logo" },
  { id: "colours", label: "Colours" },
  { id: "fonts", label: "Fonts & headings" },
  { id: "buttons", label: "Buttons" },
  { id: "pictures", label: "Images" },
  { id: "colourways", label: "Product colours" },
  { id: "extras", label: "Footer & extras" },
];

type TabId =
  | "brand"
  | "logo"
  | "colours"
  | "fonts"
  | "buttons"
  | "pictures"
  | "colourways"
  | "extras";

const SIZES = {
  small: { hero_size: "34px", hero_size_mobile: "28px", heading_size: "26px" },
  medium: { hero_size: "40px", hero_size_mobile: "32px", heading_size: "30px" },
  large: { hero_size: "48px", hero_size_mobile: "36px", heading_size: "34px" },
} as const;

const SPACING = {
  tight: { heading_tracking: "-1px", hero_tracking: "-1.5px" },
  normal: { heading_tracking: "0px", hero_tracking: "0px" },
  airy: { heading_tracking: "0.5px", hero_tracking: "0.5px" },
} as const;

const SHAPES = { square: "0", rounded: "6px", pill: "30px" } as const;
type Shape = keyof typeof SHAPES;

/** Every colour the kit holds, in the order the cards are shown. */
const COLOUR_KEYS = [
  "primary",
  "on_primary",
  "tile",
  "body",
  "button_bg",
  "button_text",
  "text",
  "muted",
  "bg",
  "canvas",
  "sale",
  "was",
] as const satisfies readonly (keyof KitPalette)[];

const MAX_USPS = 4;
const MAX_LINKS = 6;

const message = (reason: unknown) =>
  reason instanceof Error ? reason.message : String(reason);

const clone = (kit: BrandKit): BrandKit => JSON.parse(JSON.stringify(kit)) as BrandKit;

/** A colour part of the way from `a` to `b`, for the quieter text on a band. */
function mix(a: string, b: string, amount: number): string {
  const at = (hex: string, i: number) => parseInt(hex.slice(i, i + 2), 16);
  return `#${[1, 3, 5]
    .map((i) =>
      Math.round(at(a, i) + (at(b, i) - at(a, i)) * amount)
        .toString(16)
        .padStart(2, "0"),
    )
    .join("")}`;
}

/** The two quieter shades that sit on the brand colour follow its text. */
const onPrimaryShades = (ink: string, surface: string) => ({
  on_primary_muted: mix(ink, surface, 0.22),
  on_primary_faint: mix(ink, surface, 0.42),
});

const TITLE = "Guidelines";
const CAPTION =
  "Your logo, colours, fonts and buttons. Every email Sendox designs follows them.";

export function BrandGuidelines() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [layers, setLayers] = useState<BrandKitLayers | null>(null);
  const [draft, setDraft] = useState<BrandKit | null>(null);
  const [siteColours, setSiteColours] = useState<string[]>([]);
  const [site, setSite] = useState<SiteFacts>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"saving" | "reading" | null>(null);
  const [saved, setSaved] = useState(false);
  const [tab, setTab] = useState<TabId>("colours");
  const [device, setDevice] = useState<PreviewDevice>("desktop");
  const [pictureCount, setPictureCount] = useState<number | null>(null);

  const accept = useCallback((next: BrandKitLayers) => {
    setLayers(next);
    setDraft(clone(next.kit));
  }, []);

  useEffect(() => {
    if (!workspaceId) return;
    let live = true;
    void (async () => {
      try {
        const next = await getBrandKit(workspaceId);
        if (live) {
          accept(next);
          setError(null);
        }
      } catch (reason: unknown) {
        if (live) setError(message(reason));
      }
      // The palette is a convenience. Without it every colour can still be
      // picked by hand, so its failure is not worth an error on the screen.
      const profile = await getBrandProfile(workspaceId).catch(() => null);
      if (live && profile) {
        const found = profile.brand_colors
          .map((raw) => normaliseHex(raw))
          .filter((hex): hex is string => hex !== null);
        setSiteColours([...new Set(found)].slice(0, 12));
        setSite(profile.site_facts ?? {});
      }
      // Only for the number on the Images tab, so a failure shows no number.
      const pictures = await getBrandPictures(workspaceId).catch(() => null);
      if (live && pictures) setPictureCount(pictures.counts.usable);
    })();
    return () => {
      live = false;
    };
  }, [workspaceId, accept]);

  const changes = useMemo(
    () => (draft && layers ? pending(draft, layers.derived, layers.overrides) : null),
    [draft, layers],
  );
  const dirty =
    changes !== null && (Object.keys(changes.overrides).length > 0 || changes.reset.length > 0);

  // Leaving with unsaved edits is the one way to lose work here.
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  // The fonts in use always load; the whole catalogue only when its tab is
  // open, because that is fourteen stylesheets nobody on another tab needs.
  const fontLinks = useMemo(() => {
    const inUse = draft ? [draft.type.google_href, draft.type.heading_google_href] : [];
    const catalogue = tab === "fonts" ? FONTS.map((font) => font.href) : [];
    return [...new Set([...inUse, ...catalogue].filter((href): href is string => !!href))];
  }, [draft, tab]);
  useFontLinks(fontLinks);

  if (!workspaceId) {
    return (
      <>
        <PageHeader title={TITLE} description={CAPTION} />
        <Notice>Choose a workspace to see its brand guidelines.</Notice>
      </>
    );
  }
  if (error && !draft) {
    return (
      <>
        <PageHeader title={TITLE} description={CAPTION} />
        <Notice tone="critical">Could not load your guidelines. {error}</Notice>
      </>
    );
  }
  if (!draft || !layers) {
    return (
      <>
        <PageHeader title={TITLE} description={CAPTION} />
        <Notice>
          <Loader2 className="size-4 animate-spin" aria-hidden /> Loading your guidelines…
        </Notice>
      </>
    );
  }

  const derived = layers.derived;
  const yours = (path: string) => isYours(draft, derived, path);

  const edit = (patch: Partial<BrandKit>) => {
    setSaved(false);
    setDraft((was) => (was ? { ...was, ...patch } : was));
  };
  const editColors = (patch: Partial<KitPalette>) => {
    setSaved(false);
    setDraft((was) => (was ? { ...was, colors: { ...was.colors, ...patch } } : was));
  };
  const editType = (patch: Partial<KitType>) => {
    setSaved(false);
    setDraft((was) => (was ? { ...was, type: { ...was.type, ...patch } } : was));
  };
  const editButton = (patch: Partial<KitButton>) => {
    setSaved(false);
    setDraft((was) => (was ? { ...was, button: { ...was.button, ...patch } } : was));
  };

  /** Put fields back to what Sendox worked out, named as `colors.sale`. */
  const undo = (...paths: string[]) => {
    setSaved(false);
    setDraft((was) => {
      if (!was) return was;
      const next = clone(was) as unknown as Record<string, Record<string, unknown>>;
      const base = derived as unknown as Record<string, Record<string, unknown>>;
      for (const path of paths) {
        const [group, leaf] = path.split(".");
        if (leaf) next[group][leaf] = base[group][leaf];
        else next[group] = base[group];
      }
      return next as unknown as BrandKit;
    });
  };

  /** The brand colour carries its text with it: a new colour that the old
   *  text cannot be read on switches the text, rather than leaving a footer
   *  nobody can read until the merchant notices. Buttons follow too, for as
   *  long as they are still the brand colour. */
  const setPrimary = (hex: string) => {
    const c = draft.colors;
    const patch: Partial<KitPalette> = { primary: hex };
    const ink = contrast(c.on_primary, hex) >= READABLE ? c.on_primary : inkFor(hex);
    patch.on_primary = ink;
    Object.assign(patch, onPrimaryShades(ink, hex));
    if (c.button_bg === c.primary) {
      patch.button_bg = hex;
      if (contrast(c.button_text, hex) < READABLE) patch.button_text = inkFor(hex);
    }
    editColors(patch);
  };
  const setOnPrimary = (hex: string) =>
    editColors({ on_primary: hex, ...onPrimaryShades(hex, draft.colors.primary) });
  const setButtonBg = (hex: string) =>
    editColors({
      button_bg: hex,
      ...(contrast(draft.colors.button_text, hex) < READABLE
        ? { button_text: inkFor(hex) }
        : {}),
    });

  async function save() {
    if (!workspaceId || !changes || !draft) return;
    setBusy("saving");
    setError(null);
    try {
      // Rows left blank are an unfinished thought, not a claim with no words.
      const overrides = { ...changes.overrides };
      if ("usps" in overrides) overrides.usps = draft.usps.filter((usp) => usp.lead.trim());
      if ("footer_links" in overrides) {
        overrides.footer_links = draft.footer_links.filter(
          (link) => link.label.trim() && link.url.trim(),
        );
      }
      accept(await saveBrandKit(workspaceId, overrides, changes.reset));
      setSaved(true);
    } catch (reason: unknown) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function reread() {
    if (!workspaceId) return;
    setBusy("reading");
    setError(null);
    try {
      accept(await refreshBrandKit(workspaceId));
    } catch (reason: unknown) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  const yourCount = countYours(draft, derived);
  const source = domainOf(derived.site_url);
  const unsaved = changes ? namesOf(changes) : null;

  const tabs = TABS.map((item) => ({
    ...item,
    ...(item.id === "colours" ? { count: COLOUR_KEYS.length } : {}),
    ...(item.id === "pictures" && pictureCount !== null ? { count: pictureCount } : {}),
  }));

  return (
    <>
      <PageHeader
        title={TITLE}
        description={CAPTION}
        action={
          <Button
            variant="quiet"
            disabled={busy !== null || dirty}
            onClick={() => void reread()}
          >
            {busy === "reading" ? (
              <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
            ) : (
              <RefreshCw className="mr-2 size-4" aria-hidden />
            )}
            Re-read my website
          </Button>
        }
      />

      <div className="px-4 pt-5 sm:px-8">
        {/* What this page is, in the two sentences that make the rest of it
            unsurprising. */}
        <div className="panel mb-5 flex items-start gap-3 px-5 py-4">
          <Sparkle className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden />
          <div className="min-w-0">
            <p className="text-sm font-semibold">
              Sendox filled this in from {source ?? "your website"}. Check it, and change
              anything that is not you.
            </p>
            <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
              The preview updates as you go. Your emails only change when you press Save.
              {yourCount > 0 && (
                <>
                  {` You have changed ${yourCount} ${yourCount === 1 ? "thing" : "things"} so far. `}
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => {
                      setSaved(false);
                      setDraft(clone(derived));
                    }}
                    className="prose-link cursor-pointer font-semibold disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Undo all my changes
                  </button>
                </>
              )}
            </p>
          </div>
        </div>

        <PillTabs tabs={tabs} value={tab} onChange={setTab} label="Guidelines" />

        <div className="mt-5 grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_23.75rem]">
          <div
            role="tabpanel"
            aria-label={TABS.find((item) => item.id === tab)?.label}
            className="rise flex min-w-0 flex-col gap-4"
            key={tab}
          >
            {tab === "brand" && (
              <>
                <AddressingTab />
                <BrandVoice />
              </>
            )}
            {tab === "logo" && (
              <LogoTab
                draft={draft}
                edit={edit}
                undo={undo}
                yours={yours}
                inlineSvg={site.logo_is_inline_svg === true}
              />
            )}
            {tab === "logo" && <LogoGuide kit={draft} name={draft.name} />}
            {tab === "colours" && (
              <ColoursTab
                colors={draft.colors}
                button={draft.button}
                sources={layers.colour_sources ?? {}}
                suggestions={siteColours}
                editColors={editColors}
                editButton={editButton}
                setPrimary={setPrimary}
                setOnPrimary={setOnPrimary}
                setButtonBg={setButtonBg}
                undo={undo}
                yours={yours}
              />
            )}
            {tab === "fonts" && (
              <FontsTab
                type={draft.type}
                editType={editType}
                undo={undo}
                yours={yours}
                wanted={site.fonts?.body?.wanted || site.fonts?.heading?.wanted || ""}
              />
            )}
            {tab === "fonts" && <TypeGuide kit={draft} />}
            {tab === "buttons" && (
              <ButtonsTab
                draft={draft}
                editButton={editButton}
                goToColours={() => setTab("colours")}
              />
            )}
            {tab === "pictures" && <PicturesTab onCount={setPictureCount} />}
            {tab === "colourways" && <ColourwaysTab />}
            {tab === "extras" && (
              <ExtrasTab draft={draft} edit={edit} undo={undo} yours={yours} />
            )}
          </div>

          <aside className="panel min-w-0 p-[1.125rem] xl:sticky xl:top-4">
            <div className="mb-3.5 flex flex-wrap items-center gap-2.5">
              <h2 className="text-[0.9375rem] font-semibold">Preview</h2>
              <Pill tone="neutral">{dirty ? "unsaved changes" : "As saved"}</Pill>
              <div className="ml-auto">
                <Segmented
                  label="Preview size"
                  value={device}
                  onChange={setDevice}
                  options={[
                    {
                      id: "desktop",
                      label: (
                        <>
                          <Monitor className="size-4" aria-hidden />
                          <span className="sr-only">Computer</span>
                        </>
                      ),
                    },
                    {
                      id: "phone",
                      label: (
                        <>
                          <Smartphone className="size-4" aria-hidden />
                          <span className="sr-only">Phone</span>
                        </>
                      ),
                    },
                  ]}
                />
              </div>
            </div>
            <PreviewFrame kit={draft} device={device} />
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              A sample layout with made-up products, to show where each choice lands. Real
              emails use your photos, and some inboxes show fonts and rounded corners
              differently.
            </p>
          </aside>
        </div>

        {/* Always in the same place, so "did that save?" has one answer. */}
        <div className="sticky bottom-4 z-10 mt-6" role="status" aria-live="polite">
          {(dirty || error || saved) && (
            <div className="fade-in flex flex-wrap items-center gap-x-3 gap-y-3 rounded-2xl bg-brand-deep px-5 py-3 text-brand-deep-foreground shadow-lg">
              {error ? (
                <p className="flex min-w-0 flex-1 basis-56 items-center gap-3 text-sm font-medium">
                  <AlertTriangle className="size-5 shrink-0 text-primary" aria-hidden />
                  <span>That did not save. {error}</span>
                </p>
              ) : dirty ? (
                <p className="flex min-w-0 flex-1 basis-56 items-center gap-3 text-sm font-medium">
                  <AlertCircle className="size-5 shrink-0 text-primary" aria-hidden />
                  <span className="min-w-0">
                    {unsaved
                      ? `${unsaved.length} unsaved ${unsaved.length === 1 ? "change" : "changes"} — ${unsaved.join(", ")}`
                      : "Unsaved changes"}
                  </span>
                </p>
              ) : (
                <p className="flex min-w-0 flex-1 items-center gap-3 py-2 text-sm font-medium">
                  <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden />
                  Saved. New emails will use these guidelines.
                </p>
              )}
              {dirty && (
                <div className="ml-auto flex flex-wrap items-center gap-2.5">
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => {
                      setDraft(clone(layers.kit));
                      setError(null);
                    }}
                    className="inline-flex h-10 shrink-0 cursor-pointer items-center justify-center rounded-full border border-brand-deep-muted/50 px-5 font-medium text-brand-deep-foreground transition-colors duration-200 hover:bg-brand-deep-raised disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Discard
                  </button>
                  <Button disabled={busy !== null} onClick={() => void save()}>
                    {busy === "saving" ? (
                      <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
                    ) : (
                      <CheckCircle2 className="mr-2 size-4" aria-hidden />
                    )}
                    Save guidelines
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ preview

/** The sample email, scaled to whatever room the card has.
 *
 *  The email is laid out at its real width and zoomed to fit, so the phone
 *  view is the same email at a phone's width rather than a squeezed desktop.
 */
function PreviewFrame({ kit, device }: { kit: BrandKit; device: PreviewDevice }) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const node = frame.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const emailWidth = device === "phone" ? PHONE_WIDTH : DESKTOP_WIDTH;
  return (
    <div
      className={`mx-auto overflow-hidden rounded-xl border border-border ${
        device === "phone" ? "max-w-[17.5rem]" : ""
      }`}
    >
      <div ref={frame} className="max-h-[70vh] overflow-x-hidden overflow-y-auto">
        {width > 0 && <KitPreview kit={kit} device={device} scale={width / emailWidth} />}
      </div>
    </div>
  );
}

const DESKTOP_WIDTH = 600;
const PHONE_WIDTH = 375;

// ------------------------------------------------------------ what changed

/** What each saved field is called on this screen. Fields that only ever move
 *  with another one (the quieter shades on the brand colour, a font's fallback)
 *  share its name, or have none. */
const CHANGE_NAMES: Record<string, string | null> = {
  "colors.primary": "Brand colour",
  "colors.on_primary": "Text on brand colour",
  "colors.on_primary_muted": null,
  "colors.on_primary_faint": null,
  "colors.button_bg": "Button colour",
  "colors.button_text": "Button text",
  "colors.text": "Headings colour",
  "colors.body": "Body text colour",
  "colors.muted": "Small print colour",
  "colors.bg": "Email background",
  "colors.tile": "Soft background",
  "colors.canvas": "Outside the email",
  "colors.sale": "Sale price colour",
  "colors.was": "Old price colour",
  "type.family": "Body font",
  "type.fallback": "Body font",
  "type.google_href": "Body font",
  "type.heading_family": "Heading font",
  "type.heading_fallback": "Heading font",
  "type.heading_google_href": "Heading font",
  "type.hero_size": "Heading size",
  "type.hero_size_mobile": "Heading size",
  "type.heading_size": "Heading size",
  "type.heading_tracking": "Letter spacing",
  "type.hero_tracking": "Letter spacing",
  "type.heading_italic": "Italic headings",
  "type.body_size": "Body text size",
  "button.radius": "Button corners",
  "button.uppercase": "Button capitals",
  "button.letter_spacing": "Button capitals",
  "button.closing_radius": "Final button shape",
  logo_url: "Logo",
  logo_on_dark_url: "Footer logo",
  logo_width: "Logo size",
  name: "Brand name",
  site_url: "Shop address",
  announcement: "Announcement bar",
  usps: "Reasons to buy",
  footer_links: "Footer links",
  footer_note: "Footer note",
  legal: "Company address",
};

/** The unsaved changes by name, or null when one of them has no name here —
 *  a count that left something out would be a wrong count. */
function namesOf(changes: ReturnType<typeof pending>): string[] | null {
  const paths = [...changes.reset];
  for (const [key, value] of Object.entries(changes.overrides)) {
    if (key === "colors" || key === "type" || key === "button") {
      for (const leaf of Object.keys(value as Record<string, unknown>)) {
        paths.push(`${key}.${leaf}`);
      }
    } else {
      paths.push(key);
    }
  }
  const names = new Set<string>();
  for (const path of paths) {
    if (!(path in CHANGE_NAMES)) return null;
    const name = CHANGE_NAMES[path];
    if (name) names.add(name);
  }
  return names.size > 0 ? [...names] : null;
}

/** "yourshop.com" from the address Sendox read, or null when it has none. */
function domainOf(url: string | null | undefined): string | null {
  const raw = (url ?? "").trim();
  if (!raw) return null;
  try {
    const host = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`).hostname.replace(
      /^www\./,
      "",
    );
    return host.includes(".") ? host : null;
  } catch {
    return null;
  }
}

type TabProps = {
  undo: (...paths: string[]) => void;
  yours: (path: string) => boolean;
};

// --------------------------------------------------------------------- logo

function LogoTab({
  draft,
  edit,
  undo,
  yours,
  inlineSvg,
}: TabProps & {
  draft: BrandKit;
  edit: (patch: Partial<BrandKit>) => void;
  inlineSvg: boolean;
}) {
  const width = px(draft.logo_width, 120);
  return (
    <>
      {/* Said only when it explains an empty slot. "We found no logo" leaves
          a merchant wondering what is wrong with their site; this says
          nothing is, and what to do. */}
      {inlineSvg && !draft.logo_url && (
        <div className="rounded-2xl border border-border bg-attention-soft px-4 py-3 text-sm leading-relaxed text-attention-soft-foreground">
          <span className="font-medium">Your logo could not be copied from your site.</span>{" "}
          It is drawn there as code rather than saved as an image, and emails can only
          show image files. Paste a link to a PNG of your logo below — until then your
          brand name is shown as text.
        </div>
      )}
      <Group
        title="Your logo"
        hint="It sits at the top of every email on a light background, and at the bottom on your brand colour. Most brands need a second, light version for the bottom."
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <LogoTile
            caption="At the top of the email"
            url={draft.logo_url}
            name={draft.name}
            width={width}
            background={draft.colors.bg}
            ink={draft.colors.text}
          />
          <LogoTile
            caption="In the footer"
            url={draft.logo_on_dark_url}
            name={draft.name}
            width={width}
            background={draft.colors.primary}
            ink={draft.colors.on_primary}
          />
        </div>

        <Field
          label="Logo for light backgrounds"
          help="Paste the web address of the image. A PNG with a transparent background works best. Leave it empty to show your brand name as text."
          yours={yours("logo_url")}
          onReset={() => undo("logo_url")}
        >
          {(id) => (
            <input
              id={id}
              type="url"
              inputMode="url"
              value={draft.logo_url ?? ""}
              placeholder="https://yourshop.com/logo.png"
              onChange={(event) => edit({ logo_url: event.target.value.trim() || null })}
              className={INPUT}
            />
          )}
        </Field>
        <Field
          label="Logo for dark backgrounds"
          help="A white or light version of the same logo. Leave it empty and the footer shows your brand name as text instead."
          yours={yours("logo_on_dark_url")}
          onReset={() => undo("logo_on_dark_url")}
        >
          {(id) => (
            <input
              id={id}
              type="url"
              inputMode="url"
              value={draft.logo_on_dark_url ?? ""}
              placeholder="https://yourshop.com/logo-white.png"
              onChange={(event) =>
                edit({ logo_on_dark_url: event.target.value.trim() || null })
              }
              className={INPUT}
            />
          )}
        </Field>
        <Field
          label={`Logo size — ${width}px wide`}
          help="Wide logos usually want more; square marks want less."
          yours={yours("logo_width")}
          onReset={() => undo("logo_width")}
        >
          {(id) => (
            <input
              id={id}
              type="range"
              min={60}
              max={240}
              step={10}
              value={width}
              onChange={(event) => edit({ logo_width: `${event.target.value}px` })}
              className="w-full cursor-pointer accent-[var(--primary)]"
            />
          )}
        </Field>
      </Group>

      <Group title="Your brand">
        <Field
          label="Brand name"
          help="Shown wherever there is no logo, and in the footer."
          yours={yours("name")}
          onReset={() => undo("name")}
        >
          {(id) => (
            <input
              id={id}
              value={draft.name}
              maxLength={80}
              onChange={(event) => edit({ name: event.target.value })}
              className={INPUT}
            />
          )}
        </Field>
        <Field
          label="Your shop's address"
          help="Where the logo takes people when they click it."
          yours={yours("site_url")}
          onReset={() => undo("site_url")}
        >
          {(id) => (
            <input
              id={id}
              type="url"
              inputMode="url"
              value={draft.site_url}
              placeholder="https://yourshop.com"
              onChange={(event) => edit({ site_url: event.target.value.trim() })}
              className={INPUT}
            />
          )}
        </Field>
      </Group>
    </>
  );
}

function LogoTile({
  caption,
  url,
  name,
  width,
  background,
  ink,
}: {
  caption: string;
  url: string | null;
  name: string;
  width: number;
  background: string;
  ink: string;
}) {
  return (
    <figure className="overflow-hidden rounded-lg border border-border">
      <div
        className="grid h-28 place-items-center px-4"
        style={{ backgroundColor: background, color: ink }}
      >
        {url ? (
          // eslint-disable-next-line @next/next/no-img-element -- a merchant's own URL, on any host
          <img src={url} alt="" style={{ width: Math.min(width, 200), maxHeight: 80 }} className="object-contain" />
        ) : (
          <span className="text-lg font-medium">{name}</span>
        )}
      </div>
      <figcaption className="border-t border-border bg-card px-3 py-2 text-xs text-muted-foreground">
        {caption}
        {!url && " — showing your name, because there is no logo for it"}
      </figcaption>
    </figure>
  );
}

// ------------------------------------------------------------------ colours

/** Turn the API's account of a colour into a line a merchant can read.
 *
 *  The selector or variable is shown, technical as it is, because it is the
 *  one thing that lets somebody check the claim: search the theme for it and
 *  the colour is there. A confidence number is not shown — "sure" and "worth
 *  checking" are what the number is for. */
function originOf(source: ColourSource | undefined): ColourOrigin | undefined {
  if (!source) return undefined;
  if (source.status === "default") {
    return {
      tone: "ours",
      label: "Sendox's default",
      detail:
        "Your site does not state this colour anywhere Sendox can read, so this is a safe default. Change it if it is not right.",
    };
  }
  if (source.status === "inferred") {
    return {
      tone: "worked",
      label: "Worked out for you",
      detail: `Not read from your site directly — worked out from ${source.source}.`,
    };
  }
  const times = source.occurrences ?? 0;
  const used = times > 1 ? `, used ${times} times` : "";
  const from =
    source.method === "rule"
      ? `the rule for ${source.source} in your theme's stylesheet`
      : `the theme setting ${source.source}`;
  if ((source.confidence ?? 1) < 0.5) {
    return {
      tone: "unsure",
      label: "From your site — check it",
      detail: `Read from ${from}${used}. Your stylesheet also points at other colours for this, so Sendox is not sure it picked the right one.`,
    };
  }
  return {
    tone: "site",
    label: "From your site",
    detail: `Read from ${from}${used}.`,
  };
}

function ColoursTab({
  colors,
  button,
  sources,
  suggestions,
  editColors,
  editButton,
  setPrimary,
  setOnPrimary,
  setButtonBg,
  undo,
  yours,
}: TabProps & {
  colors: KitPalette;
  button: KitButton;
  sources: Partial<Record<keyof KitPalette, ColourSource>>;
  suggestions: string[];
  editColors: (patch: Partial<KitPalette>) => void;
  editButton: (patch: Partial<KitButton>) => void;
  setPrimary: (hex: string) => void;
  setOnPrimary: (hex: string) => void;
  setButtonBg: (hex: string) => void;
}) {
  const onPrimaryPaths = [
    "colors.on_primary",
    "colors.on_primary_muted",
    "colors.on_primary_faint",
  ];

  /** What each colour is called, where it lands, and — for the three that
   *  carry another colour with them — how it is set and put back. */
  const cards: Record<
    (typeof COLOUR_KEYS)[number],
    { label: string; where: string; onChange?: (hex: string) => void; resets?: string[] }
  > = {
    primary: {
      label: "Brand colour",
      where: "Top bar, closing banner, footer",
      onChange: setPrimary,
      resets: [
        "colors.primary",
        ...onPrimaryPaths,
        // Buttons that followed the brand colour here go back with it.
        ...(colors.button_bg === colors.primary
          ? ["colors.button_bg", "colors.button_text"]
          : []),
      ],
    },
    on_primary: {
      label: "Text on brand colour",
      where: "Words on top of the brand colour",
      onChange: setOnPrimary,
      resets: onPrimaryPaths,
    },
    tile: { label: "Soft background", where: "Behind product photos and quiet sections" },
    body: { label: "Body text", where: "Paragraphs" },
    button_bg: {
      label: "Button colour",
      where: "The one thing you want clicked",
      onChange: setButtonBg,
      resets: ["colors.button_bg", "colors.button_text"],
    },
    button_text: { label: "Button text", where: "The words on the button" },
    text: { label: "Headings", where: "Headlines and product names" },
    muted: { label: "Small print", where: "Labels, captions and prices not on sale" },
    bg: { label: "Email background", where: "Behind your content — usually white" },
    canvas: { label: "Outside the email", where: "The margin on a wide screen" },
    sale: { label: "Sale price", where: "A reduced price, so it catches the eye" },
    was: { label: "Old price", where: "The crossed-out price beside it" },
  };

  const shape =
    (Object.keys(SHAPES) as Shape[]).find((key) => SHAPES[key] === button.radius) ?? "other";

  return (
    <>
      <Readability
        colors={colors}
        editColors={editColors}
        setOnPrimary={setOnPrimary}
      />

      <Group title="Brand colours">
        <div className="grid items-start gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {COLOUR_KEYS.map((key) => {
            const card = cards[key];
            const resets = card.resets ?? [`colors.${key}`];
            return (
              <ColorField
                key={key}
                label={card.label}
                where={card.where}
                value={colors[key]}
                onChange={card.onChange ?? ((hex) => editColors({ [key]: hex }))}
                suggestions={suggestions}
                yours={resets.some((path) => yours(path))}
                onReset={() => undo(...resets)}
                origin={originOf(sources[key])}
              />
            );
          })}
        </div>
      </Group>

      <Group title="Button style">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
          <Segmented<Shape | "other">
            label="Button corners"
            value={shape}
            onChange={(key) => {
              if (key !== "other") editButton({ radius: SHAPES[key] });
            }}
            options={[
              { id: "square", label: "Square" },
              { id: "rounded", label: "Rounded" },
              { id: "pill", label: "Pill" },
            ]}
          />
          <div className="flex flex-wrap items-center gap-x-5 gap-y-3" aria-hidden>
            <span
              className="inline-block text-xs font-semibold"
              style={{
                background: colors.button_bg,
                color: colors.button_text,
                borderRadius: button.radius === "0" ? 0 : button.radius,
                padding: "0.75rem 1.375rem",
                letterSpacing: button.uppercase ? "0.09em" : "0.02em",
                textTransform: button.uppercase ? "uppercase" : "none",
              }}
            >
              Shop now
            </span>
            <span
              className="inline-flex items-center gap-1.5 text-[0.8125rem] font-semibold"
              style={{ color: colors.text }}
            >
              See everything
              <ArrowRight className="size-3.5" aria-hidden />
            </span>
          </div>
        </div>
      </Group>
    </>
  );
}

/** Whether the text can be read, in words, with the fix one click away.
 *
 *  This is the check a designer does by eye and a merchant does not know to
 *  do. It never blocks a save — a brand is allowed its pale grey — it only
 *  makes sure the choice was a choice.
 */
function Readability({
  colors,
  editColors,
  setOnPrimary,
}: {
  colors: KitPalette;
  editColors: (patch: Partial<KitPalette>) => void;
  setOnPrimary: (hex: string) => void;
}) {
  const checks: { what: string; text: string; surface: string; fix: () => void }[] = [
    {
      what: "The text on your brand colour",
      text: colors.on_primary,
      surface: colors.primary,
      fix: () => setOnPrimary(inkFor(colors.primary)),
    },
    {
      what: "The words on your buttons",
      text: colors.button_text,
      surface: colors.button_bg,
      fix: () => editColors({ button_text: inkFor(colors.button_bg) }),
    },
    {
      what: "Your headings",
      text: colors.text,
      surface: colors.bg,
      fix: () => editColors({ text: legible(colors.text, colors.bg) }),
    },
    {
      what: "Your body text",
      text: colors.body,
      surface: colors.bg,
      fix: () => editColors({ body: legible(colors.body, colors.bg) }),
    },
    {
      what: "Your sale price",
      text: colors.sale,
      surface: colors.bg,
      fix: () => editColors({ sale: legible(colors.sale, colors.bg) }),
    },
  ];
  const failing = checks.filter((check) => contrast(check.text, check.surface) < READABLE);

  if (failing.length === 0) {
    // The figure is the weakest pair, so it is true of every one of them.
    const lowest = Math.min(...checks.map((check) => contrast(check.text, check.surface)));
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-2xl border border-primary/25 bg-primary-soft px-4 py-3 text-sm">
        <CheckCircle2 className="size-[1.125rem] shrink-0 text-primary-deep" aria-hidden />
        <span className="min-w-0 flex-1 basis-56">
          <span className="font-semibold">Easy to read.</span> Every piece of text stands out
          clearly from what is behind it.
        </span>
        <span
          className="tabular shrink-0 text-xs font-medium text-muted-foreground"
          title="The lowest contrast between any text and what is behind it"
        >
          {lowest >= 7 ? "AAA" : "AA"} · {lowest.toFixed(1)} : 1
        </span>
      </div>
    );
  }

  return (
    <div className="rounded-2xl border border-border bg-attention-soft px-4 py-3.5 text-attention-soft-foreground">
      <p className="flex items-center gap-2 text-sm font-semibold">
        <AlertTriangle className="size-4 shrink-0" aria-hidden />
        {failing.length === 1 ? "One thing is" : `${failing.length} things are`} hard to read
      </p>
      <ul className="mt-2.5 flex flex-col gap-2">
        {failing.map((check) => (
          <li key={check.what} className="flex flex-wrap items-center gap-3 text-sm">
            <span
              aria-hidden
              className="grid h-8 w-12 shrink-0 place-items-center rounded-md border border-border-strong text-xs font-semibold"
              style={{ backgroundColor: check.surface, color: check.text }}
            >
              Aa
            </span>
            <span className="min-w-0 flex-1">
              {check.what} {check.what.startsWith("The words") ? "are" : "is"} too close to
              the colour behind {check.what.startsWith("The words") ? "them" : "it"}.
            </span>
            <button
              type="button"
              onClick={check.fix}
              className="h-8 shrink-0 cursor-pointer rounded-full border border-border-strong bg-card px-3.5 text-xs font-semibold text-foreground hover:bg-surface-sunken"
            >
              Fix it for me
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

// -------------------------------------------------------------------- fonts

const SAME = "__same__";

function FontsTab({
  type,
  editType,
  undo,
  yours,
  wanted,
}: TabProps & {
  type: KitType;
  editType: (patch: Partial<KitType>) => void;
  /** The brand's own typeface, when it is one no inbox can load. */
  wanted: string;
}) {
  // A family set before this screen existed, or by hand, is kept on offer
  // rather than silently replaced by the nearest thing in the list.
  const bodyOptions = useMemo<FontChoice[]>(() => {
    if (findFont(type.family)) return FONTS;
    return [
      {
        family: type.family,
        fallback: type.fallback,
        href: type.google_href,
        kind: "sans",
        feel: "Your current font",
      },
      ...FONTS,
    ];
  }, [type.family, type.fallback, type.google_href]);

  const headingFamily =
    type.heading_family && type.heading_family !== type.family ? type.heading_family : SAME;
  const headingFont = headingFamily === SAME ? type.family : headingFamily;
  const headingStack = `'${headingFont}', ${
    headingFamily === SAME ? type.fallback : (type.heading_fallback ?? type.fallback)
  }`;

  const size =
    (Object.keys(SIZES) as (keyof typeof SIZES)[]).find(
      (key) => SIZES[key].hero_size === type.hero_size,
    ) ?? null;
  const spacing =
    (Object.keys(SPACING) as (keyof typeof SPACING)[]).find(
      (key) => SPACING[key].heading_tracking === type.heading_tracking,
    ) ?? null;

  const bodyFont = findFont(type.family);
  const fallbackName = firstFallback(type.fallback);

  const card = (font: FontChoice, sampleText: string) => ({
    value: font.family,
    title: font.family,
    note: font.feel,
    sample: (
      <span
        className="block truncate text-[1.375rem] leading-tight text-foreground"
        style={{ fontFamily: `'${font.family}', ${font.fallback}` }}
      >
        {sampleText}
      </span>
    ),
  });

  return (
    <>
      <div className="rounded-2xl border border-border bg-teal-soft px-4 py-3 text-sm leading-relaxed text-teal">
        <span className="font-medium">Good to know.</span>{" "}
        {bodyFont && bodyFont.href === null
          ? `${type.family} is on every device, so everyone sees exactly this.`
          : `Outlook and some Gmail inboxes cannot load web fonts. People there will see ${fallbackName} instead, which is chosen to look as close as possible.`}
      </div>

      {wanted && (
        <div className="rounded-2xl border border-border bg-surface-sunken px-4 py-3 text-sm leading-relaxed">
          <span className="font-medium">Your site uses its own typeface, {wanted}.</span>{" "}
          <span className="text-muted-foreground">
            Emails cannot load a custom font, so Sendox chose {type.family} — the next font
            your own site falls back to.
          </span>
        </div>
      )}

      <Group
        title="Body font"
        hint="The font most of your email is written in. Pick the one that feels closest to your website."
      >
        <Choices
          label="Choose a font"
          value={type.family}
          columns="sm:grid-cols-2 2xl:grid-cols-3"
          options={bodyOptions.map((font) => card(font, "Soft cotton, made to last"))}
          onChange={(family) => {
            const font = bodyOptions.find((item) => item.family === family);
            if (!font) return;
            editType({ family: font.family, fallback: font.fallback, google_href: font.href });
          }}
        />
        <UndoRow
          show={yours("type.family")}
          onUndo={() => undo("type.family", "type.fallback", "type.google_href")}
          label="Go back to the font Sendox chose"
        />
      </Group>

      <Group
        title="Heading font"
        hint="Headlines can use a different font from the rest — a classic pairing is an elegant heading over plain body text."
      >
        <Choices
          label="Choose a font for headings"
          value={headingFamily}
          columns="sm:grid-cols-2 2xl:grid-cols-3"
          options={[
            {
              value: SAME,
              title: "Same as body text",
              note: "One font throughout — simple and safe",
              sample: (
                <span
                  className="block truncate text-[1.375rem] leading-tight"
                  style={{ fontFamily: `'${type.family}', ${type.fallback}` }}
                >
                  New arrivals
                </span>
              ),
            },
            ...FONTS.filter((font) => font.family !== type.family).map((font) =>
              card(font, "New arrivals"),
            ),
          ]}
          onChange={(family) => {
            if (family === SAME) {
              editType({
                heading_family: null,
                heading_fallback: null,
                heading_google_href: null,
              });
              return;
            }
            const font = findFont(family);
            if (!font) return;
            editType({
              heading_family: font.family,
              heading_fallback: font.fallback,
              heading_google_href: font.href,
            });
          }}
        />
      </Group>

      <Group title="Heading style" hint="How your headlines are set. The preview shows each change.">
        <div
          className="rounded-lg border border-border bg-surface-sunken/60 px-4 py-5 text-center"
          aria-hidden
        >
          <span
            style={{
              fontFamily: headingStack,
              fontStyle: type.heading_italic ? "italic" : "normal",
              fontSize: type.heading_size,
              lineHeight: type.heading_line_height,
              letterSpacing: type.heading_tracking,
            }}
          >
            The quiet luxury edit
          </span>
        </div>
        <Choices
          label="Size"
          value={size}
          options={[
            { value: "small", title: "Small", note: "Understated" },
            { value: "medium", title: "Medium", note: "Works for most brands" },
            { value: "large", title: "Large", note: "Loud and confident" },
          ]}
          onChange={(key) => editType(SIZES[key])}
        />
        <Choices
          label="Letter spacing"
          value={spacing}
          options={[
            { value: "tight", title: "Tight", note: "Letters close together" },
            { value: "normal", title: "Normal", note: "As the font was drawn" },
            { value: "airy", title: "Airy", note: "A little room between letters" },
          ]}
          onChange={(key) => editType(SPACING[key])}
        />
        <Toggle
          label="Slanted (italic) headings"
          help="A signature look for some fashion and lifestyle brands."
          checked={type.heading_italic}
          onChange={(heading_italic) => editType({ heading_italic })}
        />
        <UndoRow
          show={[
            "type.hero_size",
            "type.heading_size",
            "type.heading_tracking",
            "type.heading_italic",
          ].some(yours)}
          onUndo={() =>
            undo(
              "type.hero_size",
              "type.hero_size_mobile",
              "type.heading_size",
              "type.heading_tracking",
              "type.hero_tracking",
              "type.heading_italic",
            )
          }
          label="Go back to the heading style Sendox chose"
        />
      </Group>

      <Group title="Body text size">
        <Choices
          label="Size"
          value={
            (["14px", "15px", "16px"] as const).find((value) => value === type.body_size) ??
            null
          }
          options={[
            { value: "14px", title: "Small", note: "Fits more on a screen" },
            { value: "15px", title: "Regular", note: "Works for most brands" },
            { value: "16px", title: "Large", note: "Easiest to read on a phone" },
          ]}
          onChange={(body_size) => editType({ body_size })}
        />
      </Group>
    </>
  );
}

function UndoRow({
  show,
  onUndo,
  label,
}: {
  show: boolean;
  onUndo: () => void;
  label: string;
}) {
  if (!show) return null;
  return (
    <button
      type="button"
      onClick={onUndo}
      className="prose-link self-start cursor-pointer text-[0.8125rem]"
    >
      {label}
    </button>
  );
}

// ------------------------------------------------------------------ buttons

function ButtonsTab({
  draft,
  editButton,
  goToColours,
}: {
  draft: BrandKit;
  editButton: (patch: Partial<KitButton>) => void;
  goToColours: () => void;
}) {
  const { button, colors } = draft;
  const shape =
    (Object.keys(SHAPES) as (keyof typeof SHAPES)[]).find(
      (key) => SHAPES[key] === button.radius,
    ) ?? null;

  const sample = (radius: string) => (
    <span className="flex h-14 items-center justify-center rounded-md bg-surface-sunken/70">
      <span
        style={{
          background: colors.button_bg,
          color: colors.button_text,
          borderRadius: radius,
          padding: "9px 18px",
          fontSize: "0.75rem",
          fontWeight: 600,
          letterSpacing: button.uppercase ? "1.5px" : "0.3px",
          textTransform: button.uppercase ? "uppercase" : "none",
        }}
      >
        Shop now
      </span>
    </span>
  );

  return (
    <>
      <Group
        title="Button shape"
        hint="Square reads as sharp and premium, rounded as friendly, and a pill as soft and modern."
      >
        <Choices
          label="Choose a shape"
          value={shape}
          options={[
            { value: "square", title: "Square", sample: sample(SHAPES.square) },
            { value: "rounded", title: "Rounded", sample: sample(SHAPES.rounded) },
            { value: "pill", title: "Pill", sample: sample(SHAPES.pill) },
          ]}
          onChange={(key) => editButton({ radius: SHAPES[key] })}
        />
        <p className="text-xs leading-relaxed text-muted-foreground">
          Outlook on Windows draws every button with square corners, whatever is chosen
          here.
        </p>
      </Group>

      <Group title="Button text">
        <Toggle
          label="Capital letters"
          help="SHOP NOW rather than Shop now."
          checked={button.uppercase}
          onChange={(uppercase) =>
            // Capitals need room between them and lower case does not, so the
            // spacing goes with the choice rather than being a second one.
            editButton({ uppercase, letter_spacing: uppercase ? "2px" : "0.3px" })
          }
        />
        <Toggle
          label="Make the final button a pill"
          help="The last button in an email is the one that matters most. Many brands round it even when the others are square."
          checked={button.closing_radius !== button.radius && button.closing_radius !== "0"}
          onChange={(pill) => editButton({ closing_radius: pill ? "30px" : button.radius })}
        />
      </Group>

      <div className="panel flex flex-wrap items-center gap-3 px-5 py-4 text-sm">
        <span className="min-w-0 flex-1 text-muted-foreground">
          Looking for the button colour? It lives with your other colours.
        </span>
        <Button variant="quiet" onClick={goToColours}>
          Go to Colours
        </Button>
      </div>
    </>
  );
}

// ------------------------------------------------------------------- extras

function ExtrasTab({
  draft,
  edit,
  undo,
  yours,
}: TabProps & { draft: BrandKit; edit: (patch: Partial<BrandKit>) => void }) {
  const base = useId();
  return (
    <>
      <Group
        title="Announcement bar"
        hint="A thin strip above your logo, for one short message that is always true."
      >
        <Field
          label="Message"
          help="For example “Free delivery over €50”. Leave it empty for no bar."
          yours={yours("announcement")}
          onReset={() => undo("announcement")}
        >
          {(id) => (
            <input
              id={id}
              value={draft.announcement}
              maxLength={80}
              placeholder="Free delivery over €50"
              onChange={(event) => edit({ announcement: event.target.value })}
              className={INPUT}
            />
          )}
        </Field>
      </Group>

      <Group
        title="Reasons to buy from you"
        hint="Up to four short promises shown in a row near the bottom — delivery, returns, payment. Only add ones that are always true."
      >
        {draft.usps.length === 0 && (
          <p className="rounded-lg border border-dashed border-border-strong px-4 py-4 text-sm text-muted-foreground">
            None yet. Emails leave this row out until you add one.
          </p>
        )}
        {draft.usps.map((usp, index) => (
          <div key={index} className="flex flex-wrap items-end gap-2">
            <Labelled id={`${base}-usp-${index}-lead`} label="Promise" className="min-w-40 flex-1">
              <input
                id={`${base}-usp-${index}-lead`}
                value={usp.lead}
                maxLength={40}
                placeholder="Free delivery"
                onChange={(event) =>
                  edit({ usps: replace(draft.usps, index, { ...usp, lead: event.target.value }) })
                }
                className={INPUT}
              />
            </Labelled>
            <Labelled id={`${base}-usp-${index}-detail`} label="Detail (optional)" className="min-w-40 flex-1">
              <input
                id={`${base}-usp-${index}-detail`}
                value={usp.detail}
                maxLength={60}
                placeholder="on orders over €50"
                onChange={(event) =>
                  edit({ usps: replace(draft.usps, index, { ...usp, detail: event.target.value }) })
                }
                className={INPUT}
              />
            </Labelled>
            <RemoveButton
              what={usp.lead || "this promise"}
              onClick={() => edit({ usps: draft.usps.filter((_, at) => at !== index) })}
            />
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-3">
          {draft.usps.length < MAX_USPS && (
            <AddButton
              onClick={() =>
                edit({ usps: [...draft.usps, { lead: "", detail: "", glyph: "" }] })
              }
            >
              Add a promise
            </AddButton>
          )}
          <UndoRow
            show={yours("usps")}
            onUndo={() => undo("usps")}
            label="Undo my changes to this list"
          />
        </div>
      </Group>

      <Group
        title="Footer"
        hint="The small print at the bottom of every email. An unsubscribe link is always added for you."
      >
        {draft.footer_links.map((link, index) => (
          <div key={index} className="flex flex-wrap items-end gap-2">
            <Labelled id={`${base}-link-${index}-label`} label="Link text" className="min-w-32 flex-1">
              <input
                id={`${base}-link-${index}-label`}
                value={link.label}
                maxLength={40}
                placeholder="Contact us"
                onChange={(event) =>
                  edit({
                    footer_links: replace(draft.footer_links, index, {
                      ...link,
                      label: event.target.value,
                    }),
                  })
                }
                className={INPUT}
              />
            </Labelled>
            <Labelled id={`${base}-link-${index}-url`} label="Goes to" className="min-w-48 flex-[2]">
              <input
                id={`${base}-link-${index}-url`}
                type="url"
                inputMode="url"
                value={link.url}
                placeholder="https://yourshop.com/contact"
                onChange={(event) =>
                  edit({
                    footer_links: replace(draft.footer_links, index, {
                      ...link,
                      url: event.target.value.trim(),
                    }),
                  })
                }
                className={INPUT}
              />
            </Labelled>
            <RemoveButton
              what={link.label || "this link"}
              onClick={() =>
                edit({ footer_links: draft.footer_links.filter((_, at) => at !== index) })
              }
            />
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-3">
          {draft.footer_links.length < MAX_LINKS && (
            <AddButton
              onClick={() =>
                edit({ footer_links: [...draft.footer_links, { label: "", url: "" }] })
              }
            >
              Add a footer link
            </AddButton>
          )}
          <UndoRow
            show={yours("footer_links")}
            onUndo={() => undo("footer_links")}
            label="Undo my changes to these links"
          />
        </div>

        <Field
          label="Why people are getting this email"
          help="One line that reminds people they signed up. It helps keep you out of spam."
          yours={yours("footer_note")}
          onReset={() => undo("footer_note")}
        >
          {(id) => (
            <textarea
              id={id}
              rows={2}
              value={draft.footer_note}
              maxLength={240}
              onChange={(event) => edit({ footer_note: event.target.value })}
              className={`${INPUT} h-auto resize-y py-2.5 leading-relaxed`}
            />
          )}
        </Field>
        <Field
          label="Company name and address"
          help="Most countries require your registered business name and postal address in marketing email."
          yours={yours("legal")}
          onReset={() => undo("legal")}
        >
          {(id) => (
            <input
              id={id}
              value={draft.legal}
              maxLength={200}
              placeholder="Your Company Ltd, 1 High Street, City"
              onChange={(event) => edit({ legal: event.target.value })}
              className={INPUT}
            />
          )}
        </Field>
      </Group>

      <div className="panel px-5 py-4">
        <h3 className="text-[0.9375rem] font-semibold">How you sound</h3>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
          {draft.voice || "Sendox has not learned your tone of voice yet."}
        </p>
        <p className="mt-2 text-[0.8125rem] text-muted-foreground">
          This comes from your answers on the{" "}
          <Link href="/brand" className="prose-link">
            Brand page
          </Link>
          , so it is changed there.
        </p>
      </div>
    </>
  );
}

function Labelled({
  id,
  label,
  className,
  children,
}: {
  id: string;
  label: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-subtle-foreground">
        {label}
      </label>
      {children}
    </div>
  );
}

function AddButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-primary-soft px-4 text-[0.8125rem] font-semibold text-primary-soft-foreground transition-colors duration-200 hover:bg-[#e6f0cf]"
    >
      <Plus className="size-4" aria-hidden />
      {children}
    </button>
  );
}

function RemoveButton({ what, onClick }: { what: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`Remove ${what}`}
      title="Remove"
      className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-lg text-subtle-foreground hover:bg-destructive-soft hover:text-destructive"
    >
      <Trash2 className="size-4" aria-hidden />
    </button>
  );
}

// ------------------------------------------------------------------ helpers

function Notice({
  tone = "neutral",
  children,
}: {
  tone?: "neutral" | "critical";
  children: ReactNode;
}) {
  return (
    <div className="px-4 pt-6 sm:px-8">
      <div
        className={`panel flex items-center gap-2.5 px-5 py-6 text-sm ${
          tone === "critical" ? "text-destructive" : "text-muted-foreground"
        }`}
        role={tone === "critical" ? "alert" : "status"}
      >
        {children}
      </div>
    </div>
  );
}

const replace = <T,>(list: T[], index: number, item: T): T[] =>
  list.map((existing, at) => (at === index ? item : existing));

/** How many things differ from what Sendox worked out, counted the way a
 *  person would: a colour is one thing, a list of footer links is one thing. */
function countYours(draft: BrandKit, derived: BrandKit): number {
  let count = 0;
  for (const key of Object.keys(draft) as (keyof BrandKit)[]) {
    if (key === "colors" || key === "type" || key === "button") {
      for (const leaf of Object.keys(draft[key])) {
        if (isYours(draft, derived, `${key}.${leaf}`)) count += 1;
      }
    } else if (isYours(draft, derived, key)) {
      count += 1;
    }
  }
  return count;
}

/** Load web fonts for the samples and the preview.
 *
 *  Links are added and never removed: a font the merchant looked at a moment
 *  ago is one they may go back to, and removing its stylesheet would make the
 *  card flash to the fallback when they do.
 */
function useFontLinks(hrefs: string[]) {
  const key = hrefs.join("|");
  useEffect(() => {
    const present = new Set(
      [...document.head.querySelectorAll<HTMLLinkElement>("link[data-kit-font]")].map(
        (link) => link.href,
      ),
    );
    for (const href of key ? key.split("|") : []) {
      if (present.has(href)) continue;
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = href;
      link.dataset.kitFont = "";
      document.head.appendChild(link);
    }
  }, [key]);
}
