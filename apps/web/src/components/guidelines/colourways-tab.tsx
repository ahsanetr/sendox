"use client";

import { Loader2, Palette, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  getBrandSwatches,
  refreshBrandSwatches,
  setBrandSwatch,
  type ColourwayColour,
  type ColourwayFamilies,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button, EmptyState } from "@/components/app/primitives";

import { Group, INPUT } from "./controls";

/** The colours each product comes in, and whether we are sure of them.
 *
 *  Shopify names a variant's colour — "Isblå", "Havre-beige" — and never
 *  gives a hex, so the only place the colour is written down is the
 *  photograph of that colourway. Each one here was read from there.
 *
 *  Some photographs do not answer. A shot of a made bed came back brown for a
 *  colour the shop calls "Sky", so every colour carries how sure we are: the
 *  ones we trust become dots in an email, and the rest are named in words
 *  instead. A dot in the wrong colour tells a customer something false about
 *  what they are buying; a name tells them the truth.
 *
 *  A colour the merchant sets is never read again. They are looking at the
 *  product; we are looking at a photograph of it.
 */

function Swatch({ colour }: { colour: ColourwayColour }) {
  if (!colour.hex) {
    return (
      <span className="size-6 rounded-full border border-dashed border-border" aria-hidden />
    );
  }
  return (
    <span
      className="size-6 rounded-full border border-border"
      style={{ background: colour.hex }}
      aria-hidden
    />
  );
}

function ColourRow({
  colour,
  onSet,
  saving,
}: {
  colour: ColourwayColour;
  onSet: (hex: string) => void;
  saving: boolean;
}) {
  const [typed, setTyped] = useState(colour.hex ?? "#");

  return (
    <li className="flex flex-wrap items-center gap-3 py-2">
      <Swatch colour={colour} />
      <span className="min-w-28 text-[0.8125rem] font-medium">{colour.colour}</span>

      <span className="text-xs text-muted-foreground">
        {colour.source === "merchant"
          ? "you chose this"
          : colour.trusted
            ? "read from its photo"
            : (colour.note ?? "not sure of this one")}
      </span>

      {!colour.trusted && colour.source !== "merchant" && (
        <span className="rounded bg-attention-soft px-1.5 py-0.5 text-xs text-attention-soft-foreground">
          shown as a name, not a dot
        </span>
      )}

      <span className="ml-auto flex items-center gap-2">
        <input
          className={`${INPUT} w-28 font-mono`}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          aria-label={`Colour for ${colour.colour}`}
          placeholder="#87adc5"
        />
        <Button
          variant="quiet"
          disabled={saving || typed.trim().length < 4 || typed === colour.hex}
          onClick={() => onSet(typed.trim())}
        >
          {saving ? "Saving…" : "Set"}
        </Button>
      </span>
    </li>
  );
}

export function ColourwaysTab() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;
  const [data, setData] = useState<ColourwayFamilies | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState("");

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      setData(await getBrandSwatches(workspaceId));
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not read the colours.");
    }
  }, [workspaceId]);

  useEffect(() => {
    // Deferred by a tick for the same reason the Images tab defers: calling
    // setState straight from an effect body cascades a render.
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  const save = async (colour: string, hex: string) => {
    if (!workspaceId) return;
    setSaving(colour);
    try {
      await setBrandSwatch(workspaceId, colour, hex);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "That colour was not saved.");
    } finally {
      setSaving("");
    }
  };

  const reread = async () => {
    if (!workspaceId) return;
    setBusy(true);
    try {
      await refreshBrandSwatches(workspaceId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start reading.");
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return (
      <Group title="Colours" hint="Reading what each colourway looks like.">
        <p className="text-[0.8125rem] text-muted-foreground">
          <Loader2 className="mr-2 inline size-4 animate-spin" aria-hidden />
          Loading.
        </p>
      </Group>
    );
  }

  if (data.families.length === 0) {
    return (
      <Group
        title="Colours"
        hint="The colours your products come in, read from their own photographs."
      >
        <EmptyState
          icon={Palette}
          headline="No colourways found"
          body="Either your products are not sold in colours, or the catalogue has not
          been read since they were. Neither is a problem."
        />
      </Group>
    );
  }

  return (
    <Group
      title="Colours"
      hint={`${data.counts.trusted} of ${data.counts.colours} colours are sure enough to
      show as a dot in an email. The rest are named in words instead — a dot in the wrong
      colour says something false about the product.`}
    >
      {error && <p className="text-[0.8125rem] text-destructive">{error}</p>}

      <div className="flex flex-col gap-5">
        {data.families.map((family) => (
          <div key={family.family}>
            <h4 className="text-[0.8125rem] font-semibold">{family.family}</h4>
            <ul className="mt-1 divide-y divide-border">
              {family.colours.map((colour) => (
                <ColourRow
                  key={`${family.family}-${colour.colour}`}
                  colour={colour}
                  saving={saving === colour.colour}
                  onSet={(hex) => void save(colour.colour, hex)}
                />
              ))}
            </ul>
          </div>
        ))}
      </div>

      <div className="mt-2">
        <Button variant="quiet" onClick={() => void reread()} disabled={busy}>
          <RefreshCw className="mr-2 size-4" aria-hidden />
          {busy ? "Started…" : "Read the photographs again"}
        </Button>
        <p className="mt-1 text-xs text-muted-foreground">
          One image per colour, a second apart. Colours you have set yourself are left
          alone.
        </p>
      </div>
    </Group>
  );
}
