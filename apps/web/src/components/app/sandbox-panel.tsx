"use client";

import { FlaskConical } from "lucide-react";
import { useState } from "react";

import { trySandboxBrand } from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button } from "@/components/app/primitives";

/** Build a workspace out of a brand's public pages and run every agent on it.
 *
 *  The agents are only worth judging on a real brand: a real vocabulary, a
 *  real price list, real claims to check. Getting a real brand to connect
 *  Shopify is a sales conversation, and a prototype has nothing to trade — so
 *  this reads the two things a shop already serves to anyone, its pages and
 *  (on Shopify) its catalogue at /products.json.
 *
 *  The workspace it makes can never send email. That is enforced in the send
 *  guard against the tenant's sandbox flag, not by this form omitting a
 *  button, because the brand never agreed to any of this.
 */
export function SandboxPanel() {
  const { refresh, setActiveWorkspaceId } = useSession();
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [started, setStarted] = useState<string | null>(null);

  async function start() {
    if (!url.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await trySandboxBrand(url.trim());
      setStarted(created.workspace.name);
      setUrl("");
      refresh();
      setActiveWorkspaceId(created.workspace.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel flex flex-col gap-3 rounded-xl p-5">
      <div className="flex items-center gap-2.5">
        <span
          aria-hidden
          className="grid size-8 place-items-center rounded-lg bg-authored-soft text-authored"
        >
          <FlaskConical className="size-4" />
        </span>
        <div>
          <h3 className="font-semibold tracking-[-0.01em]">
            Add a brand from its website
          </h3>
          <p className="text-[0.8125rem] text-muted-foreground">
            Sendox reads the shop&rsquo;s public pages and products, learns
            the brand, and drafts a first email.
          </p>
        </div>
      </div>

      {error && (
        <p className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive-soft-foreground">
          {error}
        </p>
      )}

      {started && (
        <p className="rounded-lg bg-primary-soft px-3.5 py-2.5 text-[0.8125rem] text-primary-soft-foreground">
          Reading <strong>{started}</strong>. This takes a few minutes.
          Progress shows on Home.
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        <label htmlFor="sandbox-url" className="sr-only">
          The brand&rsquo;s website
        </label>
        <input
          id="sandbox-url"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          onKeyDown={(event) => event.key === "Enter" && void start()}
          placeholder="allbirds.com"
          className="h-11 min-w-[14rem] flex-1 rounded-lg border border-input bg-card px-3 outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25"
        />
        <Button onClick={() => void start()} disabled={busy || !url.trim()}>
          {busy ? "Starting…" : "Add brand"}
        </Button>
      </div>

      <p className="text-xs text-muted-foreground text-pretty">
        A brand added this way is for trying Sendox out: it has no contacts
        and cannot send email.
      </p>
    </div>
  );
}
