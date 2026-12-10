"use client";

import {
  ArrowRight,
  BookOpen,
  Building2,
  Eye,
  type LucideIcon,
  Mail,
  MessageSquare,
  MousePointerClick,
  Plus,
  Send,
  Sparkles,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import {
  type MessageSummary,
  getBrandKit,
  getBrandPages,
  getBrandPictures,
  getBrandProfile,
  getImportedData,
  getMessages,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";
import { SandboxProgress } from "@/components/app/sandbox-progress";
import { Button, EmptyState, Pill, Section } from "@/components/app/primitives";
import { Reveal } from "@/components/app/reveal";
import {
  STEPS,
  SUGGESTIONS,
  ago,
  asRead,
  stateOf,
} from "@/components/messages/message-studio";

const HEADING = { fontFamily: "var(--font-poppins), var(--font-inter), sans-serif" };

export default function HomePage() {
  const { me, activeWorkspace } = useSession();

  if (!activeWorkspace) {
    return (
      <Section>
        <EmptyState
          icon={Building2}
          headline="Create a workspace to begin"
          body="A workspace holds one brand: its store, its contacts, and everything Sendox writes for it."
          action={
            <Link href="/settings">
              <Button>Create a workspace</Button>
            </Link>
          }
        />
      </Section>
    );
  }

  const first = me?.user.full_name?.trim().split(/\s+/)[0];

  return (
    <div className="flex flex-col gap-6 px-4 pt-7 pb-10 sm:px-8">
      <header className="flex flex-wrap items-center gap-4">
        <div className="min-w-0 flex flex-col gap-1">
          <h1 className="text-[1.8125rem] font-bold tracking-[-0.03em]">
            {greeting()}
            {first ? `, ${first}` : ""}
          </h1>
          <p className="leading-relaxed text-muted-foreground">
            Here is what your AI team did for {activeWorkspace.name}.
          </p>
        </div>
        <Link
          href="/messages"
          className="ml-auto flex h-10 items-center gap-2 rounded-full bg-primary px-5 font-semibold text-primary-foreground shadow-sm transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep"
        >
          <Plus className="size-4" aria-hidden strokeWidth={2.5} />
          New message
        </Link>
      </header>

      {/* The panel carries its own bottom margin for the pages that stack it
          above a section; here the column's gap already does that job. */}
      <div className="-mb-6">
        <SandboxProgress />
      </div>

      <Overview workspaceId={activeWorkspace.id} />
    </div>
  );
}

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function Overview({ workspaceId }: { workspaceId: string }) {
  const deps = [workspaceId];
  const { data: list } = usePolledResource(() => getMessages(workspaceId), undefined, deps);
  const { data: kit } = usePolledResource(() => getBrandKit(workspaceId), undefined, deps);
  const { data: pictures } = usePolledResource(
    () => getBrandPictures(workspaceId),
    undefined,
    deps,
  );
  const { data: pages } = usePolledResource(() => getBrandPages(workspaceId), undefined, deps);
  const { data: store } = usePolledResource(() => getImportedData(workspaceId), undefined, deps);
  const { data: brand } = usePolledResource(() => getBrandProfile(workspaceId), undefined, deps);

  const messages = list?.messages ?? [];
  const sends = messages.flatMap((message) => (message.send ? [message.send] : []));
  const delivered = sends.reduce((sum, send) => sum + send.sent, 0);
  // Weighted by how many each send reached, so one email to three people does
  // not count the same as one to three thousand.
  const rate = (pick: (send: (typeof sends)[number]) => number | null) => {
    const counted = sends.filter((send) => pick(send) !== null && send.sent > 0);
    const reached = counted.reduce((sum, send) => sum + send.sent, 0);
    if (reached === 0) return null;
    return counted.reduce((sum, send) => sum + (pick(send) ?? 0) * send.sent, 0) / reached;
  };
  const opens = rate((send) => send.open_rate);
  const clicks = rate((send) => send.click_rate);
  const percent = (value: number | null) =>
    value === null ? "—" : `${(value * 100).toFixed(1)}%`;

  return (
    <>
      <Reveal>
        <Composer ready={list?.ready !== false} />
      </Reveal>

      <Reveal delay={60}>
        <dl className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(13.5rem,1fr))]">
          <Stat
            icon={Send}
            tint="bg-teal-soft text-teal"
            label="Emails sent"
            value={delivered.toLocaleString()}
            hint={
              sends.length === 0
                ? "nothing sent yet"
                : `across ${sends.length} ${sends.length === 1 ? "send" : "sends"}`
            }
          />
          <Stat
            icon={Eye}
            tint="bg-positive-soft text-positive"
            label="Open rate"
            value={percent(opens)}
            hint="of the emails that were delivered"
          />
          <Stat
            icon={MousePointerClick}
            tint="bg-attention-soft text-attention"
            label="Click rate"
            value={percent(clicks)}
            hint="of the emails that were delivered"
          />
          <Stat
            icon={Users}
            tint="bg-primary-soft text-primary-soft-foreground"
            label="Subscribers"
            value={(list?.audience ?? 0).toLocaleString()}
            hint="people who agreed to email"
          />
        </dl>
      </Reveal>

      <Reveal delay={80} className="flex flex-wrap items-stretch gap-5">
        <Waiting messages={messages} loaded={list !== null} />
        <Activity messages={messages} pagesRead={pages?.counts.pages ?? 0} lastRead={newest(pages?.pages.map((page) => page.crawled_at) ?? [])} />
      </Reveal>

      <Reveal delay={80} className="flex flex-wrap items-stretch gap-5">
        <SentChart messages={messages} />

        <section className="panel flex min-w-0 flex-[1_1_19rem] flex-col gap-4 p-6">
          <div className="flex items-center gap-3">
            <h2 className="text-[1.0625rem] font-semibold">What the AI knows</h2>
            <span className="ml-auto">
              <Pill tone={pages && pages.counts.pages > 0 ? "positive" : "neutral"}>
                {pages && pages.counts.pages > 0 ? "up to date" : "not read yet"}
              </Pill>
            </span>
          </div>
          <p className="text-[0.8125rem] leading-relaxed text-pretty text-muted-foreground">
            Read from {kit?.kit.site_url ? host(kit.kit.site_url) : "your website"}
            {store && store.counts.products > 0 ? " and your store" : ""}. You can correct
            anything in Guidelines.
          </p>

          {kit && (
            <ul aria-label="Brand colours" className="flex flex-wrap gap-2">
              {swatches(kit.kit.colors).map((colour) => (
                <li
                  key={colour}
                  title={colour}
                  className="size-9 rounded-[0.625rem] border border-border"
                  style={{ background: colour }}
                />
              ))}
            </ul>
          )}

          <dl className="grid grid-cols-2 gap-2.5">
            {[
              ["products", store?.counts.products],
              ["pictures", pictures?.counts.usable],
              ["pages read", pages?.counts.pages],
              ["contacts", store?.counts.contacts],
            ].map(([label, value]) => (
              <div key={label} className="rounded-xl bg-surface-sunken px-3.5 py-3">
                <dd className="tabular text-[1.125rem] font-bold" style={HEADING}>
                  {typeof value === "number" ? value.toLocaleString() : "—"}
                </dd>
                <dt className="text-xs text-muted-foreground">{label}</dt>
              </div>
            ))}
          </dl>

          {brand?.tone && (
            <p className="flex flex-wrap items-center gap-2 text-[0.8125rem]">
              <span className="text-muted-foreground">Voice</span>
              <span className="rounded-full border border-border px-3 py-0.5 font-medium capitalize">
                {brand.tone}
              </span>
            </p>
          )}

          <Link
            href="/guidelines"
            className="mt-auto flex h-10 w-fit items-center gap-2 rounded-full border border-input bg-card px-5 font-medium transition-colors duration-200 hover:bg-surface-sunken"
          >
            <BookOpen className="size-4" aria-hidden />
            Open guidelines
          </Link>
        </section>
      </Reveal>
    </>
  );
}

