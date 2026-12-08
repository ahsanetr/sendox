"use client";

import {
  Maximize2,
  Pencil,
  ShieldAlert,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useRef, useState } from "react";

import {
  addTemplateDesign,
  deleteAdminTemplate,
  deleteAdminTenant,
  rereadTemplate,
  putAdminTemplate,
  getAdminTemplates,
  getAdminTenants,
  uploadTemplateImage,
  type AdminTemplate,
  type AdminTenant,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";
import { PageHeader } from "@/components/app/page-header";
import { Button, EmptyState, Pill, Section } from "@/components/app/primitives";

/** The operator's view: every workspace on this installation, and the library.
 *
 *  Access is decided by the API, which answers 404 to anyone not on the
 *  configured allowlist. This page asks and reports what it is told rather
 *  than deciding for itself — a client-side check is a convenience for the
 *  person who passes it, never a control on the person who does not.
 */
export default function AdminPage() {
  const { me } = useSession();
  const [error, setError] = useState<string | null>(null);

  // One fetch for both halves, through the app's polling hook rather than a
  // hand-rolled effect: the React Compiler rejects setState in an effect
  // body, and this is the same loading contract every other screen uses.
  const {
    data,
    error: denied,
    refresh,
  } = usePolledResource(
    async () => {
      const [workspaces, library] = await Promise.all([
        getAdminTenants(),
        getAdminTemplates(),
      ]);
      return { ...workspaces, templates: library.templates };
    },
    undefined,
    [],
  );

  const tenants = data?.tenants ?? null;
  const templates = data?.templates ?? [];
  const totals = data?.totals ?? null;

  if (denied) {
    return (
      <>
        <PageHeader
          title="Operator"
          description="Not available on this account."
        />
        <Section>
          <EmptyState
            icon={ShieldAlert}
            headline="Nothing here"
            body="This dashboard is limited to the addresses in PLATFORM_ADMINS. Signed in as a different account, or the list is empty."
          />
        </Section>
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="Operator"
        description={`Every workspace on this installation, and the shared library. Signed in as ${me?.user.email ?? ""}.`}
        action={
          <a
            href="/admin/library"
            className="inline-flex h-10 shrink-0 items-center justify-center rounded-lg border border-input bg-card px-4 font-medium text-foreground transition-colors duration-200 hover:bg-surface-sunken"
          >
            Import references
          </a>
        }
      />

      <Section title="Workspaces" tone="teal">
        {totals && (
          <p className="mb-3 text-[0.8125rem] text-muted-foreground">
            <span className="tabular font-semibold text-foreground">
              {totals.workspaces}
            </span>{" "}
            workspaces · <span className="tabular">{totals.sandbox}</span>{" "}
            sandbox · <span className="tabular">{totals.contacts}</span>{" "}
            contacts · <span className="tabular">{totals.sends}</span> sends
          </p>
        )}
        {error && (
          <p className="mb-3 rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive-soft-foreground">
            {error}
          </p>
        )}
        {tenants === null ? (
          <p className="text-sm text-muted-foreground">
            Reading every workspace…
          </p>
        ) : (
          <ul className="flex flex-col divide-y divide-border">
            {tenants.map((tenant) => (
              <TenantRow
                key={tenant.id}
                tenant={tenant}
                onDeleted={refresh}
                onError={setError}
              />
            ))}
          </ul>
        )}
      </Section>

      <Section title="Campaign library" tone="authored">
        <p className="mb-3 text-[0.8125rem] text-muted-foreground text-pretty">
          Shared by every workspace, and read by the Design Agent as design
          inspiration — a moodboard it synthesises from, never a set of layouts
          it picks one of. Edits here survive a deploy — seeding only inserts
          entries that are missing.
        </p>
        <AddDesigns onAdded={refresh} />

        <ul className="mt-4 grid gap-3 lg:grid-cols-2">
          {templates.map((template) => (
            <TemplateRow
              key={template.slug}
              template={template}
              onChanged={refresh}
            />
          ))}
        </ul>
      </Section>
    </>
  );
}

function TenantRow({
  tenant,
  onDeleted,
  onError,
}: {
  tenant: AdminTenant;
  onDeleted: () => void;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);

  async function remove() {
    setBusy(true);
    try {
      await deleteAdminTenant(tenant.id);
      onDeleted();
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : String(cause));
      setBusy(false);
    }
  }

  const counts = Object.entries(tenant.counts).filter(([, value]) => value > 0);

  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2.5">
      <span className="font-medium">{tenant.name}</span>
      {tenant.sandbox && <Pill tone="authored">sandbox</Pill>}
      <span className="text-xs text-muted-foreground">
        {tenant.owners.join(", ") || "no owner"}
      </span>
      <span className="tabular ml-auto text-xs text-muted-foreground">
        {counts.length === 0
          ? "empty"
          : counts
              .map(([key, value]) => `${value} ${key.replace("_", " ")}`)
              .join(" · ")}
      </span>
      {asking ? (
        <span className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void remove()}
            disabled={busy}
            className="cursor-pointer rounded-md bg-destructive-soft px-2.5 py-1 text-xs font-semibold text-destructive-soft-foreground disabled:opacity-50"
          >
            {busy ? "Deleting…" : "Confirm"}
          </button>
          <button
            type="button"
            onClick={() => setAsking(false)}
            className="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
          >
            Cancel
          </button>
        </span>
      ) : (
        <button
          type="button"
          onClick={() => setAsking(true)}
          aria-label={`Delete ${tenant.name}`}
          className="cursor-pointer rounded-md p-1 text-muted-foreground transition-colors hover:text-destructive"
        >
          <Trash2 className="size-4" />
        </button>
      )}
    </li>
  );
}

