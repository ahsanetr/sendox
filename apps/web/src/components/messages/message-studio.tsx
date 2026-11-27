"use client";

import { AlertTriangle, FileSearch, Mail, Sparkles } from "lucide-react";
import { useState } from "react";

import {
  type MessageDetail,
  type MessageList,
  type PromptRecord,
  getMessage,
  getMessagePrompt,
  getMessages,
  writeMessage,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";
import { Button, EmptyState, Pill } from "@/components/app/primitives";

/** Write a draft, read it as an inbox would show it, and see the prompt behind it.
 *
 *  The approved design's review screen is three columns — a queue, a preview,
 *  and a rail of quality checks — and this follows it with one substitution.
 *  Where the design shows a quality score and an approve button, this shows the
 *  checks we can actually make and no approve button at all: scoring is the
 *  validation layer (M12) and approving leads to a send pipeline (M16) that
 *  does not exist. A button that cannot do its job is worse than its absence.
 *
 *  The prompt panel is the part that is not in the design, and it is the M8
 *  exit criterion: every generation has a stored, inspectable prompt. It is
 *  reachable from the draft it explains, because a log nobody can find from the
 *  thing that confused them is a log nobody reads.
 */
export function MessageStudio() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id;

  // Through the shared hook rather than a hand-rolled effect: an inline
  // fetcher driving an effect directly is what once had this app re-fetching
  // five times a second forever. See lib/use-polled-resource.ts.
  const { data: list, refresh } = usePolledResource<MessageList | null>(
    () => (workspaceId ? getMessages(workspaceId) : Promise.resolve(null)),
    undefined,
    [workspaceId],
  );

  const [selected, setSelected] = useState<MessageDetail | null>(null);
  const [prompt, setPrompt] = useState<PromptRecord | null>(null);
  const [showPrompt, setShowPrompt] = useState(false);
  const [goal, setGoal] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [subjectIndex, setSubjectIndex] = useState(0);

  async function open(messageId: string) {
    if (!workspaceId) return;
    setShowPrompt(false);
    setPrompt(null);
    setSubjectIndex(0);
    setSelected(await getMessage(workspaceId, messageId));
  }

  async function write() {
    if (!workspaceId || goal.trim().length < 3) return;
    setBusy(true);
    setError(null);
    try {
      const draft = await writeMessage(workspaceId, goal.trim());
      setSelected(draft);
      setSubjectIndex(0);
      setGoal("");
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function openPrompt() {
    if (!workspaceId || !selected) return;
    setShowPrompt(true);
    if (!prompt) setPrompt(await getMessagePrompt(workspaceId, selected.id));
  }

  if (!activeWorkspace) {
    return (
      <EmptyState
        icon={Mail}
        headline="Select a workspace"
        body="Messages belong to one brand. Choose a workspace from the switcher."
      />
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-5">
        <label htmlFor="message-goal" className="mb-1.5 block font-medium">
          What should this email do?
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            id="message-goal"
            value={goal}
            onChange={(event) => setGoal(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void write();
            }}
            disabled={busy || list?.ready === false}
            placeholder="The first cold snap has arrived — write to people who have never bought from us"
            className="h-10 min-w-64 flex-1 rounded-lg border border-input bg-card px-3 outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50"
          />
          <Button onClick={() => void write()} disabled={busy || goal.trim().length < 3}>
            {busy ? "Writing…" : "Write a draft"}
          </Button>
        </div>
        <p className="mt-1.5 text-xs text-muted-foreground">
          The agent reads your brand answers, what it learned from your storefront and
          your catalogue, then writes. It takes about fifteen seconds.
        </p>
        {list?.ready === false && (
          <p className="mt-3 rounded-lg bg-attention-soft px-3 py-2 text-[0.8125rem] text-attention-soft-foreground">
            No Anthropic API key is configured, so nothing can be written yet.
          </p>
        )}
        {error && (
          <p className="mt-3 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] text-destructive-soft-foreground">
            {error}
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-start gap-4">
        <section
          aria-label="Drafts"
          className="panel min-w-0 flex-[1_1_15rem] overflow-hidden"
          style={{ maxWidth: "20rem" }}
        >
          <h3 className="border-b border-border bg-surface-sunken px-4 py-3 text-xs font-medium text-muted-foreground">
            Drafts
          </h3>
          {(list?.messages.length ?? 0) === 0 ? (
            <p className="px-4 py-6 text-[0.8125rem] text-muted-foreground">
              Nothing written yet.
            </p>
          ) : (
            <ul className="divide-y divide-muted">
              {list?.messages.map((message) => (
                <li key={message.id}>
                  <button
                    type="button"
                    aria-pressed={selected?.id === message.id}
                    onClick={() => void open(message.id)}
                    className={`flex w-full cursor-pointer flex-col gap-1 px-4 py-3 text-left transition-colors duration-200 ${
                      selected?.id === message.id ? "bg-primary-soft" : "hover:bg-surface-sunken"
                    }`}
                  >
                    <span className="flex items-center gap-2">
                      <Pill tone="neutral">{message.channel}</Pill>
                      <Pill tone={message.warnings.length ? "attention" : "accent"}>
                        {message.status}
                      </Pill>
                    </span>
                    <span className="truncate text-[0.8125rem] font-semibold">
                      {message.subject ?? "(no subject)"}
                    </span>
                    <span className="truncate text-xs text-muted-foreground">
                      {message.goal}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {selected ? (
          <>
            <Preview message={selected} subjectIndex={subjectIndex} />
            <Rail
              message={selected}
              subjectIndex={subjectIndex}
              onPickSubject={setSubjectIndex}
              onOpenPrompt={() => void openPrompt()}
            />
          </>
        ) : (
          <div className="min-w-0 flex-[999_1_28rem]">
            <EmptyState
              icon={Sparkles}
              headline="Nothing selected"
              body="Write a draft above, or pick one from the list to read it as an inbox would show it."
            />
          </div>
        )}
      </div>

      {showPrompt && prompt && <PromptPanel record={prompt} onClose={() => setShowPrompt(false)} />}
    </div>
  );
}

/** The draft as an inbox shows it: sender, subject, preheader, then the body. */
function Preview({ message, subjectIndex }: { message: MessageDetail; subjectIndex: number }) {
  const { activeWorkspace } = useSession();
  const parts: [keyof MessageDetail["body_preview"], string][] = [
    ["hook", message.body_preview.hook],
    ["value", message.body_preview.value],
    ["proof", message.body_preview.proof],
    ["close", message.body_preview.close],
  ];

  return (
    <section aria-label="Preview" className="panel min-w-0 flex-[999_1_26rem] overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-surface-sunken px-4 py-2.5">
        <Pill tone="accent">
          <Sparkles className="mr-1 size-3" aria-hidden />
          AI-generated
        </Pill>
        <span className="text-xs text-muted-foreground">
          Tokens shown as a reader with no name on file would see them
        </span>
      </div>

      <div className="px-5 py-4">
        <p className="text-xs text-muted-foreground">
          {activeWorkspace?.name ?? "Your brand"} &lt;hello@your-domain&gt;
        </p>
        <p className="mt-1 text-base font-semibold">
          {message.subject_previews[subjectIndex] ?? message.subject_previews[0]}
        </p>
        <p className="mt-0.5 text-[0.8125rem] text-muted-foreground">
          {message.preheader_preview}
        </p>
      </div>

      <div className="border-t border-border px-5 py-5">
        {parts.map(([name, text]) =>
          text ? (
            <p key={name} className="mb-3.5 leading-relaxed last:mb-0">
              {text}
            </p>
          ) : null,
        )}
        {message.cta.label && (
          <span className="mt-2 inline-flex h-10 items-center rounded-lg bg-primary px-4 font-semibold text-primary-foreground">
            {message.cta.label}
          </span>
        )}
        {message.cta.url && (
          <p className="mt-2 truncate text-xs text-muted-foreground">{message.cta.url}</p>
        )}
      </div>
    </section>
  );
}

/** Subject variants, what the agent flagged, and where its facts came from. */
function Rail({
  message,
  subjectIndex,
  onPickSubject,
  onOpenPrompt,
}: {
  message: MessageDetail;
  subjectIndex: number;
  onPickSubject: (index: number) => void;
  onOpenPrompt: () => void;
}) {
  return (
    <aside
      aria-label="Checks and sources"
      className="flex min-w-0 flex-[1_1_18rem] flex-col gap-4"
      style={{ maxWidth: "24rem" }}
    >
      <fieldset className="panel p-4">
        <legend className="px-1 text-[0.8125rem] font-semibold">
          Subject lines · {message.subject_variants.length}
        </legend>
        <div className="mt-2 flex flex-col gap-1.5">
          {message.subject_previews.map((subject, index) => (
            <label
              key={subject}
              className={`flex cursor-pointer gap-2.5 rounded-lg border p-2.5 transition-colors ${
                index === subjectIndex
                  ? "border-primary bg-primary-soft"
                  : "border-border hover:bg-surface-sunken"
              }`}
            >
              <input
                type="radio"
                name="subject"
                checked={index === subjectIndex}
                onChange={() => onPickSubject(index)}
                className="mt-0.5 accent-[var(--primary)]"
              />
              <span className="text-[0.8125rem] leading-snug">{subject}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="panel p-4">
        <h3 className="text-[0.8125rem] font-semibold">Checks</h3>
        {message.warnings.length === 0 ? (
          <p className="mt-2 text-[0.8125rem] text-muted-foreground">
            Nothing flagged. Fact-checking against Shopify, spam scoring and the
            approval queue arrive with module 12 — until then nothing can be sent.
          </p>
        ) : (
          <ul className="mt-2 flex flex-col gap-2">
            {message.warnings.map((warning) => (
              <li key={warning} className="flex gap-2 text-[0.8125rem]">
                <AlertTriangle
                  className="mt-0.5 size-4 shrink-0 text-attention"
                  aria-hidden
                />
                <span className="leading-snug text-subtle-foreground">{warning}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="panel p-4">
        <h3 className="text-[0.8125rem] font-semibold">Why this message</h3>
        {message.notes && (
          <p className="mt-2 text-[0.8125rem] leading-relaxed text-subtle-foreground">
            {message.notes}
          </p>
        )}
        {message.sources.length > 0 && (
          <>
            <p className="mt-3 text-xs font-medium text-muted-foreground">
              Facts taken from
            </p>
            <ul className="mt-1 flex flex-col gap-1">
              {message.sources.map((source) => (
                <li key={source} className="truncate text-xs text-subtle-foreground">
                  {source}
                </li>
              ))}
            </ul>
          </>
        )}
        {message.tokens_used.length > 0 && (
          <p className="mt-3 text-xs text-muted-foreground">
            Personalised with {message.tokens_used.join(", ")}
          </p>
        )}
        <div className="mt-4">
          <Button variant="quiet" onClick={onOpenPrompt}>
            <FileSearch className="mr-2 size-4" aria-hidden />
            See the exact prompt
          </Button>
        </div>
      </div>
    </aside>
  );
}

/** What the model was given, in full. The M8 exit criterion made visible. */
function PromptPanel({ record, onClose }: { record: PromptRecord; onClose: () => void }) {
  const { retrieval } = record;
  return (
    <section aria-label="The prompt" className="panel overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-border bg-surface-sunken px-4 py-3">
        <h3 className="text-[0.8125rem] font-semibold">
          Prompt · {record.template.id} v{record.template.version}
        </h3>
        <span className="text-xs text-muted-foreground">
          {record.tokens.input.toLocaleString()} in / {record.tokens.output.toLocaleString()} out
          {" · "}
          estimated {record.tokens.estimated.toLocaleString()} of a{" "}
          {(record.tokens.budget ?? 0).toLocaleString()} budget
          {" · "}
          {(record.latency_ms / 1000).toFixed(1)}s
          {record.attempts > 1 && ` · ${record.attempts} attempts`}
        </span>
        <span className="ml-auto">
          <Button variant="quiet" onClick={onClose}>
            Close
          </Button>
        </span>
      </div>

      <div className="grid gap-4 p-4 lg:grid-cols-[18rem_1fr]">
        <div className="flex flex-col gap-3">
          <div>
            <p className="text-xs font-medium text-muted-foreground">Retrieved</p>
            <p className="mt-1 text-[0.8125rem]">
              {retrieval.kept} of {retrieval.considered} chunks cleared the{" "}
              {retrieval.threshold} similarity floor
              {retrieval.below_threshold > 0 && `, ${retrieval.below_threshold} did not`}
              {retrieval.duplicate_sources > 0 &&
                `, ${retrieval.duplicate_sources} dropped as duplicate sources`}
              .
            </p>
          </div>
          <ul className="flex flex-col gap-1.5">
            {retrieval.chunks.map((chunk) => (
              <li key={chunk.id} className="flex items-baseline gap-2 text-xs">
                <span className="tabular font-semibold text-primary-strong">
                  {chunk.similarity.toFixed(2)}
                </span>
                <span className="truncate text-subtle-foreground">{chunk.source}</span>
              </li>
            ))}
          </ul>
          {record.trimmed.length > 0 && (
            <div>
              <p className="text-xs font-medium text-attention-soft-foreground">
                Trimmed to fit the budget
              </p>
              <ul className="mt-1 flex flex-col gap-1">
                {record.trimmed.map((chunk) => (
                  <li key={chunk.id} className="truncate text-xs text-muted-foreground">
                    {chunk.similarity.toFixed(2)} · {chunk.source}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-xs text-muted-foreground">
            The query was: “{retrieval.query}”
          </p>
        </div>

        <div className="min-w-0 flex flex-col gap-3">
          <Block label="System" text={record.system} />
          <Block label="Prompt" text={record.prompt} />
          <Block label="Reply" text={record.response} />
        </div>
      </div>
    </section>
  );
}

function Block({ label, text }: { label: string; text: string }) {
  return (
    <div className="min-w-0">
      <p className="mb-1 text-xs font-medium text-muted-foreground">
        {label} · {text.length.toLocaleString()} characters
      </p>
      <pre className="max-h-72 overflow-auto rounded-lg bg-surface-sunken p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap text-subtle-foreground">
        {text}
      </pre>
    </div>
  );
}
