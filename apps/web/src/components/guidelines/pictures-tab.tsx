"use client";

import { EyeOff, ImagePlus, Loader2, Pin, RefreshCw, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";

import {
  addBrandPicture,
  getBrandPictures,
  refreshBrandPictures,
  updateBrandPicture,
  type BrandPicture,
  type BrandPictures,
  type PictureShot,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button, EmptyState } from "@/components/app/primitives";

import { Group, INPUT } from "./controls";

/** The brand's pictures, sorted by what an email can do with each.
 *
 *  A merchant does not think of their photographs as "assets with an
 *  orientation and a luminance". They think "that's the one from the shoot"
 *  and "never use that one". So this shows the pictures, says in plain words
 *  where each kind goes, and offers the three things worth deciding: lead
 *  with this, never use this, and this is not what you think it is.
 *
 *  Unlike the other tabs, a change here is saved as it is made. A pin is a
 *  single fact about one picture, not part of a look being tried on — there
 *  is no preview to weigh it against, so there is nothing to hold it back
 *  for, and the tab says so.
 */

const KINDS: { shot: PictureShot; title: string; where: string }[] = [
  {
    shot: "scene",
    title: "Scenes",
    where: "People, rooms, your product in use. These open your emails and fill the wide photo sections.",
  },
  {
    shot: "product",
    title: "Product shots",
    where: "Your product on its own. Used wherever an email features that product — never behind a headline.",
  },
  {
    shot: "detail",
    title: "Close-ups",
    where: "Textures, ingredients, details. Used as supporting images between sections.",
  },
  {
    shot: "graphic",
    title: "Graphics",
    where: "Banners and artwork that already have words on them. Shown on their own, with nothing written over them.",
  },
];

const KIND_LABEL: Record<PictureShot, string> = {
  scene: "Scene",
  product: "Product shot",
  detail: "Close-up",
  graphic: "Graphic",
};

/** How many of a kind are shown before "show all". A catalogue has hundreds
 *  of product shots and nobody needs to scroll past them to reach the footer. */
const FIRST = 12;

const message = (reason: unknown) =>
  reason instanceof Error ? reason.message : String(reason);

/** A smaller copy for the grid, where the host can make one.
 *
 *  Shopify's image service resizes on request, so the grid asks for 400px
 *  rather than downloading sixty photographs at full size. */
function thumbnail(url: string): string {
  if (!/\/cdn\/shop\/|cdn\.shopify\.com/.test(url)) return url;
  const [base, query = ""] = url.split("?");
  const kept = query.split("&").filter((part) => part && !/^(width|height|crop)=/.test(part));
  return `${base}?${[...kept, "width=400"].join("&")}`;
}

export function PicturesTab({ onCount }: { onCount?: (usable: number) => void } = {}) {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [data, setData] = useState<BrandPictures | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [link, setLink] = useState("");
  const [looking, setLooking] = useState(false);
  const linkId = useId();

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      const next = await getBrandPictures(workspaceId);
      setData(next);
      onCount?.(next.counts.usable);
    } catch (reason: unknown) {
      setError(message(reason));
    }
  }, [workspaceId, onCount]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  // Collecting runs in the background and takes a minute or two, so the list
  // is re-read until it stops growing rather than left looking empty.
  useEffect(() => {
    if (!looking) return;
    const timer = setInterval(() => void load(), 5000);
    const stop = setTimeout(() => setLooking(false), 180_000);
    return () => {
      clearInterval(timer);
      clearTimeout(stop);
    };
  }, [looking, load]);

  async function change(picture: BrandPicture, patch: Parameters<typeof updateBrandPicture>[2]) {
    if (!workspaceId) return;
    setBusy(picture.id);
    setError(null);
    try {
      await updateBrandPicture(workspaceId, picture.id, patch);
      await load();
    } catch (reason: unknown) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function add() {
    if (!workspaceId || !link.trim()) return;
    setBusy("add");
    setError(null);
    try {
      await addBrandPicture(workspaceId, link.trim());
      setLink("");
      await load();
    } catch (reason: unknown) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function look() {
    if (!workspaceId) return;
    setError(null);
    try {
      await refreshBrandPictures(workspaceId);
      setLooking(true);
    } catch (reason: unknown) {
      setError(message(reason));
    }
  }

  if (!data) {
    return (
      <div className="panel flex items-center gap-2.5 px-5 py-6 text-sm text-muted-foreground">
        {error ? (
          <span className="text-destructive">Could not load your pictures. {error}</span>
        ) : (
          <>
            <Loader2 className="size-4 animate-spin" aria-hidden /> Loading your pictures…
          </>
        )}
      </div>
    );
  }

  const usable = data.pictures.filter((picture) => !picture.excluded);
  const aside = data.pictures.filter((picture) => picture.excluded);

  return (
    <>
      <div className="panel flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-4">
        <div className="min-w-64 flex-1">
          <p className="font-medium">
            {data.counts.usable === 0
              ? "Sendox has not collected your pictures yet."
              : `${data.counts.usable} pictures from your shop — ${data.counts.scenes} scenes and ${data.counts.products} product shots.`}
          </p>
          <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-muted-foreground">
            They stay on your shop: Sendox keeps the links, not copies. Changes on this tab
            are saved straight away.
          </p>
        </div>
        <Button variant="quiet" disabled={looking} onClick={() => void look()}>
          {looking ? (
            <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
          ) : (
            <RefreshCw className="mr-2 size-4" aria-hidden />
          )}
          {looking ? "Looking…" : "Look for my pictures again"}
        </Button>
      </div>

      {error && (
        <p className="rounded-xl border border-border bg-destructive-soft px-4 py-3 text-sm text-destructive-soft-foreground" role="alert">
          {error}
        </p>
      )}

      <Group
        title="Add a picture"
        hint="Paste the address of an image — from your shop's Files, a product, or anywhere it is hosted. It is used first, ahead of the ones Sendox found."
      >
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-64 flex-1">
            <label htmlFor={linkId} className="mb-1 block text-xs font-medium text-subtle-foreground">
              Image address
            </label>
            <input
              id={linkId}
              type="url"
              inputMode="url"
              value={link}
              placeholder="https://yourshop.com/cdn/shop/files/campaign-photo.jpg"
              onChange={(event) => setLink(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void add();
              }}
              className={INPUT}
            />
          </div>
          <Button disabled={busy === "add" || link.trim().length < 10} onClick={() => void add()}>
            {busy === "add" ? (
              <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
            ) : (
              <ImagePlus className="mr-2 size-4" aria-hidden />
            )}
            Add picture
          </Button>
        </div>
      </Group>

      {data.counts.usable === 0 && !looking && (
        <EmptyState
          icon={ImagePlus}
          headline="No pictures yet"
          body="Without pictures, every email Sendox designs is text only. Collecting them takes a minute or two and uses the photographs already on your shop."
          action={<Button onClick={() => void look()}>Look for my pictures</Button>}
        />
      )}

      {KINDS.map(({ shot, title, where }) => {
        const pictures = usable.filter((picture) => picture.shot === shot);
        if (pictures.length === 0) return null;
        return (
          <Shelf
            key={shot}
            title={`${title} (${pictures.length})`}
            where={where}
            pictures={pictures}
            busy={busy}
            change={change}
          />
        );
      })}

      {aside.length > 0 && (
        <Shelf
          title={`Set aside (${aside.length})`}
          where="Pictures you asked Sendox never to use. They are kept here so you can change your mind."
          pictures={aside}
          busy={busy}
          change={change}
        />
      )}
    </>
  );
}

function Shelf({
  title,
  where,
  pictures,
  busy,
  change,
}: {
  title: string;
  where: string;
  pictures: BrandPicture[];
  busy: string | null;
  change: (picture: BrandPicture, patch: Parameters<typeof updateBrandPicture>[2]) => Promise<void>;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? pictures : pictures.slice(0, FIRST);

  return (
    <Group title={title} hint={where}>
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 2xl:grid-cols-4">
        {shown.map((picture) => (
          <Card key={picture.id} picture={picture} busy={busy === picture.id} change={change} />
        ))}
      </ul>
      {pictures.length > FIRST && (
        <button
          type="button"
          onClick={() => setAll((was) => !was)}
          className="prose-link self-start cursor-pointer text-[0.8125rem]"
        >
          {all ? "Show fewer" : `Show all ${pictures.length}`}
        </button>
      )}
    </Group>
  );
}

function Card({
  picture,
  busy,
  change,
}: {
  picture: BrandPicture;
  busy: boolean;
  change: (picture: BrandPicture, patch: Parameters<typeof updateBrandPicture>[2]) => Promise<void>;
}) {
  const kindId = useId();
  const label = picture.subject || picture.name || "Picture from your shop";

  return (
    <li
      className={`flex flex-col overflow-hidden rounded-lg border bg-card ${
        picture.pinned ? "border-primary" : "border-border"
      } ${picture.excluded ? "opacity-60" : ""}`}
    >
      <a
        href={picture.url}
        target="_blank"
        rel="noreferrer noopener"
        className="relative block aspect-square bg-surface-sunken"
        title="Open the full picture"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- a merchant's own CDN, on any host */}
        <img
          src={thumbnail(picture.url)}
          alt={label}
          loading="lazy"
          className="size-full object-cover"
        />
        {picture.pinned && (
          <span className="absolute top-1.5 left-1.5 inline-flex items-center gap-1 rounded-md bg-primary px-1.5 py-0.5 text-[0.6875rem] font-semibold text-primary-foreground">
            <Pin className="size-3" aria-hidden /> Used first
          </span>
        )}
      </a>

      <div className="flex flex-1 flex-col gap-2 px-2.5 py-2.5">
        <p className="line-clamp-2 min-h-8 text-xs leading-snug text-subtle-foreground">{label}</p>

        {!picture.excluded && (
          <div>
            <label htmlFor={kindId} className="sr-only">
              What kind of picture this is
            </label>
            <select
              id={kindId}
              value={picture.shot}
              disabled={busy}
              onChange={(event) =>
                void change(picture, { shot: event.target.value as PictureShot })
              }
              className="h-8 w-full cursor-pointer rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-ring focus:ring-2 focus:ring-ring/25"
            >
              {(Object.keys(KIND_LABEL) as PictureShot[]).map((shot) => (
                <option key={shot} value={shot}>
                  {KIND_LABEL[shot]}
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="mt-auto flex gap-1.5">
          {picture.excluded ? (
            <CardButton disabled={busy} onClick={() => void change(picture, { excluded: false })}>
              <RotateCcw className="size-3.5" aria-hidden /> Use again
            </CardButton>
          ) : (
            <>
              <CardButton
                disabled={busy}
                pressed={picture.pinned}
                onClick={() => void change(picture, { pinned: !picture.pinned })}
              >
                <Pin className="size-3.5" aria-hidden /> {picture.pinned ? "Unpin" : "Use first"}
              </CardButton>
              <CardButton disabled={busy} onClick={() => void change(picture, { excluded: true })}>
                <EyeOff className="size-3.5" aria-hidden /> Never use
              </CardButton>
            </>
          )}
        </div>
      </div>
    </li>
  );
}

function CardButton({
  children,
  onClick,
  disabled,
  pressed,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled: boolean;
  pressed?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-pressed={pressed}
      className={`inline-flex h-8 min-w-0 flex-1 cursor-pointer items-center justify-center gap-1 rounded-md border px-1.5 text-[0.6875rem] font-medium disabled:opacity-50 ${
        pressed
          ? "border-primary bg-primary-wash"
          : "border-input bg-card hover:bg-surface-sunken"
      }`}
    >
      {children}
    </button>
  );
}
