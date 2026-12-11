"use client";

import { ArrowRight, CircleCheck, Mail, Send } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { saveBrandProfile, type BrandProfilePatch, type Me } from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button, Pill } from "@/components/app/primitives";

import type { WorkspaceFacts } from "./data";
import {
  ErrorLine,
  FormField,
  RANK,
  SOFT_LINK,
  SettingsCard,
  TextInput,
  messageOf,
} from "./parts";

type Workspace = Me["workspaces"][number];

/** Who an email says it is from, and the domain it actually leaves from.
 *
 *  The two come from different places — the name and reply address are part
 *  of how the brand addresses its customers, the domain is what Sending has
 *  verified — so either can be missing without the other, and a part with
 *  nothing behind it is left out rather than drawn empty.
 */
export function SenderCard({
  workspace,
  facts,
}: {
  workspace: Workspace;
  facts: WorkspaceFacts;
}) {
  const { role } = useSession();
  const [draft, setDraft] = useState<{ sender_name?: string; sender_email?: string }>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { addressing, sending } = facts;
  if (!addressing && !sending) return null;

  const mayEdit = role !== null && RANK[role] >= RANK.editor;
  const name = draft.sender_name ?? addressing?.sender_name ?? "";
  const email = draft.sender_email ?? addressing?.sender_email ?? "";
  const patch: BrandProfilePatch = {};
  if (draft.sender_name !== undefined && draft.sender_name !== (addressing?.sender_name ?? "")) {
    patch.sender_name = draft.sender_name.trim();
  }
  if (draft.sender_email !== undefined && draft.sender_email !== (addressing?.sender_email ?? "")) {
    patch.sender_email = draft.sender_email.trim();
  }
  const dirty = Object.keys(patch).length > 0;

  async function save() {
    if (!dirty) return;
    setSaving(true);
    setError(null);
    try {
      await saveBrandProfile(workspace.id, patch);
      await facts.reload();
      setDraft({});
      setSaved(true);
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setSaving(false);
    }
  }

  // The domain campaigns leave from: a verified one if there is one, else
  // whichever was added first and is still waiting on its DNS.
  const domain =
    sending?.domains.find((d) => d.status === "verified") ?? sending?.domains[0] ?? null;
  const verified = domain?.status === "verified";

  return (
    <SettingsCard
      title="Default sender"
      caption="Used on every message unless you change it on the message itself."
    >
      {error && <ErrorLine>{error}</ErrorLine>}

      {addressing && (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField id="sender-name" label="Sender name">
              <TextInput
                id="sender-name"
                value={name}
                disabled={!mayEdit}
                placeholder={addressing.display_name ?? workspace.name}
                onChange={(value) => {
                  setSaved(false);
                  setDraft((was) => ({ ...was, sender_name: value }));
                }}
              />
            </FormField>
            <FormField id="sender-reply" label="Reply-to email">
              <TextInput
                id="sender-reply"
                type="email"
                icon={Mail}
                value={email}
                disabled={!mayEdit}
                placeholder="Where a reply goes"
                onChange={(value) => {
                  setSaved(false);
                  setDraft((was) => ({ ...was, sender_email: value }));
                }}
              />
            </FormField>
          </div>

          {(dirty || saved) && (
            <div className="flex flex-wrap items-center justify-end gap-2.5">
              {saved && !dirty && (
                <span role="status" className="mr-auto text-[0.8125rem] text-muted-foreground">
                  Saved.
                </span>
              )}
              {dirty && (
                <>
                  <Button variant="quiet" onClick={() => setDraft({})} disabled={saving}>
                    Cancel
                  </Button>
                  <Button type="submit" disabled={saving}>
                    <span className="flex items-center gap-2">
                      <CircleCheck className="size-4" aria-hidden />
                      {saving ? "Saving…" : "Save sender"}
                    </span>
                  </Button>
                </>
              )}
            </div>
          )}
        </form>
      )}

      {sending && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-xl bg-surface-sunken px-4 py-3.5">
          <Send aria-hidden className="size-5 shrink-0 text-primary" strokeWidth={1.9} />
          <div className="min-w-[12rem] flex-1">
            <p className="text-[0.8125rem] font-semibold">Sending domain</p>
            <p className="text-xs leading-snug text-pretty text-muted-foreground">
              {domain
                ? verified
                  ? `${domain.domain} — emails go out from ${domain.sender}.`
                  : `${domain.domain} — nothing goes out from it until its DNS records are verified.`
                : workspace.sandbox
                  ? "No domain yet — and a workspace added by URL never sends email."
                  : "No domain yet — nothing can be sent until one is verified."}
            </p>
          </div>
          <Pill tone="neutral">{verified ? "verified" : "not verified"}</Pill>
          <Link href="/sending" className={SOFT_LINK}>
            <ArrowRight className="size-4" aria-hidden />
            {domain ? "Manage in Sending" : "Set up in Sending"}
          </Link>
        </div>
      )}
    </SettingsCard>
  );
}
