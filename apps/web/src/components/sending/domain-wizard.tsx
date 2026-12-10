"use client";

import { AlertTriangle, CheckCircle2, Copy, Globe, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";

import {
  type DnsFinding,
  type SendingDomainDetail,
  type SendingOverview,
  addSendingDomain,
  checkSendingDomain,
  getSending,
  removeSendingDomain,
  setSender,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";
import { Button, EmptyState, Pill } from "@/components/app/primitives";

/** Domain authentication (M16 FE-1, FE-2).
 *
 *  The screen is a checklist, not a form, because that is what the task is:
 *  five records to put somewhere else, and a way to find out which of them
 *  landed. Everything here is in service of the merchant not having to guess
 *  which one is wrong.
 *
 *  Each record shows its own verdict and its own reason. A single "not
 *  verified" banner sends somebody to re-read all five; "the second CNAME is
 *  proxied" sends them to the one that is.
 */
export function DomainWizard() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id;

  const { data, refresh } = usePolledResource<SendingOverview | null>(
    () => (workspaceId ? getSending(workspaceId) : Promise.resolve(null)),
    undefined,
    [workspaceId],
  );

  const [domain, setDomain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function add() {
    if (!workspaceId || domain.trim().length < 3) return;
    setBusy(true);
    setError(null);
    try {
      await addSendingDomain(workspaceId, domain.trim());
      setDomain("");
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  if (!activeWorkspace) {
    return (
      <EmptyState
        icon={Globe}
        headline="Select a workspace"
        body="A sending domain belongs to one brand."
      />
    );
  }

  return (
    <div className="stagger flex flex-col gap-4">
      <Quota data={data} />

      <div className="panel p-5">
        <label htmlFor="sending-domain" className="mb-1.5 block font-medium">
          What domain will you send from?
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            id="sending-domain"
            value={domain}
            onChange={(event) => setDomain(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void add();
            }}
            disabled={busy || data?.configured === false}
            placeholder="yourbrand.com"
            className="h-10 min-w-64 flex-1 rounded-lg border border-input bg-card px-3 outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50"
          />
          <Button onClick={() => void add()} disabled={busy || domain.trim().length < 3}>
            {busy ? "Adding…" : "Add domain"}
          </Button>
        </div>
        <p className="mt-1.5 text-xs text-muted-foreground">
          Use the domain your customers already know you by. Mail from a domain
          nobody recognises gets filtered however well it is signed.
        </p>
        {data?.configured === false && (
          <p className="mt-3 rounded-lg bg-attention-soft px-3 py-2 text-[0.8125rem] text-attention-soft-foreground">
            Email sending is not set up on this server yet, so no domain can be added.
          </p>
        )}
        {error && (
          <p className="mt-3 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] text-destructive-soft-foreground">
            {error}
          </p>
        )}
      </div>

      {(data?.domains.length ?? 0) === 0 ? (
        <EmptyState
          icon={Globe}
          headline="No sending domain yet"
          body="Nothing can be sent until one domain is authenticated. It takes five DNS records and about ten minutes."
        />
      ) : (
        data?.domains.map((entry) => (
          <DomainCard key={entry.id} entry={entry} onChanged={refresh} />
        ))
      )}
    </div>
  );
}

/** What Amazon will currently allow. Shown first because it bounds everything
 *  below it: a verified domain on an account that cannot send is not progress. */
function Quota({ data }: { data: SendingOverview | null | undefined }) {
  const developer = useDeveloperView();
  if (!data?.quota) return null;
  const { quota } = data;
  return (
    <div className="panel flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3.5">
      <span className="flex items-center gap-2 text-[0.8125rem] font-medium">
        Sending
        <Pill tone={quota.sandbox ? "attention" : "positive"}>
          {quota.sandbox ? "Test mode" : "Live"}
        </Pill>
        {developer && (
          <span className="text-xs font-normal text-muted-foreground">
            Amazon SES · {data.region}
          </span>
        )}
      </span>
      <span className="text-xs text-muted-foreground">
        {quota.remaining_today.toLocaleString()} of {quota.max_per_day.toLocaleString()} emails
        left today
        {developer && ` · ${quota.max_per_second}/second`}
      </span>
      {quota.sandbox && (
        <span className="text-xs text-attention-soft-foreground">
          In test mode, emails only reach addresses that have been verified.
          {developer && " Request production access in the AWS console before sending to a real list."}
        </span>
      )}
    </div>
  );
}

function DomainCard({
  entry,
  onChanged,
}: {
  entry: SendingDomainDetail;
  onChanged: () => void;
}) {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id;
  const [busy, setBusy] = useState(false);
  const [local, setLocal] = useState(entry.from_address?.split("@")[0] ?? "hello");
  const [name, setName] = useState(entry.from_name ?? "");

  async function act(fn: () => Promise<unknown>) {
    if (!workspaceId) return;
    setBusy(true);
    try {
      await fn();
      onChanged();
    } finally {
      setBusy(false);
    }
  }

  const tone = { verified: "positive", pending: "attention", failed: "critical" } as const;
  const label = {
    verified: "Authenticated",
    pending: "Waiting on DNS",
    failed: "Could not be verified",
  } as const;
  const outstanding = entry.records.filter((r) => r.ok === false).length;

  return (
    <section aria-label={entry.domain} className="panel overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-border bg-surface-sunken px-4 py-3">
        <h3 className="text-[0.8125rem] font-semibold">{entry.domain}</h3>
        <Pill tone={tone[entry.status]}>{label[entry.status]}</Pill>
        {entry.status !== "verified" && outstanding > 0 && (
          <span className="text-xs text-muted-foreground">
            {outstanding} of {entry.records.length} records still wrong
          </span>
        )}
        {entry.last_checked_at && (
          <span className="text-xs text-muted-foreground">
            checked {new Date(entry.last_checked_at).toLocaleTimeString()}
          </span>
        )}
        <span className="ml-auto flex gap-2">
          <Button
            variant="quiet"
            onClick={() => void act(() => checkSendingDomain(workspaceId!, entry.id))}
            disabled={busy}
          >
            <RefreshCw className="mr-2 size-4" aria-hidden />
            {busy ? "Checking…" : "Check now"}
          </Button>
          <Button
            variant="quiet"
            onClick={() => void act(() => removeSendingDomain(workspaceId!, entry.id))}
            disabled={busy}
          >
            <Trash2 className="size-4" aria-hidden />
          </Button>
        </span>
      </div>

      {entry.note && (
        <p className="border-b border-border px-4 py-2.5 text-[0.8125rem] text-subtle-foreground">
          {entry.note}
        </p>
      )}

      <div className="px-4 py-3">
        {entry.records.length === 0 ? (
          /* A domain that has never been checked has no records to show yet.
             Rendering the heading over an empty list reads as a bug rather
             than as a step not taken. */
          <p className="text-[0.8125rem] text-muted-foreground">
            The DNS records for this domain have not been fetched yet. Press
            <span className="font-medium"> Check now</span> to load them and see
            which are already in place.
          </p>
        ) : (
          <>
            <p className="text-xs font-medium text-muted-foreground">
              {/* Telling somebody to add records that are already there is the
                  screen not having read its own results. */}
              {entry.status === "verified"
                ? "All five records are in place. Leave them there — removing one stops your mail."
                : "Add these to your DNS, then press Check now"}
            </p>
            <ul className="mt-2 flex flex-col gap-2">
              {entry.records.map((record) => (
                <RecordRow key={`${record.kind}-${record.name}`} record={record} />
              ))}
            </ul>
          </>
        )}
      </div>

      {entry.status === "verified" && (
        <div className="border-t border-border px-4 py-3">
          <p className="text-xs font-medium text-muted-foreground">Campaigns send from</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            <input
              aria-label="Sender name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Your brand"
              className="h-9 w-40 rounded-lg border border-input bg-card px-2.5 text-[0.8125rem] outline-none focus:border-ring focus:ring-2 focus:ring-ring/25"
            />
            <span className="flex items-center">
              <input
                aria-label="Sender address"
                value={local}
                onChange={(event) => setLocal(event.target.value)}
                className="h-9 w-28 rounded-l-lg border border-input bg-card px-2.5 text-right text-[0.8125rem] outline-none focus:border-ring focus:ring-2 focus:ring-ring/25"
              />
              {/* The domain is not editable: it is the authenticated one, and
                  retyping it is only an opportunity for a typo that sends from
                  a domain nothing has signed. */}
              <span className="flex h-9 items-center rounded-r-lg border border-l-0 border-input bg-muted px-2.5 text-[0.8125rem] text-muted-foreground">
                @{entry.domain}
              </span>
            </span>
            <Button
              variant="quiet"
              onClick={() => void act(() => setSender(workspaceId!, entry.id, local, name))}
              disabled={busy || !local.trim()}
            >
              Save
            </Button>
            <span className="text-xs text-muted-foreground">Currently {entry.sender}</span>
          </div>
        </div>
      )}
    </section>
  );
}

/** One DNS record, with a copy button on the two fields people mistype.
 *
 *  `replaces` matters more than it looks: an SPF record that already exists
 *  has to be *edited*, and a merchant who adds a second one has made their
 *  authentication worse rather than incomplete. The row says which it is.
 */
function RecordRow({ record }: { record: DnsFinding }) {
  const [copied, setCopied] = useState<string | null>(null);

  function copy(text: string, which: string) {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(which);
      setTimeout(() => setCopied(null), 1500);
    });
  }

  const state =
    record.ok === true ? "ok" : record.ok === false ? "bad" : "unknown";

  return (
    <li className="rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        {state === "ok" && (
          <CheckCircle2 className="size-4 shrink-0 text-positive" aria-hidden />
        )}
        {state === "bad" && (
          <AlertTriangle className="size-4 shrink-0 text-attention" aria-hidden />
        )}
        <Pill tone="neutral">{record.kind}</Pill>
        {record.replaces && <Pill tone="attention">edit the existing one</Pill>}
        {record.must_not_be_proxied && <Pill tone="neutral">DNS only</Pill>}
      </div>

      <dl className="mt-2 grid gap-1 text-xs sm:grid-cols-[4rem_1fr_auto]">
        <dt className="text-muted-foreground">Name</dt>
        <dd className="truncate font-mono text-subtle-foreground">{record.name}</dd>
        <dd className="sm:row-start-1 sm:col-start-3">
          <button
            type="button"
            onClick={() => copy(record.name, "name")}
            className="cursor-pointer text-muted-foreground hover:text-foreground"
            aria-label="Copy name"
          >
            <Copy className="size-3.5" aria-hidden />
          </button>
        </dd>

        <dt className="text-muted-foreground">Value</dt>
        <dd className="truncate font-mono text-subtle-foreground">{record.value}</dd>
        <dd>
          <button
            type="button"
            onClick={() => copy(record.value, "value")}
            className="cursor-pointer text-muted-foreground hover:text-foreground"
            aria-label="Copy value"
          >
            <Copy className="size-3.5" aria-hidden />
          </button>
        </dd>
      </dl>

      {copied && <p className="mt-1 text-xs text-positive">Copied the {copied}.</p>}
      <p className="mt-1.5 text-xs text-muted-foreground">{record.purpose}</p>
      {record.problem && (
        <p className="mt-1 text-xs text-attention-soft-foreground">{record.problem}</p>
      )}
    </li>
  );
}
