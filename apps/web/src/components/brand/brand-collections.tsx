"use client";

import { ImageIcon, Package } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import type { BrandPicture, BrandPictures, ImportedData, PictureShot } from "@/lib/api";
import { Button, EmptyState, Pill } from "@/components/app/primitives";

/** The catalogue and the photographs, as the Brand screen shows them.
 *
 *  Both are read-only here. This screen answers "what does Sendox have", and
 *  the decisions about each picture are made in Guidelines, where there is a
 *  preview to weigh them against.
 */

const STATUS_LABEL: Record<string, string> = {
  active: "on sale",
  draft: "draft",
  archived: "archived",
};

function money(amount: number, currency: string | null): string {
  if (currency) {
    try {
      return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
    } catch {
      // An unknown currency code falls through to the bare figure.
    }
  }
  return amount.toFixed(2);
}

export function BrandProducts({
  data,
  fromStore,
  currency,
}: {
  data: ImportedData | null;
  /** Whether a store is connected, which is where a catalogue then comes from. */
  fromStore: boolean;
  currency: string | null;
}) {
  if (data === null) return <Loading />;

  const total = data.counts.products;
  if (total === 0 || data.products.length === 0) {
    return (
      <EmptyState
        icon={Package}
        headline="No products yet"
        body="Once Sendox has read your catalogue, every product it can write about is listed here."
      />
    );
  }

  return (
    <section className="panel overflow-hidden">
      <header className="px-5 pt-5 pb-4">
        <h2 className="text-[0.9375rem] font-semibold">Products</h2>
        <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
          {total.toLocaleString()} {total === 1 ? "product" : "products"} read from{" "}
          {fromStore ? "your store" : "your website"}.
          {data.products.length < total &&
            ` Showing the first ${data.products.length.toLocaleString()}.`}
        </p>
      </header>
      <ul className="divide-y divide-border/60 border-t border-border/60">
        {data.products.map((product, index) => (
          <li
            key={`${product.title}-${index}`}
            className="row-hover flex flex-wrap items-center gap-x-4 gap-y-1.5 px-5 py-3"
          >
            <span className="min-w-0 flex-[1_1_12rem] text-sm font-medium break-words">
              {product.title}
            </span>
            {product.status && (
              <Pill tone="neutral">{STATUS_LABEL[product.status] ?? product.status}</Pill>
            )}
            {product.price !== null && (
              <span className="tabular w-20 text-right text-sm font-semibold">
                {money(product.price, currency)}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

const SHOT_LABEL: Record<PictureShot, string> = {
  scene: "Scene",
  product: "Product shot",
  detail: "Close-up",
  graphic: "Graphic",
};

/** How many are shown before "show all": a catalogue has hundreds. */
const FIRST = 18;

/** A smaller copy for the grid, where the host can make one. Shopify's image
 *  service resizes on request, so the grid does not download full-size files. */
function thumbnail(url: string): string {
  if (!/\/cdn\/shop\/|cdn\.shopify\.com/.test(url)) return url;
  const [base, query = ""] = url.split("?");
  const kept = query.split("&").filter((part) => part && !/^(width|height|crop)=/.test(part));
  return `${base}?${[...kept, "width=400"].join("&")}`;
}

export function BrandPictureGrid({ data }: { data: BrandPictures | null }) {
  const [all, setAll] = useState(false);

  if (data === null) return <Loading />;

  const usable = data.pictures.filter((picture) => !picture.excluded);
  if (usable.length === 0) {
    return (
      <EmptyState
        icon={ImageIcon}
        headline="No pictures yet"
        body="Once Sendox has collected the photographs on your site, the ones an email can use are shown here."
      />
    );
  }

  const shown = all ? usable : usable.slice(0, FIRST);
  const { counts } = data;
  const kinds = [
    counts.scenes > 0 && `${counts.scenes.toLocaleString()} ${counts.scenes === 1 ? "scene" : "scenes"}`,
    counts.products > 0 &&
      `${counts.products.toLocaleString()} ${counts.products === 1 ? "product shot" : "product shots"}`,
  ].filter(Boolean);

  return (
    <section className="panel p-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-[0.9375rem] font-semibold">Pictures</h2>
          <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
            {counts.usable.toLocaleString()} {counts.usable === 1 ? "picture" : "pictures"} an
            email can use{kinds.length > 0 && `, including ${kinds.join(" and ")}`}.
          </p>
        </div>
        <Link href="/guidelines" className="prose-link text-[0.8125rem]">
          Choose which ones lead in Guidelines
        </Link>
      </div>

      <ul className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
        {shown.map((picture) => (
          <PictureTile key={picture.id} picture={picture} />
        ))}
      </ul>

      {usable.length > FIRST && (
        <div className="mt-4 flex justify-center">
          <Button variant="quiet" onClick={() => setAll((was) => !was)}>
            {all ? "Show fewer" : `Show all ${usable.length.toLocaleString()}`}
          </Button>
        </div>
      )}
    </section>
  );
}

function PictureTile({ picture }: { picture: BrandPicture }) {
  return (
    <li className="min-w-0">
      <div className="overflow-hidden rounded-xl border border-border bg-surface-sunken">
        {/* eslint-disable-next-line @next/next/no-img-element -- a merchant's
            CDN is not in next.config's allowed hosts. */}
        <img
          src={thumbnail(picture.url)}
          alt={picture.subject ?? picture.name}
          loading="lazy"
          className="aspect-square w-full object-cover"
        />
      </div>
      <p className="mt-2 truncate text-xs font-semibold" title={picture.name}>
        {picture.name}
      </p>
      <p className="truncate text-xs text-muted-foreground">{SHOT_LABEL[picture.shot]}</p>
    </li>
  );
}

function Loading() {
  return (
    <div className="panel animate-pulse space-y-3 p-6">
      <div className="h-4 w-48 rounded bg-muted" />
      <div className="h-4 w-full rounded bg-muted" />
      <div className="h-4 w-5/6 rounded bg-muted" />
    </div>
  );
}
