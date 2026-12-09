"use client";

import { AlertTriangle, BookOpen, Check, FileText, Image as ImageIcon, RefreshCw, Upload, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  approveLibraryImport,
  getLibraryImport,
  getLibraryLimits,
  getLibraryOverview,
  getLibraryQueue,
  libraryShotUrl,
  patchLibraryImport,
  rejectLibraryImport,
  retryLibraryImport,
  uploadLibraryFile,
  type LibraryImport,
  type LibraryImportLog,
} from "@/lib/api";
import { usePolledResource } from "@/lib/use-polled-resource";
import { PageHeader } from "@/components/app/page-header";
import { Button, EmptyState, Pill, Section } from "@/components/app/primitives";

/** The reference library importer.
 *
 *  Operator-only, and the API decides that: it answers 404 to anyone not on
 *  the configured allowlist, so this page asks and reports what it is told.
 *  A client-side check is a convenience for the person who passes it, never a
 *  control on the person who does not.
 *
 *  Nobody labels an email here. The model infers the type, the industry, the
 *  pattern and the principle; a reviewer looks at the original beside our
 *  render of what we understood, and fixes what is wrong.
 */

const ACCEPT = ".eml,.png,.jpg,.jpeg,.pdf";

// Three at a time. One at a time makes thirty-five files a long wait on a
// connection that is mostly idle; all at once was the first batch — a single
// 79MB request where one bad file fails every other.
const AT_ONCE = 3;

