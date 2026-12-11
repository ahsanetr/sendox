"use client";

import { CircleAlert, CircleCheck, Clock, Globe, X } from "lucide-react";
import { useMemo, useState } from "react";

import {
  acceptInvitation,
  createWorkspace,
  deleteWorkspace,
  saveBrandProfile,
  updateWorkspace,
  type BrandProfilePatch,
  type Me,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button, Pill, Segmented } from "@/components/app/primitives";
import type { WorkspaceFacts } from "@/components/settings/data";
import {
  ErrorLine,
  FIELD,
  FormField,
  RANK,
  SelectInput,
  SettingsCard,
  TextInput,
  canManage,
  initials,
  messageOf,
  roleLabel,
} from "@/components/settings/parts";

type Workspace = Me["workspaces"][number];

// ------------------------------------------------------------ choices offered

/** Every timezone the browser knows, labelled the way a person reads one:
 *  the offset first, then the city. Sorted west to east. */
function timezoneOptions(current: string): { value: string; label: string }[] {
  let zones: string[] = [];
  try {
    zones = Intl.supportedValuesOf("timeZone");
  } catch {
    /* an older browser: the current value and UTC are still offered */
  }
  const all = Array.from(new Set(["UTC", current, ...zones]));
  const now = new Date();
  const rows = all.map((zone) => {
    let offset = "+00:00";
    try {
      const part = new Intl.DateTimeFormat("en", { timeZone: zone, timeZoneName: "longOffset" })
        .formatToParts(now)
        .find((p) => p.type === "timeZoneName")?.value;
      const found = part?.match(/([+-])(\d{1,2})(?::(\d{2}))?/);
      if (found) offset = `${found[1]}${found[2].padStart(2, "0")}:${found[3] ?? "00"}`;
    } catch {
      /* a zone this browser cannot place is listed at UTC */
    }
    const minutes =
      (offset[0] === "-" ? -1 : 1) * (Number(offset.slice(1, 3)) * 60 + Number(offset.slice(4)));
    const city = (zone.split("/").pop() ?? zone).replace(/_/g, " ");
    return { value: zone, label: `(UTC${offset.replace("-", "−")}) ${city}`, minutes, city };
  });
  rows.sort((a, b) => a.minutes - b.minutes || a.city.localeCompare(b.city));
  return rows.map(({ value, label }) => ({ value, label }));
}

/** Languages a shop is commonly written in. The list is a convenience, not a
 *  limit: whatever the workspace already has is always offered too. */
const LANGUAGE_TAGS = [
  "en", "en-GB", "en-US", "en-AU", "en-CA", "es", "fr", "de", "it", "pt", "pt-BR", "nl",
  "sv", "nb", "da", "fi", "is", "pl", "cs", "sk", "hu", "ro", "bg", "el", "tr", "uk",
  "ru", "ar", "he", "ur", "hi", "bn", "id", "ms", "th", "vi", "ja", "ko", "zh", "zh-TW",
];

function languageOptions(current: string): { value: string; label: string }[] {
  let names: Intl.DisplayNames | null = null;
  try {
    names = new Intl.DisplayNames(["en"], { type: "language" });
  } catch {
    /* the tags themselves are shown */
  }
  const label = (tag: string) => {
    try {
      return names?.of(tag) ?? tag;
    } catch {
      return tag;
    }
  };
  const tags = current && !LANGUAGE_TAGS.includes(current) ? [current, ...LANGUAGE_TAGS] : LANGUAGE_TAGS;
  const rows = tags.map((tag) => ({ value: tag, label: label(tag) }));
  rows.sort((a, b) => a.label.localeCompare(b.label));
  return current ? rows : [{ value: "", label: "Not set" }, ...rows];
}

function currencyOptions(current: string): { value: string; label: string }[] {
  let codes: string[] = [];
  try {
    codes = Intl.supportedValuesOf("currency");
  } catch {
    /* the current value is still offered */
  }
  const all = current && !codes.includes(current) ? [current, ...codes] : codes;
  const rows = all.map((code) => {
    let symbol = "";
    try {
      symbol =
        new Intl.NumberFormat("en", {
          style: "currency",
          currency: code,
          currencyDisplay: "narrowSymbol",
        })
          .formatToParts(0)
          .find((p) => p.type === "currency")?.value ?? "";
    } catch {
      /* a code with no symbol is listed by its letters alone */
    }
    return { value: code, label: symbol && symbol !== code ? `${code} — ${symbol}` : code };
  });
  return current ? rows : [{ value: "", label: "Not set" }, ...rows];
}