function TemplateRow({
  template,
  onChanged,
}: {
  template: AdminTemplate;
  onChanged: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function run(label: string, work: () => Promise<unknown>) {
    setBusy(label);
    setProblem(null);
    try {
      await work();
      onChanged();
    } catch (cause) {
      setProblem(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  return (
    <li className="panel flex gap-3 rounded-xl p-3">
      {/* The thumbnail is the link to the full design. An email screenshot is
          ten times taller than it is wide, so a 56px crop shows the logo and
          nothing else — the only useful way to look at one is full size. */}
      {template.image_url ? (
        <a
          href={template.image_url}
          target="_blank"
          rel="noreferrer"
          title="Open the full design"
          className="group relative h-20 w-14 shrink-0 overflow-hidden rounded-md bg-surface-sunken"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={template.image_url}
            alt={`${template.name} design`}
            className="h-full w-full object-cover object-top"
          />
          <span className="absolute inset-0 grid place-items-center bg-foreground/0 text-transparent transition group-hover:bg-foreground/55 group-hover:text-white">
            <Maximize2 className="size-4" aria-hidden />
          </span>
        </a>
      ) : (
        <span className="grid h-20 w-14 shrink-0 place-items-center rounded-md bg-surface-sunken text-[0.625rem] text-muted-foreground">
          none
        </span>
      )}

      <div className="flex min-w-0 flex-1 flex-col gap-1">
        {editing ? (
          <EditTemplate
            template={template}
            onSaved={() => {
              setEditing(false);
              onChanged();
            }}
            onCancel={() => setEditing(false)}
          />
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate font-medium">{template.name}</span>
              <Pill tone={template.kind === "reference" ? "teal" : "neutral"}>
                {template.kind}
              </Pill>
            </div>
            <p className="line-clamp-2 text-[0.8125rem] text-pretty text-muted-foreground">
              {template.notes || template.goal}
            </p>
            {problem && (
              <p className="text-xs text-destructive-soft-foreground">
                {problem}
              </p>
            )}

            <input
              ref={input}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file)
                  void run("replace", () =>
                    uploadTemplateImage(template.slug, file),
                  );
                event.target.value = "";
              }}
            />

            {confirming ? (
              <div className="mt-auto flex flex-wrap items-center gap-2">
                <span className="text-xs text-subtle-foreground">
                  Delete {template.name}?
                </span>
                <button
                  type="button"
                  onClick={() =>
                    void run("delete", () => deleteAdminTemplate(template.slug))
                  }
                  disabled={busy !== null}
                  className="cursor-pointer rounded-md bg-destructive-soft px-2.5 py-1 text-xs font-semibold text-destructive-soft-foreground disabled:opacity-50"
                >
                  {busy === "delete" ? "Deleting…" : "Delete"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirming(false)}
                  className="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <div className="mt-auto flex flex-wrap gap-1">
                <Action
                  icon={Upload}
                  label={template.image_url ? "Replace" : "Upload"}
                  busy={busy === "replace"}
                  disabled={busy !== null}
                  onClick={() => input.current?.click()}
                />
                {template.image_url && (
                  <Action
                    icon={Sparkles}
                    label="Re-read"
                    title="Describe this design again from the picture"
                    busy={busy === "reread"}
                    disabled={busy !== null}
                    onClick={() =>
                      void run("reread", () => rereadTemplate(template.slug))
                    }
                  />
                )}
                <Action
                  icon={Pencil}
                  label="Edit"
                  disabled={busy !== null}
                  onClick={() => setEditing(true)}
                />
                <Action
                  icon={Trash2}
                  label="Delete"
                  destructive
                  disabled={busy !== null}
                  onClick={() => setConfirming(true)}
                />
              </div>
            )}
          </>
        )}
      </div>
    </li>
  );
}

/** One card action. Small, labelled, and never icon-only — a row of bare
 *  glyphs is a quiz, and these four are not guessable from their shapes. */
function Action({
  icon: Icon,
  label,
  title,
  busy,
  disabled,
  destructive,
  onClick,
}: {
  icon: LucideIcon;
  label: string;
  title?: string;
  busy?: boolean;
  disabled?: boolean;
  destructive?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title ?? label}
      className={`flex cursor-pointer items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
        destructive
          ? "text-muted-foreground hover:bg-destructive-soft hover:text-destructive-soft-foreground"
          : "text-subtle-foreground hover:bg-surface-sunken hover:text-foreground"
      }`}
    >
      <Icon className="size-3.5" aria-hidden />
      {busy ? "…" : label}
    </button>
  );
}