/** A size a person can read. */
function readableSize(bytes: number): string {
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

/** What is happening to one chosen file, from the moment it is chosen.
 *
 *  `uploading` lives here; everything after it is the server's, and the row
 *  keeps its place in the same list so a file does not jump between sections
 *  as it progresses.
 */
type Sending = {
  key: string;
  name: string;
  size: number;
  kind: string;
  progress: number;
  state: "waiting" | "uploading" | "uploaded" | "refused" | "cancelled";
  why?: string;
  cancel?: () => void;
};

// How often the queue is re-read while anything is still moving. Stops once
// nothing is: a review page left open overnight should not poll until morning.
const BUSY_MS = 4000;

const STATUS_TONE: Record<string, "neutral" | "accent" | "positive" | "critical" | "attention"> = {
  uploaded: "neutral",
  processing: "accent",
  ready: "attention",
  approved: "positive",
  rejected: "neutral",
  failed: "critical",
};

const FLAG_WORDS: Record<string, string> = {
  one_big_image: "one big image",
  no_spec: "no usable spec",
  does_not_render: "does not render",
  duplicate: "duplicate",
  brand_over_represented: "brand over-represented",
  industry_over_represented: "industry over-represented",
  image_missing: "images missing",
  picture_only: "from a picture",
  no_principle: "no principle",
  address_visible: "address visible",
};

const TYPES = [
  "sale",
  "launch",
  "newsletter",
  "collection",
  "gift-occasion",
  "early-access",
  "bundle-offer",
  "product-story",
  "browse-reminder",
  "cart-abandonment",
  "back-in-stock",
  "welcome",
  "post-purchase",
  "review-request",
  "transactional",
];

const INDUSTRIES = [
  "home-textiles",
  "home-fragrance",
  "home-decor",
  "beauty",
  "apparel",
  "activewear",
  "accessories",
  "jewellery",
  "food",
  "supplements",
  "outdoor",
  "electronics",
  "pets",
  "kids",
  "other",
];

export default function LibraryImporterPage() {
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [dragging, setDragging] = useState(false);
  const [queue, setQueue] = useState<Sending[]>([]);
  const [limits, setLimits] = useState<{ max_bytes: number; max_files: number } | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const sending = queue.some(
    (item) => item.state === "waiting" || item.state === "uploading",
  );

  // The ceiling, so a file can be refused before minutes are spent sending it.
  useEffect(() => {
    let alive = true;
    void getLibraryLimits()
      .then((found) => {
        if (alive) setLimits(found);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  // Closing the tab mid-upload loses whatever has not reached the server.
  // The browser decides the wording; all a page can do is ask.
  useEffect(() => {
    if (!sending) return undefined;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [sending]);

  const { data, error: denied, refresh } = usePolledResource(
    async () => {
      const [queue, overview] = await Promise.all([getLibraryQueue(), getLibraryOverview()]);
      return { ...queue, overview };
    },
    BUSY_MS,
    [],
  );

  const imports = data?.imports ?? [];
  const busy = imports.some(
    (item) => item.status === "uploaded" || item.status === "processing",
  );

  const update = useCallback((key: string, change: Partial<Sending>) => {
    setQueue((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );
  }, []);

  /** Take a batch: list it immediately, then send a few at a time.
   *
   *  Listed first so the page can show what it is about to do — thirty-five
   *  files is a minute of uploading, and a drop zone that says "Uploading…"
   *  for a minute is indistinguishable from one that has hung.
   */
  const send = useCallback(
    async (chosen: File[]) => {
      if (!chosen.length) return;
      setError(null);

      const ceiling = limits?.max_bytes ?? 25 * 1048576;
      const stamp = Date.now();
      const taken: Sending[] = chosen.map((file, index) => ({
        key: `${stamp}-${index}-${file.name}`,
        name: file.name,
        size: file.size,
        kind: (file.name.split(".").pop() ?? "").toLowerCase(),
        progress: 0,
        // Refused here rather than after the bytes have gone up the wire.
        state: file.size > ceiling ? "refused" : "waiting",
        why:
          file.size > ceiling
            ? `${readableSize(file.size)} is over the ${readableSize(ceiling)} limit`
            : undefined,
      }));
      setQueue((current) => [...current, ...taken]);

      const pending = taken.filter((item) => item.state === "waiting");
      const files = new Map(taken.map((item, index) => [item.key, chosen[index]]));

      let next = 0;
      const worker = async () => {
        while (next < pending.length) {
          const item = pending[next++];
          const file = files.get(item.key);
          if (!file) continue;
          const handle = uploadLibraryFile(file, note, (fraction) =>
            update(item.key, { progress: fraction }),
          );
          update(item.key, { state: "uploading", cancel: handle.cancel });
          try {
            const answer = await handle.done;
            const refused = answer.refused[0];
            update(item.key, {
              state: refused ? "refused" : "uploaded",
              why: refused?.why,
              progress: 1,
              cancel: undefined,
            });
          } catch (cause) {
            const message = cause instanceof Error ? cause.message : "the upload failed";
            update(item.key, {
              state: message === "cancelled" ? "cancelled" : "refused",
              why: message === "cancelled" ? undefined : message,
              cancel: undefined,
            });
          }
          refresh();
        }
      };

      await Promise.all(Array.from({ length: AT_ONCE }, worker));
      refresh();
    },
    [limits, note, refresh, update],
  );

  if (denied) {
    return (
      <EmptyState
        icon={BookOpen}
        headline="Not available"
        body="This installation does not list you as an operator."
      />
    );
  }

  const waiting = imports.filter((item) => item.status === "ready");
  const settled = imports.filter((item) => item.status !== "ready");

  return (
    <>
      <PageHeader
        title="Reference library"
        description="Upload emails brands sent. The model reads each one, writes it as a specification we can build, and tags it; you check and approve."
        action={
          <a
            href="/admin"
            className="inline-flex h-10 shrink-0 items-center justify-center rounded-lg border border-input bg-card px-4 font-medium text-foreground transition-colors duration-200 hover:bg-surface-sunken"
          >
            See the library
          </a>
        }
      />

      <Section
        title="Add emails"
        description="Drop .eml, .png, .jpg or .pdf files. Nothing else is needed — the only optional field is a note about where they came from."
      >
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            void send(Array.from(event.dataTransfer.files));
          }}
          className={`flex flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors ${
            dragging ? "border-primary bg-primary-soft" : "border-input bg-surface-sunken"
          }`}
        >
          <Upload aria-hidden className="h-6 w-6 text-muted-foreground" />
          <p className="text-sm font-medium">
            {sending
              ? `${queue.filter((one) => one.state === "uploaded").length} of ${queue.length} uploaded`
              : "Drag a batch here, or choose files"}
          </p>
          <p className="max-w-prose text-[0.8125rem] text-muted-foreground">
            Tracking pixels are removed before anything is fetched, links are never
            followed, and addresses are stripped from the body and the URLs. Filenames are
            not stored.
          </p>
          <input
            ref={picker}
            type="file"
            multiple
            accept={ACCEPT}
            className="hidden"
            onChange={(event) => {
              void send(Array.from(event.target.files ?? []));
              event.target.value = "";
            }}
          />
          <div className="flex flex-wrap items-center justify-center gap-2">
            <Button onClick={() => picker.current?.click()} disabled={sending}>
              Choose files
            </Button>
            <input
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Source note (optional)"
              className="h-10 w-64 rounded-lg border border-input bg-card px-3 text-sm"
            />
          </div>
        </div>
        {error && (
          <p className="mt-3 text-[0.8125rem] text-destructive-soft-foreground">{error}</p>
        )}

        {queue.length > 0 && (
          <div className="mt-4 flex flex-col gap-1.5">
            {queue.map((item) => (
              <SendingRow key={item.key} item={item} />
            ))}
            {!sending && (
              <button
                type="button"
                onClick={() => setQueue([])}
                className="mt-1 self-start text-[0.8125rem] text-muted-foreground underline"
              >
                Clear this list
              </button>
            )}
          </div>
        )}
      </Section>

      {data?.overview && (
        <Section
          title="What the library holds"
          description={`${data.overview.total} references, ${data.overview.with_spec} of them with a buildable specification. The zeroes are the point — a type with none cannot be blended within its own type.`}
        >
          <div className="grid gap-4 md:grid-cols-2">
            <Counts title="By email type" counts={data.overview.email_type} />
            <Counts title="By industry" counts={data.overview.industry} />
          </div>
        </Section>
      )}

      <Section
        title="Waiting for you"
        description={
          busy
            ? "Some files are still being read; this refreshes itself."
            : "Each card shows the email as it was sent, beside our render of what we understood from it."
        }
        tone="attention"
        action={
          <Button variant="quiet" onClick={refresh}>
            Refresh
          </Button>
        }
      >
        {waiting.length === 0 ? (
          <EmptyState
            icon={BookOpen}
            headline={busy ? "Still reading" : "Nothing waiting"}
            body={
              busy
                ? "The worker is cleaning, deriving and rendering each file."
                : "Approved and rejected imports are listed below."
            }
          />
        ) : (
          <div className="flex flex-col gap-4">
            {waiting.map((item) => (
              <ReviewCard key={item.id} item={item} onChanged={refresh} onError={setError} />
            ))}
          </div>
        )}
      </Section>

      {settled.length > 0 && (
        <Section title="Everything else" tone="neutral">
          <div className="flex flex-col gap-2">
            {settled.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-4 py-3"
              >
                {/* Until the model has read it, a row is told apart by what
                    the file is: a thumbnail, its kind, its size and when it
                    arrived. Thirty-five rows reading "image · (unread)" are
                    thirty-five identical rows. */}
                {item.thumb ? (
                  /* eslint-disable-next-line @next/next/no-img-element --
                     served by the API behind the operator check. */
                  <img
                    src={libraryShotUrl(item.thumb)}
                    alt=""
                    className="h-12 w-12 shrink-0 rounded border border-border object-cover object-top"
                  />
                ) : (
                  <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded border border-border bg-surface-sunken">
                    {item.kind === "eml" ? (
                      <FileText aria-hidden className="h-4 w-4 text-muted-foreground" />
                    ) : (
                      <ImageIcon aria-hidden className="h-4 w-4 text-muted-foreground" />
                    )}
                  </span>
                )}
                <Pill tone={STATUS_TONE[item.status] ?? "neutral"}>{item.status}</Pill>
                <span className="text-sm font-medium">
                  {item.subject || item.source_brand || "not read yet"}
                </span>
                <span className="text-[0.8125rem] text-muted-foreground">
                  {item.kind}
                  {item.size_bytes ? ` · ${readableSize(item.size_bytes)}` : ""}
                  {" · "}
                  {new Date(item.at).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
                {item.approved_slug && (
                  <span className="text-[0.8125rem] text-muted-foreground">
                    {item.approved_slug}
                  </span>
                )}
                {item.failure && (
                  <span className="text-[0.8125rem] text-destructive-soft-foreground">
                    {item.failure}
                  </span>
                )}
                {item.status === "failed" && (
                  <span className="ml-auto">
                    <Button
                      variant="quiet"
                      onClick={() => {
                        void retryLibraryImport(item.id).then(refresh).catch(() => {
                          setError("could not queue it again");
                        });
                      }}
                    >
                      <RefreshCw aria-hidden className="mr-1.5 h-3.5 w-3.5" />
                      Try again
                    </Button>
                  </span>
                )}
              </div>
            ))}
          </div>
        </Section>
      )}
    </>
  );
}

function SendingRow({ item }: { item: Sending }) {
  const tone =
    item.state === "refused"
      ? "border-destructive-soft"
      : item.state === "cancelled"
        ? "border-border"
        : "border-border";
  return (
    <div className={`flex flex-wrap items-center gap-3 rounded-lg border ${tone} bg-card px-3 py-2`}>
      {item.kind === "eml" ? (
        <FileText aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
      ) : (
        <ImageIcon aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
      )}
      {/* The name is shown while it is on this machine and never sent: the
          API takes only the suffix, because an export is named after the
          account it came from. */}
      <span className="min-w-0 flex-1 truncate text-[0.8125rem]">{item.name}</span>
      <span className="shrink-0 text-[0.75rem] tabular-nums text-muted-foreground">
        {readableSize(item.size)}
      </span>
      {item.state === "uploading" && (
        <span className="h-1.5 w-28 shrink-0 overflow-hidden rounded-full bg-muted">
          <span
            className="block h-full rounded-full bg-primary transition-[width] duration-150"
            style={{ width: `${Math.round(item.progress * 100)}%` }}
          />
        </span>
      )}
      <span className="shrink-0 text-[0.75rem] font-semibold">
        {item.state === "uploading"
          ? `${Math.round(item.progress * 100)}%`
          : item.state === "waiting"
            ? "queued"
            : item.state}
      </span>
      {item.why && (
        <span className="w-full text-[0.75rem] text-destructive-soft-foreground">{item.why}</span>
      )}
      {item.cancel && (
        <button
          type="button"
          onClick={item.cancel}
          className="shrink-0 text-[0.75rem] text-muted-foreground underline"
        >
          Cancel
        </button>
      )}
    </div>
  );
}


function Counts({ title, counts }: { title: string; counts: Record<string, number> }) {
  const entries = Object.entries(counts);
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      <div className="flex flex-wrap gap-1.5">
        {entries.map(([name, count]) => (
          <span
            key={name}
            className={`inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[0.6875rem] font-semibold ${
              count === 0 ? "bg-destructive-soft text-destructive-soft-foreground" : "bg-muted text-subtle-foreground"
            }`}
          >
            {name}
            <span className="tabular-nums">{count}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

function ReviewCard({
  item,
  onChanged,
  onError,
}: {
  item: LibraryImport;
  onChanged: () => void;
  onError: (message: string) => void;
}) {
  const [draft, setDraft] = useState({
    email_type: item.email_type,
    industry: item.industry,
    layout_pattern: item.layout_pattern,
    why_it_works: item.why_it_works,
    source_brand: item.source_brand,
  });
  const [logs, setLogs] = useState<LibraryImportLog[] | null>(null);
  const [working, setWorking] = useState(false);

  const act = async (what: "save" | "approve" | "reject") => {
    setWorking(true);
    try {
      if (what === "reject") await rejectLibraryImport(item.id);
      else {
        await patchLibraryImport(item.id, draft);
        if (what === "approve") await approveLibraryImport(item.id);
      }
      onChanged();
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : "that did not work");
    } finally {
      setWorking(false);
    }
  };

  return (
    <article className="rounded-xl border border-border bg-card p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">
          {item.source_brand || "(brand unread)"}
        </span>
        <span className="text-[0.8125rem] text-muted-foreground">{item.subject}</span>
        <Pill tone="neutral">{item.kind}</Pill>
        {item.animated && <Pill tone="teal">animated</Pill>}
        {item.compare_verdict && (
          <Pill tone={item.compare_verdict === "same" ? "positive" : "attention"}>
            render {item.compare_verdict}
          </Pill>
        )}
        {item.paired_with && <Pill tone="accent">paired</Pill>}
        <span className="ml-auto text-[0.8125rem] text-muted-foreground tabular-nums">
          {item.sections} bands
        </span>
      </div>

      {item.flags.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1.5">
          {item.flags.map((flag) => (
            <span
              key={flag.code}
              title={flag.detail}
              className="inline-flex items-center gap-1 rounded-md bg-attention-soft px-2 py-0.5 text-[0.6875rem] font-semibold text-attention-soft-foreground"
            >
              <AlertTriangle aria-hidden className="h-3 w-3" />
              {FLAG_WORDS[flag.code] ?? flag.code}
            </span>
          ))}
        </div>
      )}

      <div className="grid gap-3 md:grid-cols-2">
        <Figure label="As it was sent" src={item.shot_wide} />
        <Figure label="Our render of the derived spec" src={item.shot_ours} />
      </div>

      {item.compare_note && (
        <p className="mt-3 text-[0.8125rem] leading-relaxed text-muted-foreground">
          {item.compare_note}
        </p>
      )}

      <div className="mt-4 grid gap-3 md:grid-cols-3">
        <Choice
          label="Email type"
          value={draft.email_type}
          options={TYPES}
          onChange={(value) => setDraft({ ...draft, email_type: value })}
        />
        <Choice
          label="Industry"
          value={draft.industry}
          options={INDUSTRIES}
          onChange={(value) => setDraft({ ...draft, industry: value })}
        />
        <label className="flex flex-col gap-1 text-[0.8125rem]">
          <span className="font-medium">Brand</span>
          <input
            value={draft.source_brand}
            onChange={(event) => setDraft({ ...draft, source_brand: event.target.value })}
            className="h-9 rounded-lg border border-input bg-card px-2.5 text-sm"
          />
        </label>
      </div>

      <label className="mt-3 flex flex-col gap-1 text-[0.8125rem]">
        <span className="font-medium">
          Why it works — a principle, not a recipe
        </span>
        <textarea
          value={draft.why_it_works}
          onChange={(event) => setDraft({ ...draft, why_it_works: event.target.value })}
          rows={3}
          className="rounded-lg border border-input bg-card p-2.5 text-sm leading-relaxed"
        />
      </label>

      {item.structure.length > 0 && (
        <ol className="mt-3 list-inside list-decimal text-[0.8125rem] text-muted-foreground">
          {item.structure.map((line, index) => (
            <li key={index}>{line}</li>
          ))}
        </ol>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button onClick={() => void act("approve")} disabled={working}>
          <Check aria-hidden className="mr-1.5 h-4 w-4" />
          Approve
        </Button>
        <Button variant="quiet" onClick={() => void act("save")} disabled={working}>
          Save edits
        </Button>
        <Button variant="quiet" onClick={() => void act("reject")} disabled={working}>
          <X aria-hidden className="mr-1.5 h-4 w-4" />
          Reject
        </Button>
        <Button
          variant="quiet"
          onClick={() => {
            void getLibraryImport(item.id)
              .then((full) => setLogs(full.logs))
              .catch(() => onError("could not read the log"));
          }}
          disabled={working}
        >
          What the model was asked
        </Button>
      </div>

      {logs && (
        <div className="mt-3 flex flex-col gap-2">
          {logs.map((log, index) => (
            <details key={index} className="rounded-lg border border-border bg-surface-sunken p-3">
              <summary className="cursor-pointer text-[0.8125rem] font-medium">
                {log.stage} · {log.model} · {log.input_tokens}/{log.output_tokens} tokens ·{" "}
                {log.latency_ms}ms
                {log.error ? " · failed" : ""}
              </summary>
              {log.error && (
                <p className="mt-2 text-[0.75rem] text-destructive-soft-foreground">
                  {log.error}
                </p>
              )}
              <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-[0.6875rem] leading-relaxed text-muted-foreground">
                {log.system}
                {"\n\n---\n\n"}
                {log.prompt}
                {"\n\n=== reply ===\n\n"}
                {log.response}
              </pre>
            </details>
          ))}
        </div>
      )}
    </article>
  );
}

function Figure({ label, src }: { label: string; src: string | null }) {
  return (
    <figure className="flex flex-col gap-1.5">
      <figcaption className="text-[0.6875rem] font-semibold uppercase tracking-wide text-muted-foreground">
        {label}
      </figcaption>
      {src ? (
        /* eslint-disable-next-line @next/next/no-img-element --
           Served by the API behind the operator check, with credentials, so
           next/image cannot fetch or optimise it: these are photographs of
           somebody's mail rather than static assets. */
        <img
          src={libraryShotUrl(src)}
          alt={label}
          className="max-h-96 w-full rounded-lg border border-border object-contain object-top"
        />
      ) : (
        <div className="flex h-32 items-center justify-center rounded-lg border border-dashed border-input text-[0.8125rem] text-muted-foreground">
          none
        </div>
      )}
    </figure>
  );
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: string[];
  onChange: (value: string) => void;
}) {
  return (
    <label className="flex flex-col gap-1 text-[0.8125rem]">
      <span className="font-medium">{label}</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="h-9 rounded-lg border border-input bg-card px-2 text-sm"
      >
        <option value="">— not set —</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    </label>
  );
}
