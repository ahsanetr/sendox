"use client";

import { FolderOpen, X } from "lucide-react";

import { useCallback, useEffect, useState } from "react";

import {
  beginShopifyInstall,
  disconnectShopifyStore,
  getImportedData,
  getShopifyStatus,
  syncShopifyStore,
  type ImportedData,
  type ShopifyStatus,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";
import { Button, EmptyState, Pill } from "@/components/app/primitives";

const RANK = { viewer: 0, editor: 1, admin: 2, owner: 3 } as const;



export function ShopifyPanel({
  onClose,
  onChange,
}: {
  /** Given when the panel is opened from somewhere and can be put away. */
  onClose?: () => void;
  /** Told when a store is connected, removed or imported from. */
  onChange?: () => void;
} = {}) {
  const { activeWorkspace, role } = useSession();
  const developer = useDeveloperView();
  const [status, setStatus] = useState<ShopifyStatus | null>(null);
  const [shop, setShop] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);
  const [data, setData] = useState<ImportedData | null>(null);

  const workspaceId = activeWorkspace?.id ?? null;

  const load = useCallback(async (id: string) => {
    try {
      setStatus(await getShopifyStatus(id));
      setData(await getImportedData(id));
      setError(null);
      onChange?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [onChange]);

  // Shopify sends the merchant back to this page with the outcome in the query
  // string, because the callback itself has no UI to show them.
  useEffect(() => {
    const timer = setTimeout(() => {
      const params = new URLSearchParams(window.location.search);
      const connected = params.get("shopify_connected");
      const failed = params.get("shopify_error");
      if (connected) setOutcome(`Connected ${connected}.`);
      if (failed) setError(failed);
      if (connected || failed) {
        window.history.replaceState({}, "", window.location.pathname);
      }
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (!workspaceId) return;
    const id = workspaceId;
    const timer = setTimeout(() => void load(id), 0);
    return () => clearTimeout(timer);
  }, [workspaceId, load]);

  if (!activeWorkspace) {
    return (
      <EmptyState
        icon={FolderOpen}
        headline="Select a workspace"
        body="A store connects to one workspace. Choose one from the switcher above."
      />
    );
  }

  const mayConnect = role !== null && RANK[role] >= RANK.admin;
  const stores = status?.stores ?? [];

  return (
    // Its own surface. On the old dark ground an unbordered block read as part
    // of the page; on this one everything else in the column is a white card,
    // and a section that is not reads as something that failed to render.
    <div className="panel p-5">
      <div className="mb-4 flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="text-[0.9375rem] font-semibold">Your Shopify store</h2>
          <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
            Sendox reads your catalogue, customers and order history. It never writes to
            your store.
          </p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors duration-200 hover:bg-surface-sunken hover:text-foreground"
          >
            <X className="size-4" aria-hidden />
          </button>
        )}
      </div>
      {error && <p className="mb-3 rounded-xl bg-destructive-soft px-3.5 py-2.5 text-sm text-destructive-soft-foreground">{error}</p>}
      {outcome && (
        <div className="mb-3">
          <p className="rounded-xl bg-primary-soft px-3.5 py-2.5 text-sm text-primary-soft-foreground">{outcome}</p>
        </div>
      )}

      {status && !status.ready && (
        <div className="mb-3">
          <p className="rounded-xl bg-destructive-soft px-3.5 py-2.5 text-sm text-destructive-soft-foreground">
            {developer
              ? status.hint
              : "Connecting a Shopify store is not set up on this server yet."}
          </p>
        </div>
      )}

      {status && developer && (
        <dl className="mb-4 flex flex-col gap-1 text-xs">
          <div className="flex flex-wrap gap-x-2">
            <dt className="w-28 shrink-0 text-muted-foreground">Redirect URL</dt>
            <dd className="min-w-0 font-mono break-all">{status.redirect_uri}</dd>
          </div>
          <div className="flex flex-wrap gap-x-2">
            <dt className="w-28 shrink-0 text-muted-foreground">Scopes</dt>
            <dd className="min-w-0 font-mono break-all">{status.scopes.join(", ")}</dd>
          </div>
          <div className="flex flex-wrap gap-x-2">
            <dt className="w-28 shrink-0 text-muted-foreground">API version</dt>
            <dd className="font-mono">{status.api_version}</dd>
          </div>
        </dl>
      )}

      {stores.length > 0 && (
        <ul className="mb-4 divide-y divide-border">
          {stores.map((store) => (
            <li key={store.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">
                  {store.shop_name ?? store.shop_domain}
                </span>
                <span className="block truncate text-xs text-muted-foreground">
                  {store.shop_domain}
                  {store.currency ? ` · ${store.currency}` : ""}
                </span>
              </span>
              <Pill tone="neutral">{store.connected ? "connected" : "disconnected"}</Pill>
              {store.connected && (
                <Button onClick={() =>
                    void (async () => {
                      setBusy(`sync-${store.id}`);
                      setError(null);
                      try {
                        await syncShopifyStore(activeWorkspace.id, store.id);
                        setOutcome(
                          "Import started. Your data will appear here shortly.",
                        );
                        // Give the worker a head start before reading counts back.
                        setTimeout(() => void load(activeWorkspace.id), 4000);
                      } catch (cause) {
                        setError(cause instanceof Error ? cause.message : String(cause));
                      } finally {
                        setBusy(null);
                      }
                    })()
                  } disabled={busy !== null}>
                  {busy === `sync-${store.id}` ? "Queuing…" : "Import data"}
                </Button>
              )}
              {mayConnect && store.connected && (
                <Button variant="quiet" onClick={() =>
                    void (async () => {
                      setBusy(store.id);
                      try {
                        await disconnectShopifyStore(activeWorkspace.id, store.id);
                        await load(activeWorkspace.id);
                      } catch (cause) {
                        setError(cause instanceof Error ? cause.message : String(cause));
                      } finally {
                        setBusy(null);
                      }
                    })()
                  } disabled={busy !== null}>
                  Disconnect
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}

      {/* Label above the control and the hint below the whole row, as the
          design sets out forms. The hint used to sit inside the label's own
          column, which pushed the button a line lower than the field it
          submits. */}
      <form
        className="border-t border-border pt-4"
        onSubmit={(event) => {
          event.preventDefault();
          void connect();
        }}
      >
        <label htmlFor="shopify-shop" className="mb-1.5 block text-sm font-medium">
          Store domain
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            id="shopify-shop"
            value={shop}
            onChange={(event) => setShop(event.target.value)}
            className="h-10 min-w-0 flex-[1_1_12rem] rounded-full border border-input bg-card px-4 text-sm outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25"
            placeholder="your-store.myshopify.com"
            disabled={!mayConnect || !status?.ready}
          />
          <Button type="submit" disabled={busy !== null || !mayConnect || !status?.ready || shop.trim().length < 3}>
            {busy === "install" ? "Redirecting…" : "Connect store"}
          </Button>
        </div>
        <p className="mt-1.5 text-xs text-muted-foreground">
          Just the handle is enough — northwind becomes northwind.myshopify.com
        </p>
      </form>

      {!mayConnect && (
        <p className="mt-2 text-xs text-muted-foreground">
          Connecting a store requires the admin role; you are {role}.
        </p>
      )}

      {data && data.counts.contacts + data.counts.products > 0 && (
        <div className="mt-5 border-t border-border pt-4">
          <h3 className="text-sm font-semibold">What Sendox has in hand</h3>
          <dl className="mt-3 grid grid-cols-3 gap-2.5">
            {[
              ["Contacts", data.counts.contacts],
              ["Events", data.counts.events],
              ["Products", data.counts.products],
            ].map(([label, value]) => (
              <div key={String(label)} className="flex flex-col-reverse rounded-xl bg-surface-sunken px-3.5 py-3">
                <dd className="tabular mt-0.5 text-lg font-semibold">{Number(value).toLocaleString()}</dd>
                <dt className="text-xs font-medium text-muted-foreground">{String(label)}</dt>
              </div>
            ))}
          </dl>

          {data.top_contacts.length > 0 && (
            <ul className="mt-3 divide-y divide-border">
              {data.top_contacts.map((contact) => (
                <li
                  key={contact.email}
                  className="flex flex-wrap items-baseline gap-2 py-1.5 text-xs"
                >
                  <span className="min-w-0 flex-1 truncate">
                    {contact.name ?? contact.email}
                  </span>
                  <span className="tabular text-muted-foreground">
                    {contact.orders} orders
                  </span>
                  <span className="tabular font-semibold">{contact.spent.toFixed(2)}</span>
                  <Pill tone="neutral">{contact.consent}</Pill>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <p className="mt-3 text-xs text-muted-foreground">
        You will be sent to your Shopify admin to approve access, then brought
        back here. Sendox only reads from your store, and its access is stored
        encrypted.
      </p>
    </div>
  );

  async function connect() {
    if (!activeWorkspace) return;
    setBusy("install");
    setError(null);
    try {
      const { authorize_url } = await beginShopifyInstall(activeWorkspace.id, shop.trim());
      // Full navigation, not fetch: this is the merchant's own Shopify admin.
      window.location.href = authorize_url;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      setBusy(null);
    }
  }
}