/** Drop in any number of designs; the model names and describes each one.
 *
 *  No slug, no name, no form before the picture. A library is only useful if
 *  it is easy to grow, and making somebody invent an identifier and write six
 *  fields per upload is how one stays at twelve entries forever.
 *
 *  Uploaded one at a time rather than in parallel. These cross a tunnel that
 *  has been dropping connections, and each one also costs a model call —
 *  nine at once is nine chances to fail together and a bill for the ones that
 *  did not.
 */
function AddDesigns({ onAdded }: { onAdded: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const [problems, setProblems] = useState<string[]>([]);

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    const list = Array.from(files);
    const failed: string[] = [];

    for (const [index, file] of list.entries()) {
      setProgress(`Reading ${file.name} (${index + 1} of ${list.length})…`);
      try {
        await addTemplateDesign(file);
      } catch (cause) {
        failed.push(
          `${file.name}: ${cause instanceof Error ? cause.message : String(cause)}`,
        );
      }
    }

    setProgress(null);
    setProblems(failed);
    onAdded();
    if (input.current) input.current.value = "";
  }

  return (
    <div className="rounded-xl border border-dashed border-input p-4">
      <div className="flex flex-wrap items-center gap-3">
        <input
          ref={input}
          type="file"
          multiple
          accept="image/png,image/jpeg,image/webp,image/gif"
          className="hidden"
          onChange={(event) => void upload(event.target.files)}
        />
        <Button
          onClick={() => input.current?.click()}
          disabled={progress !== null}
        >
          <Upload className="mr-1.5 size-4" aria-hidden />
          {progress ? "Working…" : "Add designs"}
        </Button>
        <p className="text-[0.8125rem] text-muted-foreground text-pretty">
          {progress ??
            "Drop in any email screenshots. The model reads each one and writes the entry — you can correct it below."}
        </p>
      </div>
      {problems.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1">
          {problems.map((line) => (
            <li key={line} className="text-xs text-destructive-soft-foreground">
              {line}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Correct what the model wrote. Four fields, because those are the four it
 *  can be wrong about in a way that matters: the name, what the design is
 *  for, its anatomy, and which renderer could build it. */
function EditTemplate({
  template,
  onSaved,
  onCancel,
}: {
  template: AdminTemplate;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState({
    name: template.name,
    goal: template.goal,
    notes: template.notes,
    pitfall: template.pitfall,
    layout_id: template.layout_id,
  });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      // Only the fields this form owns. Spreading the whole template back
      // would send `slug` too, which the API refuses to change — it happens
      // to drop it before that check, and depending on that is how a working
      // edit button breaks the day somebody tightens the request model.
      await putAdminTemplate(template.slug, {
        ...draft,
        when_to_use: template.when_to_use,
        kind: template.kind,
        image_url: template.image_url,
        subject_examples: template.subject_examples,
        structure: template.structure,
        position: template.position,
      });
      onSaved();
    } catch (cause) {
      setProblem(cause instanceof Error ? cause.message : String(cause));
      setBusy(false);
    }
  }

  const field =
    "w-full rounded-md border border-input bg-card px-2 py-1.5 text-[0.8125rem] outline-none focus:border-ring";

  return (
    <div className="flex flex-col gap-2">
      <input
        value={draft.name}
        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        aria-label="Name"
        className={field}
      />
      <textarea
        value={draft.goal}
        onChange={(e) => setDraft({ ...draft, goal: e.target.value })}
        aria-label="What it is for"
        rows={2}
        className={field}
      />
      <textarea
        value={draft.notes}
        onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
        aria-label="Anatomy"
        rows={3}
        className={field}
      />
      <textarea
        value={draft.pitfall}
        onChange={(e) => setDraft({ ...draft, pitfall: e.target.value })}
        aria-label="What goes wrong"
        rows={2}
        className={field}
      />
      <select
        value={draft.layout_id}
        onChange={(e) => setDraft({ ...draft, layout_id: e.target.value })}
        aria-label="Layout"
        className={field}
      >
        <option value="announcement">announcement</option>
        <option value="single-product">single-product</option>
        <option value="product-showcase">product-showcase</option>
      </select>
      {problem && (
        <p className="text-xs text-destructive-soft-foreground">{problem}</p>
      )}
      <div className="flex gap-2">
        <Button onClick={() => void save()} disabled={busy}>
          {busy ? "Saving…" : "Save"}
        </Button>
        <Button variant="quiet" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
