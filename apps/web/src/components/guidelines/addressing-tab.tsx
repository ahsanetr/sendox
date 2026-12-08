"use client";

import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  getBrandProfile,
  saveBrandProfile,
  type Addressing,
  type BrandProfilePatch,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button } from "@/components/app/primitives";

import { Group, INPUT } from "./controls";

/** How your emails address your customers.
 *
 *  Every one of these was read off your shop — the name from its own page
 *  title and structured data, the language and currency from the platform —
 *  and every one of them can be wrong. What you type here wins, and a later
 *  crawl leaves it alone.
 *
 *  The display name matters more than it looks. Before it was read, an email
 *  signed itself with the *workspace's* name, which is an internal label: a
 *  workspace called "Bosant (real)" sent emails footed "BOSANT (REAL)".
 *
 *  Saved on its own, not with the rest of the kit. These are facts about the
 *  brand rather than a look being tried on, so there is no preview to weigh
 *  them against and nothing to hold them back for.
 */

const FIELDS: { key: keyof Addressing["yours"]; label: string; help: string }[] = [
  {
    key: "display_name",
    label: "Brand name",
    help: "What your emails sign themselves with, in the footer and the legal line.",
  },
  {
    key: "sender_name",
    label: "Sender name",
    help: "Who the email appears to be from. Your brand name if you leave it empty.",
  },
  {
    key: "sender_email",
    label: "Reply-to address",
    help: "Where a reply goes. Only an address on a domain you have verified.",
  },
  {
    key: "language",
    label: "Language",
    help: "A tag like nb, sv or en-GB. Decides how prices are written and which words the fact checker looks for.",
  },
  {
    key: "currency",
    label: "Currency",
    help: "Three letters, like NOK. Used to write prices the way your market writes them.",
  },
  {
    key: "footer_text",
    label: "Footer text",
    help: "Your address, company number — whatever every email has to carry.",
  },
];

const WHERE: Record<string, string> = {
  merchant: "you set this",
  platform: "from your shop's own settings",
  structured: "from your shop's page",
  document: "from your page's language tag",
  catalogue: "from the prices in your catalogue",
};

export function AddressingTab() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;
  const [found, setFound] = useState<Addressing | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      const profile = await getBrandProfile(workspaceId);
      setFound(profile.addressing ?? null);
      setDraft({});
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not read this.");
    }
  }, [workspaceId]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  const save = async () => {
    if (!workspaceId || Object.keys(draft).length === 0) return;
    setSaving(true);
    try {
      await saveBrandProfile(workspaceId, draft as BrandProfilePatch);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "That was not saved.");
    } finally {
      setSaving(false);
    }
  };

  if (!found) {
    return (
      <Group title="How your emails address people" hint="Reading what your shop says.">
        <p className="text-[0.8125rem] text-muted-foreground">
          <Loader2 className="mr-2 inline size-4 animate-spin" aria-hidden />
          Loading.
        </p>
      </Group>
    );
  }

  return (
    <Group
      title="How your emails address people"
      hint="Read off your shop, and yours to correct. What you set here is never
      guessed at again."
    >
      {error && <p className="text-[0.8125rem] text-destructive">{error}</p>}

      {FIELDS.map((field) => {
        const current = draft[field.key] ?? found[field.key] ?? "";
        const source = found.sources[field.key];
        const mine = found.yours[field.key];
        return (
          <label key={field.key} className="flex flex-col gap-1">
            <span className="text-[0.8125rem] font-medium">{field.label}</span>
            <input
              className={INPUT}
              value={current}
              placeholder={field.key === "display_name" ? "Your brand" : ""}
              onChange={(event) =>
                setDraft((was) => ({ ...was, [field.key]: event.target.value }))
              }
            />
            <span className="text-xs text-muted-foreground">
              {field.help}
              {source && !mine && ` — ${WHERE[source] ?? source}.`}
              {mine && " — you set this."}
            </span>
          </label>
        );
      })}

      <div>
        <Button onClick={() => void save()} disabled={saving || Object.keys(draft).length === 0}>
          {saving ? "Saving…" : "Save"}
        </Button>
        <p className="mt-1 text-xs text-muted-foreground">
          Clearing a box puts back what we read off your shop.
        </p>
      </div>
    </Group>
  );
}