/** An address as a person writes it: no scheme, no trailing slash. */
function bareAddress(url: string): string {
  return url.replace(/^https?:\/\//i, "").replace(/\/+$/, "");
}

// ----------------------------------------------------------- workspace details

type Draft = { name?: string; timezone?: string; language?: string; currency?: string };

/** The basics of the workspace in view.
 *
 *  Each field is here because something real stands behind it. The name and
 *  timezone are the workspace's own; language and currency are how the brand
 *  addresses its customers; the website and the mode are facts about how the
 *  workspace was made, so they are shown and cannot be typed over.
 */
export function WorkspaceDetailsCard({
  workspace,
  facts,
}: {
  workspace: Workspace;
  facts: WorkspaceFacts;
}) {
  const { role, refresh } = useSession();
  const [draft, setDraft] = useState<Draft>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const mayManage = canManage(role);
  const mayEdit = role !== null && RANK[role] >= RANK.editor;
  const { addressing } = facts;

  const name = draft.name ?? workspace.name;
  const timezone = draft.timezone ?? workspace.timezone;
  const language = draft.language ?? addressing?.language ?? "";
  const currency = (draft.currency ?? addressing?.currency ?? "").toUpperCase();

  const timezones = useMemo(() => timezoneOptions(workspace.timezone), [workspace.timezone]);
  const languages = useMemo(
    () => languageOptions(addressing?.language ?? ""),
    [addressing?.language],
  );
  const currencies = useMemo(
    () => currencyOptions((addressing?.currency ?? "").toUpperCase()),
    [addressing?.currency],
  );

  const workspacePatch: { name?: string; timezone?: string } = {};
  if (name.trim() !== workspace.name) workspacePatch.name = name.trim();
  if (timezone !== workspace.timezone) workspacePatch.timezone = timezone;
  const brandPatch: BrandProfilePatch = {};
  if (addressing && language !== (addressing.language ?? "")) brandPatch.language = language;
  if (addressing && currency !== (addressing.currency ?? "").toUpperCase()) {
    brandPatch.currency = currency;
  }
  const changesWorkspace = Object.keys(workspacePatch).length > 0;
  const changesBrand = Object.keys(brandPatch).length > 0;
  const dirty = changesWorkspace || changesBrand;
  const valid = name.trim().length >= 2;

  function change(patch: Draft) {
    setSaved(false);
    setDraft((was) => ({ ...was, ...patch }));
  }

  async function save() {
    if (!dirty || !valid) return;
    setSaving(true);
    setError(null);
    try {
      if (changesBrand) {
        await saveBrandProfile(workspace.id, brandPatch);
        await facts.reload();
      }
      if (changesWorkspace) await updateWorkspace(workspace.id, workspacePatch);
      setDraft({});
      setSaved(true);
      // The name and timezone live on the session's copy of the workspace.
      if (changesWorkspace) refresh();
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setSaving(false);
    }
  }

  const mode = workspace.sandbox ? "sandbox" : "live";

  return (
    <SettingsCard
      title="Workspace details"
      caption="The basics every agent uses — dates, prices and links in your emails come from here."
    >
      {error && <ErrorLine>{error}</ErrorLine>}

      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <FormField id="workspace-name" label="Workspace name" required>
            <TextInput
              id="workspace-name"
              value={name}
              required
              minLength={2}
              disabled={!mayManage}
              onChange={(value) => change({ name: value })}
            />
          </FormField>

          {facts.website && (
            <FormField id="workspace-website" label="Store website">
              <TextInput
                id="workspace-website"
                icon={Globe}
                value={bareAddress(facts.website)}
                disabled
              />
            </FormField>
          )}

          <FormField id="workspace-timezone" label="Timezone">
            <SelectInput
              id="workspace-timezone"
              icon={Clock}
              value={timezone}
              options={timezones}
              disabled={!mayManage}
              onChange={(value) => change({ timezone: value })}
            />
          </FormField>

          {addressing && (
            <>
              <FormField id="workspace-language" label="Language">
                <SelectInput
                  id="workspace-language"
                  value={language}
                  options={languages}
                  disabled={!mayEdit}
                  onChange={(value) => change({ language: value })}
                />
              </FormField>
              <FormField id="workspace-currency" label="Currency">
                <SelectInput
                  id="workspace-currency"
                  value={currency}
                  options={currencies}
                  disabled={!mayEdit}
                  onChange={(value) => change({ currency: value })}
                />
              </FormField>
            </>
          )}
        </div>

        <div className="flex flex-col gap-1.5">
          <span id="workspace-mode-label" className="text-[0.8125rem] font-medium">
            Workspace mode
          </span>
          {/* How a workspace was made is not something to switch afterwards, so
              the control shows the answer and takes no input. */}
          <div inert className="max-w-full">
            <Segmented
              label="Workspace mode"
              value={mode}
              onChange={() => undefined}
              options={[
                {
                  id: "sandbox",
                  label: (
                    <>
                      Sandbox
                      <span className="hidden sm:inline">— added by URL, nothing is sent</span>
                    </>
                  ),
                },
                {
                  id: "live",
                  label: (
                    <>
                      Live
                      <span className="hidden sm:inline">
                        {facts.storeConnected ? "— connected Shopify store" : "— can send email"}
                      </span>
                    </>
                  ),
                },
              ]}
            />
          </div>
          <p className="text-xs text-pretty text-muted-foreground">
            {workspace.sandbox
              ? "This workspace was added by URL, so nothing is ever sent from it. The mode is set when a workspace is made."
              : "This workspace can send email. The mode is set when a workspace is made."}
          </p>
        </div>

        {!mayManage && (
          <p className="text-xs text-muted-foreground">
            Only the merchant and admins can change the name and timezone.
          </p>
        )}

        {mayEdit && (
          <div className="flex flex-wrap items-center justify-end gap-2.5">
            {saved && !dirty && (
              <span role="status" className="mr-auto text-[0.8125rem] text-muted-foreground">
                Saved.
              </span>
            )}
            <Button variant="quiet" onClick={() => setDraft({})} disabled={!dirty || saving}>
              Cancel
            </Button>
            <Button type="submit" disabled={!dirty || !valid || saving}>
              <span className="flex items-center gap-2">
                <CircleCheck className="size-4" aria-hidden />
                {saving ? "Saving…" : "Save changes"}
              </span>
            </Button>
          </div>
        )}
      </form>
    </SettingsCard>
  );
}

// ------------------------------------------------------------ delete workspace

/** Delete, with the amount of friction the thing being deleted deserves.
 *
 *  A sandbox goes on one confirmation: it was built from a stranger's public
 *  pages and holds nothing anybody typed. A real brand asks for its name typed
 *  back, because this ends contacts, drafts, sends and tracking history at
 *  once and the database cascades make it irreversible on commit.
 *
 *  Making both paths ask the same question would be the mistake. A prompt
 *  that fires on things nobody minds losing is a prompt people learn to click
 *  through — and then the one that mattered goes the same way.
 */
export function DeleteWorkspaceCard({ workspace }: { workspace: Workspace }) {
  const { refresh, setActiveWorkspaceId } = useSession();
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disposable = Boolean(workspace.sandbox);
  const matches = typed.trim() === workspace.name.trim();

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      // The API wants the workspace's own key back for a real brand. The
      // person proves they mean it by typing the name; the key is ours to send.
      await deleteWorkspace(workspace.id, disposable ? undefined : workspace.slug);
      setActiveWorkspaceId(null);
      refresh();
    } catch (cause) {
      setError(messageOf(cause));
      setBusy(false);
    }
  }

  return (
    <section className="flex flex-col gap-4 rounded-2xl border border-dashed border-destructive/60 bg-card p-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <CircleAlert aria-hidden className="size-5 shrink-0 text-destructive" strokeWidth={1.9} />
        <div className="min-w-[14rem] flex-1">
          <h2 className="text-[0.9375rem] font-semibold tracking-[-0.01em]">
            Delete this workspace
          </h2>
          <p className="text-[0.8125rem] leading-snug text-pretty text-muted-foreground">
            {disposable
              ? `Removes ${workspace.name} and everything Sendox read and wrote for it. It was built from public pages, so there is nothing of yours in it. This cannot be undone.`
              : `Removes ${workspace.name} and everything in it — contacts, drafts, sends and tracking history. This cannot be undone.`}
          </p>
        </div>
        {!asking && (
          <button
            type="button"
            onClick={() => setAsking(true)}
            className="inline-flex h-10 shrink-0 cursor-pointer items-center gap-2 rounded-full border border-destructive/60 bg-destructive-soft/40 px-5 text-[0.875rem] font-semibold text-destructive transition-colors duration-200 hover:bg-destructive-soft"
          >
            <X className="size-4" aria-hidden />
            Delete workspace
          </button>
        )}
      </div>

      {asking && (
        <div className="flex flex-col gap-3 border-t border-dashed border-destructive/30 pt-4">
          {error && <ErrorLine>{error}</ErrorLine>}
          {disposable ? (
            <p className="text-[0.8125rem] font-medium text-pretty">
              Delete {workspace.name} for good?
            </p>
          ) : (
            <label htmlFor="delete-confirm" className="text-[0.8125rem] font-medium text-pretty">
              Type {workspace.name} to confirm.
            </label>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {!disposable && (
              <input
                id="delete-confirm"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                placeholder={workspace.name}
                autoComplete="off"
                className={`${FIELD} max-w-xs min-w-[12rem] flex-1`}
              />
            )}
            <button
              type="button"
              onClick={() => void remove()}
              disabled={busy || (!disposable && !matches)}
              className="inline-flex h-10 shrink-0 cursor-pointer items-center rounded-full bg-destructive px-5 text-[0.875rem] font-semibold text-white transition disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busy ? "Deleting…" : "Delete for good"}
            </button>
            <Button
              variant="quiet"
              disabled={busy}
              onClick={() => {
                setAsking(false);
                setTyped("");
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------- workspace list

/** Every workspace this person is in, the way to move between them, and the
 *  two ways to get another: make one, or accept an invitation to one. */
export function WorkspacesCard() {
  const { me, activeWorkspaceId, setActiveWorkspaceId, refresh } = useSession();
  const [newName, setNewName] = useState("");
  const [joinToken, setJoinToken] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!me) return null;

  async function run(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await action();
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  const create = () =>
    run("create", async () => {
      const created = await createWorkspace(newName.trim());
      setNewName("");
      setActiveWorkspaceId(created.id);
      refresh();
    });

  const join = () =>
    run("join", async () => {
      const joined = await acceptInvitation(joinToken.trim());
      setJoinToken("");
      setActiveWorkspaceId(joined.workspace.id);
      refresh();
    });

  return (
    <SettingsCard
      title="Workspaces"
      caption="Each workspace is one brand, kept separate from the others. Choose one to work in it."
    >
      {error && <ErrorLine>{error}</ErrorLine>}

      {me.workspaces.length === 0 ? (
        <p className="rounded-xl bg-surface-sunken px-4 py-3 text-[0.8125rem] text-muted-foreground">
          No workspaces yet. Create one below to get started.
        </p>
      ) : (
        <ul className="flex flex-col gap-2.5">
          {me.workspaces.map((workspace) => {
            const selected = workspace.id === activeWorkspaceId;
            return (
              <li key={workspace.id}>
                <button
                  type="button"
                  onClick={() => setActiveWorkspaceId(workspace.id)}
                  aria-pressed={selected}
                  className={`flex w-full min-w-0 cursor-pointer flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border px-3 py-2.5 text-left transition-colors duration-200 ${
                    selected
                      ? "border-primary bg-primary-soft/40"
                      : "border-border hover:border-border-strong"
                  }`}
                >
                  <span
                    aria-hidden
                    className="grid size-9 shrink-0 place-items-center rounded-lg bg-brand-deep text-xs font-bold text-brand-deep-foreground"
                  >
                    {initials(workspace.name)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[0.875rem] font-semibold">
                      {workspace.name}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {workspace.sandbox ? "Sandbox · added by URL" : "Live"}
                      {selected ? " · you are working here" : ""}
                    </span>
                  </span>
                  <Pill tone="neutral" dot={false}>
                    {roleLabel(workspace.role)}
                  </Pill>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <div className="grid gap-4 border-t border-border pt-4 sm:grid-cols-2">
        <form
          className="flex flex-col gap-1.5"
          onSubmit={(event) => {
            event.preventDefault();
            if (newName.trim().length >= 2) void create();
          }}
        >
          <FormField id="workspace-new" label="New workspace">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex min-w-[10rem] flex-1">
                <TextInput
                  id="workspace-new"
                  value={newName}
                  onChange={setNewName}
                  placeholder="Brand name"
                  minLength={2}
                />
              </div>
              <Button type="submit" disabled={busy !== null || newName.trim().length < 2}>
                {busy === "create" ? "Creating…" : "Create"}
              </Button>
            </div>
          </FormField>
        </form>

        <form
          className="flex flex-col gap-1.5"
          onSubmit={(event) => {
            event.preventDefault();
            if (joinToken.trim().length >= 10) void join();
          }}
        >
          <FormField
            id="workspace-join"
            label="Join with an invitation code"
            hint="Paste the code from your invitation. It only works for the address it was sent to."
          >
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex min-w-[10rem] flex-1">
                <TextInput
                  id="workspace-join"
                  value={joinToken}
                  onChange={setJoinToken}
                  placeholder="Code from the invitation email"
                  autoComplete="off"
                />
              </div>
              <Button
                type="submit"
                variant="quiet"
                disabled={busy !== null || joinToken.trim().length < 10}
              >
                {busy === "join" ? "Joining…" : "Join"}
              </Button>
            </div>
          </FormField>
        </form>
      </div>
    </SettingsCard>
  );
}