/** The brief, started from Home. Writing happens on Messages, where the draft
 *  will live, so this hands the line over rather than doing the work twice. */
function Composer({ ready }: { ready: boolean }) {
  const router = useRouter();
  const [goal, setGoal] = useState("");
  const go = (text: string) => {
    if (text.trim().length < 3) return;
    router.push(`/messages?goal=${encodeURIComponent(text.trim())}`);
  };

  return (
    <section
      aria-label="Write a new message"
      className="rounded-3xl border border-primary/25 p-6 sm:p-8"
      style={{
        background:
          "linear-gradient(110deg, var(--primary-soft) 0%, var(--primary-wash) 55%, var(--accent) 100%)",
      }}
    >
      <div className="flex flex-wrap items-start gap-8">
        <div className="min-w-0 flex-[999_1_26rem]">
          <p className="flex items-center gap-2 text-xs font-semibold text-primary-soft-foreground">
            <span
              aria-hidden
              className={`size-1.5 rounded-full ${ready ? "bg-primary-deep" : "bg-attention"}`}
            />
            {ready
              ? `${STEPS.length} AI agents ready`
              : "The AI writer is not set up on this server yet"}
          </p>
          <h2 className="mt-4 text-[1.75rem] leading-tight font-bold tracking-[-0.025em] text-balance">
            What should we send next?
          </h2>
          <p className="mt-2 max-w-[44rem] leading-relaxed text-pretty text-subtle-foreground">
            Describe it in one line. Sendox reads your brand, writes the copy, designs the email
            and checks every fact before you see it.
          </p>

          <form
            onSubmit={(event) => {
              event.preventDefault();
              go(goal);
            }}
            className="mt-5 flex items-center gap-2 rounded-full bg-card py-1.5 pr-1.5 pl-5 shadow-sm ring-1 ring-border focus-within:ring-2 focus-within:ring-ring/60"
          >
            <Sparkles className="size-4 shrink-0 text-primary-deep" aria-hidden />
            <label htmlFor="home-goal" className="sr-only">
              What should this message do?
            </label>
            <input
              id="home-goal"
              value={goal}
              onChange={(event) => setGoal(event.target.value)}
              placeholder="Sale ends Sunday — remind people who looked but did not buy"
              className="h-10 min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground/80"
            />
            <button
              type="submit"
              disabled={goal.trim().length < 3}
              className="h-10 shrink-0 cursor-pointer rounded-full bg-primary px-5 font-semibold text-primary-foreground transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep disabled:cursor-not-allowed disabled:opacity-50"
            >
              Write it
            </button>
          </form>

          <div className="mt-3.5 flex flex-wrap items-center gap-2 text-[0.8125rem]">
            <span className="text-muted-foreground">Try:</span>
            {SUGGESTIONS.map((idea) => (
              <button
                key={idea}
                type="button"
                onClick={() => go(idea)}
                className="cursor-pointer rounded-full border border-border bg-card px-3 py-1 font-medium text-subtle-foreground transition-colors duration-200 hover:border-border-strong hover:text-foreground"
              >
                {idea}
              </button>
            ))}
          </div>
        </div>

        <div
          className="min-w-0 flex-[1_1_17rem] rounded-2xl bg-card/80 p-5"
          style={{ maxWidth: "22rem" }}
        >
          <h3 className="text-[0.8125rem] font-medium text-subtle-foreground">
            How a message gets made
          </h3>
          <ol className="mt-3 flex flex-col gap-2.5">
            {STEPS.map(({ label, icon: Icon, tint }, index) => (
              <li key={label} className="flex items-center gap-3 text-[0.875rem] font-medium">
                <span
                  aria-hidden
                  className={`grid size-7 shrink-0 place-items-center rounded-lg ${tint}`}
                >
                  <Icon className="size-4" />
                </span>
                {label}
                <span className="tabular ml-auto text-xs font-normal text-muted-foreground">
                  {index + 1}
                </span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}

function Stat({
  icon: Icon,
  tint,
  label,
  value,
  hint,
}: {
  icon: LucideIcon;
  tint: string;
  label: string;
  value: string;
  hint: string;
}) {
  return (
    <div className="panel flex flex-col p-5">
      <span aria-hidden className={`grid size-9 place-items-center rounded-[0.625rem] ${tint}`}>
        <Icon className="size-[1.125rem]" strokeWidth={1.9} />
      </span>
      <dt className="mt-4 text-[0.8125rem] text-subtle-foreground">{label}</dt>
      <dd className="tabular mt-2 text-[1.75rem] leading-none font-bold tracking-[-0.02em]" style={HEADING}>
        {value}
      </dd>
      <p className="mt-3 text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

/** What needs a person, each with the one thing to do about it. */
function Waiting({ messages, loaded }: { messages: MessageSummary[]; loaded: boolean }) {
  const waiting = messages.filter((message) => {
    const state = stateOf(message);
    return state === "needs_review" || state === "approved";
  });

  return (
    <section className="panel flex min-w-0 flex-[999_1_26rem] flex-col p-6">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-[1.0625rem] font-semibold">Waiting for you</h2>
        <span className="ml-auto flex items-center gap-4">
          {waiting.length > 0 && (
            <Pill tone="attention">
              {waiting.length} need{waiting.length === 1 ? "s" : ""} you
            </Pill>
          )}
          <Link href="/messages" className="prose-link flex items-center gap-1 text-[0.8125rem]">
            All messages
            <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        </span>
      </div>

      {waiting.length === 0 ? (
        <p className="mt-6 text-[0.8125rem] leading-relaxed text-muted-foreground">
          {!loaded
            ? "Loading…"
            : messages.length === 0
              ? "Nothing has been written yet. Describe a message above and Sendox writes the first draft."
              : "Nothing needs you right now. Nothing is sent without your approval."}
        </p>
      ) : (
        <ul className="mt-4 divide-y divide-border border-t border-border">
          {waiting.slice(0, 5).map((message) => {
            const approved = stateOf(message) === "approved";
            const blockers = message.checks?.blockers ?? 0;
            const Icon = message.channel === "email" ? Mail : MessageSquare;
            return (
              <li key={message.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-4">
                <span
                  aria-hidden
                  className={`grid size-10 shrink-0 place-items-center rounded-xl ${
                    blockers > 0
                      ? "bg-destructive-soft text-destructive"
                      : approved
                        ? "bg-positive-soft text-positive"
                        : "bg-primary-soft text-primary-soft-foreground"
                  }`}
                >
                  <Icon className="size-5" strokeWidth={1.8} />
                </span>
                <span className="min-w-0 flex-[1_1_12rem]">
                  <span className="block truncate font-semibold">{asRead(message.subject)}</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    written {ago(message.created_at ?? message.generated_at)}
                  </span>
                </span>
                {blockers > 0 ? (
                  <Pill tone="critical">
                    {blockers} claim{blockers === 1 ? "" : "s"} to check
                  </Pill>
                ) : approved ? (
                  <Pill tone="positive">ready to send</Pill>
                ) : (
                  <Pill tone="attention">needs approval</Pill>
                )}
                <Link
                  href={`/messages?open=${message.id}`}
                  className="flex h-10 items-center rounded-full bg-primary-soft px-5 font-semibold text-primary-soft-foreground transition-colors duration-200 hover:bg-[#e6f0cf]"
                >
                  {blockers > 0 ? "Fix it" : approved ? "Send" : "Review"}
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** What the agents did lately, from the records that carry a time. */
function Activity({
  messages,
  pagesRead,
  lastRead,
}: {
  messages: MessageSummary[];
  pagesRead: number;
  lastRead: string | null;
}) {
  const events: { who: string; text: string; at: string; dot: string }[] = [];
  for (const message of messages) {
    const subject = asRead(message.subject);
    const written = message.created_at ?? message.generated_at;
    if (written) {
      events.push({
        who: "Copywriter",
        text: `Wrote “${subject}”.`,
        at: written,
        dot: "bg-teal",
      });
    }
    if (message.send?.at) {
      events.push({
        who: "Sending",
        text: `“${subject}” went to ${message.send.sent.toLocaleString()} ${
          message.send.sent === 1 ? "person" : "people"
        }.`,
        at: message.send.at,
        dot: "bg-attention",
      });
    }
  }
  if (lastRead && pagesRead > 0) {
    events.push({
      who: "Brand reader",
      text: `Read ${pagesRead.toLocaleString()} ${pagesRead === 1 ? "page" : "pages"} of your website.`,
      at: lastRead,
      dot: "bg-primary-deep",
    });
  }
  events.sort((one, two) => two.at.localeCompare(one.at));

  return (
    <section className="panel min-w-0 flex-[1_1_19rem] p-6">
      <h2 className="text-[1.0625rem] font-semibold">AI team activity</h2>
      {events.length === 0 ? (
        <p className="mt-6 text-[0.8125rem] leading-relaxed text-muted-foreground">
          Nothing yet. What your AI team does will be listed here.
        </p>
      ) : (
        <ul className="mt-4 flex flex-col gap-4">
          {events.slice(0, 5).map((event) => (
            <li key={`${event.who}-${event.at}-${event.text}`} className="flex gap-3">
              <span aria-hidden className={`mt-1.5 size-2 shrink-0 rounded-full ${event.dot}`} />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-3">
                  <span className="font-semibold">{event.who}</span>
                  <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                    {ago(event.at)}
                  </span>
                </span>
                <span className="mt-0.5 line-clamp-2 block text-[0.8125rem] leading-relaxed text-subtle-foreground">
                  {event.text}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const RANGES = [7, 30, 90] as const;
const BARS = 15;

/** Emails that went out, over time. Bars grow from nothing so a number that
 *  is new is visibly new. */
function SentChart({ messages }: { messages: MessageSummary[] }) {
  const [days, setDays] = useState<(typeof RANGES)[number]>(30);
  // Read once: a chart that re-buckets as the clock ticks is one that jumps.
  const [now] = useState(() => Date.now());

  const count = days === 7 ? 7 : BARS;
  const span = (days * 86_400_000) / count;
  const start = now - days * 86_400_000;
  const buckets = Array.from({ length: count }, (_, index) => ({
    from: start + index * span,
    sent: 0,
  }));
  for (const message of messages) {
    if (!message.send?.at) continue;
    const at = new Date(message.send.at).getTime();
    if (at < start || at > now) continue;
    buckets[Math.min(count - 1, Math.floor((at - start) / span))].sent += message.send.sent;
  }
  const total = buckets.reduce((sum, bucket) => sum + bucket.sent, 0);
  const peak = Math.max(1, ...buckets.map((bucket) => bucket.sent));
  const day = (time: number) =>
    new Date(time).toLocaleDateString(undefined, { day: "numeric", month: "short" });

  return (
    <section className="panel flex min-w-0 flex-[999_1_26rem] flex-col p-6">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-[1.0625rem] font-semibold">Emails sent</h2>
        <div
          role="tablist"
          aria-label="Period"
          className="ml-auto flex items-center gap-0.5 rounded-full bg-surface-sunken p-1"
        >
          {RANGES.map((range) => (
            <button
              key={range}
              type="button"
              role="tab"
              aria-selected={days === range}
              onClick={() => setDays(range)}
              className={`h-8 cursor-pointer rounded-full px-3.5 text-[0.8125rem] transition-colors duration-200 ${
                days === range
                  ? "bg-card font-semibold text-foreground shadow-sm"
                  : "font-medium text-muted-foreground hover:text-foreground"
              }`}
            >
              {range} days
            </button>
          ))}
        </div>
      </div>

      <p className="tabular mt-5 text-[1.75rem] leading-none font-bold tracking-[-0.02em]" style={HEADING}>
        {total.toLocaleString()}
      </p>
      <p className="mt-2 text-xs text-muted-foreground">
        {total === 0
          ? `No emails went out in the last ${days} days.`
          : `emails delivered in the last ${days} days`}
      </p>

      <div
        role="img"
        aria-label={`Emails sent over the last ${days} days: ${total.toLocaleString()} in total.`}
        className="mt-6 flex h-40 items-end gap-2 border-b border-border"
      >
        {buckets.map((bucket) => (
          <span
            key={bucket.from}
            title={`${day(bucket.from)}: ${bucket.sent.toLocaleString()} sent`}
            className="flex h-full min-w-0 flex-1 items-end"
          >
            <span
              className={`meter-fill block w-full rounded-t-md ${bucket.sent > 0 ? "bg-primary" : "bg-surface-sunken"}`}
              style={{ height: bucket.sent > 0 ? `${Math.max(6, (bucket.sent / peak) * 100)}%` : "0.25rem" }}
            />
          </span>
        ))}
      </div>
      <p className="mt-2 flex justify-between text-xs text-muted-foreground">
        <span>{day(start)}</span>
        <span>{day(now)}</span>
      </p>
    </section>
  );
}

function newest(times: string[]): string | null {
  return times.reduce<string | null>((top, one) => (top === null || one > top ? one : top), null);
}

function host(url: string): string {
  try {
    return new URL(url.includes("://") ? url : `https://${url}`).host.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** The brand's own colours, each once, the strongest first. */
function swatches(colors: {
  primary: string;
  button_bg: string;
  sale: string;
  text: string;
  canvas: string;
  bg: string;
}): string[] {
  const seen = new Set<string>();
  return [colors.primary, colors.button_bg, colors.sale, colors.text, colors.canvas, colors.bg]
    .filter((colour) => {
      const key = colour?.toLowerCase();
      if (!key || seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, 5);
}
