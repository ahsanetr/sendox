"use client";

import { AlertTriangle, BookOpen, Check, RefreshCw, Upload, X } from "lucide-react";
import { useCallback, useRef, useState } from "react";

import {
  approveLibraryImport,
  getLibraryImport,
  getLibraryOverview,
  getLibraryQueue,
  libraryShotUrl,
  patchLibraryImport,
  rejectLibraryImport,
  retryLibraryImport,
  uploadLibraryFiles,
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
  const [sending, setSending] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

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

  const send = useCallback(
    async (files: File[]) => {
      if (!files.length) return;
      setSending(true);
      setError(null);
      try {
        const answer = await uploadLibraryFiles(files, note);
        if (answer.refused.length) {
          setError(
            `${answer.refused.length} file(s) refused: ${answer.refused
              .map((one) => one.why)
              .join("; ")}`,
          );
        }
        refresh();
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "the upload failed");
      } finally {
        setSending(false);
      }
    },
    [note, refresh],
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
            {sending ? "Uploading…" : "Drag a batch here, or choose files"}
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
                <Pill tone={STATUS_TONE[item.status] ?? "neutral"}>{item.status}</Pill>
                <span className="text-sm font-medium">
                  {item.subject || item.source_brand || "(unread)"}
                </span>
                <span className="text-[0.8125rem] text-muted-foreground">{item.kind}</span>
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
